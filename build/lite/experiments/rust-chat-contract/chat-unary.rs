//! Bounded fixture aggregation of one OpenAI-compatible Chat SSE choice.
use crate::{invalid, json::{quote, Document, Value}};
use std::collections::BTreeMap;
use std::ffi::CStr;
use std::io::{self, Read};
use std::time::{SystemTime, UNIX_EPOCH};

const MAX_EVENT_BYTES: usize = 128 << 10;
const MAX_REPLY_BYTES: usize = 2 << 20;

#[derive(Default)]
struct Tool {
    id: String,
    name: String,
    arguments: String,
}

#[derive(Default)]
struct Usage {
    prompt: i64,
    output: i64,
    cache_read: i64,
    cache_write: i64,
    reasoning: i64,
}

impl Usage {
    fn see(&mut self, usage: Value<'_>) {
        fn num(object: Value<'_>, field: &CStr) -> i64 {
            object.get(field).and_then(|v| v.number()).unwrap_or_default().max(0)
        }
        fn update(out: &mut i64, count: i64) { if count > 0 { *out = count; } }
        update(&mut self.prompt, num(usage, c"prompt_tokens"));
        update(&mut self.output, num(usage, c"completion_tokens"));
        let detail = usage.get(c"prompt_tokens_details");
        let read = [detail.map(|v| num(v, c"cached_tokens")).unwrap_or(0), num(usage, c"prompt_cache_hit_tokens"),
                    num(usage, c"cached_tokens"), num(usage, c"num_cached_tokens")];
        let mut read = read.into_iter().find(|&n| n > 0).unwrap_or(0);
        let mut write = detail.map(|v| num(v, c"cache_write_tokens")).unwrap_or(0);
        if read == 0 && write == 0 {
            read = num(usage, c"cache_read_input_tokens");
            write = num(usage, c"cache_creation_input_tokens");
        }
        update(&mut self.cache_read, read);
        update(&mut self.cache_write, write);
        let reasoning = usage.get(c"completion_tokens_details").map(|v| num(v, c"reasoning_tokens")).unwrap_or(0);
        update(&mut self.reasoning, if reasoning > 0 { reasoning } else { num(usage, c"reasoning_tokens") });
    }

    fn json(&self) -> String {
        let prompt = self.prompt.max(self.cache_read.saturating_add(self.cache_write));
        format!(concat!("{{\"completion_tokens\":{},\"completion_tokens_details\":{{\"reasoning_tokens\":{}}},",
                        "\"prompt_tokens\":{prompt},\"prompt_tokens_details\":{{\"cache_write_tokens\":{},\"cached_tokens\":{}}},",
                        "\"total_tokens\":{}}}"), self.output, self.reasoning, self.cache_write, self.cache_read,
                prompt.saturating_add(self.output), prompt=prompt)
    }
}

#[derive(Default)]
pub struct Aggregate {
    line: Vec<u8>,
    event: Vec<u8>,
    bytes: usize,
    id: Option<String>,
    choice: Option<i64>,
    content: String,
    reasoning: String,
    tools: BTreeMap<i64, Tool>,
    usage: Usage,
    finish: Option<&'static str>,
    done: bool,
}

impl Aggregate {
    pub fn push(&mut self, bytes: &[u8]) -> io::Result<()> {
        self.bytes += bytes.len();
        if self.bytes > MAX_REPLY_BYTES { return Err(invalid("fixture Chat reply exceeded its aggregation limit")); }
        for segment in bytes.split_inclusive(|&b| b == b'\n') {
            if self.line.len() + segment.len() > MAX_EVENT_BYTES { return Err(invalid("fixture SSE line too large")); }
            self.line.extend_from_slice(segment);
            if !segment.ends_with(b"\n") { continue; }
            let mut line = self.line.as_slice().strip_suffix(b"\n").unwrap();
            line = line.strip_suffix(b"\r").unwrap_or(line);
            if line.is_empty() && !self.event.is_empty() {
                let mut event = std::mem::take(&mut self.event);
                self.decode(&event)?;
                event.clear();
                self.event = event;
            } else if let Some(data) = line.strip_prefix(b"data:") {
                let data = data.strip_prefix(b" ").unwrap_or(data);
                if self.event.len() + data.len() + 1 > MAX_EVENT_BYTES { return Err(invalid("fixture SSE event too large")); }
                if !self.event.is_empty() { self.event.push(b'\n'); }
                self.event.extend_from_slice(data);
            }
            self.line.clear();
        }
        Ok(())
    }

