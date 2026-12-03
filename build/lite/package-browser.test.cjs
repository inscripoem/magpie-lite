// Exercise the actual Lite archive after extraction, including the
// masking details that depend on the demonstration's inert state.
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const { test } = require("node:test");
const { chromium, webkit } = require("playwright");

const assets = process.env.LITE_ASSETS;
const key = "1792987654321000001";
const placeholder = "{{EMAIL_aaaa1111}}";
const record = {
  key, t: new Date().toISOString(), what: "chat", route: "messages", agent: "claude",
  provider: "anthropic", model: "fixture-model", n: 1,
  values: [{ p: placeholder, k: "EMAIL", b: "rule", h: "a", l: 21, n: 1, known: true }],
};

function fixture(lang, requests, options = {}, assetRoot = assets) {
  const settings = { theme: "light", lang, tray: "panel", redact: true, redactPersonal: false, ...options };
  return async (route) => {
    const url = new URL(route.request().url());
    requests.push(url.pathname);
    const json = (value) => route.fulfill({ json: value });
    if (url.origin !== "http://magpie.test") return route.fulfill({ status: 404, body: "" });
    if (url.pathname === "/boot.js") return route.fulfill({ contentType: "text/javascript", body: `window.bootPrefs = ${JSON.stringify({ lang, theme: "light", web: true })};` });
    if (url.pathname === "/api/state") return json({ agents: [{ id: "claude", name: "Claude Code", fields: [] }], profiles: [], settings });
    if (url.pathname === "/api/settings") return json(settings);
    if (url.pathname === "/api/providers") return json({ providers: [{ id: "anthropic", name: "Anthropic", models: [], agents: [] }], presets: [], excluded: [], gateway: { running: true, window: true, mine: true, models: 0, calls: [], groups: [] } });
    if (url.pathname === "/api/plugins") return json({ plugins: [] });
    if (url.pathname === "/api/groups") return json({ models: [], groups: [] });
    if (url.pathname === "/api/masking/summary") return json({ days: [], hours: [], requests: 1, n: 1, distinct: 1, blocked: 0, kinds: [{ name: "EMAIL", n: 1, distinct: 1 }], by: { rule: 1 }, agents: [], providers: [], values: [] });
    if (url.pathname === "/api/masking/records") return json({ records: [record], more: false });
    if (url.pathname === "/api/masking/record") return json(record);
    if (url.pathname === "/api/masking/values") return json({ values: { [placeholder]: "alice@fixture.invalid" } });
    if (url.pathname === "/api/masking/sent") return json({ body: JSON.stringify({ messages: [{ role: "user", content: placeholder }] }) });
    if (url.pathname.startsWith("/api/")) return json({});
    const name = url.pathname === "/" ? "index.html" : url.pathname.slice(1);
    const file = path.resolve(assetRoot, name);
    assert(file.startsWith(path.resolve(assetRoot) + path.sep), "asset remains inside the extracted archive");
    const contentType = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".png": "image/png" }[path.extname(file)];
    try { return await route.fulfill({ body: await fs.readFile(file), contentType }); }
    catch { return route.fulfill({ status: 404, body: "" }); }
  };
}

