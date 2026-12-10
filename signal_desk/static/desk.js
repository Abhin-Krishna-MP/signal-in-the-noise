"use strict";

const $ = (selector) => document.querySelector(selector);
const percent = (value) => new Intl.NumberFormat("en-IN", {
  style: "percent", maximumFractionDigits: 1,
}).format(value);
const labels = {
  ingest: "Ingest", scan: "Hidden-text scan", tiering: "Source tier", extraction: "Extraction",
  verification: "Citation verification", forecast: "Forecast update", portfolio: "Portfolio re-run",
  error: "Error",
};

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.className = className;
  return element;
}

function evidenceLink(text, id, span, name = text) {
  const button = node("button", text);
  button.type = "button";
  if (name !== text) button.setAttribute("aria-label", name);
  button.setAttribute("aria-haspopup", "dialog");
  button.addEventListener("click", () => openEvidence(id, span, button));
  return button;
}

async function request(path, options) {
  const response = await fetch(path, options);
  if (!response.ok) {
    const result = await response.json().catch(() => null);
    throw new Error(typeof result?.message === "string" ? result.message : "Request failed (" + response.status + ").");
  }
  return response;
}

function announceError(selector, message) {
  $(selector).textContent = "Error: " + message;
}

let citationTrigger;
let citationHeading;
let citationRequest = 0;

async function openEvidence(id, span, trigger) {
  citationTrigger = trigger;
  citationHeading = trigger.closest(".screen")?.querySelector("h1");
  const current = ++citationRequest;
  const dialog = $("#citation");
  const body = $("#cite-text");
  const link = $("#cite-url");
  const jump = $("#cite-jump");
  $("#cite-meta").textContent = "";
  $("#cite-error").textContent = "";
  link.hidden = true;
  jump.hidden = true;
  body.textContent = "";
  if (!dialog.open) dialog.showModal();
  $("#cite-status").textContent = "Loading evidence…";
  try {
    const evidence = await (await request("/api/evidence/" + encodeURIComponent(id))).json();
    if (current !== citationRequest) return;
    $("#cite-meta").replaceChildren(node("strong", evidence.source), " ",
      pill("Tier " + evidence.tier, evidence.tier === 1 ? "positive" : "neutral", "▧"),
      " · " + formatFetched(evidence.fetched_at));
    if (evidence.url?.startsWith("https://")) {
      link.href = evidence.url;
      link.hidden = false;
    }
    const characters = Array.from(evidence.text);
    if (span) {
      const [start, end] = span;
      const highlight = node("mark", characters.slice(start, end).join(""));
      highlight.id = "cite-highlight";
      highlight.tabIndex = 0;
      body.replaceChildren(document.createTextNode(characters.slice(0, start).join("")), highlight,
        document.createTextNode(characters.slice(end).join("")));
      jump.hidden = false;
    } else {
      body.textContent = evidence.text;
    }
    $("#cite-status").textContent = span ? "Evidence loaded. A cited passage is available." : "Evidence loaded.";
  } catch (error) {
    if (current === citationRequest) {
      $("#cite-status").textContent = "";
      announceError("#cite-error", error.message);
    }
  }
}

function table(caption, headers, rows) {
  const scroll = node("div", undefined, "table-scroll");
  scroll.tabIndex = 0;
  scroll.setAttribute("role", "region");
  scroll.setAttribute("aria-label", caption);
  const result = node("table");
  result.createCaption().textContent = caption;
  const head = result.createTHead().insertRow();
  for (const name of headers) {
    const cell = node("th", name);
    cell.scope = "col";
    head.append(cell);
  }
  const body = result.createTBody();
  for (const values of rows) {
    const row = body.insertRow();
    const [[label], ...data] = values;
    const heading = node("th");
    heading.append(label);
    heading.scope = "row";
    row.append(heading);
    for (const [value, className] of data) {
      const cell = node("td", undefined, className);
      cell.append(value);
      row.append(cell);
    }
  }
  scroll.append(result);
  return scroll;
}

const currency = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR" });
const withSign = new Intl.NumberFormat("en-IN", { signDisplay: "exceptZero", maximumFractionDigits: 2 });
const fetchedDate = new Intl.DateTimeFormat("en-IN", {
  dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Kolkata",
});
const forecastLabels = ["What we think", "Why", "What could be wrong", "What would change our mind"];
let marketView = {};
let deskState;
let lastReview;
let traceStarted;
let traceTime;
let traceFlagged;
let traceTier;
let providerUnavailable = false;

