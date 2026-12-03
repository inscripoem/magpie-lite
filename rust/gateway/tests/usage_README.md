# Local usage persistence

Product module: [`../src/usage.rs`](../src/usage.rs). It uses the original
`<Magpie config>/usage.jsonl`, with the original flat JSON field names. `noStats`
does not turn this file off. No new database or migration format is introduced.

Request integration:

```rust
let started = std::time::Instant::now();
let at = usage::now_rfc3339()?; // request start, not completion
// Serve the request, collecting its actual upstream usage and outcome.
let record = usage::UsageRecord {
    time: at,
    millis: started.elapsed().as_millis() as i64,
    // agent/provider/model/input/output/status and actual outcome go here.
    ..Default::default()
};
let persisted = store.append_best_effort(&record);
// A false result is an internal accounting warning, never a changed response.
```

`UsageStore::new(config_dir)` expects the directory containing `providers.json`.
`append` exposes errors to administrative callers. `scan` visits valid complete
lines, including probes, and reports malformed lines and unfinished tail bytes;
`load` excludes probe/MCP/search rows as Go `usage.Load` does. `totals` supplies
basic request/token counters. Fields such as `providerAccount`, `req`, `served`,
`rid`, `ep` and `session` use their original names in `UsageRecord.extra`; serde
flattens them. Unknown fields survive Rust read/write. Bodies are never captured
by this module, and callers must not insert bodies or credentials into `extra`.

Each append opens and closes the file, so later writes follow replacements and
Windows may move it between calls. Unix creation requests directories `0755`
and files `0600`, subject to the process umask, as Go does. The process-wide lock
covers open and the full write, including short-write/EINTR retries. There is no
new cross-process lock or crash-recovery protocol: multiple processes rely on
the filesystem's append semantics, as Go does. A short write followed by an
error can leave a partial tail; no repair or truncation changes existing data.

A final line without a newline is not parsed. Appending its missing newline
makes it visible on the next scan. Invalid complete JSON lines are skipped.
Read errors are returned, so an API can retain previous state rather than
report a fabricated empty history. A scan retains only one complete record at
a time; `load` returns an explicitly owned vector with no persistent cache.

Validation completed on Linux:

- Nine Rust file-contract tests pass: cache-field zeros/old records, Unicode and
  unknown fields, 96 small concurrent appends through separate store instances,
  replacement/removal/restart, incomplete tails, failures, outcome counters and
  directory/file modes under an isolated `umask 000` subprocess.
- Real Go `usage.Append` wrote two records; Rust read their complete serialized
  JSON unchanged. Rust appended a third; real Go `usage.Load` read every known
  field unchanged. Rust retained its extra future field. Both ignored the same
  malformed complete line and unfinished tail. The test sets both telemetry
  opt-outs while local records are still written.
- [`usage_bridge.py`](usage_bridge.py) rejects any change to the three actual Go
  accounting source files relative to compatibility commit
  `18ce2cf158a380e46b0d6f941343f9bf4b4901fb` before building the bridge. Other Go
  dependencies come from the current repository, not a separately archived
  checkout. The Rust test used an isolated crate with byte-identical module and
  test files because the product crate was being assembled in parallel.
- Raw interop evidence is retained locally in `tests/usage_evidence/` and
  `/workspace/scratch/lite-rust-product-usage-interop-final/`; it is not part
  of the Git handoff and may be absent in another environment. The initial
  bridge build failed before tests because CGO requested unavailable
  fontconfig. The successful builds use `CGO_ENABLED=0` and `-tags nogui`.

Reproduce after assigning the repository's small-test slot:

```sh
cargo test --offline --manifest-path rust/gateway/Cargo.toml --test usage_contract
python3 -B rust/gateway/tests/usage_bridge.py \
  --go /absolute/path/to/go --cargo /absolute/path/to/cargo \
  --out /new/private/output
```

`--manifest-path` may select an isolated crate, but the driver requires exact
copies of the product module and interop test. The Go bridge and these tests do
not start a gateway, Bun, a vendor connection or the 30-concurrency workload.

This establishes the file layer and basic counters, not complete Magpie usage
compatibility. The full summary/requests/cursor APIs, pricing, period/timezone
aggregation, native-session/shared-computer deduplication, reported-call ingest,
sync/backup integration, request-content archives and actual macOS/Windows
behavior still require their own implementation and checks. The tests exercise
cross-language sequential writers and Rust threads, not concurrent Go/Rust
process writers or crash/power-loss durability. No resource claim comes from
these functional tests.
