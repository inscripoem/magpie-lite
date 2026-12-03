//! The gateway's local `usage.jsonl`, shared with Magpie.
//!
//! `noStats` controls telemetry, not this file. A failed append must not turn a
//! successful model response into an error: request handlers use
//! [`UsageStore::append_best_effort`], while administration and tests can inspect
//! the error returned by [`UsageStore::append`]. No request or response body is
//! captured here. Unknown JSON fields survive a read/write round trip.

use serde::{Deserialize, Deserializer, Serialize};
use serde_json::Value;
use std::collections::BTreeMap;
use std::fs::{self, File, OpenOptions};
use std::io::{self, BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::time::{SystemTime, UNIX_EPOCH};

// Magpie has one process-wide append lock, not a lock held while querying the
// history. Open per append so replacement/removal and Windows renames work.
static APPEND_LOCK: Mutex<()> = Mutex::new(());
const ZERO_TIME: &str = "0001-01-01T00:00:00Z";

fn zero_time() -> String {
    ZERO_TIME.to_owned()
}
fn empty(s: &str) -> bool {
    s.is_empty()
}
fn zero(n: &i64) -> bool {
    *n == 0
}
fn no(b: &bool) -> bool {
    !*b
}

// Go's encoding/json treats null scalar struct fields as their zero value.
fn nullable<'de, D, T>(d: D) -> Result<T, D::Error>
where
    D: Deserializer<'de>,
    T: Deserialize<'de> + Default,
{
    Ok(Option::<T>::deserialize(d)?.unwrap_or_default())
}

fn read_time<'de, D: Deserializer<'de>>(d: D) -> Result<String, D::Error> {
    let text = Option::<String>::deserialize(d)?.unwrap_or_else(zero_time);
    parse_time(&text).map_err(serde::de::Error::custom)?;
    Ok(text)
}

/// The fields needed to account for a completed request. Other Magpie fields
/// (account/key/session, timing, wire bytes, prices, and future fields) stay in
/// `extra`, under their original names. They are not nested in the file.
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct UsageRecord {
    #[serde(rename = "t", default = "zero_time", deserialize_with = "read_time")]
    pub time: String,
    #[serde(default, deserialize_with = "nullable")]
    pub agent: String,
    #[serde(default, deserialize_with = "nullable")]
    pub provider: String,
    #[serde(default, deserialize_with = "nullable")]
    pub model: String,
    #[serde(rename = "in", default, deserialize_with = "nullable")]
    pub input: i64,
    #[serde(rename = "out", default, deserialize_with = "nullable")]
    pub output: i64,
    #[serde(default, deserialize_with = "nullable")]
    pub cache_read: i64,
    #[serde(default, deserialize_with = "nullable")]
    pub cache_write: i64,
    #[serde(default, deserialize_with = "nullable", skip_serializing_if = "zero")]
    pub cache_write_1h: i64,
    #[serde(default, deserialize_with = "nullable", skip_serializing_if = "zero")]
    pub reasoning: i64,
    #[serde(rename = "ms", default, deserialize_with = "nullable")]
    pub millis: i64,
    #[serde(default, deserialize_with = "nullable")]
    pub status: i64,
    #[serde(
        rename = "err",
        default,
        deserialize_with = "nullable",
        skip_serializing_if = "empty"
    )]
    pub error: String,
    #[serde(default, deserialize_with = "nullable", skip_serializing_if = "empty")]
    pub err_type: String,
    #[serde(default, deserialize_with = "nullable", skip_serializing_if = "empty")]
    pub source: String,
    #[serde(default, deserialize_with = "nullable", skip_serializing_if = "zero")]
    pub route_id: i64,
    #[serde(default, deserialize_with = "nullable", skip_serializing_if = "zero")]
    pub tries: i64,
    #[serde(default, deserialize_with = "nullable", skip_serializing_if = "no")]
    pub handed_on: bool,
    #[serde(flatten)]
    pub extra: BTreeMap<String, Value>,
}

