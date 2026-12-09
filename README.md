# Signal in the Noise

Phase 1 of an Indian equities research desk. It estimates the probability that a stock will outperform Nifty 50 over 20 trading sessions and computes an educational paper allocation.

**Educational research, not investment advice. No returns are promised.** The app has no broker integrations.

## Run

Use Python 3.11 and run these commands from the repository root.

```sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m signal_desk.app
```

The server binds to `0.0.0.0` and reads `PORT` (default `3000`). Open `http://localhost:3000`. `GET /health` reports whether the server is running. Set `SIGNAL_OFFLINE=1` to skip live market and announcement requests. News and BSE headlines can be requested under **Recent evidence**. See [LLM providers](#llm-providers) for qualitative analysis setup.

```sh
.venv/bin/python -m pytest -q
docker build -t signal-in-the-noise .
docker run --rm -p 3000:3000 -e SIGNAL_OFFLINE=1 -v signal-desk:/app/.runtime signal-in-the-noise
```

On a cloud host that uses a trusted HTTPS proxy, pass the host CA bundle for package installation with `docker build --secret id=build_ca,src=/etc/ssl/certs/ca-certificates.crt -t signal-in-the-noise .`

## LLM providers

Gemini is the default. Copy `.env.example` to `.env` if you do not already have a local config, then set `GEMINI_API_KEY`. The defaults are `GEMINI_EXTRACT_MODEL=gemini-3.5-flash-lite` for tool-less extraction and `GEMINI_JUDGE_MODEL=gemini-3.8-flash` for judging. Check project access and quota in [AI Studio Rate Limits](https://aistudio.google.com/rate-limit) and compare [model pricing](https://aistudio.google.com/docs/pricing) before changing models or enabling billing.

Set `LLM_PROVIDER=anthropic` and `ANTHROPIC_API_KEY` to switch providers. Both Anthropic roles default to `ANTHROPIC_MODEL=claude-haiku-4-5`, with optional `ANTHROPIC_EXTRACT_MODEL` and `ANTHROPIC_JUDGE_MODEL` overrides.

The desk validates structured responses before caching them in SQLite. The analysis cost meter shows provider-reported tokens and an estimated standard API cost for known models. Local cache hits incur no API cost. If a key is missing or a provider fails, the trace shows **LLM unavailable** and excludes the item from forecasts. Quant forecasts remain available.

## Data sources

| Source | Data used | Terms | “As of” behavior |
| --- | --- | --- | --- |
| Yahoo Finance via yfinance | Adjusted daily closes for the 15 stocks and Nifty 50, plus selected news excerpts. | Yahoo Finance data is intended for personal use. Review the [yfinance notice](https://github.com/ranaroussi/yfinance#readme) and [Yahoo terms](https://legal.yahoo.com/us/en/yahoo/terms/otos/index.html) before reuse or redistribution. | Live and cached histories carry retrieval time. Refreshed snapshots carry a UTC creation timestamp. Forecast dates and the seven-day stale-data banner use the dates of the closing prices. |
| BSE announcements | Headline text and links fetched on demand from corporate announcements. | Review BSE's [website disclaimer and copyright terms](https://isesec.com/BSEDisclaimer.pdf) before reuse or redistribution. | The evidence timestamp records when the desk first fetched the item. Refer to BSE for the announcement's publication time. |

The desk tries live yfinance, then fresh SQLite cache, then stale SQLite cache, then the snapshot files. Cache entries stay fresh for 15 minutes on weekdays from 09:15 to 15:30 IST and six hours outside that window. Offline mode starts at the cache. The bundled fallback files contain adjusted Yahoo Finance closes. Legacy snapshots with a date-only `as_of` value still load and display that date on the source badge.

## Refreshing data

From the repository root, after installing the dependencies, run the following command with Yahoo Finance network access.

```sh
.venv/bin/python scripts/refresh_snapshots.py
```

The script fetches about two years of daily prices per ticker, validates the latest completed close, and replaces each successful snapshot in `data/prices`. Failed tickers retain their previous files. The summary lists every ticker, and any failure produces a nonzero exit. Use `--output PATH` to refresh a separate directory and `SIGNAL_PRICE_SNAPSHOTS=PATH` to have the app read it.

## Phase 1 workflow

```mermaid
flowchart LR
  A[Yahoo Finance / SQLite cache / dated snapshots] --> B[Quant model]
  C[Filings / BSE headlines / news / injected item] --> D[SQLite evidence ledger]
  D --> E[Scan and structured extraction]
  E --> F[Exact quote and span verifier]
  F --> G[Deterministic bounded adjustment]
  B --> G
  G --> H[Hash-chained forecast and score ledger]
  G --> I[Paper portfolio optimizer]
  I --> J[Dashboard and SSE before/after trace]
```

- **Data and evidence.** The universe is a fixed 15-stock Nifty 50 research basket across seven sectors. The desk stores Yahoo news titles and summaries for three representative symbols, BSE headline text when available, and searchable text from locally supplied [cached filings](data/filings/README.md). The checkout ships without third-party filing PDFs.
- **Verification.** Inject text, a public HTTPS URL, or a readable PDF under 3 MiB and 40 pages. The stream reports hidden-text flags, source tier, extraction and verification counts, and before/after forecasts and allocations. Tier is based on the fetched URL host and a code-side allowlist. A claimed source is metadata. The scan covers invisible Unicode, basic hidden HTML, tiny PDF text, and common instruction-like phrases. Quotes are matched verbatim using zero-based, end-exclusive Unicode character offsets. Verified quotes are evidence of what the source contains. Their factual accuracy and their implication for a stock require judgment.
- **Model.** L2-regularized logistic regression uses five- and twenty-session relative momentum and twenty-session stock volatility. The optional tool-less extractor proposes a cited direction. Code applies four percentage points per eligible document per stock, caps total movement to eight points relative to the raw quant forecast, and clamps the published result to 35–65%. Verified directions from recognized sources that pass the scan are eligible. Digital filings supplied as local uploads have no independently fetched provenance and enter as tier 3. Without a key, the desk runs a quant-only forecast and still streams the injection stages.
- **Evaluation.** `GET /api/backtest` returns the quant-only walk-forward Brier scores. Each training label must have resolved by the prediction date. The LLM layer is excluded because its training data could contain realized historical outcomes. The append-only `GET /api/ledger` exposes chain verification and scores eligible forecasts after 20 completed benchmark sessions. Forecasts generated against stale snapshots are ineligible for retrospective live scoring. The offline backtest is illustrative and subject to fixed-universe selection.
- **Portfolio.** The deterministic allocation maximizes positive excess-over-50% probability subject to 10% per name, 30% per sector, and a 15% cash floor. The Phase 1 drawdown stop uses the Nifty 50 as the risk reference and moves the paper allocation to cash when the index is 10% below its 60-session high or reference data is unavailable.
- **Operations.** Keep the SQLite file under `.runtime` on a durable volume if you want to retain the evidence and forecasts. With a model key, injected document text is sent to the selected provider, so use documents you are permitted to share. The Phase 1 server is designed for a trusted demo or development environment. Arbitrary HTTPS ingestion requires direct public DNS and HTTPS connectivity. Recognized publishers and GitHub can use the inherited proxy. Live Yahoo and BSE access can vary by environment. Upstox data is unused.

## Changelog

- **Phase 1** introduced the dated market-data fallback, evidence storage and cite highlighting, quant forecasts and walk-forward evaluation, the forecast ledger, constrained paper allocations, and the streamed injection workflow.

## AI assistants used

OpenAI Codex and Anthropic Claude were used to help write code.
