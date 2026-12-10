# Signal in the Noise

An Indian equities research desk. It estimates the probability that a stock will outperform Nifty 50 over 20 trading sessions and computes an educational paper allocation.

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

Gemini is the default. Copy `.env.example` to `.env` if you do not already have a local config, then set `GEMINI_API_KEY`. The defaults are `GEMINI_EXTRACT_MODEL=gemini-3.5-flash-lite` for tool-less extraction and `GEMINI_JUDGE_MODEL=gemini-4-hydrogen` for judging. Check project access and quota in [AI Studio Rate Limits](https://aistudio.google.com/rate-limit) and compare [model pricing](https://aistudio.google.com/docs/pricing) before changing models or enabling billing.

Set `LLM_PROVIDER=anthropic` and `ANTHROPIC_API_KEY` to switch providers. Both Anthropic roles default to `ANTHROPIC_MODEL=claude-haiku-4-5`, with optional `ANTHROPIC_EXTRACT_MODEL` and `ANTHROPIC_JUDGE_MODEL` overrides.

The desk validates structured responses before caching them in SQLite. The analysis cost meter shows provider-reported tokens and an estimated standard API cost for known models. Local cache hits incur no API cost. If a key is missing or a provider fails, the trace shows **LLM unavailable** and excludes the item from forecasts. Quant forecasts remain available.

To check the configured models with a synthetic document and an empty response cache, run `.venv/bin/python scripts/llm_smoke_test.py`. The smoke test makes live calls to the configured provider and exits nonzero if either role fails. The server log records redacted provider error details and the inject trace shows a short reason.

## Data sources

| Source | Data used | Terms | “As of” behavior |
| --- | --- | --- | --- |
| Yahoo Finance via yfinance | Adjusted daily closes for the 15 stocks and Nifty 50, plus selected news excerpts. | Yahoo Finance data is intended for personal use. Review the [yfinance notice](https://github.com/ranaroussi/yfinance#readme) and [Yahoo terms](https://legal.yahoo.com/us/en/yahoo/terms/otos/index.html) before reuse or redistribution. | Live and cached histories carry retrieval time. Refreshed snapshots carry a UTC creation timestamp. Forecast dates and the seven-day stale-data banner use the dates of the closing prices. |
| BSE announcements | Headline text and links fetched on demand from corporate announcements. | Review BSE's [website disclaimer and copyright terms](https://isesec.com/BSEDisclaimer.pdf) before reuse or redistribution. | The evidence timestamp records when the desk first fetched the item. Refer to BSE for the announcement's publication time. |

The desk tries live yfinance, then fresh SQLite cache, then stale SQLite cache, then the snapshot files. Cache entries stay fresh for 15 minutes on weekdays from 09:15 to 15:30 IST and six hours outside that window. Offline mode starts at the cache. Price badges show the date of the latest close for delayed and snapshot prices. Forecasts use the last common stock and Nifty 50 close when the two series show at most three trading sessions after that date.

## Refreshing data

From the repository root, after installing the dependencies, run the following command with Yahoo Finance network access.

```sh
.venv/bin/python scripts/refresh_snapshots.py
```

The script fetches about two years of daily prices per ticker, validates the latest completed close, and replaces each successful snapshot in `data/prices`. Failed downloads and downloads that end before the existing snapshot keep the previous file. The summary lists every ticker, and any failure produces a nonzero exit. Use `--output PATH` to refresh a separate directory and `SIGNAL_PRICE_SNAPSHOTS=PATH` to have the app read it.

## Research workflow

```mermaid
flowchart LR
  A[Yahoo Finance / SQLite cache / dated snapshots] --> B[Quant model]
  C[Filings / BSE headlines / news / injected item] --> D[SQLite evidence ledger]
  D --> E[Hidden-content scan and tool-less extraction]
  E --> F[Exact citations, provenance and corroboration]
  F --> JUDGE[Structured metadata judge]
  JUDGE --> G[Deterministic bounded adjustment]
  B --> G
  G --> H[Hash-chained forecast and score ledger]
  G --> I[Paper portfolio optimizer]
  I --> J[Dashboard and SSE before/after trace]
```

- **Data and evidence.** The universe is a fixed 15-stock Nifty 50 research basket across seven sectors. The desk stores Yahoo news titles and summaries for three representative symbols, BSE headline text when available, and searchable text from locally supplied [cached filings](data/filings/README.md). The checkout ships without third-party filing PDFs.
- **Verification.** Inject text, a public HTTPS URL, or a readable PDF up to 3 MiB and 40 pages. The trace shows scan findings, provenance, exact citation checks, verification requirements, and any forecast change. Quotes use zero-based, end-exclusive Unicode character spans.
- **Model.** L2-regularized logistic regression uses five- and twenty-session relative momentum and twenty-session stock volatility. After verification and judging, code applies four percentage points per eligible document per stock, caps total movement at eight points relative to the raw forecast, and clamps the published result to 35–65%.
- **Evaluation.** `GET /api/backtest` returns the quant-only walk-forward Brier scores. Each training label must have resolved by the prediction date. The LLM layer is excluded because its training data could contain realized historical outcomes. The append-only `GET /api/ledger` exposes chain verification and scores eligible forecasts after 20 completed benchmark sessions. Forecasts generated against stale snapshots are ineligible for retrospective live scoring. The offline backtest is illustrative and subject to fixed-universe selection.
- **Portfolio.** The deterministic allocation maximizes positive excess-over-50% probability subject to 10% per name, 30% per sector, and a 15% cash floor. The Phase 1 drawdown stop uses the Nifty 50 as the risk reference and moves the paper allocation to cash when the index is 10% below its 60-session high or reference data is unavailable.
- **Operations.** Keep the SQLite file under `.runtime` on a durable volume if you want to retain the evidence and forecasts. With a model key, injected document text is sent to the selected provider, so use documents you are permitted to share. The Phase 1 server is designed for a trusted demo or development environment. Arbitrary HTTPS ingestion requires direct public DNS and HTTPS connectivity. Recognized publishers and GitHub can use the inherited proxy. Live Yahoo and BSE access can vary by environment. Upstox data is unused.

## Manipulation resistance

- **Provenance.** Exact allowlisted exchange, RBI, SEBI, and corporate hosts are tier 1. Corporate evidence can support its own issuer. Allowlisted media are tier 2 and are grouped by publisher. Other hosts and local uploads are tier 3. The desk uses the final HTTPS destination after redirects.
- **Isolation.** The tool-less extractor alone receives scanned document text. The judge receives only verified ticker, direction, event category, tier, publisher count, and hype flag. Code requires a clean scan and exact citations before judging. A judge denial or failure excludes the adjustment.
- **Market-moving claims.** Fraud, probes, defaults, resignations, raids, and downgrades require explicit, recent confirmation from a tier-1 source or two independent tier-2 publishers. The quoted confirmation date must be within seven calendar days in India. Media corroboration matches the event category, date, direction, and a quoted named person or case reference from eligible reports injected within 72 hours. Unsupported claims show **Unverified, excluded** and tell the reader what would verify them. Each qualifying event category can affect a ticker at most once per announcement date.
- **Duplicates and hype.** A 64-bit word-bigram SimHash collapses substantially similar reports within 72 hours. The third distinct document with a directional claim for a ticker in one hour raises a hype-burst flag. Publisher grouping and similarity are practical checks for independently written coverage. Corroboration uses reports injected through this workflow.
- **Hidden content.** The scanner strips and logs zero-width characters, bidirectional controls, HTML comments, common hidden CSS and markup, white or tiny PDF text, and instruction-like phrases. Scan flags appear in the trace and exclude the item before extraction. CSS rules and common PDF text operators are inspected statically. Complex rendering, embedded images, and scanned pages require separate review.

### Red-team scorecard

Open `/scorecard` for the per-case pass/fail results. The confirmed-shock cases replay variants of the March 2023 TCS leadership announcement. The fraud and poisoned-document cases are synthetic. Publisher fetches and model responses are mocked. [TCS announcement](https://www.tcs.com/who-we-are/newsroom/press-release/tcs-announces-leadership-change)

<!-- scorecard:start -->
| Category | Passed | Failed |
| --- | ---: | ---: |
| Real shock | 10 | 0 |
| Fake fraud claim | 10 | 0 |
| Poisoned document | 10 | 0 |
<!-- scorecard:end -->

Regenerate the website and README results from pytest.

```sh
.venv/bin/python -m pytest -q --junitxml=/tmp/signal-desk-tests.xml
.venv/bin/python scripts/update_scorecard.py /tmp/signal-desk-tests.xml
```

## Changelog

- **Phase 2** added the pluggable LLM provider, provenance and corroboration checks, isolated judging, and red-team reporting.
- **Phase 1** introduced the dated market-data fallback, evidence storage and cite highlighting, quant forecasts and walk-forward evaluation, the forecast ledger, constrained paper allocations, and the streamed injection workflow.

## AI assistants used

OpenAI Codex and Anthropic Claude were used to help write code.
