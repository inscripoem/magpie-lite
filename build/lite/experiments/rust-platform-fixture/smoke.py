#!/usr/bin/env python3
"""Test actual Bun plugin wire behavior and fixture account switching on the host OS."""
import argparse
import hashlib
import http.client
from http.cookiejar import CookieJar
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import secrets
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def env_for(args, bench, home, address, origin, uploads, key, nonce):
    env = bench.environment(home)
    env.update(
        MAGPIE_LITE_RUST_FIXTURE="1", MAGPIE_LITE_RUST_PARENT_PIPE="1",
        MAGPIE_LITE_RUST_CATALOG=str(args.catalog), MAGPIE_BUN=str(args.bun),
        MAGPIE_ADDR=address, FAKE_BASE=origin + "/v1", FAKE_API=origin + "/v1",
        HTTP_PROXY=origin, HTTPS_PROXY=origin, http_proxy=origin, https_proxy=origin,
        NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost",
        MAGPIE_LITE_RUST_ROSTER_KEY=key, MAGPIE_LITE_RUST_ROSTER_NONCE=nonce,
    )
    if not args.framed:
        env.update(MAGPIE_LITE_NATIVE_UPLOAD="socket", MAGPIE_LITE_NATIVE_UPLOAD_REPORT=str(uploads))
    return env


def portable_cancel(address, model):
    host, port = address.rsplit(":", 1)
    body = json.dumps({"model": model, "stream": True,
                       "messages": [{"role": "user", "content": "cancel the client"}]}).encode()
    with socket.create_connection((host, int(port)), timeout=8) as connection:
        head = (f"POST /v1/chat/completions HTTP/1.1\r\nHost: {address}\r\n"
                f"Content-Length: {len(body)}\r\nContent-Type: application/json\r\n\r\n").encode()
        connection.sendall(head + body)
        first = bytearray()
        while b"data: " not in first and len(first) < 16384:
            part = connection.recv(4096)
            if not part:
                break
            first.extend(part)
        require(first.startswith(b"HTTP/1.1 200") and b"data: " in first, "no real Bun SSE was received")
        # struct linger uses unsigned shorts on WinSock and ints on Darwins/Linux.
        layout = "HH" if os.name == "nt" else "ii"
        connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack(layout, 1, 0))


