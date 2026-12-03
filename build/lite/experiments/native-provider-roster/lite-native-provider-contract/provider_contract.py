#!/usr/bin/env python3
"""Collect Providers behavior from an existing Magpie binary in an isolated home."""
import argparse
import hashlib
from http.cookiejar import CookieJar
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import quote, urljoin
import urllib.request

import benchmark
from sandbox import environment

PROVIDER_IDS = ("fakeco", "lite-fixture-alt")
MODELS = ("fake-1", "lite-fixture-alt-1")
PANEL = benchmark.ROOT / "internal/gui/testdata/panel-plugin"


def fixture(env, config):
    """Install the two benchmark plugins and the upstream Notes panel fixture."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), benchmark.Vendor)
    server.daemon_threads = True
    server.account_requests = {}
    server.account_lock = threading.Lock()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    endpoint = f"http://127.0.0.1:{server.server_port}"
    env.update(FAKE_BASE=endpoint + "/v1", FAKE_API=endpoint + "/v1",
               FAKE_MODELS_LOG=str(config / "models-hook.log"), MAGPIE_DRAIN="0",
               HTTP_PROXY=endpoint, HTTPS_PROXY=endpoint, ALL_PROXY=endpoint,
               http_proxy=endpoint, https_proxy=endpoint, all_proxy=endpoint,
               NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost")
    specs = (benchmark.FAKE_PLUGIN, benchmark.SECOND_PLUGIN, PANEL)
    accounts = dict(zip(("fakeco", "fakeco#second", "fakeco#third", "lite-fixture-alt"),
                        (*benchmark.FAKE_KEYS, benchmark.ALT_KEY)))
    (config / "plugins.json").write_text(json.dumps({"plugins": [{"spec": str(p)} for p in specs]}))
    (config / "plugin-auth.json").write_text(json.dumps({
        identity: {"type": "api", "key": key} for identity, key in accounts.items()}))
    return server


def wait(description, condition, timeout=20):
    stop = time.monotonic() + timeout
    last_error = None
    while time.monotonic() < stop:
        try:
            found = condition()
            if found:
                return found
        except OSError as error:
            last_error = error
        time.sleep(0.075)
    raise RuntimeError(f"timed out waiting for {description}; last error: {last_error}")


class WebAPI:
    def __init__(self, address):
        self.origin = "http://" + address
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                                 urllib.request.HTTPCookieProcessor(CookieJar()))

    def read(self, route, body=None):
        if not route.startswith("/") or route.startswith("//"):
            raise ValueError("the fixture only makes requests to its own loopback web server")
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.origin + route, data=data,
            headers={"Origin": self.origin, "Referer": self.origin + "/",
                     "Content-Type": "application/json"})
        with self.opener.open(request, timeout=35) as response:
            return response.read(), dict(response.headers)

    def call(self, route, body=None):
        blob, _ = self.read(route, body)
        value = json.loads(blob) if blob else None
        if isinstance(value, dict) and value.get("error"):
            raise RuntimeError(f"{route}: {value['error']}")
        return value


def providers(state):
    return {row["id"]: row for row in state["providers"]}


def row_state(row):
    account = row.get("account") or {}
    return {"id": row["id"], "name": row["name"], "icon": row["icon"],
            "host": row["host"], "off": bool(row.get("off")),
            "billingKind": row.get("billingKind", ""), "ready": bool(row.get("ready")),
            "models": [{"id": model["id"], "on": bool(model.get("on"))} for model in row["models"]],
            "agent": account.get("agent"), "account": account.get("user"),
            "logins": [{"user": login["user"], "active": bool(login.get("active")),
                        "on": bool(login.get("on")), "lapsed": bool(login.get("lapsed"))}
                       for login in account.get("logins", [])]}


def exercise_api(api, checks):
    fresh = api.call("/api/providers?wait=1")
    rows = providers(fresh)
    before = {pid: row_state(rows[pid]) for pid in PROVIDER_IDS}
    for pid, model_id in zip(PROVIDER_IDS, MODELS):
        row = before[pid]
        assert row["name"] and row["icon"] and row["ready"] and not row["off"], row
        assert {"id": model_id, "on": True} in row["models"], row
    assert len(before["fakeco"]["logins"]) == 3, before["fakeco"]
    retained = providers(api.call("/api/providers?last=1"))
    assert {pid: row_state(retained[pid]) for pid in PROVIDER_IDS} == before
    checks["provider-list"] = before

    stub = next(p for p in fresh["plugins"] if p["pid"] == "fakeco")
    key_method = next(k for k, v in enumerate(stub["methods"]) if v["type"] == "api")
    key = {"provider": stub["pid"], "method": key_method, "inputs": {}}
    assert api.call("/api/plugin-signin/prompt", key).get("prompt") is None
    status = api.call("/api/plugin-signin", {**key, "key": "synthetic-key-contract"})
    assert status["state"] == "done" and status["agent"] == "fakeco", status
    connected = row_state(providers(api.call("/api/providers?wait=1"))["fakeco"])
    old_users = {row["user"] for row in before["fakeco"]["logins"]}
    new_users = {row["user"] for row in connected["logins"]} - old_users
    assert len(new_users) == 1 and len(connected["logins"]) == 4, connected
    checks["connect-api-key"] = {"new": sorted(new_users), "accountCount": len(connected["logins"])}

    fetched = api.call("/api/provider/models", {"id": "fakeco"})
    assert fetched["count"] > 0 and fetched["provider"]["id"] == "fakeco", fetched
    fetched_row = row_state(fetched["provider"])
    assert {"id": "fake-1", "on": True} in fetched_row["models"], fetched_row
    checks["refresh-models"] = {"count": fetched["count"], "models": fetched_row["models"]}

    chosen = next(user for user in sorted(old_users) if user != connected["account"])
    switched = api.call("/api/login/switch", {"agent": connected["agent"], "user": chosen})
    switched_row = row_state(providers(switched)["fakeco"])
    assert switched_row["account"] == chosen, switched_row
    assert any(login["user"] == chosen and login["active"] for login in switched_row["logins"]), switched_row
    assert row_state(providers(api.call("/api/providers?wait=1"))["fakeco"]) == switched_row
    checks["switch-account"] = {"user": chosen, "active": True}

    oauth_method = next(k for k, v in enumerate(stub["methods"]) if v["type"] == "oauth")
    flow = {"provider": stub["pid"], "method": oauth_method, "inputs": {}}
    assert api.call("/api/plugin-signin/prompt", flow)["prompt"]["key"] == "where"
    flow["inputs"]["where"] = "work"
    assert api.call("/api/plugin-signin/prompt", flow)["prompt"]["key"] == "team"
    flow["inputs"]["team"] = "contract-seat"
    assert api.call("/api/plugin-signin/prompt", flow).get("prompt") is None
    status = api.call("/api/plugin-signin", flow)
    assert status["state"] == "waiting" and status["pasteCode"] and status["linkOnly"], status
    assert status["url"] == "https://fake.invalid/auth?where=work", status
    sign_in = "/api/signin/" + quote(status["id"], safe="")
    api.call(sign_in + "/callback", {"url": "good"})
    finished = wait("local plugin code callback", lambda: (state := api.call(sign_in))["state"] == "done" and state)
    assert finished["user"] == "contract-seat@fake", finished
    assert any(login["user"] == finished["user"] for login in
               row_state(providers(api.call("/api/providers?wait=1"))["fakeco"])["logins"])
    checks["oauth-prompts-callback"] = {"user": finished["user"], "transport": "synthetic pasted code"}

    panels = api.call("/api/plugin-panels")
    notes = next(p for p in panels if p["slot"] == "provider" and p["title"] == "Notes")
    assert not notes.get("providers") and notes["reads"] == ["usage:summary"], notes
    html, headers = api.read(notes["url"])
    csp = headers["Content-Security-Policy"]
    assert "sandbox allow-scripts" in csp and "connect-src 'none'" in csp, csp
    # The authenticated web path inlines the classic script and bridge so the
    # frame's opaque origin needs no cookie for their initial navigation.
    assert b'aria-label="Note"' in html and b"magpie.context.provider.id" in html
    assert b"__magpieInlined" in html and b"ResizeObserver" in html and "'sha256-" in csp
    script, _ = api.read(urljoin(notes["url"], "notes.js"))
    assert script == (PANEL / "ui/notes.js").read_bytes()
    bridge, headers = api.read(urljoin(notes["url"], "_magpie/bridge.js"))
    assert b"ResizeObserver" in bridge and b"postMessage" in bridge
    checks["original-panel-resources"] = {"title": notes["title"], "scope": "each saved provider",
        "htmlSha256": hashlib.sha256(html).hexdigest(), "scriptSha256": hashlib.sha256(script).hexdigest(),
        "sandboxCsp": True, "networkBlocked": True, "originalBridge": True}


def check_api(args):
    results = {"mode": "loopback web API", "fixture": "two actual Magpie benchmark plugins and original Notes panel",
               "binarySha256": benchmark.digest_file(args.binary), "checks": {}, "passed": False}
    with tempfile.TemporaryDirectory(prefix="lite-provider-api-") as tmp:
        home = Path(tmp)
        env = environment(home)
        config = Path(env["XDG_CONFIG_HOME"]) / "magpie"
        config.mkdir(parents=True)
        (config / "settings.json").write_text(json.dumps({"lang": "en", "signInLinkOnly": True}))
        api_key = secrets.token_hex(16)
        address, web_addr = benchmark.free_address(), benchmark.free_address()
        env.update(MAGPIE_ADDR=address, MAGPIE_BUN=str(args.bun), MAGPIE_WEB_KEY=api_key, GOMAXPROCS="4")
        server = fixture(env, config)
        process = None
        try:
            with (home / "app.log").open("w+") as log:
                process = subprocess.Popen([str(args.binary), "web", "--addr", web_addr, "--no-open"],
                                           stdout=log, stderr=log, env=env, start_new_session=True)
                benchmark.ready(process, "http://" + address, list(MODELS))
                api = WebAPI(web_addr)
                wait("web sign-in cookie", lambda: api.read("/?k=" + api_key))
                exercise_api(api, results["checks"])
                results["passed"] = True
        except Exception as error:
            results["error"] = f"{type(error).__name__}: {error}"
            (args.out / "app.log").write_text((home / "app.log").read_text().replace(api_key, "[fixture key]"))
            raise
        finally:
            if process is not None:
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGTERM)
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        os.killpg(process.pid, signal.SIGKILL)
                        process.wait()
            server.shutdown()
            server.server_close()
            (args.out / "result.json").write_text(json.dumps(results, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--bun", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    args.binary, args.bun, args.out = args.binary.resolve(), args.bun.resolve(), args.out.resolve()
    args.out.mkdir(parents=True)
    check_api(args)


if __name__ == "__main__":
    main()
