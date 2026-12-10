import json
import logging
import math
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime, time as wall_time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yfinance as yf

from .store import now

LOG = logging.getLogger(__name__)
BENCHMARK = "^NSEI"
INDIA = ZoneInfo("Asia/Kolkata")
LIVE_SOURCE = "Yahoo Finance"
CACHE_SOURCE = "Yahoo Finance cache"
STALE_CACHE_SOURCE = "Stale Yahoo Finance cache"
SNAPSHOT_SOURCE = "Historical snapshot"
MIN_HISTORY = 80
MAX_REFRESH_AGE = timedelta(minutes=30)
UNIVERSE = {
    "RELIANCE.NS": "Energy", "ONGC.NS": "Energy",
    "TCS.NS": "Technology", "INFY.NS": "Technology", "HCLTECH.NS": "Technology",
    "HDFCBANK.NS": "Financials", "ICICIBANK.NS": "Financials", "AXISBANK.NS": "Financials",
    "ITC.NS": "Consumer staples", "HINDUNILVR.NS": "Consumer staples",
    "TATASTEEL.NS": "Metals", "JSWSTEEL.NS": "Metals",
    "SUNPHARMA.NS": "Healthcare", "CIPLA.NS": "Healthcare", "MARUTI.NS": "Automotive",
}


@dataclass
class History:
    closes: dict[str, float]
    source: str
    fetched_at: str
    url: str | None = None

    @property
    def last_date(self):
        return date.fromisoformat(max(self.closes))

    @property
    def badge(self):
        day = self.last_date
        if self.source == SNAPSHOT_SOURCE:
            return f"SNAPSHOT as of {day}"
        instant = now()
        if day == instant.astimezone(INDIA).date():
            return "LIVE"
        if self.source == LIVE_SOURCE and len(self.closes) >= MIN_HISTORY:
            age = instant - datetime.fromisoformat(self.fetched_at)
            if timedelta(0) <= age < min(cache_ttl(instant), MAX_REFRESH_AGE):
                return "LIVE"
        return f"DELAYED, as of {day}"


def cache_ttl(instant):
    india = instant.astimezone(INDIA)
    if india.weekday() < 5 and wall_time(9, 15) <= india.time() < wall_time(15, 30):
        return timedelta(minutes=15)
    return timedelta(hours=6)


def completed_session_cutoff(instant):
    india = instant.astimezone(INDIA)
    return india.date() - timedelta(days=int(india.time() < wall_time(16)))


def validate_closes(closes):
    if not isinstance(closes, dict) or not closes:
        raise ValueError("missing or empty closes")
    for day, price in closes.items():
        if date.fromisoformat(day).isoformat() != day:
            raise ValueError("noncanonical close date")
        if type(price) not in (int, float) or not math.isfinite(price) or price <= 0:
            raise ValueError("close must be a finite positive number")


class Yahoo:
    def __init__(self, request_interval=0.65):
        self.request_interval = request_interval
        self.lock = threading.Lock()
        self.last_request = 0.0

    def request(self, operation):
        with self.lock:
            time.sleep(max(0, self.request_interval - (time.monotonic() - self.last_request)))
            try:
                return operation()
            finally:
                self.last_request = time.monotonic()

    def history(self, ticker):
        def fetch():
            frame = yf.Ticker(ticker).history(period="3y", auto_adjust=True, timeout=8, raise_errors=True)
            cutoff = completed_session_cutoff(now())
            return {day.date().isoformat(): float(price) for day, price in frame["Close"].dropna().items()
                    if day.date() <= cutoff and price > 0}
        return self.request(fetch)

    def news(self, ticker):
        return self.request(lambda: yf.Ticker(ticker).get_news(count=4))


class Market:
    def __init__(self, store, directory: str, offline=False, provider=None):
        self.store = store
        self.directory = Path(directory)
        self.offline = offline
        if provider is None and not offline:
            yf.set_tz_cache_location(str(store.path.parent / "yfinance"))
        self.provider = provider or Yahoo()

    def snapshot(self, ticker):
        path = self.directory / f"{ticker}.json"
        try:
            snapshot = json.loads(path.read_text())
            closes = snapshot["closes"]
            validate_closes(closes)
            as_of = snapshot["as_of"]
            datetime.fromisoformat(as_of)
            url = snapshot.get("url")
            if url is not None and not isinstance(url, str):
                raise ValueError("invalid snapshot URL")
            return History(closes, SNAPSHOT_SOURCE, as_of, url)
        except FileNotFoundError:
            LOG.warning("Snapshot missing for %s at %s", ticker, path)
        except (OSError, ValueError, TypeError, KeyError, OverflowError) as exc:
            LOG.warning("Snapshot invalid for %s at %s (%s: %s)", ticker, path, type(exc).__name__, exc)

    def histories(self):
        histories = {}
        for ticker in [BENCHMARK, *UNIVERSE]:
            if not self.offline:
                try:
                    closes = self.provider.history(ticker)
                    validate_closes(closes)
                    if len(closes) < MIN_HISTORY:
                        raise ValueError("Insufficient live history")
                except Exception as exc:
                    LOG.warning("Live fetch failed for %s (%s: %s)", ticker, type(exc).__name__, exc)
                else:
                    try:
                        self.store.cache_prices(ticker, closes)
                    except sqlite3.Error as exc:
                        LOG.warning("Cache write failed for %s (%s)", ticker, exc)
                    histories[ticker] = History(closes, LIVE_SOURCE, now().isoformat())
                    continue

            try:
                cache = self.store.cached_prices(ticker)
                if cache is None:
                    LOG.info("Cache miss for %s", ticker)
                else:
                    fetched_at, closes = cache
                    validate_closes(closes)
                    instant = now()
                    source = CACHE_SOURCE if instant - fetched_at < cache_ttl(instant) else STALE_CACHE_SOURCE
                    histories[ticker] = History(closes, source, fetched_at.isoformat())
                    continue
            except (sqlite3.Error, ValueError, TypeError, OverflowError) as exc:
                LOG.warning("Cache unavailable for %s (%s: %s)", ticker, type(exc).__name__, exc)

            snapshot = self.snapshot(ticker)
            if snapshot:
                histories[ticker] = snapshot
                LOG.info("Using snapshot for %s through %s", ticker, snapshot.last_date)
            else:
                LOG.warning("Skipping price history for %s because no source supplied usable closes", ticker)
        return histories

    def news_documents(self, ticker):
        if self.offline:
            return []
        try:
            records = self.provider.news(ticker)
        except Exception as exc:
            LOG.warning("Live news unavailable for %s (%s)", ticker, type(exc).__name__)
            return []
        documents = []
        for row in records:
            content = row.get("content", {})
            url = (content.get("canonicalUrl") or {}).get("url")
            text = "\n".join(filter(None, (content.get("title"), content.get("summary"))))
            if url and url.startswith("https://") and text:
                documents.append(self.store.put_document("Yahoo Finance news excerpt", url, text))
        return documents


def common_prices(stock, benchmark):
    latest_common = max(stock.closes.keys() & benchmark.closes.keys(), default="")
    dates = sorted(day for day in benchmark.closes if day <= latest_common)
    # A missing stock session breaks a window measured in benchmark sessions.
    days = []
    for day in dates:
        if day in stock.closes:
            days.append(day)
        else:
            days = []
    return days, [stock.closes[day] for day in days], [benchmark.closes[day] for day in days]


def portfolio_reference(benchmark):
    days = sorted(benchmark.closes)
    prices = [benchmark.closes[day] for day in days[-60:]]
    return round(1 - prices[-1] / max(prices), 6) if len(prices) >= 20 else None
