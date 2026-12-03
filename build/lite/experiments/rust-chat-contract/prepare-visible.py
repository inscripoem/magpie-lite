#!/usr/bin/env python3
"""Patch only the fixture's successful Chat response header handling."""
import argparse
from hashlib import sha256
import json
from pathlib import Path


BASE_MANIFEST = "5ea9eee3a43225b520cde4133caa5f4a0308ecdceb57426a40a0d3b6aefec842"


def changed(source, changes):
    for before, after in changes:
        if source.count(before) != 1:
            raise ValueError(f"expected one source anchor {before!r}")
        source = source.replace(before, after)
    return source


HOST = (
    ("    Head(u16, String),", "    Head(ResponseHead),"),
    ("impl Event {", '''pub struct ResponseHead {
    pub status: u16,
    pub mime: String,
    pub request_id: Option<String>,
    pub x_request_id: Option<String>,
}

impl Event {'''),
    ('''                let mime = value.get(c"headers").and_then(|v| v.text(c"content-type"))
                    .unwrap_or("application/octet-stream");''', '''                let headers = value.get(c"headers");
                let mime = headers.and_then(|v| v.text(c"content-type")).unwrap_or("application/octet-stream");'''),
    ("                Event::Head(status as u16, mime.to_owned())", '''                let request_id = if status < 400 { selected_header(headers, c"request-id") } else { None };
                let x_request_id = if status < 400 { selected_header(headers, c"x-request-id") } else { None };
                Event::Head(ResponseHead { status: status as u16, mime: mime.to_owned(), request_id, x_request_id })'''),
    ("pub struct Call {", '''fn selected_header(headers: Option<crate::json::Value<'_>>, name: &std::ffi::CStr) -> Option<String> {
    let value = headers?.text(name)?;
    if value.is_empty() || value.bytes().any(|b| b != b'\\t' && (b < 32 || b == 127)) {
        return None;
    }
    Some(value.to_owned())
}

pub struct Call {'''),
)

MAIN = (
    ("    let (status, mime) = match next_event(stream, &call)? {\n        Event::Head(status, mime) => (status, mime),",
     "    let head = match next_event(stream, &call)? {\n        Event::Head(head) => head,"),
    ('''    write!(stream, "HTTP/1.1 {status} Fixture\\r\\nConnection: close\\r\\nContent-Type: {mime}\\r\\nTransfer-Encoding: chunked\\r\\n\\r\\n")?;
    let mut output = chat_tail::Output::new(stream, &mime);''', '''    let (status, mime) = (head.status, &head.mime);
    write!(stream, "HTTP/1.1 {status} Fixture\\r\\nConnection: close\\r\\nContent-Type: {mime}\\r\\nTransfer-Encoding: chunked\\r\\n")?;
    if let Some(id) = head.request_id {
        write!(stream, "Request-Id: {id}\\r\\n")?;
    }
    if let Some(id) = head.x_request_id {
        write!(stream, "X-Request-Id: {id}\\r\\n")?;
    }
    if status < 400 && mime.split(';').next() == Some("text/event-stream") {
        stream.write_all(b"Cache-Control: no-cache\\r\\nX-Accel-Buffering: no\\r\\n")?;
    }
    stream.write_all(b"\\r\\n")?;
    let mut output = chat_tail::Output::new(stream, mime);'''),
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("half_close_source", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    manifest = (args.half_close_source / "source-hashes.json").read_bytes()
    if sha256(manifest).hexdigest() != BASE_MANIFEST:
        raise ValueError("half-close source provenance changed")
    source = {}
    for name, digest in json.loads(manifest)["generated"].items():
        data = (args.half_close_source / name).read_bytes()
        if sha256(data).hexdigest() != digest:
            raise ValueError(f"half-close source changed {name}")
        source[name] = data
    source["main.rs"] = changed(source["main.rs"].decode(), MAIN).encode()
    source["host.rs"] = changed(source["host.rs"].decode(), HOST).encode()
    args.out.mkdir(parents=True, exist_ok=False)
    for name, data in source.items():
        (args.out / name).write_bytes(data)
    provenance = {"half_close_manifest_sha256": BASE_MANIFEST,
                  "generated": {name: sha256(data).hexdigest() for name, data in source.items()}}
    (args.out / "source-hashes.json").write_text(json.dumps(provenance, indent=2) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
