import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { join } from "node:path"

const [adapters] = process.argv.slice(2)
assert(adapters)
const ack = (status) => Buffer.from(`HTTP/1.1 ${status}\r\nConnection: close\r\n\r\n`)
const terminal = "0\r\n\r\n"
const view = Uint8Array.of(222, 1, 2, 3, 4, 5, 6, 7, 8, 223).subarray(1, 9)

function uploadFunction(name, bun) {
  const host = readFileSync(join(adapters, name, "host.js"), "utf8")
  const start = host.indexOf(name === "views" ? "const uploadBuffer = Buffer" :
    "// Synthetic experiment only. The same Go permit")
  const end = host.indexOf("async function uploadResponse(")
  assert(start >= 0 && end > start)
  const extracted = new Function("Bun", "checkFetch", "sendForFetch",
    host.slice(start, end) + "\nreturn uploadSocketResponse")
  return extracted(bun, (record) => record.controller.signal.throwIfAborted(),
    async (record, msg) => record.messages.push(msg))
}

function framing(bytes) {
  return Buffer.concat([Buffer.from(bytes.length.toString(16) + "\r\n"),
    Buffer.from(bytes), Buffer.from("\r\n")])
}

async function fakeUpload(name, mode) {
  const endpoint = "127.0.0.1:8123"
  const permit = {URL: `http://${endpoint}/upload`, Token: "ABCDEF2"}
  const header = Buffer.from(`POST /upload HTTP/1.1\r\nHost: ${endpoint}\r\nAuthorization: Bearer ${permit.Token}\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n`)
  const wire = []
  const writes = []
  const events = []
  const sourceError = new Error("synthetic originally reported error")
  const record = {controller: new AbortController(), messages: []}
  let handler
  let configuredDrain = 0
  let observedView = 0
  let getterCalls = 0
  const shadowed = Uint8Array.of(10, 11, 12)
  const backing = shadowed.buffer
  Object.defineProperty(shadowed, "buffer", { get() { getterCalls++; return backing } })
  const chunks = [view, new Uint8Array(), shadowed, Buffer.from("abc"), "last"]
  const goodChunks = [view, [10, 11, 12], Buffer.from("abc"), Buffer.from("last")].map(framing)
  const beforeBody = header.length + Buffer.byteLength("8\r\n")
  const beforeEnd = header.length + goodChunks.reduce((sum, bytes) => sum + bytes.length, 0)
  const abortCause = new Error("synthetic client canceled while the private write was pending")
  let aborted = false

  function finishDrain() {
    configuredDrain++
    queueMicrotask(() => handler.drain())
  }

  const socket = {
    write(data, offset, length) {
      if (arguments.length === 3) {
        assert.equal(data, view)
        assert.equal(length, view.byteLength - offset)
        observedView++
      } else {
        assert(Buffer.isBuffer(data))
        offset = 0
        length = data.byteLength
      }
      if (mode === "aborted" && wire.length >= beforeBody && !aborted) {
        aborted = true
        queueMicrotask(() => record.controller.abort(abortCause))
        return 0
      }
      const allowance = [13, 0, 2, 5, 64][writes.length % 5]
      const sent = Math.min(length, allowance)
      writes.push([length, sent])
      for (let i = 0; i < sent; i++) wire.push(data[offset + i])
      if (sent < length) finishDrain()
      if (wire.length === beforeEnd + terminal.length) {
        queueMicrotask(() => handler.data(socket, ack("204 No Content")))
      }
      return sent
    },
    timeout(seconds) {
      assert.equal(seconds, 30 * 60)
      events.push("timeout installed")
    },
    shutdown() {
      assert.equal(arguments.length, 0)
      events.push("sender half closed")
      queueMicrotask(() => handler.data(socket, ack("502 Bad Gateway")))
    },
    terminate() {
      events.push("socket terminated")
    }
  }
  const bun = { async connect(options) {
    assert.equal(options.hostname, "127.0.0.1")
    assert.equal(options.port, 8123)
    handler = options.socket
    handler.open(socket)
    return socket
  } }
  const upload = uploadFunction(name, bun)
  const body = {async *[Symbol.asyncIterator]() {
    try {
      assert.equal(wire.length, header.length)
      let sent = header.length
      for (const [index, chunk] of chunks.entries()) {
        yield chunk
        if (index === 0 && mode === "cut") throw sourceError
        if (index !== 1) {
          const part = goodChunks[index === 0 ? 0 : index - 1]
          sent += part.length
        }
        assert.equal(wire.length, sent, "pull only follows a complete previous HTTP chunk")
      }
    } finally {
      events.push("iterator released")
    }
  }}

  let expected = Buffer.concat([header, ...goodChunks, Buffer.from(terminal)])
  if (mode === "cut") {
    expected = Buffer.concat([header, goodChunks[0]])
    await assert.rejects(upload("upload", record, permit, body), (error) => error === sourceError)
    assert.equal(record.controller.signal.aborted, false)
    assert.deepEqual(events, ["iterator released", "timeout installed", "sender half closed", "socket terminated"])
    assert.equal(getterCalls, 0)
  } else if (mode === "aborted") {
    expected = Buffer.concat([header, Buffer.from("8\r\n")])
    await assert.rejects(upload("upload", record, permit, body), (error) => error === abortCause)
    assert.deepEqual(events, ["socket terminated", "iterator released", "socket terminated"])
    assert.equal(getterCalls, 0)
  } else {
    await upload("upload", record, permit, body)
    assert.deepEqual(events, ["iterator released", "socket terminated"])
    assert.equal(getterCalls, 1, "a view with its own getter takes the stock path")
  }
  assert(configuredDrain > 0)
  assert(writes.some(([length, sent]) => length > sent && sent > 0))
  assert(writes.some(([, sent]) => sent === 0))
  assert.deepEqual(record.messages, [{id: "upload", event: "native-upload"}])
  assert.deepEqual(Buffer.from(wire), expected)
  assert.equal(observedView > 0, name === "views")
  return {mode, writes, events, drains: configuredDrain}
}

for (const mode of ["complete", "cut", "aborted"]) {
  const control = await fakeUpload("control", mode)
  const views = await fakeUpload("views", mode)
  assert.deepEqual(views, control)
  console.log(JSON.stringify({mode, wireEqual: true, writes: views.writes.length,
    drains: views.drains, events: views.events}))
}

if (typeof Bun !== "undefined") {
  // With the real Bun API, the explicit write offset is relative to the
  // supplied view. Receiving the full backing allocation would leak sentinels.
  const received = Promise.withResolvers()
  received.promise.catch(() => {})
  const server = Bun.listen({hostname: "127.0.0.1", port: 0, socket: {
    data(_socket, data) { receivedBytes.push(...data) },
    end() { received.resolve() },
    close() { received.resolve() },
    error(_socket, error) { received.reject(error) }
  }})
  const receivedBytes = []
  try {
    const client = await Bun.connect({hostname: "127.0.0.1", port: server.port, socket: {
      data() {},
      error(_socket, error) { received.reject(error) }
    }})
    try {
      assert.equal(client.write(view, 2, 4), 4)
      client.shutdown()
      await received.promise
      assert.deepEqual(receivedBytes, [3, 4, 5, 6])
    } finally {
      client.terminate()
    }
  } finally {
    server.stop(true)
  }
  console.log(JSON.stringify({stockBun: Bun.version, boundedViewSocketBytes: receivedBytes}))
}
