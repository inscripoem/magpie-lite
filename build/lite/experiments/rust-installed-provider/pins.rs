//! Public account IDs and pins for the isolated installed-provider differential.
use crate::{account_id, invalid, json::{Document, Value, quote}, providers::{Account, Catalog, Model, Provider}, store};
use std::borrow::Cow;
use std::ffi::CStr;
use std::io;
use std::path::Path;

const ACCOUNT_HEADER: &str = "X-Magpie-Account";
const ACCOUNTS_PATH: &str = "/v1/magpie/accounts";

struct SavedAccount<'a> {
    account: &'a Account,
    id: String,
    user: String,
    plan: Option<String>,
    on: bool,
    first: bool,
}

impl SavedAccount<'_> {
    fn serves(&self, model: &Model) -> bool {
        self.account.models.as_ref().is_none_or(|models| models.contains(&model.id))
    }

    fn matches(&self, provider: &str, raw: &str, decoded: &str) -> bool {
        let listed_id = match decoded.split_once('/') {
            Some((pid, id)) if pid.eq_ignore_ascii_case(provider) => id,
            Some(_) => "",
            None => decoded,
        };
        self.id.eq_ignore_ascii_case(listed_id.trim())
            || self.user.eq_ignore_ascii_case(raw)
            || self.user.eq_ignore_ascii_case(decoded)
    }
}

fn flag(row: Value<'_>, key: &CStr) -> io::Result<bool> {
    match row.get(key) {
        None => Ok(false),
        Some(value) => value.boolean().ok_or_else(|| invalid("invalid fixture login flag")),
    }
}

fn saved_rows(dir: &Path) -> io::Result<Document> {
    Document::parse_fixture_roster(&store::read(&dir.join("logins.json"))?)
}

fn public_id(root: Value<'_>, provider: &str, user: &str) -> io::Result<String> {
    let len = root.len().ok_or_else(|| invalid("fixture logins must be an array"))?;
    let key = account_id::account_key(user);
    for i in 0..len {
        let row = root.at(i).ok_or_else(|| invalid("invalid fixture login row"))?;
        if row.text(c"agent") == Some(provider)
            && row.text(c"user").is_some_and(|name| account_id::account_key(name) == key)
        {
            return Ok(row.text(c"id").filter(|id| !id.is_empty()).map(str::to_owned)
                .unwrap_or_else(|| account_id::fallback(provider, user)));
        }
    }
    Ok(account_id::fallback(provider, user))
}

fn provider_accounts<'a>(doc: &Document, provider: &'a Provider) -> io::Result<Vec<SavedAccount<'a>>> {
    let root = doc.value();
    let len = root.len().ok_or_else(|| invalid("fixture logins must be an array"))?;
    let agent = format!("plugin:{}", provider.id);
    let mut accounts = Vec::with_capacity(provider.accounts.len());
    for i in 0..len {
        let row = root.at(i).ok_or_else(|| invalid("invalid fixture login row"))?;
        if row.text(c"agent") != Some(&agent) {
            continue;
        }
        let account = provider.accounts.iter().find(|a| row.text(c"home") == Some(&a.slot))
            .ok_or_else(|| invalid("persisted fixture login has an unknown Bun slot"))?;
        let user = row.text(c"user").filter(|user| !user.is_empty())
            .ok_or_else(|| invalid("fixture login has no user label"))?;
        let id = public_id(root, &provider.id, user)?;
        if row.text(c"hidden").is_some_and(|value| !value.is_empty())
            || row.text(c"lapsed").is_some_and(|value| !value.is_empty())
            || row.get(c"offUntil").is_some()
            || accounts.iter().any(|a: &SavedAccount<'_>| {
                a.account.slot == account.slot || a.id.eq_ignore_ascii_case(&id) || a.user.eq_ignore_ascii_case(user)
            })
        {
            return Err(invalid("ambiguous or unsupported fixture login state"));
        }
        accounts.push(SavedAccount {
            account,
            id,
            user: user.into(),
            plan: row.text(c"plan").filter(|plan| !plan.is_empty()).map(str::to_owned),
            on: flag(row, c"on")?,
            first: flag(row, c"first")?,
        });
    }
    if accounts.is_empty() || accounts.len() != provider.accounts.len() {
        return Err(invalid("fixture logins must be seeded with every Bun slot"));
    }
    let first = accounts.iter().rposition(|a| a.first).unwrap_or(0);
    let mut active = accounts.remove(first);
    active.on = true;
    accounts.insert(0, active);
    Ok(accounts)
}

pub(crate) struct Failure {
    pub status: u16,
    message: String,
}

impl Failure {
    fn new(status: u16, message: impl Into<String>) -> Self {
        Self { status, message: message.into() }
    }

    fn accounts_unavailable(error: io::Error) -> Self {
        eprintln!("fixture account snapshot unavailable: {error}");
        Self::new(503, "could not read fixture plugin accounts")
    }

