#!/usr/bin/env python3
"""Compare real Bun plugin-host response and cancellation behavior on loopback."""
import argparse
import base64
from contextlib import contextmanager
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import selectors
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time

from prepare import HOST, ROOT, TOOL_DIR, find_bun, setup

sys.path.insert(0, str(ROOT / "build/lite"))
from benchmark import free_address, ready
from sandbox import environment

WINDOW, OVERHEAD, MAX_FRAME = 512 << 10, 2048, 64 << 10
BLOCK = bytes(range(256)) * 256
SSE = (b'data: {"id":"fixture","object":"chat.completion.chunk","model":"lite-fixture-alt-1",'
       b'"choices":[{"index":0,"delta":{"content":"' + b"0123456789abcdef" * 256 +
       b'"},"finish_reason":null}]}\n\n')
END = (b'data: {"id":"fixture","object":"chat.completion.chunk","model":"lite-fixture-alt-1",'
       b'"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')
LARGE = 100 << 20


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


class Work:
    def __init__(self, mode):
        self.mode = mode
        self.sse = mode in ("paused-sse", "abort", "gateway-abort", "gateway-after-abort")
        self.block = SSE if self.sse else BLOCK
        self.count = ((LARGE + len(self.block) - 1) // len(self.block)
                      if mode in ("binary-100MiB", "paused-sse", "abort", "gateway-abort") else 2)
        self.size = self.count * len(self.block) + (len(END) if self.sse else 0)
        self.declared = self.size + (1 << 20) if mode == "truncated" else self.size
        self.status = 429 if mode == "status" else 200
        self.written = 0
        self.failed = False
        self.started = threading.Event()
        self.done = threading.Event()

    def expected(self):
        h = hashlib.sha256()
        for _ in range(self.count):
            h.update(self.block)
        if self.sse:
            h.update(END)
        return h.hexdigest()


