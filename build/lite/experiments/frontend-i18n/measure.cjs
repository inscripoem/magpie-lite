#!/usr/bin/env node
// Chromium component costs; the Node controller is outside the browser group.
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const fsSync = require("node:fs");
const path = require("node:path");
const crypto = require("node:crypto");
const { createRequire } = require("node:module");
const { performance } = require("node:perf_hooks");
const child = require("node:child_process");

const [repoArg, preparedArg, outputArg] = process.argv.slice(2);
assert(repoArg && preparedArg && outputArg, "usage: measure.cjs REPO PREPARED NEW_OUTPUT");
const repo = path.resolve(repoArg), prepared = path.resolve(preparedArg), output = path.resolve(outputArg);
assert(!fsSync.existsSync(output), "use a new output directory");
const testFile = path.join(repo, "build/lite/package-browser.test.cjs");
const requireTest = createRequire(testFile);
const { chromium } = requireTest("playwright");
const sha = (body) => crypto.createHash("sha256").update(body).digest("hex");
const preparation = JSON.parse(fsSync.readFileSync(path.join(prepared, "prepared.json"), "utf8"));
const testSource = fsSync.readFileSync(testFile, "utf8");
assert.equal(sha(testSource), preparation.sourcePins.files["build/lite/package-browser.test.cjs"]);
const split = testSource.indexOf('\ntest("Lite\'s packaged masking');
assert(split > 0, "the frozen fixture prefix changed");
const fixture = new Function("require", "__dirname", testSource.slice(0, split) + "\nreturn fixture;")(requireTest, path.dirname(testFile));
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const save = async (name, value) => fs.writeFile(path.join(output, name), JSON.stringify(value, null, 2) + "\n");

async function table() {
  const entries = await fs.readdir("/proc");
  const rows = await Promise.all(entries.filter((x) => /^\d+$/.test(x)).map(async (name) => {
    try {
      const stat = await fs.readFile("/proc/" + name + "/stat", "utf8");
      const rest = stat.slice(stat.lastIndexOf(")") + 2).split(" ");
      const command = await fs.readFile("/proc/" + name + "/cmdline", "utf8").catch(() => "");
      return { pid: Number(name), ppid: Number(rest[1]), birth: rest[19], state: rest[0], command: command.split("\0").filter(Boolean) };
    } catch { return null; }
  }));
  return new Map(rows.filter(Boolean).map((row) => [row.pid, row]));
}

function owned(table, root, home) {
  const found = new Set([root]);
  let changed = true;
  while (changed) {
    changed = false;
    for (const row of table.values()) if (found.has(row.ppid) && !found.has(row.pid)) {
      found.add(row.pid); changed = true;
    }
  }
  // Crashpad can reparent itself. A fresh private HOME names this run's database.
  for (const row of table.values()) if (row.command.some((arg) => arg.includes(home + "/")) && row.command[0]?.includes("chrome_crashpad_handler")) found.add(row.pid);
  assert(found.size <= 64, "browser fixture started too many processes");
  return [...found].filter((pid) => table.has(pid) && table.get(pid).state !== "Z").sort((a, b) => a - b);
}

async function sample(root, rootBirth, home) {
  for (let attempt = 0; attempt < 5; attempt++) {
    const before = await table();
    assert.equal(before.get(root)?.birth, rootBirth, "the owned browser root changed identity");
    const pids = owned(before, root, home);
    try {
      const processes = [];
      for (const pid of pids) {
        const image = await fs.readlink("/proc/" + pid + "/exe");
        const stat = await fs.stat("/proc/" + pid + "/exe");
        assert(image === "/usr/lib/chromium/chromium" || image === "/usr/lib/chromium/chrome_crashpad_handler", "unexpected browser-owned executable " + image);
        const rollup = await fs.readFile("/proc/" + pid + "/smaps_rollup", "utf8");
        const pss = /^Pss:\s+(\d+) kB$/m.exec(rollup), rss = /^Rss:\s+(\d+) kB$/m.exec(rollup);
        assert(pss && rss, "memory rollup has no PSS/RSS");
        const row = before.get(pid);
        const role = pid === root ? "browser" : image.endsWith("chrome_crashpad_handler") ? "crashpad" : row.command.find((arg) => arg.startsWith("--type="))?.slice(7) || "child";
        processes.push({ pid, birth: row.birth, role, image, imageDevice: stat.dev, imageInode: stat.ino, pssBytes: Number(pss[1]) * 1024, rssBytes: Number(rss[1]) * 1024 });
      }
      const after = await table();
      assert.deepEqual(owned(after, root, home), pids, "browser membership changed while reading memory");
      for (const row of processes) assert.equal(after.get(row.pid)?.birth, row.birth, "a browser PID changed identity");
      return { attempt, processes, pssBytes: processes.reduce((sum, row) => sum + row.pssBytes, 0), rssBytes: processes.reduce((sum, row) => sum + row.rssBytes, 0) };
    } catch (error) {
      if (attempt === 4) throw error;
      await pause(100);
    }
  }
}

async function cleanupKnown(rows) {
  let forced = false;
  for (let i = 0; i < 20; i++) {
    const current = await table();
    const live = rows.filter((row) => current.get(row.pid)?.birth === row.birth && current.get(row.pid)?.state !== "Z");
    if (!live.length) return forced;
    if (i === 10) for (const row of live) {
      process.kill(row.pid, "SIGTERM"); forced = true;
    }
    await pause(100);
  }
  const current = await table();
  for (const row of rows) if (current.get(row.pid)?.birth === row.birth && current.get(row.pid)?.state !== "Z") process.kill(row.pid, "SIGKILL");
  throw new Error("owned browser processes survived graceful fixture cleanup");
}

