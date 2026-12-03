//! Opt-in discovery and refresh for the pinned, preinstalled Bun fixture.
use crate::{array, documents, host::Wire, invalid, json::{quote, Value}, chat_unary::parse_chat_json};
use std::collections::BTreeSet;
use std::env;
use std::fs;
use std::io;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::{Arc, Mutex, RwLock};

const B6_HOST: &[u8] = include_bytes!("b6-host.js");
const B6_SOCKET: &[u8] = include_bytes!("b6-socket-host.js");
const B6_OPENS: &[u8] = include_bytes!("b6-opens.js");
const B6_PI: &[u8] = include_bytes!("b6-pi.js");
const B6_FAKE: &[u8] = include_bytes!("b6-fake.js");
const PACKAGE: &str = "@fixture/opencode-fake@1.2.3";
const ACCOUNT_KEYS: [(&str, &str); 2] = [("fakeco", "few"), ("fakeco#2", "many-4567")];

pub struct Setup {
    spec: String,
    target: PathBuf,
    models_url: String,
    hook_log: Option<PathBuf>,
    host: &'static [u8],
}

impl Setup {
    pub fn read(dir: &Path, home: &Path, endpoint: &str, socket: bool) -> io::Result<Self> {
        let host = match env::var("MAGPIE_LITE_RUST_COMPAT_HOST").as_deref() {
            Ok("socket") if socket && !B6_SOCKET.is_empty() => B6_SOCKET,
            Ok("framed" | "") | Err(env::VarError::NotPresent) if !socket => B6_HOST,
            _ => return Err(invalid("the compatibility host and response carrier must match")),
        };
        let registered = documents(&dir.join("plugins.json"), 4096)?;
        let list = registered.value().get(c"plugins").filter(|v| v.len() == Some(1))
            .ok_or_else(|| invalid("expected one preinstalled package fixture"))?;
        let entry = list.at(0).filter(|v| v.entries() == Some(1))
            .ok_or_else(|| invalid("unsupported installed package fixture entry"))?;
        let spec = entry.text(c"spec").filter(|&value| value == PACKAGE)
            .ok_or_else(|| invalid("expected the pinned installed package"))?;
        let target = installed_target(dir, spec)?;
        let manifest_path = target.join("package.json");
        let module_path = target.join("lib/provider.js");
        if manifest_path.canonicalize()? != manifest_path || module_path.canonicalize()? != module_path {
            return Err(invalid("the package fixture may not link to another file"));
        }
        let manifest = documents(&manifest_path, 1024)?;
        let data = manifest.value();
        let exports = data.get(c"exports").filter(|v| v.entries() == Some(1));
        let entry = exports.and_then(|v| v.get(c"./server")).filter(|v| v.entries() == Some(1));
        if data.entries() != Some(4) || data.text(c"name") != Some("@fixture/opencode-fake")
            || data.text(c"version") != Some("1.2.3") || data.text(c"type") != Some("module")
            || entry.and_then(|v| v.text(c"import")) != Some("./lib/provider.js") {
            return Err(invalid("exports-only fixture package manifest changed"));
        }
        if fs::metadata(&module_path)?.len() != B6_FAKE.len() as u64 || fs::read(&module_path)? != B6_FAKE {
            return Err(invalid("the installed module is not the pinned Bun fixture"));
        }
        let auth = documents(&dir.join("plugin-auth.json"), 4096)?;
        if auth.value().entries() != Some(ACCOUNT_KEYS.len()) { return Err(invalid("unexpected installed fixture auth")); }
        for (slot, key) in ACCOUNT_KEYS {
            let key_name = std::ffi::CString::new(slot).unwrap();
            let row = auth.value().get(&key_name).ok_or_else(|| invalid("missing installed fixture account"))?;
            if row.entries() != Some(2) || row.text(c"type") != Some("api") || row.text(c"key") != Some(key) {
                return Err(invalid("unexpected installed fixture account"));
            }
        }
        let models_url = crate::variable("FAKE_MODELS")?;
        if models_url != format!("{endpoint}/models") { return Err(invalid("models must use the isolated vendor")); }
        let hook_log = env::var_os("FAKE_MODELS_LOG").map(PathBuf::from);
        if let Some(file) = &hook_log {
            let parent = file.parent().ok_or_else(|| invalid("missing fixture log directory"))?;
            if !file.is_absolute() || !parent.starts_with(home) || parent.canonicalize()? != parent
                || file.symlink_metadata().is_ok_and(|m| !m.file_type().is_file()) {
                return Err(invalid("fixture hook log must be a regular file in this HOME"));
            }
        }
        Ok(Self { spec: spec.to_owned(), target, models_url, hook_log, host })
    }

    pub fn scripts(&self) -> [(&'static str, &'static [u8]); 3] {
        [("host.js", self.host), ("opens.js", B6_OPENS), ("pi.js", B6_PI)]
    }

    pub fn env(&self, cmd: &mut Command) {
        cmd.env("FAKE_MODELS", &self.models_url);
        if let Some(path) = &self.hook_log { cmd.env("FAKE_MODELS_LOG", path); }
    }

