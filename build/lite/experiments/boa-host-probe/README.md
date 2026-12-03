# Boa 0.21.0 host probe

This isolated experiment built and ran the released `boa_engine = 0.21.0`,
then added the released `boa_runtime = 0.21.0` with its official Web APIs.
Both parse the unmodified Magpie host but fail while loading its first
`node:async_hooks` import. The installed FakeCo fixture reaches execution
and fails with `ReferenceError: process is not defined`. Bun 1.4.2 loads the
same original B6 host and locally installed fixture through `init` and
`providers` successfully. No compatible Boa host has been implemented.

The optional official runtime successfully fetches a finite UTF-8 body.
Its actual response exposes neither `body.getReader` nor `clone`, and its
global `ReadableStream` is absent. These observed boundaries prevent using
this configuration as Magpie's plugin runtime. They do not rule out writing
a larger compatible host around Boa.

The files here do not change Magpie's runtime, package, GUI or CI defaults.
The existing [read-only audit](../../../../docs/checks/2026-12-03/boa-runtime-audit.json)
examines upstream main commit `2d8a534c683d386144d202e88e642c7e09382e01`;
the executable results here concern the distinct, published 0.21.0 crates.

## Recorded builds

Linux x86-64, kernel 6.18.64, glibc 2.41; Rust 1.100.1 and Cargo 1.100.1.
The exact tools, build arguments, binary hashes and source hashes are in
[build.json](evidence/final-2026-12-03/build.json). `Cargo.lock` pins all
registry versions and checksums. Boa's parser/AST/GC and some other subcrates
resolve to 0.21.1 under the engine's published dependency ranges; the root
engine and optional runtime remain exactly 0.21.0.

The release profile uses `opt-level=2`, symbol stripping, `panic=abort`,
`debug=false`, `incremental=false`, `lto=false`, and `codegen-units=16`.
Builds used `--locked --offline --release --jobs 1` after fetching into a
private registry cache, with the target directory also private in `/dev/shm`.
The Rustfmt component is unavailable; no formatting pass is claimed.

| Component | Resolved features relevant to this probe | Executable bytes |
| --- | --- | ---: |
| Bare Boa | engine defaults disabled; resolved engine features empty | 8,174,144 |
| Official Web API variant | runtime defaults `fetch,url`, plus `reqwest-blocking`; engine `default,either,float16,xsum` through dependency feature unification | 10,683,784 |
| Bun 1.4.2 | distributed Bun executable with its built-in runtime APIs | 79,500,640 |

These are regular executable file sizes, excluding system libraries, package
installation and any future compatible host. The official variant dynamically
links OpenSSL, libcrypto, zlib and zstd in this environment; see the preserved
`*-ldd.txt` files. Its reqwest uses native TLS and the resolved default HTTP/2
and system-proxy features. No TLS, HTTP/2 or proxy compatibility was tested.

`src/main.rs` registers `ConsoleExtension` and
`FetchExtension(BlockingReqwestFetcher::default())` using the official
`boa_runtime::register`. That function also registers Timeout, Encoding,
Microtask, StructuredClone and URL extensions automatically. Their presence
is measured in the recorded global capabilities; they were not omitted.
The leading source comment describes the bare build. The optional build
adds the official APIs above, without custom Node/Bun/process shims.

## Actual compatibility boundaries

Each module is parsed, loaded, linked and evaluated separately using Boa's
official `SimpleModuleLoader`. The module loader has no registered provider
for Node built-in modules; its error is an actual file-loading rejection,
rather than a JavaScript syntax failure. We stop after a rejected phase.

| Original input | Bare and official variants |
| --- | --- |
| Current `internal/plugin/host.js` | parse accepted; load rejected for `node:async_hooks`; link/evaluation not attempted |
| B6 `host.js` | same boundary |
| B6 `opens.js` | parse accepted; load rejected for `node:path` |
| B6 `pi.js` | parse accepted; load rejected for `node:async_hooks` |
| Installed B6 FakeCo provider source | parse/load/link accepted; evaluation rejected because `process` is absent |
| Small relative ESM import, async function, Promise and top-level await fixture | all phases accepted; default export `42` |