test("Lite's packaged masking page retains request details in every language and width", async (t) => {
  assert(assets, "set LITE_ASSETS to the extracted assets/ directory");
  const engine = process.env.BROWSER || "chromium";
  const options = engine !== "webkit" && process.env.CHROMIUM_EXECUTABLE_PATH ? { executablePath: process.env.CHROMIUM_EXECUTABLE_PATH } : {};
  const browser = await (engine === "webkit" ? webkit : chromium).launch(options);
  t.after(() => browser.close());
  const languages = (process.env.LITE_LANGUAGES || "en,zh,zh-TW,ja,de").split(",");
  const widths = (process.env.LITE_WIDTHS || "1100,420").split(",").map(Number);
  for (const lang of languages) for (const width of widths) await t.test(`${engine} ${lang} ${width}px`, async () => {
    const context = await browser.newContext({ viewport: { width, height: 900 }, reducedMotion: "reduce" });
    try {
      const page = await context.newPage();
      page.setDefaultTimeout(10000);
      page.setDefaultNavigationTimeout(60000);
      const errors = [], requests = [];
      page.on("pageerror", (error) => errors.push(error.message));
      await page.route("**/*", fixture(lang, requests));
      await page.goto("http://magpie.test/?view=masking");
      await page.locator("#view-masking").waitFor({ state: "visible" });
      await page.waitForFunction(() => typeof maskOneOpen === "function" && state !== null);
      await page.evaluate((id) => maskOneOpen(id), key);
      await page.locator("#maskOne").waitFor({ state: "visible" });
      await page.waitForFunction(() => maskO && maskO.sent !== undefined);
      // Values stay obscured until the user picks one, as in upstream.
      await page.locator("#maskOne .msk-val").first().click();
      assert.equal(await page.locator("#maskOne .msk-vshown").first().innerText(),
        "alice@fixture.invalid", "local original values can still be inspected on demand");
      await page.evaluate(() => maskOneClose());
      await page.locator("#maskList").waitFor({ state: "visible" });
      assert.equal(await page.locator("#maskDemo").isVisible(), false, "no decorative demonstration");
      assert.equal(await page.locator("#view-masking video").count(), 0, "no video decoder");
      assert.deepEqual(requests.filter((name) => /xq_.*\.(jpg|webm)$/.test(name)), [], "no decorative media was requested");
      assert.deepEqual(errors, [], "no page errors in the packaged variant");
    } finally { await context.close(); }
  });
});

test("Lite's packaged sidebar and session index preserve keyboard access and readable progress", async (t) => {
  assert(assets, "set LITE_ASSETS to the extracted assets/ directory");
  const engine = process.env.BROWSER || "chromium";
  const options = engine !== "webkit" && process.env.CHROMIUM_EXECUTABLE_PATH ? { executablePath: process.env.CHROMIUM_EXECUTABLE_PATH } : {};
  const browser = await (engine === "webkit" ? webkit : chromium).launch(options);
  t.after(() => browser.close());
  const context = await browser.newContext({ viewport: { width: 1100, height: 900 }, reducedMotion: "no-preference" });
  let progress = { indexing: true, done: 0, files: 20, read: 0, bytes: 0 };
  let releaseIndex;
  const indexPending = new Promise((resolve) => { releaseIndex = resolve; });
  try {
    await context.addInitScript(() => {
      localStorage.setItem("magpie.usageTab", "sessions");
      window.snapshotCalls = 0;
      const transition = document.startViewTransition?.bind(document);
      if (transition) document.startViewTransition = (change) => {
        window.snapshotCalls++;
        return transition(change);
      };
    });
    const page = await context.newPage();
    page.setDefaultTimeout(10000);
    page.setDefaultNavigationTimeout(60000);
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.route("**/*", fixture("en", [], { noBird: true }));
    await page.route("http://magpie.test/api/sessions**", async (route) => {
      switch (new URL(route.request().url()).pathname) {
        case "/api/sessions/progress":
          return route.fulfill({ json: progress });
        case "/api/sessions":
          await indexPending;
          return route.fulfill({ json: { sessions: [] } });
        case "/api/sessions/stats":
          return route.fulfill({ json: { from: "", to: "", days: [], agents: {} } });
        default:
          return route.fulfill({ json: {} });
      }
    });
    await page.goto("http://magpie.test/?view=usage");
    const view = page.locator("#view-usage");
    const hero = view.getByRole("status").filter({ hasText: "Indexing your sessions" });
    await hero.waitFor({ state: "visible" });
    assert.equal(await view.getAttribute("aria-busy"), "true");
    assert.equal(await hero.locator(".si-pct").isVisible(), false, "unknown progress has no percentage");
    assert.equal(await hero.locator("canvas").count(), 1, "the original reduced-motion illustration remains");
    assert.equal(await hero.locator(".si-spin").evaluate((el) => getComputedStyle(el).animationName), "si-spin");
    assert.equal(await hero.locator(".si-bar i").evaluate((el) => getComputedStyle(el).animationName), "none");

    const toggle = page.locator("#sideToggle");
    await toggle.waitFor({ state: "visible" });
    const show = (await toggle.getAttribute("aria-pressed")) === "false";
    await toggle.press("Enter");
    await page.waitForFunction((on) => document.body.classList.contains("side-nav") === on &&
      document.getElementById("sideToggle").getAttribute("aria-pressed") === String(on), show);
    assert.equal(await page.evaluate(() => localStorage.getItem("magpie.navLayout")), show ? "side" : "top");
    assert.equal(await page.evaluate(() => window.snapshotCalls), 0, "sidebar reflow did not capture snapshots");

    progress = { indexing: true, done: 6, files: 20, read: 33, bytes: 100 };
    await page.waitForFunction(() => document.querySelector(".sess-indexing .si-pct b")?.textContent === "33");
    assert.equal(await hero.locator(".si-bar i").evaluate((el) => parseFloat(el.style.width)), 33);
    assert.match(await hero.locator(".si-line").innerText(), /6 of 20 files/);
    await page.emulateMedia({ reducedMotion: "reduce" });
    assert.equal(await hero.locator(".si-spin").evaluate((el) => getComputedStyle(el).animationName), "none");
    assert.equal(await hero.locator(".si-pct b").innerText(), "33");

    progress = { indexing: false };
    await page.waitForFunction(() => document.querySelector(".sess-indexing.done .si-pct b")?.textContent === "100");
    assert.equal(await hero.locator(".si-bar i").evaluate((el) => parseFloat(el.style.width)), 100);
    releaseIndex();
    await hero.waitFor({ state: "detached" });
    assert.equal(await view.getAttribute("aria-busy"), null);
    assert.deepEqual(errors, []);
  } finally {
    releaseIndex();
    await context.close();
  }
});