    pub fn initialize(&self, wire: &Arc<Wire>, dir: &Path, model_catalog: &Path,
                      scripts: &Path, api: &str) -> io::Result<Runtime> {
        let encode_path = |p: &Path| p.to_str().map(quote).ok_or_else(|| invalid("fixture path must be UTF-8"));
        let params = format!(concat!(
            "{{\"authPath\":{},\"modelsDevPath\":{},\"piPath\":{},\"directory\":{},",
            "\"plugins\":[{{\"spec\":{},\"target\":{}}}],\"config\":{{}},\"prefer\":{{}},\"options\":{{}},",
            "\"loadMillis\":20000,\"listMillis\":20000,\"lineMax\":33554432,",
            "\"heavy\":{{\"mb\":512,\"afterMillis\":600000,\"everyMillis\":60000}}}}"
        ), encode_path(&dir.join("plugin-auth.json"))?, encode_path(model_catalog)?, encode_path(&scripts.join("pi.js"))?,
            encode_path(dir)?, quote(&self.spec), encode_path(&self.target)?);
        let result = parse_chat_json(wire.rpc("init", &params)?.as_bytes())?;
        let loaded = result.value().get(c"plugins").filter(|v| v.len() == Some(1)).and_then(|v| v.at(0))
            .ok_or_else(|| invalid("Bun did not load the installed plugin"))?;
        if loaded.text(c"spec") != Some(self.spec.as_str()) || !loaded.text(c"error").unwrap_or_default().is_empty() {
            return Err(invalid("Bun reported an installed plugin load failure"));
        }
        let catalog = Catalog::from_bun(&wire.rpc("providers", "{}")?, &self.spec, api)?;
        Ok(Runtime { dir: dir.to_owned(), api: api.to_owned(), spec: self.spec.clone(),
                     current: RwLock::new(Arc::new(catalog)), refresh: Mutex::new(()) })
    }
}

// Go's installed Target keeps the scope in @scope/package@version and
// removes the last @version. Bun decides the exports/module entry itself.
fn installed_target(dir: &Path, spec: &str) -> io::Result<PathBuf> {
    let name = spec.rsplit_once('@').filter(|(base, _)| !base.is_empty()).map_or(spec, |(base, _)| base);
    let (scope, package) = if let Some(scoped) = name.strip_prefix('@') {
        let (scope, package) = scoped.split_once('/').ok_or_else(|| invalid("invalid scoped package"))?;
        (Some(scope), package)
    } else { (None, name) };
    let good = |s: &str| !s.is_empty() && s != "." && s != ".."
        && s.bytes().all(|c| c.is_ascii_alphanumeric() || b"-_.".contains(&c));
    if scope.is_some_and(|s| !good(s)) || !good(package) { return Err(invalid("invalid installed package path")); }
    let target = dir.join("plugins/node_modules").join(name);
    if target.canonicalize()? != target || !target.is_dir() { return Err(invalid("installed package is not in the fixture directory")); }
    Ok(target)
}

pub struct Model {
    pub public_id: String,
    pub id: String,
    pub api_id: String,
    pub npm: String,
    pub url: String,
    pub name: String,
}

pub struct Account {
    pub slot: String,
    pub hint: String,
    pub account_id: String,
    pub models: Option<BTreeSet<String>>,
}

pub struct Provider {
    pub id: String,
    pub name: String,
    pub api: String,
    pub models: Vec<Model>,
    pub accounts: Vec<Account>,
}

pub struct Catalog {
    pub providers: Vec<Provider>,
}

