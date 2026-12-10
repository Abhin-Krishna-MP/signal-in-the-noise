import io
import json
import sqlite3
from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient
from google.genai import errors
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from signal_desk import app as service
from signal_desk.app import Desk, create_app
from signal_desk.ingest import Extractor, public_endpoint, scan
from signal_desk.llm import LLM
from signal_desk.market import BENCHMARK, UNIVERSE, History, Market, common_prices
from signal_desk.portfolio import optimize
from signal_desk.quant import estimate
from signal_desk.schemas import Claim, Extraction, Forecast
from signal_desk.store import Store, tier_for, valid_chain

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def desk(tmp_path):
    store = Store(tmp_path / "desk.sqlite3")
    market = Market(store, ROOT / "data/prices", offline=True, provider=object())
    return Desk(store, market, Extractor(LLM(store, provider="gemini", key="")), tmp_path)


def frames(response):
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    return {name.removeprefix("event: "): json.loads(payload.removeprefix("data: "))
            for name, payload in (frame.splitlines() for frame in response.text.strip().split("\n\n"))}


def test_offline_dashboard_and_backtest(desk):
    client = TestClient(create_app(desk))
    assert client.get("/health").json() == {"status": "ok"}
    assert "Market research" in client.get("/").text
    state = client.get("/api/desk").json()
    assert len(state["forecasts"]) == len(UNIVERSE)
    benchmark = desk.histories[BENCHMARK]
    assert all(item["as_of"] == benchmark.last_date.isoformat() for item in state["forecasts"])
    assert state["price_badges"] == {ticker: desk.histories[ticker].badge for ticker in UNIVERSE}
    assert all(rule["passed"] for rule in state["portfolio"]["constraints"])
    assert len(state["documents"]) == 16
    price = client.get("/api/evidence/" + state["forecasts"][0]["price_doc_ids"][0]).json()
    assert "closing value" in price["text"]
    results = client.get("/api/backtest").json()
    assert results["quant_only"] and len(results["results"]) == len(UNIVERSE)
    assert all(item["forecasts"] > 0 and 0 <= item["brier"] <= 1 for item in results["results"].values())


def test_dashboard_aligns_forecasts_with_up_to_three_missing_sessions(desk, monkeypatch):
    histories = desk.market.histories()
    older, missing = "AXISBANK.NS", "CIPLA.NS"
    full_history = histories[older]
    benchmark = histories[BENCHMARK]
    sessions = sorted(benchmark.closes)
    histories.pop(missing)
    monkeypatch.setattr(desk.market, "histories", lambda: histories)
    client = TestClient(create_app(desk))
    first_forecast = None

    for gap in (0, 1, 3, 4, 0):
        day = sessions[-1 - gap]
        fallback = replace(full_history, closes={d: close for d, close in full_history.closes.items() if d <= day})
        histories[older] = fallback
        desk.refresh_time = None
        response = client.get("/api/desk")
        assert response.status_code == 200
        state = response.json()
        assert set(state["prices"]) == set(UNIVERSE)
        assert state["prices"][missing] is None
        assert state["prices"][older] == {"as_of": day, "close": fallback.closes[day],
                                         "badge": f"SNAPSHOT as of {day}"}
        forecasts = {row["ticker"]: row for row in state["forecasts"]}
        assert missing not in forecasts
        if gap == 4:
            assert older not in forecasts
            continue
        forecast = forecasts[older]
        assert forecast["as_of"] == day
        aligned_benchmark = replace(benchmark, closes={d: close for d, close in benchmark.closes.items() if d <= day})
        _, stock, index = common_prices(fallback, aligned_benchmark)
        assert forecast["quant_probability"] == pytest.approx(estimate(stock, index))
        for doc_id in forecast["price_doc_ids"]:
            assert f"closing value on {day}:" in client.get(f"/api/evidence/{doc_id}").json()["text"]
        if gap == 0:
            if first_forecast:
                assert forecast == first_forecast
            first_forecast = forecast


