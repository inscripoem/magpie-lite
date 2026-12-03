// Included in store.rs: retain its private-file lock, backup and atomic writer.

struct NamedField {
    value: Span,
    remove: Span,
}

fn named_field(data: &[u8], object: Span, key: &[u8]) -> io::Result<Option<NamedField>> {
    let mut at = leading(data, leading(data, object.start) + 1);
    let mut prior_comma = None;
    let mut found = None;
    while at < object.end - 1 && data.get(at) == Some(&b'"') {
        let begin = at;
        let key_end = string_end(data, at);
        let value = leading(data, leading(data, key_end) + 1);
        let end = value_end(data, value);
        let after = leading(data, end);
        if &data[at + 1..key_end - 1] == key {
            let remove = if data.get(after) == Some(&b',') { begin..after + 1 }
                else { prior_comma.unwrap_or(begin)..end };
            if found.replace(NamedField { value: value..end, remove }).is_some() {
                return Err(invalid("duplicate known fixture login/error field"));
            }
        }
        if data.get(after) != Some(&b',') { break; }
        prior_comma = Some(after);
        at = leading(data, after + 1);
    }
    Ok(found)
}

// The JSON has already been validated. This returns its exact original bytes.
pub(crate) fn object_field(data: &[u8], object: Span, key: &[u8]) -> io::Result<Option<Span>> {
    Ok(named_field(data, object, key)?.map(|field| field.value))
}

fn changed_lapse(data: &[u8], agent: &str, slot: &str, provider_name: &str, expired: bool) -> io::Result<Option<Vec<u8>>> {
    let doc = Document::parse_fixture_roster(data)?;
    let root = doc.value();
    let count = root.len().ok_or_else(|| invalid("fixture logins must be an array"))?;
    let mut at = leading(data, 0) + 1;
    let mut target = None;
    for index in 0..count {
        let start = leading(data, at);
        let end = value_end(data, start);
        at = leading(data, end) + 1;
        let row = root.at(index).ok_or_else(|| invalid("missing fixture login row"))?;
        if row.text(c"agent") != Some(agent) || row.text(c"home") != Some(slot) { continue; }
        if target.is_some() { return Err(invalid("duplicate fixture account identity")); }
        let user = row.text(c"user").filter(|s| !s.is_empty()).ok_or_else(|| invalid("fixture account has no user"))?;
        let value = if expired { format!("{user}'s {provider_name} sign-in has expired — sign in again") } else { String::new() };
        let field = named_field(data, start..end, b"lapsed")?;
        if row.has(c"lapsed") != field.is_some() { return Err(invalid("noncanonical fixture lapsed field")); }
        if row.text(c"lapsed").unwrap_or_default() == value { return Ok(None); }
        let mut next = data.to_vec();
        match (field, expired) {
            (Some(field), true) => { next.splice(field.value, crate::json::quote(&value).bytes()); }
            (Some(field), false) => { next.splice(field.remove, []); }
            (None, true) => {
                let insertion = format!("\"lapsed\":{},", crate::json::quote(&value));
                next.splice(start + 1..start + 1, insertion.bytes());
            }
            (None, false) => return Ok(None),
        }
        Document::parse_fixture_roster(&next)?;
        target = Some(next);
    }
    Ok(target)
}

pub(crate) fn sign_in(dir: &Path, provider: &str, slot: &str, provider_name: &str, expired: bool) -> io::Result<()> {
    let path = dir.join("logins.json");
    let _lock = lock(&path.with_extension("json.lock"))?;
    let raw = read(&path)?;
    let Some(next) = changed_lapse(&raw, &format!("plugin:{provider}"), slot, provider_name, expired)? else { return Ok(()); };
    let backup = path.with_extension("json.bak");
    match read(&backup) {
        Ok(previous) if previous == raw => {}
        Ok(_) => replace(&backup, &raw)?,
        Err(error) if error.kind() == io::ErrorKind::NotFound => replace(&backup, &raw)?,
        Err(error) => return Err(error),
    }
    replace(&path, &next)
}

#[cfg(test)]
mod lapse_tests {
    use super::*;

    #[test]
    fn lapse_changes_only_the_identified_original_row_and_can_be_removed() {
        let raw = br#"[{"id":"keep-id","agent":"plugin:renewco","user":"one","home":"renewco","future":9007199254740993},{"agent":"plugin:renewco","home":"renewco#2","user":"two","id":"original","unknown":{"quoted":"a,b"}}]"#;
        let next = changed_lapse(raw, "plugin:renewco", "renewco#2", "RenewCo", true).unwrap().unwrap();
        let untouched = b"\"future\":9007199254740993}";
        assert!(next.windows(untouched.len()).any(|w| w == untouched));
        let value = Document::parse_fixture_roster(&next).unwrap();
        assert_eq!(value.value().at(1).unwrap().text(c"id"), Some("original"));
        assert_eq!(value.value().at(1).unwrap().text(c"lapsed"), Some("two's RenewCo sign-in has expired — sign in again"));
        assert!(changed_lapse(&next, "plugin:renewco", "renewco#2", "RenewCo", true).unwrap().is_none());
        let restored = changed_lapse(&next, "plugin:renewco", "renewco#2", "RenewCo", false).unwrap().unwrap();
        assert_eq!(restored, raw);
    }
}
