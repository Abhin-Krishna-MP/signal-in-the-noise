# Signal in the Noise

Phase 1 of an Indian equities research desk. It estimates the probability that a stock will outperform Nifty 50 over 20 trading sessions and computes an educational paper allocation.

**Educational research, not investment advice. No returns are promised.** The app has no broker integrations.

## Run

Use Python 3.11. From the repository root:

```sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
SIGNAL_OFFLINE=1 .venv/bin/python -m uvicorn signal_desk.app:app --host 0.0.0.0 --port 3000
```

Open the root route on port 3000. The offline command uses dated historical snapshots. To try live data, start without `SIGNAL_OFFLINE=1` and enable egress to the Yahoo Finance endpoints. The app falls back to fresh or stale SQLite cache and checked-in snapshot files when it cannot retrieve quotes. News and BSE headlines can be requested under **Recent evidence**. Set `ANTHROPIC_API_KEY` in the environment or a local `.env` to enable qualitative extraction, with `ANTHROPIC_MODEL` overriding the default Haiku model. See [.env.example](.env.example).

```sh
.venv/bin/python -m pytest -q
docker build -t signal-in-the-noise .
docker run --rm -p 3000:3000 -e SIGNAL_OFFLINE=1 -v signal-desk:/app/.runtime signal-in-the-noise
```

On a cloud host that uses a trusted HTTPS proxy, pass the host CA bundle for package installation with `docker build --secret id=build_ca,src=/etc/ssl/certs/ca-certificates.crt -t signal-in-the-noise .`

## Phase 1 workflow

```mermaid
flowchart LR
  A[Yahoo Finance / SQLite cache / dated snapshots] --> B[Quant model]
  C[Filings / BSE headlines / news / injected item] --> D[SQLite evidence ledger]
  D --> E[Scan and structured Anthropic extraction]
  E --> F[Exact quote and span verifier]
  F --> G[Deterministic bounded adjustment]
  B --> G
  G --> H[Hash-chained forecast and score ledger]
  G --> I[Paper portfolio optimizer]
  I --> J[Dashboard and SSE before/after trace]
```

- **Data and evidence.** The universe is a fixed 15-stock Nifty 50 research basket across seven sectors. Live daily histories come from [Yahoo Finance via yfinance](https://github.com/ranaroussi/yfinance) and are subject to [Yahoo's terms](https://legal.yahoo.com/us/en/yahoo/terms/otos/index.html). The dated offline files contain closing values from the [stock history CSV mirror](https://github.com/Anikadang/NIFTY50-Stock-Market-Analysis/blob/main/NIFTY50_all.csv) and [Nifty index workbook mirror](https://github.com/Mandeep2807/NIFTY50-ML-Prediction-EDA/blob/main/data/final%20dataset.xlsx). They end on 30 April 2021. Use `scripts/make_snapshots.py` to regenerate them from those inputs. The snapshots are historical raw closes and may reflect corporate actions. The desk stores Yahoo news titles and summaries for three representative symbols, BSE headline text when available, and searchable text from locally supplied [cached filings](data/filings/README.md). Review exchange and publisher data terms before redistributing their material. The checkout ships without third-party filing PDFs.
- **Verification.** Inject text, a public HTTPS URL, or a readable PDF under 3 MiB and 40 pages. The stream reports hidden-text flags, source tier, extraction and verification counts, and before/after forecasts and allocations. Tier is based on the fetched URL host and a code-side allowlist. A claimed source is metadata. The scan covers invisible Unicode, basic hidden HTML, tiny PDF text, and common instruction-like phrases. Quotes are matched verbatim using zero-based, end-exclusive Unicode character offsets. Verified quotes are evidence of what the source contains. Their factual accuracy and their implication for a stock require judgment.
- **Model.** L2-regularized logistic regression uses five- and twenty-session relative momentum and twenty-session stock volatility. The optional tool-less Anthropic extractor proposes a cited direction. Code applies four percentage points per eligible document per stock, caps total movement to eight points relative to the raw quant forecast, and clamps the published result to 35–65%. Verified directions from recognized sources that pass the scan are eligible. Digital filings supplied as local uploads have no independently fetched provenance and enter as tier 3. Without a key, the desk runs a quant-only forecast and still streams the injection stages.
- **Evaluation.** `GET /api/backtest` returns the quant-only walk-forward Brier scores. Each training label must have resolved by the prediction date. The LLM layer is excluded because its training data could contain realized historical outcomes. The append-only `GET /api/ledger` exposes chain verification and scores eligible forecasts after 20 completed benchmark sessions. Forecasts generated against stale snapshots are ineligible for retrospective live scoring. The offline backtest is illustrative and subject to fixed-universe selection and unadjusted historical closes.
- **Portfolio.** The deterministic allocation maximizes positive excess-over-50% probability subject to 10% per name, 30% per sector, and a 15% cash floor. The Phase 1 drawdown stop uses the Nifty 50 as the risk reference and moves the paper allocation to cash when the index is 10% below its 60-session high or reference data is unavailable.
- **Operations.** Keep the SQLite file under `.runtime` on a durable volume if you want to retain the evidence and forecasts. With a model key, injected document text is sent to Anthropic, so use documents you are permitted to share. The Phase 1 server is designed for a trusted demo or development environment. Arbitrary HTTPS ingestion requires direct public DNS and HTTPS connectivity. Recognized publishers and GitHub can use the inherited proxy. Live Yahoo and BSE access can vary by environment. Upstox data is unused.

## Changelog

- **Phase 1** introduced the dated market-data fallback, evidence storage and cite highlighting, quant forecasts and walk-forward evaluation, the forecast ledger, constrained paper allocations, and the streamed injection workflow.

AI-assistant disclosure. Codex assisted with implementation and testing.
