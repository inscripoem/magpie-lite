#!/usr/bin/env python3
"""Add the independent installed-provider catalog fixture to the composed Rust source."""
import argparse
from hashlib import sha256
import json
from pathlib import Path


COMPOSED = "e9839649d3c0e8e7acad68a534c96a18dccbc1eb981ef9e4e53e8f0b14410de1"
STOCK = {
    "host.js": "126add51950508571124cd1b410c1bae4d4bb46f8b7a5e65b73126b70529befc",
    "opens.js": "7457bb2fb573fed3ee1afe203ac41f591c6f4abf6d1217c9dcc02579d2136a37",
    "pi.js": "f1950b4832339c86282d7267d919dd5625c38f9d31ac5facad3f495b6f2053c8",
    "fake/index.js": "0b8f0cb85b2f512da255797f02a0fb64a06fe839920e157120c083fa4b7a9d55",
}
SOCKET = "be1178a2cff738dcf55f1b70b7d1f86e61a6b209381b9c0d599d25965818a88f"


def mutate(text, edits):
    for before, after in edits:
        if text.count(before) != 1:
            raise RuntimeError(f"expected a unique Rust fixture anchor {before!r}")
        text = text.replace(before, after)
    return text


def indent(text):
    return "\n".join("    " + line if line else line for line in text.split("\n"))


def gateway(text):
    begin = '        let list = documents(&dir.join("plugins.json"), 4096)?;'
    end = '        let base = variable("FAKE_BASE")?;'
    if text.count(begin) != 1 or text.count(end) != 1:
        raise RuntimeError("frozen Rust fixture files changed")
    prefix, rest = text.split(begin, 1)
    inputs, suffix = (begin + rest).split(end, 1)
    text = prefix + '''        let installed = match env::var("MAGPIE_LITE_RUST_PROVIDER_COMPAT").as_deref() {
            Ok("1") => true,
            Ok("") | Err(env::VarError::NotPresent) => false,
            _ => return Err(invalid("unsupported provider compatibility mode")),
        };
        let specs = if installed { [String::new(), String::new()] } else {
''' + indent(inputs.rstrip() + "\n        specs") + '\n        };\n' + end + suffix
    return mutate(text, MAIN)


