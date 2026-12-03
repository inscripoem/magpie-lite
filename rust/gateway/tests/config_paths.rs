use magpie_lite_gateway::config::{ConfigFile, ConfigPaths, PathOptions, Platform};
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};

static NEXT: AtomicU64 = AtomicU64::new(0);
struct Temp(PathBuf);
impl Temp {
    fn new() -> Self {
        let path = std::env::temp_dir().join(format!(
            "magpie-config-paths-{}-{}",
            std::process::id(),
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
        fs::create_dir(&path).unwrap();
        Self(path)
    }
}
impl Drop for Temp {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

#[test]
fn installed_paths_match_magpie_on_all_three_platforms() {
    for os in [Platform::Linux, Platform::MacOS] {
        let paths =
            ConfigPaths::resolve(&PathOptions::new(os, "/users/alice", "/opt/magpie/magpie"))
                .unwrap();
        assert_eq!(paths.config_dir, Path::new("/users/alice/.config/magpie"));
        assert_eq!(paths.cache_dir, Path::new("/users/alice/.cache/magpie"));
        assert_eq!(
            paths.path(ConfigFile::PluginAuth),
            Path::new("/users/alice/.config/magpie/plugin-auth.json")
        );
        assert_eq!(
            paths.runtimes_dir,
            if os == Platform::Linux {
                PathBuf::from("/users/alice/.config/magpie/runtimes")
            } else {
                paths.cache_dir.clone()
            }
        );
        assert!(!paths.portable);
    }
    let windows = ConfigPaths::resolve(
        &PathOptions::new(
            Platform::Windows,
            r"C:\Users\Alice",
            r"C:\Apps\Magpie\magpie.exe",
        )
        .with_var("APPDATA", r"D:\Roaming")
        .with_var("LOCALAPPDATA", r"D:\Local"),
    )
    .unwrap();
    assert_eq!(
        windows.config_dir,
        Path::new(r"C:\Users\Alice\.config\magpie")
    );
    assert_eq!(windows.logs_dir, Path::new(r"D:\Local\magpie\logs"));
    assert_eq!(
        windows.cache_dir,
        Path::new(r"C:\Users\Alice\.cache\magpie")
    );
    assert!(windows.webview_dir.is_none());
}

#[test]
fn only_rooted_xdg_overrides_are_used() {
    let options = PathOptions::new(Platform::Linux, "/users/alice", "/opt/magpie/magpie")
        .with_var("XDG_CONFIG_HOME", "relative")
        .with_var("XDG_CACHE_HOME", "~/cache");
    let paths = ConfigPaths::resolve(&options).unwrap();
    assert_eq!(paths.config_dir, Path::new("/users/alice/.config/magpie"));
    let paths = ConfigPaths::resolve(
        &options
            .with_var("XDG_CONFIG_HOME", "/config")
            .with_var("XDG_CACHE_HOME", "/cache")
            .with_var("XDG_STATE_HOME", "/state"),
    )
    .unwrap();
    assert_eq!(paths.config_dir, Path::new("/config/magpie"));
    assert_eq!(paths.cache_dir, Path::new("/cache/magpie"));
    assert_eq!(paths.logs_dir, Path::new("/state/magpie"));
    let windows = ConfigPaths::resolve(
        &PathOptions::new(Platform::Windows, r"C:\Users\Alice", r"C:\Apps\magpie.exe")
            .with_var("XDG_CONFIG_HOME", r"\config"),
    )
    .unwrap();
    assert_eq!(windows.config_dir, Path::new(r"\config\magpie"));
    assert!(ConfigPaths::resolve(&PathOptions::new(
        Platform::Linux,
        "relative",
        "/bin/magpie"
    ))
    .is_err());
}

#[test]
fn portable_marker_is_read_only_and_does_not_need_an_existing_data_folder() {
    let temp = Temp::new();
    let exe = temp.0.join("magpie");
    fs::write(&exe, b"test executable").unwrap();
    fs::write(temp.0.join(".portable"), b"").unwrap();
    let paths = ConfigPaths::resolve(&PathOptions::new(
        Platform::current(),
        temp.0.join("home"),
        &exe,
    ))
    .unwrap();
    assert!(paths.portable);
    assert_eq!(paths.config_dir, temp.0.join("data"));
    assert_eq!(paths.cache_dir, temp.0.join("data/cache"));
    assert_eq!(paths.logs_dir, temp.0.join("data/logs"));
    assert_eq!(paths.webview_dir, Some(temp.0.join("data/webview2")));
    assert!(!paths.config_dir.exists());
}

#[test]
fn shared_and_moved_data_folders_follow_the_existing_data_decision() {
    let temp = Temp::new();
    let home = temp.0.join("home");
    let downloads = home.join("Downloads");
    fs::create_dir_all(downloads.join("data")).unwrap();
    let options = PathOptions::new(Platform::current(), &home, downloads.join("magpie"));
    assert!(!ConfigPaths::resolve(&options).unwrap().portable);
    fs::write(downloads.join("data/settings.json"), b"{}").unwrap();
    assert!(ConfigPaths::resolve(&options).unwrap().portable);
    fs::create_dir_all(home.join(".config/magpie")).unwrap();
    fs::write(home.join(".config/magpie/providers.json"), b"{}").unwrap();
    assert!(!ConfigPaths::resolve(&options).unwrap().portable);
    let moved = temp.0.join("moved-downloads");
    fs::create_dir_all(moved.join("data")).unwrap();
    fs::write(moved.join("data/settings.json"), b"{}").unwrap();
    let mut options = PathOptions::new(Platform::current(), &home, moved.join("magpie"));
    options.user_folders.push(moved.clone());
    assert_eq!(
        ConfigPaths::resolve(&options).unwrap().config_dir,
        moved.join("data")
    );
}

#[cfg(unix)]
#[test]
fn executable_symlinks_app_bundles_and_appimage_mounts_resolve_beside_the_real_app() {
    use std::os::unix::fs::symlink;
    let temp = Temp::new();
    let real = temp.0.join("real");
    fs::create_dir_all(real.join("data")).unwrap();
    fs::write(real.join("magpie"), b"test").unwrap();
    symlink(real.join("magpie"), temp.0.join("link")).unwrap();
    let options = PathOptions::new(Platform::Linux, temp.0.join("home"), temp.0.join("link"));
    assert_eq!(
        ConfigPaths::resolve(&options).unwrap().config_dir,
        real.join("data")
    );
    fs::write(temp.0.join(".portable"), b"").unwrap();
    let app = PathOptions::new(
        Platform::MacOS,
        temp.0.join("home"),
        temp.0.join("Magpie.app/Contents/MacOS/magpie"),
    );
    assert_eq!(
        ConfigPaths::resolve(&app).unwrap().config_dir,
        temp.0.join("data")
    );
    let appimage = PathOptions::new(
        Platform::Linux,
        temp.0.join("home"),
        "/mount/magpie/usr/bin/magpie",
    )
    .with_var("APPDIR", "/mount/magpie")
    .with_var("APPIMAGE", temp.0.join("Magpie.AppImage"));
    assert_eq!(
        ConfigPaths::resolve(&appimage).unwrap().config_dir,
        temp.0.join("data")
    );
    let inherited = appimage.with_var("APPDIR", "/another/mount");
    assert!(!ConfigPaths::resolve(&inherited).unwrap().portable);
}
