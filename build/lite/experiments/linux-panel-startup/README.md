# Linux panel startup experiment

The candidate defers the quick panel when Magpie starts with the main window
open. A Linux tray-only launch still starts the panel's renderer. Earlier panel
use enables the existing three-second prewarm when the tray opens the panel and
Lightweight is off.

Run **Lite Linux panel startup experiment** manually in GitHub Actions. The job
builds the checkout and the [candidate overlay](../linux-panel-main-first.patch)
with the same packed assets, Go version and GTK3 build flags. `prepare.py`
verifies the four source fingerprints before producing the overlay.

| Launch with a fresh synthetic profile | WebKit content renderers before panel activation | Interaction checked |
| --- | ---: | --- |
| Control `app providers` | 2, the expected failure | Provider editor opens and the unrequested panel's renderer is detected |
| Candidate `app providers` | 1 | Tray opens the panel and the main window retains its provider draft |
| Candidate `tray` | 1 | Tray opens the prewarmed panel |
| Candidate `panel` | 1 after direct open | The panel opens without a main window |
| Candidate `app providers` with `panel-opened` | 2 | Hidden panel prewarms |
| Candidate `app providers` with `panel-opened` and tray opening the main window | 1 | Tray brings up the main window and an explicit `panel` command still opens the panel |
| Candidate `app providers` with `panel-opened` and Lightweight on | 1 | Panel history respects the saved Lightweight preference |

After opening the panel, each candidate run checks two hide-and-reopen cycles
using Escape, Alt+F4 and a second `panel` command. The job requires the control
to fail specifically because it started a second renderer. It uploads process
snapshots with RSS and PSS, screenshots, native logs and the binary hashes in
the `lite-linux-panel-experiment` artifact, including on failure.

The experiment covers Linux X11 under Xvfb and synthetic settings. Accessibility
content-ready times include fixture overhead. Wayland, changes to preferences
during prewarm and representative first-paint latency need their own checks.
