// Numeric-only observer. It never receives or retains a body, view, Response or record.
export const LIMITS = Object.freeze({ active: 64, requests: 128, buckets: 4096, bucketMs: 25,
  fields: 32, histogramBins: 16, bucketFields: 5 })
export const FIELD_NAMES = Object.freeze(["id", "activeSlot", "startMs", "responseMs", "headBeginMs", "headEndMs",
  "socketBeginMs", "firstChunkMs", "endMs", "chunks", "emptyChunks", "chunkBytes", "maxChunkBytes",
  "writeCalls", "writeResults", "requestedWriteBytes", "acceptedWriteBytes", "partialWrites", "drains",
  "waits", "waitTotalMs", "waitMaxMs", "waitBeginMs", "logicalHeldBytes", "chunkOpen", "failed",
  "socketEnded", "sourceCut", "confirmed", "writeErrors", "headCensored", "waitCensored"])
const F = Object.freeze(Object.fromEntries(FIELD_NAMES.map((name, index) => [name, index])))
const HISTOGRAM_UPPER = Object.freeze([0, 64, 256, 1024, 4096, 16384, 65536, 262144,
  1048576, 4194304, 16777216, 67108864, 268435456, 1073741824, 4294967296, Infinity])
const TIME_FIELDS = Object.freeze([F.startMs, F.responseMs, F.headBeginMs, F.headEndMs,
  F.socketBeginMs, F.firstChunkMs, F.endMs, F.waitBeginMs])

