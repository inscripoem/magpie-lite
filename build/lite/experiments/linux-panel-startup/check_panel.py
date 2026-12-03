#!/usr/bin/env python3
"""Check Linux panel creation policy with actual Magpie windows and a private X11 session."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import native_check
from benchmark import Sampler, snapshot


class RendererCountMismatch(RuntimeError):
    """The requested UI passed the other checks, but extra renderers exist."""


class PanelCheck(native_check.Check):
    def renderers(self):
        processes = snapshot(self.app.pid)
        if not processes:
            raise RuntimeError("app's process tree is absent")
        return {p["pid"] for p in processes if p["name"].startswith("WebKitWebProces")}

    def renderer_history(self, launched, *, hide_main):
        # Keep this beyond the product's 3-second panel prewarm. It is an
        # observation window, not a CPU or a first-paint timing assertion.
        deadline = time.monotonic() + self.args.observe_seconds
        seen = set()
        while time.monotonic() < deadline:
            count = len(self.renderers())
            seen.add(count)
            transitions = self.args.renderer_transitions
            if not transitions or transitions[-1]["renderers"] != count:
                transitions.append({"ms_from_launch": (time.monotonic() - launched) * 1000,
                                    "renderers": count})
            if self.windows("magpie panel") or (hide_main and self.windows("magpie")):
                raise RuntimeError("a window became visible without a request")
            time.sleep(.1)
        return seen

    def run(self):
        case = self.args.case
        panel_text, custom, name, *_ = native_check.WORDS[self.args.lang]
        lightweight = case in ("history-lightweight", "tray-history-lightweight")
        window_tray = case in ("history-window-tray", "tray-history-window")
        has_history = case.startswith(("history-", "tray-history-"))
        tray_start = case == "default-tray" or case.startswith("tray-history-")
        settings = {"lang": self.args.lang, "theme": "light", "lightweight": lightweight}
        if window_tray:
            settings["tray"] = "window"
        (self.config / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
        marker = self.config / "panel-opened"
        if has_history:
            marker.touch(mode=0o600)
        phases = self.args.renderer_phases
        main_first = case != "direct-panel" and not tray_start
        launch = ("app", "providers") if main_first else (("panel",) if case == "direct-panel" else ("tray",))
        with (self.out / "app.log").open("w", encoding="utf-8") as log:
            launched = start = time.monotonic()
            self.app = subprocess.Popen([str(self.args.binary), *launch], env=self.env, stdout=log, stderr=log)
            self.sampler = Sampler(self.app.pid)
            self.wait("gateway", self.gateway)
            self.wait("native tray registration", self.tray_sender)
            phases["gateway_and_tray_ready"] = len(self.renderers())
            if main_first:
                control = self.wait("Providers controls", lambda: self.named(custom, self.ax.ROLE_PUSH_BUTTON))
                main = self.wait("visible main window", lambda: self.windows("magpie"))
                if len(main) != 1:
                    raise RuntimeError("duplicate main windows")
                self.times["main_from_process_start_ax_content_ms"] = (time.monotonic() - start) * 1000
                if not control.queryAction().doAction(0):
                    raise RuntimeError("could not open the actual provider editor")
                entry = self.wait("name entry", lambda: self.named(name, self.ax.ROLE_ENTRY))
                if not entry.queryComponent().grabFocus():
                    raise RuntimeError("could not focus the synthetic draft field")
                draft = "Lite draft before first panel"
                native_check.command("xdotool", "key", "--clearmodifiers", "ctrl+a")
                native_check.command("xdotool", "type", "--clearmodifiers", "--delay", "0", draft)
                self.wait("typed main draft", lambda:
                          self.named(name, self.ax.ROLE_ENTRY).queryText().getText(0, -1) == draft)
            if case == "direct-panel":
                self.wait("direct panel page", lambda: self.has_text(panel_text))
                self.times["direct_panel_from_process_start_ax_content_ms"] = (time.monotonic() - start) * 1000
                count = len(self.renderers())
                self.args.observed_renderer_counts = [count]
                if self.windows("magpie") or count != self.args.renderers_before_panel:
                    raise RuntimeError("direct panel unexpectedly created a main window or renderer")
            else:
                if case == "history-window-tray":
                    self.activate()
                    if self.windows("magpie") != main:
                        raise RuntimeError("tray action lost the existing main window")
                self.args.observed_renderer_counts = sorted(self.renderer_history(launched, hide_main=tray_start))
                count = len(self.renderers())
                phases["before_first_action"] = count
                if marker.is_file() != has_history:
                    raise RuntimeError("panel history changed before any panel was opened")
                self.checkpoint("before-first-panel")
                expected = self.args.renderers_before_panel
                if max(self.args.observed_renderer_counts) != expected or count != expected:
                    raise RendererCountMismatch(
                        f"expected {self.args.renderers_before_panel} before panel open, observed "
                        f"{self.args.observed_renderer_counts!r}, current={count}")
                if case == "tray-history-window":
                    self.activate()
                    main = self.wait("main window opened from tray", lambda: self.windows("magpie"))
                    if len(main) != 1 or self.windows("magpie panel"):
                        raise RuntimeError("the saved window preference showed the wrong window")
                    self.second("app", "providers")
                    self.wait("Providers in that main window", lambda: self.named(custom, self.ax.ROLE_PUSH_BUTTON))
                    self.wait("renderer for the tray-opened main", lambda: len(self.renderers()) == count + 1)
                    phases["after_main"] = len(self.renderers())
                    if self.windows("magpie") != main or self.windows("magpie panel"):
                        raise RuntimeError("the main window changed or a panel appeared")
                    self.checkpoint("main-by-tray-preference")
                start = time.monotonic()
                if window_tray:
                    # An explicit CLI reopen remains available regardless
                    # of the user's choice for a tray click.
                    self.second("panel")
                else:
                    self.activate()
                self.wait("first panel content", lambda: self.has_text(panel_text))
                self.times["first_panel_ax_content_ms"] = (time.monotonic() - start) * 1000
            panel = self.wait("visible panel window", lambda: self.windows("magpie panel"))
            if len(panel) != 1:
                raise RuntimeError("more than one panel appeared")
            expects_main = main_first or window_tray
            expected = 2 if expects_main else 1
            self.wait("independent renderers for the open windows", lambda: len(self.renderers()) == expected)
            phases["after_first_panel"] = len(self.renderers())
            if not expects_main and self.windows("magpie"):
                raise RuntimeError("opening the panel also opened the main window")
            if self.args.expect_history_marker:
                self.wait("panel use recorded for future launches", marker.is_file)
            self.checkpoint("first-panel")
            for mode in ("Escape", "alt+F4"):
                self.key(panel[0], mode)
                self.wait("hidden panel", lambda: not self.windows("magpie panel"))
                self.second("panel")
                self.wait("panel page reopened", lambda: self.has_text(panel_text))
                if self.windows("magpie panel") != panel:
                    raise RuntimeError("closing the short-lived panel replaced its window")
                self.checkpoint("panel-after-" + mode.replace("+", "-"))
            if main_first:
                self.key(panel[0], "Escape")
                self.wait("hidden panel", lambda: not self.windows("magpie panel"))
                if self.windows("magpie") != main:
                    raise RuntimeError("panel lifetime changed the original main window")
                self.wait("main draft after opening panel", lambda:
                          self.named(name, self.ax.ROLE_ENTRY).queryText().getText(0, -1) == draft)
                self.checkpoint("retained-main-draft")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--bun", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--lang", choices=native_check.WORDS, default="en")
    parser.add_argument("--case", required=True, choices=(
        "main-first", "direct-panel", "default-tray", "history-panel", "history-window-tray", "history-lightweight",
        "tray-history-panel", "tray-history-window", "tray-history-lightweight",
    ))
    parser.add_argument("--renderers-before-panel", type=int, required=True)
    parser.add_argument("--expect-history-marker", action="store_true")
    parser.add_argument("--observe-seconds", type=float, default=5)
    args = parser.parse_args()
    if args.observe_seconds <= 3 or args.renderers_before_panel < 0:
        parser.error("observe-seconds must cover the prewarm and the renderer count must be non-negative")
    args.binary, args.bun, args.out = args.binary.resolve(), args.bun.resolve(), args.out.resolve()
    args.out.mkdir(parents=True)
    args.hidden_seconds = 0
    args.exercise_lightweight = False
    args.expect_main_on_first_open = False
    args.observed_renderer_counts = []
    args.renderer_phases = {}
    args.renderer_transitions = []
    native_check.Check = PanelCheck
    try:
        native_check.inside(args)
    finally:
        report_path = args.out / "result.json"
        if report_path.exists():
            report = json.loads(report_path.read_text(encoding="utf-8"))
            report.update(panel_case=args.case, renderers_before_panel=args.renderers_before_panel,
                          observed_renderer_counts=args.observed_renderer_counts,
                          renderer_phases=args.renderer_phases,
                          renderer_transitions=args.renderer_transitions,
                          observe_seconds=args.observe_seconds,
                          expect_history_marker=args.expect_history_marker,
                          panel_test_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
            report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
