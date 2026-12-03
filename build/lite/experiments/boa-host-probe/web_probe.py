#!/usr/bin/env python3
"""Compare an official Boa Web API component with Bun using only a loopback body."""
import argparse
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import threading

from probe import fresh_env, save

BODY = "one-世界-two"


class Vendor(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass
    def do_GET(self):
        body = BODY.encode("utf-8")
        self.server.observations.append(self.path)
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body[:6])  # Intentionally split within a UTF-8 character.
        self.wfile.flush()
        self.wfile.write(body[6:])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("boa", "bun", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    for name, value in vars(args).items():
        setattr(args, name, value.resolve())
    assert not args.out.exists()
    args.out.mkdir()
    home = args.out / "synthetic-home"
    home.mkdir()
    env = fresh_env(home)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Vendor)
    server.observations = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = "http://127.0.0.1:" + str(server.server_port) + "/body"
    report = {"complete": False, "scope": "official Boa example fetch/Response component, not Magpie host or streaming benchmark",
              "body_utf8": BODY, "boa_sha256": sha256(args.boa.read_bytes()).hexdigest(),
              "bun_sha256": sha256(args.bun.read_bytes()).hexdigest()}
    try:
        boa = json.loads(subprocess.check_output([str(args.boa), "web", url], env=env, text=True, timeout=30))
        source = """const response=await fetch(process.argv[1]);process.stdout.write(JSON.stringify({
          status:response.status,bodyType:typeof response.body,getReaderType:typeof response.body?.getReader,
          readableStreamType:typeof ReadableStream,cloneType:typeof response.clone,text:await response.text()
        }));"""
        bun = json.loads(subprocess.check_output([str(args.bun), "--eval", source, url], env=env, text=True, timeout=30))
        report.update(boa=boa, bun=bun, vendor_requests=server.observations)
        assert boa["outcome"]["state"] == "fulfilled", boa
        assert boa["outcome"]["response"]["status"] == bun["status"] == 200
        assert boa["outcome"]["response"]["text"] == bun["text"] == BODY
        assert server.observations == ["/body", "/body"]
        report["complete"] = True
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
        save(args.out / "result.json", report)


if __name__ == "__main__":
    main()