function formatFetched(value) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : fetchedDate.format(date) + " IST";
}

function link(text, href, className) {
  const element = node("a", text, className);
  element.href = href;
  return element;
}

function pill(text, tone = "neutral", icon = "•") {
  const badge = node("span", undefined, "status-pill " + tone);
  const symbol = node("span", icon);
  symbol.setAttribute("aria-hidden", "true");
  badge.append(symbol, " ", text);
  return badge;
}

function freshness(price) {
  const badge = price.badge;
  const live = badge.startsWith("LIVE");
  const snapshot = badge.startsWith("SNAPSHOT");
  const kind = live ? "LIVE" : snapshot ? "SNAPSHOT" : "DELAYED";
  const result = node("div", undefined, "freshness");
  result.append(pill(kind, live ? "positive" : snapshot ? "neutral" : "caution", live ? "●" : snapshot ? "▣" : "◷"),
    node("span", "As of " + price.as_of, "muted"));
  return result;
}

function svg(tag, attributes) {
  const element = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes)) element.setAttribute(name, value);
  return element;
}

function lines(series, compact = false) {
  const width = compact ? 104 : 620;
  const height = compact ? 36 : 230;
  const pad = compact ? 3 : 12;
  const chart = svg("svg", { viewBox: `0 0 ${width} ${height}`, "aria-hidden": "true",
    class: compact ? "sparkline" : "comparison-chart" });
  const values = series.flat();
  const min = Math.min(...values);
  const max = Math.max(...values);
  const range = max - min || 1;
  series.forEach((values, index) => {
    const points = values.map((value, step) => {
      const x = pad + step * (width - pad * 2) / Math.max(1, values.length - 1);
      const y = height - pad - (value - min) * (height - pad * 2) / range;
      return x.toFixed(2) + "," + y.toFixed(2);
    }).join(" ");
    chart.append(svg("polyline", { points, class: index ? "chart-index" : "chart-stock",
      fill: "none", "vector-effect": "non-scaling-stroke" }));
  });
  return chart;
}

function metadata(ticker) {
  return marketView.stocks?.[ticker] || {};
}

function seriesFor(ticker) {
  return marketView.closes?.[ticker] || [];
}

function stockChart(ticker) {
  const section = node("section", undefined, "panel");
  section.append(node("h2", "Stock vs Nifty 50"));
  const benchmark = new Map(seriesFor(marketView.benchmark));
  const common = seriesFor(ticker).filter(([date]) => benchmark.has(date));
  if (common.length < 2) {
    section.append(node("p", "Comparable historical closes are unavailable.", "muted"));
    return section;
  }
  const stockBase = common[0][1];
  const indexBase = benchmark.get(common[0][0]);
  const stock = common.map(([, value]) => value / stockBase - 1);
  const index = common.map(([date]) => benchmark.get(date) / indexBase - 1);
  const symbol = ticker.replace(/\.NS$/, "");
  const last = common.at(-1)[0];
  section.append(
    node("p", "Checked-in closes, " + common[0][0] + " to " + last, "muted"),
    node("p", symbol + " " + percent(stock.at(-1)) + " · Nifty 50 " + percent(index.at(-1)) +
      " over this snapshot window."),
    lines([stock, index])
  );
  const legend = node("div", undefined, "actions");
  legend.append(pill(symbol, "positive", "━"), pill("Nifty 50", "neutral", "┄"));
  section.append(legend);
  const values = node("details");
  values.append(node("summary", "View closing values"), table("Snapshot closing values", [
    "Session", symbol + " adjusted close", "Nifty 50",
  ], common.map(([date, close]) => [[date], [currency.format(close)], [benchmark.get(date).toLocaleString("en-IN")]])));
  section.append(values);
  return section;
}

function sparkline(ticker) {
  const series = seriesFor(ticker);
  if (series.length < 2) return null;
  const trend = node("span", undefined, "trend");
  const delta = percent(series.at(-1)[1] / series[0][1] - 1);
  trend.append(lines([series.map(([, close]) => close)], true),
    node("small", "Snapshot trend to " + series.at(-1)[0], "muted"),
    node("span", " change " + delta, "sr-only"));
  return trend;
}

