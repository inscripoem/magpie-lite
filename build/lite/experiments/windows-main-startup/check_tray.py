#!/usr/bin/env python3
"""Exercise real Windows tray launches, HWND input and their WebView2 pages."""
import argparse
import ctypes as C
from ctypes import wintypes as W
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.request import ProxyHandler, build_opener


HERE = Path(__file__).resolve().parent
DRAFT = "Windows Lite unsaved test draft"
WM_TRAY = 0x0401  # Wails v3.0.0-beta.24 shell notification callback
WM_CLOSE, WM_SYSCOMMAND = 0x10, 0x112
WM_LBUTTONUP, WM_LBUTTONDBLCLK = 0x0202, 0x0203
SC_RESTORE = 0xF120
HTTP = build_opener(ProxyHandler({}))


class IconID(C.Structure):
    _fields_ = [("size", W.DWORD), ("window", W.HWND), ("uid", W.UINT), ("guid", C.c_byte * 16)]


class Desktop:
    def __init__(self, bind):
        ui = C.WinDLL("user32", use_last_error=True)
        shell = C.WinDLL("shell32", use_last_error=True)
        self.callback = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
        self.enum = bind(ui, "EnumWindows", W.BOOL, self.callback, W.LPARAM)
        self.pid = bind(ui, "GetWindowThreadProcessId", W.DWORD, W.HWND, C.POINTER(W.DWORD))
        self.title = bind(ui, "GetWindowTextW", C.c_int, W.HWND, W.LPWSTR, C.c_int)
        self.exstyle = bind(ui, "GetWindowLongPtrW", W.LPARAM, W.HWND, C.c_int)
        self.visible = bind(ui, "IsWindowVisible", W.BOOL, W.HWND)
        self.iconic = bind(ui, "IsIconic", W.BOOL, W.HWND)
        self.zoomed = bind(ui, "IsZoomed", W.BOOL, W.HWND)
        self.rect = bind(ui, "GetWindowRect", W.BOOL, W.HWND, C.POINTER(W.RECT))
        self.find_child = bind(ui, "FindWindowExW", W.HWND, W.HWND, W.HWND, W.LPCWSTR, W.LPCWSTR)
        self.post = bind(ui, "PostMessageW", W.BOOL, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
        self.icon_rect = bind(shell, "Shell_NotifyIconGetRect", C.c_long, C.POINTER(IconID), C.POINTER(W.RECT))

    def owner(self, hwnd):
        pid = W.DWORD()
        self.pid(hwnd, C.byref(pid))
        return pid.value

    def windows(self, pid):
        rows = {"main": [], "panel": []}

        @self.callback
        def collect(hwnd, _):
            if self.owner(hwnd) != pid:
                return True
            title = C.create_unicode_buffer(160)
            self.title(hwnd, title, len(title))
            if not title.value.casefold().startswith("magpie"):
                return True
            ex = self.exstyle(hwnd, -20)
            name = "panel" if ex & 0x80 else "main" if ex & 0x40000 else None
            bounds = W.RECT()
            if name and self.rect(hwnd, C.byref(bounds)):
                rows[name].append({"hwnd": hwnd, "visible": bool(self.visible(hwnd)), "minimised": bool(self.iconic(hwnd)),
                                   "maximised": bool(self.zoomed(hwnd)),
                                   "bounds": [bounds.left, bounds.top, bounds.right, bounds.bottom]})
            return True

        self.enum(collect, 0)
        return rows

    def tray(self, pid):
        hwnd = None
        while hwnd := self.find_child(W.HWND(-3), hwnd, None, None):  # HWND_MESSAGE
            if self.owner(hwnd) != pid:
                continue
            icon = IconID(C.sizeof(IconID), hwnd, 1)
            rect = W.RECT()
            if self.icon_rect(C.byref(icon), C.byref(rect)) == 0:
                return hwnd
        return None

    def message(self, hwnd, msg, wp=0, lp=0):
        if not self.post(hwnd, msg, wp, lp):
            raise C.WinError(C.get_last_error())

    def click(self, tray, *, double=False):
        self.message(tray, WM_TRAY, 0, (1 << 16) | WM_LBUTTONUP)
        if double:
            self.message(tray, WM_TRAY, 0, (1 << 16) | WM_LBUTTONDBLCLK)
            self.message(tray, WM_TRAY, 0, (1 << 16) | WM_LBUTTONUP)


def until(job, what, fn, timeout=30):
    deadline = time.monotonic() + timeout
    last_error = None
    while time.monotonic() < deadline:
        if job.poll() is not None:
            raise RuntimeError(f"Magpie exited while waiting for {what}")
        try:
            if outcome := fn():
                return outcome
        except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired, ValueError) as error:
            # A page or the local gateway can start during the poll.
            last_error = error.stderr if isinstance(error, subprocess.CalledProcessError) else str(error)
        time.sleep(.08)
    raise RuntimeError(f"timed out waiting for {what}" + (f"\n{last_error}" if last_error else ""))