// Hold the next progress reply so a steady page cannot repaint because of
// polling. Counting actual canvas paints then detects an independent frame loop.
async function openSessionIndex(browser, assetRoot, lang, width, reducedMotion) {
  const context = await browser.newContext({ viewport: { width, height: 900 }, reducedMotion });
  const page = await context.newPage();
  page.setDefaultTimeout(10000);
  page.setDefaultNavigationTimeout(60000);
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  let releaseIndex, releaseProgress, markBlocked;
  const indexPending = new Promise((resolve) => { releaseIndex = resolve; });
  const progressPending = new Promise((resolve) => { releaseProgress = resolve; });
  const progressBlocked = new Promise((resolve) => { markBlocked = resolve; });
  let holdProgress = false;
  const close = async () => {
    releaseIndex();
    releaseProgress();
    try { await page.unrouteAll({ behavior: "ignoreErrors" }); }
    finally { await context.close(); }
  };
  try {
    await context.addInitScript(() => {
      localStorage.setItem("magpie.usageTab", "sessions");
      Math.random = () => 0.5;
      window.sessionPaints = 0;
      const clear = CanvasRenderingContext2D.prototype.clearRect;
      CanvasRenderingContext2D.prototype.clearRect = function (...args) {
        if (this.canvas.classList.contains("si-canvas")) window.sessionPaints++;
        return clear.apply(this, args);
      };
    });
    await page.route("**/*", fixture(lang, [], { noBird: true }, assetRoot));
    await page.route("http://magpie.test/api/sessions**", async (route) => {
      switch (new URL(route.request().url()).pathname) {
        case "/api/sessions/progress":
          if (holdProgress) { markBlocked(); await progressPending; }
          return route.fulfill({ json: { indexing: true, done: 6, files: 20, read: 33, bytes: 100 } });
        case "/api/sessions":
          await indexPending;
          return route.fulfill({ json: { sessions: [] } });
        case "/api/sessions/stats":
          return route.fulfill({ json: { from: "", to: "", days: [], agents: {} } });
        default:
          return route.fulfill({ json: {} });
      }
    });
    await page.goto("http://magpie.test/?view=usage");
    await page.locator(".sess-indexing").waitFor({ state: "visible" });
    await page.waitForFunction(() => document.querySelector(".sess-indexing .si-pct b")?.textContent === "33");
    holdProgress = true;
    let blockedTimeout;
    try {
      await Promise.race([
        progressBlocked,
        new Promise((_, reject) => {
          blockedTimeout = setTimeout(() => reject(new Error("session progress did not poll again after the illustration appeared")), 10000);
        }),
      ]);
    } finally { clearTimeout(blockedTimeout); }
    return { page, errors, close };
  } catch (error) {
    await close();
    throw error;
  }
}