impl Default for UsageRecord {
    fn default() -> Self {
        Self {
            time: zero_time(),
            agent: String::new(),
            provider: String::new(),
            model: String::new(),
            input: 0,
            output: 0,
            cache_read: 0,
            cache_write: 0,
            cache_write_1h: 0,
            reasoning: 0,
            millis: 0,
            status: 0,
            error: String::new(),
            err_type: String::new(),
            source: String::new(),
            route_id: 0,
            tries: 0,
            handed_on: false,
            extra: BTreeMap::new(),
        }
    }
}

impl UsageRecord {
    pub fn is_probe(&self) -> bool {
        matches!(self.source.as_str(), "probe" | "mcp" | "search")
    }
    pub fn canceled(&self) -> bool {
        self.status == 499
            && (self.err_type == "agent_canceled" || self.error == "the agent canceled the request")
    }
    pub fn failed(&self) -> bool {
        (self.status >= 400 || !self.error.is_empty()) && !self.canceled()
    }
    pub fn answered(&self) -> bool {
        !self.failed() && !self.canceled()
    }

    pub fn from_json(bytes: &[u8]) -> io::Result<Self> {
        // Parse the object first: Go accepts repeated keys with the last value
        // winning, whereas direct serde struct deserialization rejects them.
        let value: Value = serde_json::from_slice(bytes).map_err(invalid)?;
        if value.is_null() {
            return Ok(Self::default());
        }
        serde_json::from_value(value).map_err(invalid)
    }

    fn encoded(&self) -> io::Result<Vec<u8>> {
        const RESERVED: &[&str] = &[
            "t",
            "agent",
            "provider",
            "model",
            "in",
            "out",
            "cache_read",
            "cache_write",
            "cache_write_1h",
            "reasoning",
            "ms",
            "status",
            "err",
            "err_type",
            "source",
            "route_id",
            "tries",
            "handed_on",
        ];
        if self.extra.keys().any(|k| RESERVED.contains(&k.as_str())) {
            return Err(invalid("usage extra field shadows a typed field"));
        }
        parse_time(&self.time)?;
        let mut bytes = serde_json::to_vec(self).map_err(invalid)?;
        bytes.push(b'\n');
        Ok(bytes)
    }
}

fn invalid(error: impl std::fmt::Display) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, error.to_string())
}

/// A streaming scan reports skipped malformed records and an unfinished tail;
/// unreadable files produce an error, never a fabricated empty history.
#[derive(Clone, Debug, Default, Serialize, PartialEq, Eq)]
pub struct ScanReport {
    pub complete_records: u64,
    pub malformed_lines: u64,
    pub unfinished_tail_bytes: u64,
}

#[derive(Clone, Debug)]
pub struct UsageStore {
    path: PathBuf,
}

impl UsageStore {
    /// `config_dir` is Magpie's configuration folder, containing providers.json.
    pub fn new(config_dir: impl AsRef<Path>) -> Self {
        Self {
            path: config_dir.as_ref().join("usage.jsonl"),
        }
    }
    pub fn path(&self) -> &Path {
        &self.path
    }

    pub fn append(&self, record: &UsageRecord) -> io::Result<()> {
        let mut stamped;
        let record = if record.time == ZERO_TIME {
            stamped = record.clone();
            stamped.time = now_rfc3339()?;
            &stamped
        } else {
            record
        };
        let bytes = record.encoded()?;
        let _guard = APPEND_LOCK.lock().unwrap_or_else(|e| e.into_inner());
        let mut options = OpenOptions::new();
        options.create(true).append(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            options.mode(0o600);
        }
        #[cfg(windows)]
        {
            use std::os::windows::fs::OpenOptionsExt;
            options.share_mode(0x1 | 0x2 | 0x4); // READ | WRITE | DELETE
        }
        let mut file = match options.open(&self.path) {
            Ok(file) => file,
            Err(e) if e.kind() == io::ErrorKind::NotFound => {
                let parent = self
                    .path
                    .parent()
                    .ok_or_else(|| invalid("usage path has no parent"))?;
                let mut directories = fs::DirBuilder::new();
                directories.recursive(true);
                #[cfg(unix)]
                {
                    use std::os::unix::fs::DirBuilderExt;
                    directories.mode(0o755);
                }
                directories.create(parent)?;
                options.open(&self.path)?
            }
            Err(e) => return Err(e),
        };
        // Go File.Write retries short writes/EINTR under its process/FD lock.
        // This is not a cross-process record lock: concurrent writers rely on
        // the filesystem's append semantics, just as Go's usage.Append does.
        file.write_all(&bytes)?;
        Ok(())
    }