class Vendor(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 15

    def log_message(self, *_args):
        pass

    def do_GET(self):
        self.send_error(503, "local fixture refuses external services")

    do_CONNECT = do_GET

    def do_POST(self):
        work = self.server.work
        self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self.send_response(work.status)
        self.send_header("Content-Type", "text/event-stream" if work.sse else "application/octet-stream")
        self.send_header("x-fixture", work.mode)
        self.send_header("Content-Length", str(work.declared))
        self.send_header("Connection", "close")
        self.end_headers()
        work.started.set()
        try:
            for _ in range(work.count):
                self.wfile.write(work.block)
                work.written += len(work.block)
                if work.mode == "truncated":
                    time.sleep(0.15)
            if work.sse:
                self.wfile.write(END)
                work.written += len(END)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            work.failed = True
        finally:
            work.done.set()


@contextmanager
def vendor():
    with ThreadingHTTPServer(("127.0.0.1", 0), Vendor) as server:
        server.daemon_threads = False
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        try:
            yield server, f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            worker.join()


class Wire:
    def __init__(self, child):
        self.child = child
        self.buffer = bytearray()
        self.selector = selectors.DefaultSelector()
        self.selector.register(child.stdout, selectors.EVENT_READ)

    def send(self, **message):
        self.child.stdin.write((json.dumps(message) + "\n").encode())
        self.child.stdin.flush()

    def receive(self):
        while (pos := self.buffer.find(b"\n")) < 0:
            if not self.selector.select(10):
                raise RuntimeError("timed out waiting for a Bun host reply")
            data = os.read(self.child.stdout.fileno(), 1 << 16)
            if not data:
                raise RuntimeError("Bun host stdout closed")
            self.buffer.extend(data)
        msg = json.loads(self.buffer[:pos])
        del self.buffer[:pos + 1]
        return msg

    def wait_for(self, call):
        while True:
            msg = self.receive()
            if msg.get("id") == call:
                return msg
            require("id" not in msg, f"unexpected unrelated response: {msg.get('id')}")

    def credit(self, call, size):
        self.send(method="credit", params={"id": call, "n": size + OVERHEAD})


def fetch(wire, call, url, provider="fixture-default"):
    wire.send(id=call, method="fetch", params={
        "url": url, "provider": provider, "model": "fixture", "method": "POST",
        "npm": "@ai-sdk/openai-compatible", "body": "e30=", "window": WINDOW,
    })


def wait_for_pressure(work):
    # A 100 MiB producer cannot finish while its reader has stopped. Require
    # actual writes followed by sustained no-progress instead of a startup race.
    start = time.monotonic()
    stable = 0
    prev = -1
    while time.monotonic() - start < 7:
        time.sleep(0.1)
        written = work.written
        stable = stable + 1 if written and written == prev else 0
        require(not work.done.is_set(), "producer completed or stopped before credit was restored")
        if stable == 4:
            return written
        prev = written
    raise RuntimeError("did not observe upstream backpressure")


def receive_body(wire, call):
    h, count = hashlib.sha256(), 0
    while True:
        msg = wire.wait_for(call)
        if msg.get("event") == "chunk":
            data = base64.b64decode(msg["data"], validate=True)
            require(0 < len(data) <= MAX_FRAME, "chunked IPC exceeded a frame")
            h.update(data)
            count += len(data)
            wire.credit(call, len(data))
        else:
            return count, h.hexdigest(), msg


def verify_host(wire, server, url):
    result = {}
    for call, mode in enumerate(("binary-100MiB", "paused-sse", "status", "truncated", "abort", "after-abort"), 10):
        work = server.work = Work(mode)
        fetch(wire, call, url + "/fetch")
        head = wire.wait_for(call)
        require(head.get("event") == "head" and head.get("status") == work.status
                and head["headers"].get("x-fixture") == mode, f"status or headers changed in {mode}")
        row = {"status": head["status"]}
        if mode in ("paused-sse", "abort"):
            row["producer_at_pause"] = wait_for_pressure(work)
        if mode == "abort":
            wire.send(method="abort", params={"id": call})
            require(work.done.wait(8) and work.failed and work.written < work.size,
                    "aborted fetch did not stop the upstream producer")
            row["vendor_cancelled"] = True
            # Drain already-written frames, which are allowed to precede
            # abort. The latest fetch has its own stream and credit window.
            work = server.work = Work("after-abort")
            fetch(wire, call + 100, url + "/health")
            while True:
                msg = wire.receive()
                require(msg.get("id") != call or msg.get("event") == "chunk",
                        "an aborted call sent a terminal reply")
                if msg.get("id") == call + 100:
                    require(msg.get("event") == "head" and msg.get("status") == 200,
                            "aborted call stranded the following response")
                    break
            count, digest, terminal = receive_body(wire, call + 100)
            require((count, digest, terminal) == (work.size, work.expected(), {"id": call + 100, "result": None}),
                    "response after abort did not complete")
        else:
            count, digest, terminal = receive_body(wire, call)
            if mode == "truncated":
                require(count < work.declared and "error" in terminal, "truncated origin was treated as a complete reply")
                row["error"] = terminal["error"]["message"]
            else:
                require((count, digest, terminal) == (work.size, work.expected(), {"id": call, "result": None}),
                        f"body changed in {mode}")
            row.update(bytes=count, sha256=digest)
        result[mode] = row

    for call, mode in enumerate(("custom-stream", "locked"), 40):
        fetch(wire, call, url + "/" + mode, provider="fixture-custom")
        head = wire.wait_for(call)
        require((head.get("event"), head.get("status"), head["headers"].get("x-fixture")) ==
                ("head", 418, "custom"), "plugin-created stream lost its original response")
        count, digest, terminal = receive_body(wire, call)
        if mode == "locked":
            require(count == 0 and "error" in terminal and "lock" in terminal["error"]["message"].lower(),
                    "a plugin-locked stream was taken by the native bridge")
        else:
            body = b"custom plugin body"
            require((count, digest, terminal) == (len(body), hashlib.sha256(body).hexdigest(), {"id": call, "result": None}),
                    "plugin-created Web stream changed")
        result[mode] = {"status": head["status"], "bytes": count, "sha256": digest, "terminal": terminal}
    return result


def check_host(bun, name, *, root, out_dir):
    home = root / name
    env = environment(home)
    env.update(HTTP_PROXY="http://127.0.0.1:1", HTTPS_PROXY="http://127.0.0.1:1",
               ALL_PROXY="http://127.0.0.1:1", NO_PROXY="127.0.0.1,localhost",
               LITE_BUN_TRACE_PATH="1")
    auth = home / "auth.json"
    auth.write_text(json.dumps({provider: {"type": "api", "key": "fixture"}
                    for provider in ("fixture-default", "fixture-custom")}))
    script = HOST if name == "control" else out_dir / name / "host.js"
    log = home / "stderr.log"
    with log.open("w") as stderr, vendor() as (server, url):
        child = subprocess.Popen([bun, "run", "--preload", ROOT / "internal/plugin/opens.js", script],
                                 stdout=subprocess.PIPE, stdin=subprocess.PIPE, stderr=stderr, env=env, cwd=home)
        wire = Wire(child)
        try:
            wire.send(id=1, method="init", params={"authPath": str(auth), "directory": str(home),
                      "plugins": [{"spec": "fixture-custom", "target": str(TOOL_DIR / "custom-provider.mjs")}]})
            reply = wire.wait_for(1)
            require("error" not in reply and all("error" not in p for p in reply["result"]["plugins"]),
                    f"fixture plugin did not load: {reply}")
            result = verify_host(wire, server, url)
        finally:
            wire.selector.close()
            child.stdin.close()
            try:
                child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
            child.stdout.close()
    if name != "control":
        used = {int(cols[1]): cols[2] for line in log.read_text().splitlines()
                if (cols := line.split()) and cols[0] == "fixture-read-path"}
        require({used.get(call) for call in (10, 11, 12, 13, 14, 15, 114)} == {"native"},
                f"the native arm did not run: {used}")
        require([used.get(40), used.get(41)] == ["web", "web"],
                f"custom and locked streams must use the original arm: {used}")
    return result


def gateway_request(address, model):
    conn = http.client.HTTPConnection(address, timeout=10)
    conn.request("POST", "/v1/chat/completions", json.dumps({
        "model": model, "stream": True,
        "messages": [{"role": "user", "content": "synthetic abort fixture"}],
    }), {"Content-Type": "application/json"})
    response = conn.getresponse()
    require(response.status == 200, f"gateway returned {response.status}")
    return conn, response


def check_gateway(binary, name, *, root, out_dir):
    home = root / ("gateway-" + name)
    env = environment(home)
    address = free_address()
    config = Path(env["XDG_CONFIG_HOME"]) / "magpie"
    config.mkdir(parents=True)
    (config / "plugins.json").write_text(json.dumps(
        {"plugins": [{"spec": str(TOOL_DIR / "direct-provider.mjs")}]}))
    (config / "plugin-auth.json").write_text(json.dumps(
        {"lite-fixture-alt": {"type": "api", "key": "synthetic-alternate-key"}}))
    with vendor() as (server, url), (home / "gateway.log").open("w+") as log:
        env.update(MAGPIE_ADDR=address, MAGPIE_BUN=str(out_dir / name / "bun"),
                   FAKE_BASE=url + "/v1", GOMAXPROCS="4", MAGPIE_DRAIN="0",
                   HTTP_PROXY=url, HTTPS_PROXY=url, NO_PROXY="127.0.0.1,localhost")
        app = subprocess.Popen([binary, "serve"], env=env, stdout=log, stderr=log)
        try:
            model, = ready(app, "http://" + address, ["lite-fixture-alt-1"])
            work = server.work = Work("gateway-abort")
            conn, response = gateway_request(address, model)
            require(len(response.read(2048)) == 2048 and work.started.is_set(),
                    "client did not get a real stream before disconnecting")
            if conn.sock:
                conn.sock.shutdown(socket.SHUT_RDWR)
            response.close()
            conn.close()
            require(work.done.wait(8) and work.failed and work.written < work.size,
                    "gateway client disconnect did not stop the live vendor response")
            server.work = Work("gateway-after-abort")
            conn, response = gateway_request(address, model)
            with response:
                body = response.read()
            conn.close()
            require(b"data: [DONE]" in body and body.count(b"0123456789abcdef" * 256) == 2,
                    "gateway stream after disconnect changed or failed to finish")
            return {"vendor_cancelled": True, "vendor_written": work.written, "continued": True}
        except Exception:
            log.flush()
            log.seek(0)
            print(log.read()[-5000:], file=sys.stderr)
            raise
        finally:
            if app.poll() is None:
                app.send_signal(signal.SIGTERM)
                try:
                    app.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    app.kill()
                    app.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bun", default="bun", help="Bun 1.4.2 executable path or command")
    parser.add_argument("--work", type=Path, required=True, help="output directory for launchers and reports")
    parser.add_argument("--gateway", type=Path, help="existing full CLI to exercise client disconnect through Go")
    args = parser.parse_args()
    bun = find_bun(args.bun)
    out_dir = args.work.resolve()
    setup(bun, out_dir, False)
    report = {}
    with tempfile.TemporaryDirectory(prefix="lite-bun-stream-parity-") as tmp:
        for name in ("control", "native64"):
            report[name] = check_host(bun, name, root=Path(tmp), out_dir=out_dir)
            print(f"PASS {name}: native 100 MiB/SSE/paused/non-200/truncated/abort, custom and locked streams", flush=True)
            if args.gateway:
                report[name]["gateway-disconnect"] = check_gateway(
                    args.gateway.resolve(strict=True), name, root=Path(tmp), out_dir=out_dir)
                print(f"PASS {name}: real gateway client disconnect stopped vendor and the next stream completed", flush=True)
        for mode, row in report["control"].items():
            if mode == "truncated":
                require(row["error"] == report["native64"][mode]["error"], "early close error changed")
            elif mode not in ("abort", "paused-sse", "gateway-disconnect"):
                require(row == report["native64"][mode], f"observable host outcome changed in {mode}")
    (out_dir / "parity-native64.json").write_text(json.dumps(report, indent=2) + "\n")
