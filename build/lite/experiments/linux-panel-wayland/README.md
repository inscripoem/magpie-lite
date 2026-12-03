# Native Wayland panel smoke

Run **Lite Linux Wayland panel smoke** manually in GitHub Actions. It builds
the same archived Lite checkout and main-first panel overlay used by the X11
experiment, then runs each binary in its own headless Sway and D-Bus session.
Sway disables XWayland and uses the software Pixman renderer.

The fixture uses Sway IPC to confirm native Wayland windows and keeps watch
for an unrequested visible panel. AT-SPI reads the real Providers editor and
panel contents. The synthetic draft is typed with paced `wtype` after the
entry reports accessibility focus. The fixture opens and hides the panel
through its real StatusNotifierItem `Activate`, reopens it with
`magpie panel` and activates the tray again to hide it. The same main
window then contains the original draft. Injected Escape timed out on both
versions in the earlier Wayland run. [Escape diagnostics](https://github.com/inscripoem/magpie-lite/actions/runs/47022005445)

The workflow preserves per-binary logs, Sway outputs and checkpoint window
state. On a draft input failure it preserves the observed entry state and the
virtual keyboard client's protocol log. These checks cover headless Sway
interaction. Desktop-specific panel placement, first-paint timing and memory
use require separate measurements.

On a Linux machine with Sway, `wtype`, AT-SPI and the application dependencies,
run the same comparison as a regular user from the repository.

```sh
bash build/lite/experiments/linux-panel-wayland/run.sh \
  /absolute/control /absolute/candidate /absolute/bun /absolute/results
```
