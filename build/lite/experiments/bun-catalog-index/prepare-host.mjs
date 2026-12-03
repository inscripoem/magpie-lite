#!/usr/bin/env bun
import assert from "node:assert/strict"
import fs from "node:fs"
import path from "node:path"
import { fileURLToPath } from "node:url"
import { spans } from "./scan.mjs"

const [, , hostArg, hostHash, catalogArg, outArg, bunArg] = process.argv
if (!bunArg || !/^[0-9a-f]{64}$/.test(hostHash))
  throw new Error("usage: bun prepare-host.mjs HOST EXPECTED_SHA256 CATALOG_JSON OUT REAL_BUN")
const here = path.dirname(fileURLToPath(import.meta.url))
const host = path.resolve(hostArg), out = path.resolve(outArg), bun = path.resolve(bunArg)
const hash = (b) => new Bun.CryptoHasher("sha256").update(b).digest("hex")
const original = fs.readFileSync(host)
assert.equal(hash(original), hostHash, "host source does not match caller-approved SHA-256")
let modified = original.toString("utf8")
const insertion = fs.readFileSync(path.join(here, "host-sidecar.inc.js"), "utf8")
const replace = (from, to) => {
  assert.equal(modified.split(from).length, 2, "expected one host anchor: " + from)
  modified = modified.replace(from, to)
}
replace("let modelsDev\nlet modelsDevMtime", insertion + "\nlet modelsDev\nlet modelsDevMtime")
replace("const md = readJSON(modelsDevPath)", "const md = readMdevSidecar(modelsDevPath) ?? readJSON(modelsDevPath)")
replace("          modelsDev = md\n          modelsDevMtime = mtime",
        "          closeMdevSidecar(modelsDev)\n          modelsDev = md\n          modelsDevMtime = mtime")
replace("  const md = mdev()\n  const gen = genOf(key)", "  const md = mdevToken(mdev())\n  const gen = genOf(key)")
replace("{ gen, md: mdev(), info: p }", "{ gen, md: mdevToken(mdev()), info: p }")

// This offline writer checks each indexed value against the complete native
// parse. Runtime Bun hashes the files in bounded chunks and parses only slices.
const bytes = fs.readFileSync(path.resolve(catalogArg))
const sha256 = hash(bytes)
const full = JSON.parse(bytes.toString("utf8"))
assert(full && typeof full === "object" && !Array.isArray(full))
const entries = [...spans(bytes)].map(([id, [start, end]]) => {
  assert(Object.hasOwn(full, id))
  assert.deepEqual(JSON.parse(bytes.toString("utf8", start, end)), full[id])
  return [id, start, end]
})
assert.equal(entries.length, Object.keys(full).length)
const manifest = Buffer.from(JSON.stringify({format: 1, sha256, size: bytes.length, entries}) + "\n")
fs.mkdirSync(out, { mode: 0o700 })
const write = (name, value, mode = 0o400) => fs.writeFileSync(path.join(out, name), value, { mode, flag: "wx" })
write(sha256 + ".catalog.json", bytes)
write("manifest.json", manifest)
write("host.js", modified)
write("fixture-bun", fs.readFileSync(path.join(here, "fixture-bun.py")), 0o700)
const config = {bun, hostSha256: hostHash, patchedSha256: hash(modified), manifestSha256: hash(manifest)}
write("config.json", JSON.stringify(config, null, 2) + "\n")
console.log(JSON.stringify({ ...config, catalogSha256: sha256, catalogBytes: bytes.length, providers: entries.length, out }))