Full errors, nested causes, source hashes and capability results are preserved
in both `functional-*/result.json` files. The current host snapshot is also
saved; its hash is
`4c085e3d048aec12e2355ab3ef209105d11fd77cd87eb10297b5663e3e0d2420`.
The exact B6 commit is `b6c843dbad7029f16d0d74a994b7c490b2299e10`.

The Bun control uses unmodified B6 host, preload and Pi sources extracted
from Git. It installs Magpie's actual checked-in FakeCo fixture source as
`@fixture/opencode-fake@1.2.3`, with an exports-only package manifest in a
fresh temporary HOME. This is a local fixture package, not a published
external provider. No source shims, fake Node modules or npm lifecycle
scripts are used. The host's actual RPC initializes one plugin, lists
`fakeco` and `fakeco#2`, returns four models and performs one loopback
`/models` call. It exits cleanly. This verifies that load path and model
hook; it does not verify per-account Chat dispatch or arbitrary plugins.
Only synthetic credentials are supplied and every vendor request is local.

The official runtime exposes the measured `Headers`, `Request`, `Response`,
TextEncoder/Decoder, URL, console, fetch, queueMicrotask, setTimeout and
structuredClone globals. In this selected build, `ReadableStream`,
AbortController/Signal, Buffer, Bun, process, WebAssembly, Intl and
URLSearchParams are `undefined`. This list describes this configuration;
for example, disabling optional engine features does not establish that
Boa could never support Intl. Node APIs and Bun's package/TypeScript loading,
shell and spawn behavior still require a compatible host implementation.
The Pi entry module's import failure means its real SDKs, workers, WASM
paths and conditional native addons have not been executed here.

`web_probe.py` serves `one-世界-two` from a loopback HTTP server, with the
two writes split inside a UTF-8 character. Both runtimes return HTTP 200
and the exact full text. The official variant reports `response.body`,
`response.body?.getReader`, `response.clone` and `ReadableStream` as
`undefined`; Bun reports an object, function, function and function.
This checks API shape and finite-body decoding, not streaming throughput,
backpressure, cancellation, TLS or clone behavior. The released runtime
source independently shows `resp.bytes()` and `Rc<Vec<u8>>` buffering;
version-specific hashes and excerpts are in
[released-runtime-source.json](evidence/final-2026-12-03/released-runtime-source.json).

## Component memory only

Three rounds rotate the order: bare/runtime/Bun, runtime/Bun/bare, then
Bun/bare/runtime. Each fresh process prints its capabilities and holds an
idle context until stdin closes. Boa's Context remains alive through
`black_box` after the wait; Bun waits on `Bun.stdin.text()` with its built-in
APIs present. There is no explicit GC. Each binary is read for its hash
before starting, so this is a warm-file-cache component measurement.

Five samples, 100 ms apart, record `/proc/PID/smaps_rollup` PSS/RSS after the
capabilities marker. Each sample checks process birth identity, executable
device/inode and absence of child processes by scanning `/proc/*/stat` PPid.
All nine processes exit 0 with empty stderr and no observed children, so
each measured process is its complete observed component tree. The Python
controller and loopback server are outside these idle component rows.

| Component | Round 1 sampled max PSS/RSS | Round 2 sampled max PSS/RSS | Round 3 sampled max PSS/RSS | Median of sampled max PSS |
| --- | ---: | ---: | ---: | ---: |
| Bare Boa | 7.343 / 8.077 MB | 7.183 / 7.918 MB | 7.323 / 8.057 MB | 7.323 MB |
| Official Web API variant | 15.044 / 15.856 MB | 15.048 / 15.860 MB | 15.044 / 15.856 MB | 15.044 MB |
| Empty Bun JS | 19.751 / 20.615 MB | 19.755 / 20.619 MB | 19.755 / 20.619 MB | 19.755 MB |

