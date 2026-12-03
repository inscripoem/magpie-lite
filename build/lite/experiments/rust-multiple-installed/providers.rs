//! Opt-in two-package fixture. Actual Bun owns plugin/auth/loader semantics.
#[path = "model_metadata.rs"]
mod metadata;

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
const B6_RENEW: &[u8] = include_bytes!("b6-renew.js");

struct FixturePlugin {
    package: &'static str,
    spec: &'static str,
    provider: &'static str,
    kind: &'static str,
    slots: [&'static str; 2],
    source: &'static [u8],
}

const PLUGINS: [FixturePlugin; 2] = [
    FixturePlugin { package: "@fixture/opencode-fake", spec: "@fixture/opencode-fake@1.2.3",
        provider: "fakeco", kind: "api", slots: ["fakeco", "fakeco#2"], source: B6_FAKE },
    FixturePlugin { package: "@fixture/opencode-renew", spec: "@fixture/opencode-renew@1.2.3",
        provider: "renewco", kind: "oauth", slots: ["renewco", "renewco#2"], source: B6_RENEW },
];

struct Installed {
    spec: &'static str,
    target: PathBuf,
}

pub struct Setup {
    plugins: Vec<Installed>,
    models_url: String,
    hook_log: Option<PathBuf>,
    renew_log: PathBuf,
    host: &'static [u8],
}

fn local_log(home: &Path, file: &Path) -> io::Result<()> {
    let parent = file.parent().ok_or_else(|| invalid("missing fixture log directory"))?;
    if !file.is_absolute() || !parent.starts_with(home) || parent.canonicalize()? != parent
        || file.symlink_metadata().is_ok_and(|m| !m.file_type().is_file()) {
        return Err(invalid("fixture log must be a regular file in this HOME"));
    }
    Ok(())
}

impl Setup {
    pub fn read(dir: &Path, home: &Path, endpoint: &str, socket: bool) -> io::Result<Self> {
        let host = match env::var("MAGPIE_LITE_RUST_COMPAT_HOST").as_deref() {
            Ok("socket") if socket && !B6_SOCKET.is_empty() => B6_SOCKET,
            Ok("framed" | "") | Err(env::VarError::NotPresent) if !socket => B6_HOST,
            _ => return Err(invalid("the compatibility host and response carrier must match")),
        };
        let registered = documents(&dir.join("plugins.json"), 4096)?;
        let list = registered.value().get(c"plugins").filter(|v| v.len() == Some(PLUGINS.len()))
            .ok_or_else(|| invalid("expected exactly two preinstalled package fixtures"))?;
        let mut plugins = Vec::new();
        for (index, fixture) in PLUGINS.iter().enumerate() {
            let entry = list.at(index).filter(|v| v.entries() == Some(1))
                .ok_or_else(|| invalid("unsupported installed package fixture entry"))?;
            if entry.text(c"spec") != Some(fixture.spec) {
                return Err(invalid("expected the two pinned installed packages in order"));
            }
            let target = installed_target(dir, fixture.spec)?;
            let manifest_path = target.join("package.json");
            let module_path = target.join("lib/provider.js");
            if manifest_path.canonicalize()? != manifest_path || module_path.canonicalize()? != module_path {
                return Err(invalid("the package fixture may not link to another file"));
            }
            let manifest = documents(&manifest_path, 1024)?;
            let data = manifest.value();
            let exports = data.get(c"exports").filter(|v| v.entries() == Some(1));
            let entry = exports.and_then(|v| v.get(c"./server")).filter(|v| v.entries() == Some(1));
            if data.entries() != Some(4) || data.text(c"name") != Some(fixture.package)
                || data.text(c"version") != Some("1.2.3") || data.text(c"type") != Some("module")
                || entry.and_then(|v| v.text(c"import")) != Some("./lib/provider.js") {
                return Err(invalid("exports-only fixture package manifest changed"));
            }
            if fs::metadata(&module_path)?.len() != fixture.source.len() as u64 || fs::read(&module_path)? != fixture.source {
                return Err(invalid("an installed module is not the pinned upstream Bun fixture"));
            }
            plugins.push(Installed { spec: fixture.spec, target });
        }
        // Restrict shape and namespace; actual credential strings stay in
        // plugin-auth.json and are interpreted exclusively by the real host.
        let auth = documents(&dir.join("plugin-auth.json"), 8192)?;
        if auth.value().entries() != Some(4) { return Err(invalid("unexpected installed fixture auth")); }
        for fixture in &PLUGINS {
            for slot in fixture.slots {
                let key = std::ffi::CString::new(slot).unwrap();
                let row = auth.value().get(&key).ok_or_else(|| invalid("missing installed fixture account"))?;
                if row.text(c"type") != Some(fixture.kind) {
                    return Err(invalid("unexpected installed fixture account type"));
                }
                let valid = if fixture.kind == "api" {
                    row.entries() == Some(2) && row.text(c"key").is_some_and(|s| !s.is_empty())
                } else {
                    row.entries() == Some(5)
                        && [c"access", c"refresh", c"accountId"].into_iter()
                            .all(|key| row.text(key).is_some_and(|s| !s.is_empty()))
                        && row.get(c"expires").and_then(|v| v.number()).is_some_and(|n| n >= 0)
                };
                if !valid { return Err(invalid("unsupported installed fixture credential shape")); }
            }
        }
        let models_url = crate::variable("FAKE_MODELS")?;
        if models_url != format!("{endpoint}/models") { return Err(invalid("models must use the isolated vendor")); }
        let hook_log = env::var_os("FAKE_MODELS_LOG").map(PathBuf::from);
        if let Some(path) = &hook_log { local_log(home, path)?; }
        let renew_log = PathBuf::from(crate::variable("RENEW_LOG")?);
        local_log(home, &renew_log)?;
        Ok(Self { plugins, models_url, hook_log, renew_log, host })
    }

