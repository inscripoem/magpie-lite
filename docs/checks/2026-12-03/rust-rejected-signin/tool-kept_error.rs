//! Small Chat JSON error projection for the unchanged Renew refusal oracle.
use crate::{chat_unary::parse_chat_json, invalid, json::quote, store};
use std::io;

pub const LIMIT: usize = 1 << 20;

pub fn authentication(body: &[u8]) -> bool {
    parse_chat_json(body).ok().is_some_and(|doc| doc.value().get(c"error").is_some_and(|error| {
        error.text(c"type") == Some("authentication_error") || error.text(c"code") == Some("invalid_api_key")
    }))
}

pub fn qualify(body: &[u8], name: &str, status: u16, request_id: Option<&str>) -> io::Result<Vec<u8>> {
    let doc = parse_chat_json(body)?;
    let error = doc.value().get(c"error").ok_or_else(|| invalid("fixture JSON response has no error object"))?;
    let words = error.text(c"message").ok_or_else(|| invalid("fixture JSON error has no message"))?;
    let code = [c"code", c"type", c"status"].into_iter().find_map(|key| {
        let value = error.get(key)?;
        let text = value.string().map(str::to_owned).or_else(|| value.number().map(|n| n.to_string()))?;
        let text = text.trim();
        (!text.is_empty() && text != "error" && text != "0").then(|| text.to_owned())
    });
    let mut named = vec![format!("HTTP {status}")];
    if let Some(code) = code.filter(|code| code != &status.to_string() && !words.contains(code)) { named.push(code); }
    if let Some(id) = request_id.or_else(|| doc.value().text(c"request_id")).filter(|id| !id.is_empty() && !words.contains(id)) {
        named.push(format!("request id {id}"));
    }
    let prefix = format!("{name}:");
    let mut message = if words.starts_with(&prefix) { words.to_owned() } else { format!("{name}: {words}") };
    message.push_str(&format!(" ({})", named.join(", ")));
    let root = body.iter().position(|b| !b.is_ascii_whitespace()).ok_or_else(|| invalid("empty JSON error"))?;
    let end = body.iter().rposition(|b| !b.is_ascii_whitespace()).unwrap() + 1;
    let object = store::object_field(body, root..end, b"error")?.ok_or_else(|| invalid("noncanonical fixture error object"))?;
    let field = store::object_field(body, object, b"message")?.ok_or_else(|| invalid("noncanonical fixture error message"))?;
    let mut output = body.to_vec();
    output.splice(field, quote(&message).bytes());
    Ok(output)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn refusal_keeps_all_unknown_fields_and_only_replaces_message_bytes() {
        let raw = br#"{ "extra":9007199254740993, "error":{"message":"no access","type":"authentication_error","code":"invalid_api_key","future":{"a":[1,2]}} }"#;
        let output = qualify(raw, "RenewCo", 401, None).unwrap();
        let expected = br#"{ "extra":9007199254740993, "error":{"message":"RenewCo: no access (HTTP 401, invalid_api_key)","type":"authentication_error","code":"invalid_api_key","future":{"a":[1,2]}} }"#;
        assert_eq!(output, expected);
    }
}
