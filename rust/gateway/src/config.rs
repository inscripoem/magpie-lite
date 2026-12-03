//! Read Magpie's existing configuration without creating or rewriting files.
//!
//! Paths and recovery policy follow upstream 18ce2cf158a380e46b0d6f941343f9bf4b4901fb.
//! Documents retain the original JSON (including unknown fields and precise
//! numbers). Effective settings normalization belongs to its consumer; a failed
//! checked read must never be treated as an empty allow list or configuration.

use serde::de::DeserializeOwned;
use serde_json::{Map, Value};
use std::collections::{BTreeMap, HashMap};
use std::ffi::OsString;
use std::fmt;
use std::fs;
use std::io;
use std::path::{Component, Path, PathBuf};
use std::sync::Arc;

pub const UPSTREAM_CONFIG_REVISION: &str = "18ce2cf158a380e46b0d6f941343f9bf4b4901fb";
pub const DEFAULT_PORT: u16 = 3425;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Platform {
    Linux,
    MacOS,
    Windows,
}

impl Platform {
    pub fn current() -> Self {
        if cfg!(windows) {
            Self::Windows
        } else if cfg!(target_os = "macos") {
            Self::MacOS
        } else {
            Self::Linux
        }
    }
}

/// Explicit environment input also permits tests without changing process HOME.
#[derive(Clone, Debug)]
pub struct PathOptions {
    pub platform: Platform,
    pub executable: Option<PathBuf>,
    pub cwd: PathBuf,
    pub variables: BTreeMap<String, OsString>,
    /// OS-known moved Downloads/Desktop/Documents, belonging to this profile.
    pub user_folders: Vec<PathBuf>,
}

impl PathOptions {
    pub fn capture() -> io::Result<Self> {
        let mut options = Self {
            platform: Platform::current(),
            executable: std::env::current_exe().ok(),
            cwd: std::env::current_dir()?,
            variables: BTreeMap::new(),
            user_folders: Vec::new(),
        };
        for key in [
            "HOME",
            "USERPROFILE",
            "XDG_CONFIG_HOME",
            "XDG_CACHE_HOME",
            "XDG_STATE_HOME",
            "APPDATA",
            "LOCALAPPDATA",
            "APPIMAGE",
            "APPDIR",
        ] {
            if let Some(value) = std::env::var_os(key) {
                options.variables.insert(key.into(), value);
            }
        }
        options.user_folders = native_user_folders(&options);
        Ok(options)
    }

    pub fn new(
        platform: Platform,
        home: impl Into<PathBuf>,
        executable: impl Into<PathBuf>,
    ) -> Self {
        let mut variables = BTreeMap::new();
        variables.insert(
            if platform == Platform::Windows {
                "USERPROFILE"
            } else {
                "HOME"
            }
            .into(),
            home.into().into_os_string(),
        );
        Self {
            platform,
            executable: Some(executable.into()),
            cwd: PathBuf::from(if platform == Platform::Windows {
                "C:\\"
            } else {
                "/"
            }),
            variables,
            user_folders: Vec::new(),
        }
    }

    pub fn with_var(mut self, key: impl Into<String>, value: impl Into<OsString>) -> Self {
        self.variables.insert(key.into(), value.into());
        self
    }