function allocationRows(portfolio) {
  return [["Cash", portfolio.cash], ...portfolio.allocations.map((row) => [row.ticker, row.weight])];
}

function allocationBreakdown(portfolio) {
  const panel = node("section", undefined, "panel");
  panel.append(node("h2", "Allocation breakdown"));
  const bar = svg("svg", { viewBox: "0 0 100 10", preserveAspectRatio: "none",
    class: "allocation-bar", "aria-hidden": "true" });
  const list = node("ul", undefined, "weight-list");
  let start = 0;
  for (const [name, weight] of allocationRows(portfolio).sort((a, b) => b[1] - a[1])) {
    const width = weight * 100;
    if (width > 0) bar.append(svg("rect", { x: start, width, height: 10,
      class: name === "Cash" ? "cash-segment" : "equity-segment" }));
    start += width;
    list.append(node("li", name + " · " + percent(weight)));
  }
  panel.append(bar, list);
  return panel;
}

const ruleExplanations = {
  "Per name": "Limits concentration in any one stock.",
  "Per sector": "Limits exposure to any one sector.",
  "Cash floor": "Keeps a portion of the portfolio in cash.",
  "Drawdown stop": "Moves the allocation to cash when the stop is triggered or the reference is unavailable.",
};

function renderPortfolio(portfolio) {
  const layout = node("div", undefined, "portfolio-grid");
  const weights = node("section", undefined, "panel");
  weights.append(node("h2", "Current paper allocation"), table("Paper allocation weights", ["Holding", "Sector", "Weight"],
    [["Cash", "—", portfolio.cash], ...portfolio.allocations.map((row) => [row.ticker, row.sector, row.weight])]
      .map(([name, sector, weight]) => [[name], [sector], [percent(weight)]])));
  const rules = node("section", undefined, "panel constraints-panel");
  const window = marketView.drawdownWindow;
  const reference = window ? "Nifty 50 drawdown from its " + window + "-session high" : "Nifty 50 drawdown";
  rules.append(node("h2", "Portfolio constraints"),
    node("p", reference + ": " + (portfolio.drawdown === null ? "Unavailable" : percent(portfolio.drawdown)), "muted"),
    table("Portfolio constraints", ["Constraint", "What it means", "Limit", "Status"], portfolio.constraints.map((rule) => [
      [rule.name], [ruleExplanations[rule.name] || rule.detail], [rule.detail],
      [pill(rule.passed ? "PASS" : "FAIL", rule.passed ? "positive" : "danger", rule.passed ? "✓" : "×")],
    ])));
  layout.append(weights, allocationBreakdown(portfolio), rules);
  $("#allocation").replaceChildren(layout);
}

function explanations(forecast, expanded = false) {
  const definition = node("dl", undefined, "explanations");
  const notes = expanded ? [
    percent(forecast.probability) + " chance of outperforming Nifty 50.",
    "Relative momentum and stock volatility inform the quant baseline.",
    "Momentum can reverse, and a market event can outdate the price history.",
    "A shift in relative momentum or volatility, or new verified evidence.",
  ] : [
    forecast.probability > 0.5 ? "Outperformance is more likely." : forecast.probability < 0.5 ?
      "Underperformance or a tie is more likely." : "Neither outcome is favored.",
    "Relative momentum and volatility.",
    "Momentum can reverse.",
    "New verified evidence or a shift in momentum.",
  ];
  forecastLabels.forEach((label, index) => {
    const block = node("div", undefined, "explanation");
    block.append(node("dt", label), node("dd", notes[index]));
    if (expanded && index === 1) {
      const citations = node("div", undefined, "actions");
      for (const [position, id] of forecast.price_doc_ids.entries()) {
        citations.append(evidenceLink(position === 0 ? "Stock close" : "Index close", id));
      }
      block.lastElementChild.append(citations);
    }
    definition.append(block);
  });
  return definition;
}

