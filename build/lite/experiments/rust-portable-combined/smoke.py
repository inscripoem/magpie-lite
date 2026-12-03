#!/usr/bin/env python3
"""Exercise unary Chat, default account behavior, and opt-in restart behavior."""
import argparse
from contextlib import contextmanager
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time

HOME_SEED = (
    ("fakeco", "fakeco", "API key …-key", True),
    ("fakeco", "fakeco#second", "API key …cond", False),
    ("fakeco", "fakeco#third", "API key …hird", False),
    ("lite-fixture-alt", "lite-fixture-alt", "API key …-key", True),
)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def seed_logins(directory):
    rows = [{"agent": "plugin:" + provider, "home": slot, "id": f"fixture-{i}",
             "user": label, "on": True, "first": active, "future": {"ordinal": i}}
            for i, (provider, slot, label, active) in enumerate(HOME_SEED)]
    body = json.dumps(rows, indent=2).encode() + b"\n"
    (directory / "logins.json").write_bytes(body)
    return body


@contextmanager
def gateway(args, bench, template, name, origin, home, *, persisted):
    address = bench.free_address()
    key, nonce = (secrets.token_hex(16) for _ in range(2))
    uploads = args.out / f"{name}-uploads.txt"
    env = dict(template, MAGPIE_LITE_RUST_FIXTURE="1", MAGPIE_LITE_RUST_PARENT_PIPE="1",
               MAGPIE_LITE_RUST_CATALOG=str(args.catalog), MAGPIE_BUN=str(args.bun),
               MAGPIE_ADDR=address, FAKE_BASE=origin + "/v1", FAKE_API=origin + "/v1",
               HTTP_PROXY=origin, HTTPS_PROXY=origin, http_proxy=origin, https_proxy=origin,
               NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost",
               MAGPIE_LITE_RUST_ROSTER_KEY=key, MAGPIE_LITE_RUST_ROSTER_NONCE=nonce)
    if not args.framed:
        env.update(MAGPIE_LITE_NATIVE_UPLOAD="socket", MAGPIE_LITE_NATIVE_UPLOAD_REPORT=str(uploads))
    if persisted:
        env["MAGPIE_LITE_RUST_PERSIST_ACCOUNTS"] = "1"
    # Startup owns this generated host directory. Preserve all profile data across restart.
    generated = home / "config/magpie/rust-gateway-fixture"
    if generated.exists():
        shutil.rmtree(generated)
    path = args.out / f"{name}.log"
    with path.open("w", encoding="utf8") as log:
        process = subprocess.Popen([str(args.binary), "serve"], env=env, stdin=subprocess.PIPE,
                                   stdout=log, stderr=log)
        try:
            models = bench.ready(process, "http://" + address, ["fake-1", "lite-fixture-alt-1"])
            yield address, models, key, uploads
        finally:
            process.stdin.close()
            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                raise
    audit = path.read_text(encoding="utf8")
    require(process.returncode == 0 and re.search(r"fixture Bun pid=\d+ exited=true forced=false", audit),
            f"{name}: gateway or actual Bun did not exit gracefully")


def check_account_uses(calls, start, expected, detail):
    matches = calls[start:]
    require(len(matches) == 1 and matches[0]["account"] == expected, detail)
    return matches[0]["account"]


def roster_for(api):
    return {row["id"]: row for row in api("/api/providers?wait=1")["providers"]}


def switch(api, observer, label):
    before = roster_for(observer)
    api("/api/login/switch", {"agent": "plugin:fakeco", "user": label})
    result = roster_for(observer)
    require(result["fakeco"]["account"]["user"] == label, "separate API session did not see account choice")
    require(result["lite-fixture-alt"] == before["lite-fixture-alt"], "other provider's account changed")


def read_seed(seed):
    return {row["home"]: row for row in json.loads(seed)}


def without_choices(rows):
    return {slot: {key: value for key, value in row.items() if key not in {"on", "first"}}
            for slot, row in rows.items()}


