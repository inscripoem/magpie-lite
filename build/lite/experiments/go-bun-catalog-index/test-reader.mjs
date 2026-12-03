import assert from "node:assert/strict"
import fs from "node:fs"
import os from "node:os"
import path from "node:path"
import { pathToFileURL } from "node:url"
import { spans } from "../bun-catalog-index/scan.mjs"

assert(process.argv[2], "usage: bun test-reader.mjs PREPARED_OVERLAY")
const host = fs.readFileSync(path.join(process.argv[2], "source/internal/plugin/host.js"), "utf8")
const start = host.indexOf("// Optional, derived index")
const end = host.indexOf("\nfunction cost(", start)
const legacy = host.match(/function readJSON\(file\) \{\n  try \{[\s\S]+?\n\}/)[0]
assert(start >= 0 && end > start)
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "go-bun-index-reader-"))
const module = path.join(tmp, "reader.mjs")
fs.writeFileSync(module,
  'import fs from "node:fs"; let modelsDevPath;\n' + legacy + "\n" + host.slice(start, end) +
  "\nexport {mdev, mdevToken, mdevIndexed};\nexport function source(file) {modelsDevPath=file;}\n" +
  "export function reset() {closeMdevIndex(modelsDev); modelsDev=undefined; modelsDevMtime=0;}\n")
const { mdev, mdevToken, mdevIndexed, source, reset } = await import(pathToFileURL(module))
const rawPath = path.join(tmp, "models.json")
const indexPath = path.join(tmp, "models.bun-index-v1")
const date = 1_701_000_000
const a = '{"first":1,"f\\u0069rst":2,"__proto__":{"mine":true},"late":{"models":{"a":{"modalities":{"input":["text","image"]}}}}}'
const b = '{"first":3,"late":{"models":{"b":{"status":"active","dimensions":384}}}}'
const sha = (s, encoding) => new Bun.CryptoHasher("sha256").update(s).digest(encoding)
function raw(text, time) {
  fs.writeFileSync(rawPath, text)
  fs.utimesSync(rawPath, time, time)
}
function framed(text, duplicate = false) {
  const bytes = Buffer.from(text)
  const members = [...spans(bytes)].map(([key, [start, end]]) => ({key, start, end}))
  if (duplicate) {
    const start = text.indexOf(":1") + 1
    members.unshift({key: "first", start, end: start + 1})
  }
  const manifest = Buffer.from(JSON.stringify({size: bytes.length, sha256: sha(bytes, "hex"), members}))
  const header = Buffer.alloc(44)
  header.write("MPCAT1\0\0", "ascii")
  header.writeUInt32BE(manifest.length, 8)
  Buffer.from(sha(manifest, "hex"), "hex").copy(header, 12)
  return Buffer.concat([header, manifest, bytes])
}
function index(text, duplicate = false) {
  const staging = indexPath + ".new"
  fs.writeFileSync(staging, framed(text, duplicate))
  fs.renameSync(staging, indexPath)
}
try {
  source(rawPath)
  process.env.MAGPIE_LITE_CATALOG_INDEX_LIVE = rawPath
  process.env.MAGPIE_LITE_CATALOG_INDEX_PATH = indexPath
  process.env.MAGPIE_LITE_CATALOG_INDEXED = "0"
  raw(a, date)
  index(a, true)
  assert.deepEqual(mdev(), JSON.parse(a))
  assert.equal(mdevIndexed.has(mdev()), false)
  reset()
  process.env.MAGPIE_LITE_CATALOG_INDEXED = "1"
  const old = mdev()
  const fd = mdevIndexed.get(old).fd
  assert.equal(typeof mdevToken(old), "symbol")
  assert.equal(old.first, 2)
  assert.equal(Object.getPrototypeOf(old), Object.prototype)
  assert.deepEqual(old.__proto__, {mine: true})
  index(b) // Sidecar first, then a legacy half-write to the live path.
  raw('{"late":', date + 1)
  assert.equal(mdev(), old)
  assert.deepEqual(mdev().late, JSON.parse(a).late)
  raw(b, date + 1) // Same mtime as the rejected update still succeeds.
  assert.deepEqual(mdev().late, JSON.parse(b).late)
  assert.equal(typeof mdevToken(mdev()), "symbol")
  assert.throws(() => fs.fstatSync(fd), {code: "EBADF"})
  // Raw first with a stale sidecar must pick the valid legacy candidate.
  raw(a, date + 2)
  assert.deepEqual(mdev(), JSON.parse(a))
  assert.equal(mdevIndexed.has(mdev()), false)
  reset()
  // Corrupt a valid-format but checksummed header. Fallback remains exact.
  const bad = framed(a)
  bad[12] ^= 1
  fs.writeFileSync(indexPath, bad)
  assert.deepEqual(mdev(), JSON.parse(a))
  assert.equal(mdevIndexed.has(mdev()), false)
  reset()
  fs.unlinkSync(indexPath)
  if (process.platform !== "win32") {
    if (Bun.spawnSync(["mkfifo", indexPath]).exitCode !== 0) throw new Error("mkfifo failed")
    assert.deepEqual(mdev(), JSON.parse(a))
    assert.equal(mdevIndexed.has(mdev()), false)
    reset()
    fs.unlinkSync(indexPath)
  }
  assert.deepEqual(mdev(), JSON.parse(a))
  assert.equal(mdevIndexed.has(mdev()), false)
  console.log("PASS single-file reader: optional fallback, literal and duplicate keys, concurrent reload order, last-good unopened provider, same-mtime retry, old fd release, corrupt header and cutoff-safe FIFO")
} finally {
  reset()
  fs.rmSync(tmp, {recursive: true, force: true})
}
