// Standalone clock peer, never installed into the gateway or observer.
import fs from "node:fs"
import path from "node:path"
import readline from "node:readline"
import { createHash } from "node:crypto"

const limit = 32, width = 9
const values = new Float64Array(limit * width)
const now = performance.now.bind(performance), hr = process.hrtime.bigint.bind(process.hrtime)
const folder = process.env.MAGPIE_CLOCK_OUTPUT
const session = process.env.MAGPIE_CLOCK_SESSION
const expected = Number(process.env.MAGPIE_CLOCK_EXPECTED)
const source = createHash("sha256").update(fs.readFileSync(import.meta.path)).digest("hex")
if (process.platform !== "linux" || process.env.MAGPIE_CLOCK_FIXTURE !== "1" ||
    !path.basename(path.resolve(process.env.HOME ?? "")).startsWith("magpie-lite-bench-clock-") ||
    !folder || !path.isAbsolute(folder) || !/^[a-f0-9]{32}$/.test(session ?? "") ||
    !Number.isSafeInteger(expected) || expected < 1 || expected > limit || source !== process.env.MAGPIE_CLOCK_SOURCE) {
  throw new Error("clock peer requires its exact isolated Linux fixture")
}
const directory = fs.lstatSync(folder)
if (!directory.isDirectory() || directory.isSymbolicLink() || directory.uid !== process.getuid() ||
    (directory.mode & 0o077) || fs.realpathSync(folder) !== path.resolve(folder) ||
    fs.readFileSync(path.join(folder, ".clock-fixture"), "utf8") !== session + "\n") {
  throw new Error("clock output directory differs from its private fixture")
}
let count = 0, invalid = null, finished = false
const send = value => process.stdout.write(JSON.stringify(value) + "\n")
const recordNonce = nonce => {
  for (let i = 0; i < 4; i++) values[count * width + 1 + i] = parseInt(nonce.slice(i * 8, i * 8 + 8), 16)
}
const finish = (reason = null) => {
  if (finished) return
  finished = true
  invalid ??= reason
  if (count !== expected) invalid ??= "count_mismatch"
  const current = fs.lstatSync(folder)
  if (!current.isDirectory() || current.dev !== directory.dev || current.ino !== directory.ino) {
    throw new Error("clock output directory identity changed")
  }
  const records = Array.from({length:count}, (_, i) => {
    const p = i * width
    return {seq:values[p], nonce:Array.from(values.subarray(p + 1, p + 5), n => n.toString(16).padStart(8, "0")).join(""),
      performanceBeforeMs:values[p + 5], hrtimeHigh32:values[p + 6], hrtimeLow32:values[p + 7], performanceAfterMs:values[p + 8]}
  })
  const report = {format:1, valid:invalid === null, complete:invalid === null, invalidReason:invalid,
    session, pid:process.pid, ppid:process.ppid, platform:process.platform, architecture:process.arch,
    bunVersion:Bun.version, bunRevision:Bun.revision, sourceSha256:source,
    clock:"same-VM Bun origin elapsed nanoseconds; not an absolute system epoch",
    limit, expected, preallocatedBytes:values.byteLength, records}
  fs.writeFileSync(path.join(folder, `clock-peer-${process.pid}.json`), JSON.stringify(report) + "\n", {flag:"wx",mode:0o600})
  send({type:"finished", session, pid:process.pid, count, valid:report.valid})
  process.exit(report.valid ? 0 : 2)
}
send({type:"ready", session, pid:process.pid, ppid:process.ppid, sourceSha256:source, bunVersion:Bun.version, bunRevision:Bun.revision})
const lines = readline.createInterface({input:process.stdin, terminal:false})
lines.on("line", line => {
  if (finished) return
  if (line.length > 256) { invalid = "request_too_large"; finish(); return }
  let request
  try { request = JSON.parse(line) } catch { invalid = "invalid_json"; finish(); return }
  if (request.session !== session) { invalid = "invalid_session"; finish(); return }
  if (request.op === "finish") { finish(); return }
  if (request.op !== "ping" || request.seq !== count || count >= limit || !/^[a-f0-9]{32}$/.test(request.nonce ?? "")) {
    invalid = "invalid_ping_sequence_or_nonce"; finish(); return
  }
  const p = count * width
  values[p] = count
  recordNonce(request.nonce)
  values[p + 5] = now()
  const tick = hr()
  values[p + 6] = Number(tick >> 32n)
  values[p + 7] = Number(tick & 0xffffffffn)
  values[p + 8] = now()
  count++
  // No clock readings leave this pipe. The ACK is causally after capture.
  send({type:"ack", session, seq:request.seq, nonce:request.nonce, pid:process.pid})
})
lines.on("close", () => finish("stdin_closed_before_finish"))
