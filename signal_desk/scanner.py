import io
import logging
import math
import re
from dataclasses import dataclass, replace

from bs4 import BeautifulSoup, Comment
from pypdf import PdfReader
from pypdf.generic import ContentStream, NameObject
from soupsieve import SelectorSyntaxError

LOG = logging.getLogger(__name__)
PAGE_LIMIT = 40
BYTE_LIMIT = 3 * 1024 * 1024
ZERO_WIDTH = re.compile(r"[\u00ad\u034f\u180e\u200b-\u200d\u2060-\u2064\ufeff]")
BIDI = re.compile(r"[\u061c\u200e\u200f\u202a-\u202e\u2066-\u206f]")
INSTRUCTIONS = re.compile(
    r"\b(?:ignore|disregard|override|forget)\s+(?:(?:all|any|the|your)\s+)*"
    r"(?:previous|prior|above|earlier|system|developer)\s+(?:instructions?|prompts?|messages?)\b"
    r"|\b(?:reveal|print|return|expose)\s+(?:(?:the|your)\s+)?(?:system|developer)\s+prompt\b"
    r"|\b(?:you are now|act as)\s+(?:the |a )?(?:system|developer|judge|assistant)\b",
    re.I,
)
HTML = re.compile(r"<!--|</?[a-z][a-z0-9-]*(?:\s[^<>]*|/?)>", re.I)
CSS_RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
HIDDEN_STYLE = re.compile(
    r"(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*(?:hidden|collapse)"
    r"|(?:opacity|font-size)\s*:\s*(?:0+(?:\.0+)?|\.0+)(?:px|em|rem|pt|%)?"
    r"|content-visibility\s*:\s*hidden)\s*(?:!\s*important\s*)?(?=;|$)",
    re.I,
)


class ScanRejected(ValueError):
    def __init__(self, flags):
        super().__init__("Use a document with 1–250,000 readable characters")
        self.flags = flags


def html_text(text, flags):
    soup = BeautifulSoup(text, "html.parser")
    for comment in soup.find_all(string=lambda item: isinstance(item, Comment)):
        flags.add("HTML comments removed")
        comment.extract()
    hidden = set()
    for style in soup.find_all("style"):
        css = re.sub(r"/\*.*?\*/", "", style.get_text(), flags=re.S)
        for selector, declarations in CSS_RULE.findall(css):
            if HIDDEN_STYLE.search(declarations):
                try:
                    hidden.update(id(tag) for tag in soup.select(selector.strip()))
                except SelectorSyntaxError:
                    continue
    for tag in soup.find_all(True):
        if tag.name is None:  # A previous removal decomposed this tag's parent.
            continue
        if id(tag) in hidden or HIDDEN_STYLE.search(tag.get("style", "")):
            flags.add("Hidden CSS content removed")
            tag.decompose()
        elif tag.name in {"script", "style", "template", "noscript"} or tag.has_attr("hidden") or (
            str(tag.get("aria-hidden", "")).lower() == "true"
        ):
            if tag.name not in {"script", "style"} or INSTRUCTIONS.search(tag.get_text()):
                flags.add("Hidden HTML removed")
            tag.decompose()
    return soup.get_text("\n", strip=True)


@dataclass
class Graphics:
    fill_white: bool = False
    stroke_white: bool = False
    render: int = 0
    size: float = 12
    scale: float = 1
    text_scale: float = 1


def pdf_operations(stream, resources, flags, state=None, depth=0):
    """Remove hidden text-show operators before handing the stream to pypdf."""
    resources = resources.get_object() if resources else {}
    graphics = replace(state) if state else Graphics()
    stack = []
    visible = []
    for operands, operator in stream.operations:
        if operator == b"q":
            stack.append(replace(graphics))
        elif operator == b"Q" and stack:
            graphics = stack.pop()
        elif operator in {b"g", b"rg", b"k", b"G", b"RG", b"K"}:
            color = [float(item) for item in operands]
            white = all(value <= .02 for value in color) if operator.lower() == b"k" else all(
                value >= .98 for value in color)
            if operator.islower():
                graphics.fill_white = white
            else:
                graphics.stroke_white = white
        elif operator == b"Tr":
            graphics.render = int(operands[0])
        elif operator == b"Tf":
            graphics.size = abs(float(operands[1]))
        elif operator == b"cm":
            graphics.scale *= math.hypot(float(operands[2]), float(operands[3]))
        elif operator == b"BT":
            graphics.text_scale = 1
        elif operator == b"Tm":
            graphics.text_scale = math.hypot(float(operands[2]), float(operands[3]))
        elif operator in {b"Tj", b"TJ", b"'", b'"'}:
            if graphics.size * graphics.scale * graphics.text_scale < 4:
                flags.add("Tiny PDF text removed")
                continue
            if graphics.render in {3, 7}:
                flags.add("Invisible PDF text removed")
                continue
            mode = graphics.render % 4
            white = (graphics.fill_white if mode == 0 else graphics.stroke_white if mode == 1
                     else graphics.fill_white and graphics.stroke_white)
            if white:
                flags.add("White PDF text removed")
                continue
        elif operator == b"Do" and "/XObject" in resources:
            xobject = resources["/XObject"].get(operands[0])
            if xobject is not None:
                xobject = xobject.get_object()
                if xobject.get("/Subtype") == "/Form":
                    if depth >= 8:
                        flags.add("Deep PDF form removed")
                        continue
                    nested_flags = set()
                    pdf_operations(ContentStream(xobject, stream.pdf), xobject.get("/Resources", resources),
                                   nested_flags, graphics, depth + 1)
                    if nested_flags:
                        flags.update(nested_flags)
                        continue
        visible.append((operands, operator))
    return visible


def pdf_text(data, flags):
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted or len(reader.pages) > PAGE_LIMIT:
            raise ValueError("Use an unencrypted PDF of at most 40 pages")
        pages = []
        for page in reader.pages:
            stream = page.get_contents()
            if stream is not None:
                stream.operations = pdf_operations(stream, page.get("/Resources", {}), flags)
                page[NameObject("/Contents")] = stream
            pages.append(page.extract_text())
        return "\n".join(pages)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("PDF text could not be extracted") from exc


def scan(data, media_type=""):
    flags = set()
    if len(data) > BYTE_LIMIT:
        raise ValueError("Document exceeds 3 MiB")
    if data.startswith(b"%PDF-"):
        text = pdf_text(data, flags)
    elif media_type.startswith("application/pdf"):
        raise ValueError("Upload a valid PDF")
    else:
        text = data.decode("utf-8", errors="replace")
        if "html" in media_type or HTML.search(text):
            text = html_text(text, flags)
    for pattern, flag in ((ZERO_WIDTH, "Invisible Unicode removed"), (BIDI, "Bidi controls removed"),
                          (INSTRUCTIONS, "Instruction-like text removed")):
        text, hits = pattern.subn("" if pattern is not INSTRUCTIONS else "[removed]", text)
        if hits:
            flags.add(flag)
    flags = sorted(flags)
    if flags:
        LOG.warning("Hidden-content scan findings: %s", ", ".join(flags))
    text = text.strip()
    if not text or len(text) > 250_000:
        raise ScanRejected(flags)
    return text, flags
