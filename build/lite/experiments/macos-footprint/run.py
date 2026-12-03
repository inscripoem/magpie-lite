#!/usr/bin/env python3
"""Compile and launch an independent WKWebView attribution probe on macOS."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import platform
import plistlib
import subprocess
import sys
import tempfile
import threading
import uuid


PAGE = b"""<!doctype html><p>Mac memory fixture</p><canvas width=32 height=32></canvas>
<script>
window.fixtureAllocation = new Uint8Array(4 * 1024 * 1024).fill(17);
const canvas = document.querySelector('canvas');
const context = canvas.getContext('webgl');
if (context) { context.clearColor(0, 0, 1, 1); context.clear(context.COLOR_BUFFER_BIT); }
window.fixtureReady = true;
</script>"""


class Fixture(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/":
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'")
        self.send_header("Content-Length", str(len(PAGE)))
        self.end_headers()
        self.wfile.write(PAGE)

    def log_message(self, format, *args):
        pass


def compile_app(root):
    app = root / "WKFootprintProbe.app"
    binary = app / "Contents" / "MacOS" / "probe"
    binary.parent.mkdir(parents=True)
    info = {
        "CFBundleIdentifier": "ai.magpie.fixture." + uuid.uuid4().hex,
        "CFBundleExecutable": "probe",
        "CFBundleName": "WKFootprintProbe",
        "CFBundlePackageType": "APPL",
        "LSUIElement": True,
        # The fixture code rejects non-loopback addresses and serves a
        # single static page. This permission applies only to this app.
        "NSAppTransportSecurity": {"NSAllowsArbitraryLoadsInWebContent": True},
    }
    (app / "Contents" / "Info.plist").write_bytes(plistlib.dumps(info))
    source = Path(__file__).resolve().with_name("probe.m")
    subprocess.run(["xcrun", "--sdk", "macosx", "clang", "-fobjc-arc", "-Wall", "-Wextra",
                    "-framework", "AppKit", "-framework", "WebKit", str(source), "-o", str(binary)],
                   check=True, timeout=30)
    subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", str(app)], check=True, timeout=15)
    return app


def run(root):
    # LaunchServices creates the regular app context. The sleep process is
    # a known unrelated control in the calling runner's context.
    app = compile_app(root)
    observation = root / "fixture.json"
    home = root / "home"
    home.mkdir()
    environment = {key: os.environ[key] for key in ("PATH", "LANG", "LC_ALL", "TMPDIR") if key in os.environ}
    environment.update(HOME=str(home), CFFIXED_USER_HOME=str(home))
    with ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server:
        serving = threading.Thread(target=server.serve_forever, daemon=True)
        serving.start()
        control = subprocess.Popen(["/bin/sleep", "65"], env=environment)
        try:
            result = subprocess.run(["/usr/bin/open", "-n", "-W", str(app), "--args", str(observation),
                        f"http://127.0.0.1:{server.server_port}/", str(control.pid)],
                        env=environment, text=True, capture_output=True, timeout=55)
            if result.returncode or not observation.is_file():
                return {"failure": "LaunchServices did not produce a probe report",
                        "open_exit": result.returncode, "open_stderr": result.stderr}
            return json.loads(observation.read_text(encoding="utf-8"))
        finally:
            if control.poll() is None:
                control.terminate()
            control.wait(timeout=5)
            server.shutdown()
            serving.join(timeout=5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if sys.platform != "darwin" or os.geteuid() == 0:
        parser.error("run on a macOS runner as its ordinary user")
    host = {"os": platform.mac_ver()[0], "arch": platform.machine(), "uid": os.geteuid()}
    with tempfile.TemporaryDirectory(prefix="magpie-mac-footprint-") as tmp:
        try:
            result = run(Path(tmp))
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            result = {"failure": str(error)}
    usable = result.get("usable_for_fixture") in {"jetsam", "resource"}
    report = {**host, **result, "passed": usable}
    with args.out.open("x", encoding="utf-8") as output:
        json.dump(report, output, indent=2)
        output.write("\n")
    return 0 if usable else 1


if __name__ == "__main__":
    sys.exit(main())
