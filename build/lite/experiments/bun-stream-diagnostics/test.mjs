import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import path from "node:path"
import { createStreamDiagnostics, LIMITS, FIELD_NAMES } from "./collector.mjs"

const prepared = process.argv[2]
assert(prepared, "pass the separate prepared overlay directory")
assert.equal(Bun.version, "1.4.2")
assert(Bun.revision.startsWith("744846f84"))
const sources = Object.fromEntries(["control", "diagnostic"].map(mode =>
  [mode, readFileSync(path.join(prepared, mode + "-host.js"), "utf8")]))
const field = Object.fromEntries(FIELD_NAMES.map((name, index) => [name, index]))
let testId = 0
const observer = () => { let clock = 0; return createStreamDiagnostics(() => clock += .001) }
function extract(mode, name, dependencies) {
  const source = sources[mode]
  const start = source.indexOf("async function " + name + "(")
  const end = source.indexOf(name === "fetchAs" ? "// ---- the loop" : "async function uploadResponse(", start)
  assert(start >= 0 && end > start)
  return new Function(...Object.keys(dependencies), source.slice(start, end) + "\nreturn " + name)(...Object.values(dependencies))
}

async function fakeCase(mode, kind, wholeFetch = false, invalidObserver = false) {
  const diag = observer()
  if (invalidObserver) {
    for (let i = 0; i < LIMITS.requests; i++) { const h = diag.begin(1000 + i); diag.end(h) }
  }
  const id = ++testId
  const record = {controller: new AbortController(), messages: [], transitions: [], gate: {}}
  if (!wholeFetch) record.__streamDiagHandle = diag.begin(id)
  const cause = new Error("synthetic source error")
  const abortCause = new Error("synthetic canceled write")
  const view = Uint8Array.of(99, 1, 2, 3, 4, 99).subarray(1, 5)
  const custom = Uint8Array.of(5, 6, 7)
  const backing = custom.buffer
  let gets = 0
  Object.defineProperty(custom, "buffer", {get() { gets++; return backing }})
  const observedBuffer = Buffer.from("abc")
  const bufferLength = observedBuffer.length, bufferByteLength = observedBuffer.byteLength
  let lengthGets = 0, byteLengthGets = 0
  Object.defineProperty(observedBuffer, "length", {get() { lengthGets++; return bufferLength }})
  Object.defineProperty(observedBuffer, "byteLength", {get() { byteLengthGets++; return bufferByteLength }})
  const chunks = [view, new Uint8Array(), custom, observedBuffer, "last"]
  const chunkBytes = [view, new Uint8Array(), custom, Buffer.from("abc"), Buffer.from("last")]
  const endpoint = "127.0.0.1:8123", permit = {URL: `http://${endpoint}/upload`, Token: "ABCDEF2"}
  const header = Buffer.from(`POST /upload HTTP/1.1\r\nHost: ${endpoint}\r\nAuthorization: Bearer ${permit.Token}\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n`)
  const parts = chunkBytes.filter(b => b.length).map(b => Buffer.concat([Buffer.from(b.length.toString(16) + "\r\n"), b, Buffer.from("\r\n")]))
  const finalSize = header.length + parts.reduce((n, p) => n + p.length, 0) + 5
  const wire = [], writes = [], events = []
  let handler, drains = 0, canceled = false
  const socket = {
    write(data) {
      if (kind === "write-throws" && wire.length >= header.length) throw cause
      if (kind === "write-negative" && wire.length >= header.length) return -1
      if (kind === "abort" && wire.length >= header.length + 3 && !canceled) {
        canceled = true
        queueMicrotask(() => record.controller.abort(abortCause))
        return 0
      }
      const sent = Math.min(data.length, [13, 0, 2, 5, 64][writes.length % 5])
      writes.push([data.length, sent])
      for (let i = 0; i < sent; i++) wire.push(data[i])
      if (sent < data.length) { drains++; queueMicrotask(() => handler.drain()) }
      if (wire.length === finalSize) queueMicrotask(() => handler.data(socket,
        Buffer.from(`HTTP/1.1 ${kind === "bad-ack" ? "500 Error" : "204 No Content"}\r\n\r\n`)))
      return sent
    },
    timeout(seconds) { assert.equal(seconds, 1800); events.push("timeout") },
    shutdown() { assert.equal(arguments.length, 0); events.push("half-close"); queueMicrotask(() => handler.data(socket, Buffer.from("HTTP/1.1 502 Bad Gateway\r\n\r\n"))) },
    terminate() { events.push("terminate") },
  }
  const bun = {async connect(options) { handler = options.socket; handler.open(socket); return socket }}
  const checkFetch = (r) => r.controller.signal.throwIfAborted()
  const sendForFetch = async (r, msg) => r.messages.push(msg)
  const upload = extract(mode, "uploadSocketResponse", {Bun: bun, checkFetch, sendForFetch, __streamDiag: diag})
  let pulled = 0
  const body = {async *[Symbol.asyncIterator]() {
    try {
      assert.equal(wire.length, header.length)
      for (const chunk of chunks) {
        pulled++
        yield chunk
        if (kind === "source-cut" && pulled === 1) throw cause
      }
    } finally { events.push("iterator-return") }
  }}
  let error = null
  if (wholeFetch) {
    // Real Bun Response/ReadableStream construction, with no network vendor.
    let index = 0
    const stream = new ReadableStream({pull(controller) {
      if (index === 2) { controller.close(); return }
      controller.enqueue(Uint8Array.of(20 + index++))
    }})
    const response = new Response(stream, {headers: {"content-type": "text/event-stream"}})
    const fetchAs = extract(mode, "fetchAs", {__streamDiag: diag, readAuth: () => ({}), options: async () => ({fetch: async () => response}),
      checkFetch, sdkHeaders: () => ({}), hooks: [], callerOf: () => undefined, bodyOf: x => x,
      uploadScope: {run: (_permit, fn) => fn()}, transitionFetch: (r, state) => r.transitions.push(state),
      headCost: () => ({entries: 1, n: 32}), HEAD_ENTRIES: 256, HEAD_MAX: 65536,
      sendForFetch, uploadBodyOf: res => res.body, uploadResponse: upload})
    // Replace the ack threshold for this two-byte real Response body.
    const plainWrite = socket.write
    socket.write = function(data) {
      const sent = plainWrite.call(this, data)
      if (wire.length === header.length + 2 * 6 + 5) queueMicrotask(() => handler.data(socket, Buffer.from("HTTP/1.1 204 No Content\r\n\r\n")))
      return sent
    }
    await fetchAs(id, record, undefined, {provider:"fixture", model:"m", npm:"@fixture", url:"http://127.0.0.1/v1", nativeUpload:permit})
  } else {
    try { await upload(id, record, permit, body) } catch (caught) { error = caught }
    diag.end(record.__streamDiagHandle)
  }
  const report = diag.finish()
  if (mode === "diagnostic" && !invalidObserver) {
    assert(report.valid, report.invalidReason)
    const r = report.requests[0].values
    assert.equal(r[field.logicalHeldBytes], 0)
    assert(r[field.writeCalls] > 0)
    assert.equal(r[field.drains], drains)
    if (wholeFetch) { assert(r[field.headEndMs] >= r[field.headBeginMs]); assert(r[field.responseMs] >= 0) }
  }
  if (invalidObserver && mode === "diagnostic") assert.equal(report.invalidReason, "request_history_exhausted")
  if (!wholeFetch) {
    if (["source-cut", "write-throws"].includes(kind)) assert.equal(error, cause)
    else if (kind === "abort") assert.equal(error, abortCause)
    else if (kind === "write-negative") assert.equal(error?.message, "socket upload write failed")
    else if (kind === "bad-ack") assert.match(error?.message ?? "", /acknowledgement 500/)
    else { assert.equal(error, null); assert.deepEqual(Buffer.from(wire), Buffer.concat([header, ...parts, Buffer.from("0\r\n\r\n")])) }
  }
  return {wire: Buffer.from(wire).toString("base64"), writes, events, drains, pulled, gets, lengthGets, byteLengthGets,
    messages: record.messages.map(msg => ({...msg, id: 1})), transitions: record.transitions, error: error?.message ?? null}
}

