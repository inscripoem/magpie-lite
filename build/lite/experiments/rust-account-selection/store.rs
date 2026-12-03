//! Persist first-account selection for the ordinary API plugin fixture.
use crate::{invalid, json::Document};
use std::cmp::Reverse;
use std::fs::{self, File, OpenOptions, TryLockError};
use std::io::{self, Read, Write};
use std::ops::Range;
use std::os::unix::fs::OpenOptionsExt;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::thread;
use std::time::{Duration, Instant};

const MAX_FILE: u64 = 256 * 1024;
// Linux O_NOFOLLOW. The fixture must have regular, private profile files.
const NO_FOLLOW: i32 = 0o400000;
static TEMP_ID: AtomicUsize = AtomicUsize::new(0);

type Span = Range<usize>;

pub struct Choice {
    path: PathBuf,
    agent: String,
}

impl Choice {
    pub fn new(dir: &Path, provider: &str) -> Self {
        Self { path: dir.join("logins.json"), agent: format!("plugin:{provider}") }
    }

    pub fn active(&self, accounts: &[(&str, &str)]) -> io::Result<usize> {
        let raw = read(&self.path)?;
        Ok(selected(&rows(&raw, &self.agent, accounts)?).account)
    }

    // Retain the lock until the new selection has also been published in memory.
    pub fn store(&self, accounts: &[(&str, &str)], account: usize,
                 selected_in_process: &AtomicUsize) -> io::Result<()> {
        let _lock = lock(&self.path.with_extension("json.lock"))?;
        let raw = read(&self.path)?;
        let records = rows(&raw, &self.agent, accounts)?;
        let prior = selected(&records).account;
        let mut edits = Vec::new();
        for row in records {
            let first = row.account == account;
            if row.first != first {
                let value = if first { b"true".as_slice() } else { b"false".as_slice() };
                edit(&mut edits, row.first_span, row.start, b"first", value);
            }
            if row.account != account && row.account == prior && !row.on {
                edit(&mut edits, row.on_span, row.start, b"on", b"true");
            }
        }
        if !edits.is_empty() {
            // Do not reserialize arbitrary fields. Keeping the raw spans also
            // keeps future number, string, duplicate key and whitespace data.
            let mut next = raw.clone();
            edits.sort_by_key(|(span, _)| Reverse(span.start));
            for (span, value) in edits {
                next.splice(span, value);
            }
            if selected(&rows(&next, &self.agent, accounts)?).account != account {
                return Err(invalid("fixture selection could not be verified"));
            }
            let backup = self.path.with_extension("json.bak");
            match read(&backup) {
                Ok(previous) if previous == raw => {}
                Ok(_) => replace(&backup, &raw)?,
                Err(e) if e.kind() == io::ErrorKind::NotFound => replace(&backup, &raw)?,
                Err(e) => return Err(e),
            }
            replace(&self.path, &next)?;
        }
        selected_in_process.store(account, Ordering::Release);
        Ok(())
    }
}

fn lock(path: &Path) -> io::Result<File> {
    let file = OpenOptions::new().read(true).write(true).create(true)
        .mode(0o600).custom_flags(NO_FOLLOW).open(path)?;
    if !file.metadata()?.is_file() {
        return Err(invalid("fixture lock is not a regular file"));
    }
    let start = Instant::now();
    loop {
        match file.try_lock() {
            Ok(()) => return Ok(file),
            Err(TryLockError::WouldBlock) if start.elapsed() < Duration::from_secs(10) =>
                thread::sleep(Duration::from_millis(5)),
            Err(TryLockError::WouldBlock) =>
                return Err(io::Error::new(io::ErrorKind::TimedOut, "fixture login file is locked")),
            Err(TryLockError::Error(e)) => return Err(e),
        }
    }
}

fn read(path: &Path) -> io::Result<Vec<u8>> {
    let file = OpenOptions::new().read(true).custom_flags(NO_FOLLOW).open(path)?;
    if !file.metadata()?.is_file() {
        return Err(invalid("fixture logins is not a regular file"));
    }
    let mut data = Vec::new();
    file.take(MAX_FILE + 1).read_to_end(&mut data)?;
    if data.len() as u64 > MAX_FILE {
        return Err(invalid("fixture login file is too large"));
    }
    Ok(data)
}

fn replace(path: &Path, data: &[u8]) -> io::Result<()> {
    let (temp, mut file) = loop {
        let id = TEMP_ID.fetch_add(1, Ordering::Relaxed);
        let temp = path.with_file_name(format!(".fixture-logins-{}-{id}", std::process::id()));
        match OpenOptions::new().write(true).create_new(true).mode(0o600).open(&temp) {
            Ok(file) => break (temp, file),
            Err(e) if e.kind() == io::ErrorKind::AlreadyExists => continue,
            Err(e) => return Err(e),
        }
    };
    let result = (|| {
        file.write_all(data)?;
        file.sync_all()?;
        drop(file);
        fs::rename(&temp, path)
    })();
    if result.is_err() {
        let _ = fs::remove_file(&temp);
    }
    result
}

