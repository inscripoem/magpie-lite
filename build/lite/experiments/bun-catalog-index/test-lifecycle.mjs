import assert from "node:assert/strict"
import fs from "node:fs"
import os from "node:os"
import path from "node:path"
import { pathToFileURL } from "node:url"
import { spans } from "./scan.mjs"

const hostPath = process.argv[2]
if (!hostPath) throw new Error("usage: bun test-lifecycle.mjs GENERATED_HOST")
const host = fs.readFileSync(hostPath, "utf8")
const root = fs.mkdtempSync(path.join(os.tmpdir(), "mdev-lifecycle-fixture-"))
const clean = (file) => fs.rmSync(file, { recursive: true, force: true })
const start = host.indexOf("// Optional exact-catalog sidecar.")
const end = host.indexOf("\nfunction cost(", start)
assert(start >= 0 && end > start)
const reader = host.match(/function readJSON\(file\) \{\n  try \{[\s\S]+?\n\}/)[0]
const harness = path.join(root, "mdev.mjs")
fs.writeFileSync(harness,
  'import fs from "node:fs"; import path from "node:path"; let modelsDevPath;\n' +
  reader + "\n" + host.slice(start, end) +
  "\nexport {mdev, mdevToken, mdevSidecars};" +
  "\nexport function source(file) {modelsDevPath=file;}\n" +
  "export function reset() {closeMdevSidecar(modelsDev); modelsDev=undefined; modelsDevMtime=0;}\n")
const { mdev, mdevToken, mdevSidecars, source, reset } = await import(pathToFileURL(harness))
const hash = (b) => new Bun.CryptoHasher("sha256").update(b).digest("hex")
const live = path.join(root, "live.json")
const time = 1_700_000_000
function publish(bytes, seconds) {
  const next = path.join(root, "next")
  fs.writeFileSync(next, bytes)
  fs.utimesSync(next, seconds, seconds)
  fs.renameSync(next, live)
}
function manifestFor(str, name) {
  const dir = path.join(root, name)
  fs.mkdirSync(dir)
  const bytes = Buffer.from(str)
  const sha256 = hash(bytes)
  const backing = path.join(dir, sha256 + ".catalog.json")
  fs.writeFileSync(backing, bytes, { mode: 0o400 })
  const entries = [...spans(bytes)].map(([id, [start, end]]) => [id, start, end])
  const manifest = JSON.stringify({ format: 1, sha256, size: bytes.length, entries })
  process.env.MAGPIE_LITE_CATALOG_MANIFEST = path.join(dir, "manifest.json")
  process.env.MAGPIE_LITE_CATALOG_MANIFEST_SHA256 = hash(manifest)
  fs.writeFileSync(process.env.MAGPIE_LITE_CATALOG_MANIFEST, manifest)
  return backing
}
try {
  source(live)
  // Escaped and plain duplicates select the last value; __proto__ stays data.
  const sample = '{"old":1,"o\\u006cd":2,"__proto__":{"marker":7},"model-provider":{"models":{"m":{"release_date":"2026-12-03","cost":{"input":1.9},"modalities":{"input":["text","image"]}}}}}'
  const expected = JSON.parse(sample)
  const backing = manifestFor(sample, "indexed")
  process.env.MAGPIE_LITE_CATALOG_INDEXED = "0"
  publish(sample, time)
  assert.deepEqual(mdev(), expected)
  assert.equal(mdevToken(mdev()), mdev())
  assert.equal(mdevSidecars.get(mdev()), undefined)

  reset()
  process.env.MAGPIE_LITE_CATALOG_INDEXED = "1"
  const first = mdev(), token = mdevToken(first)
  const retiredFd = mdevSidecars.get(first).fd
  assert.equal(typeof token, "symbol")
  assert.deepEqual(Object.keys(first), Object.keys(expected))
  assert.equal(Object.getPrototypeOf(first), Object.prototype)
  assert.deepEqual(first.__proto__, expected.__proto__)
  assert.equal(first.old, 2)
  assert.equal(first.constructor, Object)
  assert.equal(first.missing, undefined)
  // Even an in-place bad write keeps the last accepted generation; load a
  // heretofore-unasked provider from its retained snapshot after replacement.
  if (process.platform === "linux") fs.unlinkSync(backing)
  fs.writeFileSync(live, '{"model-provider":')
  fs.utimesSync(live, time + 1, time + 1)
  assert.equal(mdev(), first)
  assert.equal(mdevToken(mdev()), token)
  assert.deepEqual(mdev()["model-provider"], expected["model-provider"])
  // Same mtime as the invalid write retries and accepts ordinary raw JSON.
  publish('{"model-provider":{"models":{"m":{"status":"active","dimensions":384}}}}', time + 1)
  assert.deepEqual(mdev()["model-provider"].models.m, {status:"active",dimensions:384})
  assert.notEqual(mdevToken(mdev()), token)
  assert.equal(mdevSidecars.get(first), undefined)
  assert.throws(() => fs.fstatSync(retiredFd), { code: "EBADF" })
  assert.equal(mdevSidecars.get(mdev()), undefined)
  // Same mtime on an empty generation is still retried.
  publish("{}", time + 2)
  assert.deepEqual(mdev(), {})
  publish('{"next":{"name":"visible"}}', time + 2)
  assert.equal(mdev().next.name, "visible")
  // Mismatched and missing/invalid sidecars fall back without changing data.
  reset()
  publish(sample, time)
  process.env.MAGPIE_LITE_CATALOG_MANIFEST_SHA256 = "0".repeat(64)
  assert.deepEqual(mdev(), expected)
  assert.equal(mdevSidecars.get(mdev()), undefined)
  reset()
  process.env.MAGPIE_LITE_CATALOG_MANIFEST = path.join(root, "missing.json")
  assert.deepEqual(mdev(), expected)
  reset()
  // Snapshot integrity is checked independently of live metadata.
  manifestFor(sample, "bad-snapshot")
  const bad = path.join(root, "bad-snapshot", hash(sample) + ".catalog.json")
  fs.chmodSync(bad, 0o600)
  fs.writeFileSync(bad, sample.replace('"marker":7','"marker":8'))
  assert.deepEqual(mdev(), expected)
  assert.equal(mdevSidecars.get(mdev()), undefined)
  for (const bad of ['{"x":01}', '{"x":1,}', '{"x":[1,]}', '{"x":"\\x"}', '{"x":1} garbage', '{"x":true,"x":}']) {
    assert.throws(() => spans(Buffer.from(bad)))
    assert.throws(() => JSON.parse(bad))
  }
  const proto = manifestFor('{"ordinary":{"name":"normal"}}', "prototype")
  assert.notEqual(proto, backing)
  reset()
  publish('{"ordinary":{"name":"normal"}}', time + 3)
  assert.equal(mdev().__proto__, Object.prototype)
  assert.equal(mdev().ordinary.name, "normal")
  console.log("PASS real mdev extraction: legacy control, matching index, property/prototype, duplicate keys, invalid update, retained snapshot, same-mtime retry, empty generation, integrity fallback and invalid JSON")
} finally {
  reset()
  clean(root)
}
