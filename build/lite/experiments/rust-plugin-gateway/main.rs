//! Linux fixture probe. Uses the original Bun host and its framed protocol.
mod host;
mod json;

use host::{Call, Event, Host, Wire};
use json::{quote, Document, Value};
use std::env;
use std::ffi::{c_int, c_void};
use std::fs;
use std::io::{self, BufRead, BufReader, Read, Write};
use std::net::{Ipv4Addr, SocketAddrV4, TcpListener, TcpStream};
use std::os::fd::AsRawFd;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering::Relaxed};
use std::sync::mpsc::RecvTimeoutError;
use std::sync::Arc;
use std::thread;
use std::time::{Duration, Instant};

const HOST: &[u8] = include_bytes!(concat!(env!("MAGPIE_LITE_RUST_REPO"), "/internal/plugin/host.js"));
const OPENS: &[u8] = include_bytes!(concat!(env!("MAGPIE_LITE_RUST_REPO"), "/internal/plugin/opens.js"));
const PI: &[u8] = include_bytes!(concat!(env!("MAGPIE_LITE_RUST_REPO"), "/internal/plugin/pi.js"));
const FAKE: &[u8] = include_bytes!(concat!(env!("MAGPIE_LITE_RUST_REPO"), "/internal/plugin/testdata/fake/index.js"));
const ALT: &[u8] = include_bytes!(concat!(env!("MAGPIE_LITE_RUST_REPO"), "/build/lite/benchmark_provider.mjs"));
const FIXTURE_ACCOUNTS: [(&str, &str); 4] = [
    ("fakeco", "synthetic-key"), ("fakeco#second", "synthetic-key#second"),
    ("fakeco#third", "synthetic-key#third"), ("lite-fixture-alt", "synthetic-alternate-key"),
];
const PROVIDERS: [(&str, &str); 2] = [("fakeco", "fake-1"), ("lite-fixture-alt", "lite-fixture-alt-1")];
const TIMEOUT: Duration = Duration::from_secs(10);
static STOP: AtomicBool = AtomicBool::new(false);

pub fn invalid(message: &str) -> io::Error { io::Error::new(io::ErrorKind::InvalidData, message) }

fn variable(key: &str) -> io::Result<String> { env::var(key).map_err(|_| invalid(&format!("missing {key}"))) }

fn documents(path: &Path, max: usize) -> io::Result<Document> {
    let bytes = fs::read(path)?;
    if bytes.len() > max { return Err(invalid("oversized config fixture")); }
    Document::parse(&bytes)
}

fn loopback(address: &str) -> io::Result<SocketAddrV4> {
    let address: SocketAddrV4 = address.parse().map_err(|_| invalid("invalid fixture address"))?;
    if *address.ip() != Ipv4Addr::LOCALHOST || address.port() == 0 {
        return Err(invalid("fixture address must be IPv4 loopback"));
    }
    Ok(address)
}

struct Fixture {
    dir: PathBuf,
    scripts: PathBuf,
    plugins: [String; 2],
    catalog: PathBuf,
    bun: PathBuf,
    endpoint: String,
    base: String,
    listen: SocketAddrV4,
}

