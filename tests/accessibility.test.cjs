const assert = require("node:assert/strict");
const { spawn } = require("node:child_process");
const { once } = require("node:events");
const { mkdtemp, rm } = require("node:fs/promises");
const { tmpdir } = require("node:os");
const { join } = require("node:path");
const { after, before, test } = require("node:test");
const { chromium } = require("playwright");

const axePath = require.resolve("axe-core/axe.min.js");
let workspace, server, baseURL, browser;

before(async () => {
  workspace = await mkdtemp(join(tmpdir(), "signal-a11y-"));
  server = spawn(process.env.PYTHON || ".venv/bin/python", [
    "-m", "uvicorn", "signal_desk.app:app", "--host", "127.0.0.1", "--port", "0",
  ], {
    env: {
      ...process.env,
      SIGNAL_OFFLINE: "1",
      SIGNAL_DB: join(workspace, "desk.sqlite3"),
      SIGNAL_PRICE_SNAPSHOTS: "data/prices",
      SIGNAL_FILINGS_DIR: workspace,
      LLM_PROVIDER: "gemini",
      GEMINI_API_KEY: "",
    },
  });
  server.stdout.resume();
  baseURL = await new Promise((resolve, reject) => {
    let output = "";
    const timer = setTimeout(() => reject(new Error("Server did not start:\n" + output)), 15_000);
    server.once("error", (error) => { clearTimeout(timer); reject(error); });
    server.once("exit", () => { clearTimeout(timer); reject(new Error(output)); });
    server.stderr.on("data", (chunk) => {
      output += chunk;
      const match = output.match(/Uvicorn running on (http:\/\/127\.0\.0\.1:\d+)/);
      if (match) {
        clearTimeout(timer);
        resolve(match[1]);
      }
    });
  });
  browser = await chromium.launch({ executablePath: process.env.CHROMIUM_EXECUTABLE });
});

after(async () => {
  await browser?.close();
  if (server?.pid && server.exitCode === null && server.signalCode === null) {
    server.kill();
    await once(server, "exit");
  }
  if (workspace) await rm(workspace, { recursive: true, force: true });
});

async function openDesk(page) {
  await page.goto(baseURL);
  await page.locator("#cards .card").first().waitFor();
}

async function scan(page, view, theme) {
  assert.equal(await page.locator("html").getAttribute("data-theme"), theme);
  await page.addScriptTag({ path: axePath });
  const issues = await page.evaluate(async () => {
    const { violations } = await window.axe.run({ rules: { "target-size": { enabled: true } } });
    return violations.map(({ id, nodes }) => ({ id, targets: nodes.map(({ target }) => target) }));
  });
  const count = issues.reduce((total, issue) => total + issue.targets.length, 0);
  console.log(`${theme} ${view}: ${issues.length} rules, ${count} affected elements`);
  return issues;
}

async function checkReflow(page) {
  for (const [width, scale] of [[320, 1], [640, 2]]) {
    await page.setViewportSize({ width, height: 900 });
    const fits = await page.evaluate((zoom) => {
      const root = document.documentElement;
      root.style.zoom = zoom;
      return root.scrollWidth <= root.clientWidth;
    }, scale);
    assert.ok(fits, `page scrolls horizontally at ${width}px and ${scale * 100}% scale`);
  }
  await page.evaluate(() => { document.documentElement.style.zoom = ""; });
  await page.setViewportSize({ width: 320, height: 900 });
}

async function checkTargets(page) {
  const undersized = await page.evaluate(() => {
    const controls = document.querySelectorAll("button, a[href], input, select, textarea, summary");
    return [...controls].filter((element) => {
      const { width, height } = element.getBoundingClientRect();
      return width > 0 && height > 0 && (width < 44 || height < 44);
    }).map((element) => element.textContent || element.id);
  });
  assert.deepEqual(undersized, [], "visible controls should have 44px targets");
}

