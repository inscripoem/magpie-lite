"""Drive and measure the Providers window inside an authenticated private Xvfb."""

import argparse
import ctypes
import json
import os
from pathlib import Path
import secrets
import select
import statistics
import struct
import subprocess
import sys
import time


HERE = Path(__file__).resolve().parent
EDITED_NAME = "edited provider"


def identity(pid):
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return fields[0], int(fields[1]), int(fields[19])


def memory(pid, born):
    fields = {}
    for line in Path(f"/proc/{pid}/smaps_rollup").read_text().splitlines():
        label, _, value = line.partition(":")
        if label in ("Pss", "Rss"):
            fields[label.lower() + "_bytes"] = int(value.split()[0]) * 1024
    state, _, current_born = identity(pid)
    if current_born != born or state == "Z":
        raise RuntimeError(f"process identity changed while reading PID {pid}")
    return {"pid": pid, "born": born, "command": Path(f"/proc/{pid}/comm").read_text().strip(), **fields}


def ui_tree(pid, born):
    processes = {}
    children = {}
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        child = int(entry.name)
        try:
            state, parent, started = identity(child)
        except (FileNotFoundError, ProcessLookupError):
            continue
        if state != "Z":
            processes[child] = started
            children.setdefault(parent, []).append(child)
    if processes.get(pid) != born:
        raise RuntimeError("the original UI process disappeared")
    tree, pending = [], [pid]
    while pending:
        process = pending.pop()
        tree.append(memory(process, processes[process]))
        pending.extend(children.get(process, ()))
    return tree


def capture(app_pid, app_born, fixture_pid, fixture_born):
    rows = []
    for _ in range(6):
        tree = ui_tree(app_pid, app_born)
        rows.append({
            "members": tree,
            "pss_bytes": sum(p["pss_bytes"] for p in tree),
            "rss_bytes": sum(p["rss_bytes"] for p in tree),
            "xvfb": memory(fixture_pid, fixture_born),
        })
        time.sleep(.08)
    return {
        "ui_pss_median_bytes": int(statistics.median(r["pss_bytes"] for r in rows)),
        "ui_rss_median_bytes": int(statistics.median(r["rss_bytes"] for r in rows)),
        "ui_pss_peak_bytes": max(r["pss_bytes"] for r in rows),
        "ui_rss_peak_bytes": max(r["rss_bytes"] for r in rows),
        "samples": rows,
    }


def private_authority(path):
    name = b"MIT-MAGIC-COOKIE-1"
    fields = (b"", b"", name, secrets.token_bytes(16))
    record = struct.pack(">H", 65535)
    for value in fields:
        record += struct.pack(">H", len(value)) + value
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as output:
        output.write(record)


def start_display(xvfb, env, log):
    reader, writer = os.pipe()
    server = None
    try:
        try:
            server = subprocess.Popen(
                [str(xvfb), "-displayfd", str(writer), "-auth", env["XAUTHORITY"],
                 "-screen", "0", "1024x680x24", "-nolisten", "tcp"],
                env=env, pass_fds=(writer,), stdout=log, stderr=log,
            )
        finally:
            os.close(writer)
        if not select.select([reader], [], [], 8)[0]:
            raise RuntimeError("private Xvfb did not report its display")
        number = os.read(reader, 64).decode("ascii").strip()
        if not number.isdigit():
            raise RuntimeError("private Xvfb ended before reporting its display")
        return server, ":" + number
    except BaseException:
        stop(server)
        raise
    finally:
        os.close(reader)