    pub fn scripts(&self) -> [(&'static str, &'static [u8]); 3] {
        [("host.js", self.host), ("opens.js", B6_OPENS), ("pi.js", B6_PI)]
    }

    pub fn env(&self, cmd: &mut Command) {
        cmd.env("FAKE_MODELS", &self.models_url).env("RENEW_LOG", &self.renew_log);
        if let Some(path) = &self.hook_log { cmd.env("FAKE_MODELS_LOG", path); }
    }

    pub fn initialize(&self, wire: &Arc<Wire>, dir: &Path, model_catalog: &Path,
                      scripts: &Path, api: &str) -> io::Result<Runtime> {
        let path = |p: &Path| p.to_str().map(quote).ok_or_else(|| invalid("fixture path must be UTF-8"));
        let plugins = self.plugins.iter().map(|p| Ok(format!(r#"{{"spec":{},"target":{}}}"#,
            quote(p.spec), path(&p.target)?))).collect::<io::Result<Vec<_>>>()?.join(",");
        let params = format!(concat!(
            "{{\"authPath\":{},\"modelsDevPath\":{},\"piPath\":{},\"directory\":{},",
            "\"plugins\":[{}],\"config\":{{}},\"prefer\":{{}},\"options\":{{}},",
            "\"loadMillis\":20000,\"listMillis\":20000,\"lineMax\":33554432,",
            "\"heavy\":{{\"mb\":512,\"afterMillis\":600000,\"everyMillis\":60000}}}}"
        ), path(&dir.join("plugin-auth.json"))?, path(model_catalog)?, path(&scripts.join("pi.js"))?, path(dir)?, plugins);
        let result = parse_chat_json(wire.rpc("init", &params)?.as_bytes())?;
        let loaded = result.value().get(c"plugins").filter(|v| v.len() == Some(self.plugins.len()))
            .ok_or_else(|| invalid("Bun did not load both installed plugins"))?;
        for (index, plugin) in self.plugins.iter().enumerate() {
            let row = loaded.at(index).ok_or_else(|| invalid("Bun omitted an installed plugin"))?;
            if row.text(c"spec") != Some(plugin.spec) || !row.text(c"error").unwrap_or_default().is_empty() {
                return Err(invalid("Bun reported an installed plugin load failure"));
            }
        }
        let catalog = Catalog::from_bun(&wire.rpc("providers", "{}")?, api, None)?;
        Ok(Runtime { dir: dir.to_owned(), api: api.to_owned(),
                     current: RwLock::new(Arc::new(catalog)), refresh: Mutex::new(()) })
    }
}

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
    metadata: metadata::View,
}

impl Model {
    pub fn public_row(&self, provider: &Provider) -> String {
        self.metadata.render(&self.public_id, &provider.id, &self.name, &provider.name)
    }
}

pub struct Account {
    pub slot: String,
    pub models: Option<BTreeSet<String>>,
}

pub struct Provider {
    pub id: String,
    pub name: String,
    pub models: Vec<Model>,
    pub accounts: Vec<Account>,
}

pub struct Catalog {
    pub providers: Vec<Arc<Provider>>,
}

