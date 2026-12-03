#!/usr/bin/env python3
"""Exercise native GTK Wayland windows in a private headless Sway session."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time


LITE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(LITE))
import native_check
from benchmark import free_address
from sandbox import environment


def sway(*arguments):
    return json.loads(native_check.command("swaymsg", "-r", *arguments))


def wait_for_compositor(process, runtime):
    deadline = time.monotonic() + 10
    while process.poll() is None and time.monotonic() < deadline:
        ipc = [path for path in runtime.glob("sway-ipc.*.sock") if path.is_socket()]
        displays = [path for path in runtime.glob("wayland-*") if path.is_socket()]
        if len(ipc) == len(displays) == 1:
            os.environ.update(SWAYSOCK=str(ipc[0]), WAYLAND_DISPLAY=displays[0].name)
            outputs = sway("-t", "get_outputs")
            if any(output["active"] and output["name"].startswith("HEADLESS-") for output in outputs):
                return {"version": sway("-t", "get_version"), "outputs": outputs}
        time.sleep(.1)
    raise RuntimeError(f"headless Sway did not become ready (exit={process.poll()})")


class WaylandCheck(native_check.Check):
    def __init__(self, args, home):
        import pyatspi
        from gi.repository import GLib

        self.ax, self.args, self.out = pyatspi, args, args.out
        self.context = GLib.MainContext.default()
        self.env = environment(home)
        for key in ("WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS"):
            self.env[key] = os.environ[key]
        self.address = free_address()
        self.env.update(GDK_BACKEND="wayland", XDG_SESSION_TYPE="wayland", XDG_CURRENT_DESKTOP="sway",
                        GSETTINGS_BACKEND="memory", MAGPIE_ADDR=self.address, MAGPIE_BUN=str(args.bun),
                        HTTP_PROXY="http://127.0.0.1:1", HTTPS_PROXY="http://127.0.0.1:1",
                        ALL_PROXY="http://127.0.0.1:1", NO_PROXY="127.0.0.1,localhost")
        self.config = Path(self.env["XDG_CONFIG_HOME"]) / "magpie"
        self.config.mkdir(parents=True)
        (self.config / "settings.json").write_text(json.dumps({
            "lang": "en", "theme": "light", "lightweight": False,
        }), encoding="utf-8")
        self.app = None
        self.sampler = None
        self.known = {}
        self.checks = []

    def views(self):
        pending = [sway("-t", "get_tree")]
        visible = []
        while pending:
            node = pending.pop()
            pending.extend(node["nodes"])
            pending.extend(node["floating_nodes"])
            if node.get("pid") == self.app.pid:
                if node.get("shell") != "xdg_shell":
                    raise RuntimeError("Sway reported a non-Wayland application view")
                if node["visible"]:
                    visible.append({"id": node["id"], "title": node["name"], "shell": node["shell"]})
        return visible

    def windows(self, title):
        return [view["id"] for view in self.views() if view["title"] == title]

    def checkpoint(self, name):
        self.gateway()
        self.checks.append({"name": name, "views": self.views()})
        print(f"PASS: {name}", flush=True)

    def focus(self, xid):
        native_check.command("swaymsg", f"[con_id={xid}] focus")

    def run(self):
        panel_text, custom, name, *_ = native_check.WORDS["en"]
        with (self.out / "app.log").open("w", encoding="utf-8") as log:
            self.app = subprocess.Popen([str(self.args.binary), "app", "providers"], env=self.env,
                                        stdout=log, stderr=log)
            self.wait("gateway", self.gateway)
            self.wait("native tray registration", self.tray_sender)
            control = self.wait("Providers controls", lambda: self.named(custom, self.ax.ROLE_PUSH_BUTTON))
            main, = self.wait("native Wayland main window", lambda: self.windows("magpie"))
            self.focus(main)
            if not control.queryAction().doAction(0):
                raise RuntimeError("could not open the provider editor")
            entry = self.wait("name entry", lambda: self.named(name, self.ax.ROLE_ENTRY))
            if not entry.queryComponent().grabFocus():
                raise RuntimeError("could not focus the draft field")
            draft = "Lite Wayland draft before panel"

            def draft_state():
                field = self.named(name, self.ax.ROLE_ENTRY)
                if field is None:
                    return {"visible": False}
                return {
                    "visible": True,
                    "focused": field.getState().contains(self.ax.STATE_FOCUSED),
                    "text": field.queryText().getText(0, -1),
                }

            try:
                self.wait("AX focus on the Wayland draft field", lambda: draft_state().get("focused"), timeout=5)
                with (self.out / "wtype.log").open("w", encoding="utf-8") as events:
                    subprocess.run(["wtype", "-d", "35", "-s", "150", draft, "-s", "150"],
                                   env={**os.environ, "WAYLAND_DEBUG": "client"},
                                   stdout=events, stderr=events, check=True, timeout=10)
                self.wait("typed Wayland draft", lambda: draft_state().get("text") == draft)
            except Exception:
                try:
                    (self.out / "draft-input.json").write_text(json.dumps(draft_state()) + "\n", encoding="utf-8")
                except Exception as diagnostic_error:
                    print(f"Could not read the AX draft field: {diagnostic_error}", file=sys.stderr)
                raise
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                if self.windows("magpie panel"):
                    raise RuntimeError("the panel became visible before activation")
                time.sleep(.1)
            self.checkpoint("main-only-with-draft")

            self.activate()
            panels = self.wait("native panel after tray activation", lambda: self.windows("magpie panel"))
            if len(panels) != 1:
                raise RuntimeError("more than one Wayland panel appeared")
            self.wait("Wayland panel content", lambda: self.has_text(panel_text))
            self.checkpoint("tray-opened-panel")
            self.activate()
            self.wait("Wayland panel hidden after tray activation", lambda: not self.windows("magpie panel"))
            self.checkpoint("panel-hidden")

            self.second("panel")
            self.wait("CLI reopened native panel", lambda: self.windows("magpie panel"))
            self.wait("reopened Wayland panel content", lambda: self.has_text(panel_text))
            self.checkpoint("cli-reopened-panel")
            self.activate()
            self.wait("tray hid the native panel", lambda: not self.windows("magpie panel"))
            if self.windows("magpie") != [main]:
                raise RuntimeError("the main window changed during panel toggling")
            self.wait("Wayland draft retained", lambda: draft_state().get("text") == draft)
            self.checkpoint("retained-wayland-draft")


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--bun", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.binary, args.bun, args.out = args.binary.resolve(), args.bun.resolve(), args.out.resolve()
    args.out.mkdir(parents=True)
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    if not os.environ.get("DBUS_SESSION_BUS_ADDRESS") or os.environ.get("DISPLAY"):
        raise RuntimeError("the check requires its own Wayland session and D-Bus without an X display")

    with args.binary.open("rb") as binary:
        digest = hashlib.file_digest(binary, "sha256").hexdigest()
    report = {"binary_sha256": digest, "passed": False}
    helpers = []
    check = None
    with tempfile.TemporaryDirectory(prefix="magpie-wayland-") as temp:
        home = Path(temp)
        config = home / "sway.conf"
        config.write_text('xwayland disable\n'
                          'for_window [title="^magpie( panel)?$"] floating enable\n', encoding="utf-8")
        try:
            with (args.out / "sway.log").open("w", encoding="utf-8") as sway_log, \
                    (args.out / "watcher.jsonl").open("w", encoding="utf-8") as watcher:
                compositor = subprocess.Popen(["sway", "--config", str(config)], stdout=sway_log, stderr=sway_log,
                    env={**os.environ, "WLR_BACKENDS": "headless", "WLR_RENDERER": "pixman",
                         "WLR_HEADLESS_OUTPUTS": "1", "WLR_LIBINPUT_NO_DEVICES": "1"})
                helpers.append(compositor)
                report["compositor"] = wait_for_compositor(compositor, runtime)
                helpers.append(subprocess.Popen([sys.executable, str(LITE / "native_fixture.py")], stdout=watcher))
                native_check.command("gdbus", "wait", "--session", "--timeout", "10", "org.kde.StatusNotifierWatcher")
                check = WaylandCheck(args, home / "app")
                report["checks"] = check.checks
                check.run()
                report["passed"] = True
        except Exception as error:
            report["error"] = f"{type(error).__name__}: {error}"
            if os.environ.get("SWAYSOCK"):
                try:
                    tree = sway("-t", "get_tree")
                    (args.out / "failure-tree.json").write_text(json.dumps(tree, indent=2) + "\n", encoding="utf-8")
                except Exception as diagnostic_error:
                    report["diagnostic_error"] = str(diagnostic_error)
            raise
        finally:
            try:
                if check is not None:
                    check.close()
            except Exception as cleanup_error:
                report.update(passed=False, cleanup_error=str(cleanup_error))
                raise
            finally:
                for helper in reversed(helpers):
                    stop(helper)
                (args.out / "result.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