    /// A handler may record/log `false`, but must preserve its response.
    #[must_use]
    pub fn append_best_effort(&self, record: &UsageRecord) -> bool {
        self.append(record).is_ok()
    }

    /// Visit every valid, newline-terminated JSON record, including probes. No
    /// whole-history cache or file descriptor survives this call. Memory is
    /// proportional to one record, not the file. File/read errors are distinct
    /// from a missing file; malformed JSON follows Go's skip-line behavior.
    pub fn scan(&self, mut visit: impl FnMut(UsageRecord)) -> io::Result<ScanReport> {
        let file = {
            let _guard = APPEND_LOCK.lock().unwrap_or_else(|e| e.into_inner());
            match File::open(&self.path) {
                Ok(file) => file,
                Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(ScanReport::default()),
                Err(e) => return Err(e),
            }
        };
        let mut reader = BufReader::with_capacity(64 << 10, file);
        let mut line = Vec::new();
        let mut report = ScanReport::default();
        loop {
            line.clear();
            if reader.read_until(b'\n', &mut line)? == 0 {
                break;
            }
            if line.last() != Some(&b'\n') {
                report.unfinished_tail_bytes = line.len() as u64;
                break;
            }
            match UsageRecord::from_json(&line) {
                Ok(record) => {
                    report.complete_records += 1;
                    visit(record);
                }
                Err(_) => report.malformed_lines += 1,
            }
        }
        Ok(report)
    }

    /// The analogue of Go usage.Load: probes are excluded. The returned vector
    /// belongs to the caller; dropping it releases all historical records.
    pub fn load(&self) -> io::Result<Vec<UsageRecord>> {
        let mut records = Vec::new();
        self.scan(|record| {
            if !record.is_probe() {
                records.push(record);
            }
        })?;
        Ok(records)
    }

    pub fn totals(&self) -> io::Result<UsageTotals> {
        let mut total = UsageTotals::default();
        self.scan(|record| total.add(&record))?;
        Ok(total)
    }
}

/// Core token/request counters. Pricing, native-session deduplication, periods
/// and the full Magpie summary API are separate contracts, not fabricated here.
#[derive(Clone, Debug, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct UsageTotals {
    pub calls: i64,
    pub errors: i64,
    #[serde(skip_serializing_if = "zero")]
    pub retried: i64,
    #[serde(skip_serializing_if = "zero")]
    pub canceled: i64,
    #[serde(skip_serializing_if = "zero")]
    pub loops: i64,
    pub input: i64,
    pub output: i64,
    pub cache_read: i64,
    pub cache_write: i64,
    #[serde(skip_serializing_if = "zero")]
    pub cache_write_1h: i64,
    pub reasoning: i64,
}

impl UsageTotals {
    pub fn add(&mut self, r: &UsageRecord) {
        if r.is_probe() {
            return;
        }
        if !r.handed_on {
            self.calls += 1;
            if r.canceled() {
                self.canceled += 1;
            } else if r.failed() {
                self.errors += 1;
                if r.err_type == "reply_loop" {
                    self.loops += 1;
                }
            } else if r.tries > 1 {
                self.retried += 1;
            }
        }
        self.input += r.input;
        self.output += r.output;
        self.cache_read += r.cache_read;
        self.cache_write += r.cache_write;
        self.cache_write_1h += r.cache_write_1h;
        self.reasoning += r.reasoning;
    }
}

