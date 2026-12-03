#!/usr/bin/env python3
"""Build a separate Rust probe for the verified graceful source-error sender."""
import argparse
from hashlib import sha256
import json
from pathlib import Path


FROZEN = {
    "main.rs": "b3ba8ccf420df3e9c01b9676cfe3e9829fda2c163da7bd6db9e5d00731746bec",
    "host.rs": "7e0b0c436946f55b292ca91008dc8aa0e2d21d7e973b5d646c2ff96fa85a892a",
    "json.rs": "214f42f3fdcc3e66a3a92255b99a7c0f844ad0dc63d400393bc3f5b1f0a187c7",
    "upload.rs": "cd7f3ae4cc24d4edfc6049081e4465fe10aa8f6c41f47a91bf43d2101f229cdc",
    "socket-host.js": "3c871a8de95b62f843bc0a3fc5ea0cb9e0e9ffbf73966a9926c2201d63187439",
}
HALF_CLOSE = "3b4ded79b8a0debd63d8d8315062ea4bf8d4e62598d39f83334127d146b7e812"


def apply(source, edits):
    for anchor, replacement in edits:
        if source.count(anchor) != 1:
            raise ValueError(f"expected one source anchor {anchor!r}")
        source = source.replace(anchor, replacement)
    return source


MAIN_EDITS = (
    ("mod upload;", "mod upload;\nmod chat_tail;"),
    ("model, npm: npm.to_owned(), keys })", '''model, npm: npm.to_owned(), keys,
                name: row.text(c"name").ok_or_else(|| invalid("provider name missing"))?.to_owned() })'''),
    ("    keys: Vec<String>,", "    keys: Vec<String>,\n    name: String,"),
    ("    let mut uploaded = false;", '''    let mut output = chat_tail::Output::new(stream, &mime);
    let mut uploaded = false;
    let mut source_cut = false;'''),
    ('''                permit.as_ref().ok_or_else(|| invalid("ungranted fixture upload"))?.take(stream)?.relay(stream)?;
                uploaded = true;''', '''                let transfer = permit.as_ref().ok_or_else(|| invalid("ungranted fixture upload"))?
                    .take(stream)?.relay(&mut output)?;
                source_cut = matches!(transfer, upload::End::SourceCut);
                uploaded = true;'''),
    ('''                write!(stream, "{:x}\\r\\n", body.len())?;
                stream.write_all(&body)?;
                stream.write_all(b"\\r\\n")?;''', '''                output.push(&body)?;'''),
    ('''                return stream.write_all(b"0\\r\\n\\r\\n");''', '''                // A failed internal transport does not become a clean public EOF.
                return if source_cut { output.fail(&route.name, "unexpected EOF") } else { output.finish() };'''),
    ('            Event::Error(why) => { call.finish(); return Err(invalid(&why)); }',
     '            Event::Error(why) => { call.finish(); return output.fail(&route.name, &why); }'),
)

UPLOAD_EDITS = (
    ("use crate::{invalid, json::quote, peer_closed, STOP, TIMEOUT};", "use crate::{chat_tail::Output, invalid, json::quote, peer_closed, STOP, TIMEOUT};"),
    ("impl Upload {", "pub enum End { Complete, SourceCut }\n\nimpl Upload {"),
    ('''    pub fn relay(mut self, mut downstream: &TcpStream) -> io::Result<()> {
        match self.copy_chunks(&mut downstream) {
            Ok(()) => {
                self.incoming.get_mut().write_all(b"HTTP/1.1 204 No Content\\r\\nConnection: close\\r\\n\\r\\n")?;
                note(self.report.as_ref(), b"complete\\n")
            }''', '''    pub fn relay(mut self, downstream: &mut Output<'_>) -> io::Result<End> {
        match self.copy_chunks(downstream) {
            Ok(End::Complete) => {
                self.incoming.get_mut().write_all(b"HTTP/1.1 204 No Content\\r\\nConnection: close\\r\\n\\r\\n")?;
                note(self.report.as_ref(), b"complete\\n")?;
                Ok(End::Complete)
            }
            Ok(End::SourceCut) => {
                self.incoming.get_mut().write_all(b"HTTP/1.1 502 Bad Gateway\\r\\nConnection: close\\r\\nContent-Length: 0\\r\\n\\r\\n")?;
                note(self.report.as_ref(), b"source-cut\\n")?;
                Ok(End::SourceCut) // Continue to read the original Bun error on the control channel.
            }'''),
    ("    fn copy_chunks(&mut self, dst: &mut &TcpStream) -> io::Result<()> {",
     "    fn copy_chunks(&mut self, dst: &mut Output<'_>) -> io::Result<End> {"),
    ("            (&mut self.incoming).take(34).read_until(b'\\n', &mut line)?;", '''            if (&mut self.incoming).take(34).read_until(b'\\n', &mut line)? == 0 {
                // End between complete chunks with no zero marker. The sender
                // intentionally used a write-half-close after its source threw.
                return Ok(End::SourceCut);
            }'''),
    ("            if size != 0 { dst.write_all(&line)?; }\n", ""),
    ("                dst.write_all(&buf[..n])?;", "                dst.push(&buf[..n])?;"),
    ('''            if terminal { return Ok(()); } // Public EOF follows Bun's JSON result, not the internal ack.
            dst.write_all(&newline)?;''',
     '''            if terminal { return Ok(End::Complete); } // Public EOF follows the JSON result.'''),
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("socket_source", type=Path)
    parser.add_argument("half_close_host", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    source = {name: (args.socket_source / name).read_bytes() for name in FROZEN}
    for name, data in source.items():
        if sha256(data).hexdigest() != FROZEN[name]:
            raise ValueError(f"review changed frozen Rust socket source {name}")
    host = args.half_close_host.read_bytes()
    if sha256(host).hexdigest() != HALF_CLOSE:
        raise ValueError("the verified graceful-shutdown JS changed")
    patched = {"main.rs": apply(source["main.rs"].decode(), MAIN_EDITS).encode(),
               "upload.rs": apply(source["upload.rs"].decode(), UPLOAD_EDITS).encode(),
               "chat_tail.rs": Path(__file__).with_name("chat-tail.rs").read_bytes(),
               "socket-host.js": host}
    source.update(patched)
    args.out.mkdir(parents=True, exist_ok=False)
    for name, data in source.items():
        (args.out / name).write_bytes(data)
    hashes = {"frozen": FROZEN, "half_close_host": HALF_CLOSE,
              "generated": {name: sha256(data).hexdigest() for name, data in source.items()}}
    (args.out / "source-hashes.json").write_text(json.dumps(hashes, indent=2) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
