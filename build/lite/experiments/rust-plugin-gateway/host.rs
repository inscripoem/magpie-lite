use crate::invalid;
use crate::json::{quote, Document};
use std::collections::HashMap;
use std::io::{self, BufRead, BufReader, Read, Write};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicU64, Ordering::Relaxed};
use std::sync::mpsc::{self, Receiver, RecvTimeoutError, SyncSender};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

const WINDOW: usize = 512 << 10;
const FRAME_COST: usize = 2048;
const FRAME_MAX: usize = 64 << 10;
const LINE_MAX: usize = 32 << 20;
pub const ACTIVE: usize = 32;
const QUEUE: usize = WINDOW / (FRAME_COST + 1) + 2; // head and terminal

pub enum Event {
    Result(Option<String>),
    Head(u16, String),
    Chunk(Vec<u8>),
    Error(String),
}

impl Event {
    fn cost(&self) -> usize {
        match self { Event::Chunk(bytes) => bytes.len() + FRAME_COST, _ => 0 }
    }
}

struct Pending {
    send: SyncSender<Event>,
    owed: usize,
}

pub struct Wire {
    state: Mutex<Option<HashMap<u64, Pending>>>,
    input: Mutex<Option<ChildStdin>>,
    next: AtomicU64,
}

impl Wire {
    fn send(&self, line: &str) -> io::Result<()> {
        self.input.lock().unwrap().as_mut()
            .ok_or_else(|| invalid("host input closed"))?.write_all(line.as_bytes())
    }

    fn begin(self: &Arc<Self>, method: &str, params: &str) -> io::Result<Call> {
        let id = self.next.fetch_add(1, Relaxed);
        let (send, receive) = mpsc::sync_channel(QUEUE);
        {
            let mut state = self.state.lock().unwrap();
            let pending = state.as_mut().ok_or_else(|| invalid("host stopped"))?;
            if pending.len() == ACTIVE { return Err(invalid("host slot limit")); }
            pending.insert(id, Pending { send, owed: 0 });
        }
        let call = Call { wire: Arc::clone(self), id, receive, finished: false };
        self.send(&format!("{{\"id\":{id},\"method\":\"{method}\",\"params\":{params}}}\n"))?;
        Ok(call)
    }

    pub fn rpc(self: &Arc<Self>, method: &str, params: &str) -> io::Result<String> {
        let mut call = self.begin(method, params)?;
        match call.receive(Duration::from_secs(28)) {
            Ok(Event::Result(Some(value))) => { call.finish(); Ok(value) }
            Ok(Event::Error(error)) => { call.finish(); Err(invalid(&error)) }
            _ => Err(invalid("host RPC missing result")),
        }
    }

    pub fn fetch(self: &Arc<Self>, provider: &str, account: &str, model: &str, npm: &str, url: &str, body: &[u8]) -> io::Result<Call> {
        self.begin("fetch", &format!(concat!(
            "{{\"provider\":{},\"account\":{},\"model\":{},\"npm\":{},\"url\":{},\"method\":\"POST\",",
            "\"headers\":{{\"content-type\":\"application/json\",\"accept\":\"text/event-stream\"}},",
            "\"body\":{},\"window\":{}}}"
        ), quote(provider), quote(account), quote(model), quote(npm), quote(url), quote(&encode(body)), WINDOW))
    }

    fn deliver(&self, id: u64, event: Event) -> io::Result<()> {
        let send = {
            let mut state = self.state.lock().unwrap();
            let Some(pending) = state.as_mut().and_then(|p| p.get_mut(&id)) else { return Ok(()) };
            pending.owed += event.cost();
            if pending.owed > WINDOW { return Err(invalid("host exceeded its stream credit")); }
            pending.send.clone()
        };
        match send.try_send(event) {
            Ok(()) | Err(mpsc::TrySendError::Disconnected(_)) => Ok(()),
            Err(mpsc::TrySendError::Full(_)) => Err(invalid("host pending queue full")),
        }
    }

    fn read(&self, stdout: impl Read) -> io::Result<()> {
        let mut stdout = BufReader::with_capacity(64 << 10, stdout);
        let mut line = Vec::with_capacity(96 << 10);
        loop {
            line.clear();
            if (&mut stdout).take((LINE_MAX + 1) as u64).read_until(b'\n', &mut line)? == 0 { return Ok(()); }
            let Some(line) = line.strip_suffix(b"\n") else { return Err(invalid("incomplete host frame")) };
            if line.len() >= LINE_MAX { return Err(invalid("oversized host frame")); }

            if let Some((id, raw)) = chunk_frame(line) {
                self.deliver(id, Event::Chunk(decode(raw)?))?;
                continue;
            }
            let json = Document::parse(line)?;
            let value = json.value();
            let Some(id) = value.get(c"id").and_then(|v| v.number()).and_then(|n| u64::try_from(n).ok()) else {
                continue; // The pinned host also emits auth, log, and other notifications.
            };
            let event = if let Some(error) = value.get(c"error") {
                Event::Error(error.text(c"message").unwrap_or("host request failed").to_owned())
            } else if value.has(c"result") {
                Event::Result(value.get(c"result").map(|v| v.compact()).transpose()?)
            } else if value.text(c"event") == Some("head") {
                let status = value.get(c"status").and_then(|v| v.number())
                    .filter(|n| (200..=599).contains(n)).ok_or_else(|| invalid("invalid host status"))?;
                let mime = value.get(c"headers").and_then(|v| v.text(c"content-type"))
                    .unwrap_or("application/octet-stream");
                if mime.len() > 250 || mime.bytes().any(|b| !(32..127).contains(&b)) {
                    return Err(invalid("invalid host content type"));
                }
                Event::Head(status as u16, mime.to_owned())
            } else {
                return Err(invalid("unrecognized host call event"));
            };
            self.deliver(id, event)?;
        }
    }
}

