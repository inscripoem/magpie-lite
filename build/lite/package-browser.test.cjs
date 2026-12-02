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

function fixture(lang, requests) {
  const settings = { theme: "light", lang, tray: "panel", redact: true, redactPersonal: false };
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
    const file = path.resolve(assets, name);
    assert(file.startsWith(path.resolve(assets) + path.sep), "asset remains inside the extracted archive");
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