MB means 1,000,000 bytes. These are maxima of five idle samples per round,
not continuous startup or load peaks. The raw samples also retain the
process's post-exec VmHWM and thread count. The JSON readiness duration
includes launch, engine/context setup and printing capabilities; its
variable samples are retained as diagnostics, not application startup.

The official component has about 4.71 MB less median PSS than empty Bun,
while lacking the host capabilities above. Neither Boa row runs Magpie.
The binary and memory differences establish component lower bounds with
unequal APIs; they cannot predict a compatible host's final package size,
30-concurrent-request memory or savings. No Windows or macOS run was made.

An earlier sampling attempt failed before collecting any scored run because
this environment omits `/proc/PID/task/TID/children`. Its complete traceback,
zero-run result and exact old sampler are retained in `failures/`. The final
sampler's PPid scan completed all nine runs. The earlier `bare-v1-*` archive
is a distinct initial binary/source version without memory results.

## Replay and verify

From the repository root, verification reads only the frozen files and
recomputes summaries and hashes; it starts no JS process:

```sh
python3 build/lite/experiments/boa-host-probe/verify_evidence.py
```

To rebuild, use Rust/Cargo 1.100.1 and sufficient private cache/target space.
The recorded environment used roughly 0.3 GB registry/cache and 0.7 GB
target space. Set fresh directories outside the experiment, and set `BUN`
to the recorded Bun 1.4.2 executable. No user configuration is reused by the
functional or memory probes.

```sh
probe="$PWD/build/lite/experiments/boa-host-probe"
export CARGO_HOME="$(mktemp -d /dev/shm/lite-boa-cache.XXXXXX)"
export CARGO_TARGET_DIR="$(mktemp -d /dev/shm/lite-boa-target.XXXXXX)"
cargo fetch --manifest-path "$probe/Cargo.toml" --locked
cargo build --manifest-path "$probe/Cargo.toml" --locked --offline --release --jobs 1 --no-default-features
cp "$CARGO_TARGET_DIR/release/boa-host-probe" "$CARGO_TARGET_DIR/boa-bare"
cargo build --manifest-path "$probe/Cargo.toml" --locked --offline --release --jobs 1 --features official-runtime
cp "$CARGO_TARGET_DIR/release/boa-host-probe" "$CARGO_TARGET_DIR/boa-official-runtime"
run_dir="$(mktemp -d /workspace/scratch/lite-boa-replay.XXXXXX)"
python3 "$probe/probe.py" --repo "$PWD" --boa "$CARGO_TARGET_DIR/boa-bare" --bun "$BUN" --out "$run_dir/bare"
python3 "$probe/probe.py" --repo "$PWD" --boa "$CARGO_TARGET_DIR/boa-official-runtime" --bun "$BUN" --out "$run_dir/runtime"
python3 "$probe/web_probe.py" --boa "$CARGO_TARGET_DIR/boa-official-runtime" --bun "$BUN" --out "$run_dir/web"
```

The original current-host input can change as upstream advances; compare
its reported hash with the frozen snapshot or use the recorded task-base
checkout. The B6 inputs and catalog are extracted from the pinned Git
commit with explicit hashes, so that commit must exist locally. Every
probe output directory must be new. The `probe.py` negative assertions
describe the observed 0.21.0 boundaries; a future successful host is a new
outcome requiring review, rather than something this probe silently accepts.

Only in a coordinated quiet performance slot, the component sampler can be
replayed separately:

```sh
python3 "$probe/memory_probe.py" --bare "$CARGO_TARGET_DIR/boa-bare" --runtime "$CARGO_TARGET_DIR/boa-official-runtime" --bun "$BUN" --out "$run_dir/memory"
```

[summary.json](evidence/final-2026-12-03/summary.json) is derived from all 45
raw samples. The top-level `SHA256SUMS` freezes the source, lock, build
metadata, raw successful and failed results, and this explanation. No
binaries or build cache are checked into this experiment.