    fn var(&self, name: &str) -> Option<PathBuf> {
        self.variables
            .get(name)
            .filter(|v| !v.is_empty())
            .map(PathBuf::from)
    }
    fn rooted_var(&self, name: &str) -> Option<PathBuf> {
        self.var(name).filter(|p| rooted(self.platform, p))
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ConfigPaths {
    pub config_dir: PathBuf,
    pub cache_dir: PathBuf,
    pub runtimes_dir: PathBuf,
    pub logs_dir: PathBuf,
    /// None preserves the installed WebView2 default, rather than inventing a profile.
    pub webview_dir: Option<PathBuf>,
    pub portable: bool,
    pub platform: Platform,
}

impl ConfigPaths {
    pub fn discover() -> Result<Self, ConfigError> {
        Self::resolve(&PathOptions::capture().map_err(|e| ConfigError::io(None, e))?)
    }

    pub fn resolve(options: &PathOptions) -> Result<Self, ConfigError> {
        let os = options.platform;
        let home_key = if os == Platform::Windows {
            "USERPROFILE"
        } else {
            "HOME"
        };
        let home = options
            .rooted_var(home_key)
            .ok_or_else(|| ConfigError::environment(home_key))?;
        let installed = options
            .rooted_var("XDG_CONFIG_HOME")
            .unwrap_or_else(|| join(os, &home, ".config"));
        let installed = join(os, &installed, "magpie");
        let portable_dir = options.executable.as_ref().and_then(|exe| {
            let exe = fs::canonicalize(exe)
                .ok()
                .map(|p| windows_unverbatim(os, p))
                .unwrap_or_else(|| exe.clone());
            let mut base = parent(os, &exe);
            if os == Platform::Linux {
                if let (Some(image), Some(mount)) =
                    (options.var("APPIMAGE"), options.rooted_var("APPDIR"))
                {
                    if within(&exe, &mount) {
                        base = parent(os, &image);
                    }
                }
            }
            if file_name(os, &base) == "MacOS" {
                let contents = parent(os, &base);
                let app = parent(os, &contents);
                if file_name(os, &contents) == "Contents"
                    && file_name(os, &app).to_ascii_lowercase().ends_with(".app")
                {
                    base = parent(os, &app);
                }
            }
            let data = join(os, &base, "data");
            if non_directory(&join(os, &base, ".portable")) {
                return Some(absolute(os, &data, &options.cwd));
            }
            if !fs::metadata(&data).map(|m| m.is_dir()).unwrap_or(false) {
                return None;
            }
            let mut shared = vec![home.clone()];
            for kind in ["Downloads", "Desktop", "Documents"] {
                shared.push(join(os, &home, kind));
            }
            if os == Platform::MacOS {
                shared.extend([
                    PathBuf::from("/Applications"),
                    join(os, &home, "Applications"),
                ]);
            }
            let common = shared.iter().any(|p| same_path(os, &base, p));
            let moved = options.user_folders.iter().any(|p| same_path(os, &base, p));
            if (common && (!has_magpie_files(os, &data) || has_magpie_files(os, &installed)))
                || (moved && !has_magpie_files(os, &data))
            {
                return None;
            }
            Some(absolute(os, &data, &options.cwd))
        });
        let portable = portable_dir.is_some();
        let config_dir = portable_dir.unwrap_or(installed);
        let cache_dir = if portable {
            join(os, &config_dir, "cache")
        } else {
            join(
                os,
                &options
                    .rooted_var("XDG_CACHE_HOME")
                    .unwrap_or_else(|| join(os, &home, ".cache")),
                "magpie",
            )
        };
        let runtimes_dir = if os == Platform::Linux && !portable {
            join(os, &config_dir, "runtimes")
        } else {
            cache_dir.clone()
        };
        let logs_dir = if portable {
            join(os, &config_dir, "logs")
        } else {
            match os {
                Platform::MacOS => join(os, &home, "Library/Logs/magpie"),
                Platform::Windows => join(
                    os,
                    &options
                        .rooted_var("LOCALAPPDATA")
                        .unwrap_or_else(|| join(os, &home, "AppData/Local")),
                    "magpie/logs",
                ),
                Platform::Linux => join(
                    os,
                    &options
                        .rooted_var("XDG_STATE_HOME")
                        .unwrap_or_else(|| join(os, &home, ".local/state")),
                    "magpie",
                ),
            }
        };
        let webview_dir = if portable {
            Some(join(os, &config_dir, "webview2"))
        } else if os == Platform::Windows {
            options
                .executable
                .as_ref()
                .and_then(|exe| {
                    fs::read_to_string(join(os, &parent(os, exe), "webview-profile")).ok()
                })
                .map(|s| PathBuf::from(s.trim()))
                .filter(|p| rooted(os, p))
        } else {
            None
        };
        Ok(Self {
            config_dir,
            cache_dir,
            runtimes_dir,
            logs_dir,
            webview_dir,
            portable,
            platform: os,
        })
    }

    pub fn path(&self, file: ConfigFile) -> PathBuf {
        join(self.platform, &self.config_dir, file.name())
    }
    pub fn plugin_dir(&self) -> PathBuf {
        join(self.platform, &self.config_dir, "plugins")
    }

    /// Go plugin.Target: local paths resolve against the current working directory.
    pub fn plugin_target(&self, spec: &str) -> Result<PathBuf, ConfigError> {
        let cwd = std::env::current_dir().map_err(|e| ConfigError::io(None, e))?;
        self.plugin_target_at(spec, &cwd)
    }

    pub fn plugin_target_at(&self, spec: &str, cwd: &Path) -> Result<PathBuf, ConfigError> {
        if is_plugin_path(spec) {
            return Ok(absolute(
                self.platform,
                Path::new(spec.strip_prefix("file://").unwrap_or(spec)),
                cwd,
            ));
        }
        let mut name = spec.to_owned();
        if is_git_spec(spec) {
            name = without_url_user(spec);
            // Bun records the git spec under the package's declared name.
            if let Ok(bytes) = fs::read(join(self.platform, &self.plugin_dir(), "package.json")) {
                if let Ok(value) = serde_json::from_slice::<Value>(&bytes) {
                    if let Some(deps) = value.get("dependencies").and_then(Value::as_object) {
                        if let Some((key, _)) = deps.iter().find(|(_, v)| {
                            v.as_str()
                                .map(|s| without_url_user(s) == name)
                                .unwrap_or(false)
                        }) {
                            name = key.clone();
                        }
                    }
                }
            }
        } else if let Some(at) = name.rfind('@').filter(|at| *at > 0) {
            name.truncate(at);
        }
        Ok(join(
            self.platform,
            &join(self.platform, &self.plugin_dir(), "node_modules"),
            &name,
        ))
    }
}

#[derive(Clone, Copy, Debug, Hash, PartialEq, Eq)]
pub enum ConfigFile {
    Settings,
    Providers,
    Plugins,
    PluginAuth,
    Logins,
}
impl ConfigFile {
    pub fn name(self) -> &'static str {
        match self {
            Self::Settings => "settings.json",
            Self::Providers => "providers.json",
            Self::Plugins => "plugins.json",
            Self::PluginAuth => "plugin-auth.json",
            Self::Logins => "logins.json",
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum ConfigOrigin {
    Primary,
    Backup,
    Missing,
    EmptySettings,
    PreviousLogins,
}

/// Debug deliberately omits JSON and credentials. Clones share immutable data.
#[derive(Clone)]
pub struct ConfigDocument {
    pub file: ConfigFile,
    pub origin: ConfigOrigin,
    raw: Arc<[u8]>,
    value: Arc<Value>,
}
impl fmt::Debug for ConfigDocument {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("ConfigDocument")
            .field("file", &self.file)
            .field("origin", &self.origin)
            .field("bytes", &self.raw.len())
            .finish()
    }
}
impl ConfigDocument {
    pub fn json(&self) -> &Value {
        &self.value
    }
    pub fn raw_bytes(&self) -> &[u8] {
        &self.raw
    }
    pub fn decode<T: DeserializeOwned>(&self) -> Result<T, ConfigError> {
        serde_json::from_value((*self.value).clone())
            .map_err(|_| ConfigError::invalid(None, "configuration fields have incompatible types"))
    }
    /// Match settings.SavedAddr; MAGPIE_ADDR is an explicit caller override.
    pub fn gateway_addr(&self, override_addr: Option<&str>) -> Result<String, ConfigError> {
        if let Some(addr) = override_addr.filter(|s| !s.is_empty()) {
            return Ok(addr.into());
        }
        let port = match self.value.get("port") {
            None | Some(Value::Null) => 0,
            Some(v) => v
                .as_i64()
                .ok_or_else(|| ConfigError::invalid(None, "settings port must be an integer"))?,
        };
        Ok(format!(
            "127.0.0.1:{}",
            if (1024..=65535).contains(&port) {
                port as u16
            } else {
                DEFAULT_PORT
            }
        ))
    }
    /// Effective Go List decoding; raw JSON and unknown fields stay in this document.
    pub fn plugin_list(&self) -> PluginList {
        if self.raw.starts_with(b"\xef\xbb\xbf") {
            return PluginList::default();
        }
        let mut plugins: Vec<PluginEntry> = self
            .value
            .get("plugins")
            .and_then(Value::as_array)
            .map(|items| {
                items
                    .iter()
                    .map(|v| PluginEntry {
                        spec: v.get("spec").and_then(Value::as_str).unwrap_or("").into(),
                        off: v.get("off").and_then(Value::as_bool).unwrap_or(false),
                        options: v.get("options").filter(|v| v.is_object()).cloned(),
                        auto_update: v
                            .get("autoUpdate")
                            .and_then(Value::as_str)
                            .unwrap_or("")
                            .into(),
                    })
                    .collect()
            })
            .unwrap_or_default();
        if plugins.iter().any(|p| without_url_user(&p.spec) != p.spec) {
            let mut seen = std::collections::HashSet::new();
            plugins.retain_mut(|p| {
                p.spec = without_url_user(&p.spec);
                seen.insert(p.spec.clone())
            });
        }
        let prefer = self
            .value
            .get("prefer")
            .and_then(Value::as_object)
            .map(|m| {
                m.iter()
                    .map(|(k, v)| (k.clone(), without_url_user(v.as_str().unwrap_or(""))))
                    .collect()
            })
            .unwrap_or_default();
        PluginList {
            plugins,
            config: self.value.get("config").filter(|v| v.is_object()).cloned(),
            prefer,
        }
    }
}

#[derive(Clone, Default, PartialEq)]
pub struct PluginEntry {
    pub spec: String,
    pub off: bool,
    pub options: Option<Value>,
    pub auto_update: String,
}
#[derive(Clone, Default, PartialEq)]
pub struct PluginList {
    pub plugins: Vec<PluginEntry>,
    pub config: Option<Value>,
    pub prefer: BTreeMap<String, String>,
}
impl PluginList {
    pub fn enabled(&self) -> impl Iterator<Item = &PluginEntry> {
        self.plugins.iter().filter(|p| !p.off)
    }
    pub fn enabled_targets(&self, paths: &ConfigPaths) -> Result<Vec<PathBuf>, ConfigError> {
        self.enabled()
            .map(|p| paths.plugin_target(&p.spec))
            .collect()
    }
}

/// Reads fresh bytes, reusing successful parses. There are no write operations.
pub struct ConfigReader {
    pub paths: ConfigPaths,
    cache: HashMap<ConfigFile, ConfigDocument>,
}
impl ConfigReader {
    pub fn new(paths: ConfigPaths) -> Self {
        Self {
            paths,
            cache: HashMap::new(),
        }
    }
    pub fn settings(&mut self) -> Result<ConfigDocument, ConfigError> {
        self.read(ConfigFile::Settings)
    }
    pub fn providers(&mut self) -> Result<ConfigDocument, ConfigError> {
        self.read(ConfigFile::Providers)
    }
    pub fn plugins(&mut self) -> Result<ConfigDocument, ConfigError> {
        self.read(ConfigFile::Plugins)
    }
    pub fn plugin_auth(&mut self) -> Result<ConfigDocument, ConfigError> {
        self.read(ConfigFile::PluginAuth)
    }
    pub fn logins(&mut self) -> Result<ConfigDocument, ConfigError> {
        self.read(ConfigFile::Logins)
    }

    pub fn read(&mut self, file: ConfigFile) -> Result<ConfigDocument, ConfigError> {
        let path = self.paths.path(file);
        let bytes = match fs::read(&path) {
            Ok(bytes) => bytes,
            Err(e) if e.kind() == io::ErrorKind::NotFound => {
                let doc = document(file, ConfigOrigin::Missing, Vec::new(), empty_value(file));
                self.cache.insert(file, doc.clone());
                return Ok(doc);
            }
            Err(e) => {
                if file == ConfigFile::Logins {
                    return self.recover(file, &path, None);
                }
                return Err(ConfigError::io(Some(path), e));
            }
        };
        if let Some(previous) = self.cache.get(&file) {
            if previous.origin == ConfigOrigin::Primary && previous.raw_bytes() == bytes {
                return Ok(previous.clone());
            }
        }
        match parse(file, &bytes) {
            Ok(value) => {
                let doc = document(file, ConfigOrigin::Primary, bytes, value);
                self.cache.insert(file, doc.clone());
                Ok(doc)
            }
            Err(()) => self.recover(file, &path, Some(bytes)),
        }
    }

    fn recover(
        &mut self,
        file: ConfigFile,
        path: &Path,
        bad: Option<Vec<u8>>,
    ) -> Result<ConfigDocument, ConfigError> {
        if file == ConfigFile::Logins {
            if let Some(previous) = self.cache.get(&file) {
                let mut doc = previous.clone();
                doc.origin = ConfigOrigin::PreviousLogins;
                return Ok(doc);
            }
        }
        let mut bak = path.as_os_str().to_os_string();
        bak.push(".bak");
        if let Ok(bytes) = fs::read(PathBuf::from(bak)) {
            // provider.read validates the backup with BOM support, then
            // unmarshals its original bytes without stripping the BOM.
            // Preserve that pinned behavior instead of reading a different
            // generation than the original application would.
            let parsed = if file == ConfigFile::Providers && bytes.starts_with(b"\xef\xbb\xbf") {
                Err(())
            } else {
                parse(file, &bytes)
            };
            if let Ok(value) = parsed {
                let doc = document(file, ConfigOrigin::Backup, bytes, value);
                if file == ConfigFile::Logins {
                    self.cache.insert(file, doc.clone());
                }
                return Ok(doc);
            }
        }
        if file == ConfigFile::Settings
            && bad
                .as_deref()
                .map(|b| trim_bom(b).iter().all(u8::is_ascii_whitespace))
                .unwrap_or(false)
        {
            return Ok(document(
                file,
                ConfigOrigin::EmptySettings,
                bad.unwrap(),
                empty_value(file),
            ));
        }
        Err(ConfigError::invalid(
            Some(path.to_path_buf()),
            "configuration is unreadable and has no valid backup",
        ))
    }
}

fn document(
    file: ConfigFile,
    origin: ConfigOrigin,
    bytes: Vec<u8>,
    value: Value,
) -> ConfigDocument {
    ConfigDocument {
        file,
        origin,
        raw: bytes.into(),
        value: Arc::new(value),
    }
}
fn empty_value(file: ConfigFile) -> Value {
    if file == ConfigFile::Logins {
        Value::Array(Vec::new())
    } else {
        Value::Object(Map::new())
    }
}
fn trim_bom(bytes: &[u8]) -> &[u8] {
    bytes.strip_prefix(b"\xef\xbb\xbf").unwrap_or(bytes)
}
fn parse(file: ConfigFile, bytes: &[u8]) -> Result<Value, ()> {
    let bytes = if matches!(
        file,
        ConfigFile::Settings | ConfigFile::Providers | ConfigFile::Plugins
    ) {
        trim_bom(bytes)
    } else {
        bytes
    };
    let value: Value = serde_json::from_slice(bytes).map_err(|_| ())?;
    let valid = match file {
        ConfigFile::Plugins => true, // Go validates JSON, then retains partial List decoding.
        ConfigFile::Logins => {
            value.is_null()
                || value
                    .as_array()
                    .map(|a| a.iter().all(|v| v.is_object() || v.is_null()))
                    .unwrap_or(false)
        }
        _ => value.is_object() || value.is_null(),
    };
    if !valid {
        return Err(());
    }
    if file == ConfigFile::Settings {
        if let Some(p) = value.get("port") {
            if !p.is_null() && p.as_i64().is_none() {
                return Err(());
            }
        }
        for key in ["allowIPs", "corsOrigins", "fetchPrivate"] {
            if let Some(v) = value.get(key) {
                if !v.is_null()
                    && !v
                        .as_array()
                        .map(|a| a.iter().all(|s| s.is_string() || s.is_null()))
                        .unwrap_or(false)
                {
                    return Err(());
                }
            }
        }
    }
    if file == ConfigFile::Providers {
        for key in ["providers", "groups", "searches"] {
            if let Some(v) = value.get(key) {
                if !v.is_null()
                    && !v
                        .as_array()
                        .map(|a| a.iter().all(|e| e.is_object() || e.is_null()))
                        .unwrap_or(false)
                {
                    return Err(());
                }
            }
        }
    }
    Ok(value)
}

#[derive(Debug)]
pub struct ConfigError {
    pub path: Option<PathBuf>,
    pub io_kind: Option<io::ErrorKind>,
    message: String,
}
impl ConfigError {
    fn environment(key: &str) -> Self {
        Self {
            path: None,
            io_kind: None,
            message: format!("{key} must name a rooted home directory"),
        }
    }
    fn io(path: Option<PathBuf>, error: io::Error) -> Self {
        Self {
            path,
            io_kind: Some(error.kind()),
            message: "configuration could not be read".into(),
        }
    }
    fn invalid(path: Option<PathBuf>, message: &str) -> Self {
        Self {
            path,
            io_kind: None,
            message: message.into(),
        }
    }
}
impl fmt::Display for ConfigError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        if let Some(path) = &self.path {
            write!(f, "{}: {}", path.display(), self.message)
        } else {
            f.write_str(&self.message)
        }
    }
}
impl std::error::Error for ConfigError {}

pub fn is_plugin_path(spec: &str) -> bool {
    spec.starts_with("file://")
        || spec.starts_with(['.', '/', '\\'])
        || (spec
            .as_bytes()
            .first()
            .map(u8::is_ascii_alphabetic)
            .unwrap_or(false)
            && spec.as_bytes().get(1) == Some(&b':')
            && matches!(spec.as_bytes().get(2), Some(b'/') | Some(b'\\')))
}
fn is_git_spec(spec: &str) -> bool {
    if is_plugin_path(spec) || spec.chars().any(char::is_whitespace) {
        return false;
    }
    if let Some((scheme, rest)) = spec.strip_prefix("git+").and_then(|s| s.split_once("://")) {
        if !scheme.is_empty() && scheme.bytes().all(|b| b.is_ascii_lowercase()) && !rest.is_empty()
        {
            return true;
        }
    }
    if [
        "github:",
        "gitlab:",
        "bitbucket:",
        "git://",
        "git+https://",
        "git+http://",
        "git+ssh://",
        "git+file://",
    ]
    .iter()
    .any(|s| spec.starts_with(s) && spec.len() > s.len())
    {
        return true;
    }
    if ["https://", "http://"].iter().any(|scheme| {
        spec.strip_prefix(scheme)
            .map(|s| {
                [
                    "github.com/",
                    "gitlab.com/",
                    "bitbucket.org/",
                    "www.github.com/",
                    "www.gitlab.com/",
                    "www.bitbucket.org/",
                ]
                .iter()
                .any(|h| s.starts_with(h))
            })
            .unwrap_or(false)
    }) {
        return true;
    }
    if let Some((owner, repo)) = spec.split_once('/') {
        return !owner.is_empty()
            && owner.as_bytes()[0].is_ascii_alphanumeric()
            && owner
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"_.-".contains(&b))
            && !repo.is_empty()
            && repo
                .split('#')
                .next()
                .unwrap()
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"_.-".contains(&b));
    }
    false
}
pub fn without_url_user(spec: &str) -> String {
    if let Some((scheme, rest)) = spec.split_once("://") {
        if ["http", "https", "git+http", "git+https"]
            .contains(&scheme.to_ascii_lowercase().as_str())
        {
            let end = rest.find(['/', '?', '#']).unwrap_or(rest.len());
            if let Some(at) = rest[..end].rfind('@') {
                return format!("{scheme}://{}", &rest[at + 1..]);
            }
        }
    }
    spec.into()
}

