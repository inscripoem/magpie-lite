# Providers UI budget evidence

The two Linux runs used original Magpie binary SHA-256 `cc62fb1c0b181a79829983bd2a15471bb29d0c83fcc78ea34360fc707543dfd2` from upstream `f2bc054267f7e2ea024f1b327b09e99059d20f5c`, Bun 1.4.2, an isolated home and the checkout's FakeCo and alternate provider fixtures. Each visible 1000×630 window loaded the real Providers API. XTEST selected a second synthetic FakeCo account and pressed Switch account. A separate authenticated API session confirmed the new active account, and the original editor URI returned Providers HTML.

| UI process tree | Idle PSS | Idle RSS | After-switch PSS | After-switch RSS |
| --- | ---: | ---: | ---: | ---: |
| Python/Tk | 27.329 MiB | 31.695 MiB | 27.554 MiB | 31.926 MiB |
| Tclsh/Tk with in-process C curl and json-c | 15.974 MiB | 17.137 MiB | 15.927 MiB | 17.211 MiB |

Each phase contains six raw samples. Xvfb is recorded separately. The table covers the visible roster with the original Go API. The later 30-concurrency Linux prototype combines this roster with a Rust gateway and the original Bun plugin host. [C/Tk raw data](evidence/c-tk/result.json) · [Python/Tk raw data](evidence/python-tk/result.json) · [Rust prototype](../../../../docs/benchmarks/2026-12-03-linux/rust-native-roster/README.md)

## Replay

Use Debian-style Tcl/Tk 8.6, json-c and libcurl shared libraries, the curl headers, a C compiler, Python with tkinter for the control, and Xvfb. The report records the original binary digest. Supply a prebuilt copy of that binary and the original Bun 1.4.2 executable. The test installs the provider fixtures from the supplied repository inside a disposable home, starts a private Xvfb and uses an ephemeral loopback login.

```sh
export MAGPIE_LITE_REPO=/absolute/path/to/magpie-lite
MAGPIE=/absolute/path/to/original-magpie
BUN=/absolute/path/to/bun
XVFB=/absolute/path/to/Xvfb

# From this evidence directory
evidence_dir=$PWD
sha256sum -c SHA256SUMS
(cd "$MAGPIE_LITE_REPO" && sha256sum -c "$evidence_dir/REPO_INPUTS.sha256")
bash native/build.sh
python3 -B harness/run.py "$MAGPIE" --bun "$BUN" --xvfb "$XVFB" \
  --out c-tk-replay --ui-executable "$PWD/native/wish-probe" --ui-budget
python3 -B harness/run.py "$MAGPIE" --bun "$BUN" --xvfb "$XVFB" \
  --out python-tk-replay --ui-budget
```

The C and Tcl sources match the measured widget. The runner copy parameterizes the repository and display executable paths. Build outputs and the original Magpie and Bun binaries come from the local replay machine. The included traces and results are the original measured JSON files. They contain synthetic account labels only.

The native roster can copy `/?view=providers&edit=<id>` on the temporary fixture origin. Production window handoff, the original plugin WebView and other screens remain integration work. The fixture origin expires on exit.