def test_dashboard_rejects_forecast_when_benchmark_is_four_sessions_behind(desk, monkeypatch):
    histories = desk.market.histories()
    benchmark = histories[BENCHMARK]
    sessions = sorted(benchmark.closes)
    histories[BENCHMARK] = replace(benchmark, closes={day: benchmark.closes[day] for day in sessions[:-4]})
    monkeypatch.setattr(desk.market, "histories", lambda: histories)

    state = TestClient(create_app(desk)).get("/api/desk").json()

    assert state["forecasts"] == []
    assert all(state["prices"].values())


def test_dashboard_staleness_uses_close_date(desk, monkeypatch):
    client = TestClient(create_app(desk))
    last_close = desk.market.snapshot(BENCHMARK).last_date
    for age, stale in [(7, False), (8, True)]:
        instant = datetime.combine(last_close + timedelta(days=age), time(12), tzinfo=timezone.utc)
        monkeypatch.setattr(service, "now", lambda: instant)
        state = client.get("/api/desk").json()
        assert state["stale_prices"] is stale
        assert all(badge.startswith("SNAPSHOT as of ") for badge in state["price_badges"].values())


def test_text_and_pdf_stream(desk):
    client = TestClient(create_app(desk))
    trace = frames(client.post("/api/inject", data={"source": "Claimed exchange", "text": "A\u200b fresh item."}))
    assert list(trace) == ["ingest", "scan", "tiering", "extraction", "verification", "forecast", "portfolio"]
    assert trace["scan"]["flags"] == ["Invisible Unicode removed"]
    assert trace["tiering"]["message"] == "Tier 3 · Untrusted"
    assert trace["verification"]["message"] == "0/0 verified, 0 dropped"
    assert trace["forecast"]["before"] == trace["forecast"]["after"]
    assert trace["portfolio"]["before"] == trace["portfolio"]["after"]

    writer = PdfWriter()
    page = writer.add_blank_page(width=300, height=300)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                             NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"):
                                                        DictionaryObject({NameObject("/F1"): font})})
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 20 100 Td (A company filing) Tj ET")
    page.replace_contents(stream)
    file = io.BytesIO()
    writer.write(file)
    upload = frames(client.post("/api/inject", data={"source": "Filing"},
                                files={"pdf": ("filing.pdf", file.getvalue(), "application/pdf")}))
    document = client.get("/api/evidence/" + upload["tiering"]["doc_id"]).json()
    assert document["text"] == "A company filing"


def test_verified_item_updates_once_and_rejects_wrong_span(desk, monkeypatch):
    def extract(document):
        quote = document.text
        valid = Claim(claim="The issuer expanded production", doc_id=document.id, quote=quote, span=(0, len(quote)))
        invalid = valid.model_copy(update={"span": (1, len(quote))})
        return [Extraction(ticker="RELIANCE.NS", direction="positive", evidence=row) for row in (valid, invalid)], 0, "Extracted"

    monkeypatch.setattr(desk.extractor, "extract", extract)
    monkeypatch.setattr(desk, "judge", lambda candidates, tier: [True] * len(candidates))
    monkeypatch.setattr(service, "download", lambda url: (url.rsplit("/", 1)[-1].encode(), url, "text/plain"))
    client = TestClient(create_app(desk))
    for document in ("Issuer expands production", "Issuer adds capacity", "Issuer grows output"):
        trace = frames(client.post("/api/inject", data={"source": "Issuer", "url": "https://ril.com/" + document}))
        assert trace["verification"]["message"] == "1/2 verified, 1 dropped"
    assert trace["tiering"]["message"] == "Tier 1"
    updated = next(row for row in trace["forecast"]["after"] if row["ticker"] == "RELIANCE.NS")
    assert [nudge["points"] for nudge in updated["nudges"]] == [4, 4]
    assert .35 <= updated["probability"] <= .65
    repeat = frames(client.post("/api/inject", data={"source": "Alternate label", "url": "https://ril.com/Issuer adds capacity"}))
    assert repeat["forecast"]["message"] == "Previously processed evidence."
    assert client.get("/api/ledger").json()["chain_valid"]


