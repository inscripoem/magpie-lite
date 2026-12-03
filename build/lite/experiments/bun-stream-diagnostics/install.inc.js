// This is prepended only to a source-hash-locked synthetic host.
const __streamDiagNow = performance.now.bind(performance)
const __streamDiagHrtime = process.hrtime.bigint.bind(process.hrtime)
const __streamDiagWall = Date.now.bind(Date)
const __streamDiagFolder = process.env.MAGPIE_LITE_STREAM_DIAG_DIR
const __streamDiagHome = __streamDiagPath.resolve(process.env.HOME ?? "")
if (!__streamDiagFolder || !__streamDiagPath.isAbsolute(__streamDiagFolder) ||
    !__streamDiagPath.basename(__streamDiagHome).startsWith("magpie-lite-bench-") ||
    process.env.MAGPIE_LITE_RUST_FIXTURE !== "1" || process.env.MAGPIE_LITE_NATIVE_UPLOAD !== "socket") {
  throw new Error("stream diagnostics require an explicit private synthetic socket fixture")
}
const __streamDiagDirectory = __streamDiagFs.lstatSync(__streamDiagFolder)
if (!__streamDiagDirectory.isDirectory() || __streamDiagDirectory.isSymbolicLink() ||
    (__streamDiagDirectory.mode & 0o077) || __streamDiagDirectory.uid !== process.getuid() ||
    __streamDiagFs.realpathSync(__streamDiagFolder) !== __streamDiagPath.resolve(__streamDiagFolder) ||
    __streamDiagFs.readFileSync(__streamDiagPath.join(__streamDiagFolder, ".stream-diag-fixture"), "utf8") !== "magpie-lite-stream-diag-v1\n") {
  throw new Error("stream diagnostics output directory is not the private prepared fixture")
}
const __streamDiagAnchors = new Float64Array(12)
const __streamDiagAnchor = (offset) => {
  __streamDiagAnchors[offset] = __streamDiagNow()
  const ticks = __streamDiagHrtime()
  __streamDiagAnchors[offset + 1] = Number(ticks >> 32n)
  __streamDiagAnchors[offset + 2] = Number(ticks & 0xffffffffn)
  __streamDiagAnchors[offset + 3] = __streamDiagWall()
  __streamDiagAnchors[offset + 4] = __streamDiagNow()
  __streamDiagAnchors[offset + 5] = performance.timeOrigin
}
__streamDiagAnchor(0)
const __streamDiag = createStreamDiagnostics(__streamDiagNow)
process.once("exit", (code) => {
  try {
    const report = __streamDiag.finish()
    __streamDiagAnchor(6)
    const current = __streamDiagFs.lstatSync(__streamDiagFolder)
    if (current.dev !== __streamDiagDirectory.dev || current.ino !== __streamDiagDirectory.ino || !current.isDirectory()) {
      throw new Error("diagnostic output directory identity changed")
    }
    report.atProcessExit = true
    report.exitCode = code
    report.pid = process.pid
    report.platform = process.platform
    report.architecture = process.arch
    report.sourceId = "__STREAM_DIAG_BUILD_ID__"
    report.bunVersion = typeof Bun === "undefined" ? null : Bun.version
    report.bunRevision = typeof Bun === "undefined" ? null : Bun.revision
    report.clock = { source: "performance.now milliseconds; hrtime.bigint anchors only",
      anchorFields: ["performanceBeforeMs", "hrtimeHigh32", "hrtimeLow32", "unixMs", "performanceAfterMs", "timeOriginMs"],
      begin: Array.from(__streamDiagAnchors.subarray(0, 6)), end: Array.from(__streamDiagAnchors.subarray(6)),
      crossProcessClockIdentityVerified: false, anchorTypedArrayBytes: __streamDiagAnchors.byteLength }
    __streamDiagFs.writeFileSync(__streamDiagPath.join(__streamDiagFolder, `stream-diag-${process.pid}.json`),
      JSON.stringify(report) + "\n", { mode: 0o600, flag: "wx" })
  } catch {
    // Missing output is rejected by the independent verifier; do not alter stream errors.
    process.stderr.write("stream diagnostics output failed\n")
  }
})