function stockCard(ticker, price, forecast) {
  const symbol = ticker.replace(/\.NS$/, "");
  const card = node("article", undefined, "card stock-card");
  const top = node("header", undefined, "stock-card-head");
  const title = node("div");
  const heading = node("h2");
  heading.append(link(symbol, "#stock/" + encodeURIComponent(ticker)));
  title.append(heading, node("p", metadata(ticker).company || "", "company"));
  top.append(title);
  if (forecast) top.append(node("strong", percent(forecast.probability), "probability"));
  card.append(top);
  if (price) {
    const data = node("div", undefined, "stock-data");
    data.append(freshness(price));
    const trend = sparkline(ticker);
    if (trend) data.append(trend);
    card.append(data);
  }
  if (forecast) card.append(explanations(forecast));
  else card.append(pill(price ? "Forecast unavailable" : "Data unavailable", "caution", "ⓘ"));
  return card;
}

function renderResearch() {
  if (!deskState) return;
  const query = $("#stock-search").value.trim().toLowerCase();
  const sector = $("#stock-sector").value;
  const sort = $("#stock-sort").value;
  const forecasts = new Map(deskState.forecasts.map((forecast) => [forecast.ticker, forecast]));
  const rows = Object.entries(deskState.prices).filter(([ticker]) =>
    (!sector || metadata(ticker).sector === sector) &&
    (ticker + " " + (metadata(ticker).company || "")).toLowerCase().includes(query)
  );
  rows.sort(([a], [b]) => {
    const left = forecasts.get(a)?.probability;
    const right = forecasts.get(b)?.probability;
    if (sort !== "name") {
      if (left == null && right != null) return 1;
      if (right == null && left != null) return -1;
      if (left != null && right != null && left !== right) return sort === "high" ? right - left : left - right;
    }
    return a.localeCompare(b);
  });
  $("#status").textContent = rows.length ? rows.length + " stocks shown" : "No stocks match the current filters.";
  if (providerUnavailable) $("#status").append(" ", pill("LLM unavailable in the latest evidence check", "caution", "ⓘ"));
  $("#cards").replaceChildren(...rows.map(([ticker, price]) => stockCard(ticker, price, forecasts.get(ticker))));
}

function verificationPanel(forecast) {
  const panel = node("section", undefined, "panel verification-panel");
  panel.append(node("h2", "Verification summary"));
  if (lastReview) {
    const counts = lastReview.message.match(/^(\d+)\/(\d+) verified, (\d+) dropped$/);
    const summary = counts ? counts[1] + " of " + counts[2] + " claims verified, " + counts[3] + " dropped." : lastReview.message;
    panel.append(pill("Latest evidence check", "neutral", "ⓘ"), node("p", summary));
    const dropped = (lastReview.decisions || []).filter((decision) => decision.status !== "Confirmed");
    if (dropped.length) {
      const details = node("details");
      const list = node("ul");
      details.append(node("summary", "View excluded claims and decisions"));
      for (const decision of dropped) list.append(node("li", decision.ticker + " · " + decision.status + " · " + decision.reason));
      details.append(list);
      panel.append(details);
    }
  } else {
    panel.append(node("p", "Run an evidence check to see verification totals for that item.", "muted"));
  }
  panel.append(node("h3", "Cited claims"));
  if (!forecast?.nudges.length) {
    panel.append(node("p", "No cited claims have adjusted this forecast.", "muted"));
  } else {
    panel.append(table("Evidence used in the forecast", ["Claim", "Status", "Citation"],
      forecast.nudges.map(({ evidence }) => [[evidence.claim], [pill("Used", "positive", "✓")],
        [evidenceLink("View quote", evidence.doc_id, evidence.span, "View quote for " + evidence.claim)]])));
  }
  return panel;
}