export function createStreamDiagnostics(now) {
  const rows = new Float64Array(LIMITS.requests * LIMITS.fields)
  const histogram = new Uint32Array(LIMITS.requests * LIMITS.histogramBins)
  const buckets = new Float64Array(LIMITS.buckets * LIMITS.bucketFields)
  const activeSlots = new Int16Array(LIMITS.active).fill(-1)
  const safe = Number.isSafeInteger
  const finite = Number.isFinite
  const max = Math.max
  const floor = Math.floor
  let count = 0, active = 0, held = 0, waiting = 0, peakHeld = 0, peakActive = 0, peakWaiting = 0
  let invalid = "", invalidAtMs = null, base = null, latest = 0, lastBucket = -1, finalized = false
  const bad = (code) => { if (!invalid) { invalid = code; invalidAtMs = latest } }
  const integer = (value) => typeof value === "number" && safe(value) && value >= 0
  const add = (array, index, value) => {
    const next = array[index] + value
    if (!integer(value) || !safe(next) || next < 0 || (array === histogram && next > 0xffffffff)) bad("counter_overflow")
    else array[index] = next
  }
  const time = () => {
    let value
    try { value = now() } catch { bad("clock_read_failed"); return latest }
    if (typeof value !== "number" || !finite(value)) { bad("invalid_clock"); return latest }
    if (base === null) base = value
    value -= base
    if (value < latest) { bad("clock_regressed"); return latest }
    latest = value
    const bin = floor(value / LIMITS.bucketMs)
    if (bin >= LIMITS.buckets) { bad("time_horizon_exhausted"); return value }
    lastBucket = max(lastBucket, bin)
    const b = bin * LIMITS.bucketFields
    add(buckets, b, 1)
    buckets[b + 1] = max(buckets[b + 1], held)
    buckets[b + 2] = held
    buckets[b + 3] = max(buckets[b + 3], waiting)
    buckets[b + 4] = waiting
    return value
  }
  const at = (handle, allowEnded = false) => {
    if (invalid || finalized) return -1
    if (!integer(handle) || handle >= count) { bad("unknown_handle"); return -1 }
    const p = handle * LIMITS.fields
    if (!allowEnded && rows[p + F.activeSlot] < 0) { bad("inactive_handle"); return -1 }
    return p
  }
  const putTime = (handle, field) => {
    const p = at(handle)
    if (p < 0) return
    if (rows[p + field] >= 0) { bad("duplicate_stage"); return }
    rows[p + field] = time()
  }
  const release = (p) => {
    if (!rows[p + F.chunkOpen]) return
    held -= rows[p + F.logicalHeldBytes]
    rows[p + F.logicalHeldBytes] = 0
    rows[p + F.chunkOpen] = 0
    if (!integer(held)) bad("unbalanced_chunk_bytes")
  }
  const finishWait = (p, censored = false) => {
    if (rows[p + F.waitBeginMs] < 0) return
    const elapsed = time() - rows[p + F.waitBeginMs]
    rows[p + F.waitTotalMs] += elapsed
    rows[p + F.waitMaxMs] = max(rows[p + F.waitMaxMs], elapsed)
    rows[p + F.waitBeginMs] = -1
    rows[p + F.waitCensored] = censored ? 1 : 0
    if (--waiting < 0) bad("unbalanced_waiters")
  }
  return Object.freeze({
    begin(id) {
      if (invalid || finalized) return -1
      if (!integer(id)) { bad("unsupported_rpc_id"); return -1 }
      if (count === LIMITS.requests) { bad("request_history_exhausted"); return -1 }
      for (let i = 0; i < count; i++) if (rows[i * LIMITS.fields] === id) { bad("duplicate_rpc_id"); return -1 }
      const slot = activeSlots.indexOf(-1)
      if (slot < 0) { bad("active_slots_exhausted"); return -1 }
      const handle = count++, p = handle * LIMITS.fields
      rows[p + F.id] = id
      rows[p + F.activeSlot] = slot
      for (const field of TIME_FIELDS) rows[p + field] = -1
      activeSlots[slot] = handle
      peakActive = max(peakActive, ++active)
      rows[p + F.startMs] = time()
      return handle
    },
    response(handle) { putTime(handle, F.responseMs) },
    headBegin(handle) { putTime(handle, F.headBeginMs) },
    headEnd(handle) { putTime(handle, F.headEndMs) },
    socketBegin(handle) { putTime(handle, F.socketBeginMs) },
    chunk(handle, length) {
      const p = at(handle)
      if (p < 0) return
      if (!integer(length) || rows[p + F.chunkOpen]) { bad("invalid_or_nested_chunk"); return }
      rows[p + F.chunkOpen] = 1
      rows[p + F.logicalHeldBytes] = length
      held += length
      if (!safe(held)) { bad("held_bytes_overflow"); return }
      peakHeld = max(peakHeld, held)
      add(rows, p + F.chunks, 1)
      add(rows, p + F.chunkBytes, length)
      if (length === 0) add(rows, p + F.emptyChunks, 1)
      rows[p + F.maxChunkBytes] = max(rows[p + F.maxChunkBytes], length)
      let bin = 0
      while (length > HISTOGRAM_UPPER[bin]) bin++
      add(histogram, handle * LIMITS.histogramBins + bin, 1)
      const stamp = time()
      if (rows[p + F.firstChunkMs] < 0) rows[p + F.firstChunkMs] = stamp
    },
    release(handle) {
      const p = at(handle)
      if (p < 0) return
      release(p)
      time()
    },
    writeAttempt(handle, length) {
      const p = at(handle)
      if (p < 0) return
      add(rows, p + F.writeCalls, 1)
      add(rows, p + F.requestedWriteBytes, length)
      time()
    },
    writeResult(handle, sent, requested) {
      const p = at(handle)
      if (p < 0) return
      add(rows, p + F.writeResults, 1)
      if (sent < 0) add(rows, p + F.writeErrors, 1)
      else if (!integer(sent) || !integer(requested) || sent > requested) bad("invalid_write_result")
      else {
        add(rows, p + F.acceptedWriteBytes, sent)
        if (sent < requested) add(rows, p + F.partialWrites, 1)
      }
      time()
    },
    waitBegin(handle) {
      const p = at(handle)
      if (p < 0) return
      if (rows[p + F.waitBeginMs] >= 0) { bad("nested_wait"); return }
      add(rows, p + F.waits, 1)
      peakWaiting = max(peakWaiting, ++waiting)
      rows[p + F.waitBeginMs] = time()
    },
    waitEnd(handle) { const p = at(handle); if (p >= 0) { finishWait(p); time() } },
    drain(handle) { const p = at(handle, true); if (p >= 0) { add(rows, p + F.drains, 1); time() } },
    failed(handle) { const p = at(handle); if (p >= 0) { rows[p + F.failed] = 1; time() } },
    socketEnd(handle, confirmed, sourceCut) {
      const p = at(handle)
      if (p < 0) return
      if (rows[p + F.socketEnded]) { bad("duplicate_socket_end"); return }
      rows[p + F.socketEnded] = 1
      rows[p + F.confirmed] = confirmed ? 1 : 0
      rows[p + F.sourceCut] = sourceCut ? 1 : 0
      time()
    },
    end(handle) {
      const p = at(handle)
      if (p < 0) return
      if (rows[p + F.headBeginMs] >= 0 && rows[p + F.headEndMs] < 0) rows[p + F.headCensored] = 1
      release(p)
      finishWait(p, true)
      rows[p + F.endMs] = time()
      activeSlots[rows[p + F.activeSlot]] = -1
      rows[p + F.activeSlot] = -1
      if (--active < 0) bad("unbalanced_active")
    },
    finish() {
      if (!invalid && !finalized) time()
      finalized = true
      const complete = active === 0 && held === 0 && waiting === 0
      return { format: 1, valid: !invalid && complete, complete, invalidReason: invalid || (complete ? null : "active_at_flush"),
        invalidAtMs, originPerformanceMs: base, durationMs: latest, limits: LIMITS, fields: FIELD_NAMES,
        bucketFields: ["events", "peakLogicalHeldBytes", "endingLogicalHeldBytes", "peakWaiters", "endingWaiters"],
        histogramInclusiveUpperBounds: HISTOGRAM_UPPER.map((value) => finite(value) ? value : null),
        preallocatedTypedArrayBytes: rows.byteLength + histogram.byteLength + buckets.byteLength + activeSlots.byteLength,
        requests: Array.from({ length: count }, (_, i) => ({ values: Array.from(rows.subarray(i * LIMITS.fields, (i + 1) * LIMITS.fields)),
          histogram: Array.from(histogram.subarray(i * LIMITS.histogramBins, (i + 1) * LIMITS.histogramBins)) })),
        buckets: Array.from({ length: lastBucket + 1 }, (_, i) => Array.from(buckets.subarray(i * LIMITS.bucketFields, (i + 1) * LIMITS.bucketFields))),
        peakLogicalHeldBytes: peakHeld, peakActiveRequests: peakActive, peakWaiters: peakWaiting,
        activeAtFlush: active, logicalHeldBytesAtFlush: held, waitersAtFlush: waiting }
    },
  })
}
