#!/usr/bin/env python3
"""Check source, output, bounded-record and verifier guards without a benchmark."""
import argparse
import copy
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent


def load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bun", type=Path, required=True)
    parser.add_argument("--host", type=Path, required=True)
    args = parser.parse_args()
    prepare, checker = load("prepare"), load("verify")
    with tempfile.TemporaryDirectory(prefix="magpie-lite-bench-diag-") as temporary:
        home = Path(temporary)
        out = home / "prepared"
        manifest = prepare.prepare(args.host.resolve(strict=True), out)
        source = (out / "diagnostic-host.js").read_text().split("// magpie's plugin host:", 1)[0]
        smoke = home / "install-smoke.mjs"
        # Only the diagnostic installer/collector executes here, not the plugin host.
        smoke.write_text(source + """
const handle = __streamDiag.begin(7)
__streamDiag.response(handle)
__streamDiag.headBegin(handle)
__streamDiag.headEnd(handle)
__streamDiag.socketBegin(handle)
__streamDiag.chunk(handle, 3)
__streamDiag.writeAttempt(handle, 3)
__streamDiag.writeResult(handle, 3, 3)
__streamDiag.release(handle)
__streamDiag.socketEnd(handle, true, false)
__streamDiag.end(handle)
process.exit(0)
""")
        env = {key: os.environ[key] for key in ("PATH", "TMPDIR", "LANG") if key in os.environ}
        env.update(HOME=str(home), XDG_CONFIG_HOME=str(home / "config"), XDG_CACHE_HOME=str(home / "cache"),
                   MAGPIE_LITE_RUST_FIXTURE="1", MAGPIE_LITE_NATIVE_UPLOAD="socket",
                   MAGPIE_LITE_STREAM_DIAG_DIR=str(out / "stream-diag"))
        child = subprocess.Popen([str(args.bun), str(smoke)], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            _stdout, stderr = child.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            child.kill()
            child.communicate()
            raise
        assert child.returncode == 0 and not stderr, stderr
        report_path = out / "stream-diag" / f"stream-diag-{child.pid}.json"
        report = json.loads(report_path.read_bytes())
        valid = checker.verify(report, out, args.bun, child.pid, 1)
        assert valid["verified"] and not valid["instrumentation_overhead_measured"]
        mutations = []
        for key, value in [("valid", False), ("complete", False), ("sourceId", "0" * 64),
                           ("pid", child.pid + 1), ("bunRevision", "unreviewed"),
                           ("requests", []), ("activeAtFlush", 1), ("durationMs", 102400)]:
            changed = copy.deepcopy(report)
            changed[key] = value
            mutations.append(changed)
        changed = copy.deepcopy(report)
        changed["clock"]["crossProcessClockIdentityVerified"] = True
        mutations.append(changed)
        changed = copy.deepcopy(report)
        changed["requests"][0]["histogram"][0] += 1
        mutations.append(changed)
        for bad in mutations:
            try:
                checker.verify(bad, out, args.bun, child.pid, 1)
            except (ValueError, KeyError, TypeError):
                pass
            else:
                raise AssertionError("an incomplete or unattributed diagnostic was accepted")
        # Startup output scope checks happen before any application data is read.
        for key, value in [("HOME", str(home / "ordinary-profile")), ("MAGPIE_LITE_RUST_FIXTURE", "0"),
                           ("MAGPIE_LITE_NATIVE_UPLOAD", "iterator"), ("MAGPIE_LITE_STREAM_DIAG_DIR", str(home / "missing"))]:
            bad = {**env, key: value}
            failed = subprocess.run([str(args.bun), str(smoke)], env=bad, capture_output=True, timeout=10)
            assert failed.returncode != 0
        corrupt = home / "changed-host.js"
        corrupt.write_bytes(args.host.read_bytes() + b"\n")
        for source_path, destination in [(corrupt, home / "bad-source"), (args.host, out)]:
            try:
                prepare.prepare(source_path, destination)
            except ValueError:
                pass
            else:
                raise AssertionError("a changed source or reused output was accepted")
        subprocess.run(["node", "--check", "--input-type=module"], input=(out / "diagnostic-host.js").read_bytes(), check=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert manifest["control_sha256"] == manifest["base_sha256"]
        print(json.dumps({"passed": True, "formalTiming": False, "realBunInstallerPid": child.pid,
                          "checks": ["real Bun exit-only report and split hrtime anchors", "normal independent verifier",
                                     "10 incomplete/identity/clock/histogram rejection cases", "private synthetic output scope",
                                     "changed host and reused output rejected", "full generated host JS syntax"]}))


if __name__ == "__main__":
    main()
