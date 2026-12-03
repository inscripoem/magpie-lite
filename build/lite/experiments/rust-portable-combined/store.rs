//! Persist first-account selection for the ordinary API plugin fixture.
use crate::{invalid, json::Document};
use std::cmp::Reverse;
use std::fs::{self, File};
use std::io::{self, Read, Write};
use std::ops::Range;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::thread;
use std::time::{Duration, Instant};

const MAX_FILE: u64 = 256 * 1024;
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
            match read_file(&backup, false) {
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

struct Lock(File);

impl Drop for Lock {
    fn drop(&mut self) {
        platform::unlock(&self.0);
    }
}

fn lock(path: &Path) -> io::Result<Lock> {
    let file = platform::regular(path, true)?;
    let start = Instant::now();
    loop {
        if platform::try_lock(&file)? {
            return Ok(Lock(file));
        }
        if start.elapsed() >= Duration::from_secs(10) {
            return Err(io::Error::new(io::ErrorKind::TimedOut, "fixture login file is locked"));
        }
        thread::sleep(Duration::from_millis(5));
    }
}

pub(crate) fn read(path: &Path) -> io::Result<Vec<u8>> {
    read_file(path, true)
}

fn read_file(path: &Path, known: bool) -> io::Result<Vec<u8>> {
    platform::read_retry(known, || {
        let file = platform::regular(path, false)?;
        let mut data = Vec::new();
        file.take(MAX_FILE + 1).read_to_end(&mut data)?;
        if data.len() as u64 > MAX_FILE {
            return Err(invalid("fixture login file is too large"));
        }
        Ok(data)
    })
}

fn replace(path: &Path, data: &[u8]) -> io::Result<()> {
    let (temp, mut file) = loop {
        let id = TEMP_ID.fetch_add(1, Ordering::Relaxed);
        let temp = path.with_file_name(format!(".fixture-logins-{}-{id}", std::process::id()));
        match platform::temp(&temp) {
            Ok(file) => break (temp, file),
            Err(e) if e.kind() == io::ErrorKind::AlreadyExists => continue,
            Err(e) => return Err(e),
        }
    };
    let result = (|| {
        file.write_all(data)?;
        platform::flush_private(&file)?;
        drop(file);
        platform::rename(&temp, path)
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

// These operations mirror Go filelock and steady for the fixture's local files.
// Reading rows, writing only selection spans and keeping .bak live above this boundary.
#[cfg(unix)]
mod platform {
    use super::invalid;
    use std::fs::{self, File, OpenOptions, TryLockError};
    use std::io;
    use std::os::unix::fs::{OpenOptionsExt, PermissionsExt};
    use std::path::Path;

    #[cfg(target_os = "linux")]
    const NO_FOLLOW: i32 = 0o400000;
    #[cfg(target_os = "macos")]
    const NO_FOLLOW: i32 = 0x100;

    pub fn regular(path: &Path, lock: bool) -> io::Result<File> {
        let file = OpenOptions::new().read(true).write(lock).create(lock)
            .mode(0o600).custom_flags(NO_FOLLOW).open(path)?;
        if !file.metadata()?.is_file() {
            return Err(invalid("fixture account path is not a regular file"));
        }
        Ok(file)
    }

    pub fn temp(path: &Path) -> io::Result<File> {
        OpenOptions::new().write(true).create_new(true).mode(0o600).open(path)
    }

    pub fn flush_private(file: &File) -> io::Result<()> {
        file.set_permissions(fs::Permissions::from_mode(0o600))?;
        file.sync_all()
    }

    pub fn try_lock(file: &File) -> io::Result<bool> {
        match file.try_lock() {
            Ok(()) => Ok(true),
            Err(TryLockError::WouldBlock) => Ok(false),
            Err(TryLockError::Error(e)) => Err(e),
        }
    }

    pub fn unlock(file: &File) {
        let _ = file.unlock();
    }

    pub fn read_retry<T>(_: bool, read: impl FnOnce() -> io::Result<T>) -> io::Result<T> {
        read()
    }

    pub fn rename(from: &Path, to: &Path) -> io::Result<()> {
        fs::rename(from, to)
    }
}

#[cfg(windows)]
mod platform {
    use super::invalid;
    use std::ffi::c_void;
    use std::fs::{self, File, OpenOptions};
    use std::io;
    use std::os::windows::ffi::OsStrExt;
    use std::os::windows::fs::{MetadataExt, OpenOptionsExt};
    use std::os::windows::io::{AsRawHandle, RawHandle};
    use std::path::Path;
    use std::ptr;
    use std::thread;
    use std::time::Duration;

    const SHARE_READ: u32 = 0x1;
    const SHARE_WRITE: u32 = 0x2;
    const OPEN_REPARSE_POINT: u32 = 0x0020_0000;
    const REPARSE_POINT: u32 = 0x400;
    const FAIL_IMMEDIATELY: u32 = 0x1;
    const EXCLUSIVE_LOCK: u32 = 0x2;
    const LOCK_VIOLATION: i32 = 33;
    const FILE_NOT_FOUND: i32 = 2;
    const REPLACE_EXISTING: u32 = 0x1;

    #[repr(C)]
    struct Overlapped {
        internal: usize,
        internal_high: usize,
        offset: u32,
        offset_high: u32,
        event: *mut c_void,
    }

    impl Overlapped {
        fn start_of_file() -> Self {
            Self { internal: 0, internal_high: 0, offset: 0, offset_high: 0, event: ptr::null_mut() }
        }
    }

    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn LockFileEx(file: RawHandle, flags: u32, reserved: u32, low: u32, high: u32, offset: *mut Overlapped) -> i32;
        fn UnlockFileEx(file: RawHandle, reserved: u32, low: u32, high: u32, offset: *mut Overlapped) -> i32;
        fn MoveFileExW(from: *const u16, to: *const u16, flags: u32) -> i32;
    }

    pub fn regular(path: &Path, lock: bool) -> io::Result<File> {
        let file = OpenOptions::new().read(true).write(lock).create(lock)
            .share_mode(SHARE_READ | SHARE_WRITE).custom_flags(OPEN_REPARSE_POINT).open(path)?;
        let info = file.metadata()?;
        if !info.is_file() || info.file_attributes() & REPARSE_POINT != 0 {
            return Err(invalid("fixture account path is not a regular file"));
        }
        Ok(file)
    }

    pub fn temp(path: &Path) -> io::Result<File> {
        // Windows' Go mode handles file attributes, not a chmod-style ACL.
        OpenOptions::new().write(true).create_new(true).share_mode(SHARE_READ | SHARE_WRITE).open(path)
    }

    pub fn flush_private(file: &File) -> io::Result<()> {
        file.sync_all()
    }

    pub fn try_lock(file: &File) -> io::Result<bool> {
        let mut offset = Overlapped::start_of_file();
        // Use the same one-byte range as Go, rather than std's whole-file lock.
        let locked = unsafe { LockFileEx(file.as_raw_handle(), EXCLUSIVE_LOCK | FAIL_IMMEDIATELY, 0, 1, 0, &mut offset) };
        if locked != 0 {
            return Ok(true);
        }
        let error = io::Error::last_os_error();
        if error.raw_os_error() == Some(LOCK_VIOLATION) { Ok(false) } else { Err(error) }
    }

    pub fn unlock(file: &File) {
        let mut offset = Overlapped::start_of_file();
        // The file owns the live handle and will also release the OS lock on close.
        unsafe { UnlockFileEx(file.as_raw_handle(), 0, 1, 0, &mut offset) };
    }

    fn retry<T>(mut operation: impl FnMut() -> io::Result<T>) -> io::Result<T> {
        let mut result = operation();
        for _ in 0..50 {
            match &result {
                // InvalidData is this fixture's own validation, not a transient OS error.
                Err(e) if !matches!(e.kind(), io::ErrorKind::NotFound | io::ErrorKind::InvalidData) => (),
                _ => break,
            }
            thread::sleep(Duration::from_millis(10));
            result = operation();
        }
        result
    }

    pub fn read_retry<T>(known: bool, mut read: impl FnMut() -> io::Result<T>) -> io::Result<T> {
        let mut result = retry(&mut read);
        if known {
            for _ in 0..15 {
                if !result.as_ref().err().is_some_and(|e| e.raw_os_error() == Some(FILE_NOT_FOUND)) {
                    break;
                }
                thread::sleep(Duration::from_millis(1));
                result = retry(&mut read);
            }
        }
        result
    }

    fn wide(path: &Path) -> io::Result<Vec<u16>> {
        let parent = path.parent().ok_or_else(|| invalid("fixture account path is relative"))?;
        let name = path.file_name().ok_or_else(|| invalid("fixture account path is missing a name"))?;
        // Use the verbatim path of the existing directory, without opening or following the file.
        let path = fs::canonicalize(parent)?.join(name);
        let mut name = path.as_os_str().encode_wide().collect::<Vec<_>>();
        if name.contains(&0) {
            return Err(invalid("fixture account path contains NUL"));
        }
        name.push(0);
        Ok(name)
    }

    pub fn rename(from: &Path, to: &Path) -> io::Result<()> {
        let from = wide(from)?;
        let to = wide(to)?;
        retry(|| {
            // The two terminated path buffers are kept alive through the call.
            let moved = unsafe { MoveFileExW(from.as_ptr(), to.as_ptr(), REPLACE_EXISTING) };
            if moved != 0 { Ok(()) } else { Err(io::Error::last_os_error()) }
        })
    }
}
