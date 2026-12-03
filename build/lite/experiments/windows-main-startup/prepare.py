#!/usr/bin/env python3
"""Generate a Windows tray-main trial overlay from checked 18ce Lite inputs."""
import argparse
import hashlib
import json
from pathlib import Path


CHANGES = {
    "app.go": ("b67a7900b91d1f62abf5c84a5c9c9620e6711ae8b7c56cc2f68168f2331a327b", (
        ("\tmainMake    pendingMain\n", "\tmainMake    pendingMain\n\ttrayStartup *trayStartup // before the first Windows tray panel loads\n"),
        ("// whenReady runs fn once the main window can be shown safely.",
         "// whenReady runs fn once the startup windows can take requests."),
        ("\t// A Mac or Linux launch without the main window creates it in openMain,\n",
         "\t// A tray launch without the main window creates it in openMain,\n"),
        ("\t\th.main.OnWindowEvent(events.Windows.WebViewNavigationCompleted, func(*application.WindowEvent) { markReady() })\n",
         "\t\th.windowsReady(markReady)\n"),
        ("func (h *host) togglePanelNow() {\n", """func (h *host) togglePanelNow() {
	if start := h.trayStartup; start != nil {
		start.panel = !start.panel
		return
	}
"""),
    )),
    "lightweight.go": ("b8f8d7ad76d4a2253ed49c91e69b6cbc6edec645957028c0ba77bd8298846dc4", (
        ("// lighten looks at the closed windows", """// trayStartup keeps the requests that arrive before a Windows tray start
// has a loaded panel. It is used only on the main thread.
type trayStartup struct {
	panel bool
	main  bool
	url   string
}

// windowsReady waits for the eager main window on a launch that asked
// for it, or for the eager panel on a tray launch. This also keeps tray
// input from asking Windows to show a controller still being made.
func (h *host) windowsReady(ready func()) {
	if h.main != nil {
		h.main.OnWindowEvent(events.Windows.WebViewNavigationCompleted, func(*application.WindowEvent) { ready() })
		return
	}
	start := &trayStartup{}
	h.trayStartup = start
	h.whenLoaded(h.panel, func() {
		h.trayStartup = nil
		ready()
		if start.main {
			h.openMain(start.url)
		}
		if start.panel {
			h.togglePanelNow()
		}
	})
}

// lighten looks at the closed windows"""),
        ("func (h *host) openMain(url string) {\n", """func (h *host) openMain(url string) {
	if start := h.trayStartup; start != nil {
		start.panel = false // opening main hides any earlier panel request
		start.main = true
		if url != "" {
			start.url = url
		}
		return
	}
"""),
    )),
    "lightweight_rule.go": ("a4922eb0d09d4a4a7505b0a2a0adee4e5fb731f0010e0b07ce0a5b6e4c789419", (
        ("// shown. A Mac or Linux tray launch can serve the gateway and panel without\n",
         "// shown. A tray launch can serve the gateway and panel without\n"),
        ('return !showMain && (goos == "darwin" || goos == "linux")',
         'return !showMain && (goos == "darwin" || goos == "linux" || goos == "windows")'),
    )),
    "lightweight_rule_test.go": ("775a397f4c8127cd6b3be795ca1bdef8f11d1bc59fcd7659738bce4bc66b20ca", (
        ('\t\t{"windows", false, false},\n\t} {\n\t\tif got := mainOnFirstOpen',
         '\t\t{"windows", false, true},\n\t\t{"windows", true, false},\n\t} {\n\t\tif got := mainOnFirstOpen'),
    )),
}


def make_overlay(source, output):
    output.mkdir(parents=True, exist_ok=False)
    replacements, inputs = {}, {}
    for name, (expected, changes) in CHANGES.items():
        original = source / "internal/gui" / name
        body = original.read_bytes()
        if hashlib.sha256(body).hexdigest() != expected:
            raise ValueError(f"review the Windows tray patch for changed {original}")
        text = body.decode("utf-8")
        for old, new in changes:
            if text.count(old) != 1:
                raise ValueError(f"expected one patch anchor in {original}: {old!r}")
            text = text.replace(old, new, 1)
        target = output / name
        target.write_bytes(text.encode("utf-8"))
        replacements[str(original)] = str(target)
        inputs[name] = {"before": expected, "after": hashlib.sha256(target.read_bytes()).hexdigest()}
    (output / "overlay.json").write_text(json.dumps({"Replace": replacements}, indent=2) + "\n", encoding="utf-8")
    (output / "source-hashes.json").write_text(json.dumps(inputs, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    make_overlay(args.source.resolve(strict=True), args.output.resolve())


if __name__ == "__main__":
    main()
