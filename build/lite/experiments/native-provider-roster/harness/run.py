"""Run the Tk API probe against original Magpie and isolated fixture plugins."""

import argparse
import importlib.util
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import tempfile
from urllib.parse import quote, urlsplit

HERE = Path(__file__).resolve().parent
CONTRACT = HERE.parent / "lite-native-provider-contract"
DEFAULT_DISPLAY_PROBE = HERE.parent / "display"
sys.path.insert(0, str(CONTRACT))
sys.path.insert(0, str(Path(os.environ["MAGPIE_LITE_REPO"]) / "build/lite"))
from provider_contract import MODELS, PROVIDER_IDS, WebAPI, benchmark, environment, fixture, providers, row_state, wait
from providers_api import editor_url


def load_display_probe(directory):
    spec = importlib.util.spec_from_file_location("private_display_probe", directory / "measure.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def active_choice(row):
    active = row.get("account")
    return next(login["user"] for login in row["logins"]
                if login["on"] and not login["lapsed"] and login["user"] != active)


def run_window(args, probe, home, web_addr, key, initial, verifier, checks, on_roster=None):
    trace = args.out / "tk-events.jsonl"
    auth = home / "Xauthority"
    probe.private_authority(auth)
    ui_env = environment(home / "ui")
    ui_env.update(XAUTHORITY=str(auth), GSETTINGS_BACKEND="memory")
    for setting in ("DISPLAY", "WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS"):
        ui_env.pop(setting, None)
    app = display = inputs = None
    with (args.out / "xvfb.log").open("w") as display_log, (args.out / "tk.log").open("w") as app_log:
        try:
            display, name = probe.start_display(args.xvfb, ui_env, display_log)
            ui_env["DISPLAY"] = name
            executable = getattr(args, "ui_executable", None)
            command = [str(executable)] if executable else [sys.executable, "-B", str(HERE / "providers_api.py")]
            app = subprocess.Popen([*command, "--trace", str(trace)],
                                   env=ui_env, stdin=subprocess.PIPE, text=True, stdout=app_log, stderr=app_log)
            with app.stdin:
                json.dump({"address": web_addr, "key": key}, app.stdin)
            ready = probe.wait_trace(app, trace, "ready", lambda event: event["visible"])
            if set(ready["rows"]) != set(initial) or ready["selected"] != "fakeco":
                raise RuntimeError("the native grid differs from the original Providers API")
            before = row_state(initial["fakeco"])
            expected_cell = [before["name"], str(len(before["logins"])), str(len(before["models"]))]
            if ready["active"] != before["account"] or list(map(str, ready["fixture_row"])) != expected_cell:
                raise RuntimeError("the native FakeCo row differs from Magpie")
            target = active_choice(before)
            checks["provider_grid"] = {"count": len(initial), "provider_ids": ready["rows"],
                                       "selected": ready["selected"], "active_before": ready["active"],
                                       "fixture_providers": list(PROVIDER_IDS)}
            if getattr(args, "ui_budget", False):
                ui_born, display_born = probe.identity(app.pid)[2], probe.identity(display.pid)[2]
                checks["ui_budget"] = {"idle": probe.capture(app.pid, ui_born, display.pid, display_born)}
            if on_roster is not None:
                on_roster(app)

            inputs = probe.XInput(name, str(auth))
            inputs.x11.XSetInputFocus(inputs.display, ready["xid"], 2, 0)
            inputs.click(ready["accounts"])
            probe.wait_trace(app, trace, "account_choices_visible")
            offset = ready["users"].index(target) - ready["users"].index(ready["active"])
            for _ in range(abs(offset)):
                inputs.key("Down" if offset > 0 else "Up")
            inputs.key("Return")
            inputs.x11.XSync(inputs.display, 0)
            probe.wait_trace(app, trace, "account_selected", lambda event: event["user"] == target)
            inputs.click(ready["switch"])
            switched = probe.wait_trace(app, trace, "switched", lambda event: event["user"] == target)

            current = row_state(providers(verifier.call("/api/providers?wait=1"))["fakeco"])
            if current["account"] != target or current["account"] == before["account"]:
                raise RuntimeError("an independent read did not confirm the switch")
            if not any(login["user"] == target and login["active"] for login in current["logins"]):
                raise RuntimeError("the chosen login was not marked active")
            if (switched["provider"] != "fakeco" or switched["agent"] != before["agent"]
                    or switched["active_label"] != target):
                raise RuntimeError("the original API changed the wrong fixture provider")
            checks["switch"] = {"provider": switched["provider"], "previous": before["account"],
                                "selected": target, "readback": current["account"]}
            if getattr(args, "ui_budget", False):
                checks["ui_budget"]["after_switch"] = probe.capture(app.pid, ui_born, display.pid, display_born)

            uri = editor_url(verifier.origin, "fakeco")
            if ready["uri"] != uri:
                raise RuntimeError("the original editor link did not preserve the provider")
            path = urlsplit(uri)
            page, _ = verifier.read(path.path + "?" + path.query)
            if b'id="view-providers"' not in page:
                raise RuntimeError("the original editor URI did not serve the Magpie interface")
            checks["original_editor"] = {"uri": uri, "original_html_reached": True}
            if args.screenshot:
                from PIL import ImageGrab

                left, top, width, height = ready["bounds"]
                ImageGrab.grab(bbox=(left, top, left + width, top + height), xdisplay=name).save(args.out / "providers.png")
        finally:
            if inputs:
                inputs.close()
            probe.stop(app)
            probe.stop(display)
            auth.unlink()


def stop_magpie(process):
    if process is not None and process.poll() is None:
        os.killpg(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()


def run(args):
    probe = load_display_probe(args.probe_dir)
    result = {"passed": False, "binary_sha256": benchmark.digest_file(args.binary), "checks": {}}
    args.out.mkdir()
    with tempfile.TemporaryDirectory(prefix="native-provider-api-", dir=args.out) as temp:
        home = Path(temp)
        env = environment(home)
        config = Path(env["XDG_CONFIG_HOME"]) / "magpie"
        config.mkdir(parents=True)
        (config / "settings.json").write_text(json.dumps({"lang": "en", "signInLinkOnly": True}))
        key = secrets.token_hex(16)
        addr, web_addr = benchmark.free_address(), benchmark.free_address()
        while web_addr == addr:
            web_addr = benchmark.free_address()
        env.update(MAGPIE_ADDR=addr, MAGPIE_BUN=str(args.bun), MAGPIE_WEB_KEY=key, GOMAXPROCS="4")
        vendor = fixture(env, config)
        process = None
        log_path = home / "app.log"
        try:
            with log_path.open("w+") as log:
                process = subprocess.Popen([str(args.binary), "web", "--addr", web_addr, "--no-open"],
                                           stdout=log, stderr=log, env=env, start_new_session=True)
                benchmark.ready(process, "http://" + addr, list(MODELS))
                api = WebAPI(web_addr)
                wait("fixture web sign-in cookie", lambda: api.read("/?k=" + quote(key, safe="")))
                initial = providers(api.call("/api/providers?wait=1"))
                for provider_id, expected_model in zip(PROVIDER_IDS, MODELS):
                    row = row_state(initial[provider_id])
                    if not row["ready"] or {"id": expected_model, "on": True} not in row["models"]:
                        raise RuntimeError(f"fixture provider did not load: {provider_id}")
                run_window(args, probe, home, web_addr, key, initial, api, result["checks"])
                result["passed"] = True
        except Exception as error:
            result["error"] = f"{type(error).__name__}: {error}".replace(key, "[fixture key]")
            print(result["error"], file=sys.stderr)
        finally:
            stop_magpie(process)
            vendor.shutdown()
            vendor.server_close()
            if log_path.exists():
                (args.out / "app.log").write_text(log_path.read_text().replace(key, "[fixture key]"))
            (args.out / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    return 0 if result["passed"] else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--bun", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--probe-dir", type=Path, default=DEFAULT_DISPLAY_PROBE)
    parser.add_argument("--ui-executable", type=Path)
    parser.add_argument("--ui-budget", action="store_true")
    parser.add_argument("--xvfb", type=Path, required=True)
    parser.add_argument("--screenshot", action="store_true")
    args = parser.parse_args()
    args.binary, args.bun, args.out, args.probe_dir = (
        args.binary.resolve(), args.bun.resolve(), args.out.resolve(), args.probe_dir.resolve())
    if args.ui_executable:
        args.ui_executable = args.ui_executable.resolve(strict=True)
    args.xvfb = args.xvfb.resolve(strict=True)
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
