// Small loopback API checks, not a benchmark or 30-request workload.
import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import path from "node:path"
import { createHash } from "node:crypto"
import { createStreamDiagnostics } from "./collector.mjs"

assert.equal(Bun.version, "1.4.2")
const folder = process.argv[2]
assert(folder)
const source = mode => readFileSync(path.join(folder, mode + "-host.js"), "utf8")
const hash = value => createHash("sha256").update(value).digest("hex")

async function run(mode, cut) {
  const complete = Promise.withResolvers()
  complete.promise.catch(() => {})
  const pieces = [], sockets = new Set()
  let halfClosed = false, paused = false, replied = false, bytes = 0
  const server = Bun.listen({hostname:"127.0.0.1", port:0, socket: {
    open(socket) {
      sockets.add(socket)
      socket.pause()
      paused = true
      setTimeout(() => socket.resume(), 2)
    },
    data(socket, data) {
      pieces.push(Buffer.from(data))
      bytes += data.byteLength
      const tail = Buffer.concat(pieces).subarray(-5).toString()
      if (tail === "0\r\n\r\n" && !replied) {
        replied = true
        socket.write("HTTP/1.1 204 No Content\r\n\r\n")
        complete.resolve()
      }
    },
    end(socket) {
      halfClosed = true
      if (cut && !replied) {
        replied = true
        socket.write("HTTP/1.1 502 Bad Gateway\r\n\r\n")
        complete.resolve()
      }
    },
    close(socket) { sockets.delete(socket) },
    error(_socket, error) { complete.reject(error) },
  }})
  const diag = createStreamDiagnostics(performance.now.bind(performance))
  const record = {controller:new AbortController(), messages:[], __streamDiagHandle:diag.begin(1)}
  const host = source(mode), start = host.indexOf("async function uploadSocketResponse("), end = host.indexOf("async function uploadResponse(", start)
  const upload = new Function("Bun", "checkFetch", "sendForFetch", "__streamDiag", host.slice(start, end) + "\nreturn uploadSocketResponse")(
    Bun, r => r.controller.signal.throwIfAborted(), async (r, msg) => r.messages.push(msg), diag)
  const chunk = Buffer.alloc(32 * 1024, 37)
  const cause = new Error("synthetic source cut")
  let pulls = 0
  const body = {async *[Symbol.asyncIterator]() {
    yield chunk; pulls++
    if (cut) throw cause
    yield chunk; pulls++
  }}
  const permit = {URL:`http://127.0.0.1:${server.port}/upload`, Token:"ABCDEF2"}
  const timeout = setTimeout(() => {
    const error = new Error("loopback fixture did not finish")
    record.controller.abort(error)
    for (const socket of sockets) socket.terminate()
    complete.reject(error)
  }, 5000)
  try {
    if (cut) await assert.rejects(upload(1, record, permit, body), error => error === cause)
    else await upload(1, record, permit, body)
    await complete.promise
    assert(paused)
    assert.equal(halfClosed, cut)
    assert.equal(record.controller.signal.aborted, false)
    diag.end(record.__streamDiagHandle)
    if (mode === "diagnostic") assert(diag.finish().valid)
    // Normalize only the ephemeral listener port; compare every body/framing byte.
    const wire = Buffer.concat(pieces).toString("latin1").replace(`127.0.0.1:${server.port}`, "127.0.0.1:PORT")
    return {wireSha256:hash(Buffer.from(wire, "latin1")), wireBytes:Buffer.byteLength(wire, "latin1"), pulls,
      messages:record.messages, halfClosed, receivedBytesNonzero:bytes > 0}
  } finally {
    clearTimeout(timeout)
    for (const socket of sockets) socket.terminate()
    server.stop(true)
  }
}
for (const cut of [false, true]) assert.deepEqual(await run("diagnostic", cut), await run("control", cut))
console.log(JSON.stringify({passed:true, runtime:Bun.version + "+" + Bun.revision,
  formalTiming:false, maxConcurrentRequests:1, checks:["real Bun TCP API", "receiver pause/resume", "complete chunk framing",
    "write half-close and 502 acknowledgement preserve exact source error", "identical normalized wire hashes"]}))
