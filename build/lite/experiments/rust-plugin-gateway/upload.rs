//! Fixture-only receiver for the original iterator/socket experiment sender.
use crate::{invalid, json::quote, peer_closed, STOP, TIMEOUT};
use std::collections::HashMap;
use std::fs::{File, OpenOptions};
use std::io::{self, BufRead, BufReader, Read, Write};
use std::net::{Ipv4Addr, TcpListener, TcpStream};
use std::path::PathBuf;
use std::sync::atomic::Ordering::Relaxed;
use std::sync::mpsc::{self, Receiver, RecvTimeoutError, SyncSender};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

type Leases = Mutex<HashMap<String, SyncSender<Upload>>>;

pub struct Broker {
    address: String,
    origin: String,
    active: Arc<Leases>,
}

pub struct Permit {
    pub params: String,
    token: String,
    active: Arc<Leases>,
    arrived: Receiver<Upload>,
}

impl Broker {
    pub fn start(origin: &str, report: Option<PathBuf>) -> io::Result<Self> {
        let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0))?;
        listener.set_nonblocking(true)?;
        let address = listener.local_addr()?.to_string();
        let active = Arc::new(Mutex::new(HashMap::new()));
        let leases = Arc::clone(&active);
        let host = address.clone();
        thread::Builder::new().name("fixture-upload-accept".into()).stack_size(256 << 10).spawn(move || {
            while !STOP.load(Relaxed) {
                match listener.accept() {
                    Ok((conn, _)) => {
                        if let Err(error) = accept(conn, &host, &leases, report.clone()) {
                            eprintln!("fixture upload rejected: {error}");
                        }
                    }
                    Err(error) if error.kind() == io::ErrorKind::WouldBlock => thread::sleep(Duration::from_millis(2)),
                    Err(error) if error.kind() == io::ErrorKind::Interrupted => (),
                    Err(error) => { eprintln!("fixture upload listener: {error}"); break; }
                }
            }
        })?;
        Ok(Self { address, origin: origin.to_owned(), active })
    }

    pub fn issue(&self) -> io::Result<Permit> {
        // Same one-use base32 token alphabet and authority as the Go permit.
        let token = random_token()?;
        let (send, arrived) = mpsc::sync_channel(1);
        {
            let mut active = self.active.lock().unwrap();
            let entry = active.entry(token.clone());
            if !matches!(entry, std::collections::hash_map::Entry::Vacant(_)) {
                return Err(invalid("fixture permit collision"));
            }
            entry.or_insert(send);
        }
        let params = format!("{{\"URL\":{},\"Token\":{},\"Origin\":{}}}",
            quote(&format!("http://{}/upload", self.address)), quote(&token), quote(&self.origin));
        Ok(Permit { params, token, active: Arc::clone(&self.active), arrived })
    }
}

impl Permit {
    pub fn take(&self, downstream: &TcpStream) -> io::Result<Upload> {
        let until = Instant::now() + TIMEOUT;
        while !STOP.load(Relaxed) && Instant::now() < until {
            match self.arrived.recv_timeout(Duration::from_millis(100)) {
                Ok(upload) => return Ok(upload),
                Err(RecvTimeoutError::Disconnected) => return Err(invalid("fixture permit ended")),
                Err(RecvTimeoutError::Timeout) if peer_closed(downstream) => return Err(io::ErrorKind::ConnectionAborted.into()),
                Err(RecvTimeoutError::Timeout) => (),
            }
        }
        Err(io::ErrorKind::TimedOut.into())
    }
}

impl Drop for Permit {
    fn drop(&mut self) { self.active.lock().unwrap().remove(&self.token); }
}

fn random_token() -> io::Result<String> {
    const BASE32: &[u8; 32] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
    let mut bytes = [0u8; 20];
    File::open("/dev/urandom")?.read_exact(&mut bytes)?;
    let mut out = String::with_capacity(32);
    let mut bits = 0_u32;
    let mut count = 0;
    for b in bytes {
        bits = bits << 8 | u32::from(b);
        count += 8;
        while count >= 5 {
            count -= 5;
            out.push(BASE32[((bits >> count) & 31) as usize] as char);
        }
    }
    Ok(out)
}

fn note(path: Option<&PathBuf>, event: &[u8]) -> io::Result<()> {
    if let Some(path) = path { OpenOptions::new().create(true).append(true).open(path)?.write_all(event)?; }
    Ok(())
}