impl Fixture {
    fn read() -> io::Result<Self> {
        if env::args().skip(1).collect::<Vec<_>>() != ["serve"]
            || variable("MAGPIE_LITE_RUST_FIXTURE")? != "1"
            || variable("MAGPIE_PLUGIN_CATALOG")? != "off"
            || variable("DO_NOT_TRACK")? != "1" {
            return Err(invalid("requires the isolated benchmark invocation"));
        }
        let home = PathBuf::from(variable("HOME")?);
        if !home.is_absolute() || home.canonicalize()? != home
            || !home.file_name().and_then(|name| name.to_str()).is_some_and(|name| name.starts_with("magpie-lite-bench-")) {
            return Err(invalid("requires the real fresh benchmark HOME"));
        }
        for (key, leaf) in [("XDG_CONFIG_HOME", "config"), ("XDG_CACHE_HOME", "cache"),
            ("XDG_DATA_HOME", "share"), ("XDG_STATE_HOME", "state"), ("XDG_RUNTIME_DIR", "run")] {
            if PathBuf::from(variable(key)?) != home.join(leaf) { return Err(invalid("fixture XDG layout mismatch")); }
        }
        let dir = home.join("config/magpie");
        if dir.canonicalize()? != dir { return Err(invalid("unexpected benchmark settings directory")); }
        let prefs = documents(&dir.join("settings.json"), 1024)?;
        if prefs.value().entries() != Some(1) || prefs.value().get(c"noStats").and_then(|v| v.boolean()).is_none() {
            return Err(invalid("expected the original fresh settings fixture"));
        }
        let list = documents(&dir.join("plugins.json"), 4096)?;
        let plugins = list.value().get(c"plugins").filter(|v| v.len() == Some(2))
            .ok_or_else(|| invalid("expected two fixed fixtures"))?;
        let mut specs = [String::new(), String::new()];
        for (index, original) in [FAKE, ALT].into_iter().enumerate() {
            let path = plugins.at(index).and_then(|v| v.text(c"spec")).ok_or_else(|| invalid("missing fixture plugin"))?;
            let path = Path::new(path);
            if !path.is_absolute() || path.canonicalize()? != path
                || fs::metadata(path)?.len() != original.len() as u64 || fs::read(path)? != original {
                return Err(invalid("fixture provider plugin bytes changed"));
            }
            specs[index] = path.display().to_string();
        }
        let auth = documents(&dir.join("plugin-auth.json"), 4096)?;
        if auth.value().entries() != Some(FIXTURE_ACCOUNTS.len()) { return Err(invalid("unexpected accounts")); }
        for (key, secret) in FIXTURE_ACCOUNTS {
            let key = std::ffi::CString::new(key).unwrap();
            let row = auth.value().get(&key).ok_or_else(|| invalid("fixture account missing"))?;
            if row.entries() != Some(2) || row.text(c"type") != Some("api") || row.text(c"key") != Some(secret) {
                return Err(invalid("unexpected credentials in fixture"));
            }
        }
        let base = variable("FAKE_BASE")?;
        let endpoint = base.strip_suffix("/v1").and_then(|url| url.strip_prefix("http://"))
            .ok_or_else(|| invalid("malformed fixture base URL"))?;
        loopback(endpoint)?;
        if variable("FAKE_API")? != base { return Err(invalid("fixture base URL mismatch")); }
        let endpoint = format!("http://{endpoint}");
        for key in ["HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"] {
            if variable(key)? != endpoint { return Err(invalid("proxy must be the mock origin")); }
        }
        let bun = PathBuf::from(variable("MAGPIE_BUN")?);
        let catalog = PathBuf::from(variable("MAGPIE_LITE_RUST_CATALOG")?);
        if !bun.is_absolute() || !bun.is_file() || !catalog.is_absolute() || !catalog.is_file() {
            return Err(invalid("missing local Bun or bundled catalog"));
        }
        let listen = loopback(&variable("MAGPIE_ADDR")?)?;
        let scripts = dir.join("rust-gateway-fixture");
        fs::create_dir(&scripts)?;
        for (name, body) in [("host.js", HOST), ("opens.js", OPENS), ("pi.js", PI)] { fs::write(scripts.join(name), body)?; }
        Ok(Self { dir, scripts, plugins: specs, catalog, bun, endpoint, base, listen })
    }

    fn start(&self) -> io::Result<Host> {
        let mut cmd = Command::new(&self.bun);
        cmd.args(["run", "--preload"]).arg(self.scripts.join("opens.js")).arg(self.scripts.join("host.js"))
            .current_dir(&self.dir).env_clear();
        for key in ["PATH", "HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME",
            "XDG_STATE_HOME", "XDG_RUNTIME_DIR", "TMPDIR", "LANG", "LC_ALL"] {
            if let Some(value) = env::var_os(key) { cmd.env(key, value); }
        }
        cmd.env("FAKE_BASE", &self.base).env("FAKE_API", &self.base)
            .env("MAGPIE_HTTP_PROXY", &self.endpoint).env("MAGPIE_HTTPS_PROXY", &self.endpoint)
            .env("MAGPIE_NO_PROXY", "127.0.0.1,localhost").env("MAGPIE_ADDR", self.listen.to_string())
            .env("DO_NOT_TRACK", "1");
        Host::spawn(cmd)
    }

