import json
from datetime import date, datetime, timedelta, timezone
from unittest.mock import Mock

import pandas as pd
import pytest

from scripts import refresh_snapshots as refresh
from signal_desk import market
from signal_desk.store import Store

INSTANT = datetime(2026, 12, 9, 5, tzinfo=timezone.utc)  # 10:30 IST
STOCK = "RELIANCE.NS"


def test_history_falls_back_per_ticker(tmp_path, monkeypatch):
    monkeypatch.setattr(market, "now", lambda: INSTANT)
    monkeypatch.setattr(market, "UNIVERSE", {STOCK: "Energy"})
    store = Store(tmp_path / "test.sqlite3")
    provider = Mock()
    live = {(INSTANT.date() - timedelta(days=n)).isoformat(): 100.0 for n in range(80)}
    fresh = {"2026-12-07": 98.0}
    stale = {"2026-12-06": 97.0}
    snapshot = {"as_of": "2026-12-08", "closes": {"2026-12-08": 99.0}}
    for ticker in (market.BENCHMARK, STOCK):
        (tmp_path / f"{ticker}.json").write_text(json.dumps(snapshot))
    provider.history.side_effect = [RuntimeError("benchmark unavailable"), live]

    def cache(ticker, age, closes):
        with store.connect() as db:
            db.execute("INSERT OR REPLACE INTO price_cache VALUES (?, ?, ?)",
                       (ticker, (INSTANT - age).isoformat(), json.dumps(closes)))

    cache(market.BENCHMARK, timedelta(minutes=14), fresh)
    cache(STOCK, timedelta(minutes=14), fresh)
    desk_market = market.Market(store, tmp_path, provider=provider)
    histories = desk_market.histories()
    assert histories[market.BENCHMARK].source == market.CACHE_SOURCE
    assert histories[market.BENCHMARK].closes == fresh
    assert histories[STOCK].source == market.LIVE_SOURCE
    assert histories[STOCK].closes == store.cached_prices(STOCK)[1] == live

    cache(STOCK, timedelta(minutes=15), stale)
    with store.connect() as db:
        db.execute("DELETE FROM price_cache WHERE ticker = ?", (market.BENCHMARK,))
    provider.history.reset_mock()
    desk_market.offline = True
    histories = desk_market.histories()
    provider.history.assert_not_called()
    assert histories[STOCK].source == market.STALE_CACHE_SOURCE
    assert histories[STOCK].closes == stale
    assert histories[STOCK].badge == "DELAYED, as of 2026-12-06"
    assert histories[market.BENCHMARK].closes == snapshot["closes"]
    assert histories[market.BENCHMARK].badge == "SNAPSHOT as of 2026-12-08"


