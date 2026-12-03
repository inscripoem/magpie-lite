use magpie_lite_gateway::config::{
    ConfigFile, ConfigOrigin, ConfigPaths, ConfigReader, PathOptions, Platform,
};
use serde_json::json;
use std::fs;
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};

static NEXT: AtomicU64 = AtomicU64::new(0);
struct Temp(PathBuf);
impl Temp {
    fn new() -> Self {
        let p = std::env::temp_dir().join(format!(
            "magpie-config-read-{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
        fs::create_dir(&p).unwrap();
        Self(p)
    }
    fn reader(&self) -> ConfigReader {
        let p = ConfigPaths::resolve(
            &PathOptions::new(
                Platform::current(),
                self.0.join("home"),
                self.0.join("app/magpie"),
            )
            .with_var("XDG_CONFIG_HOME", self.0.join("config")),
        )
        .unwrap();
        ConfigReader::new(p)
    }
}
impl Drop for Temp {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

#[test]
fn missing_files_do_not_restore_deleted_data_or_create_directories() {
    let t = Temp::new();
    let mut reader = t.reader();
    assert_eq!(reader.settings().unwrap().origin, ConfigOrigin::Missing);
    assert!(!reader.paths.config_dir.exists());
    fs::create_dir_all(&reader.paths.config_dir).unwrap();
    fs::write(
        reader.paths.config_dir.join("plugin-auth.json.bak"),
        br#"{"old":{"key":"synthetic"}}"#,
    )
    .unwrap();
    assert_eq!(reader.plugin_auth().unwrap().origin, ConfigOrigin::Missing);
    assert!(reader
        .plugin_auth()
        .unwrap()
        .json()
        .as_object()
        .unwrap()
        .is_empty());
}

#[test]
fn raw_magpie_documents_keep_unknown_fields_numbers_and_original_bytes() {
    let t = Temp::new();
    let mut reader = t.reader();
    fs::create_dir_all(&reader.paths.config_dir).unwrap();
    let bytes = br#"{"providers":[{"id":"relay","name":"Relay","url":"https://example.invalid/v1","key":"synthetic-key","future":{"nested":[1,true,null]}}],"futureCounter":123456789012345678901234567890}"#;
    let path = reader.paths.path(ConfigFile::Providers);
    fs::write(&path, bytes).unwrap();
    let document = reader.providers().unwrap();
    assert_eq!(document.raw_bytes(), bytes);
    assert_eq!(
        document.json()["futureCounter"].to_string(),
        "123456789012345678901234567890"
    );
    assert_eq!(
        document.json()["providers"][0]["future"],
        json!({"nested":[1,true,null]})
    );
    assert!(!format!("{document:?}").contains("synthetic-key"));
    assert_eq!(fs::read(&path).unwrap(), bytes);
    assert!(!path.with_extension("json.bak").exists());
}

#[test]
fn settings_and_plugin_list_have_different_empty_file_policies() {
    let t = Temp::new();
    let mut reader = t.reader();
    fs::create_dir_all(&reader.paths.config_dir).unwrap();
    fs::write(reader.paths.path(ConfigFile::Settings), b" \n").unwrap();
    fs::write(reader.paths.path(ConfigFile::Plugins), b" \n").unwrap();
    assert_eq!(
        reader.settings().unwrap().origin,
        ConfigOrigin::EmptySettings
    );
    assert!(reader.plugins().is_err());
    assert!(reader.paths.path(ConfigFile::Plugins).exists());
}

#[test]
fn corrupt_existing_files_recover_valid_backups_without_overwriting_either() {
    let t = Temp::new();
    let mut reader = t.reader();
    fs::create_dir_all(&reader.paths.config_dir).unwrap();
    for kind in [
        ConfigFile::Settings,
        ConfigFile::Providers,
        ConfigFile::Plugins,
        ConfigFile::PluginAuth,
        ConfigFile::Logins,
    ] {
        let path = reader.paths.path(kind);
        let bak = PathBuf::from(format!("{}.bak", path.display()));
        let backup = if kind == ConfigFile::Logins {
            b"[]".as_slice()
        } else {
            b"{\"future\":true}".as_slice()
        };
        fs::write(&path, [0u8; 32]).unwrap();
        fs::write(&bak, backup).unwrap();
        let doc = reader.read(kind).unwrap();
        assert_eq!(doc.origin, ConfigOrigin::Backup);
        assert_eq!(doc.raw_bytes(), backup);
        assert_eq!(fs::read(&path).unwrap(), [0u8; 32]);
        assert_eq!(fs::read(&bak).unwrap(), backup);
    }
}

#[test]
fn io_errors_and_invalid_allow_list_never_become_empty_success() {
    let t = Temp::new();
    let mut reader = t.reader();
    fs::create_dir_all(&reader.paths.config_dir).unwrap();
    let settings = reader.paths.path(ConfigFile::Settings);
    fs::create_dir(&settings).unwrap();
    fs::write(reader.paths.config_dir.join("settings.json.bak"), b"{}").unwrap();
    assert!(reader.settings().unwrap_err().io_kind.is_some());
    fs::remove_dir(&settings).unwrap();
    fs::remove_file(reader.paths.config_dir.join("settings.json.bak")).unwrap();
    fs::write(&settings, br#"{"allowIPs":"192.0.2.1","port":3425}"#).unwrap();
    assert!(reader.settings().is_err());
    fs::write(&settings, br#"{"port":"3425"}"#).unwrap();
    assert!(reader.settings().is_err());
    fs::write(&settings, br#"{"port":4123,"futurePreference":true}"#).unwrap();
    let doc = reader.settings().unwrap();
    assert_eq!(doc.gateway_addr(None).unwrap(), "127.0.0.1:4123");
    assert_eq!(
        doc.gateway_addr(Some("127.0.0.1:0")).unwrap(),
        "127.0.0.1:0"
    );
}

#[test]
fn logins_keep_the_last_read_generation_and_missing_file_clears_it() {
    let t = Temp::new();
    let mut reader = t.reader();
    fs::create_dir_all(&reader.paths.config_dir).unwrap();
    let path = reader.paths.path(ConfigFile::Logins);
    fs::write(&path, br#"[{"agent":"codex","user":"me","auth":{"tokens":{"access_token":"synthetic"}},"future":1}]"#).unwrap();
    let first = reader.logins().unwrap();
    fs::write(&path, b"broken").unwrap();
    let retained = reader.logins().unwrap();
    assert_eq!(retained.origin, ConfigOrigin::PreviousLogins);
    assert_eq!(retained.raw_bytes(), first.raw_bytes());
    fs::remove_file(&path).unwrap();
    assert_eq!(reader.logins().unwrap().origin, ConfigOrigin::Missing);
    fs::write(&path, b"broken").unwrap();
    assert_eq!(reader.logins().unwrap().json(), &json!([]));
}

#[test]
fn bom_and_fresh_reads_follow_each_go_reader() {
    let t = Temp::new();
    let mut reader = t.reader();
    fs::create_dir_all(&reader.paths.config_dir).unwrap();
    let settings = reader.paths.path(ConfigFile::Settings);
    fs::write(&settings, b"\xef\xbb\xbf{\"port\":4000}").unwrap();
    assert_eq!(
        reader.settings().unwrap().gateway_addr(None).unwrap(),
        "127.0.0.1:4000"
    );
    fs::write(&settings, b"\xef\xbb\xbf{\"port\":5000}").unwrap();
    assert_eq!(
        reader.settings().unwrap().gateway_addr(None).unwrap(),
        "127.0.0.1:5000"
    );
    fs::write(reader.paths.path(ConfigFile::PluginAuth), b"\xef\xbb\xbf{}").unwrap();
    assert!(reader.plugin_auth().is_err());
    fs::write(
        reader.paths.path(ConfigFile::Plugins),
        b"\xef\xbb\xbf{\"plugins\":[{\"spec\":\"example\"}]}",
    )
    .unwrap();
    assert!(reader.plugins().unwrap().plugin_list().plugins.is_empty());
}

#[test]
fn backup_bom_behavior_matches_each_pinned_go_decoder() {
    let t = Temp::new();
    let mut reader = t.reader();
    fs::create_dir_all(&reader.paths.config_dir).unwrap();
    for kind in [ConfigFile::Settings, ConfigFile::Providers] {
        fs::write(reader.paths.path(kind), b"broken").unwrap();
        fs::write(
            reader.paths.config_dir.join(format!("{}.bak", kind.name())),
            b"\xef\xbb\xbf{}",
        )
        .unwrap();
    }
    assert_eq!(reader.settings().unwrap().origin, ConfigOrigin::Backup);
    assert!(reader.providers().is_err());
}