test("Lite's session illustration matches upstream reduced motion without continuous drawing", async (t) => {
  assert(assets, "set LITE_ASSETS to the extracted assets/ directory");
  const engine = process.env.BROWSER || "chromium";
  const options = engine !== "webkit" && process.env.CHROMIUM_EXECUTABLE_PATH ? { executablePath: process.env.CHROMIUM_EXECUTABLE_PATH } : {};
  const browser = await (engine === "webkit" ? webkit : chromium).launch(options);
  t.after(() => browser.close());
  const originalAssets = path.resolve(__dirname, "../../internal/gui/assets");
  const languages = (process.env.LITE_LANGUAGES || "en,zh,zh-TW,ja,de").split(",");
  const widths = (process.env.LITE_WIDTHS || "1100,420").split(",").map(Number);
  for (const lang of languages) for (const width of widths) await t.test(`${engine} ${lang} ${width}px`, async () => {
    const original = await openSessionIndex(browser, originalAssets, lang, width, "reduce");
    let lite;
    try {
      lite = await openSessionIndex(browser, assets, lang, width, "no-preference");
      const measure = async (page) => page.locator(".sess-indexing").evaluate((hero) => {
        const canvas = hero.querySelector(".si-canvas");
        if (!canvas) return null;
        const field = hero.querySelector(".si-field");
        const words = hero.querySelector(".si-words");
        const bounds = (el) => {
          const r = el.getBoundingClientRect(), h = hero.getBoundingClientRect();
          return [r.x - h.x, r.y - h.y, r.width, r.height];
        };
        const pixels = canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height).data;
        return {
          display: getComputedStyle(hero).display,
          columns: getComputedStyle(hero).gridTemplateColumns,
          field: bounds(field), words: bounds(words),
          width: canvas.width, height: canvas.height,
          painted: pixels.some((value, i) => i % 4 === 3 && value !== 0),
          image: canvas.toDataURL(),
        };
      });
      const reference = await measure(original.page), actual = await measure(lite.page);
      assert(actual, "Lite retains the original static session illustration");
      assert(reference.painted && actual.painted, "both illustrations contain painted pixels");
      assert.deepEqual(actual, reference, "layout and static canvas match the original reduced-motion path");
      const paints = await lite.page.evaluate(() => window.sessionPaints);
      await lite.page.evaluate(() => {
        window.sessionFramesObserved = 0;
        const next = () => {
          if (++window.sessionFramesObserved < 8) requestAnimationFrame(next);
        };
        requestAnimationFrame(next);
      });
      await lite.page.waitForFunction(() => window.sessionFramesObserved === 8);
      assert.equal(await lite.page.evaluate(() => window.sessionPaints), paints, "a steady illustration schedules no drawing loop");
      const transition = await lite.page.locator(".si-bar i").evaluate((el) => getComputedStyle(el).transitionProperty);
      assert.equal(transition, "width", "the progress bar keeps its basic width transition");
      assert.equal(await lite.page.evaluate(() => matchMedia("(prefers-reduced-motion: reduce)").matches), false);
      assert.equal(await lite.page.evaluate(() => document.documentElement.dataset.motion === "reduce"), false, "Lite does not override the user's motion preference");
      if (process.env.LITE_VISUAL_ARTIFACTS && (lang === "en" && width === 1100 || lang === "zh" && width === 420)) {
        await fs.mkdir(process.env.LITE_VISUAL_ARTIFACTS, { recursive: true });
        for (const [name, item] of [["upstream-reduced", original], ["lite", lite]]) {
          await item.page.screenshot({ path: path.join(process.env.LITE_VISUAL_ARTIFACTS, `${engine}-${lang}-${width}-${name}.png`) });
        }
      }
      assert.deepEqual(original.errors, []);
      assert.deepEqual(lite.errors, []);
    } finally {
      try { if (lite) await lite.close(); }
      finally { await original.close(); }
    }
  });
});