function renderStock(ticker) {
  const section = $("#stock");
  const valid = deskState && Object.hasOwn(deskState.prices, ticker);
  if (!valid) {
    section.replaceChildren(node("h1", deskState ? "Data unavailable" : "Loading stock detail…"));
    return;
  }
  const forecast = deskState.forecasts.find((row) => row.ticker === ticker);
  const price = deskState.prices[ticker];
  const head = node("div", undefined, "view-heading stock-view-heading");
  const intro = node("div");
  const heading = node("h1", ticker.replace(/\.NS$/, ""));
  heading.tabIndex = -1;
  intro.append(link("← Back to research", "#research", "button-link back-link"), heading,
    node("p", metadata(ticker).company || ticker, "muted"));
  const sector = metadata(ticker).sector;
  if (sector) intro.append(pill(sector, "neutral", "▦"));
  if (forecast) intro.append(node("p", "Forecast as of " + forecast.as_of, "muted"));
  head.append(intro);
  if (price) head.append(freshness(price));
  section.replaceChildren(head);
  if (forecast) {
    const nudge = forecast.nudges.reduce((value, item) => value + item.points, 0);
    const metrics = node("div", undefined, "metric-grid");
    for (const [label, value, accent] of [
      ["Quant baseline", percent(forecast.quant_probability)],
      ["Evidence-based nudge", withSign.format(nudge) + " pp"],
      ["Final probability", percent(forecast.probability), "positive"],
    ]) {
      const tile = node("div", undefined, "panel metric " + (accent || ""));
      tile.append(node("p", label), node("strong", value));
      if (label === "Evidence-based nudge" && marketView.nudgeCap !== undefined) {
        tile.append(node("p", "Cap ±" + marketView.nudgeCap + " pp", "muted"));
      }
      if (accent && marketView.probabilityFloor !== undefined) {
        tile.append(node("p", "Published range " + percent(marketView.probabilityFloor) + "–" +
          percent(marketView.probabilityCeiling), "muted"));
      }
      metrics.append(tile);
    }
    section.append(metrics);
  } else section.append(pill(price ? "Forecast unavailable" : "Data unavailable", "caution", "ⓘ"));
  const layout = node("div", undefined, "stock-detail-grid");
  if (forecast) {
    const narrative = node("section", undefined, "panel");
    narrative.append(node("h2", "Our view in plain language"), explanations(forecast, true));
    layout.append(narrative);
  }
  layout.append(stockChart(ticker));
  section.append(layout, verificationPanel(forecast));
}

function fillFilter(selector, values, first) {
  const control = $(selector);
  const selected = control.value;
  control.replaceChildren(new Option(first, ""), ...[...new Set(values)].sort().map((value) => new Option(value)));
  if (values.includes(selected)) control.value = selected;
}

function renderDocuments() {
  if (!deskState) return;
  const query = $("#doc-search").value.trim().toLowerCase();
  const tier = $("#doc-tier").value;
  const source = $("#doc-source").value;
  const status = $("#doc-status").value;
  const used = new Set(deskState.forecasts.flatMap((item) => [
    ...item.price_doc_ids, ...item.nudges.map((nudge) => nudge.evidence.doc_id),
  ]));
  const rows = deskState.documents.filter((doc) => {
    return (!query || (doc.source + " " + doc.id).toLowerCase().includes(query)) &&
      (!tier || tier === "Tier " + doc.tier) && (!source || doc.source === source) &&
      (!status || status === (used.has(doc.id) ? "Used" : "Recorded"));
  });
  const region = $("#documents");
  region.setAttribute("aria-busy", "false");
  if (!rows.length) {
    region.replaceChildren(node("p", "No documents match the current filters.", "empty-state"));
    return;
  }
  region.replaceChildren(table("Recently recorded evidence", ["Document", "Source", "Trust tier", "Time fetched", "Status"],
    rows.map((doc) => [[evidenceLink("Open document " + doc.id.slice(0, 8), doc.id)], [doc.source],
      [pill("Tier " + doc.tier, doc.tier === 1 ? "positive" : doc.tier === 3 ? "caution" : "neutral", "▧")],
      [formatFetched(doc.fetched_at)],
      [used.has(doc.id) ? pill("Used", "positive", "✓") : pill("Recorded", "neutral", "▧")]])));
}

function activeRoute() {
  const [screen, ticker] = location.hash.slice(1).split("/");
  return [$("section.screen[id='" + CSS.escape(screen) + "']") ? screen : "research", ticker];
}

function route(focus = false) {
  const [name, ticker] = activeRoute();
  for (const screen of document.querySelectorAll(".screen")) screen.hidden = screen.id !== name;
  if (name === "stock") renderStock(ticker);
  if (focus) {
    const heading = document.getElementById(name).querySelector("h1");
    if (heading) {
      heading.tabIndex = -1;
      heading.focus({ preventScroll: true });
    }
    window.scrollTo(0, 0);
  }
}