struct Row {
    account: usize,
    first: bool,
    on: bool,
    first_span: Option<Span>,
    on_span: Option<Span>,
    start: usize,
}

fn selected(rows: &[Row]) -> &Row {
    // The original side-login read uses the last visible explicit first,
    // and defaults to the first persisted row (not the plugin reply order).
    rows.iter().rfind(|row| row.first).unwrap_or(&rows[0])
}

fn rows(data: &[u8], agent: &str, accounts: &[(&str, &str)]) -> io::Result<Vec<Row>> {
    let doc = Document::parse_fixture_roster(data)?;
    let root = doc.value();
    let len = root.len().ok_or_else(|| invalid("fixture logins must be an array"))?;
    let mut at = leading(data, 0) + 1;
    let mut out = Vec::new();
    for i in 0..len {
        let start = leading(data, at);
        let end = value_end(data, start);
        // Skipping a validated array item's closing delimiter cannot run past the input.
        at = leading(data, end) + 1;
        let row = root.at(i).ok_or_else(|| invalid("fixture login row missing"))?;
        if row.text(c"agent") != Some(agent) { continue; }
        let slot = row.text(c"home").ok_or_else(|| invalid("fixture slot missing"))?;
        let account = accounts.iter().position(|(key, label)| *key == slot && row.text(c"user") == Some(label))
            .ok_or_else(|| invalid("persisted fixture account does not match Bun"))?;
        if out.iter().any(|r: &Row| r.account == account)
            || row.text(c"id").is_none_or(str::is_empty)
            || row.text(c"hidden").is_some_and(|s| !s.is_empty())
            || row.text(c"lapsed").is_some_and(|s| !s.is_empty())
            || row.get(c"offUntil").is_some() {
            return Err(invalid("unsupported fixture account identity or state"));
        }
        let (first_span, on_span) = marks(data, start + 1, end - 1)?;
        let first = flag(row.get(c"first").and_then(|v| v.boolean()), first_span.is_some())?;
        let on = flag(row.get(c"on").and_then(|v| v.boolean()), on_span.is_some())?;
        out.push(Row { account, first, on, first_span, on_span, start: start + 1 });
    }
    if out.is_empty() || out.len() != accounts.len() {
        return Err(invalid("original Magpie did not seed every fixture slot"));
    }
    Ok(out)
}

fn flag(value: Option<bool>, field_present: bool) -> io::Result<bool> {
    if field_present != value.is_some() {
        return Err(invalid("fixture account uses a noncanonical selection field"));
    }
    Ok(value.unwrap_or(false))
}

fn edit(edits: &mut Vec<(Span, Vec<u8>)>, field: Option<Span>, start: usize, key: &[u8], value: &[u8]) {
    if let Some(span) = field {
        edits.push((span, value.to_vec()));
    } else {
        let inserted = [b"\"", key, b"\":", value, b","].concat();
        edits.push((start..start, inserted));
    }
}

// The document has already passed strict JSON parsing. This pass identifies
// the original byte spans of the two fields we are allowed to write.
fn marks(data: &[u8], start: usize, end: usize) -> io::Result<(Option<Span>, Option<Span>)> {
    let mut first = None;
    let mut on = None;
    let mut at = leading(data, start);
    while at < end {
        let key_end = string_end(data, at);
        let key = &data[at + 1..key_end - 1];
        let value = leading(data, leading(data, key_end) + 1);
        let next = value_end(data, value);
        let save = match key {
            b"first" => Some(&mut first),
            b"on" => Some(&mut on),
            other if other.eq_ignore_ascii_case(b"first") || other.eq_ignore_ascii_case(b"on") =>
                return Err(invalid("fixture selection field uses a different spelling")),
            _ => None,
        };
        if let Some(field) = save {
            if field.replace(value..next).is_some() {
                return Err(invalid("duplicate fixture selection field"));
            }
        }
        at = leading(data, leading(data, next) + 1);
    }
    Ok((first, on))
}

fn leading(data: &[u8], mut at: usize) -> usize {
    while data.get(at).is_some_and(u8::is_ascii_whitespace) { at += 1; }
    at
}

fn string_end(data: &[u8], mut at: usize) -> usize {
    at += 1;
    while at < data.len() {
        match data[at] {
            b'\\' => at += 2,
            b'"' => return at + 1,
            _ => at += 1,
        }
    }
    at
}

fn value_end(data: &[u8], mut at: usize) -> usize {
    let mut depth = 0;
    while at < data.len() {
        match data[at] {
            b'"' => at = string_end(data, at),
            b'{' | b'[' => { depth += 1; at += 1; }
            b'}' | b']' if depth > 0 => { depth -= 1; at += 1; }
            b'}' | b']' | b',' if depth == 0 => break,
            c if depth == 0 && c.is_ascii_whitespace() => break,
            _ => at += 1,
        }
    }
    at
}