fn parsed_provider(provider: Value<'_>, fixture: &FixturePlugin, expected_api: &str) -> io::Result<Provider> {
    let id = required(provider, c"id")?;
    let api = required(provider, c"api")?;
    let declared = if id == "renewco" { "https://renew.invalid/v1" } else { expected_api };
    if id != fixture.provider || provider.text(c"spec") != Some(fixture.spec) || api != declared || failed(provider) {
        return Err(invalid("an installed provider listing fell back or changed identity"));
    }
    let name = required(provider, c"name")?;
    let mut ids = BTreeSet::new();
    let models = array(field(provider, c"models")?)?.into_iter().map(|row| {
        let model = required(row, c"id")?;
        let url = row.text(c"url").filter(|s| !s.is_empty()).unwrap_or(api);
        if url != declared || !ids.insert(model) {
            return Err(invalid("fixture model has an invalid declared endpoint or duplicate identity"));
        }
        let api_id = row.text(c"apiId").filter(|s| !s.is_empty()).unwrap_or(model);
        let npm = row.text(c"npm").filter(|s| !s.is_empty()).or_else(|| provider.text(c"npm").filter(|s| !s.is_empty()))
            .ok_or_else(|| invalid("fixture model adapter is missing"))?;
        Ok(Model { public_id: format!("{id}/{model}"), id: model.to_owned(), api_id: api_id.to_owned(),
                   npm: npm.to_owned(), url: url.to_owned(), metadata: metadata::View::from_bun(row, npm)?,
                   name: row.text(c"name").filter(|s| !s.is_empty()).unwrap_or(model).to_owned() })
    }).collect::<io::Result<Vec<_>>>()?;
    if models.is_empty() { return Err(invalid("Bun returned no installed provider models")); }
    let accounts = array(field(provider, c"accounts")?)?;
    if accounts.len() != fixture.slots.len() { return Err(invalid("installed provider account count changed")); }
    let accounts = accounts.into_iter().zip(fixture.slots).map(|(row, expected)| {
        let slot = required(row, c"key")?;
        if slot != expected || row.text(c"type") != Some(fixture.kind) || failed(row) {
            return Err(invalid("an installed provider account listing fell back or changed identity"));
        }
        let models = row.get(c"models").map(|value| {
            array(value)?.into_iter().map(|v| v.string().filter(|s| ids.contains(s)).map(str::to_owned)
                .ok_or_else(|| invalid("account names a model outside its installed provider")))
                .collect::<io::Result<BTreeSet<_>>>()
        }).transpose()?;
        Ok(Account { slot: slot.to_owned(), models })
    }).collect::<io::Result<Vec<_>>>()?;
    Ok(Provider { id: id.to_owned(), name: name.to_owned(), models, accounts })
}

impl Catalog {
    fn from_bun(value: &str, expected_api: &str, previous: Option<(&Catalog, &str)>) -> io::Result<Self> {
        let rows = parse_chat_json(value.as_bytes())?;
        if rows.value().len() != Some(PLUGINS.len()) { return Err(invalid("expected two installed provider listings")); }
        let mut providers = Vec::new();
        let mut seen = BTreeSet::new();
        for row in array(rows.value())? {
            let id = required(row, c"id")?;
            let fixture = PLUGINS.iter().find(|p| p.provider == id)
                .ok_or_else(|| invalid("Bun listed an unregistered fixture provider"))?;
            if !seen.insert(id) || row.text(c"spec") != Some(fixture.spec) {
                return Err(invalid("duplicate or reassigned fixture provider"));
            }
            if let Some((old, refresh)) = previous {
                if id != refresh {
                    // B6 providers(only) still returns the other plugin as a
                    // quiet fallback. Keep its last usable full model snapshot.
                    if row.get(c"quiet").and_then(|v| v.boolean()) != Some(true) {
                        return Err(invalid("a selective refresh unexpectedly asked the other plugin"));
                    }
                    providers.push(Arc::clone(old.providers.iter().find(|p| p.id == id)
                        .ok_or_else(|| invalid("previous provider snapshot missing"))?));
                    continue;
                }
            }
            providers.push(Arc::new(parsed_provider(row, fixture, expected_api)?));
        }
        Ok(Self { providers })
    }

    pub fn route(&self, public_id: &str) -> Option<(&Provider, &Model)> {
        let (provider, _) = public_id.split_once('/')?;
        let provider = self.providers.iter().find(|p| p.id == provider)?;
        provider.models.iter().find(|model| model.public_id == public_id).map(|model| (provider.as_ref(), model))
    }