pub struct Call {
    wire: Arc<Wire>,
    id: u64,
    receive: Receiver<Event>,
    finished: bool,
}

impl Call {
    pub fn receive(&self, timeout: Duration) -> Result<Event, RecvTimeoutError> {
        self.receive.recv_timeout(timeout)
    }

    pub fn credit(&self, bytes: usize) -> io::Result<()> {
        let cost = bytes + FRAME_COST;
        {
            let mut state = self.wire.state.lock().unwrap();
            let pending = state.as_mut().and_then(|p| p.get_mut(&self.id))
                .ok_or_else(|| invalid("host ended while crediting"))?;
            pending.owed = pending.owed.checked_sub(cost).ok_or_else(|| invalid("invalid credit cost"))?;
        }
        self.wire.send(&format!("{{\"method\":\"credit\",\"params\":{{\"id\":{},\"n\":{cost}}}}}\n", self.id))
    }

    pub fn finish(&mut self) {
        self.finished = true;
        self.remove();
    }

    fn remove(&self) {
        if let Some(active) = self.wire.state.lock().unwrap().as_mut() { active.remove(&self.id); }
    }
}

impl Drop for Call {
    fn drop(&mut self) {
        if self.finished { return; }
        self.remove();
        if self.wire.send(&format!("{{\"method\":\"abort\",\"params\":{{\"id\":{}}}}}\n", self.id)).is_ok() {
            eprintln!("fixture host abort sent for id {}", self.id);
        }
    }
}

pub struct Host {
    pub wire: Arc<Wire>,
    child: Child,
    reader: Option<thread::JoinHandle<()>>,
}

impl Host {
    pub fn spawn(mut cmd: Command) -> io::Result<Self> {
        let mut child = cmd.stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::inherit()).spawn()?;
        let wire = Arc::new(Wire {
            state: Mutex::new(Some(HashMap::new())),
            input: Mutex::new(child.stdin.take()),
            next: AtomicU64::new(1),
        });
        let stdout = child.stdout.take().unwrap();
        let rx = Arc::clone(&wire);
        let reader = thread::spawn(move || {
            if let Err(error) = rx.read(stdout) { eprintln!("fixture host reader: {error}"); }
            *rx.state.lock().unwrap() = None; // wake all callers if the host ends
        });
        Ok(Self { wire, child, reader: Some(reader) })
    }
}

impl Drop for Host {
    fn drop(&mut self) {
        self.wire.input.lock().unwrap().take();
        let deadline = Instant::now() + Duration::from_secs(3);
        while self.child.try_wait().ok().flatten().is_none() {
            if Instant::now() >= deadline { let _ = self.child.kill(); let _ = self.child.wait(); break; }
            thread::sleep(Duration::from_millis(10));
        }
        if let Some(reader) = self.reader.take() { let _ = reader.join(); }
    }
}

fn chunk_frame(line: &[u8]) -> Option<(u64, &[u8])> {
    let line = line.strip_prefix(b"{\"id\":")?;
    let token = line.iter().position(|&b| b == b',')?;
    let id = std::str::from_utf8(&line[..token]).ok()?.parse().ok()?;
    let body = line[token..].strip_prefix(b",\"event\":\"chunk\",\"data\":\"")?.strip_suffix(b"\"}")?;
    Some((id, body))
}

const ALPHABET: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
const LUT: [u8; 256] = {
    let mut table = [255; 256];
    let mut i = 0;
    while i < ALPHABET.len() { table[ALPHABET[i] as usize] = i as u8; i += 1; }
    table
};

fn decode(encoded: &[u8]) -> io::Result<Vec<u8>> {
    if encoded.is_empty() || encoded.len() % 4 != 0 || encoded.len() > FRAME_MAX.div_ceil(3) * 4 {
        return Err(invalid("invalid frame length"));
    }
    let mut data = Vec::with_capacity(encoded.len() / 4 * 3);
    for (index, quartet) in encoded.chunks_exact(4).enumerate() {
        let [a, b, c, d] = [LUT[quartet[0] as usize], LUT[quartet[1] as usize], LUT[quartet[2] as usize], LUT[quartet[3] as usize]];
        if a | b | c | d < 64 {
            data.extend_from_slice(&[a << 2 | b >> 4, b << 4 | c >> 2, c << 6 | d]);
            continue;
        }
        let last = index + 1 == encoded.len() / 4;
        match (last, a < 64, b < 64, c < 64, quartet[2], quartet[3]) {
            (true, true, true, true, _, b'=') if c & 3 == 0 => data.extend_from_slice(&[a << 2 | b >> 4, b << 4 | c >> 2]),
            (true, true, true, false, b'=', b'=') if b & 15 == 0 => data.push(a << 2 | b >> 4),
            _ => return Err(invalid("invalid base64 frame")),
        }
    }
    if data.len() > FRAME_MAX { return Err(invalid("decoded frame too large")); }
    Ok(data)
}

fn encode(body: &[u8]) -> String {
    let mut out = String::with_capacity(body.len().div_ceil(3) * 4);
    for chunk in body.chunks(3) {
        let a = chunk[0] as usize;
        let b = usize::from(*chunk.get(1).unwrap_or(&0));
        let c = usize::from(*chunk.get(2).unwrap_or(&0));
        out.push(ALPHABET[a >> 2] as char);
        out.push(ALPHABET[(a & 3) << 4 | b >> 4] as char);
        out.push(if chunk.len() >= 2 { ALPHABET[(b & 15) << 2 | c >> 6] as char } else { '=' });
        out.push(if chunk.len() == 3 { ALPHABET[c & 63] as char } else { '=' });
    }
    out
}
