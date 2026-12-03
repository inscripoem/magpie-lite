#!/usr/bin/env python3
"""Compose bounded non-stream Chat with the separately verified response headers."""
import argparse
from hashlib import sha256
import json
from pathlib import Path


VISIBLE = "a3b631f89620745d7af48a7051ebbf6953a4284d7d0049b88b99c2fd7758289c"


def apply(data, edits):
    text = data.decode()
    for before, after in edits:
        if text.count(before) != 1:
            raise ValueError(f"expected one source anchor {before!r}")
        text = text.replace(before, after)
    return text.encode()


MAIN = (
    ("mod chat_tail;", "mod chat_tail;\nmod chat_unary;"),
    ('''    if value.get(c"stream").and_then(|v| v.boolean()) != Some(true) || value.get(c"messages").and_then(|v| v.len()) != Some(1) {
        return reply(stream, 400, "{\\\"error\\\":\\\"fixture only serves one chat SSE request shape\\\"}");
    }''', '''    let whole = match value.get(c"stream").map(|v| v.boolean()) {
        None | Some(Some(false)) => true,
        Some(Some(true)) => false,
        Some(None) => return reply(stream, 400, "{\\\"error\\\":\\\"expected boolean stream\\\"}"),
    };
    if value.get(c"messages").and_then(|v| v.len()) != Some(1) {
        return reply(stream, 400, "{\\\"error\\\":\\\"fixture only serves one chat message\\\"}");
    }'''),
    ('''    data.replace_string(c"model", route.model)?;
    let body''', '''    data.replace_string(c"model", route.model)?;
    if whole {
        data.replace_json(c"stream", b"true\\n")?;
        data.replace_json(c"stream_options", br#"{"include_usage":true}"#)?;
    }
    let body'''),
    ("body.as_bytes(), permit.as_ref().map(|p| p.params.as_str()))?;", "body.as_bytes(), permit.as_ref().map(|p| p.params.as_str()), whole)?;"),
    ("    let (status, mime) = (head.status, &head.mime);", '''    if whole { return unary_reply(stream, route, head, call, permit.as_ref()); }
    let (status, mime) = (head.status, &head.mime);'''),
    ("fn serve(stream: &TcpStream, state: &State)", '''fn unary_reply(mut stream: &TcpStream, route: &Route, head: host::ResponseHead,
               mut call: Call, permit: Option<&upload::Permit>) -> io::Result<()> {
    // Public headers wait for successful aggregation: no partial reply can be
    // mistaken for an answer, and this path never repeats the vendor call.
    let response = if head.status >= 400 {
        Err(invalid(&format!("upstream HTTP {}", head.status)))
    } else if head.mime.split(';').next() != Some("text/event-stream") {
        Err(invalid("did not stream: unexpected reply"))
    } else {
        consume_unary(stream, &mut call, permit, &route.id)
    };
    drop(call);
    let (status, body) = match response {
        Ok(body) => (200, body),
        Err(error) => (502, format!("{{\\\"error\\\":{{\\\"code\\\":null,\\\"message\\\":{},\\\"param\\\":null,\\\"type\\\":\\\"api_error\\\"}}}}",
                        quote(&format!("{}: {error}", route.name)))),
    };
    write!(stream, "HTTP/1.1 {status} Fixture\\r\\nContent-Type: application/json\\r\\nContent-Length: {}\\r\\nConnection: close\\r\\n", body.len())?;
    if let Some(id) = head.request_id { write!(stream, "Request-Id: {id}\\r\\n")?; }
    if let Some(id) = head.x_request_id { write!(stream, "X-Request-Id: {id}\\r\\n")?; }
    stream.write_all(b"\\r\\n")?;
    stream.write_all(body.as_bytes())
}

fn consume_unary(stream: &TcpStream, call: &mut Call, permit: Option<&upload::Permit>, model: &str) -> io::Result<String> {
    let mut aggregate = chat_unary::Aggregate::default();
    let mut uploaded = false;
    let mut source_cut = false;
    loop {
        match next_event(stream, call)? {
            Event::Upload if !uploaded => {
                let transfer = permit.ok_or_else(|| invalid("ungranted fixture upload"))?.take(stream)?
                    .relay(&mut |bytes| aggregate.push(bytes))?;
                source_cut = matches!(transfer, upload::End::SourceCut);
                uploaded = true;
            }
            Event::Chunk(bytes) if !uploaded => {
                aggregate.push(&bytes)?;
                call.credit(bytes.len())?;
            }
            Event::Result(None) => {
                call.finish();
                return if source_cut { Err(invalid("unexpected EOF")) } else { aggregate.finish(model) };
            }
            Event::Error(why) => { call.finish(); return Err(invalid(&why)); }
            _ => return Err(invalid("unexpected Bun stream event")),
        }
    }
}

fn serve(stream: &TcpStream, state: &State)'''),
    (".take(stream)?.relay(&mut output)?;", ".take(stream)?.relay(&mut |bytes| output.push(bytes))?;"),
    ("serve_stream(stream, state, Document::parse(&bytes)?)", "serve_stream(stream, state, chat_unary::parse_chat_json(&bytes)?)"),
)

HOST = (
    ("permit: Option<&str>) -> io::Result<Call>", "permit: Option<&str>, whole: bool) -> io::Result<Call>"),
    ('\\"accept\\":\\"text/event-stream\\"', '\\"accept\\":{}'),
    ("quote(&encode(body)), WINDOW);", '''quote(if whole { "application/json, text/event-stream" } else { "text/event-stream" }),
            quote(&encode(body)), WINDOW);'''),
)

UPLOAD = (
    ("use crate::{chat_tail::Output, invalid", "use crate::{invalid"),
    ("downstream: &mut Output<'_>", "downstream: &mut impl FnMut(&[u8]) -> io::Result<()>"),
    ("dst: &mut Output<'_>", "dst: &mut impl FnMut(&[u8]) -> io::Result<()>"),
    ("dst.push(&buf[..n])?;", "dst(&buf[..n])?;"),
)

JSON = (("    pub fn replace_string(", '''    pub fn replace_json(&mut self, key: &CStr, source: &[u8]) -> io::Result<()> {
        if self.value().kind() != 4 { return Err(bad_json()); }
        let value = Self::parse(source)?;
        if unsafe { json_object_object_add(self.0.as_ptr(), key.as_ptr(), value.0.as_ptr()) } != 0 {
            return Err(bad_json());
        }
        // On success the JSON object holds the only reference to the value.
        std::mem::forget(value);
        Ok(())
    }

    pub fn replace_string('''),)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("visible_source", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    manifest = (args.visible_source / "source-hashes.json").read_bytes()
    if sha256(manifest).hexdigest() != VISIBLE:
        raise ValueError("successful response header source attribution differs")
    source = {}
    for name, digest in json.loads(manifest)["generated"].items():
        data = (args.visible_source / name).read_bytes()
        if sha256(data).hexdigest() != digest:
            raise ValueError(f"visible source changed {name}")
        source[name] = data
    for name, patches in (("main.rs", MAIN), ("host.rs", HOST), ("upload.rs", UPLOAD), ("json.rs", JSON)):
        source[name] = apply(source[name], patches)
    source["chat_unary.rs"] = Path(__file__).with_name("chat-unary.rs").read_bytes()
    args.out.mkdir(parents=True, exist_ok=False)
    for name, data in source.items():
        (args.out / name).write_bytes(data)
    attribution = {"input_visible_manifest": VISIBLE,
                   "generated": {name: sha256(data).hexdigest() for name, data in source.items()}}
    (args.out / "source-hashes.json").write_text(json.dumps(attribution, indent=2) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
