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
to fail specifically because it started a second renderer. It then alternates
three fresh main-window pairs with the expected renderer count for each side.
These pairs record the delay from a tray activation to visible panel content in
`main-first-timing.json`. They include accessibility queries and use a main
window that has already settled. The job uploads process snapshots with RSS
and PSS, screenshots, native logs and the binary hashes in the
`lite-linux-panel-experiment` artifact, including on failure.

The experiment covers Linux X11 under Xvfb and synthetic settings. Accessibility
content-ready times include fixture overhead. Wayland, changes to preferences
during prewarm and representative first-paint latency need their own checks.

## Paired process measurements

After the interaction checks pass, the workflow measures the same two native
binaries with `serve` and with only the Providers window opened through
`app providers`. It uses three alternated pairs at each of 5 and 30 concurrent
requests, two synthetic plugin providers, 4 MiB of verified SSE per request
and a 10-second post-load sample. The main-window profile gives the app five
seconds to settle after both plugins warm up and confirms the original main
window remains visible. No panel activation occurs.

Each sample includes a WebKit content process count. The headless pair
requires zero. In the main-window profile the checkout requires two and the
candidate one through idle, load and post-load. The `resources` directory
inside the artifact holds raw measurements, the median PSS and CPU times, and
request p95 latency. The collector uses the keys `upstream` and `lite` for
this experiment's checkout and overlay.

Run the same comparison on a Linux machine with the workflow's dependencies
while other builds and tests are idle.

```sh
bash build/lite/experiments/linux-panel-startup/run_benchmark.sh \
  /absolute/control /absolute/candidate /absolute/bun /absolute/results
```

## Fresh native tray comparison

Run the same workflow with `profile=tray-first` and `control_source` set to the
exact Lite commit containing this profile. The checked overlay lets Linux
tray launches create both windows as needed. It uses the existing prewarm
for profiles that have opened the panel and still use it as the tray action.

The X11 fixture alternates three pairs of fresh tray launches and checks
the actual SNI click, rendered panel content, window reopen and provider
draft retention. It also exercises explicit panel launch, saved tray
preferences and the prewarm conditions. The resource run counts one
WebKit renderer in the control tray and zero in the candidate tray across
all samples for the 5- and 30-request cohorts. Warm starts and first-panel
AX timings are reported independently from the load benchmark.