fn non_directory(path: &Path) -> bool {
    fs::metadata(path).map(|m| !m.is_dir()).unwrap_or(false)
}
fn has_magpie_files(os: Platform, dir: &Path) -> bool {
    ["providers.json", "logins.json", "settings.json"]
        .iter()
        .any(|f| non_directory(&join(os, dir, f)))
}
fn rooted(os: Platform, path: &Path) -> bool {
    if os != Platform::Windows {
        return path.as_os_str().to_string_lossy().starts_with('/');
    }
    let p = path.to_string_lossy();
    p.starts_with(['/', '\\'])
        || (p.as_bytes().get(1) == Some(&b':')
            && matches!(p.as_bytes().get(2), Some(b'/') | Some(b'\\')))
}
fn clean(path: &Path) -> PathBuf {
    let mut result = PathBuf::new();
    for component in path.components() {
        match component {
            Component::CurDir => {}
            Component::ParentDir => {
                if matches!(result.components().next_back(), Some(Component::Normal(_))) {
                    result.pop();
                } else if !path.is_absolute() {
                    result.push("..");
                }
            }
            other => result.push(other.as_os_str()),
        }
    }
    result
}
fn join(os: Platform, base: &Path, suffix: &str) -> PathBuf {
    if os == Platform::Windows && !cfg!(windows) {
        let mut p = base.to_string_lossy().replace('/', "\\");
        if !p.ends_with('\\') {
            p.push('\\');
        }
        p.push_str(&suffix.replace('/', "\\"));
        return PathBuf::from(p);
    }
    clean(&base.join(suffix.replace('/', std::path::MAIN_SEPARATOR_STR)))
}
fn parent(os: Platform, path: &Path) -> PathBuf {
    if os == Platform::Windows && !cfg!(windows) {
        let p = path.to_string_lossy();
        let end = p.rfind(['/', '\\']).unwrap_or(0);
        return PathBuf::from(&p[..end]);
    }
    path.parent()
        .unwrap_or_else(|| Path::new("."))
        .to_path_buf()
}
fn file_name(os: Platform, path: &Path) -> String {
    if os == Platform::Windows && !cfg!(windows) {
        return path
            .to_string_lossy()
            .rsplit(['/', '\\'])
            .next()
            .unwrap_or("")
            .into();
    }
    path.file_name()
        .unwrap_or_default()
        .to_string_lossy()
        .into_owned()
}
fn same_path(os: Platform, a: &Path, b: &Path) -> bool {
    let normalize = |p: &Path| {
        let p = clean(p).to_string_lossy().into_owned();
        if os == Platform::Windows {
            p.replace('/', "\\").to_lowercase()
        } else {
            p.to_lowercase()
        }
    };
    normalize(a) == normalize(b)
}
fn absolute(os: Platform, path: &Path, cwd: &Path) -> PathBuf {
    if path.is_absolute() {
        return clean(path);
    }
    if os == Platform::Windows && rooted(os, path) {
        return path.to_path_buf();
    }
    clean(&cwd.join(path))
}
fn within(path: &Path, dir: &Path) -> bool {
    clean(path).starts_with(clean(dir))
}
fn windows_unverbatim(os: Platform, path: PathBuf) -> PathBuf {
    if os == Platform::Windows {
        if let Some(p) = path.to_str().and_then(|p| p.strip_prefix("\\\\?\\")) {
            return if let Some(p) = p.strip_prefix("UNC\\") {
                PathBuf::from(format!("\\\\{p}"))
            } else {
                PathBuf::from(p)
            };
        }
    }
    path
}

