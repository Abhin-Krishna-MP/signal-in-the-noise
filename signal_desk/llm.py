import hashlib
import json
import logging
import os
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from datetime import date
from typing import Literal, TypeVar
from urllib.parse import quote

import httpx
import httpx2
from google import genai
from google.genai import errors, types
from pydantic import BaseModel, ValidationError

LOG = logging.getLogger(__name__)
GEMINI_EXTRACT = "gemini-3.5-flash-lite"
GEMINI_JUDGE = "gemini-4-hydrogen"
Role = Literal["extract", "judge"]
Result = TypeVar("Result", bound=BaseModel)


class LLMUnavailable(Exception):
    """A provider could not produce a validated result."""

    def __init__(self, message, *, reason=None):
        super().__init__(message)
        self.reason = reason


def redact_credentials(text, key):
    if key:
        text = text.replace(key, "[REDACTED]").replace(quote(key, safe=""), "[REDACTED]")
    text = re.sub(r"(?i)([?&]key=|bearer\s+)[^&\s\x22\x27]+", r"\1[REDACTED]", text)
    return re.sub(r"(?:AIza[\w-]{30,}|sk-ant-[\w-]{12,})", "[REDACTED]", text)


def provider_error(exc, key):
    """Read the provider's error without exposing request headers or credentials."""
    response = getattr(exc, "response", None)
    status = getattr(exc, "code", None) or getattr(response, "status_code", None)
    details = getattr(exc, "details", None)
    body = response.text if response is not None else ""
    if not body and details:
        body = json.dumps(details, ensure_ascii=False)
    message = getattr(exc, "message", None)
    if not message and body:
        try:
            payload = json.loads(body)
            error = payload.get("error", payload) if isinstance(payload, dict) else {}
            message = error.get("message") if isinstance(error, dict) else None
        except ValueError:
            message = body if not body.lstrip().startswith("<") else None

    detail = redact_credentials(str(exc), key)
    safe_message = re.sub(r"[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]", " ",
                          redact_credentials(str(message or ""), key))
    safe_message = " ".join(safe_message.split())
    if status:
        reason = f"HTTP {status}: {safe_message or 'Provider rejected the request'}"
    elif isinstance(exc, (httpx.TimeoutException, httpx2.TimeoutException)):
        reason = "Provider request timed out"
    else:
        reason = f"{type(exc).__name__}: could not reach the provider"
    if len(reason) > 220:
        first_sentence = reason.partition(". ")[0]
        reason = first_sentence if len(first_sentence) <= 220 else reason[:219].rstrip() + "…"
    return status, detail, redact_credentials(body, key), reason


def gemini_schema(schema):
    """Keep the JSON shape manageable for Gemini's constrained decoder."""
    local_constraints = {
        "title", "default", "format", "pattern", "minLength", "maxLength", "minItems", "maxItems",
        "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf",
    }
    result = {}
    for name, value in schema.items():
        if name in local_constraints:
            continue
        if name in {"properties", "$defs"}:
            value = {key: gemini_schema(item) for key, item in value.items()}
        elif name in {"anyOf", "oneOf", "allOf", "prefixItems"}:
            value = [gemini_schema(item) for item in value]
        elif name in {"items", "additionalProperties"} and isinstance(value, dict):
            value = gemini_schema(value)
        result[name] = value
    if "prefixItems" in schema and schema.get("minItems") == schema.get("maxItems") == len(schema["prefixItems"]):
        result.update(minItems=schema["minItems"], maxItems=schema["maxItems"])
    return result


@dataclass
class AnalysisUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    requests: int = 0
    cache_hits: int = 0
    estimated_usd: float | None = 0.0

    def record(self, model, input_tokens, output_tokens):
        self.input_tokens += input_tokens or 0
        self.output_tokens += output_tokens or 0
        rates = {
            GEMINI_EXTRACT: (.30, 2.50),
            GEMINI_JUDGE: (1.50, 7.50),
            "gemini-3.8-flash": (.75, 3.75) if date.today().year < 2027 else (1.50, 7.50),
            "gemini-4-neon": (3.0, 15.0),
            "gemini-4-carbon": (4.0, 20.0),
            "gemini-4-argon": (4.0, 20.0),
            "claude-haiku-4-5": (1.0, 5.0),
            "claude-haiku-4-5-20251001": (1.0, 5.0),
        }.get(model)
        if rates is None or input_tokens is None or output_tokens is None:
            self.estimated_usd = None
        elif self.estimated_usd is not None:
            self.estimated_usd += (input_tokens * rates[0] + output_tokens * rates[1]) / 1_000_000

    def payload(self):
        return asdict(self)


_usage = ContextVar("analysis_llm_usage", default=None)


@contextmanager
def track_usage(usage):
    token = _usage.set(usage)
    try:
        yield
    finally:
        _usage.reset(token)