impl Catalog {
    fn from_bun(value: &str, spec: &str, expected_api: &str) -> io::Result<Self> {
        let rows = parse_chat_json(value.as_bytes())?;
        let provider = rows.value().at(0).filter(|_| rows.value().len() == Some(1))
            .ok_or_else(|| invalid("expected one installed provider in the Bun listing"))?;
        let id = required(provider, c"id")?;
        let api = required(provider, c"api")?;
        if id != "fakeco" || provider.text(c"spec") != Some(spec) || api != expected_api || failed(provider) {
            return Err(invalid("the installed provider listing fell back or changed identity"));
        }
        let name = required(provider, c"name")?;
        let mut ids = BTreeSet::new();
        let models = array(field(provider, c"models")?)?.into_iter().map(|row| {
            let model = required(row, c"id")?;
            let url = row.text(c"url").filter(|s| !s.is_empty()).unwrap_or(api);
            if url != expected_api || !ids.insert(model) {
                return Err(invalid("fixture model has an invalid endpoint or duplicate identity"));
            }
            let api_id = row.text(c"apiId").filter(|s| !s.is_empty()).unwrap_or(model);
            let npm = row.text(c"npm").filter(|s| !s.is_empty()).or_else(|| provider.text(c"npm").filter(|s| !s.is_empty()))
                .ok_or_else(|| invalid("fixture model adapter is missing"))?;
            Ok(Model { public_id: format!("{id}/{model}"), id: model.to_owned(), api_id: api_id.to_owned(),
                       npm: npm.to_owned(), url: url.to_owned(), name: row.text(c"name").unwrap_or(model).to_owned() })
        }).collect::<io::Result<Vec<_>>>()?;
        if models.is_empty() { return Err(invalid("Bun returned no installed provider models")); }
        let accounts = array(field(provider, c"accounts")?)?;
        if accounts.len() != ACCOUNT_KEYS.len() { return Err(invalid("installed provider account count changed")); }
        let accounts = accounts.into_iter().zip(ACCOUNT_KEYS).map(|(row, (expected, _))| {
            let slot = required(row, c"key")?;
            if slot != expected || row.text(c"type") != Some("api") || failed(row) {
                return Err(invalid("the installed provider account listing fell back or changed identity"));
            }
            let models = row.get(c"models").map(|value| {
                array(value)?.into_iter().map(|v| v.string().filter(|s| ids.contains(s)).map(str::to_owned)
                    .ok_or_else(|| invalid("account names a model outside the installed provider")))
                    .collect::<io::Result<BTreeSet<_>>>()
            }).transpose()?;
            Ok(Account { slot: slot.to_owned(), hint: row.text(c"hint").unwrap_or_default().to_owned(),
                         account_id: row.text(c"accountId").unwrap_or_default().to_owned(), models })
        }).collect::<io::Result<Vec<_>>>()?;
        Ok(Self { providers: vec![Provider { id: id.to_owned(), name: name.to_owned(), api: api.to_owned(), models, accounts }] })
    }

    pub fn route(&self, public_id: &str) -> Option<(&Provider, &Model)> {
        let (provider, _) = public_id.split_once('/')?;
        let provider = self.providers.iter().find(|p| p.id == provider)?;
        provider.models.iter().find(|model| model.public_id == public_id).map(|model| (provider, model))
    }

    pub fn public_models(&self) -> String {
        let rows: Vec<_> = self.providers.iter().flat_map(|provider| provider.models.iter().map(|model| {
            format!(r#"{{"id":{},"object":"model","owned_by":{}}}"#, quote(&model.public_id), quote(&provider.id))
        })).collect();
        format!(r#"{{"object":"list","data":[{}]}}"#, rows.join(","))
    }

    pub fn editor_providers(&self) -> String {
        let rows = self.providers.iter().map(Provider::editor).collect::<Vec<_>>();
        format!(r#"{{"providers":[{}]}}"#, rows.join(","))
    }
}

impl Provider {
    pub fn editor(&self) -> String {
        let models: Vec<_> = self.models.iter().map(|model| {
            format!(r#"{{"id":{},"name":{},"on":true}}"#, quote(&model.id), quote(&model.name))
        }).collect();
        format!(r#"{{"id":{},"name":{},"icon":"generic","ready":true,"off":false,"models":[{}]}}"#,
                quote(&self.id), quote(&self.name), models.join(","))
    }
}

fn field<'a>(row: Value<'a>, name: &std::ffi::CStr) -> io::Result<Value<'a>> {
    row.get(name).ok_or_else(|| invalid("required fixture listing field missing"))
}

fn required<'a>(row: Value<'a>, name: &std::ffi::CStr) -> io::Result<&'a str> {
    row.text(name).filter(|s| !s.is_empty()).ok_or_else(|| invalid("required fixture listing text missing"))
}

fn failed(row: Value<'_>) -> bool {
    row.get(c"fellBack").and_then(|v| v.boolean()) == Some(true)
        || row.get(c"quiet").and_then(|v| v.boolean()) == Some(true)
        || row.text(c"listError").is_some_and(|s| !s.is_empty())
}

pub struct Runtime {
    pub dir: PathBuf,
    api: String,
    spec: String,
    current: RwLock<Arc<Catalog>>,
    refresh: Mutex<()>,
}

impl Runtime {
    pub fn snapshot(&self) -> Arc<Catalog> {
        Arc::clone(&self.current.read().unwrap())
    }

    pub fn refresh(&self, wire: &Arc<Wire>, id: &str) -> io::Result<String> {
        if !self.snapshot().providers.iter().any(|p| p.id == id) { return Err(invalid("unknown installed provider")); }
        // Serialize explicit refreshes. Readers keep the last usable
        // provider list while Bun asks the vendor; no read lock spans the RPC.
        let _refresh = self.refresh.lock().unwrap();
        let params = format!(r#"{{"only":[{}],"refresh":[{}]}}"#, quote(&self.spec), quote(id));
        let next = Catalog::from_bun(&wire.rpc("providers", &params)?, &self.spec, &self.api)?;
        let provider = next.providers.iter().find(|p| p.id == id).ok_or_else(|| invalid("refreshed provider missing"))?;
        let response = format!(r#"{{"count":{},"provider":{}}}"#, provider.models.len(), provider.editor());
        *self.current.write().unwrap() = Arc::new(next);
        Ok(response)
    }
}