def views(node, port, operation="read"):
    result = subprocess.run([node, str(HERE / "view_state.mjs"), port, operation], text=True,
                            encoding="utf-8", capture_output=True, timeout=8, check=True)
    return json.loads(result.stdout)


def page(rows, name, **expected):
    found = [row for row in rows if row["name"] == name]
    if len(found) == 1 and all(found[0]["value"].get(key) == value for key, value in expected.items()):
        return found[0]
    return None


def only_window(rows, name, visible=None):
    found = rows[name]
    if len(found) != 1 or (visible is not None and found[0]["visible"] != visible):
        return None
    return found[0]


def gateway(address):
    with HTTP.open("http://" + address + "/v1/models", timeout=1.5) as response:
        return isinstance(json.load(response).get("data"), list)


def exercise(args, bench, api, desk, running_fixture, mode):
    output = args.out / mode
    output.mkdir()
    evidence = {"mode": mode, "passed": False, "checks": []}
    try:
        with tempfile.TemporaryDirectory(prefix="lite-win-tray-") as temp:
            root = Path(temp).resolve()
            exe = root / "magpie.exe"
            shutil.copyfile(args.binary, exe)
            (root / ".portable").touch()
            data = root / "data"
            data.mkdir()
            settings = {"lightweight": False, "lang": "en", "theme": "dark", "tray": "window" if mode == "tray-window-pref" else "panel",
                        "window": [960, 674], "windowAt": [120, 90], "windowMaximised": mode == "minimised-max"}
            (data / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
            if mode == "minimised-max":
                (data / "restart-quiet").write_text(f"{int(time.time())} minimised\n", encoding="ascii")
            env = bench.environment(root / "home")
            port = bench.free_address().rsplit(":", 1)[-1]
            env.update(CI="true", MAGPIE_NO_INSTALL="1", MAGPIE_NO_SHORTCUT="1", MAGPIE_DRAIN="0", MAGPIE_BUN=str(args.bun),
                       MAGPIE_ADDR=bench.free_address(), HTTP_PROXY="http://127.0.0.1:1", HTTPS_PROXY="http://127.0.0.1:1",
                       NO_PROXY="127.0.0.1,localhost", WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=
                       f"--remote-debugging-address=127.0.0.1 --remote-debugging-port={port}")
            words = ["tray"] if mode.startswith("tray") else ["panel"] if mode == "panel" else ["app", "providers"]
            cmd = [str(exe), *words]
            profile = data / "webview2"
            with (output / "app.log").open("wb") as log, running_fixture(api, cmd, env, root, log, profile, args.bun) as job:
                mark = time.monotonic()
                windows = lambda: desk.windows(job.pid)
                pages = lambda: views(args.node, port)

                def save(label):
                    evidence["checks"].append({"name": label, "since_launch_ms": (time.monotonic() - mark) * 1000,
                                               "windows": windows(), "pages": pages(), "processes": job.sample()})
                    print(f"Recorded {mode} {label}", flush=True)

                def handoff(*words):
                    subprocess.run([str(exe), *words], cwd=root, env=env, capture_output=True, check=True, timeout=20)

                tray = until(job, "own registered native tray icon", lambda: desk.tray(job.pid))
                if mode in ("tray-early-double", "tray-window-pref"):
                    double = mode == "tray-early-double"
                    for _ in range(3 if double else 1):
                        desk.click(tray, double=double)
                    until(job, "one main window after startup tray input", lambda: only_window(windows(), "main", True))
                    until(job, "visible main page and hidden panel", lambda: page(pages(), "main", visible=True, ready=True)
                          and only_window(windows(), "panel", False))
                    save("tray-selected-one-main")
                elif mode == "tray":
                    until(job, "gateway", lambda: gateway(env["MAGPIE_ADDR"]))
                    until(job, "hidden panel loaded", lambda: page(pages(), "panel", ready=True, visible=False))
                    if args.control:
                        until(job, "eager control main loaded", lambda: page(pages(), "main", ready=True, visible=False))
                    save("before-first-open")
                    initial = evidence["checks"][-1]
                    if not args.control and (initial["windows"]["main"] or any(p["name"] == "main" for p in initial["pages"])):
                        raise RuntimeError("tray startup created a main HWND or WebView2 page")
                    if args.control and len(initial["windows"]["main"]) != 1:
                        raise RuntimeError("eager control did not create exactly one main HWND")
                    t0 = time.monotonic()
                    desk.click(tray)
                    until(job, "visible tray panel content", lambda: page(pages(), "panel", visible=True, panel=True))
                    evidence["first_panel_content_ms"] = (time.monotonic() - t0) * 1000
                    save("first-panel")
                    panel = only_window(windows(), "panel", True)
                    if not panel or (not args.control and windows()["main"]):
                        raise RuntimeError("opening the tray panel made an extra window")
                    desk.message(panel["hwnd"], WM_CLOSE)
                    until(job, "native panel close hides the same HWND", lambda: only_window(windows(), "panel", False))
                    handoff("panel")
                    resumed = until(job, "panel handover opens the panel", lambda: only_window(windows(), "panel", True))
                    if resumed["hwnd"] != panel["hwnd"]:
                        raise RuntimeError("the panel was replaced with Lightweight off")
                    t0 = time.monotonic()
                    handoff("app", "providers")
                    until(job, "Providers content after second launch", lambda: page(pages(), "main", visible=True, providers=True))
                    evidence["first_providers_content_ms"] = (time.monotonic() - t0) * 1000
                    main = only_window(windows(), "main", True)
                    if not main or not only_window(windows(), "panel", False):
                        raise RuntimeError("opening Providers did not leave one visible main and a hidden panel")
                    if views(args.node, port, "draft")[0]["value"] != DRAFT:
                        raise RuntimeError("could not set the real provider draft")
                    save("providers-draft")
                    desk.message(main["hwnd"], WM_CLOSE)
                    until(job, "main window hidden", lambda: only_window(windows(), "main", False))
                    desk.click(tray, double=True)
                    until(job, "Providers draft and visibility after double-click", lambda: page(pages(), "main", visible=True, draft=DRAFT))
                    restored = only_window(windows(), "main", True)
                    if not restored or restored["hwnd"] != main["hwnd"] or restored["bounds"] != main["bounds"]:
                        raise RuntimeError("reopen changed the main HWND or its saved position")
                    if not only_window(windows(), "panel", False):
                        raise RuntimeError("the final double-click release reopened the panel")
                    save("same-main-draft-and-bounds")
                elif mode == "minimised-max":
                    minimised = until(job, "eager main handed back minimised", lambda: (
                        one if (one := only_window(windows(), "main")) and one["minimised"] else None))
                    save("initial-minimised")
                    desk.message(minimised["hwnd"], WM_SYSCOMMAND, SC_RESTORE)
                    until(job, "Providers drawn after native restore", lambda: page(pages(), "main", visible=True, providers=True))
                    restored = only_window(windows(), "main", True)
                    if not restored or restored["hwnd"] != minimised["hwnd"] or not restored["maximised"]:
                        raise RuntimeError("restored main lost its HWND or maximised state")
                    save("restore-drawn-maximised")
                elif mode == "panel":
                    until(job, "panel requested at launch", lambda: page(pages(), "panel", visible=True, panel=True))
                    if not only_window(windows(), "panel", True) or (not args.control and windows()["main"]):
                        raise RuntimeError("the requested panel unexpectedly showed or created another window")
                    save("explicit-panel")
                else:
                    until(job, "eager Providers page visible", lambda: page(pages(), "main", visible=True, providers=True))
                    if not only_window(windows(), "main", True):
                        raise RuntimeError("explicit main failed to create one window")
                    save("explicit-main")
                if not gateway(env["MAGPIE_ADDR"]):
                    raise RuntimeError("the gateway stopped serving its models")
        evidence["passed"] = True
        print(f"PASS {mode}", flush=True)
    except Exception as error:
        evidence["error"] = str(error)
        raise
    finally:
        (output / "result.json").write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")


def main():
    parse = argparse.ArgumentParser(description=__doc__)
    parse.add_argument("--repo", type=Path, required=True)
    parse.add_argument("--binary", type=Path, required=True)
    parse.add_argument("--bun", type=Path, required=True)
    parse.add_argument("--out", type=Path, required=True)
    parse.add_argument("--node", default="node")
    parse.add_argument("--control", action="store_true", help="expect an eager main in the tray control")
    args = parse.parse_args()
    if (sys.platform != "win32" or os.environ.get("GITHUB_ACTIONS") != "true"
            or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted"):
        parse.error("requires a disposable, signed-in GitHub-hosted Windows runner")
    args.binary, args.bun = (p.resolve(strict=True) for p in (args.binary, args.bun))
    fixture = args.repo.resolve(strict=True) / "build/lite"
    sys.path[:0] = [str(fixture / "experiments/windows-footprint"), str(fixture)]
    import benchmark as bench
    from win32_probe import Windows, bind, running_fixture
    api = Windows()
    if not api.session_of(os.getpid()):
        parse.error("Session 0 is unable to prove native window lifecycle")
    desk = Desktop(bind)
    args.out.mkdir(parents=True, exist_ok=False)
    for mode in ("tray", "tray-early-double", "tray-window-pref", "panel", "app", "minimised-max"):
        exercise(args, bench, api, desk, running_fixture, mode)


if __name__ == "__main__":
    main()
