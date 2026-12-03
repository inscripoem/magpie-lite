#[path = "../src/usage.rs"]
mod usage;

use serde_json::{json, Value};
use std::fs;
use std::io::Write;
use std::path::PathBuf;
use std::process::{Command, Stdio};
use usage::{UsageRecord, UsageStore};

// Kept opt-in because building Go and starting subprocesses requires the
// repository's exclusive small-test slot. The bridge guard verifies its real
// Go source against the pinned compatibility commit before compiling it.
#[test]
#[ignore = "run tests/usage_bridge.py in an assigned test slot"]
fn real_go_and_rust_share_the_same_usage_file() {
    let bridge = PathBuf::from(
        std::env::var_os("MAGPIE_LITE_USAGE_GO_BRIDGE").expect("source-guarded Go bridge"),
    );
    let home = PathBuf::from(
        std::env::var_os("MAGPIE_LITE_USAGE_INTEROP_HOME").expect("private interop HOME"),
    );
    fs::create_dir(&home).unwrap();
    let store = UsageStore::new(home.join("config/magpie"));
    let go = |action: &str, rows: Value| -> Value {
        let mut command = Command::new(&bridge);
        command
            .arg(action)
            .env_clear()
            .env("HOME", &home)
            .env("USERPROFILE", &home)
            .env("XDG_CONFIG_HOME", home.join("config"))
            .env("XDG_CACHE_HOME", home.join("cache"))
            .env("XDG_DATA_HOME", home.join("data"))
            .env("MAGPIE_NO_STATS", "1")
            .env("DO_NOT_TRACK", "1")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        #[cfg(windows)]
        {
            if let Some(root) = std::env::var_os("SystemRoot") {
                command.env("SystemRoot", root);
            }
        }
        let mut child = command.spawn().unwrap();
        child
            .stdin
            .take()
            .unwrap()
            .write_all(&serde_json::to_vec(&rows).unwrap())
            .unwrap();
        let out = child.wait_with_output().unwrap();
        assert!(
            out.status.success(),
            "{}",
            String::from_utf8_lossy(&out.stderr)
        );
        serde_json::from_slice(&out.stdout).unwrap()
    };
    let go_rows = go(
        "write",
        json!([
            {"t":"2026-12-03T11:22:33.123456789+08:00", "agent":"claude", "provider":"p", "model":"m", "in":3, "out":900, "ms":9, "status":200},
            {"t":"2026-12-03T11:22:34Z", "agent":"claude", "provider":"p", "model":"m", "in":3, "out":900,
             "cache_read":52000, "cache_write":400, "providerAccount":"测试@example.invalid", "req":"alias", "status":200}
        ]),
    );
    let loaded = store.load().unwrap();
    assert_eq!(loaded.len(), 2);
    assert_eq!(serde_json::to_value(&loaded).unwrap(), go_rows);
    fs::write(
        home.join("go-write.json"),
        serde_json::to_vec_pretty(&go_rows).unwrap(),
    )
    .unwrap();
    fs::write(
        home.join("rust-read.json"),
        serde_json::to_vec_pretty(&loaded).unwrap(),
    )
    .unwrap();
    assert_eq!(
        (
            store.totals().unwrap().input,
            store.totals().unwrap().cache_read
        ),
        (6, 52_000)
    );

    let rust = UsageRecord::from_json(br#"{"t":"2026-12-03T11:22:35.123Z","agent":"codex","provider":"p","model":"m","in":7,"out":2,"cache_read":4,"cache_write":6,"cache_write_1h":2,"reasoning":1,"status":429,"err":"rate limited","err_type":"rate_limit_error","route_id":8,"tries":2,"providerAccount":"synthetic@example.invalid","rid":"req-usage","future_field":{"kept":true}}"#).unwrap();
    store.append(&rust).unwrap();
    // A fresh store represents a process restart; it must not depend on an
    // in-memory accumulator or any Rust-specific index file.
    assert_eq!(
        UsageStore::new(home.join("config/magpie"))
            .totals()
            .unwrap()
            .calls,
        3
    );
    let reread = go("read", json!([]));
    fs::write(
        home.join("go-read.json"),
        serde_json::to_vec_pretty(&reread).unwrap(),
    )
    .unwrap();
    fs::copy(store.path(), home.join("rust-write.jsonl")).unwrap();
    let mut expected = serde_json::to_value(&rust).unwrap();
    expected.as_object_mut().unwrap().remove("future_field"); // Go ignores fields it does not know.
    assert_eq!(reread.as_array().unwrap().last().unwrap(), &expected);
    assert_eq!(
        store.load().unwrap().last().unwrap().extra["future_field"],
        json!({"kept":true})
    );

    let mut file = fs::OpenOptions::new()
        .append(true)
        .open(store.path())
        .unwrap();
    file.write_all(b"malformed\n{\"in\":1").unwrap();
    drop(file);
    assert_eq!(store.load().unwrap().len(), 3);
    assert_eq!(go("read", json!([])).as_array().unwrap().len(), 3);
    // Keep synthetic original bytes beside the source-guarded run report.
}
