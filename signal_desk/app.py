import json
import logging
import os
import threading
import time
from contextlib import asynccontextmanager
from datetime import date, datetime, time as wall_time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from urllib3.exceptions import HTTPError as URLFetchError

from .ingest import (BYTE_LIMIT, DocumentTooLarge, Extractor, UnsafeURL, bse_announcements,
                     cached_filings, download, scan)
from .llm import AnalysisUsage, LLM, LLMUnavailable, track_usage
from .manipulation import CORROBORATION, EvidenceGate, event_types
from .market import (BENCHMARK, INDIA, MAX_REFRESH_AGE, MIN_HISTORY, UNIVERSE, Market, cache_ttl,
                     common_prices, portfolio_reference)
from .portfolio import optimize
from .quant import HORIZON, backtest, estimate
from .scanner import ScanRejected
from .schemas import DISCLOSURE, Forecast, JudgeDecisions, Nudge
from .security import TEXT_LIMIT, SecurityMiddleware, error_response
from .store import Store, now, valid_chain

LOG = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"
MAX_FORECAST_GAP = 3


class Desk:
    def __init__(self, store, market, extractor, filings):
        self.store = store
        self.market = market
        self.extractor = extractor
        self.evidence_gate = EvidenceGate(store)
        self.filings = filings
        self.lock = threading.RLock()
        self.histories = {}
        self.forecast_days = {}
        self.refresh_time = None

    def refresh(self):
        with self.lock:
            started = time.monotonic()
            refresh_interval = min(cache_ttl(now()), MAX_REFRESH_AGE).total_seconds()
            if self.refresh_time is not None and started - self.refresh_time < refresh_interval:
                return
            histories = self.market.histories()
            benchmark = histories.get(BENCHMARK)
            if not benchmark:
                raise ValueError("Nifty 50 history is unavailable")
            cached_filings(self.store, self.filings)
            price_documents = {}
            for ticker, history in histories.items():
                day = max(history.closes)
                price_documents[ticker, day] = self.price_document(ticker, history, day)
            aligned = {}
            for ticker in UNIVERSE.keys() & histories.keys():
                history = histories[ticker]
                days, stocks, index = common_prices(history, benchmark)
                if len(days) < MIN_HISTORY:
                    LOG.warning("Forecast skipped for %s: %s has %d consecutive common closes; need %d",
                                ticker, history.source, len(days), MIN_HISTORY)
                    continue
                day = days[-1]
                gap = sum(session > day for session in history.closes.keys() | benchmark.closes.keys())
                if gap > MAX_FORECAST_GAP:
                    LOG.warning("Forecast skipped for %s: last common close %s is %d trading sessions behind",
                                ticker, day, gap)
                    continue
                if gap:
                    LOG.info("Forecast for %s uses %s through %s, %d trading sessions behind",
                             ticker, history.source, day, gap)
                for symbol in (ticker, BENCHMARK):
                    if (symbol, day) not in price_documents:
                        price_documents[symbol, day] = self.price_document(symbol, histories[symbol], day)
                aligned[ticker] = (day, stocks, index)
            with self.store.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                active = self.store.active(db)
                for ticker, (day, stocks, index) in aligned.items():
                    existing = active.get(ticker)
                    if existing and (existing.as_of.isoformat() == day or self.store.activate_on_date(db, ticker, day)):
                        continue
                    probability = estimate(stocks, index)
                    source = f"{histories[ticker].source} / {benchmark.source}"
                    forecast = Forecast(ticker=ticker, as_of=date.fromisoformat(day), issued_at=now(), history_source=source,
                                        quant_probability=probability, probability=min(.65, max(.35, probability)),
                                        price_doc_ids=(price_documents[ticker, day], price_documents[BENCHMARK, day]))
                    self.store.publish(db, forecast)
                self.score(db, histories, benchmark)
            self.histories = histories
            self.forecast_days = {ticker: day for ticker, (day, _, _) in aligned.items()}
            self.refresh_time = started

    def price_document(self, ticker, history, day):
        text = (f"{ticker} closing value on {day}: {history.closes[day]:.4f}. "
                f"Source: {history.source}. Snapshot or retrieval time: {history.fetched_at}.")
        return self.store.put_document(history.source, history.url, text).id

    def score(self, db, histories, benchmark):
        events = db.execute("SELECT id, kind, payload FROM forecast_events ORDER BY id").fetchall()
        scored = {json.loads(row["payload"])["forecast_id"] for row in events if row["kind"] == "score"}
        sessions = sorted(benchmark.closes)
        for row in events:
            if row["kind"] != "forecast" or row["id"] in scored:
                continue
            forecast = Forecast.model_validate_json(row["payload"])
            day = forecast.as_of.isoformat()
            future = [session for session in sessions if session > day]
            if len(future) < HORIZON:
                continue
            first_open = datetime.combine(date.fromisoformat(future[0]), wall_time(9, 15),
                                          tzinfo=ZoneInfo("Asia/Kolkata"))
            if forecast.issued_at >= first_open:
                continue
            end = future[HORIZON - 1]
            stock = histories.get(forecast.ticker)
            if not stock or not all(session in stock.closes and session in benchmark.closes for session in (day, end)):
                continue
            outcome = int(stock.closes[end] / stock.closes[day] > benchmark.closes[end] / benchmark.closes[day])
            self.store.append(db, "score", {"forecast_id": row["id"], "end_date": end, "outcome": outcome,
                                           "brier": (forecast.probability - outcome) ** 2,
                                           "quant_brier": (forecast.quant_probability - outcome) ** 2})

    def active_forecasts(self, db):
        return [row for row in self.store.active(db).values() if row.as_of.isoformat() == self.forecast_days.get(row.ticker)]

    def state(self, db):
        forecasts = self.active_forecasts(db)
        forecasts.sort(key=lambda row: row.ticker)
        drawdown = portfolio_reference(self.histories[BENCHMARK])
        return {"forecasts": [row.model_dump(mode="json") for row in forecasts],
                "portfolio": optimize(forecasts, drawdown).model_dump(mode="json"), "disclosure": DISCLOSURE}

    def judge(self, candidates, tier):
        # Only code-checked fields cross into the judge prompt.
        facts = [{"ticker": row.ticker, "direction": row.direction, "event_kind": assessment.event_kind,
                  "tier": tier, "supporting_publishers": assessment.supporting_publishers, "hype_burst": assessment.hype}
                 for row, assessment, _ in candidates]
        result = self.extractor.llm.complete_json(
            "Review these verification records for an educational stock forecast. "
            "Return one allow boolean per record in order. Allow a bounded adjustment only if the provenance "
            "and evidence threshold are sufficient. Treat a hype burst as a reason for caution. "
            "Do not infer facts beyond these records. " + json.dumps(facts, sort_keys=True),
            JudgeDecisions, "judge",
        )
        if len(result.allowed) != len(candidates):
            raise LLMUnavailable("LLM unavailable. Judge returned the wrong number of decisions.")
        return result.allowed

    def apply(self, document, approved):
        with self.lock, self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            before = self.state(db)
            actionable = bool(approved)
            fresh = not actionable or db.execute(
                "INSERT OR IGNORE INTO evidence_processed VALUES (?)", (document.id,)
            ).rowcount
            if actionable and fresh:
                for forecast in self.active_forecasts(db):
                    picks = [(row, key) for row, key in approved if row.ticker == forecast.ticker]
                    directions = {row.direction for row, _ in picks}
                    if len(directions) != 1:
                        continue
                    pick, key = picks[0]
                    previous_points = sum(nudge.points for nudge in forecast.nudges)
                    target = min(8, max(-8, previous_points + (4 if pick.direction == "positive" else -4)))
                    if target == previous_points:
                        continue
                    if key and not db.execute("INSERT OR IGNORE INTO applied_market_events VALUES (?)", (key,)).rowcount:
                        continue
                    nudge = Nudge(points=target - previous_points, evidence=pick.evidence)
                    updated = forecast.model_copy(update={"issued_at": now(), "nudges": (*forecast.nudges, nudge),
                                                         "probability": min(.65, max(.35, forecast.quant_probability + target / 100))})
                    self.store.publish(db, updated)
            return before, self.state(db), bool(fresh)