async function checkContrast(page) {
  const pairs = await page.evaluate(() => {
    const root = getComputedStyle(document.documentElement);
    const color = (token) => root.getPropertyValue("--" + token).trim();
    const submit = document.querySelector(".primary");
    const enabled = getComputedStyle(submit);
    const primary = ["primary button", enabled.color, enabled.backgroundColor, 4.5];
    submit.disabled = true;
    const disabled = getComputedStyle(submit);
    const pairs = [
      ["muted text on page", color("muted"), color("page"), 4.5],
      ["muted text on panel", color("muted"), color("panel"), 4.5],
      primary,
      ["error text", color("bad"), color("panel"), 4.5],
      ["disabled button", disabled.color, disabled.backgroundColor, 4.5],
      ["cited passage", "#222222", color("mark"), 4.5],
      ["focus ring on page", color("accent"), color("page"), 3],
      ["focus ring on panel", color("accent"), color("panel"), 3],
      ["control boundary on page", color("control-line"), color("page"), 3],
      ["control boundary on panel", color("control-line"), color("panel"), 3],
    ];
    submit.disabled = false;
    return pairs;
  });
  const luminance = (color) => {
    const channels = color.startsWith("#")
      ? color.slice(1).match(/../g).map((value) => parseInt(value, 16) / 255)
      : color.match(/\d+/g).map((value) => Number(value) / 255);
    const weights = [0.2126, 0.7152, 0.0722];
    return channels.reduce((sum, value, index) => {
      const linear = value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
      return sum + weights[index] * linear;
    }, 0);
  };
  for (const [label, foreground, background, threshold] of pairs) {
    const [low, high] = [luminance(foreground), luminance(background)].sort((a, b) => a - b);
    const ratio = (high + 0.05) / (low + 0.05);
    assert.ok(ratio >= threshold, `${label}: ${ratio.toFixed(2)}:1 is below ${threshold}:1`);
  }
}

for (const theme of ["light", "dark"]) {
  test(`axe checks the dashboard, Inject results, and scorecard in ${theme} mode`, async () => {
    const page = await browser.newPage({ colorScheme: theme, reducedMotion: "reduce", viewport: { width: 320, height: 900 } });
    try {
      const allIssues = {};
      await openDesk(page);
      allIssues.dashboard = await scan(page, "/", theme);
      await checkReflow(page);
      await checkContrast(page);
      await checkTargets(page);
      assert.equal(await page.evaluate(() => getComputedStyle(document.documentElement).scrollBehavior), "auto");

      await page.getByLabel("Claimed source").fill("Accessibility test");
      await page.getByLabel("Item text").fill("This is an accessibility test document.");
      await page.getByRole("button", { name: "Run evidence check" }).click();
      await page.getByText("Before and after paper allocations", { exact: true }).waitFor();
      await page.locator("#inject-status").filter({ hasText: "Evidence check finished" }).waitFor();
      allIssues.inject = await scan(page, "Inject results", theme);
      await checkReflow(page);
      await checkTargets(page);

      await page.goto(baseURL + "/scorecard");
      await page.locator("#scenario-table tbody tr").first().waitFor();
      allIssues.scorecard = await scan(page, "/scorecard", theme);
      await checkReflow(page);
      await checkTargets(page);
      assert.deepEqual(allIssues, { dashboard: [], inject: [], scorecard: [] });
    } finally {
      await page.close();
    }
  });
}

