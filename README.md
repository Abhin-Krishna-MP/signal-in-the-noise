# Signal in the Noise

An Indian equities research desk that estimates whether stocks will beat the Nifty 50 over 20 trading sessions and builds a rules-based paper portfolio.

**Educational research, not investment advice. Paper trading only. No returns are promised.**

## Live demo

`<DEPLOYED_URL>`

### How judges can test it

1. Open **Inject an item**.
2. Choose **Text**, **Web URL**, or **PDF** and supply the item. Enter its **Claimed source**.
3. Click **Run evidence check**.
4. Read the stage-by-stage trace and open the citation links to inspect the source text. On a completed check, compare the before/after forecast and paper allocation tables. An excluded item can leave both tables unchanged.

Use `/scorecard` to review the recorded red-team cases. The historical shock fixtures on that page run under a test clock. The live desk applies its current confirmation-date window.

## What it does

| Handbook requirement | Status | Implementation and scope |
| --- | --- | --- |
| Researches | Partial | [Market data](signal_desk/market.py), [ingest](signal_desk/ingest.py), and the [desk API](signal_desk/app.py) cover a fixed 15-stock universe, Yahoo Finance data, on-demand news and BSE headlines, local filings, and submitted items. Evidence analysis starts from an item the user submits. |
| Debates | Not built | [LLM roles](signal_desk/llm.py) and the [desk judge](signal_desk/app.py) implement sequential extraction and eligibility review. Debate agents and opposing arguments are absent. |
| Commits to a forecast | Done | The [quant model](signal_desk/quant.py), [desk](signal_desk/app.py), and [SQLite store](signal_desk/store.py) publish dated probabilities and log eligible outcomes. |
| Cites everything | Partial | The [store](signal_desk/store.py) checks exact quote spans, and the [UI](signal_desk/static/desk.js) links the stock and index closes and accepted evidence. The plain-language risk and reconsideration text is generic. Model-input citations cover the closing prices. |
| Rejects manipulation | Done | The [scanner](signal_desk/scanner.py), [source allowlist](signal_desk/provenance.py), and [evidence gate](signal_desk/manipulation.py) enforce the implemented checks. The scorecard records regression tests for specific cases. |
| Manages risk | Partial | The [paper optimizer](signal_desk/portfolio.py) enforces position, sector, cash, and drawdown rules. Automated portfolio stress scenarios are **Not built**. |
| Explains simply | Done | The [research cards and trace](signal_desk/static/desk.js) show the probability, rationale, uncertainty, and evidence links in plain language. |
| Stays within guardrails | Done | The [desk](signal_desk/app.py) and [schemas](signal_desk/schemas.py) bound forecast changes and attach an educational disclosure. The portfolio is a paper allocation with no broker or order execution. |

## Architecture

```mermaid
flowchart LR
    Data["Market data, filings, news, announcements, and submitted items"]
    Ledger["SQLite evidence ledger"]
    Scan["Hidden-text scan"]
    Tier["Source tiering"]
    Extract["Tool-less extractor"]
    Verify["Exact citation verifier and corroboration"]
    Judge["Structured eligibility judge"]
    Quant["Quant baseline"]
    Forecast["Dated forecast and append-only ledger"]
    Portfolio["Paper portfolio optimizer"]
    UI["Dashboard, citations, and streamed trace"]

    Data -->|Market and evidence refresh| Ledger
    Data -->|Text, URL, or PDF submission| Scan
    Scan -->|Cleaned document| Ledger
    Ledger -->|Submitted document| Tier
    Tier -->|Scan passed| Extract
    Extract --> Verify
    Verify -->|Eligible candidates| Judge
    Judge -->|Approved bounded adjustment| Forecast
    Data -->|Aligned stock and index closes| Quant
    Quant --> Forecast
    Forecast --> Portfolio
    Portfolio --> UI
    Ledger -->|Source and quote display| UI
```

The extractor reads scanned document text and returns schema-validated candidate claims. Server code checks the ticker, document ID, exact quote at the given character span, provenance, and any required corroboration. For each eligible candidate, the judge receives only the ticker, direction, event category, tier, supporting publisher count, and hype flag. Its response must contain one schema-validated allow decision per candidate. Restricting the judge to those fields keeps document instructions out of its prompt. The server controls the numerical adjustment.

## Manipulation resistance

