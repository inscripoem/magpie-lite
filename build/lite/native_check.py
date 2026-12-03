#!/usr/bin/env python3
"""Check real Linux GTK/WebKit windows inside a fresh Xvfb and D-Bus session.

Requires Debian's python3-pyatspi/python3-dbus, Openbox, xdotool, Xvfb and
GTK/WebKit runtime libraries. AX content-ready times include accessibility
instrumentation; they are not pure first-paint or performance benchmarks.
"""
import argparse
from collections import deque
import hashlib
import json
import os
from pathlib import Path
import platform
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request

from benchmark import Sampler, free_address, process_stat, snapshot
from native_fixture import screenshot
from sandbox import environment

WORDS = {
    "en": ("No agents found", "Custom provider", "Name", "Cancel", "Discard"),
    "zh": ("没有找到 Agent", "自定义供应商", "名称", "取消", "放弃"),
    "zh-TW": ("沒有找到 Agent", "自定義供應商", "名稱", "取消", "放棄"),
    "ja": ("エージェントが見つかりません", "カスタムプロバイダ", "名前", "キャンセル", "破棄"),
    "de": ("Keine Agenten gefunden", "Benutzerdefinierter Anbieter", "Name", "Abbrechen", "Verwerfen"),
}
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def has_role(node, role):
    # AT-SPI role names can change between library versions (for example
    # "push button" versus "button"). The enum is the API contract.
    return node.getRole() == role


def command(*args, no_match=False):
    result = subprocess.run(args, text=True, encoding="utf-8", capture_output=True, timeout=20)
    # xdotool uses 1 for an empty search, and also for real X errors.
    if no_match and result.returncode == 1 and not result.stdout and not result.stderr:
        return ""
    if result.returncode:
        raise RuntimeError(f"{args[0]} failed: {result.stderr or result.stdout}")
    return result.stdout


def walk(root, *, defunct_flag=None):
    pending, count = deque([root]), 0
    while pending:
        node = pending.popleft()
        count += 1
        if count > 10000:
            raise RuntimeError("accessibility tree did not end")
        if defunct_flag is not None and node.getState().contains(defunct_flag):
            continue
        yield node
        # A hidden GTK filler can contain a showing WebKit document.
        pending.extend(list(node))


