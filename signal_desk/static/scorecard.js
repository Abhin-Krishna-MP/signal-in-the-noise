"use strict";

const score = (selector) => document.querySelector(selector);
const rate = new Intl.NumberFormat("en-IN", { style: "percent", maximumFractionDigits: 1 });
let results = [];

function element(tag, text, className) {
  const item = document.createElement(tag);
  if (text) item.textContent = text;
  if (className) item.className = className;
  return item;
}

function passed(cases) {
  return cases.filter((item) => item.result === "PASS").length;
}

function renderSummary(categories) {
  const panel = element("section", "", "panel score-overview");
  const total = results.length;
  const count = passed(results);
  const ratio = total ? count / total : 0;
  const ring = element("div", "", "score-ring");
  const ns = "http://www.w3.org/2000/svg";
  const graphic = document.createElementNS(ns, "svg");
  graphic.setAttribute("viewBox", "0 0 100 100");
  graphic.setAttribute("aria-hidden", "true");
  for (const className of ["score-track", "score-fill"]) {
    const circle = document.createElementNS(ns, "circle");
    for (const [name, value] of Object.entries({ cx: 50, cy: 50, r: 44, pathLength: 100, class: className })) {
      circle.setAttribute(name, value);
    }
    if (className === "score-fill") circle.setAttribute("stroke-dasharray", (ratio * 100) + " 100");
    graphic.append(circle);
  }
  ring.append(graphic, element("strong", rate.format(ratio)));
  const numbers = element("div");
  numbers.append(element("h2", "Test summary"), element("p", count + " of " + total + " passed"),
    element("p", results.filter((item) => item.result === "FAIL").length + " failed", "muted"));
  panel.append(ring, numbers);
  const breakdown = element("section", "", "panel");
  breakdown.append(element("h2", "Pass rate by category"));
  for (const category of categories) {
    const cases = results.filter((item) => item.category === category);
    const row = element("div", "", "score-category");
    const label = category + " · " + passed(cases) + " of " + cases.length + " passed";
    const progress = element("progress");
    progress.max = cases.length;
    progress.value = passed(cases);
    progress.setAttribute("aria-label", label);
    row.append(element("p", label), progress);
    breakdown.append(row);
  }
  score("#scorecard-summary").replaceChildren(panel, breakdown);
}

function renderCases() {
  const query = score("#score-search").value.trim().toLowerCase();
  const category = score("#score-category").value;
  const status = score("#score-status").value;
  const visible = results.filter((item) => (!query || (item.scenario + " " + item.category).toLowerCase().includes(query)) &&
    (!category || item.category === category) && (!status || item.result === status));
  const body = score("#scenario-table tbody");
  body.replaceChildren();
  score("#scorecard-results").hidden = !visible.length;
  score("#case-detail").hidden = true;
  score("#score-filter-status").textContent = visible.length ?
    visible.length + " of " + results.length + " cases shown" : "No cases match the current filters.";
  for (const item of visible) {
    const row = body.insertRow();
    const scenario = element("th", item.scenario);
    scenario.scope = "row";
    row.append(scenario);
    row.insertCell().textContent = item.category;
    const result = element("span", "", "status-pill " + (item.result === "PASS" ? "positive" : "danger"));
    const icon = element("span", item.result === "PASS" ? "✓" : "×");
    icon.setAttribute("aria-hidden", "true");
    result.append(icon, " " + item.result);
    row.insertCell().append(result);
    const details = element("a", "View details", "button-link");
    details.href = "#case-detail";
    details.setAttribute("aria-label", "View details for " + item.scenario);
    details.addEventListener("click", () => {
      const panel = score("#case-detail");
      panel.replaceChildren(element("h2", item.scenario), element("p", item.category), element("p", "Recorded result: " + item.result));
      panel.hidden = false;
      panel.focus();
    });
    row.insertCell().append(details);
  }
}

async function loadScorecard() {
  const status = score("#scorecard-status");
  try {
    const response = await fetch("/static/scorecard.json");
    if (!response.ok) throw new Error("Scorecard unavailable.");
    results = (await response.json()).cases;
    const categories = [...new Set(results.map((item) => item.category))];
    score("#score-category").append(...categories.map((category) => new Option(category)));
    renderSummary(categories);
    renderCases();
    score("#scorecard-summary").hidden = false;
    score("#scorecard-content").hidden = false;
    status.textContent = passed(results) + " of " + results.length + " passed.";
  } catch {
    status.textContent = "";
    score("#scorecard-error").textContent = "Error: Scorecard unavailable.";
  }
}

for (const selector of ["#score-search", "#score-category", "#score-status"]) {
  score(selector).addEventListener("input", renderCases);
}
loadScorecard();
