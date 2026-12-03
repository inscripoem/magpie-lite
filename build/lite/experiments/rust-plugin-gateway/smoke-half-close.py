#!/usr/bin/env python3
"""The stock Chat SSE failure contract for a cut from an actual Bun fetch."""
import argparse
import hashlib
import http.client
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time


def fixture_files(directory, bench):
    directory.mkdir(parents=True)
    (directory / "settings.json").write_text('{"noStats": false}')
    plugins = (bench.FAKE_PLUGIN, bench.SECOND_PLUGIN)
    keys = dict(zip(("fakeco", "fakeco#second", "fakeco#third"), bench.FAKE_KEYS))
    keys["lite-fixture-alt"] = bench.ALT_KEY
    (directory / "plugins.json").write_text(json.dumps({"plugins": [{"spec": str(p)} for p in plugins]}))
    (directory / "plugin-auth.json").write_text(json.dumps({k: {"type": "api", "key": v} for k, v in keys.items()}))


def verify_reply(connection, model, bench, count, state):
    body = {"model": model, "stream": True, "messages": [{"role": "user", "content": "cut the source"}]}
    connection.request("POST", "/v1/chat/completions", json.dumps(body), {"Content-Type": "application/json"})
    with connection.getresponse() as response:
        if response.status != 200:
            raise RuntimeError(f"expected streaming Chat 200, got {response.status}")
        state["paused_ms"] = 300
        time.sleep(.300)
        event, done, errors = 0, 0, []
        digest = hashlib.sha256()
        for line in response:
            if line == b"data: [DONE]\n":
                done += 1
            elif line.startswith(b"data: "):
                item = json.loads(line[6:])
                if "error" in item:
                    errors.append(item["error"])
                else:
                    if errors or done or line != bench.FRAME[:-1]:
                        raise RuntimeError("SSE bytes changed or arrived after termination")
                    digest.update(item["choices"][0]["delta"]["content"].encode())
                    event += 1
            elif line != b"\n":
                raise RuntimeError("the gateway leaked its partial SSE frame")
        state.update(events=event, done_count=done, errors=errors, body_sha256=digest.hexdigest())
        failure = {"type": "api_error", "message": "Lite benchmark fixture: connection lost mid-reply "
                   "(The socket connection was closed unexpectedly. For more information, pass `verbose: true` in the second argument to fetch())"}
        if event != count or done != 1 or errors != [failure]:
            raise RuntimeError(f"expected all complete frames and stock failure SSE: {state}")
        if digest.hexdigest() != hashlib.sha256(bench.TEXT.encode() * count).hexdigest():
            raise RuntimeError("upstream text hash changed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("repo", "binary", "bun", "catalog", "out"):
        parser.add_argument("--" + option, type=Path, required=True)
    parser.add_argument("--framed", action="store_true")
    parser.add_argument("--long", action="store_true", help="also validate one complete 100 MiB-content stream")
    args = parser.parse_args()
    sys.path.insert(0, str(args.repo.resolve() / "build/lite"))
    import benchmark as bench

    count = 3
    incomplete = b'data: {"this":"has no end'
    state = {"upstream_complete_frames": count, "upstream_partial_bytes": len(incomplete)}

    class Vendor(bench.Vendor):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            key = self.headers.get("Authorization", "").removeprefix("Bearer ")
            cut = body["messages"][0]["content"] == "cut the source"
            if key not in (*bench.FAKE_KEYS, bench.ALT_KEY) or (cut and key != bench.ALT_KEY):
                self.send_error(403, "fixture credentials changed")
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            declared = len(bench.FRAME) * count + len(incomplete) + (1 << 20) if cut else len(bench.FRAME) * bench.EVENTS + len(bench.DONE)
            self.send_header("Content-Length", str(declared))
            self.end_headers()
            self.close_connection = True
            if cut:
                self.wfile.write(bench.FRAME * count + incomplete)
                self.wfile.flush()
                time.sleep(.120)  # Deliver the prefix before EOF is signaled by the mock vendor.
            else:
                for _ in range(bench.EVENTS):
                    self.wfile.write(bench.FRAME)
                self.wfile.write(bench.DONE)

    args.out.mkdir(parents=True, exist_ok=False)
    vendor = bench.ThreadingHTTPServer(("127.0.0.1", 0), Vendor)
    vendor.daemon_threads = True
    threading.Thread(target=vendor.serve_forever, daemon=True).start()
    origin = f"http://127.0.0.1:{vendor.server_port}"
    try:
        exercise(args, bench, origin, state, count)
        state["complete"] = True
    finally:
        vendor.shutdown()
        vendor.server_close()
        (args.out / "result.json").write_text(json.dumps(state, indent=2) + "\n")
    print(json.dumps(state))


def exercise(args, bench, origin, state, count):
    reports = (args.out / "uploads.txt").resolve()
    with tempfile.TemporaryDirectory(prefix="magpie-lite-bench-") as tmp:
        home = Path(tmp)
        address = bench.free_address()
        env = bench.environment(home)
        env.update(MAGPIE_LITE_RUST_FIXTURE="1", MAGPIE_LITE_RUST_CATALOG=str(args.catalog.resolve()),
                   MAGPIE_ADDR=address, MAGPIE_BUN=str(args.bun.resolve()), FAKE_BASE=origin + "/v1",
                   FAKE_API=origin + "/v1", HTTP_PROXY=origin, HTTPS_PROXY=origin,
                   http_proxy=origin, https_proxy=origin, NO_PROXY="127.0.0.1,localhost",
                   no_proxy="127.0.0.1,localhost")
        if not args.framed:
            env.update(MAGPIE_LITE_NATIVE_UPLOAD="socket", MAGPIE_LITE_NATIVE_UPLOAD_REPORT=str(reports))
        fixture_files(home / "config/magpie", bench)
        with (args.out / "gateway.log").open("w") as log:
            process = subprocess.Popen([str(args.binary.resolve()), "serve"], env=env, stdout=log, stderr=log)
            try:
                base = "http://" + address
                models = bench.ready(process, base, ["fake-1", "lite-fixture-alt-1"])
                host, port = address.rsplit(":", 1)
                client = http.client.HTTPConnection(host, int(port), timeout=8)
                try:
                    client.connect()
                    client.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 << 10)
                    verify_reply(client, models[1], bench, count, state)
                finally:
                    client.close()
                for model in models:
                    bench.request(base, model)
                state["post_error_verified_responses"] = len(models)
                if args.long:
                    events, digest = bench.EVENTS, bench.EXPECTED_HASH
                    bench.EVENTS = (100 << 20) // len(bench.TEXT)
                    text_hash = hashlib.sha256()
                    repeated = bench.TEXT.encode()
                    for _ in range(bench.EVENTS):
                        text_hash.update(repeated)
                    bench.EXPECTED_HASH = text_hash.hexdigest()
                    try:
                        bench.request(base, models[1])
                        state["long_complete_content_bytes"] = bench.EVENTS * len(repeated)
                        state["long_complete_content_sha256"] = bench.EXPECTED_HASH
                    finally:
                        bench.EVENTS, bench.EXPECTED_HASH = events, digest
            finally:
                process.terminate()
                try:
                    process.wait(timeout=6)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                    raise
        if process.returncode != 0:
            raise RuntimeError("Rust gateway did not retire normally")
    if not args.framed:
        events = reports.read_text().splitlines()
        expected = ["opened", "source-cut", "opened", "complete", "opened", "complete"]
        if args.long:
            expected += ["opened", "complete"]
        if events != expected:
            raise RuntimeError(f"unexpected upload events {events}")
        state["upload_events"] = events


if __name__ == "__main__":
    main()