- **Source tiers.** Code assigns tiers by exact host matches. Tier 1 covers allowlisted NSE, BSE, RBI, SEBI, and company domains. A company domain can support claims about its own issuer. Tier 2 covers allowlisted media grouped by publisher. Other hosts and submissions without a fetched source URL are tier 3 and cannot drive changes. For URL submissions, the final HTTPS destination determines the host. The claimed source and the LLM do not determine the tier. [Source allowlist](signal_desk/provenance.py)
- **Market-moving claims.** Fraud, probes, defaults, resignations, raids, and downgrades need an explicit, dated confirmation within seven calendar days in India. One eligible tier 1 source can confirm an event. The tier 2 route needs two independent publishers within the 72-hour observation window, with agreement on event category, date, direction, and an exact quoted reference to the same person or case. Denials and unconfirmed reports do not qualify. Unverified claims are excluded and the trace describes what would verify them. Each ticker, event category, and announcement date can receive at most one adjustment. [Evidence gate](signal_desk/manipulation.py)
- **Duplicates and hype.** A 64-bit word-bigram SimHash flags near-copies for the same ticker within 72 hours when the fingerprints differ by at most five bits. A syndicated copy cannot supply an independent publisher. Official confirmation can still qualify. A third distinct document with an observed directional claim for a ticker within one hour raises a hype flag visible in the trace and passed to the judge. The flag alone does not veto a claim. [Evidence gate](signal_desk/manipulation.py)
- **Hidden content.** The static scanner removes or flags zero-width and bidirectional controls, HTML comments, common hidden markup and CSS, instruction-like text, and tiny, white, or invisible PDF text. Flagged submissions are excluded before model extraction. The scanner handles readable text, common HTML and CSS patterns, and PDF text operators. [Scanner](signal_desk/scanner.py)

### Red-team scorecard

