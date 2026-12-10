"use strict";

document.documentElement.dataset.theme = localStorage.getItem("theme") ||
  (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");

async function loadScorecard() {
  const status = document.querySelector("#scorecard-status");
  const table = document.querySelector("#scenario-table");
  try {
    const response = await fetch("/static/scorecard.json");
    if (!response.ok) throw new Error("Scorecard unavailable.");
    const report = await response.json();
    const passed = report.cases.filter((item) => item.result === "PASS").length;
    for (const item of report.cases) {
      const row = table.tBodies[0].insertRow();
      const scenario = document.createElement("th");
      scenario.scope = "row";
      scenario.textContent = item.scenario;
      row.append(scenario);
      row.insertCell().textContent = item.category;
      const result = row.insertCell();
      result.textContent = item.result;
      result.className = item.result === "PASS" ? "pass" : "fail";
    }
    document.querySelector("#scorecard-results").hidden = false;
    status.textContent = passed + " of " + report.cases.length + " passed.";
  } catch {
    status.textContent = "";
    document.querySelector("#scorecard-error").textContent = "Error: Scorecard unavailable.";
  }
}

loadScorecard();
