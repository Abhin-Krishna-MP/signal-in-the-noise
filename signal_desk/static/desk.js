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

function evidenceLink(text, id, span) {
  const button = node("button", text);
  button.type = "button";
  button.addEventListener("click", () => openEvidence(id, span, button));
  return button;
}

async function request(path, options) {
  const response = await fetch(path, options);
  if (!response.ok) throw new Error("Request failed (" + response.status + ").");
  return response;
}

let citationTrigger;
let citationRequest = 0;

async function openEvidence(id, span, trigger) {
  citationTrigger = trigger;
  const current = ++citationRequest;
  const dialog = $("#citation");
  const body = $("#cite-text");
  const link = $("#cite-url");
  $("#cite-meta").textContent = "";
  link.hidden = true;
  body.textContent = "Loading evidence…";
  if (!dialog.open) dialog.showModal();
  try {
    const evidence = await (await request("/api/evidence/" + encodeURIComponent(id))).json();
    if (current !== citationRequest) return;
    $("#cite-meta").textContent = evidence.source + " · Tier " + evidence.tier + " · " + evidence.fetched_at;
    if (evidence.url?.startsWith("https://")) {
      link.href = evidence.url;
      link.hidden = false;
    }
    const characters = Array.from(evidence.text);
    if (span) {
      const [start, end] = span;
      const highlight = node("mark", characters.slice(start, end).join(""));
      body.replaceChildren(characters.slice(0, start).join(""), highlight, characters.slice(end).join(""));
      highlight.scrollIntoView({ block: "center" });
    } else {
      body.textContent = evidence.text;
    }
  } catch (error) {
    if (current === citationRequest) body.textContent = error.message;
  }
}

function table(headers, rows) {
  const result = node("table");
  const head = result.createTHead().insertRow();
  for (const name of headers) {
    const cell = node("th", name);
    cell.scope = "col";
    head.append(cell);
  }
  const body = result.createTBody();
  for (const values of rows) {
    const row = body.insertRow();
    for (const [value, className] of values) row.append(node("td", value, className));
  }
  return result;
}

function allocationRows(portfolio) {
  return [["Cash", portfolio.cash], ...portfolio.allocations.map((row) => [row.ticker, row.weight])];
}

function renderPortfolio(portfolio) {
  const drawdown = portfolio.drawdown === null ? "Unavailable" : percent(portfolio.drawdown);
  $("#allocation").replaceChildren(
    node("p", "Nifty 50 drawdown from its 60-session high: " + drawdown, "muted"),
    table(["Paper allocation", "Weight"], allocationRows(portfolio).map(([name, weight]) => [[name], [percent(weight)]])),
    table(["Constraint", "Status", "Limit"], portfolio.constraints.map((rule) => [
      [rule.name], [rule.passed ? "PASS" : "FAIL", rule.passed ? "pass" : "fail"], [rule.detail],
    ])),
  );
}

function researchCard(forecast, badge) {
  const card = node("article", undefined, "card");
  const definition = node("dl");
  const ticker = forecast.ticker.replace(/\.NS$/, "");
  const why = node("dd", "Quant baseline " + percent(forecast.quant_probability) +
    " using relative momentum and stock volatility.");
  for (const [index, id] of forecast.price_doc_ids.entries()) {
    why.append(" ", evidenceLink(index === 0 ? "Stock close" : "Index close", id));
  }
  if (forecast.nudges.length) {
    const citations = node("ul");
    for (const nudge of forecast.nudges) {
      const item = node("li");
      const claim = nudge.evidence;
      item.append(evidenceLink(claim.claim, claim.doc_id, claim.span));
      citations.append(item);
    }
    why.append(citations);
  }
  definition.append(
    node("dt", "What we think"),
    node("dd", percent(forecast.probability) + " chance of outperforming Nifty 50", "probability"),
    node("dt", "Why"), why,
    node("dt", "What could be wrong"),
    node("dd", "Historical momentum can reverse. A filing or market event can outdate the price history."),
    node("dt", "What would change our mind"),
    node("dd", "A shift in relative momentum or volatility, or new relevant evidence with a verified citation."),
  );
  const heading = node("h3", ticker);
  heading.append(" ", node("span", badge, "price-badge"));
  card.append(heading, node("p", "Forecast as of " + forecast.as_of), definition);
  return card;
}

