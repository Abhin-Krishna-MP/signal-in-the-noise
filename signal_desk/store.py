import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from .provenance import tier_for
from .schemas import Claim, Evidence, Forecast


def now():
    return datetime.now(timezone.utc)


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS documents (
                    id TEXT PRIMARY KEY, source TEXT NOT NULL, url TEXT, domain TEXT,
                    tier INTEGER NOT NULL, fetched_at TEXT NOT NULL, full_text TEXT NOT NULL,
                    content_hash TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS price_cache (
                    ticker TEXT PRIMARY KEY, fetched_at TEXT NOT NULL, payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS claim_observations (
                    doc_id TEXT NOT NULL, ticker TEXT NOT NULL, kind TEXT NOT NULL,
                    direction TEXT NOT NULL, event_date TEXT, event_reference TEXT, publisher TEXT,
                    tier INTEGER NOT NULL, fingerprint TEXT NOT NULL, observed_at TEXT NOT NULL,
                    PRIMARY KEY (doc_id, ticker, kind)
                );
                CREATE INDEX IF NOT EXISTS observations_recent ON claim_observations(ticker, observed_at);
                CREATE TABLE IF NOT EXISTS applied_market_events (
                    event_key TEXT PRIMARY KEY
                );
                CREATE TABLE IF NOT EXISTS llm_cache (
                    model TEXT NOT NULL, prompt_hash TEXT NOT NULL, payload TEXT NOT NULL,
                    PRIMARY KEY (model, prompt_hash)
                );
                CREATE TABLE IF NOT EXISTS forecast_events (
                    id INTEGER PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL,
                    previous_hash TEXT NOT NULL, event_hash TEXT UNIQUE NOT NULL
                );
                CREATE TABLE IF NOT EXISTS active_forecasts (
                    ticker TEXT PRIMARY KEY, event_id INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS evidence_processed (
                    doc_id TEXT PRIMARY KEY
                );
                CREATE TRIGGER IF NOT EXISTS forecast_no_update BEFORE UPDATE ON forecast_events
                BEGIN SELECT RAISE(ABORT, 'append-only ledger'); END;
                CREATE TRIGGER IF NOT EXISTS forecast_no_delete BEFORE DELETE ON forecast_events
                BEGIN SELECT RAISE(ABORT, 'append-only ledger'); END;
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=20)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def put_document(self, source, url, text):
        parsed = urlsplit(url) if url else None
        domain = (parsed.hostname if parsed and parsed.scheme == "https" and parsed.username is None
                  and parsed.password is None and parsed.port in (None, 443) else None)
        content_hash = digest(text)
        key = digest(json.dumps([url, content_hash]))
        with self.connect() as db:
            db.execute("INSERT OR IGNORE INTO documents VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       (key, source, url, domain, tier_for(domain), now().isoformat(), text, content_hash))
        return self.document(key)

    def document(self, doc_id):
        with self.connect() as db:
            row = db.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
        if row:
            return Evidence(id=row["id"], source=row["source"], url=row["url"], domain=row["domain"],
                            tier=tier_for(row["domain"]), fetched_at=row["fetched_at"], text=row["full_text"],
                            content_hash=row["content_hash"])

    def verify(self, claim: Claim):
        doc = self.document(claim.doc_id)
        start, end = claim.span
        return bool(doc and end <= len(doc.text) and doc.text[start:end] == claim.quote)

    def cached_prices(self, ticker):
        with self.connect() as db:
            row = db.execute("SELECT * FROM price_cache WHERE ticker = ?", (ticker,)).fetchone()
        if row:
            return datetime.fromisoformat(row["fetched_at"]), json.loads(row["payload"])

    def cache_prices(self, ticker, closes):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO price_cache VALUES (?, ?, ?)",
                       (ticker, now().isoformat(), json.dumps(closes)))

    def cached_completion(self, model, prompt_hash):
        with self.connect() as db:
            row = db.execute("SELECT payload FROM llm_cache WHERE model = ? AND prompt_hash = ?",
                             (model, prompt_hash)).fetchone()
        return row["payload"] if row else None

    def cache_completion(self, model, prompt_hash, payload):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO llm_cache VALUES (?, ?, ?)", (model, prompt_hash, payload))

    @staticmethod
    def append(db, kind, data):
        payload = json.dumps(data, sort_keys=True, separators=(",", ":"))
        row = db.execute("SELECT event_hash FROM forecast_events ORDER BY id DESC LIMIT 1").fetchone()
        previous = row[0] if row else "0" * 64
        event_hash = digest(json.dumps([previous, kind, payload], separators=(",", ":")))
        return db.execute("INSERT INTO forecast_events(kind,payload,previous_hash,event_hash) VALUES (?,?,?,?)",
                          (kind, payload, previous, event_hash)).lastrowid

    def events(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute("SELECT * FROM forecast_events ORDER BY id")]

    def active(self, db):
        return {row["ticker"]: Forecast.model_validate_json(row["payload"]) for row in db.execute("""
            SELECT a.ticker, e.payload FROM active_forecasts a JOIN forecast_events e ON a.event_id=e.id
        """)}

    def publish(self, db, forecast):
        event_id = self.append(db, "forecast", forecast.model_dump(mode="json"))
        db.execute("INSERT OR REPLACE INTO active_forecasts VALUES (?, ?)", (forecast.ticker, event_id))

    def activate_on_date(self, db, ticker, day):
        row = db.execute("""
            SELECT id FROM forecast_events
            WHERE kind = 'forecast'
              AND json_extract(payload, '$.ticker') = ?
              AND json_extract(payload, '$.as_of') = ?
            ORDER BY id DESC LIMIT 1
        """, (ticker, day)).fetchone()
        if row:
            db.execute("INSERT OR REPLACE INTO active_forecasts VALUES (?, ?)", (ticker, row["id"]))
        return row is not None


def valid_chain(events):
    previous = "0" * 64
    for row in events:
        expected = digest(json.dumps([previous, row["kind"], row["payload"]], separators=(",", ":")))
        if row["previous_hash"] != previous or row["event_hash"] != expected:
            return False
        previous = expected
    return True