    fn initialize(&self, wire: &Arc<Wire>) -> io::Result<Vec<Route>> {
        let path = |path: &Path| quote(path.to_str().unwrap());
        let plugin = |spec: &str| format!("{{\"spec\":{},\"target\":{}}}", quote(spec), quote(spec));
        let params = format!(concat!(
            "{{\"authPath\":{},\"modelsDevPath\":{},\"piPath\":{},\"directory\":{},",
            "\"plugins\":[{},{}],\"config\":{{}},\"prefer\":{{}},\"options\":{{}},",
            "\"loadMillis\":20000,\"listMillis\":20000,\"lineMax\":33554432,",
            "\"heavy\":{{\"mb\":512,\"afterMillis\":600000,\"everyMillis\":60000}}}}"
        ), path(&self.dir.join("plugin-auth.json")), path(&self.catalog), path(&self.scripts.join("pi.js")),
            path(&self.dir), plugin(&self.plugins[0]), plugin(&self.plugins[1]));
        let loaded = Document::parse(wire.rpc("init", &params)?.as_bytes())?;
        let loaded = loaded.value().get(c"plugins").filter(|v| v.len() == Some(2))
            .ok_or_else(|| invalid("Bun did not load both fixture plugins"))?;
        for (i, spec) in self.plugins.iter().enumerate() {
            let row = loaded.at(i).ok_or_else(|| invalid("plugin load entry missing"))?;
            if row.text(c"spec") != Some(spec) || row.text(c"error").is_some_and(|s| !s.is_empty()) {
                return Err(invalid("original plugin loader failed"));
            }
        }
        let listed = Document::parse(wire.rpc("providers", "{}")?.as_bytes())?;
        if listed.value().len() != Some(2) { return Err(invalid("expected two actual provider listings")); }
        PROVIDERS.into_iter().map(|(provider, model)| {
            let row = (0..2).filter_map(|n| listed.value().at(n)).find(|v| v.text(c"id") == Some(provider))
                .ok_or_else(|| invalid("fixture provider not returned by Bun"))?;
            let accounts = row.get(c"accounts").ok_or_else(|| invalid("fixture accounts missing"))?;
            let keys: Vec<_> = array(accounts)?.into_iter().filter_map(|v| v.text(c"key")).map(str::to_owned).collect();
            let expected = FIXTURE_ACCOUNTS.into_iter().filter_map(|(k, _)|
                (k == provider || k.strip_prefix(provider).is_some_and(|tail| tail.starts_with('#'))).then_some(k)).collect::<Vec<_>>();
            if keys != expected || row.text(c"api") != Some(&self.base) { return Err(invalid("fixture provider routing mismatch")); }
            let models = row.get(c"models").ok_or_else(|| invalid("fixture models missing"))?;
            let chosen = array(models)?.into_iter().find(|v| v.text(c"id") == Some(model))
                .ok_or_else(|| invalid("model not returned by original plugin"))?;
            let npm = chosen.text(c"npm").filter(|&n| n == "@ai-sdk/openai-compatible")
                .ok_or_else(|| invalid("unexpected fixture API adapter"))?;
            if chosen.text(c"apiId") != Some(model) || chosen.text(c"url").is_some_and(|u| !u.is_empty() && u != self.base) {
                return Err(invalid("fixture model API route mismatch"));
            }
            Ok(Route { id: format!("{provider}/{model}"), provider, model, npm: npm.to_owned(), keys, next: AtomicUsize::new(0) })
        }).collect()
    }
}