for (const kind of ["complete", "source-cut", "abort", "write-throws", "write-negative", "bad-ack"]) {
  assert.deepEqual(await fakeCase("diagnostic", kind), await fakeCase("control", kind))
}
assert.deepEqual(await fakeCase("diagnostic", "complete", true), await fakeCase("control", "complete", true))
assert.deepEqual(await fakeCase("diagnostic", "complete", false, true), await fakeCase("control", "complete", false, true))

// Scalar lengths have no body-size cap; values larger than any fixture chunk remain exact.
{
  const d = observer(), h = d.begin(1)
  d.chunk(h, 2 ** 40); d.release(h); d.end(h)
  const r = d.finish()
  assert(r.valid)
  assert.equal(r.requests[0].values[field.chunkBytes], 2 ** 40)
  assert.equal(r.requests[0].histogram.at(-1), 1)
}
{
  const d = observer()
  for (let i = 0; i < 100; i++) { const h = d.begin(i); d.end(h) }
  const r = d.finish()
  assert(r.valid); assert.equal(r.requests.length, 100); assert.equal(r.peakActiveRequests, 1)
}
{
  const d = observer(), h = d.begin(1)
  d.end(h); d.drain(h)
  const r = d.finish()
  assert(r.valid); assert.equal(r.requests[0].values[field.drains], 1)
}
for (const kind of ["active", "history", "time", "number", "incomplete"]) {
  let clock = 0
  const d = createStreamDiagnostics(() => clock)
  if (kind === "active") for (let i = 0; i < 65; i++) d.begin(i)
  if (kind === "history") for (let i = 0; i < 129; i++) { const h = d.begin(i); d.end(h) }
  if (kind === "time") { const h = d.begin(1); clock = 102400; d.end(h) }
  if (kind === "number") { const h = d.begin(1); d.chunk(h, Number.MAX_SAFE_INTEGER); d.release(h); d.chunk(h, 1); d.end(h) }
  if (kind === "incomplete") d.begin(1)
  assert.equal(d.finish().valid, false, kind)
}
console.log(JSON.stringify({passed:true, runtime:Bun.version + "+" + Bun.revision, formalTiming:false,
  checks:["identical full wire/write requests/zero and partial writes/drains", "source error and write errors", "abort wakes original waiter",
    "source half-close preserves original error", "bad acknowledgement", "real Bun Response/ReadableStream head path",
    "invalid observer preserves complete original body", "slot reuse retains 100 IDs", "large exact scalar and unbounded final histogram bin",
    "active/history/time/integer/incomplete failures reject"], preallocatedBytes:observer().finish().preallocatedTypedArrayBytes}))