fn accept(connection: TcpStream, host: &str, active: &Leases, report: Option<PathBuf>) -> io::Result<()> {
    connection.set_read_timeout(Some(Duration::from_secs(5)))?;
    connection.set_write_timeout(Some(TIMEOUT))?;
    let mut incoming = BufReader::with_capacity(16 << 10, connection);
    let mut body = Vec::with_capacity(512);
    while !body.ends_with(b"\r\n\r\n") {
        let limit = 8192usize.checked_sub(body.len()).filter(|&n| n > 0)
            .ok_or_else(|| invalid("oversized upload head"))?;
        if (&mut incoming).take(limit as u64).read_until(b'\n', &mut body)? == 0 {
            return Err(invalid("incomplete upload head"));
        }
    }
    let head = std::str::from_utf8(&body).map_err(|_| invalid("invalid upload header"))?;
    let mut lines = head.split("\r\n");
    if lines.next() != Some("POST /upload HTTP/1.1") { return Err(invalid("unknown fixture upload route")); }
    let mut token = None;
    let mut address = None;
    let mut chunked = false;
    for line in lines.take_while(|s| !s.is_empty()) {
        match line.split_once(": ") {
            Some(("Authorization", value)) if token.is_none() => token = value.strip_prefix("Bearer "),
            Some(("Host", value)) if address.is_none() => address = Some(value),
            Some(("Transfer-Encoding", "chunked")) if !chunked => chunked = true,
            Some(("Connection", "close")) => (),
            _ => return Err(invalid("unexpected fixture upload header")),
        }
    }
    let token = token.filter(|t| t.len() == 32 && t.bytes().all(|b| b.is_ascii_uppercase() || (b'2'..=b'7').contains(&b)))
        .ok_or_else(|| invalid("missing upload bearer token"))?;
    if address != Some(host) || !chunked { return Err(invalid("missing exact fixture upload authority or framing")); }
    let receiver = active.lock().unwrap().remove(token).ok_or_else(|| invalid("upload permit already used or revoked"))?;
    incoming.get_mut().set_read_timeout(Some(TIMEOUT))?;
    note(report.as_ref(), b"opened\n")?;
    receiver.try_send(Upload { incoming, report }).map_err(|_| invalid("upload no longer has a receiver"))
}

pub struct Upload {
    incoming: BufReader<TcpStream>,
    report: Option<PathBuf>,
}

impl Upload {
    pub fn relay(mut self, mut downstream: &TcpStream) -> io::Result<()> {
        match self.copy_chunks(&mut downstream) {
            Ok(()) => {
                self.incoming.get_mut().write_all(b"HTTP/1.1 204 No Content\r\nConnection: close\r\n\r\n")?;
                note(self.report.as_ref(), b"complete\n")
            }
            Err(error) => {
                let _ = self.incoming.get_mut().write_all(b"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\nContent-Length: 0\r\n\r\n");
                Err(error)
            }
        }
    }

    fn copy_chunks(&mut self, dst: &mut &TcpStream) -> io::Result<()> {
        let mut line = Vec::with_capacity(34);
        let mut buf = [0u8; 16 << 10];
        loop {
            line.clear();
            (&mut self.incoming).take(34).read_until(b'\n', &mut line)?;
            let hex = line.strip_suffix(b"\r\n").filter(|h| !h.is_empty() && h.len() <= 8 && h.iter().all(u8::is_ascii_hexdigit))
                .ok_or_else(|| invalid("invalid upload chunk head"))?;
            let mut size = usize::from_str_radix(std::str::from_utf8(hex).unwrap(), 16)
                .map_err(|_| invalid("invalid upload chunk length"))?;
            if size > 8 << 20 { return Err(invalid("fixture upload chunk too large")); }
            if size != 0 { dst.write_all(&line)?; }
            let terminal = size == 0;
            while size > 0 {
                let n = size.min(buf.len());
                self.incoming.read_exact(&mut buf[..n])?;
                dst.write_all(&buf[..n])?;
                size -= n;
            }
            let mut newline = [0; 2];
            self.incoming.read_exact(&mut newline)?;
            if newline != *b"\r\n" { return Err(invalid("invalid upload chunk terminator")); }
            if terminal { return Ok(()); } // Public EOF follows Bun's JSON result, not the internal ack.
            dst.write_all(&newline)?;
        }
    }
}