/// UTC timestamp without a time-library/runtime dependency. Go reads this as
/// time.Time; the nanosecond fraction follows RFC3339Nano (trailing zeroes gone).
pub fn now_rfc3339() -> io::Result<String> {
    let elapsed = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_err(invalid)?;
    let seconds = i64::try_from(elapsed.as_secs()).map_err(invalid)?;
    let (year, month, day) = civil_from_days(seconds / 86_400);
    let part = seconds % 86_400;
    let mut stamp = format!(
        "{year:04}-{month:02}-{day:02}T{:02}:{:02}:{:02}",
        part / 3600,
        part / 60 % 60,
        part % 60
    );
    if elapsed.subsec_nanos() > 0 {
        stamp.push('.');
        stamp.push_str(format!("{:09}", elapsed.subsec_nanos()).trim_end_matches('0'));
    }
    stamp.push('Z');
    parse_time(&stamp)?;
    Ok(stamp)
}

fn civil_from_days(days: i64) -> (i64, i64, i64) {
    let z = days + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let year = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let day = doy - (153 * mp + 2) / 5 + 1;
    let month = mp + if mp < 10 { 3 } else { -9 };
    (year + i64::from(month <= 2), month, day)
}

fn parse_time(text: &str) -> io::Result<()> {
    let bytes = text.as_bytes();
    let digits = |at: usize, count: usize| -> Option<u32> {
        bytes.get(at..at + count)?.iter().try_fold(0, |n, b| {
            if b.is_ascii_digit() {
                Some(n * 10 + u32::from(b - b'0'))
            } else {
                None
            }
        })
    };
    let fail = || invalid("invalid Magpie usage timestamp");
    let y = digits(0, 4).ok_or_else(fail)?;
    let m = digits(5, 2).ok_or_else(fail)?;
    let d = digits(8, 2).ok_or_else(fail)?;
    if bytes.get(4) != Some(&b'-')
        || bytes.get(7) != Some(&b'-')
        || bytes.get(10) != Some(&b'T')
        || !(1..=12).contains(&m)
    {
        return Err(fail());
    }
    let leap = y % 4 == 0 && (y % 100 != 0 || y % 400 == 0);
    let month_days = [
        31,
        if leap { 29 } else { 28 },
        31,
        30,
        31,
        30,
        31,
        31,
        30,
        31,
        30,
        31,
    ][m as usize - 1];
    if d == 0 || d > month_days {
        return Err(fail());
    }
    let hour_len = if bytes.get(12) == Some(&b':') { 1 } else { 2 };
    let h = digits(11, hour_len).ok_or_else(fail)?;
    let p = 11 + hour_len;
    let min = digits(p + 1, 2).ok_or_else(fail)?;
    let sec = digits(p + 4, 2).ok_or_else(fail)?;
    if bytes.get(p) != Some(&b':')
        || bytes.get(p + 3) != Some(&b':')
        || h > 23
        || min > 59
        || sec > 59
    {
        return Err(fail());
    }
    let mut at = p + 6;
    if matches!(bytes.get(at), Some(b'.' | b',')) {
        at += 1;
        let start = at;
        while bytes.get(at).is_some_and(u8::is_ascii_digit) {
            at += 1;
        }
        if at == start {
            return Err(fail());
        }
    }
    if bytes.get(at..) == Some(b"Z") {
        return Ok(());
    }
    if !matches!(bytes.get(at), Some(b'+' | b'-'))
        || bytes.get(at + 3) != Some(&b':')
        || bytes.len() != at + 6
    {
        return Err(fail());
    }
    // Match Go's RFC3339 parser's fallback boundary handling as well.
    if digits(at + 1, 2).ok_or_else(fail)? > 24 || digits(at + 4, 2).ok_or_else(fail)? > 60 {
        return Err(fail());
    }
    Ok(())
}