fn native_user_folders(options: &PathOptions) -> Vec<PathBuf> {
    #[cfg(windows)]
    if options.platform == Platform::Windows {
        return windows_user_folders(options);
    }
    if options.platform != Platform::Linux {
        return Vec::new();
    }
    let Some(home) = options.rooted_var("HOME") else {
        return Vec::new();
    };
    let cfg = options
        .rooted_var("XDG_CONFIG_HOME")
        .unwrap_or_else(|| home.join(".config"));
    let Ok(text) = fs::read_to_string(cfg.join("user-dirs.dirs")) else {
        return Vec::new();
    };
    let mut dirs = BTreeMap::new();
    for line in text.lines() {
        if line.len() >= 64 * 1024 {
            return Vec::new();
        }
        let Some((key, value)) = line.trim().split_once('=') else {
            continue;
        };
        if !["XDG_DOWNLOAD_DIR", "XDG_DESKTOP_DIR", "XDG_DOCUMENTS_DIR"].contains(&key.trim()) {
            continue;
        }
        let value = value.trim();
        if !(value.starts_with('"') && value.ends_with('"') && value.len() >= 2) {
            continue;
        }
        let mut chars = value[1..value.len() - 1].chars();
        let mut unescaped = String::new();
        while let Some(c) = chars.next() {
            unescaped.push(if c == '\\' {
                chars.next().unwrap_or(c)
            } else {
                c
            });
        }
        let path = if unescaped == "$HOME" {
            Some(home.clone())
        } else if let Some(rest) = unescaped.strip_prefix("$HOME/") {
            Some(home.join(rest))
        } else if unescaped.starts_with('/') {
            Some(PathBuf::from(unescaped))
        } else {
            None
        };
        if let Some(path) = path {
            dirs.insert(key.trim().to_owned(), path);
        }
    }
    dirs.into_values().collect()
}