MAIN = (
    ("mod chat_unary;", "mod chat_unary;\nmod providers;"),
    ("    persist_accounts: bool,", "    persist_accounts: bool,\n    installed: Option<providers::Setup>,"),
    ('''        for (name, body) in [("host.js", SOCKET_HOST), ("opens.js", OPENS), ("pi.js", PI)] { fs::write(scripts.join(name), body)?; }
        Ok(Self { dir, scripts, plugins: specs, catalog, bun, endpoint, base, listen, socket, session, persist_accounts })''',
     '''        let installed = if installed {
            if session.is_none() { return Err(invalid("installed provider discovery requires the fixture roster session")); }
            Some(providers::Setup::read(&dir, &home, &endpoint, socket)?)
        } else { None };
        let assets = installed.as_ref().map(providers::Setup::scripts)
            .unwrap_or([("host.js", SOCKET_HOST), ("opens.js", OPENS), ("pi.js", PI)]);
        for (name, body) in assets { fs::write(scripts.join(name), body)?; }
        Ok(Self { dir, scripts, plugins: specs, catalog, bun, endpoint, base, listen, socket, session, persist_accounts, installed })'''),
    ("        Host::spawn(cmd)", '''        if let Some(installed) = &self.installed { installed.env(&mut cmd); }
        Host::spawn(cmd, self.installed.is_some())'''),
    ('    session: Option<roster::Session>,\n}\n\nfn read_head',
     '    session: Option<roster::Session>,\n    providers: Option<providers::Runtime>,\n}\n\nfn read_head'),
    ('        if list || change {', '''        let refresh = state.providers.is_some() && line == "POST /api/provider/models HTTP/1.1";
        if list || change || refresh {'''),
    ('            if change {', '''            if let Some(providers) = &state.providers {
                if list { return reply(stream, 200, &providers.snapshot().editor_providers()); }
                if refresh {
                    let mut bytes = vec![0; read_size(&head)?];
                    reader.read_exact(&mut bytes)?;
                    let Ok(request) = Document::parse(&bytes) else {
                        return reply(stream, 400, r#"{"error":"invalid provider refresh request"}"#);
                    };
                    let value = request.value();
                    let Some(id) = value.text(c"id").filter(|_| value.entries() == Some(1)) else {
                        return reply(stream, 400, r#"{"error":"invalid provider refresh request"}"#);
                    };
                    return match providers.refresh(&state.wire, id) {
                        Ok(result) => reply(stream, 200, &result),
                        Err(error) => reply(stream, 502, &format!(r#"{{"error":{}}}"#, quote(&error.to_string()))),
                    };
                }
            }
            if change {'''),
    ('        "GET /v1/models HTTP/1.1" => reply(stream, 200, &state.listing),', '''        "GET /v1/models HTTP/1.1" => match &state.providers {
            Some(providers) => reply(stream, 200, &providers.snapshot().public_models()),
            None => reply(stream, 200, &state.listing),
        },'''),
    ('    let routes = fixture.initialize(&host.wire)?;', '''    let providers = fixture.installed.as_ref().map(|installed| {
        installed.initialize(&host.wire, &fixture.dir, &fixture.catalog, &fixture.scripts, &fixture.base)
    }).transpose()?;
    let routes = if providers.is_none() { fixture.initialize(&host.wire)? } else { Vec::new() };'''),
    ('upload, session: fixture.session });', 'upload, session: fixture.session, providers });'),
    ('    eprintln!("fixture Rust gateway ready with two original Bun providers");', '''    if state.providers.is_some() {
        eprintln!("fixture Rust gateway ready with the installed original Bun provider");
    } else {
        eprintln!("fixture Rust gateway ready with two original Bun providers");
    }'''),
)

HOST = (
    ("pub struct Wire {\n", "pub struct Wire {\n    unicode_provider_metadata: bool,\n"),
    ('            let json = Document::parse(line)?;', '''            let json = if self.unicode_provider_metadata {
                crate::chat_unary::parse_chat_json(line)?
            } else { Document::parse(line)? };'''),
    ("pub fn spawn(mut cmd: Command) ->", "pub fn spawn(mut cmd: Command, unicode_provider_metadata: bool) ->"),
    ("        let wire = Arc::new(Wire {\n", "        let wire = Arc::new(Wire {\n            unicode_provider_metadata,\n"),
)


def read_exact(path, expected):
    data = path.read_bytes()
    if sha256(data).hexdigest() != expected:
        raise ValueError(f"source digest changed: {path}")
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("composed", type=Path)
    parser.add_argument("stock_b6", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--b6-socket-host", type=Path)
    args = parser.parse_args()
    manifest = json.loads(read_exact(args.composed / "source-hashes.json", COMPOSED))
    sources = {name: read_exact(args.composed / name, digest) for name, digest in manifest.items()}
    for name, target in [("host.js", "b6-host.js"), ("opens.js", "b6-opens.js"),
                         ("pi.js", "b6-pi.js"), ("fake/index.js", "b6-fake.js")]:
        sources[target] = read_exact(args.stock_b6 / name, STOCK[name])
    sources["b6-socket-host.js"] = read_exact(args.b6_socket_host, SOCKET) if args.b6_socket_host else b""
    sources["providers.rs"] = Path(__file__).with_name("providers.rs").read_bytes()
    sources["main.rs"] = gateway(sources["main.rs"].decode()).encode()
    sources["host.rs"] = mutate(sources["host.rs"].decode(), HOST).encode()
    args.out.mkdir(parents=True, exist_ok=False)
    for name, data in sources.items():
        (args.out / name).write_bytes(data)
    records = {"composed_sha256": COMPOSED, "stock_b6": STOCK,
               "socket_b6_sha256": SOCKET if args.b6_socket_host else None,
               "generated": {name: sha256(data).hexdigest() for name, data in sources.items()}}
    (args.out / "source-hashes.json").write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