    fn decode(&mut self, data: &[u8]) -> io::Result<()> {
        if self.done { return Err(invalid("data after the Chat completion marker")); }
        if data.trim_ascii() == b"[DONE]" { self.done = true; return Ok(()); }
        let doc = parse_chat_json(data).map_err(|_| invalid("invalid upstream SSE JSON"))?;
        let root = doc.value();
        if let Some(error) = root.get(c"error") {
            return Err(invalid(error.text(c"message").or_else(|| error.string()).unwrap_or("upstream stream failed")));
        }
        let choices = root.get(c"choices").and_then(|v| v.len().map(|len| (v, len)))
            .filter(|(_, n)| *n <= 32).ok_or_else(|| invalid("invalid fixture Chat choices"))?;
        if self.id.is_none() { self.id = Some(root.text(c"id").unwrap_or_default().to_owned()); }
        for n in 0..choices.1 {
            let choice = choices.0.at(n).ok_or_else(|| invalid("missing fixture Chat choice"))?;
            if let Some(index) = choice.get(c"index").and_then(parse_index) {
                if *self.choice.get_or_insert(index) != index { continue; }
            }
            if let Some(delta) = choice.get(c"delta") { self.delta(delta)?; }
            if let Some(reason) = choice.text(c"finish_reason").filter(|s| !s.is_empty()) {
                self.finish = Some(match reason {
                    "length" => "length",
                    "tool_calls" | "function_call" => "tool_calls",
                    "content_filter" | "sensitive" => "content_filter",
                    _ => "stop",
                });
            }
        }
        if let Some(usage) = root.get(c"usage") { self.usage.see(usage); }
        Ok(())
    }

    fn delta(&mut self, delta: Value<'_>) -> io::Result<()> {
        if let Some(value) = [c"reasoning_content", c"reasoning", c"reasoning_text"].into_iter()
            .find_map(|key| delta.text(key).filter(|value| !value.is_empty())) {
            self.reasoning.push_str(value);
        }
        if let Some(value) = delta.get(c"content") {
            let text = value.string().ok_or_else(|| invalid("expected text Chat content"))?;
            let thought = delta.get(c"extra_content").and_then(|v| v.get(c"google"))
                .and_then(|v| v.get(c"thought")).and_then(|v| v.boolean()) == Some(true);
            if thought { self.reasoning.push_str(text); } else { self.content.push_str(text); }
        }
        if let Some(calls) = delta.get(c"tool_calls") {
            let count = calls.len().filter(|&n| n <= 64).ok_or_else(|| invalid("invalid Chat tool deltas"))?;
            for i in 0..count {
                let part = calls.at(i).ok_or_else(|| invalid("tool delta missing"))?;
                let index = part.get(c"index").and_then(parse_index).unwrap_or(i as i64);
                if index > 63 { return Err(invalid("tool index outside fixture limit")); }
                let call = self.tools.entry(index).or_default();
                if let Some(id) = part.text(c"id").filter(|s| !s.is_empty()) {
                    if !call.id.is_empty() && id != call.id { return Err(invalid("tool ID changed within its index")); }
                    if call.id.is_empty() { call.id.push_str(id); }
                }
                if let Some(f) = part.get(c"function") {
                    if let Some(name) = f.text(c"name").filter(|s| !s.is_empty()) {
                        if call.name.is_empty() { call.name.push_str(name); }
                    }
                    if let Some(args) = f.text(c"arguments") { call.arguments.push_str(args); }
                }
            }
        }
        Ok(())
    }

