#!/usr/bin/env python3
"""Run the repository Providers window on Aqua and control its real widgets."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import queue
import sys
import threading


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--trace", type=Path, required=True)
    args = parser.parse_args()
    if sys.platform != "darwin":
        parser.error("this fixture requires native Aqua Tk on macOS")
    import tkinter as tk
    repo = args.repo.resolve(strict=True)
    os.environ["MAGPIE_LITE_REPO"] = str(repo)
    module_path = repo / "build/lite/experiments/native-provider-roster/harness/providers_api.py"
    spec = importlib.util.spec_from_file_location("original_providers_window", module_path)
    ui = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ui)

    connection = json.loads(sys.stdin.readline())
    root = tk.Tk()
    if root.tk.call("tk", "windowingsystem") != "aqua":
        root.destroy()
        raise RuntimeError("the Providers window is not using Aqua")
    window = ui.ProvidersWindow(root, connection, args.trace)
    commands = queue.Queue()

    def read_commands():
        try:
            for line in sys.stdin:
                commands.put(json.loads(line))
        except Exception:
            commands.put({"op": "invalid"})
        finally:
            commands.put({"op": "close"})

    def inspect(command):
        root.update_idletasks()
        window.record("native_snapshot", request=command["request"], pid=os.getpid(),
                      toolkit=root.tk.call("tk", "windowingsystem"), visible=bool(root.winfo_viewable()),
                      state=root.state(), selected=window.current, active=window.active_label.cget("text"),
                      rows=list(window.grid.get_children()), users=list(window.users),
                      bounds=[root.winfo_rootx(), root.winfo_rooty(), root.winfo_width(), root.winfo_height()])

    def run_command(command):
        if command.get("op") == "close":
            window.close()
            return False
        if command.get("op") == "inspect":
            inspect(command)
            return True
        if command.get("op") != "switch" or not window.reported_ready or window.pending is not None:
            raise RuntimeError("unexpected native fixture command")
        target = command["user"]
        if window.current != "fakeco" or target not in window.users or target == window.active:
            raise RuntimeError("the requested account is not another visible FakeCo choice")
        # Use the same Tcl/Tk selection event and button command as the UI.
        # The toolkit callback issues the original authenticated API request.
        window.accounts.current(window.users.index(target))
        window.accounts.event_generate("<<ComboboxSelected>>", when="now")
        root.update_idletasks()
        if str(window.switch.cget("state")) != "normal":
            raise RuntimeError("the native account button did not become enabled")
        window.record("toolkit_input", request=command["request"], user=target,
                      method="ttk ComboboxSelected event and Button.invoke")
        window.switch.invoke()
        return True

    def poll():
        try:
            while True:
                try:
                    command = commands.get_nowait()
                except queue.Empty:
                    break
                if not run_command(command):
                    return
            if window.reported_ready and not root.winfo_viewable():
                raise RuntimeError("the native Providers window became hidden")
        except Exception as error:
            message = str(error).replace(connection["key"], "[fixture key]")
            window.record("native_error", error=message)
            window.close()
            return
        root.after(25, poll)

    threading.Thread(target=read_commands, daemon=True).start()
    root.after(25, poll)
    root.mainloop()


if __name__ == "__main__":
    main()
