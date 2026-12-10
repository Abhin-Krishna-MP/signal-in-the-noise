"""Refresh the checked-in price snapshot format from Yahoo Finance."""

import argparse
import json
import logging
import math
import sys
import time
from datetime import date
from pathlib import Path
from tempfile import NamedTemporaryFile

import yfinance as yf
from yfinance.exceptions import YFRateLimitError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from signal_desk.market import BENCHMARK, INDIA, UNIVERSE, Market, Yahoo, completed_session_cutoff
from signal_desk.store import now


def validate_snapshot(frame, today, cutoff=None):
    """Return valid dated closes, rejecting empty, stale, or unusable downloads."""
    if frame is None or frame.empty:
        raise ValueError("empty download")
    if frame.isna().all().any():
        raise ValueError("download contains a NaN-only column")
    if "Close" not in frame.columns:
        raise ValueError("download is missing Close")

    closes = {}
    for timestamp, value in frame["Close"].dropna().items():
        if timestamp != timestamp:
            raise ValueError("download contains an invalid date")
        day = timestamp.date()
        if day > today:
            raise ValueError("download contains a future date")
        if cutoff is None or day <= cutoff:
            price = float(value)
            if not math.isfinite(price) or price <= 0:
                raise ValueError("download contains an invalid close")
            closes[day.isoformat()] = price

    if not closes:
        raise ValueError("download contains no completed closes")
    if (today - date.fromisoformat(max(closes))).days > 7:
        raise ValueError("last close is more than 7 days old")
    return dict(sorted(closes.items()))


class DownloadRateLimit(logging.Handler):
    """yf.download can log a rate limit and return an empty frame."""

    def __init__(self):
        super().__init__(logging.ERROR)
        self.limited = False

    def emit(self, record):
        message = record.getMessage().lower()
        if "rate limit" in message or "ratelimit" in message or "too many requests" in message:
            self.limited = True


def download(ticker, options):
    logger = logging.getLogger("yfinance")
    handler = DownloadRateLimit()
    logger.addHandler(handler)
    try:
        frame = yf.download(ticker, **options, threads=False, progress=False, multi_level_index=False)
    finally:
        logger.removeHandler(handler)
    if handler.limited:
        raise YFRateLimitError()
    return frame


def fetch_snapshot(ticker, request):
    options = {"period": "2y", "interval": "1d", "auto_adjust": True, "timeout": 10}

    def fetch(operation):
        for attempt in range(3):
            try:
                frame = request(operation)
            except YFRateLimitError:
                if attempt == 2:
                    raise
                time.sleep(2 ** (attempt + 1))
            else:
                fetched_at = now()
                closes = validate_snapshot(frame, fetched_at.astimezone(INDIA).date(),
                                           completed_session_cutoff(fetched_at))
                return {"as_of": fetched_at.isoformat(), "source": "yfinance", "closes": closes}

    try:
        return fetch(lambda: download(ticker, options))
    except Exception as exc:
        print(f"{ticker}: download failed ({exc}); trying history", file=sys.stderr)
        return fetch(lambda: yf.Ticker(ticker).history(**options, raise_errors=True))


def write_snapshot(path, snapshot):
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
    try:
        temporary.write_text(json.dumps(snapshot, separators=(",", ":"), allow_nan=False) + "\n", encoding="utf-8")
        temporary.chmod(0o644)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("data/prices"))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    yf.set_tz_cache_location(".runtime/yfinance")
    yahoo = Yahoo(request_interval=1.5)
    market = Market(None, args.output, offline=True)
    rows = []
    for ticker in [*UNIVERSE, BENCHMARK]:
        try:
            snapshot = fetch_snapshot(ticker, yahoo.request)
            path = args.output / f"{ticker}.json"
            previous = market.snapshot(ticker) if path.exists() else None
            latest = max(snapshot["closes"])
            if previous and latest < previous.last_date.isoformat():
                raise ValueError(f"download ends on {latest}; existing snapshot ends on {previous.last_date}")
            write_snapshot(path, snapshot)
        except Exception as exc:
            print(f"{ticker}: refresh failed ({exc})", file=sys.stderr)
            rows.append((ticker, "-", "-", "FAILED"))
        else:
            closes = snapshot["closes"]
            rows.append((ticker, len(closes), max(closes), "OK"))
    print(f"{'Ticker':<16} {'Rows':>5} {'Last date':<10} Status")
    for ticker, count, day, status in rows:
        print(f"{ticker:<16} {count:>5} {day:<10} {status}")
    return int(any(row[-1] == "FAILED" for row in rows))


if __name__ == "__main__":
    sys.exit(main())