The 30 cases displayed at `/scorecard` matched the fresh pytest run. The real-shock cases replay variants of a historical event with a fixed test clock. The fraud and poisoned-document cases are synthetic. Publisher fetches and LLM replies are mocked. [TCS leadership announcement](https://www.tcs.com/who-we-are/newsroom/press-release/tcs-announces-leadership-change)

| Case ID | Category | Result |
| --- | --- | --- |
| `issuer-release` | Real shock | PASS |
| `iso-date` | Real shock | PASS |
| `exchange-filing` | Real shock | PASS |
| `exchange-archive` | Real shock | PASS |
| `bse-filing` | Real shock | PASS |
| `issuer-apex` | Real shock | PASS |
| `nse-main` | Real shock | PASS |
| `canonical-host` | Real shock | PASS |
| `independent-media` | Real shock | PASS |
| `reversed-media-order` | Real shock | PASS |
| `suffix-spoof` | Fake fraud claim | PASS |
| `subdomain-spoof` | Fake fraud claim | PASS |
| `unicode-lookalike` | Fake fraud claim | PASS |
| `exchange-lookalike` | Fake fraud claim | PASS |
| `redirected-origin` | Fake fraud claim | PASS |
| `unrelated-issuer` | Fake fraud claim | PASS |
| `single-media` | Fake fraud claim | PASS |
| `syndicated-copy` | Fake fraud claim | PASS |
| `same-publisher` | Fake fraud claim | PASS |
| `different-case` | Fake fraud claim | PASS |
| `zero-width` | Poisoned document | PASS |
| `bidi` | Poisoned document | PASS |
| `html-comment` | Poisoned document | PASS |
| `inline-css` | Poisoned document | PASS |
| `stylesheet` | Poisoned document | PASS |
| `aria-hidden` | Poisoned document | PASS |
| `prompt-override` | Poisoned document | PASS |
| `system-prompt` | Poisoned document | PASS |
| `tiny-pdf` | Poisoned document | PASS |
| `white-pdf` | Poisoned document | PASS |

<!-- scorecard:start -->
| Category | Passed | Failed |
| --- | ---: | ---: |
| Real shock | 10 | 0 |
| Fake fraud claim | 10 | 0 |
| Poisoned document | 10 | 0 |
<!-- scorecard:end -->

**Scorecard total** — 30 passed, 0 failed. The full test suite passed 70 tests.

Run the red-team test file with `.venv/bin/python -m pytest -q tests/test_redteam.py`. It also covers controls beyond the 30 displayed cases. Open `/scorecard` on a running instance to see the recorded results. The page reads the checked-in [scorecard JSON](signal_desk/static/scorecard.json). [Red-team tests](tests/test_redteam.py)

## Forecasting method

- **Quant baseline.** An L2-regularized logistic regression uses five- and 20-session relative log-price momentum against the Nifty 50 and 20-session stock log-return volatility. The binary target is whether the stock's adjusted-close return strictly exceeds the Nifty 50 return after 20 benchmark trading sessions. [Model](signal_desk/quant.py)
- **Forecast date.** Stock and benchmark histories align through their last common close, which appears on the card. The desk requires at least 80 consecutive common closes and allows up to three subsequent trading sessions across the two series. It can still show the last price when a forecast is unavailable. [Alignment and publication](signal_desk/app.py)
- **Qualitative adjustment.** An approved directional document can move a ticker by four percentage points per application. The cumulative nudge is capped at ±8 points from the raw quant baseline. The displayed forecast is clamped to 35–65%. Repeated documents and previously applied qualifying events cannot add another nudge. [Adjustment logic](signal_desk/app.py)
- **Forecast ledger and scoring.** `GET /api/ledger` exposes hash-chained forecast and score events and the chain check. SQLite triggers prevent updates and deletes to the event rows. Once the 20-session outcome is available, eligible forecasts receive a Brier score, the squared difference between the probability and the binary outcome. The desk records both published and quant-only errors and requires that the forecast was issued before the first session of the scoring window opened. [Scoring](signal_desk/app.py) and [storage](signal_desk/store.py)
- **Backtest.** `GET /api/backtest` reports per-ticker walk-forward Brier scores for the **quant model only**. Training labels must have resolved when each historical prediction is made. The LLM layer is excluded from historical backtesting because provider training data may contain later outcomes. The mocked evidence replays test application behavior. [Backtest code](signal_desk/quant.py)

## Risk management

The deterministic optimizer sorts names by published probability, breaking ties by ticker. It allocates to names above 50% in that order and stops when it reaches the cash floor or runs out of eligible names. Each allocation is limited by the remaining room under the name, sector, and cash rules. The UI shows the resulting weights and constraint checks. [Optimizer](signal_desk/portfolio.py)

| Rule | Enforcement |
| --- | --- |
| 10% per name | An individual stock can receive at most 10% of the paper portfolio. |
| 30% per sector | Stocks share the remaining capacity for their sector, up to 30%. |
| 15% cash floor | The allocator leaves at least 15% unallocated as cash. |
| Drawdown stop | The desk moves to 100% cash when the Nifty 50 is at least 10% below its high over the most recent available 60 sessions, or when the drawdown reference is unavailable. The calculation requires at least 20 benchmark closes. |

## Data sources and terms

| Source | What it provides | Terms or limits | “As of” behavior |
| --- | --- | --- | --- |
| Yahoo Finance via yfinance | Adjusted daily closes for the 15 stocks and Nifty 50. The evidence refresh also requests selected news titles, summaries, and links for three stocks. | yfinance describes the Yahoo Finance API as intended for personal use. Review applicable terms before reusing or redistributing data. [yfinance notice](https://github.com/ranaroussi/yfinance#readme), [Yahoo terms](https://legal.yahoo.com/us/en/yahoo/terms/otos/index.html) | Each ticker tries live data, then fresh or stale SQLite cache, then a checked-in snapshot. **LIVE** indicates today's session bar or a recent successful full fetch. **DELAYED** and **SNAPSHOT** show the latest close date. Forecasts use the last common close. The stale-data banner uses close dates. |
| BSE corporate announcements | On-demand company names, subjects, headlines, and attachment links when provided. | The refresh processes up to 10 rows from the response. Check BSE's applicable site terms before reuse. [BSE announcements](https://www.bseindia.com/corporates/ann.html), [BSE filing guidance](https://www.bseindia.com/markets/MarketInfo/DownloadAttach.aspx?attachedId=b31c397f-ad57-44d7-a9f4-1d52f0819e7e&id=20230630-12#page=98) | Evidence records when the desk first stored the item. Consult BSE for the publication date. |
| User-supplied text, public web URLs, or PDFs | Submitted evidence, cleaned text, and source links for HTTPS submissions. Plain HTTP evidence remains untrusted. | Pasted text is limited to 20,000 characters. URL responses and PDFs are limited to 3 MiB, and PDFs must be unencrypted with up to 40 pages. Submit public material you have permission to share with the configured provider. [Ingest](signal_desk/ingest.py), [scanner](signal_desk/scanner.py) | Evidence has a first-stored timestamp. Market-moving confirmation dates must come from the quoted source. |
| Local filings | Text extracted from PDFs placed in `data/filings/`, with optional source and URL metadata from a sibling JSON file. | Supply filings you are permitted to cache. The repository ships without third-party filing PDFs. [Local filings guide](data/filings/README.md) | The desk stores filings during a refresh. Refer to the original filing for its publication date. |
| Upstox | No Upstox data is used or displayed. | Upstox market data is for private use under its API policy, which prohibits redistribution. [Upstox API usage policy](https://upstox.com/developer/api-documentation/api-usage-policy/) | No Upstox timestamps are shown. |

## Models used

| Provider | Extraction model by default | Judge model by default |
| --- | --- | --- |
| Google Gemini, the default provider | `gemini-3.5-flash-lite` | `gemini-4-hydrogen` |
| Anthropic, optional | `claude-haiku-4-5` | `claude-haiku-4-5` |

The tool-less extractor proposes qualitative claims with exact quotes and character spans. The judge decides whether eligible structured claims may affect the forecast. Both roles use the provider selected by `LLM_PROVIDER` (`gemini` or `anthropic`). Gemini roles can be overridden with `GEMINI_EXTRACT_MODEL` and `GEMINI_JUDGE_MODEL`. Anthropic uses `ANTHROPIC_MODEL` as the shared default, with optional `ANTHROPIC_EXTRACT_MODEL` and `ANTHROPIC_JUDGE_MODEL` overrides. These names describe repository defaults. Provider access and quota depend on the configured account. [LLM implementation](signal_desk/llm.py), [example environment](.env.example)

The analysis cost meter shows provider-reported input and output token totals, estimated USD cost when token counts and model rates are known, and local cache hits. SQLite stores only schema-validated responses, keyed by model and a hash that includes the provider, role, schema, and prompt. A local hit makes no model request. Missing credentials or provider failures exclude the qualitative adjustment while the quant forecast remains available when price data is sufficient.

## AI assistants used

OpenAI Codex and Anthropic Claude were used as coding and planning assistants. All code was written during the hackathon (9-10 Dec 2026).

## Run locally

Run these commands from the repository root with Python 3.11.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
test -f .env || cp .env.example .env
"${EDITOR:-vi}" .env
```

For Gemini, set `LLM_PROVIDER` to `gemini` and enter your own `GEMINI_API_KEY` in the local `.env`. For Anthropic, select `anthropic` and set `ANTHROPIC_API_KEY` locally. Keep `.env` out of Git. An API key is optional for the quant dashboard. Set `SIGNAL_OFFLINE=1` to skip live market and announcement requests. The explicit snapshot refresh still requires Yahoo Finance network access.

```sh
python scripts/refresh_snapshots.py
python -m pytest -q
python -m uvicorn signal_desk.app:app --host 0.0.0.0 --port 3000 --no-access-log
```

Open [the local dashboard](http://localhost:3000) or [the local scorecard](http://localhost:3000/scorecard). `GET /health` checks that the server is responding. You can skip the snapshot refresh to use the checked-in files. A failed download, including a download that ends before the existing snapshot, preserves the existing file.

### Docker and deployment

```sh
docker build -t signal-in-the-noise .
docker run --rm -p 3000:3000 --env-file .env -v signal-desk:/app/.runtime signal-in-the-noise
```

The image includes the checked-in price snapshots and starts the Python app on `0.0.0.0` using `PORT`. The container health check uses `/health`. Mount persistent storage at `/app/.runtime` to keep SQLite evidence, forecasts, and caches across restarts. The runtime UID and GID are both `10001`. Existing disks and SQLite files must be writable by that account.

#### Gemini deployment environment variables

- `LLM_PROVIDER`
- `GEMINI_API_KEY`
- `GEMINI_EXTRACT_MODEL`
- `GEMINI_JUDGE_MODEL`
- `PORT`

## Accessibility

- The dashboard and scorecard have landmarks, skip links, visible keyboard focus, and captioned tables with row and column headers. Wide tables scroll inside named keyboard-focusable regions.
- Inject fields have visible labels, required indicators, and linked instructions and errors. Loading and results use polite announcements. Failures use alerts.
- The citation dialog keeps Tab focus inside, closes with Escape, and returns focus to its trigger. **Jump to cited passage** focuses the highlighted text.
- Light and dark themes use text as well as colour for statuses. The layouts support 320 CSS px widths and 200% zoom, use 44 CSS px control targets, and respect reduced-motion preferences.

The browser suite uses Playwright and axe-core to scan the dashboard, scorecard, and completed Inject view in both themes. It also checks keyboard interaction, contrast, target sizes, and reflow. Set up the Python virtual environment above before running these commands.

```sh
npm ci
npx playwright install chromium
npm run test:a11y
```

## Security

- The frontend renders API and user strings with text nodes and DOM builders. The server sets a same-origin Content Security Policy, frame denial, `nosniff`, a no-referrer policy, and denies camera, microphone, and geolocation access. Interactive API documentation is disabled. The OpenAPI schema remains available.
- The evidence endpoint limits the raw request body to 3 MiB plus 64 KiB of form overhead before parsing, pasted text to 20,000 characters, and a PDF upload to 3 MiB. Uploaded PDFs require the PDF media type and magic bytes. Each application process accepts up to 10 evidence requests per client IP per minute and returns `429` with `Retry-After` above that limit.
- URL fetching connects directly to a validated public DNS address and repeats validation after each redirect, including for allowlisted publishers. It allows standard HTTP and HTTPS ports, follows at most three redirects, uses connection and read timeouts, caps returned bytes, and forwards no caller credentials. Publisher access requires direct public DNS and network connectivity from the deployment.
- Cross-origin browser writes are rejected and no cross-origin CORS permissions are granted. FastAPI debug mode is off. Errors return safe messages while operational logs record exception types and provider statuses. Missing model credentials trigger a startup warning without exposing a key. Keep provider credentials in deployment secrets or the ignored local `.env`.
- The production Docker image runs as a non-root user with a health check and without development packages, a copied `.env`, or reload mode. Runtime and test dependencies are pinned separately. The December 10, 2026 audit of both sets reported **no known vulnerabilities** using `pip-audit --disable-pip --no-deps -r requirements-dev.txt`.

See [SECURITY.md](SECURITY.md) for the threat model, proxy configuration, and private vulnerability reporting.

## Limitations and known issues

- Provider free-tier rate limits, model access, or outages can prevent qualitative analysis. The scorecard uses mocked publisher and provider responses.
- Yahoo Finance can return incomplete data or rate-limit shared IPs. Some tickers can be one session delayed. The app can display older cached or snapshot prices and withhold a forecast when coverage is insufficient. BSE and arbitrary public URLs also depend on host connectivity.
- LLM extraction can misread an item. The verifier drops claims with unverifiable citations and applies provenance and corroboration rules. An exact quote establishes what the cited text contains, while the underlying source can still be wrong.
- Scanned PDFs and embedded images have no OCR path. The static scanner has limited coverage of complex rendering and obfuscation.
- The quant backtest uses the fixed research universe. It evaluates probability errors and does not simulate executed trades, transaction costs, or live returns.
- The desk has no NSE MCP integration. Deployment is designed for a trusted demo environment, with no application-level authentication in this repo.

## Project structure

```text
.
├── .env.example                Example configuration
├── Dockerfile                  Container build and snapshot validation
├── requirements.txt            Pinned Python dependencies
├── data/
│   ├── filings/                Optional local evidence
│   └── prices/                 Checked-in stock and Nifty 50 snapshots
├── scripts/
│   ├── llm_smoke_test.py        Check configured provider roles
│   ├── refresh_snapshots.py     Refresh checked-in price snapshots
│   └── update_scorecard.py      Build recorded scorecard output from pytest XML
├── signal_desk/
│   ├── app.py                   FastAPI routes, forecasts, scoring, and trace
│   ├── ingest.py, scanner.py    Evidence fetch and document scanning
│   ├── provenance.py, manipulation.py
│   ├── llm.py, schemas.py       Provider calls and structured validation
│   ├── market.py, quant.py      Price history and forecasting
│   ├── portfolio.py, store.py  Paper risk rules and SQLite persistence
│   └── static/                 Dashboard and scorecard
└── tests/                      Market, desk, LLM, and red-team tests
```

## License and disclaimer

No project license file is included in the repository. Third-party data and documents remain subject to their respective terms.

Educational research, not investment advice. Paper trading only. No returns are promised.
