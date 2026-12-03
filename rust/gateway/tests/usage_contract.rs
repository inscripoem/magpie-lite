#[path = "../src/usage.rs"]
mod usage;

use serde_json::{json, Value};
use std::collections::BTreeSet;
use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;
use usage::{UsageRecord, UsageStore, UsageTotals};

struct Home(PathBuf);
impl Home {
    fn new() -> Self {
        static NEXT: AtomicUsize = AtomicUsize::new(0);
        let path = std::env::temp_dir().join(format!(
            "magpie-usage-{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
        fs::create_dir(&path).unwrap();
        Self(path)
    }
    fn store(&self) -> UsageStore {
        UsageStore::new(&self.0)
    }
}
impl Drop for Home {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

fn record() -> UsageRecord {
    UsageRecord {
        time: "2026-12-03T11:22:33.123456789+08:00".into(),
        agent: "claude".into(),
        provider: "p".into(),
        model: "m".into(),
        input: 3,
        output: 900,
        status: 200,
        ..UsageRecord::default()
    }
}

#[test]
fn cache_fields_and_go_optional_fields_round_trip() {
    // Same two records and older missing-cache shape as upstream
    // internal/usage/cache_fields_test.go:TestRecordAlwaysCarriesCacheTokens.
    let home = Home::new();
    let store = home.store();
    store.append(&record()).unwrap();
    let mut r = record();
    r.cache_read = 52_000;
    r.cache_write = 400;
    r.extra
        .insert("providerAccount".into(), json!("测试@example.invalid"));
    r.extra
        .insert("future_field".into(), json!({"nested": [1, "kept", null]}));
    store.append(&r).unwrap();
    let mut file = fs::OpenOptions::new()
        .append(true)
        .open(store.path())
        .unwrap();
    writeln!(file, "{}", json!({"t": record().time, "agent":"claude", "provider":"p", "model":"m", "in":10, "out":5, "ms":9, "status":200})).unwrap();
    drop(file);
    let rows = store.load().unwrap();
    assert_eq!(rows.len(), 3);
    assert_eq!(rows[1], r);
    assert_eq!((rows[2].cache_read, rows[2].cache_write), (0, 0));
    let first: Value = serde_json::from_str(
        fs::read_to_string(store.path())
            .unwrap()
            .lines()
            .next()
            .unwrap(),
    )
    .unwrap();
    assert_eq!(first["cache_read"], 0);
    assert_eq!(first["cache_write"], 0);
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        assert_eq!(
            fs::metadata(store.path()).unwrap().permissions().mode() & 0o777,
            0o600
        );
    }
}

#[test]
fn incomplete_tail_and_malformed_line_wait_for_next_read() {
    let home = Home::new();
    let store = home.store();
    store.append(&record()).unwrap();
    let tail = serde_json::to_vec(&record()).unwrap();
    let mut file = fs::OpenOptions::new()
        .append(true)
        .open(store.path())
        .unwrap();
    file.write_all(b"not-json\n").unwrap();
    file.write_all(&tail).unwrap();
    drop(file);
    let mut seen = Vec::new();
    let scan = store.scan(|r| seen.push(r)).unwrap();
    assert_eq!(seen.len(), 1);
    assert_eq!(scan.malformed_lines, 1);
    assert_eq!(scan.unfinished_tail_bytes, tail.len() as u64);
    let mut file = fs::OpenOptions::new()
        .append(true)
        .open(store.path())
        .unwrap();
    file.write_all(b"\n").unwrap();
    drop(file);
    assert_eq!(store.load().unwrap().len(), 2);
}

#[test]
fn separate_store_instances_append_complete_lines_under_concurrency() {
    let home = Home::new();
    let path = Arc::new(home.0.clone());
    let handles: Vec<_> = (0..8)
        .map(|worker| {
            let path = path.clone();
            std::thread::spawn(move || {
                let store = UsageStore::new(path.as_path());
                for number in 0..12 {
                    let mut r = record();
                    r.route_id = worker * 12 + number + 1;
                    store.append(&r).unwrap();
                }
            })
        })
        .collect();
    for handle in handles {
        handle.join().unwrap();
    }
    let rows = home.store().load().unwrap();
    assert_eq!(rows.len(), 96);
    assert_eq!(
        rows.iter()
            .map(|r| r.route_id)
            .collect::<BTreeSet<_>>()
            .len(),
        96
    );
    let report = home.store().scan(|_| {}).unwrap();
    assert_eq!(report.malformed_lines, 0);
    assert_eq!(report.unfinished_tail_bytes, 0);
}

#[test]
fn appended_file_follows_replacement_removal_and_restart() {
    let home = Home::new();
    let store = home.store();
    store.append(&record()).unwrap();
    let moved = home.0.join("old.jsonl");
    fs::rename(store.path(), &moved).unwrap();
    let mut r = record();
    r.input = 7;
    store.append(&r).unwrap();
    assert_eq!(UsageStore::new(&home.0).totals().unwrap().input, 7);
    assert_eq!(fs::read_to_string(&moved).unwrap().lines().count(), 1);
    fs::remove_file(store.path()).unwrap();
    store.append(&record()).unwrap();
    assert_eq!(UsageStore::new(&home.0).totals().unwrap().input, 3);
}

#[test]
fn write_and_read_failures_are_visible_but_best_effort_does_not_panic() {
    let home = Home::new();
    let store = home.store();
    fs::create_dir(store.path()).unwrap();
    assert!(!store.append_best_effort(&record()));
    assert!(store.append(&record()).is_err());
    assert!(store.load().is_err());
    assert!(store.path().is_dir());
}

#[test]
fn cancellation_failed_handoff_and_probe_counters_match_go_rules() {
    let mut sum = UsageTotals::default();
    let mut good = record();
    good.tries = 2;
    sum.add(&good);
    let mut bad = record();
    bad.status = 429;
    bad.error = "rate limited".into();
    bad.handed_on = true;
    sum.add(&bad);
    bad.handed_on = false;
    sum.add(&bad);
    let mut canceled = record();
    canceled.status = 499;
    canceled.err_type = "agent_canceled".into();
    sum.add(&canceled);
    canceled.err_type.clear();
    canceled.error = "magpie stopped waiting".into();
    sum.add(&canceled);
    let mut probe = record();
    for kind in ["probe", "mcp", "search"] {
        probe.source = kind.into();
        sum.add(&probe);
    }
    assert_eq!(
        (sum.calls, sum.errors, sum.retried, sum.canceled),
        (4, 2, 1, 1)
    );
    assert_eq!(sum.input, 15); // billed handoff tokens are still counted
    let home = Home::new();
    home.store().append(&probe).unwrap();
    assert!(home.store().load().unwrap().is_empty());
    assert_eq!(home.store().scan(|_| {}).unwrap().complete_records, 1);
}

#[test]
fn nulls_duplicate_fields_invalid_time_and_shadowing_are_handled() {
    let row =
        UsageRecord::from_json(br#"{"in":1,"in":2,"out":null,"agent":null,"t":null}"#).unwrap();
    assert_eq!(
        (row.input, row.output, row.agent.as_str(), row.time.as_str()),
        (2, 0, "", "0001-01-01T00:00:00Z")
    );
    assert!(UsageRecord::from_json(br#"{"t":"wrong"}"#).is_err());
    assert!(UsageRecord::from_json(br#"{"t":"2026-02-29T00:00:00Z"}"#).is_err());
    let home = Home::new();
    let mut r = record();
    r.extra.insert("in".into(), json!(1000));
    assert!(home.store().append(&r).is_err());
    assert!(!home.store().path().exists());
}

#[test]
fn zero_time_is_filled_and_nested_config_folder_is_created() {
    let home = Home::new();
    let store = UsageStore::new(home.0.join(Path::new("config/magpie")));
    store.append(&UsageRecord::default()).unwrap();
    let loaded = store.load().unwrap();
    assert_eq!(loaded.len(), 1);
    assert_ne!(loaded[0].time, "0001-01-01T00:00:00Z");
    assert!(loaded[0].time.ends_with('Z'));
}

#[cfg(unix)]
#[test]
fn nested_directory_permissions_match_go() {
    use std::os::unix::fs::PermissionsExt;
    if std::env::var_os("MAGPIE_USAGE_UMASK_CHILD").is_none() {
        // umask is process-wide; change it only in a fresh test subprocess.
        // At umask 000 this fails if DirBuilder's default 0777 is used.
        let out = std::process::Command::new("sh")
            .args([
                "-c",
                "umask 000; exec \"$1\" --exact nested_directory_permissions_match_go --nocapture",
                "usage-permissions",
            ])
            .arg(std::env::current_exe().unwrap())
            .env("MAGPIE_USAGE_UMASK_CHILD", "1")
            .output()
            .unwrap();
        assert!(
            out.status.success(),
            "{}{}",
            String::from_utf8_lossy(&out.stdout),
            String::from_utf8_lossy(&out.stderr)
        );
        return;
    }
    let home = Home::new();
    let config = home.0.join("config/magpie");
    let store = UsageStore::new(&config);
    store.append(&record()).unwrap();
    for directory in [&config, &home.0.join("config")] {
        assert_eq!(
            fs::metadata(directory).unwrap().permissions().mode() & 0o777,
            0o755
        );
    }
    assert_eq!(
        fs::metadata(store.path()).unwrap().permissions().mode() & 0o777,
        0o600
    );
}