class XInput:
    def __init__(self, display, authority):
        os.environ["XAUTHORITY"] = authority
        self.x11 = ctypes.CDLL("libX11.so.6")
        self.xtst = ctypes.CDLL("libXtst.so.6")
        pointer = ctypes.c_void_p
        self.x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        self.x11.XOpenDisplay.restype = pointer
        self.x11.XCloseDisplay.argtypes = [pointer]
        self.x11.XSync.argtypes = [pointer, ctypes.c_int]
        self.x11.XSetInputFocus.argtypes = [pointer, ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        self.x11.XStringToKeysym.argtypes = [ctypes.c_char_p]
        self.x11.XStringToKeysym.restype = ctypes.c_ulong
        self.x11.XKeysymToKeycode.argtypes = [pointer, ctypes.c_ulong]
        self.x11.XKeysymToKeycode.restype = ctypes.c_uint
        self.xtst.XTestFakeMotionEvent.argtypes = [pointer, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_ulong]
        self.xtst.XTestFakeButtonEvent.argtypes = [pointer, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
        self.xtst.XTestFakeKeyEvent.argtypes = [pointer, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
        self.display = self.x11.XOpenDisplay(display.encode("ascii"))
        if not self.display:
            raise RuntimeError("cannot connect to the private Xvfb")

    def click(self, point):
        self.xtst.XTestFakeMotionEvent(self.display, 0, *point, 0)
        self.xtst.XTestFakeButtonEvent(self.display, 1, 1, 0)
        self.xtst.XTestFakeButtonEvent(self.display, 1, 0, 0)
        self.x11.XSync(self.display, 0)

    def key(self, name):
        sym = self.x11.XStringToKeysym(name.encode("ascii"))
        code = self.x11.XKeysymToKeycode(self.display, sym)
        if not code:
            raise RuntimeError(f"no X11 keycode for {name}")
        self.xtst.XTestFakeKeyEvent(self.display, code, 1, 0)
        self.xtst.XTestFakeKeyEvent(self.display, code, 0, 0)

    def edit(self, ready):
        self.x11.XSetInputFocus(self.display, ready["xid"], 2, 0)
        self.click(ready["name"])
        self.key("End")
        for _ in ready["initial_name"]:
            self.key("BackSpace")
        for char in EDITED_NAME:
            self.key("space" if char == " " else char)
        self.x11.XSync(self.display, 0)

    def close(self):
        self.x11.XCloseDisplay(self.display)


def wait_trace(process, trace, event, predicate=lambda _: True):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline and process.poll() is None:
        if trace.exists():
            for line in trace.read_text().splitlines():
                message = json.loads(line)
                if message["event"] == event and predicate(message):
                    return message
        time.sleep(.05)
    raise RuntimeError(f"expected native event {event} from the Tk window")


def stop(process):
    if process is not None and process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def trial(xvfb, out, screenshot):
    out.mkdir()
    trace = out / "events.jsonl"
    auth = out / "Xauthority"
    private_authority(auth)
    env = {key: value for key, value in os.environ.items() if key not in (
        "DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS",
        "TCL_LIBRARY", "TK_LIBRARY",
    )}
    env.update(XAUTHORITY=str(auth), GSETTINGS_BACKEND="memory", HOME=str(out))
    server = app = inputs = None
    with (out / "display.log").open("w") as display_log, (out / "app.log").open("w") as app_log:
        try:
            server, display = start_display(xvfb, env, display_log)
            env["DISPLAY"] = display
            app = subprocess.Popen([sys.executable, "-B", str(HERE / "providers.py"), "--trace", str(trace)],
                                   env=env, stdout=app_log, stderr=app_log)
            ready = wait_trace(app, trace, "ready", lambda m: m["visible"])
            if (ready["providers"], ready["accounts"]) != (16, 64):
                raise RuntimeError("fixture must expose sixteen providers with four accounts each")
            app_born, server_born = identity(app.pid)[2], identity(server.pid)[2]
            idle = capture(app.pid, app_born, server.pid, server_born)

            inputs = XInput(display, str(auth))
            inputs.edit(ready)
            edited = wait_trace(app, trace, "name_changed", lambda m: m["value"] == EDITED_NAME)
            inputs.click(ready["actions"])
            menu = wait_trace(app, trace, "menu_visible")
            editing = capture(app.pid, app_born, server.pid, server_born)
            inputs.click(menu["save"])
            saved = wait_trace(app, trace, "saved", lambda m: m["name"] == EDITED_NAME)
            after_save = capture(app.pid, app_born, server.pid, server_born)
            if screenshot:
                from PIL import ImageGrab

                left, top, width, height = ready["bounds"]
                ImageGrab.grab(bbox=(left, top, left + width, top + height), xdisplay=display).save(out / "providers.png")
            return {"ready": ready, "edited": edited, "menu": menu, "saved": saved,
                    "idle": idle, "menu_open": editing, "after_save": after_save}
        finally:
            if inputs is not None:
                inputs.close()
            stop(app)
            stop(server)
            auth.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--xvfb", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--screenshot", action="store_true")
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    root = args.out.resolve()
    root.mkdir()
    results = []
    for n in range(1, args.runs + 1):
        item = trial(args.xvfb.resolve(), root / f"run-{n:02d}", args.screenshot and n == 1)
        results.append(item)
    summary = {
        stage: {
            key: int(statistics.median(result[stage][key] for result in results))
            for key in ("ui_pss_median_bytes", "ui_rss_median_bytes", "ui_pss_peak_bytes", "ui_rss_peak_bytes")
        }
        for stage in ("idle", "menu_open", "after_save")
    }
    evidence = {"python": sys.version, "scope": "Providers process tree; private Xvfb recorded separately",
                "summary": summary, "runs": results}
    (root / "result.json").write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