    pub fn body(&self) -> String {
        let typ = match self.status {
            400 => "invalid_request_error",
            404 => "not_found_error",
            _ => "api_error",
        };
        format!(r#"{{"error":{{"code":null,"message":{},"param":null,"type":"{typ}"}}}}"#, quote(&self.message))
    }
}

pub(crate) fn slot<'a>(dir: &Path, provider: &'a Provider, model: &Model, head: &str) -> Result<&'a str, Failure> {
    let doc = saved_rows(dir).map_err(Failure::accounts_unavailable)?;
    let accounts = provider_accounts(&doc, provider).map_err(Failure::accounts_unavailable)?;
    let stated = head.split("\r\n").skip(1).take_while(|line| !line.is_empty())
        .filter_map(|line| line.split_once(':'))
        .find(|(name, _)| name.eq_ignore_ascii_case(ACCOUNT_HEADER))
        .map(|(_, value)| value.trim()).filter(|value| !value.is_empty());
    let Some(raw) = stated else {
        return accounts.iter().find(|a| a.on && a.serves(model)).map(|a| a.account.slot.as_str())
            .ok_or_else(|| Failure::new(404, "no account serves this model"));
    };
    let decoded = unescape(raw, false).unwrap_or(Cow::Borrowed(raw));
    let wanted = decoded.trim();
    if let Some(account) = accounts.iter().find(|a| a.matches(&provider.id, raw, wanted)) {
        if account.serves(model) {
            return Ok(&account.account.slot);
        }
        return Err(Failure::new(400, format!("{ACCOUNT_HEADER}: {}'s plan doesn't list {}", account.user, model.id)));
    }
    let have = accounts.iter().filter(|a| a.on).map(|a| a.user.as_str()).collect::<Vec<_>>().join(", ");
    Err(Failure::new(404, format!("{ACCOUNT_HEADER}: no account {} serves this model; its accounts are {have}", quote(wanted))))
}

pub(crate) fn accounts_query(line: &str) -> Option<&str> {
    let target = line.strip_prefix("GET ")?.strip_suffix(" HTTP/1.1")?;
    let (path, query) = target.split_once('?').unwrap_or((target, ""));
    (path == ACCOUNTS_PATH).then_some(query)
}

pub(crate) fn list_accounts(query: &str, catalog: &Catalog, dir: &Path) -> Result<String, Failure> {
    let only = query_value(query, "provider").unwrap_or_default();
    let asked = query_value(query, "models").unwrap_or_default();
    let full = asked.trim().eq_ignore_ascii_case("full");
    let with_models = full || matches!(asked.trim().to_ascii_lowercase().as_str(), "1" | "true" | "yes");
    let doc = saved_rows(dir).map_err(Failure::accounts_unavailable)?;
    let mut rows = Vec::new();
    for provider in &catalog.providers {
        if !only.trim().is_empty() && !provider.id.eq_ignore_ascii_case(only.trim()) {
            continue;
        }
        let accounts = provider_accounts(&doc, provider).map_err(Failure::accounts_unavailable)?;
        let models = if with_models {
            provider.models.iter().filter(|model| accounts.iter().any(|a| a.on && a.serves(model)))
                .map(|model| if full { model.public_row(provider) } else { quote(&model.id) })
                .collect::<Vec<_>>().join(",")
        } else {
            String::new()
        };
        for a in accounts {
            let mut fields = vec![
                format!("\"provider\":{}", quote(&provider.id)),
                format!("\"providerName\":{}", quote(&provider.name)),
                format!("\"id\":{}", quote(&a.id)),
                format!("\"pin\":{}", quote(&format!("{}/{}", provider.id, a.id))),
                r#""kind":"account""#.into(),
                format!("\"label\":{}", quote(&a.user)),
                format!("\"user\":{}", quote(&a.user)),
                format!("\"on\":{}", a.on),
            ];
            if let Some(plan) = a.plan {
                fields.push(format!("\"plan\":{}", quote(&plan)));
            }
            if !models.is_empty() {
                fields.push(format!("\"models\":[{models}]"));
            }
            rows.push(format!("{{{}}}", fields.join(",")));
        }
    }
    Ok(format!(r#"{{"object":"list","data":[{}]}}"#, rows.join(",")))
}

fn query_value<'a>(query: &'a str, name: &str) -> Option<Cow<'a, str>> {
    query.split('&').find_map(|part| {
        let (key, value) = part.split_once('=').unwrap_or((part, ""));
        if unescape(key, true)? != name {
            return None;
        }
        unescape(value, true)
    })
}

fn unescape(input: &str, plus_is_space: bool) -> Option<Cow<'_, str>> {
    if !input.contains('%') && !(plus_is_space && input.contains('+')) {
        return Some(Cow::Borrowed(input));
    }
    let mut output = Vec::with_capacity(input.len());
    let mut bytes = input.bytes();
    while let Some(byte) = bytes.next() {
        output.push(match byte {
            b'%' => {
                let hi = char::from(bytes.next()?).to_digit(16)?;
                let lo = char::from(bytes.next()?).to_digit(16)?;
                (hi * 16 + lo) as u8
            }
            b'+' if plus_is_space => b' ',
            other => other,
        });
    }
    String::from_utf8(output).ok().map(Cow::Owned)
}

#[cfg(test)]
mod tests {
    use super::public_id;
    use crate::json::Document;

    #[test]
    fn the_public_namespace_preserves_the_first_matching_legacy_id() {
        let rows = Document::parse_fixture_roster(br#"[
            {"agent":"plugin:fakeco","user":"API key","id":"disk-only"},
            {"agent":"fakeco","user":" api KEY ","id":"Legacy-ID"},
            {"agent":"fakeco","user":"API key","id":"later-id"}
        ]"#).unwrap();
        assert_eq!(public_id(rows.value(), "fakeco", "API key").unwrap(), "Legacy-ID");
    }

    #[test]
    fn an_empty_first_legacy_id_uses_the_original_hash_fallback() {
        let rows = Document::parse_fixture_roster(br#"[
            {"agent":"plugin:fakeco","user":"API key","id":"disk-only"},
            {"agent":"FAKECO","user":"API key","id":"different-agent-case"},
            {"agent":"fakeco","user":" api KEY ","id":""},
            {"agent":"fakeco","user":"API key","id":"later-id"}
        ]"#).unwrap();
        assert_eq!(public_id(rows.value(), "fakeco", "API key").unwrap(), "ba71bd75de23fa0b");
    }
}