fn array(value: Value<'_>) -> io::Result<Vec<Value<'_>>> {
    let count = value.len().filter(|&n| n <= 32).ok_or_else(|| invalid("unexpected list size"))?;
    (0..count).map(|i| value.at(i).ok_or_else(|| invalid("unexpected empty list item"))).collect()
}

struct Route {
    id: String,
    provider: &'static str,
    model: &'static str,
    npm: String,
    keys: Vec<String>,
    next: AtomicUsize,
}

struct State {
    wire: Arc<Wire>,
    routes: Vec<Route>,
    listing: String,
    upstream: String,
    active: AtomicUsize,
}

fn read_head(reader: &mut BufReader<&TcpStream>) -> io::Result<String> {
    let mut head = Vec::with_capacity(512);
    let mut limited = reader.take(8193);
    loop {
        let count = limited.read_until(b'\n', &mut head)?;
        if !(2..=4096).contains(&count) || head.len() > 8192 || !head.ends_with(b"\r\n") {
            return Err(invalid("invalid HTTP head"));
        }
        if count == 2 { return String::from_utf8(head).map_err(|_| invalid("invalid header encoding")); }
    }
}

fn read_size(head: &str) -> io::Result<usize> {
    let mut length = None;
    for line in head.split("\r\n").skip(1).take_while(|line| !line.is_empty()) {
        let (name, value) = line.split_once(':').ok_or_else(|| invalid("invalid HTTP field"))?;
        if name.eq_ignore_ascii_case("transfer-encoding") { return Err(invalid("unexpected upload encoding")); }
        if name.eq_ignore_ascii_case("content-length") {
            let size = value.trim().parse::<usize>().map_err(|_| invalid("invalid HTTP body length"))?;
            if length.is_some() || !(1..=8192).contains(&size) { return Err(invalid("invalid HTTP body length")); }
            length = Some(size);
        }
    }
    length.ok_or_else(|| invalid("missing body length"))
}

fn reply(mut stream: &TcpStream, status: u16, json: &str) -> io::Result<()> {
    write!(stream, "HTTP/1.1 {status} Fixture\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{json}", json.len())
}

fn next_event(stream: &TcpStream, call: &Call) -> io::Result<Event> {
    let until = Instant::now() + TIMEOUT;
    while !STOP.load(Relaxed) && Instant::now() < until {
        match call.receive(Duration::from_millis(100)) {
            Ok(event) => return Ok(event),
            Err(RecvTimeoutError::Disconnected) => return Err(invalid("Bun read stopped")),
            Err(RecvTimeoutError::Timeout) if peer_closed(stream) => return Err(io::ErrorKind::ConnectionAborted.into()),
            Err(RecvTimeoutError::Timeout) => (),
        }
    }
    Err(io::ErrorKind::TimedOut.into())
}

fn serve_stream(mut stream: &TcpStream, state: &State, mut data: Document) -> io::Result<()> {
    let value = data.value();
    let model = value.text(c"model").ok_or_else(|| invalid("fixture missing model"))?;
    let Some(route) = state.routes.iter().find(|r| r.id == model) else {
        return reply(stream, 404, "{\"error\":\"fixture model unavailable\"}");
    };
    if value.get(c"stream").and_then(|v| v.boolean()) != Some(true) || value.get(c"messages").and_then(|v| v.len()) != Some(1) {
        return reply(stream, 400, "{\"error\":\"fixture only serves one chat SSE request shape\"}");
    }
    let key = &route.keys[route.next.fetch_add(1, Relaxed) % route.keys.len()];
    data.replace_string(c"model", route.model)?;
    let body = data.value().compact()?;
    let mut call = state.wire.fetch(route.provider, key, route.model, &route.npm, &state.upstream, body.as_bytes())?;
    let (status, mime) = match next_event(stream, &call)? {
        Event::Head(status, mime) => (status, mime),
        Event::Error(why) => { call.finish(); return reply(stream, 502, &format!("{{\"error\":{}}}", quote(&why))); }
        _ => return Err(invalid("Bun response had no head")),
    };
    write!(stream, "HTTP/1.1 {status} Fixture\r\nConnection: close\r\nContent-Type: {mime}\r\nTransfer-Encoding: chunked\r\n\r\n")?;
    loop {
        match next_event(stream, &call)? {
            Event::Chunk(body) => {
                write!(stream, "{:x}\r\n", body.len())?;
                stream.write_all(&body)?;
                stream.write_all(b"\r\n")?;
                call.credit(body.len())?;
            }
            Event::Result(None) => {
                call.finish();
                return stream.write_all(b"0\r\n\r\n");
            }
            Event::Error(why) => { call.finish(); return Err(invalid(&why)); }
            _ => return Err(invalid("unexpected Bun stream event")),
        }
    }
}

fn serve(stream: &TcpStream, state: &State) -> io::Result<()> {
    stream.set_nodelay(true)?;
    stream.set_read_timeout(Some(TIMEOUT))?;
    stream.set_write_timeout(Some(TIMEOUT))?;
    let mut reader = BufReader::with_capacity(4096, stream);
    let head = read_head(&mut reader)?;
    match head.split("\r\n").next() {
        Some("GET /v1/models HTTP/1.1") => reply(stream, 200, &state.listing),
        Some("POST /v1/chat/completions HTTP/1.1") => {
            let mut bytes = vec![0; read_size(&head)?];
            reader.read_exact(&mut bytes)?;
            serve_stream(stream, state, Document::parse(&bytes)?)
        }
        _ => reply(stream, 404, "{\"error\":\"fixture route unavailable\"}"),
    }
}

unsafe extern "C" {
    fn signal(number: c_int, handler: extern "C" fn(c_int)) -> usize;
    fn recv(fd: c_int, buf: *mut c_void, len: usize, flags: c_int) -> isize;
}

extern "C" fn stop(_: c_int) { STOP.store(true, Relaxed); }

fn peer_closed(stream: &TcpStream) -> bool {
    let mut byte = 0u8;
    let n = unsafe { recv(stream.as_raw_fd(), (&mut byte as *mut u8).cast(), 1, 0x2 | 0x40) }; // MSG_PEEK | MSG_DONTWAIT
    n == 0 || n < 0 && !matches!(io::Error::last_os_error().kind(), io::ErrorKind::WouldBlock | io::ErrorKind::Interrupted)
}

fn run() -> io::Result<()> {
    unsafe { signal(2, stop); signal(15, stop); }
    let fixture = Fixture::read()?;
    let listener = TcpListener::bind(fixture.listen)?;
    let host = fixture.start()?;
    let routes = fixture.initialize(&host.wire)?;
    let models: Vec<_> = routes.iter().map(|route| format!("{{\"id\":{},\"object\":\"model\",\"owned_by\":{}}}", quote(&route.id), quote(route.provider))).collect();
    let state = Arc::new(State { wire: Arc::clone(&host.wire), routes,
        listing: format!("{{\"object\":\"list\",\"data\":[{}]}}", models.join(",")),
        upstream: format!("{}/chat/completions", fixture.base), active: AtomicUsize::new(0) });
    listener.set_nonblocking(true)?;
    eprintln!("fixture Rust gateway ready with two original Bun providers");
    while !STOP.load(Relaxed) {
        match listener.accept() {
            Ok((stream, _)) if state.active.load(Relaxed) >= host::ACTIVE => {
                let _ = stream.set_write_timeout(Some(Duration::from_millis(100)));
                let _ = reply(&stream, 503, "{\"error\":\"fixture concurrency limit\"}");
            }
            Ok((stream, _)) => {
                state.active.fetch_add(1, Relaxed);
                let client = Arc::clone(&state);
                let spawned = thread::Builder::new().stack_size(256 << 10).spawn(move || {
                    if let Err(error) = serve(&stream, &client) { eprintln!("fixture connection stopped: {error}"); }
                    client.active.fetch_sub(1, Relaxed);
                });
                if let Err(error) = spawned { state.active.fetch_sub(1, Relaxed); return Err(error); }
            }
            Err(error) if error.kind() == io::ErrorKind::WouldBlock => thread::sleep(Duration::from_millis(2)),
            Err(error) if error.kind() == io::ErrorKind::Interrupted => (),
            Err(error) => return Err(error),
        }
    }
    drop(listener);
    let until = Instant::now() + Duration::from_secs(2);
    while state.active.load(Relaxed) != 0 && Instant::now() < until { thread::sleep(Duration::from_millis(10)); }
    drop(host);
    Ok(())
}

fn main() -> io::Result<()> { run() }
