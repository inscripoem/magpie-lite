#!/usr/bin/env python3
"""Verify real Bun fetch cancellation and routing after it."""
import argparse
import json
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("repo", "binary", "bun", "catalog", "out"):
        parser.add_argument("--" + option, type=Path, required=True)
    parser.add_argument("--socket", action="store_true")
    args = parser.parse_args()
    sys.path.insert(0, str(args.repo.resolve() / "build/lite"))
    import benchmark as bench

    cancelled = threading.Event()
    result = {"origin_frames_before_abort": None, "cancel_account_verified": False}
    marker = "fixture abort probe"

    class Vendor(bench.Vendor):
        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            key = self.headers.get("Authorization", "").removeprefix("Bearer ")
            if key not in (*bench.FAKE_KEYS, bench.ALT_KEY) or self.path != "/v1/chat/completions":
                self.send_error(403, "expected a synthetic plugin account")
                return
            abort_probe = request["messages"][0]["content"] == marker
            if abort_probe:
                result["cancel_account_verified"] = key in bench.FAKE_KEYS
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(bench.FRAME) * bench.EVENTS + len(bench.DONE)))
            self.end_headers()
            sent = 0
            try:
                for _ in range(bench.EVENTS):
                    self.wfile.write(bench.FRAME)
                    self.wfile.flush()
                    sent += 1
                    if abort_probe:
                        time.sleep(.008)
                self.wfile.write(bench.DONE)
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                if abort_probe:
                    result["origin_frames_before_abort"] = sent
                    cancelled.set()

    args.out.mkdir(parents=True, exist_ok=False)
    vendor = bench.ThreadingHTTPServer(("127.0.0.1", 0), Vendor)
    vendor.daemon_threads = True
    threading.Thread(target=vendor.serve_forever, daemon=True).start()
    origin = f"http://127.0.0.1:{vendor.server_port}"
    log_path = args.out / "gateway.log"
    uploads_path = (args.out / "uploads.txt").resolve()
    try:
        with tempfile.TemporaryDirectory(prefix="magpie-lite-bench-") as tmp:
            home = Path(tmp)
            address = bench.free_address()
            env = bench.environment(home)
            env.update(MAGPIE_LITE_RUST_FIXTURE="1", MAGPIE_LITE_RUST_CATALOG=str(args.catalog.resolve()),
                       MAGPIE_ADDR=address, MAGPIE_BUN=str(args.bun.resolve()), FAKE_BASE=origin + "/v1",
                       FAKE_API=origin + "/v1", HTTP_PROXY=origin, HTTPS_PROXY=origin,
                       http_proxy=origin, https_proxy=origin, NO_PROXY="127.0.0.1,localhost",
                       no_proxy="127.0.0.1,localhost")
            if args.socket:
                env.update(MAGPIE_LITE_NATIVE_UPLOAD="socket", MAGPIE_LITE_NATIVE_UPLOAD_REPORT=str(uploads_path))
            cfg = home / "config/magpie"
            cfg.mkdir(parents=True)
            fixtures = (bench.FAKE_PLUGIN, bench.SECOND_PLUGIN)
            accounts = dict(zip(("fakeco", "fakeco#second", "fakeco#third"), bench.FAKE_KEYS))
            accounts["lite-fixture-alt"] = bench.ALT_KEY
            (cfg / "settings.json").write_text('{"noStats":false}')
            (cfg / "plugins.json").write_text(json.dumps({"plugins": [{"spec": str(p)} for p in fixtures]}))
            (cfg / "plugin-auth.json").write_text(json.dumps({k: {"type": "api", "key": v} for k, v in accounts.items()}))
            with log_path.open("w") as log:
                proc = subprocess.Popen([str(args.binary.resolve()), "serve"], env=env, stdout=log, stderr=log)
                try:
                    base = "http://" + address
                    models = bench.ready(proc, base, ["fake-1", "lite-fixture-alt-1"])
                    result["models"] = models
                    children = [p for p in bench.snapshot(proc.pid) if p["pid"] != proc.pid]
                    if len(children) != 1 or not children[0]["name"].startswith("bun"):
                        raise RuntimeError("expected exactly one actual Bun child")
                    body = json.dumps({"model": models[0], "stream": True,
                                       "messages": [{"role": "user", "content": marker}]}).encode()
                    host, port = address.rsplit(":", 1)
                    with socket.create_connection((host, int(port)), timeout=5) as conn:
                        head = (f"POST /v1/chat/completions HTTP/1.1\r\nHost: {address}\r\n"
                                f"Content-Length: {len(body)}\r\nContent-Type: application/json\r\n\r\n").encode()
                        conn.sendall(head + body)
                        first = bytearray()
                        while b"data: " not in first and len(first) < 16384:
                            chunk = conn.recv(4096)
                            if not chunk:
                                break
                            first.extend(chunk)
                        if not first.startswith(b"HTTP/1.1 200") or b"data: " not in first:
                            raise RuntimeError("missing the actual upstream SSE response")
                        conn.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                    if not cancelled.wait(3) or not result["cancel_account_verified"]:
                        raise RuntimeError("origin did not verify request cancellation")
                    for model in models:
                        bench.request(base, model)
                    result["post_abort_complete_hashes"] = len(models)
                finally:
                    proc.terminate()
                    try:
                        proc.wait(timeout=6)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                        raise
            if proc.returncode != 0 or "fixture host abort sent for id" not in log_path.read_text():
                raise RuntimeError("missing abort RPC or orderly shutdown")
            try:
                state, born, _, _ = bench.process_stat(children[0]["pid"])
                if state != "Z" and born == children[0]["born"]:
                    raise RuntimeError("fixture Bun survived gateway shutdown")
            except ProcessLookupError:
                pass
            except FileNotFoundError:
                pass
            result["bun_retired"] = True
            if args.socket:
                events = uploads_path.read_text().splitlines()
                if len(events) != 5 or events.count("opened") != 3 or events.count("complete") != 2:
                    raise RuntimeError("expected one aborted socket upload and two complete recovery uploads")
                result["opened_socket_uploads"] = 3
                result["complete_socket_uploads"] = 2
        result["complete"] = True
    finally:
        vendor.shutdown()
        vendor.server_close()
        (args.out / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
