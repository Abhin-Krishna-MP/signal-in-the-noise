import re
from dataclasses import dataclass
from datetime import timedelta

from .market import INDIA
from .provenance import publisher_for
from .store import digest, now

EVENT_TERMS = {
    "fraud": r"fraud\w*|embezzl\w*|falsif\w*|accounting irregularit\w*",
    "probe": r"probe\w*|investigat\w*|enforcement inquiry",
    "default": r"default\w*|missed (?:a |its )?(?:debt|bond|interest|loan) payment",
    "resignation": r"resign\w*|step(?:s|ped|ping)? down|quit\w*|relinquish\w*",
    "raid": r"raid\w*|search and seizure",
    "downgrade": r"downgrad\w*|cut (?:its |the )?(?:credit )?rating",
}
EVENT_PATTERNS = {key: re.compile(rf"\b(?:{terms})\b", re.I) for key, terms in EVENT_TERMS.items()}
UNCERTAIN = re.compile(
    r"\b(?:rumou?rs?|unverified|unsubstantiated|unconfirmed|alleg(?:ed|edly|ations?)|"
    r"den(?:y|ies|ied|ial)|speculat\w*|hoax|fake|no evidence|no fraud|no default|not confirmed|did not resign)\b",
    re.I,
)
TOKEN = re.compile(r"\w+", re.UNICODE)
CORROBORATION = (
    "Submit an official exchange, regulator, or issuer filing, or two independent reputable media reports "
    "that confirm the same recent dated event and identify the same person or case."
)


def simhash(text):
    tokens = TOKEN.findall(text.casefold())
    features = set(zip(tokens, tokens[1:])) or {(token, "") for token in tokens}
    weights = [0] * 64
    for feature in features:
        bits = int(digest(" ".join(feature))[:16], 16)
        for bit in range(64):
            weights[bit] += 1 if bits & (1 << bit) else -1
    return f"{sum(1 << bit for bit, weight in enumerate(weights) if weight > 0):016x}"


def near_copy(left, right):
    return (int(left, 16) ^ int(right, 16)).bit_count() <= 5


def event_types(text):
    return {kind for kind, pattern in EVENT_PATTERNS.items() if pattern.search(text)}


def grounded_date(day, quote):
    formats = (day.isoformat(), day.strftime("%d/%m/%Y"),
               f"{day.day} {day:%B %Y}", f"{day:%B} {day.day}, {day.year}",
               f"{day.day} {day:%b %Y}", f"{day:%b} {day.day}, {day.year}")
    return any(re.search(rf"(?<!\w){re.escape(form)}(?!\w)", quote, re.I) for form in formats)


@dataclass(frozen=True)
class Assessment:
    ticker: str
    event_kind: str
    status: str
    reason: str
    supporting_publishers: int = 0
    event_key: str | None = None
    hype: bool = False

    def trace(self):
        row = {"ticker": self.ticker, "status": self.status, "reason": self.reason, "hype": self.hype}
        if self.status == "Unverified, excluded" or (self.status == "Duplicate, excluded" and self.event_kind != "other"):
            row["what_would_verify"] = CORROBORATION
        return row


class EvidenceGate:
    def __init__(self, store):
        self.store = store

    def assess(self, document, candidates):
        if not candidates:
            return []
        instant = now()
        fingerprint = simhash(document.text)
        document_kinds = event_types(document.text)
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            return [self._assess(db, document, row, instant, fingerprint, document_kinds) for row in candidates]

    def _assess(self, db, document, row, instant, fingerprint, document_kinds):
        quote = row.evidence.quote
        quote_kinds = event_types(quote)
        summary_kinds = event_types(row.evidence.claim)
        kinds = quote_kinds | summary_kinds | ({row.event_kind} if row.event_kind else set())
        kind = row.event_kind or (next(iter(kinds)) if len(kinds) == 1 else "other")
        sensitive = bool(kinds or document_kinds)
        if row.direction == "neutral":
            status = "Unverified, excluded" if sensitive else "Excluded"
            return Assessment(row.ticker, kind, status, "No confirmed directional claim.")
        day = row.event_date
        reference = " ".join(TOKEN.findall((row.event_reference or "").casefold()))
        raw_reference = (row.event_reference or "").strip()
        if not raw_reference or not re.search(rf"(?<!\w){re.escape(raw_reference)}(?!\w)", quote, re.I):
            reference = ""
        confirmed_quote = bool(
            kind in quote_kinds and day and grounded_date(day, quote)
            and not UNCERTAIN.search(document.text[max(0, row.evidence.span[0] - 80):row.evidence.span[1] + 80])
            and 0 <= (instant.astimezone(INDIA).date() - day).days <= 7
        )
        event_day = day.isoformat() if confirmed_quote else None
        publisher = publisher_for(document.domain, row.ticker)
        tier = document.tier if publisher else 3
        previous = db.execute("""
            SELECT * FROM claim_observations
            WHERE ticker = ? AND observed_at >= ? AND doc_id != ?
            ORDER BY observed_at, doc_id
            """, (row.ticker, (instant - timedelta(days=3)).isoformat(), document.id)).fetchall()
        copies = [item for item in previous if item["tier"] <= tier and near_copy(item["fingerprint"], fingerprint)]
        duplicate = bool(copies and (not sensitive or tier != 1))
        # Keep duplicate observations for the volume signal, without lending their publisher to corroboration.
        db.execute("""
            INSERT OR IGNORE INTO claim_observations VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (document.id, row.ticker, kind, row.direction, None if duplicate else event_day,
                  reference, publisher, tier, fingerprint, instant.isoformat()))
        recent = (instant - timedelta(hours=1)).isoformat()
        hype = len({item["doc_id"] for item in previous if item["observed_at"] >= recent}) >= 2

        def assessment(status, reason, publishers=0, key=None):
            return Assessment(row.ticker, kind, status, reason, publishers, key, hype)

        if sensitive and (not confirmed_quote or tier == 3):
            return assessment("Unverified, excluded", "A recent confirmation from an eligible publisher is missing.")

        if tier == 3:
            return assessment("Excluded", "The fetched source is outside the allowlist for this issuer.")

        if duplicate:
            return assessment("Duplicate, excluded", "A substantially similar document was already analyzed.")

        if not sensitive:
            return assessment("Eligible", "Recognized source and an exact citation.", 1)

        event_key = digest(f"{row.ticker}|{kind}|{event_day}")
        if tier == 1:
            return assessment("Eligible", "Confirmed by an official source.", 1, event_key)

        # Match a named person or case reference and an explicit announcement date.
        # A second publisher quoting essentially the same document is a single report.
        specific_reference = len(reference.split()) >= 2 or any(char.isdigit() for char in reference)
        if specific_reference:
            matching = [item for item in previous if item["publisher"] != publisher and item["event_date"] == event_day
                        and item["event_reference"] == reference and item["kind"] == kind
                        and item["direction"] == row.direction]
            if any(item["tier"] == 1 for item in matching):
                return assessment("Eligible", "Confirmed by an official source.", 1, event_key)
            if any(item["tier"] == 2 and not near_copy(item["fingerprint"], fingerprint) for item in matching):
                return assessment("Eligible", "Confirmed by two independent media publishers.", 2, event_key)
        return assessment("Unverified, excluded", "Independent coverage of the same dated event is missing.")