def read_roster(base, key):
    headers = {"Origin": base, "Referer": base + "/", "Content-Type": "application/json"}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                         urllib.request.HTTPCookieProcessor(CookieJar()))

    def request(route, body=None):
        payload = json.dumps(body, ensure_ascii=False).encode() if body else None
        with opener.open(urllib.request.Request(base + route, payload, headers), timeout=8) as response:
            return json.load(response)

    request("/?k=" + key)
    return request


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("repo", "binary", "bun", "catalog", "out"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--framed", action="store_true")
    args = parser.parse_args()
    for name, path in vars(args).items():
        if isinstance(path, Path):
            setattr(args, name, path.resolve(strict=name != "out"))
    sys.path.insert(0, str(args.repo / "build/lite"))
    import benchmark as bench
    original = args.repo / "build/lite/experiments/rust-plugin-gateway/smoke-half-close.py"
    spec = importlib.util.spec_from_file_location("stock_sse_contract", original)
    contract = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(contract)

    count = 3
    incomplete = b'data: {"this":"has no end'
    state = {"complete": False, "os": platform.system(), "architecture": platform.machine(),
             "framed": args.framed, "mode": "native process gateway without GUI",
             "bun_version": subprocess.check_output([str(args.bun), "--version"], text=True).strip(),
             "bun_sha256": bench.digest_file(args.bun), "binary_sha256": bench.digest_file(args.binary)}
    require(state["bun_version"] == "1.4.2", "the fixture requires the measured Bun 1.4.2")
    key, nonce = (secrets.token_hex(16) for _ in range(2))
    cancelled = threading.Event()
    accepted = []
    accepted_lock = threading.Lock()

    class Vendor(bench.Vendor):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            bearer = self.headers.get("Authorization", "").removeprefix("Bearer ")
            message = body["messages"][0]["content"]
            if bearer not in (*bench.FAKE_KEYS, bench.ALT_KEY):
                self.send_error(403, "fixture credentials changed")
                return
            with accepted_lock:
                accepted.append((message, bearer))
            cut = message == "cut the source"
            cancel = message == "cancel the client"
            normal = len(bench.FRAME) * bench.EVENTS + len(bench.DONE)
            declared = (len(bench.FRAME) * count + len(incomplete) + (1 << 20) if cut else
                        len(bench.FRAME) * 2048 + len(bench.DONE) if cancel else normal)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            self.send_header("Content-Length", str(declared))
            self.end_headers()
            self.close_connection = True
            sent = 0
            try:
                if cut:
                    self.wfile.write(bench.FRAME * count + incomplete)
                    self.wfile.flush()
                    time.sleep(.120)
                elif cancel:
                    for _ in range(2048):
                        self.wfile.write(bench.FRAME)
                        self.wfile.flush()
                        sent += 1
                        time.sleep(.015)
                    self.wfile.write(bench.DONE)
                else:
                    self.wfile.write(bench.FRAME * bench.EVENTS + bench.DONE)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                if cancel:
                    state["cancel_origin_frames"] = sent
                    cancelled.set()

    args.out.mkdir(parents=True)
    uploads = args.out / "uploads.txt"
    log_path = args.out / "gateway.log"
    vendor = bench.ThreadingHTTPServer(("127.0.0.1", 0), Vendor)
    vendor.daemon_threads = True
    threading.Thread(target=vendor.serve_forever, daemon=True).start()
    origin = f"http://127.0.0.1:{vendor.server_port}"
    try:
        with tempfile.TemporaryDirectory(prefix="magpie-lite-bench-") as directory:
            home = Path(directory).resolve()
            address = bench.free_address()
            process_env = env_for(args, bench, home, address, origin, uploads, key, nonce)
            contract.fixture_files(home / "config/magpie", bench)
            base = "http://" + address
            with log_path.open("w", encoding="utf8") as log:
                process = subprocess.Popen([str(args.binary), "serve"], stdin=subprocess.PIPE,
                                           stdout=log, stderr=log, env=process_env)
                try:
                    models = bench.ready(process, base, ["fake-1", "lite-fixture-alt-1"])
                    client = http.client.HTTPConnection(address, timeout=10)
                    try:
                        client.connect()
                        client.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 << 10)
                        contract.verify_reply(client, models[1], bench, count, state)
                    finally:
                        client.close()
                    portable_cancel(address, models[0])
                    require(cancelled.wait(8), "mock upstream did not observe Bun abort")
                    for model in models:
                        bench.request(base, model)
                    state["post_cancel_complete_4mib"] = len(models)

                    # Two HTTP sessions and a raw Unicode account label match the
                    # native roster's request. The real UI is a separate gate.
                    roster = read_roster(base, key)
                    controller = read_roster(base, key)
                    before = {row["id"]: row for row in roster("/api/providers?wait=1")["providers"]}
                    require(set(before) == {"fakeco", "lite-fixture-alt"}, "wrong Bun providers")
                    require([len(before[p]["account"]["logins"]) for p in ("fakeco", "lite-fixture-alt")] == [3, 1],
                            "Bun account data changed")
                    target = "API key …cond"
                    controller("/api/login/switch", {"agent": "fakeco", "user": target})
                    after = {row["id"]: row for row in roster("/api/providers?wait=1")["providers"]}
                    require(after["fakeco"]["account"]["user"] == target and
                            before["fakeco"]["account"]["user"] != target and
                            before["lite-fixture-alt"] == after["lite-fixture-alt"], "account readback failed")
                    with accepted_lock:
                        previous = len(accepted)
                    bench.request(base, models[0])
                    with accepted_lock:
                        new = accepted[previous:]
                    require(len(new) == 1 and new[0][1] == bench.FAKE_KEYS[1],
                            "actual Bun dispatch did not follow the selected roster account")
                    state["signed_in_roster"] = [before["fakeco"]["account"]["user"], target]
                    state["vendor_verified_fixture_slot"] = "fakeco#second"
                finally:
                    process.stdin.close()
                    try:
                        process.wait(timeout=8)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                        raise

        audit = log_path.read_text(encoding="utf8")
        child = re.search(r"fixture Bun pid=(\d+) exited=true forced=false", audit)
        require(process.returncode == 0 and child and "fixture host abort sent for id" in audit,
                "missing real Bun abort, successful child exit or graceful gateway shutdown")
        state["bun_pid"] = int(child[1])
        state["shutdown"] = {"rust_exit": process.returncode, "bun_exit_success": True, "forced": False}
        if not args.framed:
            events = uploads.read_text().splitlines()
            require(len(events) == 9 and events.count("opened") == 5 and events.count("complete") == 3
                    and events.count("source-cut") == 1, f"unexpected socket proof {events}")
            state["socket_events"] = events
        state["complete"] = True
    except Exception:
        if log_path.is_file():
            audit = log_path.read_text(encoding="utf8", errors="replace")
            audit = audit.replace(key, "[fixture key]").replace(nonce, "[fixture nonce]")
            print("Fixture gateway failure log:", audit, sep="\n", file=sys.stderr)
        raise
    finally:
        vendor.shutdown()
        vendor.server_close()
        (args.out / "result.json").write_text(json.dumps(state, indent=2, ensure_ascii=True) + "\n", encoding="utf8")
    print(json.dumps(state))


if __name__ == "__main__":
    main()