function priceCard(ticker, price) {
  const card = node("article", undefined, "card");
  const heading = node("h3", ticker.replace(/\.NS$/, ""));
  card.append(heading);
  if (!price) {
    card.append(node("p", "Data unavailable"));
    return card;
  }
  heading.append(" ", node("span", price.badge, "price-badge"));
  const close = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR" }).format(price.close);
  card.append(node("p", close + " close as of " + price.as_of), node("p", "Forecast unavailable", "muted"));
  return card;
}

async function loadDesk() {
  try {
    const state = await (await request("/api/desk")).json();
    const forecastCount = state.forecasts.length;
    $("#status").textContent = forecastCount ? forecastCount + " forecasts · 20 trading sessions" : "No forecasts available.";
    $("#price-warning").hidden = !state.stale_prices;
    const forecasts = new Map(state.forecasts.map((row) => [row.ticker, row]));
    $("#cards").replaceChildren(...Object.entries(state.prices).map(([ticker, price]) => {
      const forecast = forecasts.get(ticker);
      return forecast ? researchCard(forecast, price.badge) : priceCard(ticker, price);
    }));
    $("#documents").replaceChildren(...state.documents.map((doc) => {
      const item = node("li");
      item.append(evidenceLink(doc.source + " · Tier " + doc.tier, doc.id));
      return item;
    }));
    renderPortfolio(state.portfolio);
  } catch (error) {
    $("#status").textContent = error.message;
    $("#allocation").textContent = "Allocation unavailable.";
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
  section.append(table([stage === "forecast" ? "Ticker" : "Allocation", "Before", "After"], names.map((name) => [
    [name], [percent(before.get(name) ?? 0)], [percent(after.get(name) ?? 0)],
  ])));
  $("#comparison").append(section);
}

function renderEvent(frame) {
  const lines = frame.split("\n");
  const stage = lines.find((line) => line.startsWith("event: "))?.slice(7);
  const dataText = lines.find((line) => line.startsWith("data: "))?.slice(6);
  if (!stage || !dataText) return;
  const data = JSON.parse(dataText);
  if (data.usage) {
    const usage = data.usage;
    const cost = usage.estimated_usd === null ? "cost unavailable" : "$" + usage.estimated_usd.toFixed(6) + " estimated";
    $("#analysis-cost").hidden = false;
    $("#analysis-cost").textContent = usage.input_tokens + " input + " + usage.output_tokens +
      " output tokens · " + cost + " · " + usage.cache_hits + " cache hits";
  }
  const line = node("li");
  line.append(node("strong", labels[stage] || stage), " — " + data.message);
  if (data.flags?.length) line.append(" " + data.flags.join(". ") + ".");
  if (data.decisions?.length) {
    const details = node("ul");
    for (const decision of data.decisions) {
      const item = node("li");
      item.append(node("strong", decision.ticker + " · " + decision.status), " — " + decision.reason);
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
}

async function inject(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const submit = form.querySelector("button");
  submit.disabled = true;
  $("#trace").replaceChildren();
  $("#analysis-cost").hidden = true;
  $("#comparison").replaceChildren();
  try {
    const response = await request("/api/inject", { method: "POST", body: new FormData(form) });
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
  } catch (error) {
    $("#trace").append(node("li", error.message, "fail"));
  } finally {
    submit.disabled = false;
    if (document.activeElement === document.body) submit.focus();
  }
}

$("#mode").addEventListener("change", (event) => {
  for (const label of document.querySelectorAll("[data-mode]")) {
    label.hidden = label.dataset.mode !== event.target.value;
    label.querySelector("input, textarea").disabled = label.hidden;
  }
});
$("#theme").addEventListener("click", () => {
  const theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = theme;
  $("#theme").setAttribute("aria-pressed", String(theme === "dark"));
  localStorage.setItem("theme", theme);
});
document.documentElement.dataset.theme = localStorage.getItem("theme") ||
  (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
$("#theme").setAttribute("aria-pressed", String(document.documentElement.dataset.theme === "dark"));
$("#citation").addEventListener("close", () => {
  citationRequest++;
  if (citationTrigger?.isConnected) citationTrigger.focus();
});
$("#refresh-sources").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  button.disabled = true;
  $("#source-status").textContent = "Checking sources…";
  try {
    const outcome = await (await request("/api/sources/refresh", { method: "POST" })).json();
    $("#source-status").textContent = outcome.offline ? "Live sources are disabled in offline mode." :
      "Retrieved " + outcome.news_documents + " news excerpts and " + outcome.announcements + " announcements.";
    await loadDesk();
  } catch (error) {
    $("#source-status").textContent = error.message;
  } finally {
    button.disabled = false;
  }
});
$("#inject").addEventListener("submit", inject);
loadDesk();