async function one(trial, mode) {
  const assets = path.join(prepared, mode, "assets");
  assert.equal(sha(await fs.readFile(path.join(assets, "i18n.js"))), preparation[mode].sha256);
  const home = path.join(output, "home-" + trial + "-" + mode);
  await fs.mkdir(home);
  const env = { ...process.env, HOME: home, XDG_CONFIG_HOME: path.join(home, "config"), XDG_CACHE_HOME: path.join(home, "cache"), DO_NOT_TRACK: "1" };
  const server = await chromium.launchServer({ headless: true, executablePath: "/usr/bin/chromium", env });
  const root = server.process().pid;
  let browser, rootBirth, known = [];
  try {
    const startTable = await table();
    rootBirth = startTable.get(root)?.birth;
    assert(rootBirth, "the launched browser is unavailable");
    known = owned(startTable, root, home).map((pid) => ({ pid, birth: startTable.get(pid).birth }));
    browser = await chromium.connect(server.wsEndpoint());
    const context = await browser.newContext({ viewport: { width: 1100, height: 900 }, reducedMotion: "reduce", locale: "en-US" });
    const page = await context.newPage();
    page.setDefaultTimeout(10000);
    page.setDefaultNavigationTimeout(60000);
    const errors = [], requests = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.route("**/*", fixture("en", requests, { noBird: true }, assets));
    const navigationStart = performance.now();
    await page.goto("http://magpie.test/?view=providers");
    await page.locator("#view-providers").waitFor({ state: "visible" });
    await page.waitForFunction(() => typeof providers !== "undefined" && providers !== null && state !== null);
    const readyMS = performance.now() - navigationStart;
    const descriptors = await page.evaluate(() => Object.fromEntries(["zh", "zh-TW", "ja", "de"].map((lang) => {
      const d = Object.getOwnPropertyDescriptor(I18N, lang);
      return [lang, { getter: typeof d.get, writable: d.writable, enumerable: d.enumerable, configurable: d.configurable }];
    })));
    assert(Object.values(descriptors).every((row) => row.getter === "undefined" && row.writable), "the actual builtin registrations must have materialized all languages");
    await pause(2000);
    const session = await context.newCDPSession(page);
    const natural = [];
    for (let i = 0; i < 3; i++) {
      const memory = await sample(root, rootBirth, home);
      natural.push({ ...memory, javascript: await session.send("Runtime.getHeapUsage") });
      known = memory.processes;
      await pause(200);
    }
    // Forced GC is a separate retained-heap diagnostic, after natural PSS samples.
    await session.send("HeapProfiler.collectGarbage");
    const retainedHeapAfterForcedGC = await session.send("Runtime.getHeapUsage");
    const switches = await page.evaluate(() => ["en", "zh", "zh-TW", "ja", "de"].map((lang) => {
      setLocale(lang);
      return { requested: lang, locale, html: document.documentElement.lang, providers: t("Providers"), text: document.querySelector("#view-providers").innerText };
    }));
    assert.deepEqual(switches.map((row) => row.locale), ["en", "zh", "zh-TW", "ja", "de"]);
    assert.deepEqual(switches.map((row) => row.html), ["en", "zh-CN", "zh-TW", "ja-JP", "de-DE"]);
    assert.deepEqual(errors, [], "the full page must load without JavaScript errors");
    const row = { trial, mode, readyMS, root, rootBirth, descriptors, natural, retainedHeapAfterForcedGC, switches, requests: [...new Set(requests)], pageErrors: errors };
    await save(String(trial) + "-" + mode + ".json", row);
    return row;
  } finally {
    const current = await table();
    const identities = new Map(known.map((row) => [row.pid, row]));
    for (const pid of owned(current, root, home)) identities.set(pid, { pid, birth: current.get(pid).birth });
    try { if (browser) await browser.close(); }
    finally {
      try { await server.close(); }
      finally {
        try { await cleanupKnown([...identities.values()]); }
        finally { await fs.rm(home, { recursive: true, force: true }); }
      }
    }
  }
}

async function main() {
  assert.equal(process.platform, "linux", "PSS probe requires native Linux /proc");
  await fs.mkdir(output);
  const report = { complete: false, scope: "full packaged Providers page in fresh headless Chromium; browser descendants and private crashpad helpers, Node controller excluded", sourcePreparationSHA256: sha(await fs.readFile(path.join(prepared, "prepared.json"))), sourcePreparation: preparation, chromium: child.execFileSync("/usr/bin/chromium", ["--version"], { encoding: "utf8" }).trim(), playwright: requireTest("playwright/package.json").version, forcedGCPolicy: "natural PSS first; forced-GC retained JS heap diagnostic separately", runs: [] };
  try {
    for (let trial = 1; trial <= 3; trial++) for (const mode of trial % 2 ? ["raw", "getter"] : ["getter", "raw"]) {
      report.runs.push(await one(trial, mode));
      console.log("completed trial " + trial + " " + mode);
    }
    for (let i = 0; i < 3; i++) assert.deepEqual(report.runs.find((row) => row.trial === i + 1 && row.mode === "raw").switches, report.runs.find((row) => row.trial === i + 1 && row.mode === "getter").switches, "the complete DOM text after synchronous language changes must match");
    report.complete = true;
  } finally { await save("result.json", report); }
}
main().catch((error) => { console.error(error.stack); process.exitCode = 1; });