const marketRequest = request("/static/market-view.json").then((response) => response.json()).catch(() => ({}));

async function loadDesk() {
  $("#desk-error").textContent = "";
  $("#source-error-alert").textContent = "";
  $("#retry-docs").hidden = true;
  $("#status").textContent = "Loading forecasts and paper allocation…";
  $("#cards").setAttribute("aria-busy", "true");
  $("#documents").setAttribute("aria-busy", "true");
  try {
    const state = await (await request("/api/desk")).json();
    marketView = await marketRequest;
    deskState = state;
    const horizon = state.forecasts[0]?.horizon || marketView.horizon;
    if (horizon) $("#research-heading").textContent = "Research ideas for the next " + horizon + " sessions";
    const staleDays = marketView.staleDays;
    $("#price-warning").textContent = !state.stale_prices ? "" : staleDays ?
      "Some displayed market data is more than " + staleDays + " days old." : "Some displayed market data is stale.";
    fillFilter("#stock-sector", Object.values(marketView.stocks || {}).map((stock) => stock.sector), "All sectors");
    fillFilter("#doc-tier", state.documents.map((doc) => "Tier " + doc.tier), "All tiers");
    fillFilter("#doc-source", state.documents.map((doc) => doc.source), "All sources");
    renderResearch();
    renderDocuments();
    renderPortfolio(state.portfolio);
    if (activeRoute()[0] === "stock") renderStock(activeRoute()[1]);
  } catch (error) {
    $("#status").textContent = "";
    announceError("#desk-error", error.message);
    announceError("#source-error-alert", "Evidence could not load. " + error.message);
    $("#retry-docs").hidden = false;
    $("#documents").replaceChildren();
    $("#allocation").replaceChildren(node("p", "Allocation unavailable.", "error"));
    if (activeRoute()[0] === "stock") {
      $("#stock").replaceChildren(node("h1", "Data unavailable"), node("p", error.message, "error"));
    }
  } finally {
    $("#cards").removeAttribute("aria-busy");
    $("#documents").removeAttribute("aria-busy");
  }
}

function renderComparison(stage, data) {
  const section = node("details");
  section.open = true;
  section.append(node("summary", stage === "forecast" ? "Before and after forecasts" : "Before and after paper allocations"));
  const entries = (value) => stage === "forecast"
    ? value.map((row) => [row.ticker, row.probability])
    : allocationRows(value);
  const before = new Map(entries(data.before));
  const after = new Map(entries(data.after));
  const names = [...new Set([...after.keys(), ...before.keys()])];
  const caption = stage === "forecast" ? "Forecast probability comparison" : "Paper allocation comparison";
  section.append(table(caption, [stage === "forecast" ? "Ticker" : "Holding", "Before", "After", "Change"], names.map((name) => {
    const previous = before.get(name);
    const next = after.get(name);
    const changed = previous !== next;
    return [[name], [previous == null ? "—" : percent(previous)], [next == null ? "—" : percent(next)],
      [pill(changed ? "Changed" : "Unchanged", changed ? "positive" : "neutral", changed ? "↔" : "–")]];
  })));
  $("#comparison").append(section);
}

