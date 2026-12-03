//! Preserve the last usable plugin model lists when a relist fails.
//!
//! This follows `keepListed` and `keepUnloaded` in the pinned Go plugin
//! provider manager. Values retain fields that newer plugins add.

use serde_json::Value;
use std::collections::{HashMap, HashSet};

fn text<'a>(value: &'a Value, key: &str) -> &'a str {
    value.get(key).and_then(Value::as_str).unwrap_or("")
}

fn failed(value: &Value) -> bool {
    value.get("fellBack").and_then(Value::as_bool) == Some(true)
}

fn nonempty_models(value: &Value) -> Option<&Value> {
    value
        .get("models")
        .filter(|models| models.as_array().is_some_and(|rows| !rows.is_empty()))
}

fn clear_failure(value: &mut Value) {
    if let Some(object) = value.as_object_mut() {
        object.remove("fellBack");
        object.remove("listError");
    }
}

/// Merge a fresh host listing with the last successful listing. `installed`
/// contains every installed spec, including disabled plugins, as in Go's list.
pub fn reconcile(current: &mut Vec<Value>, previous: &[Value], installed: &HashSet<String>) {
    let by_spec_id: HashMap<_, _> = previous
        .iter()
        .map(|provider| {
            (
                (
                    text(provider, "spec").to_owned(),
                    text(provider, "id").to_owned(),
                ),
                provider,
            )
        })
        .collect();

    for provider in current.iter_mut() {
        let key = (
            text(provider, "spec").to_owned(),
            text(provider, "id").to_owned(),
        );
        let Some(last) = by_spec_id.get(&key) else {
            continue;
        };
        if failed(provider) && !failed(last) {
            if let Some(models) = nonempty_models(last) {
                if let Some(object) = provider.as_object_mut() {
                    object.insert("models".into(), models.clone());
                }
                clear_failure(provider);
                if let Some(first) = provider
                    .get_mut("accounts")
                    .and_then(Value::as_array_mut)
                    .and_then(|accounts| accounts.first_mut())
                {
                    if first.get("models").is_none_or(Value::is_null) {
                        clear_failure(first);
                    }
                }
            }
        }
        let old_accounts = last.get("accounts").and_then(Value::as_array);
        if let (Some(accounts), Some(old_accounts)) = (
            provider.get_mut("accounts").and_then(Value::as_array_mut),
            old_accounts,
        ) {
            for account in accounts {
                if !failed(account) {
                    continue;
                }
                if let Some(old) = old_accounts.iter().find(|old| {
                    text(old, "key") == text(account, "key")
                        && !failed(old)
                        && nonempty_models(old).is_some()
                }) {
                    let models = nonempty_models(old).unwrap().clone();
                    if let Some(object) = account.as_object_mut() {
                        object.insert("models".into(), models);
                    }
                    clear_failure(account);
                }
            }
        }
    }

    let told: HashSet<_> = current
        .iter()
        .map(|provider| text(provider, "spec").to_owned())
        .collect();
    let ids: HashSet<_> = current
        .iter()
        .map(|provider| text(provider, "id").to_owned())
        .collect();
    for provider in previous {
        let spec = text(provider, "spec");
        if installed.contains(spec) && !told.contains(spec) && !ids.contains(text(provider, "id")) {
            current.push(provider.clone());
        }
    }
}