    pub fn finish(self, model: &str) -> io::Result<String> {
        if !self.line.is_empty() || !self.event.is_empty() || (!self.done && self.finish.is_none()) {
            return Err(invalid("the reply ended before it was complete"));
        }
        let mut id = self.id.ok_or_else(|| invalid("empty Chat stream"))?;
        if id.is_empty() { id = fresh_id()?; }
        if !id.starts_with("chatcmpl-") { id.insert_str(0, "chatcmpl-"); }
        let content = if self.content.is_empty() { "null".to_owned() } else { quote(&self.content) };
        let mut message = format!("{{\"content\":{content},\"role\":\"assistant\"");
        if !self.reasoning.is_empty() {
            message.push_str(",\"reasoning_content\":");
            message.push_str(&quote(&self.reasoning));
        }
        if !self.tools.is_empty() {
            let mut entries = Vec::with_capacity(self.tools.len());
            for tool in self.tools.into_values() {
                if tool.name.is_empty() { return Err(invalid("incomplete Chat tool name")); }
                let id = if tool.id.is_empty() { format!("call_{}", fresh_id()?) } else { tool.id };
                let args = if tool.arguments.trim().is_empty() { "{}" } else { &tool.arguments };
                let valid = parse_chat_json(args.as_bytes()).ok().is_some_and(|a| a.value().entries().is_some());
                if !valid { return Err(invalid("incomplete Chat tool arguments")); }
                entries.push(format!("{{\"function\":{{\"arguments\":{},\"name\":{}}},\"id\":{},\"type\":\"function\"}}",
                                     quote(args), quote(&tool.name), quote(&id)));
            }
            message.push_str(",\"tool_calls\":[");
            message.push_str(&entries.join(","));
            message.push(']');
        }
        message.push('}');
        let created = SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_secs();
        Ok(format!(concat!("{{\"choices\":[{{\"finish_reason\":{},\"index\":0,\"message\":{}}}],",
                           "\"created\":{},\"id\":{},\"model\":{},\"object\":\"chat.completion\",\"usage\":{}}}"),
                   quote(self.finish.unwrap_or("stop")), message, created, quote(&id), quote(model), self.usage.json()))
    }
}

pub fn parse_chat_json(bytes: &[u8]) -> io::Result<Document> {
    use std::fmt::Write as _;
    if bytes.is_ascii() { return Document::parse(bytes); }
    let text = std::str::from_utf8(bytes).map_err(|_| invalid("invalid UTF-8 in Chat JSON"))?;
    // This fixture's json-c strict tokener refuses literal non-ASCII bytes.
    // Keep its syntax checks by escaping only valid UTF-8 inside strings.
    let mut ascii = String::with_capacity(bytes.len());
    let mut quoted = false;
    let mut escaped = false;
    for c in text.chars() {
        if c.is_ascii() {
            ascii.push(c);
            if escaped { escaped = false; }
            else if c == '"' { quoted = !quoted; }
            else if c == '\\' && quoted { escaped = true; }
        } else {
            if !quoted || escaped { return Err(invalid("invalid non-ASCII JSON syntax")); }
            for unit in c.encode_utf16(&mut [0; 2]) {
                write!(ascii, "\\u{unit:04x}").unwrap();
            }
        }
    }
    Document::parse(ascii.as_bytes())
}

fn parse_index(value: Value<'_>) -> Option<i64> {
    if let Some(n) = value.number() { return (n >= 0).then_some(n); }
    let owned;
    let text = if let Some(text) = value.string() { text } else { owned = value.compact().ok()?; &owned };
    let n: f64 = text.parse().ok()?;
    (n >= 0.0 && n < i64::MAX as f64 && n.fract() == 0.0).then_some(n as i64)
}

fn fresh_id() -> io::Result<String> {
    let mut bytes = [0u8; 16];
    std::fs::File::open("/dev/urandom")?.read_exact(&mut bytes)?;
    Ok(format!("{:032x}", u128::from_be_bytes(bytes)))
}