    pub fn public_models(&self) -> String {
        let rows: Vec<_> = self.providers.iter().flat_map(|provider| {
            provider.models.iter().map(move |model| (&model.public_id, model.public_row(provider)))
        }).collect();
        model_listing(rows)
    }

    pub fn editor_providers(&self) -> String {
        let rows = self.providers.iter().map(|p| p.editor()).collect::<Vec<_>>();
        format!(r#"{{"providers":[{}]}}"#, rows.join(","))
    }
}

fn model_listing(rows: Vec<(&String, String)>) -> String {
    // B6 listModels keeps the catalog's order, rather than sorting IDs.
    // It always says has_more=false and omits boundaries for an empty list.
    let boundaries = match (rows.first(), rows.last()) {
        (Some(first), Some(last)) => format!(r#", "first_id":{},"last_id":{}"#, quote(first.0), quote(last.0)),
        _ => String::new(),
    };
    let data = rows.into_iter().map(|r| r.1).collect::<Vec<_>>().join(",");
    format!(r#"{{"object":"list","data":[{data}],"has_more":false{boundaries}}}"#)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn empty_models_omit_boundary_ids() {
        let output = model_listing(Vec::new());
        let json = parse_chat_json(output.as_bytes()).unwrap();
        let value = json.value();
        assert_eq!(value.entries(), Some(3));
        assert_eq!(value.get(c"data").unwrap().len(), Some(0));
        assert_eq!(value.get(c"has_more").unwrap().boolean(), Some(false));
        assert!(!value.has(c"first_id") && !value.has(c"last_id"));
    }

    #[test]
    fn model_boundaries_follow_catalog_order() {
        let z = String::from("zeta/last-alphabetically");
        let a = String::from("alpha/first-alphabetically");
        let output = model_listing(vec![(&z, format!(r#"{{"id":{}}}"#, quote(&z))),
                                       (&a, format!(r#"{{"id":{}}}"#, quote(&a)))]);
        let json = parse_chat_json(output.as_bytes()).unwrap();
        let value = json.value();
        assert_eq!(value.text(c"first_id"), Some(z.as_str()));
        assert_eq!(value.text(c"last_id"), Some(a.as_str()));
        assert_eq!(value.get(c"data").unwrap().at(0).unwrap().text(c"id"), Some(z.as_str()));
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
    current: RwLock<Arc<Catalog>>,
    refresh: Mutex<()>,
}

impl Runtime {
    pub fn snapshot(&self) -> Arc<Catalog> {
        Arc::clone(&self.current.read().unwrap())
    }

    pub fn request_url(&self, wire: &Arc<Wire>, provider: &Provider, model: &Model, slot: &str) -> io::Result<String> {
        if !provider.accounts.iter().any(|a| a.slot == slot) {
            return Err(invalid("the selected account belongs to another fixture provider"));
        }
        let params = format!(r#"{{"provider":{},"account":{},"proxy":""}}"#, quote(&provider.id), quote(slot));
        let loaded = parse_chat_json(wire.rpc("load", &params)?.as_bytes())?;
        let opts = loaded.value();
        // Go pluginRequestBase chooses loader.baseURL before model.URL.
        // The two pinned fixtures require a real loader fetch and private URL.
        // Do not synthesize the options or extract/copy the auth into Rust.
        let base = opts.text(c"baseURL").filter(|s| !s.is_empty()).unwrap_or(&model.url);
        if base != self.api || opts.get(c"fetch").and_then(|v| v.boolean()) != Some(true) {
            return Err(invalid("the actual plugin loader did not return the isolated endpoint/fetch"));
        }
        Ok(format!("{}/chat/completions", base.trim_end_matches('/')))
    }

    pub fn refresh(&self, wire: &Arc<Wire>, id: &str) -> io::Result<String> {
        let fixture = PLUGINS.iter().find(|p| p.provider == id).ok_or_else(|| invalid("unknown installed provider"))?;
        let _refresh = self.refresh.lock().unwrap();
        let previous = self.snapshot();
        let params = format!(r#"{{"only":[{}],"refresh":[{}]}}"#, quote(fixture.spec), quote(id));
        let next = Catalog::from_bun(&wire.rpc("providers", &params)?, &self.api, Some((&previous, id)))?;
        let provider = next.providers.iter().find(|p| p.id == id).ok_or_else(|| invalid("refreshed provider missing"))?;
        let response = format!(r#"{{"count":{},"provider":{}}}"#, provider.models.len(), provider.editor());
        *self.current.write().unwrap() = Arc::new(next);
        Ok(response)
    }
}