#[cfg(windows)]
fn windows_user_folders(options: &PathOptions) -> Vec<PathBuf> {
    use std::os::windows::ffi::OsStringExt;
    #[repr(C)]
    struct Guid(u32, u16, u16, [u8; 8]);
    #[link(name = "shell32")]
    extern "system" {
        fn SHGetKnownFolderPath(
            id: *const Guid,
            flags: u32,
            token: *mut std::ffi::c_void,
            path: *mut *mut u16,
        ) -> i32;
    }
    #[link(name = "ole32")]
    extern "system" {
        fn CoTaskMemFree(memory: *mut std::ffi::c_void);
    }
    fn known(id: &Guid) -> Option<PathBuf> {
        let mut pointer = std::ptr::null_mut();
        // KF_FLAG_DONT_VERIFY: the user's folder may not yet exist.
        if unsafe { SHGetKnownFolderPath(id, 0x4000, std::ptr::null_mut(), &mut pointer) } < 0
            || pointer.is_null()
        {
            return None;
        }
        let mut len = 0;
        unsafe {
            while *pointer.add(len) != 0 {
                len += 1;
            }
        }
        let value = unsafe { OsString::from_wide(std::slice::from_raw_parts(pointer, len)) };
        unsafe {
            CoTaskMemFree(pointer.cast());
        }
        Some(PathBuf::from(value))
    }
    let profile = Guid(
        0x5e6c858f,
        0x0e22,
        0x4760,
        [0x9a, 0xfe, 0xea, 0x33, 0x17, 0xb6, 0x71, 0x73],
    );
    let Some(home) = options.rooted_var("USERPROFILE") else {
        return Vec::new();
    };
    if !known(&profile)
        .map(|p| same_path(Platform::Windows, &p, &home))
        .unwrap_or(false)
    {
        return Vec::new();
    }
    [
        Guid(
            0x374de290,
            0x123f,
            0x4565,
            [0x91, 0x64, 0x39, 0xc4, 0x92, 0x5e, 0x46, 0x7b],
        ),
        Guid(
            0xb4bfcc3a,
            0xdb2c,
            0x424c,
            [0xb0, 0x29, 0x7f, 0xe9, 0x9a, 0x87, 0xc6, 0x41],
        ),
        Guid(
            0xfdd39ad0,
            0x238f,
            0x46af,
            [0xad, 0xb4, 0x6c, 0x85, 0x48, 0x03, 0x69, 0xc7],
        ),
    ]
    .iter()
    .filter_map(known)
    .collect()
}
