// Optional, derived index for the canonical Go-owned Models.dev cache.
const mdevIndexed = new WeakMap()
const mdevIndexHeader = 44
const mdevIndexMax = 256 << 10
const mdevRawMax = 64 << 20
const mdevReadOnly = fs.constants.O_RDONLY | (fs.constants.O_NONBLOCK ?? 0)

function mdevToken(catalog) {
  return mdevIndexed.get(catalog)?.token ?? catalog
}

function closeMdevIndexFD(fd) {
  if (fd !== undefined) {
    try { fs.closeSync(fd) } catch {}
  }
}

function closeMdevIndex(catalog) {
  const index = mdevIndexed.get(catalog)
  if (index) {
    mdevIndexed.delete(catalog)
    closeMdevIndexFD(index.fd)
  }
}

function mdevReadAt(fd, start, size) {
  const data = Buffer.allocUnsafe(size)
  for (let offset = 0; offset < size;) {
    const n = fs.readSync(fd, data, offset, size - offset, start + offset)
    if (!n) throw new Error("short catalog index read")
    offset += n
  }
  return data
}

function mdevFingerprint(fd, start, size, buffer) {
  const before = fs.fstatSync(fd)
  if (!before.isFile() || before.size !== start + size) return
  const hash = new Bun.CryptoHasher("sha256")
  for (let offset = 0; offset < size;) {
    const n = fs.readSync(fd, buffer, 0, Math.min(buffer.length, size - offset), start + offset)
    if (!n) return
    hash.update(buffer.subarray(0, n))
    offset += n
  }
  const after = fs.fstatSync(fd)
  if (before.size === after.size && before.mtimeMs === after.mtimeMs && before.ctimeMs === after.ctimeMs)
    return hash.digest("hex")
}

function readMdevIndex(livePath) {
  if (process.env.MAGPIE_LITE_CATALOG_INDEXED !== "1" ||
      livePath !== process.env.MAGPIE_LITE_CATALOG_INDEX_LIVE) return
  const indexPath = process.env.MAGPIE_LITE_CATALOG_INDEX_PATH
  if (!indexPath) return
  const began = performance.now()
  let snapshot, live
  try {
    snapshot = fs.openSync(indexPath, mdevReadOnly | (fs.constants.O_NOFOLLOW ?? 0))
    if (!fs.fstatSync(snapshot).isFile()) return
    const head = mdevReadAt(snapshot, 0, mdevIndexHeader)
    if (head.toString("ascii", 0, 8) !== "MPCAT1\0\0") return
    const manifestSize = head.readUInt32BE(8)
    if (!manifestSize || manifestSize > mdevIndexMax) return
    const data = mdevReadAt(snapshot, mdevIndexHeader, manifestSize)
    if (new Bun.CryptoHasher("sha256").update(data).digest("hex") !== head.subarray(12).toString("hex")) return
    const { sha256, size, members } = JSON.parse(data.toString("utf8"))
    if (!/^[0-9a-f]{64}$/.test(sha256) || !Number.isSafeInteger(size) || size < 2 || size > mdevRawMax ||
        !Array.isArray(members) || members.length > 4096) return
    const rawOffset = mdevIndexHeader + manifestSize
    const buffer = Buffer.allocUnsafe(64 << 10)
    live = fs.openSync(livePath, mdevReadOnly)
    if (mdevFingerprint(live, 0, size, buffer) !== sha256 ||
        mdevFingerprint(snapshot, rawOffset, size, buffer) !== sha256) return

    const target = {}
    const offsets = new Map()
    for (const { key, start, end } of members) {
      if (typeof key !== "string" || !Number.isSafeInteger(start) || !Number.isSafeInteger(end) ||
          start < 0 || end <= start || end > size) return
      offsets.set(key, [rawOffset + start, end - start])
      Object.defineProperty(target, key, { value: undefined, enumerable: true, configurable: true, writable: true })
    }
    const fd = snapshot
    const view = new Proxy(target, {
      get(target, key, receiver) {
        const range = offsets.get(key)
        if (range) {
          const value = JSON.parse(mdevReadAt(fd, ...range).toString("utf8"))
          Object.defineProperty(target, key, { value, enumerable: true, configurable: true, writable: true })
          offsets.delete(key)
        }
        return Reflect.get(target, key, receiver)
      },
    })
    mdevIndexed.set(view, { fd, token: Symbol("indexed catalog generation") })
    snapshot = undefined
    const report = process.env.MAGPIE_LITE_CATALOG_INDEX_REPORT
    if (report) {
      try {
        fs.appendFileSync(report, JSON.stringify({event: "bun_index_accepted", pid: process.pid, sha256,
          entries: Object.keys(target).length, elapsed_ms: performance.now() - began}) + "\n")
      } catch {}
    }
    return view
  } catch {
    // An unusable index is an optional cache miss.
    return
  } finally {
    closeMdevIndexFD(live)
    closeMdevIndexFD(snapshot)
  }
}