@pytest.mark.parametrize("role", ["extract", "judge"])
def test_provider_failure_is_logged_redacted_and_excluded(desk, monkeypatch, caplog, role):
    article = "Reliance opened a new office."
    url = "https://www.ril.com/news/office"
    document = desk.store.put_document("Issuer", url, article)
    secret = "test-provider-secret-do-not-report"
    payload = {"error": {"message": f"Invalid schema for {secret}", "internal": "provider diagnostic marker"}}
    failure = errors.ClientError(400, payload, response=httpx.Response(400, json=payload))
    extract = SimpleNamespace(text=json.dumps({"claims": [{
        "ticker": "RELIANCE.NS", "direction": "positive",
        "evidence": {"claim": "Reliance expanded operations", "doc_id": document.id,
                     "quote": article, "span": [0, len(article)]},
    }]}), usage_metadata=None)
    provider = Mock()
    provider.models.generate_content.side_effect = [failure] if role == "extract" else [extract, failure]
    desk.extractor = Extractor(LLM(desk.store, provider="gemini", key=secret, client=provider))
    monkeypatch.setattr(service, "download", lambda _: (article.encode(), url, "text/plain"))

    response = TestClient(create_app(desk)).post("/api/inject", data={"source": "Issuer", "url": url})
    trace = frames(response)
    reason = (trace["extraction"]["message"] if role == "extract"
              else trace["verification"]["decisions"][0]["reason"])
    assert "HTTP 400: Provider rejected the request" in reason
    assert "Invalid schema" not in response.text
    assert "provider diagnostic marker" not in response.text
    assert "ClientError status=400" in caplog.text
    assert "provider diagnostic marker" not in caplog.text
    assert secret not in caplog.text and secret not in response.text
    assert trace["forecast"]["message"] == "LLM unavailable. Item excluded from forecasts."
    assert trace["forecast"]["before"] == trace["forecast"]["after"]
    assert trace["portfolio"]["before"] == trace["portfolio"]["after"]


def test_ledger_scores_completed_horizon_and_is_append_only(desk):
    start = date(2024, 1, 1)
    sessions = [(start + timedelta(days=day)).isoformat() for day in range(21)]
    stock = History(dict(zip(sessions, range(100, 121))), "test", "")
    benchmark = History(dict.fromkeys(sessions, 100.0), "test", "")
    forecast = Forecast(ticker="RELIANCE.NS", as_of=start, issued_at=datetime(2024, 1, 1, tzinfo=timezone.utc),
                        quant_probability=.55, probability=.6, history_source="test")
    with desk.store.connect() as db:
        desk.store.publish(db, forecast)
        desk.score(db, {forecast.ticker: stock}, History(dict(list(benchmark.closes.items())[:-1]), "test", ""))
        assert db.execute("SELECT COUNT(*) FROM forecast_events").fetchone()[0] == 1
        for _ in range(2):
            desk.score(db, {forecast.ticker: stock, BENCHMARK: benchmark}, benchmark)
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("DELETE FROM forecast_events")
    events = desk.store.events()
    score = json.loads(events[1]["payload"])
    assert score["end_date"] == sessions[-1] and score["brier"] == pytest.approx(.16)
    assert len(events) == 2 and valid_chain(events)
    events[1]["payload"] = "{}"
    assert not valid_chain(events)


def test_risk_and_source_checks():
    forecast = [Forecast(ticker=ticker, as_of=date(2024, 1, 1), issued_at=datetime.now(timezone.utc),
                         quant_probability=.6, probability=.6, history_source="test") for ticker in UNIVERSE]
    invested = optimize(forecast, .02)
    assert invested.cash == .15 and all(rule.passed for rule in invested.constraints)
    assert optimize(forecast, .10).cash == 1
    assert optimize(forecast, None).cash == 1
    assert tier_for("ril.com.evil.example") == 3
    assert scan(b"<html><!-- secret --><p>Visible</p></html>")[0] == "Visible"
    with pytest.raises(ValueError, match="public HTTP or HTTPS URL"):
        public_endpoint("https://127.0.0.1/")
