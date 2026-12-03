//! Hold one partial SSE event so an upstream cut cannot corrupt the error frame.
use crate::{invalid, json::quote};
use std::io::{self, Write};
use std::net::TcpStream;

const MAX_HELD: usize = 128 << 10;

pub struct Output<'a> {
    downstream: &'a TcpStream,
    sse: bool,
    held: Vec<u8>,
}

impl<'a> Output<'a> {
    pub fn new(downstream: &'a TcpStream, mime: &str) -> Self {
        Self { downstream, sse: mime.split(';').next() == Some("text/event-stream"), held: Vec::new() }
    }

    pub fn push(&mut self, data: &[u8]) -> io::Result<()> {
        if !self.sse {
            return chunk(self.downstream, &[], data);
        }
        let complete = end_of_last_event(data, &self.held);
        if complete > 0 {
            chunk(self.downstream, &self.held, &data[..complete])?;
            self.held.clear();
        }
        let remainder = &data[complete..];
        if self.held.len() + remainder.len() > MAX_HELD {
            return Err(invalid("fixture SSE event exceeded its hold limit"));
        }
        self.held.extend_from_slice(remainder);
        Ok(())
    }

    pub fn finish(self) -> io::Result<()> {
        let mut wire = self.downstream;
        chunk(wire, &[], &self.held)?;
        wire.write_all(b"0\r\n\r\n")
    }

    pub fn fail(self, provider: &str, error: &str) -> io::Result<()> {
        if !self.sse { return Err(invalid(error)); }
        let message = quote(&format!("{provider}: connection lost mid-reply ({error})"));
        let data = format!("data: {{\"error\":{{\"message\":{message},\"type\":\"api_error\"}}}}\n\ndata: [DONE]\n\n");
        // Already-complete events ended with a blank line. Any partial event
        // held past that point is discarded before the mid-stream error.
        chunk(self.downstream, &[], data.as_bytes())?;
        let mut wire = self.downstream;
        wire.write_all(b"0\r\n\r\n")
    }
}

fn chunk(mut wire: &TcpStream, previous: &[u8], data: &[u8]) -> io::Result<()> {
    let size = previous.len() + data.len();
    if size == 0 { return Ok(()); }
    write!(wire, "{size:x}\r\n")?;
    wire.write_all(previous)?;
    wire.write_all(data)?;
    wire.write_all(b"\r\n")
}

fn end_of_last_event(data: &[u8], held: &[u8]) -> usize {
    for end in (0..data.len()).rev() {
        if data[end] != b'\n' { continue; }
        let before = &data[..end];
        if before.ends_with(b"\n") || before.ends_with(b"\n\r")
            || before.is_empty() && (held.ends_with(b"\n") || held.ends_with(b"\n\r"))
            || before == b"\r" && held.ends_with(b"\n") {
            return end + 1;
        }
    }
    0
}
