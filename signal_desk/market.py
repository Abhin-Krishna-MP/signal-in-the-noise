import json
import logging
import threading
import time
from dataclasses import dataclass
from datetime import time as wall_time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yfinance as yf

from .store import now

LOG = logging.getLogger(__name__)
BENCHMARK = "^NSEI"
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


class Yahoo:
    def __init__(self):
        self.lock = threading.Lock()
        self.last_request = 0.0

    def request(self, operation):
        with self.lock:
            time.sleep(max(0, 0.65 - (time.monotonic() - self.last_request)))
            try:
                return operation()
            finally:
                self.last_request = time.monotonic()

    def history(self, ticker):
        def fetch():
            frame = yf.Ticker(ticker).history(period="3y", auto_adjust=True, timeout=8, raise_errors=True)
            india = now().astimezone(ZoneInfo("Asia/Kolkata"))
            cutoff = india.date() - timedelta(days=int(india.time() < wall_time(16)))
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
        if provider is None:
            yf.set_tz_cache_location(str(store.path.parent / "yfinance"))
        self.provider = provider or Yahoo()

    def snapshot(self, ticker):
        path = self.directory / f"{ticker}.json"
        if path.is_file():
            snapshot = json.loads(path.read_text())
            return History(snapshot["closes"], "Historical snapshot", snapshot["as_of"], snapshot.get("url"))

    def histories(self):
        histories = {}
        live = not self.offline
        for ticker in [BENCHMARK, *UNIVERSE]:
            cache = self.store.cached_prices(ticker)
            if cache and now() - cache[0] < timedelta(hours=6):
                history = History(cache[1], "Yahoo Finance cache", cache[0].isoformat())
            else:
                history = None
                if live:
                    try:
                        closes = self.provider.history(ticker)
                        if len(closes) < 80:
                            raise ValueError("Insufficient live history")
                        self.store.cache_prices(ticker, closes)
                        history = History(closes, "Yahoo Finance", now().isoformat())
                    except Exception as exc:
                        LOG.warning("Live history unavailable for %s (%s)", ticker, type(exc).__name__)
                        if ticker == BENCHMARK:
                            live = False
                snap = self.snapshot(ticker)
                if not history and cache and (not snap or max(cache[1]) >= max(snap.closes)):
                    history = History(cache[1], "Stale Yahoo Finance cache", cache[0].isoformat())
                history = history or snap
            if history:
                histories[ticker] = history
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
    dates = sorted(benchmark.closes)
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