def scenario(args, bench, platform_smoke, files, origin, calls, state, *, persisted):
    tag = "persisted" if persisted else "session"
    with tempfile.TemporaryDirectory(prefix="magpie-lite-bench-") as temp:
        home = Path(temp).resolve()
        template = bench.environment(home)
        config = home / "config/magpie"
        files.fixture_files(config, bench)
        seed = seed_logins(config)
        logins = config / "logins.json"
        backup = config / "logins.json.bak"
        first, second = HOME_SEED[0][2], HOME_SEED[1][2]
        before_other = {path: path.read_bytes() for path in
                        [config / "settings.json", config / "plugins.json", config / "plugin-auth.json"]}
        with gateway(args, bench, template, tag, origin, home, persisted=persisted) as (address, models, key, _):
            base = "http://" + address
            api, observer = (platform_smoke.read_roster(base, key) for _ in range(2))
            require(roster_for(observer)["fakeco"]["account"]["user"] == first, "wrong initial profile choice")
            switch(api, observer, second)
            start = len(calls)
            bench.request(base, models[0])
            switched = check_account_uses(calls, start, bench.FAKE_KEYS[1], "switch did not route to the second Bun slot")
            if persisted:
                saved = logins.read_bytes()
                after = read_seed(saved)
                require(backup.read_bytes() == seed and after["fakeco#second"]["first"] and not after["fakeco"]["first"],
                        "first persisted switch did not back up and publish the right slot")
                require(without_choices(read_seed(seed)) == without_choices(after), "fields outside selection changed")
            else:
                require(logins.read_bytes() == seed and not backup.exists(), "default path wrote Go-schema files")
        with gateway(args, bench, template, tag + "-restart", origin, home, persisted=persisted) as (address, models, key, _):
            base = "http://" + address
            api, observer = (platform_smoke.read_roster(base, key) for _ in range(2))
            expected = second if persisted else first
            require(roster_for(observer)["fakeco"]["account"]["user"] == expected, "restart selected a different account")
            start = len(calls)
            bench.request(base, models[0])
            restarted = check_account_uses(calls, start, bench.FAKE_KEYS[int(persisted)],
                                           "post-restart Bun request used another credential")
            if persisted:
                switch(api, observer, first)
                require(backup.read_bytes() == saved and read_seed(logins.read_bytes())["fakeco"]["first"],
                        "existing backup and login replacement failed")
                require(without_choices(read_seed(logins.read_bytes())) == without_choices(read_seed(seed)),
                        "fields outside selection changed on replacement")
        require(all(path.read_bytes() == body for path, body in before_other.items()), "another profile file changed")
        state[tag] = {"initial": first, "switched": second, "restart": expected,
                      "switched_credential": switched, "restart_credential": restarted,
                      "state_written": persisted, "existing_backup_replaced": persisted}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("repo", "binary", "bun", "catalog", "out", "go-reference"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--framed", action="store_true")
    args = parser.parse_args()
    for name, path in vars(args).items():
        if isinstance(path, Path):
            setattr(args, name, path.resolve(strict=(name != "out")))
    sys.path.insert(0, str(args.repo / "build/lite"))
    import benchmark as bench
    exp = args.repo / "build/lite/experiments"
    sys.path.insert(0, str(exp / "rust-chat-contract"))
    platform_smoke = load("platform_smoke", exp / "rust-platform-fixture/smoke.py")
    files = load("half_close_smoke", exp / "rust-plugin-gateway/smoke-half-close.py")
    unary = load("unary_reference_check", exp / "rust-chat-contract/unary-diff.py")
    unary.fixture.CASES = unary.CASES
    reference_hash = bench.digest_file(args.go_reference)
    frozen = json.loads(Path(__file__).with_name("source-lock.json").read_bytes())
    require(reference_hash == frozen["archived_go_chat_sha256"], "archived Go Chat reference changed")
    reference = json.loads(args.go_reference.read_text(encoding="utf8"))
    args.out.mkdir(parents=True)
    rows = {}
    state = {"complete": False, "os": platform.system(), "arch": platform.machine(),
             "mode": "framed" if args.framed else "socket",
             "binary_sha256": bench.digest_file(args.binary), "bun_sha256": bench.digest_file(args.bun),
             "go_reference_sha256": reference_hash,
             "go_reference_build_sha256": reference["binaries"]["go"],
             "seed": "isolated synthetic Go-schema files", "variants": {"go": reference["variants"]["go"], "rust": rows}}
    calls = []

    class Vendor(bench.Vendor):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            case = body["messages"][0]["content"]
            credential = self.headers.get("Authorization", "").removeprefix("Bearer ")
            if self.path != "/v1/chat/completions" or credential not in (*bench.FAKE_KEYS, bench.ALT_KEY):
                self.send_error(403, "unexpected fixture path or credential")
                return
            calls.append({"case": case, "model": body["model"], "account": credential,
                          "stream": body.get("stream"), "stream_options": body.get("stream_options"),
                          "accept": self.headers.get("Accept")})
            if case in unary.CASES:
                idx, _, status = unary.CASES[case]
                require((idx == 1) == (credential == bench.ALT_KEY), "unary plugin route changed")
                mime, body, cut = unary.response(case)
            else:
                require(case == "synthetic performance fixture", "unexpected request body")
                mime, body, cut, status = "text/event-stream", bench.FRAME * bench.EVENTS + bench.DONE, False, 200
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body) + (65536 if cut else 0)))
            self.send_header("Connection", "close")
            self.send_header("Request-Id", "unary-fixture")
            self.send_header("X-Request-Id", "unary-fixture-x")
            self.end_headers()
            self.close_connection = True
            self.wfile.write(body)
            self.wfile.flush()
            if cut:
                time.sleep(.120)

    with bench.ThreadingHTTPServer(("127.0.0.1", 0), Vendor) as vendor:
        vendor.daemon_threads = True
        worker = threading.Thread(target=vendor.serve_forever, daemon=True)
        worker.start()
        try:
            origin = f"http://127.0.0.1:{vendor.server_port}"
            with tempfile.TemporaryDirectory(prefix="magpie-lite-bench-") as temp:
                home = Path(temp).resolve()
                template = bench.environment(home)
                files.fixture_files(home / "config/magpie", bench)
                with gateway(args, bench, template, "chat", origin, home, persisted=False) as (address, models, _, uploads):
                    for case in unary.CASES:
                        before = len(calls)
                        events = uploads.read_text().splitlines() if uploads.exists() else []
                        row = unary.fixture.client_request(address, models, case)
                        after = uploads.read_text().splitlines() if uploads.exists() else []
                        rows[case] = {**row, "calls": calls[before:], "uploads": after[len(events):]}
            unary.verify(state)
            for flag in (False, True):
                scenario(args, bench, platform_smoke, files, origin, calls, state, persisted=flag)
            state["complete"] = True
        finally:
            vendor.shutdown()
            worker.join()
            (args.out / "result.json").write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n",
                                                  encoding="utf8")
    print(json.dumps({"complete": state["complete"], "mode": state["mode"],
                      "chat_statuses": {name: row["status"] for name, row in rows.items()},
                      "session": state["session"], "persisted": state["persisted"]}))


if __name__ == "__main__":
    main()
