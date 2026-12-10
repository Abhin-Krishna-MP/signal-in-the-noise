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
  if (!response.ok) throw new Error("Request failed (" + response.status + ").");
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
  citationHeading = trigger.closest("section")?.querySelector("h2");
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
    $("#cite-meta").textContent = evidence.source + " · Tier " + evidence.tier + " · " + evidence.fetched_at;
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
      body.replaceChildren(characters.slice(0, start).join(""), highlight, characters.slice(end).join(""));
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
    const heading = node("th", label);
    heading.scope = "row";
    row.append(heading);
    for (const [value, className] of data) row.append(node("td", value, className));
  }
  scroll.append(result);
  return scroll;
}

function allocationRows(portfolio) {
  return [["Cash", portfolio.cash], ...portfolio.allocations.map((row) => [row.ticker, row.weight])];
}

function renderPortfolio(portfolio) {
  const drawdown = portfolio.drawdown === null ? "Unavailable" : percent(portfolio.drawdown);
  $("#allocation").replaceChildren(
    node("p", "Nifty 50 drawdown from its 60-session high: " + drawdown, "muted"),
    table("Paper allocation weights", ["Holding", "Weight"],
      allocationRows(portfolio).map(([name, weight]) => [[name], [percent(weight)]])),
    table("Portfolio constraints", ["Constraint", "Status", "Limit"], portfolio.constraints.map((rule) => [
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
    const label = index === 0 ? "Stock close" : "Index close";
    why.append(" ", evidenceLink(label, id, undefined, label + " for " + ticker + " forecast"));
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
  $("#desk-error").textContent = "";
  $("#status").textContent = "Loading forecasts and paper allocation…";
  $("#cards").setAttribute("aria-busy", "true");
  try {
    const state = await (await request("/api/desk")).json();
    const forecastCount = state.forecasts.length;
    $("#status").textContent = forecastCount ? forecastCount + " forecasts · 20 trading sessions" : "No forecasts available.";
    $("#price-warning").textContent = state.stale_prices ? "Some displayed market data is more than 7 days old." : "";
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
    $("#status").textContent = "";
    announceError("#desk-error", error.message);
    $("#allocation").textContent = "Allocation unavailable.";
  } finally {
    $("#cards").removeAttribute("aria-busy");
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
  section.append(table(caption, [stage === "forecast" ? "Ticker" : "Holding", "Before", "After"], names.map((name) => [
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
  if (stage === "error") {
    announceError("#inject-error", data.message);
    return;
  }
  const unavailable = data.decisions?.find((decision) => decision.status === "LLM unavailable");
  if (data.unavailable || unavailable) announceError("#inject-error", unavailable?.reason || data.message);
  if (data.usage) {
    const usage = data.usage;
    const cost = usage.estimated_usd === null ? "cost unavailable" : "$" + usage.estimated_usd.toFixed(6) + " estimated";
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
  const fields = [...form.querySelectorAll("input, select, textarea")].filter((field) => field.willValidate);
  for (const field of fields) fieldError(field, field.validationMessage);
  const invalid = fields.find((field) => !field.validity.valid);
  if (invalid) {
    announceError("#inject-error", "Correct the fields marked with an error.");
    invalid.focus();
    return;
  }
  submit.disabled = true;
  status.textContent = "Checking evidence…";
  $("#trace").replaceChildren();
  $("#analysis-cost").textContent = "";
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