function renderEvent(frame) {
  const lines = frame.split("\n");
  const stage = lines.find((line) => line.startsWith("event: "))?.slice(7);
  const dataText = lines.find((line) => line.startsWith("data: "))?.slice(6);
  if (!stage || !dataText) return;
  const data = JSON.parse(dataText);
  if (stage === "error") {
    announceError("#inject-error", data.message);
    $("#verdict").replaceChildren(pill("Unverified, excluded", "danger", "×"));
    return;
  }
  if (stage === "scan") traceFlagged = Boolean(data.flags?.length);
  if (stage === "tiering") traceTier = data.message.match(/Tier (\d+)/)?.[1];
  if (stage === "verification") lastReview = data;
  const unavailable = data.decisions?.find((decision) => decision.status === "LLM unavailable");
  if (data.unavailable || unavailable) {
    providerUnavailable = true;
    announceError("#inject-error", unavailable?.reason || data.message);
  }
  if (data.usage) {
    const usage = data.usage;
    const cost = usage.estimated_usd === null ? "Cost unavailable" :
      "Estimated USD " + usage.estimated_usd.toLocaleString("en-IN", { maximumFractionDigits: 6 });
    $("#analysis-cost").textContent = usage.input_tokens.toLocaleString("en-IN") + " input + " +
      usage.output_tokens.toLocaleString("en-IN") + " output tokens · " + cost + " · " + usage.cache_hits + " cache hits";
  }
  const line = node("li", undefined, "step");
  const stepHeader = node("div", undefined, "step-heading");
  const elapsed = performance.now() - traceStarted;
  const delay = elapsed - traceTime;
  traceTime = elapsed;
  const flagged = Boolean(data.flags?.length || data.decisions?.some((decision) => decision.hype));
  const excluded = Boolean(data.unavailable || unavailable ||
    (stage === "verification" && data.decisions?.length &&
      !data.decisions.some((decision) => decision.status === "Confirmed")));
  stepHeader.append(node("strong", labels[stage] || stage),
    pill(excluded ? "Excluded" : flagged ? "Flagged" : stage === "verification" && data.claims?.length ? "Verified" : "Done",
      excluded ? "danger" : flagged ? "caution" : "positive", excluded ? "×" : flagged ? "⚑" : "✓"),
    node("small", (delay / 1000).toFixed(2) + " s observed", "muted"));
  line.append(stepHeader, node("p", data.message));
  if (data.flags?.length) line.append(" " + data.flags.join(". ") + ".");
  if (data.decisions?.length) {
    const details = node("ul");
    for (const decision of data.decisions) {
      const item = node("li");
      item.append(node("strong", decision.ticker + " "), pill(decision.status,
        decision.status === "Confirmed" ? "positive" : "caution", decision.status === "Confirmed" ? "✓" : "ⓘ"),
      " — " + decision.reason);
      if (decision.what_would_verify) item.append(" " + decision.what_would_verify);
      if (decision.hype) item.append(" Hype burst flagged.");
      details.append(item);
    }
    line.append(details);
  }
  if (data.doc_id) line.append(" ", evidenceLink("View source", data.doc_id));
  for (const claim of data.claims || []) line.append(" ", evidenceLink(claim.claim, claim.doc_id, claim.span));
  $("#trace").append(line);
  if (data.before && data.after) renderComparison(stage, data);
  if (stage === "forecast") {
    const approved = lastReview?.decisions?.some((decision) => decision.status === "Confirmed");
    const previouslyApplied = data.message.includes("Previously processed");
    const title = approved && !traceFlagged ? "Accepted" :
      !traceFlagged && traceTier === "3" && !lastReview?.decisions?.length &&
        !$("#inject-error").textContent ? "Accepted with low trust" : "Unverified, excluded";
    const accepted = title === "Accepted";
    const lowTrust = title === "Accepted with low trust";
    const verdict = $("#verdict");
    verdict.replaceChildren(pill(title, accepted ? "positive" : lowTrust ? "caution" : "danger",
      accepted ? "✓" : lowTrust ? "ⓘ" : "×"), node("p", previouslyApplied ? data.message :
        lowTrust ? "Recorded in the ledger without a forecast adjustment." : data.message));
    const steps = [...new Set((lastReview?.decisions || []).map((decision) => decision.what_would_verify).filter(Boolean))];
    if (steps.length) {
      const list = node("ul", undefined, "verification-checklist");
      for (const step of steps) list.append(node("li", step));
      verdict.append(node("h3", "What would verify this?"), list);
    }
  }
}

function fieldError(field, message = "") {
  const error = $("#" + field.id + "-error");
  error.textContent = message;
  error.hidden = !message;
  if (message) field.setAttribute("aria-invalid", "true");
  else field.removeAttribute("aria-invalid");
}

