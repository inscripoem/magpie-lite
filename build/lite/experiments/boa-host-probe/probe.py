#!/usr/bin/env python3
"""Execute unmodified Magpie modules on the selected Boa build and actual Bun host."""
import argparse
from hashlib import sha256
import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import queue
import subprocess
import threading

B6 = "b6c843dbad7029f16d0d74a994b7c490b2299e10"
PINS = {
    "host.js": ("internal/plugin/host.js", "126add51950508571124cd1b410c1bae4d4bb46f8b7a5e65b73126b70529befc"),
    "opens.js": ("internal/plugin/opens.js", "7457bb2fb573fed3ee1afe203ac41f591c6f4abf6d1217c9dcc02579d2136a37"),
    "pi.js": ("internal/plugin/pi.js", "f1950b4832339c86282d7267d919dd5625c38f9d31ac5facad3f495b6f2053c8"),
    "provider.js": ("internal/plugin/testdata/fake/index.js", "0b8f0cb85b2f512da255797f02a0fb64a06fe839920e157120c083fa4b7a9d55"),
}


def digest(body):
    return sha256(body).hexdigest()


def save(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def fresh_env(home):
    env = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL", "TMPDIR", "SystemRoot") if k in os.environ}
    env.update(HOME=str(home), XDG_CONFIG_HOME=str(home / "config"), XDG_CACHE_HOME=str(home / "cache"),
               BUN_INSTALL_CACHE_DIR=str(home / "bun-cache"), DO_NOT_TRACK="1", MAGPIE_NO_STATS="1")
    return env


def git(repo, path):
    return subprocess.check_output(["git", "-C", str(repo), "show", B6 + ":" + path])


class Vendor(BaseHTTPRequestHandler):
    observations = []
    def log_message(self, *_args):
        pass
    def do_GET(self):
        self.server.observations.append({"path": self.path, "authorization": self.headers.get("authorization", "")})
        body = b"before" if self.path == "/models" else b"unexpected fixture request"
        self.send_response(200 if self.path == "/models" else 500)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def bun_host(args, home, scripts, package, catalog):
    config = home / "config/magpie"
    auth = config / "plugin-auth.json"
    auth.write_text(json.dumps({"fakeco": {"type": "api", "key": "few"}, "fakeco#2": {"type": "api", "key": "many-4567"}}))
    server = ThreadingHTTPServer(("127.0.0.1", 0), Vendor)
    server.observations = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    origin = "http://127.0.0.1:" + str(server.server_port)
    env = fresh_env(home)
    env.update(FAKE_BASE=origin + "/v1", FAKE_API=origin + "/v1", FAKE_MODELS=origin + "/models",
               MAGPIE_HTTP_PROXY=origin, MAGPIE_HTTPS_PROXY=origin)
    frames = queue.Queue()
    received = []
    out = args.out / "bun-host"
    out.mkdir()
    params = {
        "authPath": str(auth), "modelsDevPath": str(catalog), "piPath": str(scripts / "pi.js"),
        "directory": str(config), "plugins": [{"spec": "@fixture/opencode-fake@1.2.3", "target": str(package)}],
        "config": {}, "prefer": {}, "options": {}, "loadMillis": 20000, "listMillis": 20000,
        "lineMax": 33554432, "heavy": {"mb": 512, "afterMillis": 600000, "everyMillis": 60000},
    }
    process = None
    reader = None
    def read_stdout():
        for line in process.stdout:
            row = json.loads(line)
            received.append(row)
            frames.put(row)
        frames.put(None)
    def rpc(number, method, params):
        process.stdin.write((json.dumps({"id": number, "method": method, "params": params}) + "\n").encode())
        process.stdin.flush()
        while True:
            row = frames.get(timeout=30)
            if row is None:
                raise RuntimeError("the actual Bun host exited before its response")
            if row.get("id") == number:
                if "error" in row:
                    raise RuntimeError("original Bun host RPC failed: " + json.dumps(row["error"]))
                return row["result"]
    try:
        with (out / "stderr.log").open("wb") as stderr:
            process = subprocess.Popen([str(args.bun), "run", "--preload", str(scripts / "opens.js"), str(scripts / "host.js")],
                                       cwd=config, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr)
            reader = threading.Thread(target=read_stdout, daemon=True)
            reader.start()
            initialized = rpc(1, "init", params)
            plugins = initialized["plugins"]
            assert len(plugins) == 1 and plugins[0]["spec"] == "@fixture/opencode-fake@1.2.3" and not plugins[0].get("error"), plugins
            providers = rpc(2, "providers", {})
            assert len(providers) == 1 and providers[0]["id"] == "fakeco", providers
            provider = providers[0]
            assert {a["key"] for a in provider["accounts"]} == {"fakeco", "fakeco#2"}, provider
            assert provider["models"], provider
            process.stdin.close()
            assert process.wait(timeout=5) == 0
            reader.join(timeout=5)
            assert not reader.is_alive()
            save(out / "frames.json", received)
            save(out / "vendor.json", server.observations)
            result = {"passed": True, "runtime": "Bun 1.4.2 actual unmodified B6 host", "plugin": plugins[0],
                      "provider": provider["id"], "accounts": [a["key"] for a in provider["accounts"]],
                      "models": [m["id"] for m in provider["models"]], "vendor_requests": len(server.observations),
                      "graceful_exit": True, "host_sha256": digest((scripts / "host.js").read_bytes()),
                      "fixture_sha256": digest((package / "lib/provider.js").read_bytes())}
            save(out / "result.json", result)
            return result
    finally:
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)
        if reader is not None:
            reader.join(timeout=5)
        server.shutdown()
        server.server_close()
        thread.join()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("repo", "boa", "bun", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    for name, value in vars(args).items():
        setattr(args, name, value.resolve())
    assert not args.out.exists()
    args.out.mkdir()
    home = args.out / "synthetic-home"
    config = home / "config/magpie"
    scripts = args.out / "b6-stock"
    package = config / "plugins/node_modules/@fixture/opencode-fake"
    (package / "lib").mkdir(parents=True)
    scripts.mkdir()
    source_hashes = {}
    for name, (source, expected) in PINS.items():
        body = git(args.repo, source)
        assert digest(body) == expected, source
        target = package / "lib/provider.js" if name == "provider.js" else scripts / name
        target.write_bytes(body)
        source_hashes[str(target.relative_to(args.out))] = expected
    manifest = {"name": "@fixture/opencode-fake", "version": "1.2.3", "type": "module", "exports": {"./server": {"import": "./lib/provider.js"}}}
    (package / "package.json").write_text(json.dumps(manifest))
    catalog = scripts / "catalog.json"
    catalog.write_bytes(gzip.decompress(git(args.repo, "internal/catalog/bundled/api.json.gz")))
    assert digest(catalog.read_bytes()) == "39bc367138d954d64ee61dafa3d591a8a7d638a28a84f58b9e160b1bd9da4f91"
    env = fresh_env(home)
    version = subprocess.check_output([str(args.bun), "--version"], text=True, env=env).strip()
    assert version == "1.4.2", version
    cases = {"current-host": args.repo / "internal/plugin/host.js", "b6-host": scripts / "host.js",
             "b6-opens": scripts / "opens.js", "b6-pi": scripts / "pi.js",
             "b6-installed-fake": package / "lib/provider.js",
             "pure-esm-promise": Path(__file__).parent / "fixtures/main.mjs"}
    configuration = json.loads(subprocess.check_output([str(args.boa), "capabilities"], text=True, env=env, timeout=30))
    result = {"complete": False, "scope": "selected Boa module boundaries and actual Bun host; no compatible Boa host implemented",
              "boa_configuration": configuration,
              "boa_binary_sha256": digest(args.boa.read_bytes()), "bun_binary_sha256": digest(args.bun.read_bytes()),
              "bun_version": version, "b6": B6, "inputs": source_hashes, "boa_cases": {}}
    try:
        for name, target in cases.items():
            text = subprocess.check_output([str(args.boa), "module", str(target)], text=True, env=env, timeout=30)
            row = json.loads(text)
            row["source_sha256"] = digest(target.read_bytes())
            result["boa_cases"][name] = row
            save(args.out / ("boa-" + name + ".json"), row)
        pure = result["boa_cases"]["pure-esm-promise"]
        assert pure["execution"]["state"] == "fulfilled" and pure["execution"]["default"] == "42", pure
        for name in ("current-host", "b6-host", "b6-opens", "b6-pi", "b6-installed-fake"):
            assert result["boa_cases"][name].get("execution", {}).get("state") != "fulfilled", name
        result["bun_host"] = bun_host(args, home, scripts, package, catalog)
        result["complete"] = True
    finally:
        save(args.out / "result.json", result)
    print("Executed original host/installed fixture boundaries and original Bun init/providers control.")


if __name__ == "__main__":
    main()
