#!/usr/bin/env python3
"""Generate the optional Rust socket fixture without changing the framed control."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil


SHA = {
    "main.rs": "efe16d533cda7518620c3b7a12f6a65fad71b08e1c2c52292fc746de5a287e50",
    "host.rs": "965f2a6d62da69b71533fa80a700d19e1d595a468691ef3840eba94515526f2f",
    "json.rs": "214f42f3fdcc3e66a3a92255b99a7c0f844ad0dc63d400393bc3f5b1f0a187c7",
    "socket-host.js": "3c871a8de95b62f843bc0a3fc5ea0cb9e0e9ffbf73966a9926c2201d63187439",
}


def changed(source, edits):
    for anchor, replacement in edits:
        if source.count(anchor) != 1:
            raise RuntimeError(f"expected one source anchor {anchor!r}")
        source = source.replace(anchor, replacement)
    return source


HOST_EDITS = (
    ("    Chunk(Vec<u8>),", "    Chunk(Vec<u8>),\n    Upload,"),
    ("url: &str, body: &[u8]) -> io::Result<Call>", "url: &str, body: &[u8], permit: Option<&str>) -> io::Result<Call>"),
    ('        self.begin("fetch", &format!(concat!(', '        let mut params = format!(concat!('),
    ("quote(&encode(body)), WINDOW))", '''quote(&encode(body)), WINDOW);
        if let Some(permit) = permit {
            params.pop();
            params.push_str(",\\\"nativeUpload\\\":");
            params.push_str(permit);
            params.push('}');
        }
        self.begin("fetch", &params)'''),
    ('            } else if value.text(c"event") == Some("head") {', '''            } else if value.text(c"event") == Some("native-upload") {
                Event::Upload
            } else if value.text(c"event") == Some("head") {'''),
)

MAIN_EDITS = (
    ("mod json;", "mod json;\nmod upload;\n\nconst SOCKET_HOST: &[u8] = include_bytes!(\"socket-host.js\");"),
    ('const HOST: &[u8] = include_bytes!(concat!(env!("MAGPIE_LITE_RUST_REPO"), "/internal/plugin/host.js"));\n', ""),
    ("    listen: SocketAddrV4,", "    listen: SocketAddrV4,\n    socket: bool,"),
    ('        let scripts = dir.join("rust-gateway-fixture");', '''        let socket = match env::var("MAGPIE_LITE_NATIVE_UPLOAD").as_deref() {
            Ok("socket") => true,
            Ok("") | Err(env::VarError::NotPresent) => false,
            _ => return Err(invalid("expected the framed or socket fixture mode")),
        };
        let scripts = dir.join("rust-gateway-fixture");'''),
    ('[("host.js", HOST), ("opens.js", OPENS), ("pi.js", PI)]',
     '[("host.js", SOCKET_HOST), ("opens.js", OPENS), ("pi.js", PI)]'),
    ("catalog, bun, endpoint, base, listen })", "catalog, bun, endpoint, base, listen, socket })"),
    ("        Host::spawn(cmd)", '''        if self.socket { cmd.env("MAGPIE_LITE_NATIVE_UPLOAD", "socket"); }
        Host::spawn(cmd)'''),
    ("    active: AtomicUsize,", "    active: AtomicUsize,\n    upload: Option<upload::Broker>,"),
    ("    next: AtomicUsize,\n", ""),
    ("keys, next: AtomicUsize::new(0) })", "keys })"),
    ("    let key = &route.keys[route.next.fetch_add(1, Relaxed) % route.keys.len()];", "    let key = &route.keys[0];"),
    ("    let mut call = state.wire.fetch(route.provider, key, route.model, &route.npm, &state.upstream, body.as_bytes())?;", '''    let permit = state.upload.as_ref().map(upload::Broker::issue).transpose()?;
    let mut call = state.wire.fetch(route.provider, key, route.model, &route.npm,
        &state.upstream, body.as_bytes(), permit.as_ref().map(|p| p.params.as_str()))?;'''),
    ("    loop {\n        match next_event(stream, &call)? {\n            Event::Chunk(body) => {", '''    let mut uploaded = false;
    loop {
        match next_event(stream, &call)? {
            Event::Upload if !uploaded => {
                permit.as_ref().ok_or_else(|| invalid("ungranted fixture upload"))?.take(stream)?.relay(stream)?;
                uploaded = true;
            }
            Event::Chunk(body) if !uploaded => {'''),
    ("    let state = Arc::new(State {", '''    let upload = if fixture.socket {
        let report = env::var_os("MAGPIE_LITE_NATIVE_UPLOAD_REPORT").map(PathBuf::from);
        Some(upload::Broker::start(&fixture.endpoint, report)?)
    } else { None };
    let state = Arc::new(State {'''),
    ("active: AtomicUsize::new(0) });", "active: AtomicUsize::new(0), upload });"),
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("socket_host", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    base = Path(__file__).resolve().parent
    paths = {k: base / k for k in ("main.rs", "host.rs", "json.rs")}
    paths["socket-host.js"] = args.socket_host.resolve(strict=True)
    for name, path in paths.items():
        if sha256(path.read_bytes()).hexdigest() != SHA[name]:
            raise RuntimeError(f"pinned {name} content changed")
    args.out.mkdir(parents=True, exist_ok=False)
    for name, edits in (("main.rs", MAIN_EDITS), ("host.rs", HOST_EDITS)):
        source = paths[name].read_text(encoding="utf-8")
        (args.out / name).write_bytes(changed(source, edits).encode("utf-8"))
    for name in ("json.rs", "socket-host.js", "upload.rs"):
        shutil.copyfile(paths.get(name, base / name), args.out / name)
    hashes = {"source": SHA, "generated": {p.name: sha256(p.read_bytes()).hexdigest() for p in sorted(args.out.iterdir())}}
    (args.out / "source-hashes.json").write_text(json.dumps(hashes, indent=2) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
