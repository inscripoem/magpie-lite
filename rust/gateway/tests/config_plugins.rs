use magpie_lite_gateway::config::{
    is_plugin_path, without_url_user, ConfigFile, ConfigPaths, ConfigReader, PathOptions, Platform,
};
use std::fs;
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};

static NEXT: AtomicU64 = AtomicU64::new(0);
struct Temp(PathBuf);
impl Temp {
    fn new() -> Self {
        let p = std::env::temp_dir().join(format!(
            "magpie-config-plugins-{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
        fs::create_dir(&p).unwrap();
        Self(p)
    }
}
impl Drop for Temp {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

#[test]
fn installed_scoped_versioned_git_and_local_plugins_resolve_without_fixture_paths() {
    let t = Temp::new();
    let paths = ConfigPaths::resolve(
        &PathOptions::new(
            Platform::current(),
            t.0.join("home"),
            t.0.join("app/magpie"),
        )
        .with_var("XDG_CONFIG_HOME", t.0.join("config")),
    )
    .unwrap();
    fs::create_dir_all(paths.plugin_dir()).unwrap();
    fs::write(paths.plugin_dir().join("package.json"),br#"{"dependencies":{"@vendor/plugin":"github:owner/actual#main","another":"git+https://old-user@example.invalid/org/another.git#v1"}}"#).unwrap();
    assert_eq!(
        paths.plugin_target("@scope/plugin@1.2.3").unwrap(),
        paths.plugin_dir().join("node_modules/@scope/plugin")
    );
    assert_eq!(
        paths.plugin_target("package@latest").unwrap(),
        paths.plugin_dir().join("node_modules/package")
    );
    assert_eq!(
        paths.plugin_target("github:owner/actual#main").unwrap(),
        paths.plugin_dir().join("node_modules/@vendor/plugin")
    );
    assert_eq!(
        paths
            .plugin_target("git+https://example.invalid/org/another.git#v1")
            .unwrap(),
        paths.plugin_dir().join("node_modules/another")
    );
    assert_eq!(
        paths
            .plugin_target_at("../local/index.js", &t.0.join("work"))
            .unwrap(),
        t.0.join("local/index.js")
    );
    assert_eq!(
        paths
            .plugin_target_at(&format!("file://{}", t.0.join("local").display()), &t.0)
            .unwrap(),
        t.0.join("local")
    );
    for spec in [
        "file:///a",
        "./a",
        "../a",
        "/a",
        r"\server\share",
        r"D:\plugins\a",
    ] {
        assert!(is_plugin_path(spec), "{spec}");
    }
    assert!(!is_plugin_path("@vendor/plugin@2"));
}

#[test]
fn plugin_list_keeps_options_preference_order_and_disabled_entries() {
    let t = Temp::new();
    let paths = ConfigPaths::resolve(
        &PathOptions::new(
            Platform::current(),
            t.0.join("home"),
            t.0.join("app/magpie"),
        )
        .with_var("XDG_CONFIG_HOME", t.0.join("config")),
    )
    .unwrap();
    fs::create_dir_all(&paths.config_dir).unwrap();
    let raw=br#"{"plugins":[{"spec":"@vendor/one@2","options":{"future":{"flag":true}},"autoUpdate":"off","unknown":1},{"spec":"other","off":true},{"spec":"./local.mjs"}],"prefer":{"provider":"@vendor/one@2"},"config":{"provider":{"provider":{"project":"synthetic"}}},"future":true}"#;
    fs::write(paths.path(ConfigFile::Plugins), raw).unwrap();
    let mut reader = ConfigReader::new(paths.clone());
    let doc = reader.plugins().unwrap();
    let list = doc.plugin_list();
    assert_eq!(list.plugins.len(), 3);
    assert_eq!(
        list.enabled().map(|p| p.spec.as_str()).collect::<Vec<_>>(),
        vec!["@vendor/one@2", "./local.mjs"]
    );
    assert_eq!(
        list.plugins[0].options.as_ref().unwrap()["future"]["flag"],
        true
    );
    assert_eq!(list.plugins[0].auto_update, "off");
    assert_eq!(list.prefer["provider"], "@vendor/one@2");
    assert_eq!(doc.raw_bytes(), raw);
    assert_eq!(doc.json()["future"], true);
    assert_eq!(list.enabled_targets(&paths).unwrap().len(), 2);
    assert_eq!(
        without_url_user("git+https://synthetic-token@example.invalid/repo#v1"),
        "git+https://example.invalid/repo#v1"
    );
    assert_eq!(
        without_url_user("git+ssh://git@example.invalid/repo"),
        "git+ssh://git@example.invalid/repo"
    );
}

#[test]
fn pinned_go_partial_list_fixture_preserves_the_successful_fields() {
    // Exact valid-JSON/type-error fixture from upstream 18ce2cf1,
    // internal/plugin/store_test.go: TestLoadKeepsWhatAPartialFileGave.
    let raw = br#"{"plugins":[{"spec":"a"},{"spec":"b","off":"yes"}],"config":{"k":1}}"#;
    let t = Temp::new();
    let paths = ConfigPaths::resolve(
        &PathOptions::new(
            Platform::current(),
            t.0.join("home"),
            t.0.join("app/magpie"),
        )
        .with_var("XDG_CONFIG_HOME", t.0.join("config")),
    )
    .unwrap();
    fs::create_dir_all(&paths.config_dir).unwrap();
    fs::write(paths.path(ConfigFile::Plugins), raw).unwrap();
    let mut reader = ConfigReader::new(paths);
    let doc = reader.plugins().unwrap();
    let list = doc.plugin_list();
    assert_eq!(list.plugins.len(), 2);
    assert_eq!(list.plugins[1].spec, "b");
    assert!(!list.plugins[1].off);
    assert_eq!(list.config.as_ref().unwrap()["k"], 1);
    assert_eq!(doc.raw_bytes(), raw);
}
