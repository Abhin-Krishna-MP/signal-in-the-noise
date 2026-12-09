import json
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from google.genai import errors
from pydantic import BaseModel, ConfigDict

from signal_desk import llm
from signal_desk.llm import AnalysisUsage, LLM, LLMUnavailable, track_usage
from signal_desk.schemas import Extractions
from signal_desk.store import Store


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    accepted: bool


def reply(text):
    return SimpleNamespace(text=text, usage_metadata=SimpleNamespace(
        prompt_token_count=100, candidates_token_count=10, thoughts_token_count=2,
    ))


@pytest.fixture
def backend(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_EXTRACT_MODEL", llm.GEMINI_EXTRACT)
    monkeypatch.setenv("GEMINI_JUDGE_MODEL", llm.GEMINI_JUDGE)
    return LLM(Store(tmp_path / "db.sqlite"), provider="gemini", key="mock", client=Mock())


def test_gemini_retries_invalid_json_and_persists_only_valid_output(backend):
    generate = backend.client.models.generate_content
    generate.side_effect = [reply("malformed"), reply('{"accepted":true}')]
    usage = AnalysisUsage()
    with track_usage(usage):
        assert backend.complete_json("document", Answer, "extract").accepted
        reopened = LLM(Store(backend.store.path), provider="gemini", key="mock", client=Mock())
        assert reopened.complete_json("document", Answer, "extract").accepted
        reopened.client.models.generate_content.assert_not_called()
    assert usage.requests == 2 and usage.cache_hits == 1
    assert usage.input_tokens == 200 and usage.output_tokens == 24
    assert usage.estimated_usd == pytest.approx(.00012)
    assert len(generate.call_args_list) == 2
    config = generate.call_args.kwargs["config"]
    assert config.response_json_schema == {
        "additionalProperties": False, "properties": {"accepted": {"type": "boolean"}},
        "required": ["accepted"], "type": "object",
    }
    assert config.response_mime_type == "application/json"
    assert not config.tools and config.automatic_function_calling.disable
    assert "matching the response schema" in generate.call_args.kwargs["contents"]


def test_rate_limit_and_server_error_backoff(backend, monkeypatch):
    sleep = Mock()
    monkeypatch.setattr(llm.time, "sleep", sleep)
    generate = backend.client.models.generate_content
    generate.side_effect = [errors.ClientError(429, {"error": {"message": "rate limited"}}),
                            errors.ServerError(503, {"error": {"message": "unavailable"}}),
                            reply('{"accepted":false}')]
    assert not backend.complete_json("metadata", Answer, "judge").accepted
    assert [call.args[0] for call in sleep.call_args_list] == [1, 2]
    assert generate.call_args.kwargs["model"] == llm.GEMINI_JUDGE
    assert generate.call_args.kwargs["config"].http_options.timeout == 60_000


def test_rejects_schema_mismatch_twice_and_missing_key(backend):
    generate = backend.client.models.generate_content
    generate.return_value = reply('{"accepted":true,"extra":"field"}')
    with pytest.raises(LLMUnavailable, match="invalid structured output"):
        backend.complete_json("document", Answer, "extract")
    assert generate.call_count == 2
    with backend.store.connect() as db:
        assert db.execute("SELECT COUNT(*) FROM llm_cache").fetchone()[0] == 0
    backend.key = ""
    with pytest.raises(LLMUnavailable, match="API key"):
        backend.complete_json("document", Answer, "extract")
    assert generate.call_count == 2


def test_anthropic_is_selectable(backend, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    monkeypatch.setenv("ANTHROPIC_EXTRACT_MODEL", "test-claude")
    client = Mock()
    client.post.return_value = httpx.Response(200, json={
        "content": [{"type": "text", "text": '{"accepted":true}'}],
        "usage": {"input_tokens": 20, "output_tokens": 5},
    }, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))
    anthropic = LLM(backend.store, key="mock", client=client)
    assert anthropic.complete_json("document", Answer, "extract").accepted
    assert client.post.call_args.kwargs["json"]["model"] == "test-claude"
    assert "tools" not in client.post.call_args.kwargs["json"]


def test_gemini_extraction_uses_simple_wire_schema_and_strict_local_validation(backend):
    generate = backend.client.models.generate_content
    invalid_claim = {
        "ticker": "TCS.NS", "direction": "positive",
        "evidence": {"claim": "x" * 501, "doc_id": "doc", "quote": "TCS", "span": [0, 3]},
    }
    generate.side_effect = [reply(json.dumps({"claims": [invalid_claim]})), reply('{"claims":[]}')]
    assert backend.complete_json("document", Extractions, "extract").claims == []
    assert generate.call_count == 2
    wire = generate.call_args.kwargs["config"].response_json_schema
    assert wire["properties"]["claims"]["items"]["$ref"] == "#/$defs/Extraction"
    assert "maxItems" not in wire["properties"]["claims"]
    assert "maxLength" not in wire["$defs"]["Claim"]["properties"]["claim"]
    assert wire["$defs"]["Claim"]["properties"]["span"]["minItems"] == 2
    assert all("format" not in part for part in wire["$defs"]["Extraction"]["properties"]["event_date"]["anyOf"])