def test_failed_live_stock_fetch_uses_snapshot(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(market, "UNIVERSE", {STOCK: "Energy"})
    store = Store(tmp_path / "test.sqlite3")
    live = {(INSTANT.date() - timedelta(days=n)).isoformat(): 100.0 for n in range(80)}
    snapshot = {"as_of": "2026-12-08", "closes": {"2026-12-08": 99.0}}
    (tmp_path / f"{STOCK}.json").write_text(json.dumps(snapshot))
    provider = Mock()
    provider.history.side_effect = [live, RuntimeError("rate limited")]

    with caplog.at_level("INFO", logger=market.__name__):
        histories = market.Market(store, tmp_path, provider=provider).histories()

    assert histories[market.BENCHMARK].source == market.LIVE_SOURCE
    assert histories[STOCK].source == market.SNAPSHOT_SOURCE
    assert histories[STOCK].closes == snapshot["closes"]
    assert f"Live fetch failed for {STOCK} (RuntimeError: rate limited)" in caplog.text
    assert f"Cache miss for {STOCK}" in caplog.text


@pytest.mark.parametrize(("source", "last_day", "length", "minutes_ago", "expected"), [
    (market.LIVE_SOURCE, "2026-12-08", 80, 1, "LIVE"),
    (market.LIVE_SOURCE, "2026-12-08", 80, 15, "DELAYED, as of 2026-12-08"),
    (market.LIVE_SOURCE, "2026-12-08", 79, 1, "DELAYED, as of 2026-12-08"),
    (market.CACHE_SOURCE, "2026-12-08", 80, 1, "DELAYED, as of 2026-12-08"),
    (market.STALE_CACHE_SOURCE, "2026-12-09", 80, 20, "LIVE"),
    (market.SNAPSHOT_SOURCE, "2026-12-08", 80, 1, "SNAPSHOT as of 2026-12-08"),
])
def test_history_badge_uses_last_bar_and_fresh_full_fetch(monkeypatch, source, last_day, length, minutes_ago, expected):
    monkeypatch.setattr(market, "now", lambda: INSTANT)
    last_date = date.fromisoformat(last_day)
    closes = {(last_date - timedelta(days=n)).isoformat(): 100.0 for n in range(length)}
    fetched_at = (INSTANT - timedelta(minutes=minutes_ago)).isoformat()
    assert market.History(closes, source, fetched_at).badge == expected


@pytest.mark.parametrize(("hour", "minute", "minutes"), [(3, 44, 360), (3, 45, 15), (10, 0, 360)])
def test_cache_ttl_in_india(hour, minute, minutes):
    assert market.cache_ttl(INSTANT.replace(hour=hour, minute=minute)) == timedelta(minutes=minutes)
    assert market.cache_ttl(INSTANT + timedelta(days=3)) == timedelta(hours=6)


def prices(day, **extra):
    return pd.DataFrame({"Close": [100.0], **extra}, index=pd.to_datetime([day]))


def test_snapshot_validator_accepts_a_close_exactly_seven_days_old():
    assert refresh.validate_snapshot(prices("2026-12-02"), date(2026, 12, 9)) == {"2026-12-02": 100.0}


@pytest.mark.parametrize(("frame", "message"), [
    (pd.DataFrame(), "empty"),
    (prices("2026-12-01"), "more than 7 days"),
    (prices("2026-12-10"), "future date"),
    (prices("2026-12-08", Volume=[None]), "NaN-only"),
    (prices("2026-12-08").assign(Close=float("inf")), "invalid close"),
])
def test_snapshot_validator_rejects_invalid_download(frame, message):
    with pytest.raises(ValueError, match=message):
        refresh.validate_snapshot(frame, date(2026, 12, 9))


def test_logged_rate_limit_retries_then_falls_back(monkeypatch):
    def limited_download(*args, **options):
        refresh.logging.getLogger("yfinance").error("YFRateLimitError: Too Many Requests")
        return pd.DataFrame()

    download = Mock(side_effect=limited_download)
    ticker = Mock()
    ticker.history.return_value = prices("2026-12-08")
    sleep = Mock()
    monkeypatch.setattr(refresh.yf, "download", download)
    monkeypatch.setattr(refresh.yf, "Ticker", lambda symbol: ticker)
    monkeypatch.setattr(refresh.time, "sleep", sleep)
    monkeypatch.setattr(refresh, "now", lambda: INSTANT)

    assert refresh.fetch_snapshot(STOCK, lambda operation: operation()) == {
        "as_of": INSTANT.isoformat(), "source": "yfinance", "closes": {"2026-12-08": 100.0},
    }
    assert download.call_count == 3
    assert [call.args[0] for call in sleep.call_args_list] == [2, 4]
    ticker.history.assert_called_once()


def test_failed_refresh_preserves_existing_snapshot(tmp_path, monkeypatch, capsys):
    existing = tmp_path / f"{STOCK}.json"
    existing.write_text('{"as_of":"2026-12-08","closes":{"2026-12-08":100}}')
    before = existing.read_bytes()
    monkeypatch.setattr(refresh, "UNIVERSE", {STOCK: "Energy"})
    monkeypatch.setattr(refresh.sys, "argv", ["refresh_snapshots.py", "--output", str(tmp_path)])
    monkeypatch.setattr(refresh, "fetch_snapshot", Mock(side_effect=ValueError("empty download")))
    assert refresh.main() == 1
    assert existing.read_bytes() == before
    assert not (tmp_path / f"{market.BENCHMARK}.json").exists()
    assert capsys.readouterr().out.count("FAILED") == 2


def test_refresh_preserves_snapshot_when_download_loses_latest_close(tmp_path, monkeypatch, capsys):
    existing = tmp_path / f"{STOCK}.json"
    previous = '{"as_of":"2026-12-09","closes":{"2026-12-09":100}}'
    existing.write_text(previous)
    older = {"as_of": "2026-12-10", "closes": {"2026-12-08": 99.0}}
    monkeypatch.setattr(refresh, "UNIVERSE", {STOCK: "Energy"})
    monkeypatch.setattr(refresh.sys, "argv", ["refresh_snapshots.py", "--output", str(tmp_path)])
    monkeypatch.setattr(refresh, "fetch_snapshot", Mock(return_value=older))

    assert refresh.main() == 1
    assert existing.read_text() == previous
    assert "download ends on 2026-12-08; existing snapshot ends on 2026-12-09" in capsys.readouterr().err