class LLM:
    def __init__(self, store, *, provider=None, key=None, client=None):
        self.store = store
        self.provider = (provider or os.getenv("LLM_PROVIDER", "gemini")).lower().strip()
        if self.provider == "anthropic":
            self.key = key if key is not None else os.getenv("ANTHROPIC_API_KEY")
            default = os.getenv("ANTHROPIC_MODEL") or "claude-haiku-4-5"
            self.models = {role: os.getenv(f"ANTHROPIC_{role.upper()}_MODEL") or default
                           for role in ("extract", "judge")}
        else:
            self.key = key if key is not None else os.getenv("GEMINI_API_KEY")
            self.models = {"extract": os.getenv("GEMINI_EXTRACT_MODEL") or GEMINI_EXTRACT,
                           "judge": os.getenv("GEMINI_JUDGE_MODEL") or GEMINI_JUDGE}
        self.client = client
        if self.provider == "gemini" and self.key and self.client is None:
            self.client = genai.Client(
                api_key=self.key, vertexai=False,
                http_options=types.HttpOptions(timeout=30_000, retry_options=types.HttpRetryOptions(attempts=1)),
            )

    def complete_json(self, prompt: str, schema: type[Result], role: Role) -> Result:
        if role not in self.models:
            raise ValueError("Unknown LLM role")
        if self.provider not in {"gemini", "anthropic"}:
            raise LLMUnavailable("LLM unavailable. Set LLM_PROVIDER to gemini or anthropic.")
        if not self.key:
            raise LLMUnavailable(f"LLM unavailable. Configure the {self.provider} API key.")

        model = self.models[role]
        spec = schema.model_json_schema()
        # Separate roles and schemas even if they share a model and prompt.
        prompt_hash = hashlib.sha256(json.dumps([self.provider, role, spec, prompt],
                                               sort_keys=True).encode()).hexdigest()
        cached = self.store.cached_completion(model, prompt_hash)
        usage = _usage.get()
        if cached is not None:
            try:
                result = schema.model_validate_json(cached)
            except ValidationError:
                LOG.warning("Invalid cached LLM response for %s/%s", self.provider, role)
            else:
                if usage is not None:
                    usage.cache_hits += 1
                return result

        invalid = 0
        transient = 0
        while True:
            if usage is not None:
                usage.requests += 1
            try:
                if self.provider == "gemini":
                    raw, inputs, outputs = self._gemini(prompt, spec, model, role)
                else:
                    raw, inputs, outputs = self._anthropic(prompt, spec, model)
            except (errors.APIError, httpx.HTTPError, httpx2.HTTPError) as exc:
                status, detail, body, reason = provider_error(exc, self.key)
                LOG.warning("LLM request failed provider=%s role=%s error=%s status=%s detail=%r body=%r",
                            self.provider, role, type(exc).__name__, status, detail, body)
                if transient < 2 and (status == 429 or isinstance(status, int) and 500 <= status < 600):
                    time.sleep(2 ** transient)
                    transient += 1
                    continue
                if usage is not None and status != 429:
                    usage.estimated_usd = None
                message = reason if reason.endswith((".", "!", "?", "…")) else reason + "."
                raise LLMUnavailable(f"LLM unavailable. {message}", reason=reason) from None
            if usage is not None:
                usage.record(model, inputs, outputs)
            try:
                validated = schema.model_validate_json(raw or "")
            except ValidationError:
                if invalid == 0:
                    invalid += 1
                    prompt += "\nReturn valid JSON matching the response schema. Return only the JSON value."
                    continue
                LOG.warning("LLM schema validation failed twice for %s/%s", self.provider, role)
                raise LLMUnavailable("LLM unavailable. The provider returned invalid structured output.") from None
            self.store.cache_completion(model, prompt_hash, validated.model_dump_json())
            return validated

    def _gemini(self, prompt, schema, model, role):
        response = self.client.models.generate_content(
            model=model, contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json", response_json_schema=gemini_schema(schema),
                automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
                max_output_tokens=4096 if role == "extract" else 8192,
                http_options=types.HttpOptions(timeout=60_000) if role == "judge" else None,
            ),
        )
        usage = response.usage_metadata
        outputs = getattr(usage, "candidates_token_count", None)
        if outputs is not None:
            outputs += getattr(usage, "thoughts_token_count", None) or 0
        return response.text, getattr(usage, "prompt_token_count", None), outputs

    def _anthropic(self, prompt, schema, model):
        post = self.client.post if self.client is not None else httpx.post
        response = post(
            "https://api.anthropic.com/v1/messages", timeout=30,
            headers={"x-api-key": self.key, "anthropic-version": "2023-06-01"},
            json={"model": model, "max_tokens": 4096,
                  "system": f"Return only JSON matching this schema: {json.dumps(schema)}",
                  "messages": [{"role": "user", "content": prompt}]},
        )
        response.raise_for_status()
        try:
            result = response.json()
            raw = "".join(block["text"] for block in result["content"] if block["type"] == "text")
            usage = result.get("usage", {})
            return raw, usage.get("input_tokens"), usage.get("output_tokens")
        except (ValueError, KeyError, TypeError, AttributeError):
            return None, None, None
