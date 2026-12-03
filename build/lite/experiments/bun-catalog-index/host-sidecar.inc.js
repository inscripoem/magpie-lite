// Optional exact-catalog sidecar. The existing JSON reader is the fallback.
const mdevSidecars = new WeakMap()

function mdevToken(catalog) {
  return mdevSidecars.get(catalog)?.token ?? catalog
}

function closeMdevSidecar(catalog) {
  const sidecar = mdevSidecars.get(catalog)
  if (!sidecar) return
  mdevSidecars.delete(catalog)
  try { fs.closeSync(sidecar.fd) } catch {}
}

function readMdevSlice(fd, start, end) {
  const bytes = Buffer.allocUnsafe(end - start)
  let offset = 0
  while (offset < bytes.length) {
    const n = fs.readSync(fd, bytes, offset, bytes.length - offset, start + offset)
    if (!n) throw new Error("short catalog snapshot read")
    offset += n
  }
  return JSON.parse(bytes.toString("utf8"))
}

function mdevFingerprint(fd, size, buffer) {
  const before = fs.fstatSync(fd)
  if (!before.isFile() || before.size !== size) return
  const hash = new Bun.CryptoHasher("sha256")
  for (let offset = 0; offset < size;) {
    const n = fs.readSync(fd, buffer, 0, Math.min(buffer.length, size - offset), offset)
    if (!n) return
    hash.update(buffer.subarray(0, n))
    offset += n
  }
  const after = fs.fstatSync(fd)
  if (before.size === after.size && before.mtimeMs === after.mtimeMs && before.ctimeMs === after.ctimeMs)
    return hash.digest("hex")
}

function readMdevSidecar(livePath) {
  if (process.env.MAGPIE_LITE_CATALOG_INDEXED !== "1") return
  const manifestPath = process.env.MAGPIE_LITE_CATALOG_MANIFEST
  const manifestHash = process.env.MAGPIE_LITE_CATALOG_MANIFEST_SHA256
  if (!manifestPath || !manifestHash) return
  let snapshot
  try {
    const source = fs.readFileSync(manifestPath)
    if (new Bun.CryptoHasher("sha256").update(source).digest("hex") !== manifestHash) return
    const manifest = JSON.parse(source.toString("utf8"))
    const { format, sha256, size, entries } = manifest
    if (format !== 1 || !/^[0-9a-f]{64}$/.test(sha256) || !Number.isSafeInteger(size) || size < 2 ||
        !Array.isArray(entries)) return
    const buffer = Buffer.allocUnsafe(64 << 10)
    const live = fs.openSync(livePath, "r")
    try {
      if (mdevFingerprint(live, size, buffer) !== sha256) return
    } finally {
      fs.closeSync(live)
    }
    snapshot = fs.openSync(path.join(path.dirname(manifestPath), sha256 + ".catalog.json"), "r")
    if (mdevFingerprint(snapshot, size, buffer) !== sha256) return
    const target = {}
    const spans = new Map()
    for (const [key, start, end] of entries) {
      if (typeof key !== "string" || !Number.isSafeInteger(start) || !Number.isSafeInteger(end) ||
          start < 0 || end <= start || end > size) return
      spans.set(key, [start, end])
      Object.defineProperty(target, key, { value: undefined, enumerable: true, configurable: true, writable: true })
    }
    const fd = snapshot
    const view = new Proxy(target, {
      get(target, key, receiver) {
        const span = spans.get(key)
        if (span) {
          const value = readMdevSlice(fd, ...span)
          Object.defineProperty(target, key, { value, enumerable: true, configurable: true, writable: true })
          spans.delete(key)
        }
        return Reflect.get(target, key, receiver)
      },
    })
    mdevSidecars.set(view, { fd, token: Symbol("indexed catalog generation") })
    snapshot = undefined
    const report = process.env.MAGPIE_LITE_CATALOG_INDEX_REPORT
    if (report) {
      try { fs.appendFileSync(report, JSON.stringify({ pid: process.pid, indexed: true, sha256, entries: entries.length }) + "\n") }
      catch {}
    }
    return view
  } catch {
    // A mismatched or unreadable sidecar is invisible to the legacy reader.
    return
  } finally {
    if (snapshot !== undefined) {
      try { fs.closeSync(snapshot) } catch {}
    }
  }
}

