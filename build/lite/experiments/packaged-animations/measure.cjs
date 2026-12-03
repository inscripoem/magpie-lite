const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const { chromium } = require("playwright");

async function measure(browser, variant, assets) {
  const context = await browser.newContext({ viewport: { width: 1100, height: 900 }, deviceScaleFactor: 2, reducedMotion: "no-preference" });
  let progress = { indexing: true, done: 0, files: 20, read: 0, bytes: 0 };
  let release;
  const indexPending = new Promise((resolve) => { release = resolve; });
  try {
    await context.addInitScript(() => {
      localStorage.setItem("magpie.usageTab", "sessions");
      window.animationProbe = { snapshots: 0, draws: 0, namedSurfaces: 0 };
      const transition = document.startViewTransition?.bind(document);
      if (transition) document.startViewTransition = (change) => {
        animationProbe.snapshots++;
        animationProbe.namedSurfaces = document.querySelectorAll(".nav-morph #side, .nav-morph .brand, .nav-morph #sideToggle, .nav-morph .top .actions, .nav-morph .view:not([hidden]), .nav-morph #nav button[data-view]").length;
        return transition(change);
      };
      const clear = CanvasRenderingContext2D.prototype.clearRect;
      CanvasRenderingContext2D.prototype.clearRect = function (...args) {
        if (this.canvas.classList.contains("si-canvas")) animationProbe.draws++;
        return clear.apply(this, args);
      };
    });
    const page = await context.newPage();
    page.setDefaultTimeout(7500);
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.route("**/*", async (route) => {
      const url = new URL(route.request().url());
      if (url.origin !== "http://magpie.test") return route.fulfill({ status: 404, body: "" });
      const json = (value) => route.fulfill({ json: value });
      const settings = { lang: "en", theme: "light", noBird: true };
      if (url.pathname === "/boot.js") return route.fulfill({ contentType: "text/javascript", body: "window.bootPrefs = {lang:'en',theme:'light',web:true};" });
      if (url.pathname === "/api/state") return json({ agents: [], profiles: [], settings });
      if (url.pathname === "/api/settings") return json(settings);
      if (url.pathname === "/api/providers") return json({ providers: [], presets: [], excluded: [], gateway: {running:true, window:true, mine:true, groups:[]} });
      if (url.pathname === "/api/groups") return json({ models: [], groups: [] });
      if (url.pathname === "/api/plugins") return json({ plugins: [] });
      if (url.pathname === "/api/sessions/progress") return json(progress);
      if (url.pathname === "/api/sessions") {
        await indexPending;
        return json({ sessions: [] });
      }
      if (url.pathname === "/api/sessions/stats") return json({ from: "", to: "", days: [], agents: {} });
      if (url.pathname.startsWith("/api/")) return json({});
      const name = url.pathname === "/" ? "index.html" : url.pathname.slice(1);
      const file = path.resolve(assets, name);
      assert(file.startsWith(assets + path.sep), "asset remains inside the extracted archive");
      const contentType = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml" }[path.extname(file)];
      try { return await route.fulfill({ body: await fs.readFile(file), contentType }); }
      catch { return route.fulfill({ status: 404, body: "" }); }
    });
    await page.goto("http://magpie.test/?view=usage", { timeout: 12000 });
    const hero = page.locator("#sessStats .sess-indexing");
    await hero.waitFor({ state: "visible" });
    assert.equal(await hero.getAttribute("role"), "status");
    assert.equal(await page.locator("#view-usage").getAttribute("aria-busy"), "true");
    const unknownAnimations = await page.evaluate(() => document.getAnimations().map((a) => a.animationName).filter(Boolean));
    const oldLayout = await page.evaluate(() => document.body.classList.contains("side-nav"));
    await page.locator("#sideToggle").press("Enter");
    await page.waitForFunction((side) => document.body.classList.contains("side-nav") !== side, oldLayout);
    await page.waitForFunction(() => !document.documentElement.classList.contains("nav-morph"));
    const side = await page.locator("#sideToggle").getAttribute("aria-pressed");
    assert.equal(await page.evaluate(() => document.body.classList.contains("side-nav")), side === "true");
    assert.equal(await page.evaluate(() => localStorage.getItem("magpie.navLayout")), side === "true" ? "side" : "top");
    progress = { indexing: true, done: 6, files: 20, read: 33, bytes: 100 };
    await page.waitForFunction(() => document.querySelector(".si-bar i").style.width === "33%");
    const client = await context.newCDPSession(page);
    await client.send("Performance.enable", { timeDomain: "threadTicks" });
    const op = () => page.evaluate(() => ({ ...animationProbe }));
    const perf = async () => Object.fromEntries((await client.send("Performance.getMetrics")).metrics.map(({ name, value }) => [name, value]));
    const lp = await op(), before = await perf();
    const t = performance.now();
    await new Promise((resolve) => setTimeout(resolve, 2400));
    const dt = performance.now() - t;
    const after = await perf(), rp = await op();
    const measured = {};
    for (const key of ["TaskDuration", "ScriptDuration", "LayoutDuration", "RecalcStyleDuration", "LayoutCount", "RecalcStyleCount"]) {
      measured[key] = after[key] - before[key];
    }
    const percent = await hero.locator(".si-pct b").innerText();
    progress = { indexing: false };
    const output = { variant, dt, draws: rp.draws - lp.draws, snapshots: rp.snapshots, namedSurfaceCandidates: rp.namedSurfaces, percent, side, unknownAnimations, measured };
    if (variant === "candidate") {
      assert.equal(output.draws, 0);
      assert.equal(output.snapshots, 0);
      assert(unknownAnimations.includes("si-spin"));
      assert(!unknownAnimations.includes("si-sweep"));
      assert.equal(percent, "33");
      await page.waitForFunction(() => document.querySelector(".sess-indexing.done .si-pct b")?.textContent === "100");
    }
    release();
    await hero.waitFor({ state: "detached" });
    assert.equal(await page.locator("#view-usage").getAttribute("aria-busy"), null);
    assert.deepEqual(errors, []);
    return output;
  } finally {
    release();
    await context.close();
  }
}
(async () => {
  const argv = process.argv.slice(2);
  assert.equal(argv.length, 2, "usage: measure.cjs BASELINE_ASSETS CANDIDATE_ASSETS");
  const [baseline, candidate] = argv.map((dir) => path.resolve(dir));
  const executablePath = process.env.CHROMIUM_EXECUTABLE_PATH;
  const browser = await chromium.launch(executablePath ? { executablePath } : {});
  try {
    const measurements = [
      await measure(browser, "baseline", baseline),
      await measure(browser, "candidate", candidate),
    ];
    console.log(JSON.stringify({ chromium: browser.version(), unit: "seconds of renderer main-thread CPU per interval in *Duration fields", measurements }, null, 2));
  } finally { await browser.close(); }
})().catch((error) => { console.error(error); process.exitCode = 1; });