class Check:
    def __init__(self, args, out, home):
        import pyatspi
        from gi.repository import GLib
        self.ax, self.args, self.out = pyatspi, args, out
        self.context = GLib.MainContext.default()
        self.env = environment(home)
        for name in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS"):
            self.env[name] = os.environ[name]
        self.address = free_address()
        self.env.update(MAGPIE_ADDR=self.address, MAGPIE_BUN=str(args.bun),
            GSETTINGS_BACKEND="memory", GOMAXPROCS="4", HTTP_PROXY="http://127.0.0.1:1",
            HTTPS_PROXY="http://127.0.0.1:1", ALL_PROXY="http://127.0.0.1:1",
            NO_PROXY="127.0.0.1,localhost")
        self.config = Path(self.env["XDG_CONFIG_HOME"]) / "magpie"
        self.config.mkdir(parents=True)
        (self.config / "settings.json").write_text(json.dumps({
            "lang": args.lang, "theme": "light", "lightweight": False}), encoding="utf-8")
        self.app = None
        self.sampler = None
        self.known = {}
        self.checks = []
        self.times = {}

    def wait(self, description, condition, timeout=20):
        deadline, last_error = time.monotonic() + timeout, None
        while time.monotonic() < deadline:
            if self.app is not None and self.app.poll() is not None:
                raise RuntimeError(f"app exited during {description}: {self.app.returncode}")
            # libatspi invalidates cached children when GLib delivers the
            # document/window events. A polling client must dispatch them.
            for _ in range(1000):
                if not self.context.pending():
                    break
                self.context.iteration(False)
            try:
                value = condition()
                if value:
                    return value
            except Exception as error:
                last_error = error
            time.sleep(.05)
        raise RuntimeError(f"timed out: {description}; last read: {last_error}")

    def nodes(self):
        desktop = self.ax.Registry.getDesktop(0)
        apps = [n for n in desktop if n.get_process_id() == self.app.pid]
        for app in apps:
            yield from walk(app, defunct_flag=self.ax.STATE_DEFUNCT)

    def named(self, name, role=None):
        for node in self.nodes():
            if (node.name == name and (role is None or has_role(node, role))
                    and node.getState().contains(self.ax.STATE_SHOWING)):
                return node
        return None

    def has_text(self, wanted):
        for node in self.nodes():
            if not node.getState().contains(self.ax.STATE_SHOWING):
                continue
            if node.name == wanted:
                return True
            try:
                text = node.queryText()
            except NotImplementedError:
                continue
            if wanted in text.getText(0, -1):
                return True
        return False

    def windows(self, title, visible=True):
        opts = ["--onlyvisible"] if visible else []
        output = command("xdotool", "search", "--all", *opts, "--pid", str(self.app.pid),
                         "--name", "^" + title + "$", no_match=True)
        result = []
        for xid in output.split():
            geometry = dict(line.split("=", 1) for line in
                command("xdotool", "getwindowgeometry", "--shell", xid).splitlines())
            if int(geometry["WIDTH"]) > 200 and int(geometry["HEIGHT"]) > 200:
                result.append(int(xid))
        return result

    def gateway(self):
        with OPENER.open("http://" + self.address + "/v1/models", timeout=1) as response:
            data = json.load(response)
        return isinstance(data.get("data"), list)

    def checkpoint(self, name):
        self.gateway()
        processes = snapshot(self.app.pid)
        if not processes:
            raise RuntimeError("no live native process measurement")
        self.known.update({p["pid"]: p["born"] for p in processes})
        screenshot(self.out / (name + ".png"))
        self.checks.append({"name": name, "processes": processes})
        print("PASS:", name, flush=True)

    def second(self, *args):
        subprocess.run([str(self.args.binary), *args], env=self.env, check=True,
                       capture_output=True, timeout=20)

    def key(self, xid, keys):
        command("xdotool", "windowactivate", "--sync", str(xid))
        command("xdotool", "key", "--clearmodifiers", keys)

    def run(self):
        panel_text, custom, name, cancel, discard = WORDS[self.args.lang]
        with (self.out / "app.log").open("w", encoding="utf-8") as log:
            self.app = subprocess.Popen([str(self.args.binary), "tray"], env=self.env,
                                        stdout=log, stderr=log)
            self.sampler = Sampler(self.app.pid)
            self.wait("gateway", self.gateway)
            # Catch an ApplicationStarted panic after the gateway is ready.
            self.wait("native tray registration", self.tray_sender)
            until = time.monotonic() + 1
            while time.monotonic() < until:
                if self.app.poll() is not None:
                    raise RuntimeError("native app died after gateway readiness")
                time.sleep(.05)
            self.checkpoint("tray-ready")

            started = time.monotonic()
            self.activate()
            self.wait("first panel content", lambda: self.has_text(panel_text))
            self.times["first_panel_ax_content_ms"] = (time.monotonic() - started) * 1000
            panel = self.wait("one panel", lambda: self.windows("magpie panel"))
            if len(panel) != 1:
                raise RuntimeError("more than one panel was created")
            self.checkpoint("first-panel")
            for mode in ("Escape", "alt+F4"):
                self.key(panel[0], mode)
                self.wait("hidden panel", lambda: not self.windows("magpie panel"))
                self.activate()
                self.wait("panel content after " + mode, lambda: self.has_text(panel_text))
                if self.windows("magpie panel") != panel:
                    raise RuntimeError("closing the panel destroyed it with lightweight off")
                self.checkpoint("panel-after-" + mode.replace("+", "-"))

            if self.args.expect_main_on_first_open:
                # A hidden GTK window can load its page without an XID.
                # Count the actual WebKit content processes with only the
                # panel used, while the gateway is still serving.
                self.checkpoint("panel-only")
                renderers = [p for p in self.checks[-1]["processes"]
                             if p["name"].startswith("WebKitWebProces")]
                if len(renderers) != 1:
                    raise RuntimeError(f"expected one panel renderer before opening main, found {len(renderers)}")

            started = time.monotonic()
            self.second("app", "providers")
            self.wait("Providers controls", lambda: self.named(custom, self.ax.ROLE_PUSH_BUTTON))
            self.times["first_main_ax_content_ms"] = (time.monotonic() - started) * 1000
            main = self.wait("one main window", lambda: self.windows("magpie"))
            if len(main) != 1:
                raise RuntimeError("more than one main window was created")
            self.checkpoint("providers")
            if not self.named(custom, self.ax.ROLE_PUSH_BUTTON).queryAction().doAction(0):
                raise RuntimeError("could not open the actual provider editor")
            entry = self.wait("name entry", lambda: self.named(name, self.ax.ROLE_ENTRY))
            draft = "Lite unsaved draft"
            if not entry.queryComponent().grabFocus():
                raise RuntimeError("could not focus the synthetic draft field")
            command("xdotool", "key", "--clearmodifiers", "ctrl+a")
            command("xdotool", "type", "--clearmodifiers", "--delay", "0", draft)
            self.wait("typed draft", lambda: self.named(name, self.ax.ROLE_ENTRY).queryText().getText(0, -1) == draft)
            self.checkpoint("unsaved-draft")
            self.key(main[0], "alt+F4")
            self.wait("hidden main", lambda: not self.windows("magpie"))
            until = time.monotonic() + self.args.hidden_seconds
            while time.monotonic() < until:
                self.gateway()
                if self.app.poll() is not None:
                    raise RuntimeError("app stopped while its draft was hidden")
                time.sleep(min(.2, max(0, until - time.monotonic())))
            self.second("app")  # no requested URL: preserve the existing editor
            self.wait("retained draft", lambda: self.named(name, self.ax.ROLE_ENTRY).queryText().getText(0, -1) == draft)
            if self.windows("magpie") != main:
                raise RuntimeError("main was destroyed with lightweight off")
            self.checkpoint("retained-draft")

            if self.args.exercise_lightweight:
                # Use the actual editor's Cancel and its Discard dialog;
                # do not navigate around the unsaved-input protection.
                buttons = [n for n in self.nodes() if n.name == cancel
                    and has_role(n, self.ax.ROLE_PUSH_BUTTON)
                    and n.getState().contains(self.ax.STATE_SHOWING)]
                editor_cancel = max(buttons, key=lambda n:
                    n.queryComponent().getExtents(self.ax.DESKTOP_COORDS).y)
                if not editor_cancel.queryAction().doAction(0):
                    raise RuntimeError("could not cancel the synthetic provider editor")
                leave = self.wait("unsaved discard confirmation", lambda:
                    self.named(discard, self.ax.ROLE_PUSH_BUTTON))
                self.checkpoint("unsaved-discard-prompt")
                if not leave.queryAction().doAction(0):
                    raise RuntimeError("could not confirm discarding the synthetic draft")
                self.wait("Providers again", lambda: self.named(custom, self.ax.ROLE_PUSH_BUTTON))
                self.second("settings", "set", "lightweight", "true")
                self.key(main[0], "alt+F4")
                self.wait("hidden main for lightweight", lambda: not self.windows("magpie"))
                self.wait("both hidden windows destroyed", lambda:
                    not self.windows("magpie", False) and not self.windows("magpie panel", False), timeout=80)
                self.checkpoint("lightweight-destroyed")
                self.activate()
                self.wait("rebuilt panel content", lambda: self.has_text(panel_text))
                if self.windows("magpie panel") == panel:
                    raise RuntimeError("panel was never destroyed")
                self.checkpoint("lightweight-panel-rebuilt")
                self.second("app", "providers")
                self.wait("rebuilt main content", lambda: self.named(custom, self.ax.ROLE_PUSH_BUTTON))
                if self.windows("magpie") == main:
                    raise RuntimeError("main was never destroyed")
                self.checkpoint("lightweight-main-rebuilt")
            settings = json.loads((self.config / "settings.json").read_text(encoding="utf-8"))
            if settings["lightweight"] is not self.args.exercise_lightweight:
                raise RuntimeError("the selected lightweight preference was not kept")

    def tray_sender(self):
        import dbus
        for line in (self.out / "watcher.jsonl").read_text(encoding="utf-8").splitlines():
            event = json.loads(line)
            if event["event"] == "item":
                bus = dbus.SessionBus()
                pid = bus.get_object("org.freedesktop.DBus", "/org/freedesktop/DBus").GetConnectionUnixProcessID(
                    event["sender"], dbus_interface="org.freedesktop.DBus")
                if int(pid) == self.app.pid:
                    return event["sender"]
        return None

    def activate(self):
        command("gdbus", "call", "--session", "--dest", self.tray_sender(),
                "--object-path", "/StatusNotifierItem", "--method",
                "org.kde.StatusNotifierItem.Activate", "640", "20")

    def diagnose(self):
        records = []
        for app in self.ax.Registry.getDesktop(0):
            pid = app.get_process_id()
            for node in walk(app, defunct_flag=self.ax.STATE_DEFUNCT):
                if node.getState().contains(self.ax.STATE_SHOWING):
                    records.append({"pid": pid, "name": node.name,
                        "role": int(node.getRole()), "role_name": node.getRoleName()})
                if len(records) >= 500:
                    break
            if len(records) >= 500:
                break
        data = {"windows": command("xwininfo", "-root", "-tree"), "showing_accessibles": records}
        (self.out / "failure-state.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print("NATIVE FAILURE STATE:", json.dumps(data, ensure_ascii=False), flush=True)

    def close(self):
        errors = []
        if self.sampler is not None:
            self.sampler.finish()
            self.known.update(self.sampler.known)
        if self.app is not None:
            if self.app.poll() is None:
                self.app.terminate()
                try:
                    self.app.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    self.app.kill()
                    self.app.wait()
                    errors.append("the native fixture did not stop within 10 seconds")
            for pid, born in self.known.items():
                try:
                    state, current, _, _ = process_stat(pid)
                    if state != "Z" and current == born:
                        os.kill(pid, signal.SIGKILL)
                except (FileNotFoundError, ProcessLookupError):
                    pass
        if self.sampler is not None and self.sampler.failure is not None:
            raise RuntimeError("native child-process sampling failed") from self.sampler.failure
        if errors:
            raise RuntimeError("; ".join(errors))


def inside(args):
    if os.environ.get("LITE_NATIVE_SESSION_CHILD") != "1":
        raise RuntimeError("native checks require their own Xvfb and D-Bus session")
    helpers = []
    with tempfile.TemporaryDirectory(prefix="magpie-native-homes-") as temp:
        home = Path(temp)
        check = Check(args, args.out, home / "app")
        with args.binary.open("rb") as binary:
            digest = hashlib.file_digest(binary, "sha256").hexdigest()
        result = {"binary": str(args.binary), "sha256": digest,
            "platform": platform.platform(), "python": platform.python_version(),
            "tool_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "helper_sha256": hashlib.sha256(Path(__file__).with_name("native_fixture.py").read_bytes()).hexdigest(),
            "lang": args.lang, "hidden_seconds": args.hidden_seconds,
            "exercise_lightweight": args.exercise_lightweight,
            "expect_main_on_first_open": args.expect_main_on_first_open,
            "fixture": "empty synthetic profile; no real provider or plugin workload",
            "timing_scope": "native AX content-ready with accessibility and process tracking; not pure first paint",
            "checks": check.checks, "times": check.times, "passed": False}
        try:
            with (args.out / "wm.log").open("w") as wm, (args.out / "watcher.jsonl").open("w") as watcher:
                helpers.append(subprocess.Popen(["openbox", "--sm-disable"], stdout=wm, stderr=wm))
                helpers.append(subprocess.Popen([sys.executable, str(Path(__file__).with_name("native_fixture.py"))], stdout=watcher))
                command("gdbus", "wait", "--session", "--timeout", "10", "org.kde.StatusNotifierWatcher")
                check.run()
                result["passed"] = True
        except Exception as error:
            result["error"] = f"{type(error).__name__}: {error}"
            screenshot(args.out / "failure.png")
            try:
                check.diagnose()
            except Exception as diagnostic_error:
                result["diagnostic_error"] = f"{type(diagnostic_error).__name__}: {diagnostic_error}"
            raise
        finally:
            cleanup_error = None
            try:
                check.close()
            except Exception as error:
                result["passed"] = False
                result["cleanup_error"] = f"{type(error).__name__}: {error}"
                cleanup_error = error
            for process in helpers:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            (args.out / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
            if cleanup_error is not None:
                raise cleanup_error


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--bun", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--lang", choices=WORDS, default="en")
    parser.add_argument("--hidden-seconds", type=float, default=0)
    parser.add_argument("--exercise-lightweight", action="store_true")
    parser.add_argument("--expect-main-on-first-open", action="store_true",
                        help="require the Linux tray to avoid creating a main window until it is requested")
    parser.add_argument("--inside-session", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if sys.platform != "linux" or args.hidden_seconds < 0:
        parser.error("Linux is required; hidden-seconds must be non-negative")
    args.binary, args.bun, args.out = args.binary.resolve(), args.bun.resolve(), args.out.resolve()
    if args.inside_session:
        inside(args)
        return 0
    if args.out.exists() and any(args.out.iterdir()):
        parser.error("output folder must be empty so an old pass cannot survive a failed run")
    args.out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="magpie-native-desktop-") as temp:
        env = environment(Path(temp))
        env.update(LITE_NATIVE_SESSION_CHILD="1", LANG="C.UTF-8", LC_ALL="C.UTF-8")
        process = subprocess.Popen(["dbus-run-session", "--", "xvfb-run", "-a", "-s",
            "-screen 0 1280x1024x24", sys.executable, str(Path(__file__).resolve()),
            *sys.argv[1:], "--inside-session"], env=env, start_new_session=True)
        error = None
        try:
            code = process.wait(timeout=300 + args.hidden_seconds + (90 if args.exercise_lightweight else 0))
        except subprocess.TimeoutExpired:
            error = "private desktop timed out; accessibility calls may have stopped responding"
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
            code = 124
        report = args.out / "result.json"
        result = json.loads(report.read_text(encoding="utf-8")) if report.exists() else {
            "passed": False, "error": "private desktop ended without a result"}
        result["session_exit_code"] = code
        if code or error:
            result["passed"] = False
        if error:
            result["session_error"] = error
        report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        return code or (0 if result["passed"] else 1)


if __name__ == "__main__":
    sys.exit(main())