test("keyboard navigation, validation, failure announcements, and citation focus", async () => {
  const page = await browser.newPage({ viewport: { width: 320, height: 900 } });
  try {
    await openDesk(page);
    await page.keyboard.press("Tab");
    assert.equal(await page.locator(":focus").innerText(), "Skip to content");
    assert.equal(await page.locator(":focus").evaluate((element) => getComputedStyle(element).outlineStyle), "solid");
    await page.keyboard.press("Enter");
    assert.equal(await page.locator(":focus").getAttribute("id"), "main");

    const theme = page.getByRole("button", { name: "Dark theme" });
    await theme.focus();
    const pressed = await theme.getAttribute("aria-pressed");
    await page.keyboard.press("Space");
    assert.notEqual(await theme.getAttribute("aria-pressed"), pressed);

    const submit = page.getByRole("button", { name: "Run evidence check" });
    await submit.focus();
    await page.keyboard.press("Enter");
    assert.equal(await page.locator(":focus").getAttribute("id"), "source");
    assert.equal(await page.getByLabel("Claimed source").getAttribute("aria-invalid"), "true");
    assert.match(await page.locator("#source-error").innerText(), /\S/);
    assert.match(await page.locator("#inject-error[role=alert]").innerText(), /Correct the fields/);

    await page.getByLabel("Claimed source").fill("Accessibility test");
    assert.equal(await page.getByLabel("Claimed source").getAttribute("aria-invalid"), null);
    await page.getByLabel("Input type").selectOption("pdf");
    assert.ok(await page.getByLabel("PDF file").isVisible());
    assert.ok(await page.locator("#text").isDisabled());
    await page.getByLabel("Input type").selectOption("url");
    assert.ok(await page.getByLabel("Public HTTPS URL").isVisible());
    await page.getByLabel("Input type").selectOption("text");
    await page.getByLabel("Item text").fill("This is an accessibility test document.");

    await page.route("**/api/inject", async (route) => {
      await page.locator("#inject-status").filter({ hasText: "Checking evidence" }).waitFor();
      await route.fulfill({ status: 503, body: "Unavailable" });
    }, { times: 1 });
    await submit.focus();
    await page.keyboard.press("Enter");
    await page.locator("#inject-error[role=alert]").filter({ hasText: "503" }).waitFor();
    assert.equal(await page.locator(":focus").innerText(), "Run evidence check");

    const desk = await (await page.request.get(baseURL + "/api/desk")).json();
    const quote = "A cited passage.";
    await page.route("**/api/inject", (route) => route.fulfill({
      contentType: "text/event-stream",
      body: [
        `event: verification\ndata: ${JSON.stringify({
          message: "Citation verified.",
          claims: [{ claim: quote, doc_id: "a11y-citation", span: [0, quote.length] }],
        })}\n\n`,
        `event: forecast\ndata: ${JSON.stringify({
          message: "Forecast reviewed.", before: desk.forecasts, after: desk.forecasts,
        })}\n\n`,
        `event: portfolio\ndata: ${JSON.stringify({
          message: "Portfolio reviewed.", before: desk.portfolio, after: desk.portfolio,
        })}\n\n`,
      ].join(""),
    }));
    await page.route("**/api/evidence/a11y-citation", (route) => route.fulfill({
      json: { source: "Accessibility test", tier: 1, fetched_at: "2026-12-10", text: quote },
    }));
    await page.keyboard.press("Enter");
    const trigger = page.getByRole("button", { name: quote });
    await trigger.focus();
    await page.keyboard.press("Enter");

    const modal = page.getByRole("dialog", { name: "Evidence" });
    await modal.waitFor();
    assert.equal(await modal.getAttribute("aria-modal"), "true");
    const jump = modal.getByRole("button", { name: "Jump to cited passage" });
    await jump.waitFor();
    assert.equal(await page.locator(":focus").innerText(), "Close");
    await page.keyboard.press("Shift+Tab");
    assert.equal(await page.locator(":focus").getAttribute("id"), "cite-highlight");
    await page.keyboard.press("Tab");
    assert.equal(await page.locator(":focus").innerText(), "Close");
    await page.keyboard.press("Tab");
    assert.equal(await page.locator(":focus").innerText(), "Jump to cited passage");
    await page.keyboard.press("Enter");
    assert.equal(await page.locator(":focus").getAttribute("id"), "cite-highlight");
    await page.keyboard.press("Escape");
    await modal.waitFor({ state: "hidden" });
    await page.waitForFunction(() => document.activeElement?.textContent === "A cited passage.");

    const scroll = page.getByRole("region", { name: "Forecast probability comparison" });
    await scroll.focus();
    await page.keyboard.press("ArrowRight");
    await page.waitForFunction(() => document.activeElement?.scrollLeft > 0);
  } finally {
    await page.close();
  }
});