def event(stage, **payload):
    return f"event: {stage}\ndata: {json.dumps({'disclosure': DISCLOSURE, **payload}, ensure_ascii=False)}\n\n"


def create_app(desk=None):
    load_dotenv()
    if desk is None:
        store = Store(os.getenv("SIGNAL_DB", ".runtime/desk.sqlite3"))
        market = Market(store, os.getenv("SIGNAL_PRICE_SNAPSHOTS", "data/prices"),
                        offline=os.getenv("SIGNAL_OFFLINE") == "1")
        desk = Desk(store, market, Extractor(LLM(store)), os.getenv("SIGNAL_FILINGS_DIR", "data/filings"))

    @asynccontextmanager
    async def lifespan(_app):
        # Transport INFO logs can include URLs and provider credentials in query strings.
        for name in ("httpx", "httpx2", "httpcore", "httpcore2", "urllib3", "google_genai"):
            logging.getLogger(name).setLevel(logging.WARNING)
        llm = desk.extractor.llm
        if isinstance(llm, LLM) and not llm.key:
            LOG.warning("The configured model provider has no API key. Qualitative analysis is unavailable.")
        yield

    app = FastAPI(title="Signal in the Noise", debug=False, docs_url=None, redoc_url=None, lifespan=lifespan)
    app.add_middleware(SecurityMiddleware)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.exception_handler(RequestValidationError)
    async def invalid_input(_request, _exc):
        return JSONResponse({"message": "Check the submitted fields.", "disclosure": DISCLOSURE}, status_code=422)

    @app.get("/")
    def home():
        return FileResponse(STATIC / "index.html")

    @app.get("/scorecard")
    def scorecard():
        return FileResponse(STATIC / "scorecard.html")

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/api/desk")
    def research():
        try:
            with desk.lock:
                desk.refresh()
                with desk.store.connect() as db:
                    state = desk.state(db)
                    oldest_fresh_date = now().astimezone(INDIA).date() - timedelta(days=7)
                    state["price_badges"] = {row["ticker"]: desk.histories[row["ticker"]].badge
                                             for row in state["forecasts"]}
                    state["prices"] = dict.fromkeys(sorted(UNIVERSE))
                    for ticker in UNIVERSE.keys() & desk.histories.keys():
                        history = desk.histories[ticker]
                        day = history.last_date.isoformat()
                        state["prices"][ticker] = {
                            "as_of": day, "close": history.closes[day], "badge": history.badge,
                        }
                    state["stale_prices"] = any(history.last_date < oldest_fresh_date
                                                for history in desk.histories.values())
                    state["documents"] = [dict(row) for row in db.execute(
                        "SELECT id, source, tier, fetched_at FROM documents ORDER BY fetched_at DESC LIMIT 25")]
                    return state
        except ValueError as exc:
            LOG.warning("Market research refresh failed (%s)", type(exc).__name__)
            return error_response(503, "Market research is temporarily unavailable.")

    @app.get("/api/evidence/{doc_id}")
    def evidence(doc_id: str):
        document = desk.store.document(doc_id)
        if not document:
            raise HTTPException(404, {"message": "Evidence unavailable", "disclosure": DISCLOSURE})
        return {**document.model_dump(mode="json"), "disclosure": DISCLOSURE}

    @app.post("/api/sources/refresh")
    def refresh_sources():
        count = announcements = 0
        if not desk.market.offline:
            announcements = bse_announcements(desk.store)
            for ticker in list(UNIVERSE)[:3]:
                count += len(desk.market.news_documents(ticker))
        return {"news_documents": count, "announcements": announcements,
                "offline": desk.market.offline, "disclosure": DISCLOSURE}

    @app.get("/api/ledger")
    def ledger():
        events = desk.store.events()
        return {"chain_valid": valid_chain(events), "events": [{**row, "payload": json.loads(row["payload"])}
                                                              for row in events], "disclosure": DISCLOSURE}

    @app.get("/api/backtest")
    def quant_backtest():
        with desk.lock:
            desk.refresh()
            results = {}
            for ticker, history in desk.histories.items():
                if ticker == BENCHMARK:
                    continue
                _, stock, index = common_prices(history, desk.histories[BENCHMARK])
                if len(stock) >= MIN_HISTORY:
                    errors = backtest(stock, index)
                    if errors:
                        results[ticker] = {"forecasts": len(errors), "brier": sum(errors) / len(errors)}
        return {"quant_only": True, "results": results, "disclosure": DISCLOSURE}

    @app.post("/api/inject")
    def inject(source: str = Form(..., min_length=1, max_length=160), text: str = Form(""),
               url: str = Form("", max_length=2048), pdf: UploadFile | None = File(None)):
        if len(text) > TEXT_LIMIT:
            return error_response(413, f"Use no more than {TEXT_LIMIT:,} characters for item text.")
        if sum([bool(text.strip()), bool(url.strip()), pdf is not None]) != 1 or not source.strip():
            return error_response(422, "Provide a claimed source and exactly one text, URL, or PDF.")

        upload_scan = None
        if pdf is not None:
            if (pdf.content_type or "").split(";", 1)[0].strip().lower() != "application/pdf":
                return error_response(415, "Upload a PDF with the application/pdf content type.")
            data, origin, media = pdf.file.read(BYTE_LIMIT + 1), None, "application/pdf"
            if len(data) > BYTE_LIMIT:
                return error_response(413, "Use a PDF of at most 3 MiB.")
            if not data.startswith(b"%PDF-"):
                return error_response(415, "Upload a valid PDF file.")
            try:
                upload_scan = scan(data, media)
            except ValueError as exc:
                LOG.warning("PDF upload rejected (%s)", type(exc).__name__)
                return error_response(422, "Use a readable, unencrypted PDF of at most 40 pages.")
        elif url.strip():
            try:
                data, origin, media = download(url.strip())
            except UnsafeURL as exc:
                return error_response(400, str(exc))
            except DocumentTooLarge:
                return error_response(413, "The source document exceeds 3 MiB.")
            except (ValueError, OSError, URLFetchError) as exc:
                LOG.warning("Source document fetch failed (%s)", type(exc).__name__)
                return error_response(422, "Source could not be retrieved.")
        else:
            data, origin, media = text.encode(), None, "text/plain"

        def trace():
            usage = AnalysisUsage()
            try:
                yield event("ingest", message=f"Received {len(data):,} bytes.")
                try:
                    cleaned, flags = upload_scan if upload_scan is not None else scan(data, media)
                except ScanRejected as exc:
                    yield event("scan", message="Document rejected during scan.", flags=exc.flags)
                    yield event("error", message="Use a document with readable text within the size limits.")
                    return
                yield event("scan", message="Hidden-text scan complete.", flags=flags)
                document = desk.store.put_document(source.strip(), origin, cleaned)
                tier_label = "Tier 3 · Untrusted" if document.tier == 3 else f"Tier {document.tier}"
                yield event("tiering", message=tier_label, doc_id=document.id)
                unavailable = False
                try:
                    if flags:
                        candidates, dropped, summary = [], 0, "Scan flagged the document. Item excluded."
                    else:
                        with track_usage(usage):
                            candidates, dropped, summary = desk.extractor.extract(document)
                except LLMUnavailable as exc:
                    unavailable = True
                    candidates, dropped, summary = [], 0, f"{exc} Item excluded."
                yield event("extraction", message=summary, candidates=len(candidates) + dropped,
                            usage=usage.payload(), unavailable=unavailable)
                verified = [row for row in candidates if row.ticker in UNIVERSE and row.evidence.doc_id == document.id
                            and not any(char.isnumeric() for char in row.evidence.claim)
                            and desk.store.verify(row.evidence)]
                total = len(candidates) + dropped
                by_ticker = {}
                for row in verified:
                    by_ticker.setdefault(row.ticker, []).append(row)
                reviewed = [rows[0] for rows in by_ticker.values() if len(rows) == 1]
                assessments = desk.evidence_gate.assess(document, reviewed)
                decisions = [{"ticker": ticker, "status": "Excluded",
                              "reason": "The extractor returned multiple claims for this ticker."}
                             for ticker, rows in by_ticker.items() if len(rows) > 1]
                if not verified and not flags and not unavailable and event_types(cleaned):
                    decisions.append({"ticker": "Market-moving claim", "status": "Unverified, excluded",
                                      "reason": "No exact citation could confirm the claim.",
                                      "what_would_verify": CORROBORATION})
                eligible = []
                approved = []
                for row, assessment in zip(reviewed, assessments, strict=True):
                    decision = assessment.trace()
                    decisions.append(decision)
                    if assessment.status == "Eligible":
                        eligible.append((row, assessment, decision))
                if eligible:
                    try:
                        with track_usage(usage):
                            judgement = desk.judge(eligible, document.tier)
                    except LLMUnavailable as exc:
                        unavailable = True
                        reason = (exc.reason or "Judge unavailable").rstrip(".")
                        for _, _, decision in eligible:
                            decision.update(status="LLM unavailable", reason=f"{reason}. Item excluded.")
                    else:
                        for (row, assessment, decision), allowed in zip(eligible, judgement, strict=True):
                            if allowed:
                                decision["status"] = "Confirmed"
                                approved.append((row, assessment.event_key))
                            else:
                                decision.update(status="Excluded", reason="The judge withheld the adjustment.")
                yield event("verification", message=f"{len(verified)}/{total} verified, {total - len(verified)} dropped",
                            claims=[claim.evidence.model_dump(mode="json") for claim in verified],
                            decisions=decisions, usage=usage.payload())
                desk.refresh()
                before, after, fresh = desk.apply(document, approved)
                message = ("LLM unavailable. Item excluded from forecasts." if unavailable else
                           "Previously processed evidence." if not fresh else
                           "Forecasts recalculated within the nudge cap." if approved else
                           "Evidence recorded without a forecast adjustment.")
                yield event("forecast", message=message, before=before["forecasts"], after=after["forecasts"])
                yield event("portfolio", message="Paper allocation recalculated.", before=before["portfolio"],
                            after=after["portfolio"])
            except Exception as exc:
                LOG.warning("Item processing failed (%s)", type(exc).__name__)
                yield event("error", message="Item processing failed.")
            finally:
                if pdf:
                    pdf.file.close()

        return StreamingResponse(trace(), media_type="text/event-stream", headers={"Cache-Control": "no-cache",
                                                                                     "X-Accel-Buffering": "no"})

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "3000")),
                proxy_headers=bool(os.getenv("FORWARDED_ALLOW_IPS")), access_log=False)