async function inject(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const submit = form.querySelector("button");
  const status = $("#inject-status");
  status.textContent = "";
  $("#inject-error").textContent = "";
  const fields = [...form.querySelectorAll("input, select, textarea")].filter((field) => field.willValidate && field.type !== "radio");
  for (const field of fields) fieldError(field, field.validationMessage);
  const invalid = fields.find((field) => !field.validity.valid);
  if (invalid) {
    announceError("#inject-error", "Correct the fields marked with an error.");
    invalid.focus();
    return;
  }
  submit.disabled = true;
  traceStarted = performance.now();
  traceTime = 0;
  traceFlagged = false;
  traceTier = undefined;
  lastReview = undefined;
  providerUnavailable = false;
  status.textContent = "Checking evidence…";
  $("#trace").replaceChildren();
  $("#analysis-cost").textContent = "";
  $("#comparison").replaceChildren();
  $("#verdict").replaceChildren();
  try {
    const payload = new FormData(form);
    payload.delete("mode");
    const response = await request("/api/inject", { method: "POST", body: payload });
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    while (true) {
      const { done, value } = await reader.read();
      buffer += decoder.decode(value, { stream: !done });
      const frames = buffer.split("\n\n");
      buffer = frames.pop();
      frames.forEach(renderEvent);
      if (done) break;
    }
    await loadDesk();
    if ($("#comparison table")) {
      status.textContent = "Evidence check finished. The trace and the comparison tables are ready.";
    } else {
      if (!$("#inject-error").textContent) announceError("#inject-error", "The evidence check ended without results.");
      status.textContent = "";
    }
  } catch (error) {
    status.textContent = "";
    announceError("#inject-error", error.message);
  } finally {
    submit.disabled = false;
    if (document.activeElement === document.body) submit.focus();
  }
}

$("#mode").addEventListener("change", (event) => {
  for (const group of document.querySelectorAll("[data-mode]")) {
    group.hidden = group.dataset.mode !== event.target.value;
    const field = group.querySelector("input, textarea");
    field.disabled = group.hidden;
    if (group.hidden) fieldError(field);
  }
});
$("#inject").addEventListener("input", (event) => {
  const field = event.target;
  if (field.getAttribute("aria-invalid") === "true") fieldError(field, field.validationMessage);
});
const textField = $("#text");
function updateCount() {
  $("#text-count").textContent = textField.value.length.toLocaleString("en-IN") + " / " +
    textField.maxLength.toLocaleString("en-IN") + " characters";
}
textField.addEventListener("input", updateCount);
updateCount();

for (const selector of ["#stock-search", "#stock-sector", "#stock-sort"]) {
  $(selector).addEventListener("input", renderResearch);
}
for (const selector of ["#doc-search", "#doc-tier", "#doc-status", "#doc-source"]) {
  $(selector).addEventListener("input", renderDocuments);
}
$("#stock-layout").addEventListener("click", (event) => {
  const list = $("#cards").classList.toggle("list-view");
  event.currentTarget.setAttribute("aria-pressed", String(list));
});
$("#retry-docs").addEventListener("click", loadDesk);
window.addEventListener("hashchange", () => route(true));
for (const skip of document.querySelectorAll('a[href="#main"]')) {
  skip.addEventListener("click", (event) => {
    event.preventDefault();
    $("#main").focus();
  });
}
route();

$("#citation").addEventListener("close", () => {
  citationRequest++;
  if (citationTrigger?.isConnected) citationTrigger.focus();
  else citationHeading?.focus();
});
$("#cite-jump").addEventListener("click", () => $("#cite-highlight")?.focus());
$("#citation").addEventListener("keydown", (event) => {
  if (event.key !== "Tab") return;
  const items = [...event.currentTarget.querySelectorAll(
    'button:not([hidden]), a[href]:not([hidden]), [tabindex="0"]'
  )];
  const first = items[0];
  const last = items.at(-1);
  const boundary = event.shiftKey ? first : last;
  if (document.activeElement === boundary) {
    event.preventDefault();
    (event.shiftKey ? last : first).focus();
  }
});
$("#refresh-sources").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  button.disabled = true;
  $("#source-error-alert").textContent = "";
  $("#source-status").textContent = "Checking sources…";
  try {
    const outcome = await (await request("/api/sources/refresh", { method: "POST" })).json();
    $("#source-status").textContent = outcome.offline ? "Live sources are disabled in offline mode." :
      "Retrieved " + outcome.news_documents + " news excerpts and " + outcome.announcements + " announcements.";
    await loadDesk();
  } catch (error) {
    $("#source-status").textContent = "";
    announceError("#source-error-alert", error.message);
  } finally {
    button.disabled = false;
    if (document.activeElement === document.body) button.focus();
  }
});
$("#inject").addEventListener("submit", inject);
loadDesk();
