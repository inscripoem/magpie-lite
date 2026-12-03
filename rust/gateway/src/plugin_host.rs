//! The JSON-line protocol of Magpie's unchanged Bun plugin host.
//!
//! No provider, account, package, hook or notification is fixture-specific.
//! The owner supplies the real Bun command/environment and `init` parameters.
//! Notifications must be drained on a separate worker: the lossless bounded
//! queue deliberately backpressures stdout when its consumer stops.
//!
//! Process-tree ownership, restart generations, provider caches and persistence
//! of notification effects belong to the gateway, not this transport. `close`
//! ends/reaps the direct host; it does not claim to end plugin grandchildren.

use base64::{engine::general_purpose::STANDARD, Engine};
use serde_json::{json, Value};
use std::collections::{BTreeMap, HashMap, VecDeque};
use std::fmt;
use std::io::{self, BufRead, BufReader, Read, Write};
use std::process::{Child, Command, ExitStatus, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Condvar, Mutex, Weak};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

// internal/plugin/host.go and host.js at compatibility pin 18ce2cf158a3.
pub const STREAM_WINDOW: usize = 512 << 10;
pub const STREAM_BUDGET: usize = 64 << 20;
pub const STREAM_LIMIT: usize = STREAM_BUDGET / STREAM_WINDOW;
pub const RPC_RESERVE: usize = 64;
pub const CALL_LIMIT: usize = STREAM_LIMIT + RPC_RESERVE;
pub const FRAME_MAX: usize = 64 << 10;
pub const FRAME_OVERHEAD: usize = 2048;
pub const WIRE_LINE_MAX: usize = 32 << 20;
pub const HEAD_BYTES_MAX: usize = 64 << 10;
pub const HEAD_ENTRIES_MAX: usize = 256;
pub const STREAM_WAIT: Duration = Duration::from_secs(60);
pub const BODY_IDLE_WAIT: Duration = Duration::from_secs(30 * 60);

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum HostError {
    Io(String),
    Closed(String),
    Rpc(String),
    Protocol(String),
    Timeout,
    Cancelled,
    TooManyCalls,
    Cleanup(String),
}

impl fmt::Display for HostError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Io(s) | Self::Closed(s) | Self::Rpc(s) | Self::Protocol(s) | Self::Cleanup(s) => {
                f.write_str(s)
            }
            Self::Timeout => f.write_str("the plugin call timed out"),
            Self::Cancelled => f.write_str("the plugin call was cancelled"),
            Self::TooManyCalls => {
                f.write_str("too many plugin calls are in flight; try again shortly")
            }
        }
    }
}
impl std::error::Error for HostError {}
impl From<io::Error> for HostError {
    fn from(value: io::Error) -> Self {
        Self::Io(value.to_string())
    }
}
pub type Result<T> = std::result::Result<T, HostError>;

#[derive(Debug, Clone)]
pub struct HostOptions {
    /// A queue policy, not a limit on legitimate request size: one larger
    /// request is admitted alone and other writers wait for room.
    pub queued_write_bytes: usize,
    /// Lossless notifications backpressure stdout at this many queued lines.
    pub notification_capacity: usize,
    pub body_idle_timeout: Duration,
    pub shutdown_timeout: Duration,
}
impl Default for HostOptions {
    fn default() -> Self {
        Self {
            queued_write_bytes: STREAM_BUDGET,
            notification_capacity: CALL_LIMIT,
            body_idle_timeout: BODY_IDLE_WAIT,
            shutdown_timeout: Duration::from_secs(3),
        }
    }
}

#[derive(Debug)]
pub enum Event {
    Head {
        status: u16,
        headers: BTreeMap<String, String>,
    },
    Chunk(Vec<u8>),
    Result(Value),
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Phase {
    Sending,
    Active,
    Draining,
    Aborting,
    Released,
}

struct CallData {
    phase: Phase,
    stream: bool,
    cancellable: bool,
    sent: bool,
    headed: bool,
    owed: usize,
    queue: VecDeque<Event>,
    terminal: Option<Result<Value>>,
    over: Option<HostError>,
}
struct CallCell {
    data: Mutex<CallData>,
    wake: Condvar,
}

enum Outbound {
    Request { id: u64, bytes: Vec<u8> },
    Control(u64),
}
impl Outbound {
    fn id(&self) -> u64 {
        match self {
            Self::Request { id, .. } | Self::Control(id) => *id,
        }
    }
}
#[derive(Default)]
struct Control {
    abort: bool,
    credit: usize,
}
struct State {
    next: u64,
    calls: HashMap<u64, Arc<CallCell>>,
    streams: usize,
    outbound: VecDeque<Outbound>,
    request_count: usize,
    request_bytes: usize,
    controls: HashMap<u64, Control>,
    notifications: VecDeque<Value>,
    dead: Option<HostError>,
}
struct Inner {
    state: Mutex<State>,
    wake: Condvar,
    options: HostOptions,
}

impl Inner {
    fn fail(&self, error: HostError) {
        let mut state = self.state.lock().unwrap();
        if state.dead.is_some() {
            return;
        }
        state.dead = Some(error.clone());
        for cell in state.calls.values() {
            let mut call = cell.data.lock().unwrap();
            // A completed vendor outcome survives a subsequent host failure.
            if call.phase != Phase::Draining {
                call.queue.clear();
                call.over = Some(error.clone());
                call.terminal = Some(Err(error.clone()));
                call.phase = Phase::Released;
            }
            cell.wake.notify_all();
        }
        state
            .calls
            .retain(|_, cell| cell.data.lock().unwrap().phase == Phase::Draining);
        state.streams = state
            .calls
            .values()
            .filter(|cell| cell.data.lock().unwrap().stream)
            .count();
        state.outbound.clear();
        state.controls.clear();
        state.request_bytes = 0;
        state.request_count = 0;
        self.wake.notify_all();
    }

    fn release_locked(&self, state: &mut State, id: u64, call: &mut CallData) {
        if state.calls.remove(&id).is_some() && call.stream {
            state.streams -= 1;
        }
        call.phase = Phase::Released;
        state.controls.remove(&id);
        state.outbound.retain(|entry| entry.id() != id);
        // At release a request was either unsent, or its terminal has arrived.
        state.request_count = state
            .outbound
            .iter()
            .filter(|e| matches!(e, Outbound::Request { .. }))
            .count();
        state.request_bytes = state
            .outbound
            .iter()
            .map(|e| match e {
                Outbound::Request { bytes, .. } => bytes.len(),
                _ => 0,
            })
            .sum();
        self.wake.notify_all();
    }

    fn control_locked(&self, state: &mut State, id: u64, abort: bool, credit: usize) {
        if let Some(control) = state.controls.get_mut(&id) {
            if abort {
                control.abort = true;
                control.credit = 0;
            } else if !control.abort {
                control.credit += credit;
            }
        } else {
            state.controls.insert(id, Control { abort, credit });
            state.outbound.push_back(Outbound::Control(id));
        }
        self.wake.notify_all();
    }

    fn cancel(&self, id: u64, cell: &CallCell, why: HostError) {
        let mut state = self.state.lock().unwrap();
        let mut call = cell.data.lock().unwrap();
        if matches!(call.phase, Phase::Released | Phase::Aborting) {
            return;
        }
        let abort =
            call.phase == Phase::Active && call.sent && call.cancellable && state.dead.is_none();
        call.queue.clear();
        call.owed = 0;
        call.over = Some(why.clone());
        call.terminal = Some(Err(why));
        if abort {
            call.phase = Phase::Aborting;
            // A slot remains held until abort has actually been written.
            self.control_locked(&mut state, id, true, 0);
        } else {
            self.release_locked(&mut state, id, &mut call);
        }
        cell.wake.notify_all();
    }

    fn dispatch_chunk(&self, id: u64, encoded: &[u8]) {
        // Decode transient base64 once; the queued frame retains no wire copy.
        let decoded = if !encoded.is_empty() && encoded.len() <= FRAME_MAX.div_ceil(3) * 4 {
            STANDARD
                .decode(encoded)
                .ok()
                .filter(|b| !b.is_empty() && b.len() <= FRAME_MAX)
        } else {
            None
        };
        self.dispatch_event(id, decoded.map(Event::Chunk));
    }

    fn dispatch_event(&self, id: u64, event: Option<Event>) {
        let state = self.state.lock().unwrap();
        let Some(cell) = state.calls.get(&id).cloned() else {
            return;
        };
        let mut call = cell.data.lock().unwrap();
        if call.phase != Phase::Active {
            return;
        }
        let cost = match &event {
            Some(Event::Chunk(bytes)) => bytes.len() + FRAME_OVERHEAD,
            _ => 0,
        };
        let head_ok = match &event {
            Some(Event::Head { headers, .. }) => {
                !call.headed
                    && headers.len() <= HEAD_ENTRIES_MAX
                    && headers
                        .iter()
                        .map(|(k, v)| k.len() + v.len() + 4)
                        .sum::<usize>()
                        <= HEAD_BYTES_MAX
            }
            _ => true,
        };
        if !call.stream || event.is_none() || !head_ok || call.owed + cost > STREAM_WINDOW {
            drop(call);
            drop(state);
            self.cancel(id, &cell, HostError::Protocol("the plugin sent more of a reply than the host credited; that request was given up on".into()));
            return;
        }
        if matches!(event, Some(Event::Head { .. })) {
            call.headed = true;
        }
        call.owed += cost;
        call.queue.push_back(event.unwrap());
        cell.wake.notify_all();
    }

    fn dispatch(&self, mut message: Value) {
        let id = message.get("id").and_then(Value::as_u64).unwrap_or(0);
        if id == 0 {
            let mut state = self.state.lock().unwrap();
            while state.dead.is_none()
                && state.notifications.len() >= self.options.notification_capacity
            {
                state = self.wake.wait(state).unwrap();
            }
            if state.dead.is_none() {
                state.notifications.push_back(message);
                self.wake.notify_all();
            }
            return;
        }
        if let Some(error) = message.get("error") {
            self.answer(
                id,
                Err(HostError::Rpc(
                    error
                        .get("message")
                        .and_then(Value::as_str)
                        .unwrap_or("the plugin call failed")
                        .to_owned(),
                )),
            );
        } else if message.get("result").is_some() {
            self.answer(id, Ok(message["result"].take()));
        } else if message.get("event").and_then(Value::as_str) == Some("chunk") {
            self.dispatch_chunk(
                id,
                message
                    .get("data")
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .as_bytes(),
            );
        } else if message.get("event").and_then(Value::as_str) == Some("head") {
            let event = message
                .get("status")
                .and_then(Value::as_u64)
                .and_then(|v| u16::try_from(v).ok())
                .and_then(|status| {
                    let headers = match message.get("headers") {
                        None | Some(Value::Null) => BTreeMap::new(),
                        Some(Value::Object(rows)) => rows
                            .iter()
                            .map(|(k, v)| v.as_str().map(|s| (k.clone(), s.to_owned())))
                            .collect::<Option<_>>()?,
                        _ => return None,
                    };
                    Some(Event::Head { status, headers })
                });
            self.dispatch_event(id, event);
        } else {
            self.dispatch_event(id, None);
        }
    }

    fn answer(&self, id: u64, answer: Result<Value>) {
        let state = self.state.lock().unwrap();
        let Some(cell) = state.calls.get(&id) else {
            return;
        };
        let mut call = cell.data.lock().unwrap();
        if call.phase != Phase::Active {
            return;
        }
        call.terminal = Some(answer);
        call.phase = Phase::Draining;
        cell.wake.notify_all();
    }
}

#[derive(Clone)]
pub struct HostClient {
    inner: Arc<Inner>,
}

impl HostClient {
    pub fn is_alive(&self) -> bool {
        self.inner.state.lock().unwrap().dead.is_none()
    }

    pub fn start_call(
        &self,
        method: &str,
        params: Value,
        stream: bool,
        timeout: Duration,
    ) -> Result<Call> {
        self.start_call_cancellable(method, params, stream, timeout, self.request_cancellation())
    }

    /// Create before entering a blocking worker, so cancellation also covers
    /// waiting for a stream slot or writer room, before a Call exists.
    pub fn request_cancellation(&self) -> Cancellation {
        Cancellation {
            signal: Arc::new(CancelSignal {
                inner: self.inner.clone(),
                cancelled: AtomicBool::new(false),
                claimed: AtomicBool::new(false),
                binding: Mutex::new(None),
            }),
        }
    }

    pub fn start_call_cancellable(
        &self,
        method: &str,
        mut params: Value,
        stream: bool,
        timeout: Duration,
        cancellation: Cancellation,
    ) -> Result<Call> {
        if !Arc::ptr_eq(&self.inner, &cancellation.signal.inner) {
            return Err(HostError::Protocol(
                "a cancellation handle belongs to another host".into(),
            ));
        }
        if cancellation.signal.claimed.swap(true, Ordering::AcqRel) {
            return Err(HostError::Protocol(
                "a cancellation handle may own only one call".into(),
            ));
        }
        if stream && method != "fetch" {
            return Err(HostError::Protocol(
                "only fetch uses the streaming host protocol".into(),
            ));
        }
        if matches!(method, "credit" | "abort") {
            return Err(HostError::Protocol(
                "use Call.credit/cancel for control messages".into(),
            ));
        }
        if stream {
            params
                .as_object_mut()
                .ok_or_else(|| HostError::Protocol("fetch params must be an object".into()))?
                .insert("window".into(), json!(STREAM_WINDOW));
        }
        if method == "init" {
            params
                .as_object_mut()
                .ok_or_else(|| HostError::Protocol("init params must be an object".into()))?
                .insert("lineMax".into(), json!(WIRE_LINE_MAX));
        }
        let deadline = Instant::now()
            .checked_add(timeout)
            .ok_or(HostError::Timeout)?;
        let stream_deadline = deadline.min(Instant::now() + STREAM_WAIT);
        let mut state = self.inner.state.lock().unwrap();
        loop {
            if cancellation.is_cancelled() {
                return Err(HostError::Cancelled);
            }
            if let Some(error) = &state.dead {
                return Err(error.clone());
            }
            if stream && state.streams >= STREAM_LIMIT {
                let remaining = stream_deadline.saturating_duration_since(Instant::now());
                if remaining.is_zero() {
                    return Err(HostError::TooManyCalls);
                }
                state = self.inner.wake.wait_timeout(state, remaining).unwrap().0;
                continue;
            }
            if state.calls.len() >= CALL_LIMIT {
                return Err(HostError::TooManyCalls);
            }
            if Instant::now() >= deadline {
                return Err(HostError::Timeout);
            }
            break;
        }
        state.next = state
            .next
            .checked_add(1)
            .filter(|id| *id <= 9_007_199_254_740_991)
            .ok_or_else(|| {
                HostError::Protocol("host RPC id space exhausted; restart the host".into())
            })?;
        let id = state.next;
        let cell = Arc::new(CallCell {
            data: Mutex::new(CallData {
                phase: Phase::Sending,
                stream,
                cancellable: method != "init",
                sent: false,
                headed: false,
                owed: 0,
                queue: VecDeque::new(),
                terminal: None,
                over: None,
            }),
            wake: Condvar::new(),
        });
        if stream {
            state.streams += 1;
        }
        state.calls.insert(id, cell.clone());
        drop(state);
        let call = Call {
            inner: self.inner.clone(),
            cell,
            id,
            finished: false,
            cancellation,
        };
        {
            let mut binding = call.cancellation.signal.binding.lock().unwrap();
            *binding = Some((id, Arc::downgrade(&call.cell)));
        }
        let encoded = serde_json::to_vec(&json!({"id":id,"method":method,"params":params}))
            .map_err(|e| HostError::Protocol(e.to_string()))?;
        let mut bytes = encoded;
        bytes.push(b'\n');
        let mut state = self.inner.state.lock().unwrap();
        loop {
            if call.cancellation.is_cancelled() {
                drop(state);
                self.inner.cancel(id, &call.cell, HostError::Cancelled);
                return Err(HostError::Cancelled);
            }
            if let Some(error) = &state.dead {
                return Err(error.clone());
            }
            {
                let data = call.cell.data.lock().unwrap();
                if data.phase != Phase::Sending {
                    return Err(data.over.clone().unwrap_or(HostError::Cancelled));
                }
            }
            // One oversized request is sent alone, rather than rejected by a
            // newly invented protocol limit. No lifecycle lock spans pipe I/O.
            let room = state.request_count < CALL_LIMIT
                && (state.request_bytes == 0
                    || state.request_bytes.saturating_add(bytes.len())
                        <= self.inner.options.queued_write_bytes);
            if room {
                call.cell.data.lock().unwrap().phase = Phase::Active;
                state.request_count += 1;
                state.request_bytes += bytes.len();
                state.outbound.push_back(Outbound::Request { id, bytes });
                self.inner.wake.notify_all();
                break;
            }
            let remaining = deadline.saturating_duration_since(Instant::now());
            if remaining.is_zero() {
                drop(state);
                self.inner.cancel(id, &call.cell, HostError::Timeout);
                return Err(HostError::Timeout);
            }
            state = self.inner.wake.wait_timeout(state, remaining).unwrap().0;
        }
        drop(state);
        Ok(call)
    }

    pub fn rpc(&self, method: &str, params: Value, timeout: Duration) -> Result<Value> {
        let deadline = Instant::now()
            .checked_add(timeout)
            .ok_or(HostError::Timeout)?;
        let mut call = self.start_call(method, params, false, timeout)?;
        match call.next(deadline.saturating_duration_since(Instant::now()))? {
            Event::Result(value) => Ok(value),
            _ => Err(HostError::Protocol("an RPC returned streaming data".into())),
        }
    }

    pub fn begin_fetch(&self, params: Value, timeout: Duration) -> Result<PendingFetch> {
        self.begin_fetch_cancellable(params, timeout, self.request_cancellation())
    }

    pub fn begin_fetch_cancellable(
        &self,
        params: Value,
        timeout: Duration,
        cancellation: Cancellation,
    ) -> Result<PendingFetch> {
        let deadline = Instant::now()
            .checked_add(timeout)
            .ok_or(HostError::Timeout)?;
        let call = self.start_call_cancellable("fetch", params, true, timeout, cancellation)?;
        Ok(PendingFetch {
            call,
            head_deadline: deadline,
            idle_timeout: self.inner.options.body_idle_timeout,
        })
    }

    pub fn fetch(&self, params: Value, timeout: Duration) -> Result<FetchResponse> {
        self.begin_fetch(params, timeout)?.wait_head()
    }

    /// Drain from a worker independent of request/RPC completion. Bounded
    /// backpressure preserves auth, signIn and usage events without dropping.
    pub fn next_notification(&self, timeout: Duration) -> Result<Value> {
        let deadline = Instant::now()
            .checked_add(timeout)
            .ok_or(HostError::Timeout)?;
        let mut state = self.inner.state.lock().unwrap();
        loop {
            if let Some(value) = state.notifications.pop_front() {
                self.inner.wake.notify_all();
                return Ok(value);
            }
            if let Some(error) = &state.dead {
                return Err(error.clone());
            }
            let remaining = deadline.saturating_duration_since(Instant::now());
            if remaining.is_zero() {
                return Err(HostError::Timeout);
            }
            state = self.inner.wake.wait_timeout(state, remaining).unwrap().0;
        }
    }
}

pub struct PendingFetch {
    call: Call,
    head_deadline: Instant,
    idle_timeout: Duration,
}
impl PendingFetch {
    pub fn cancellation(&self) -> Cancellation {
        self.call.cancellation()
    }
    pub fn cancel(&self) {
        self.call.cancel();
    }
    pub fn wait_head(mut self) -> Result<FetchResponse> {
        match self
            .call
            .next(self.head_deadline.saturating_duration_since(Instant::now()))?
        {
            Event::Head {
                status,
                mut headers,
            } => {
                // The host already decoded the response body, as Go Fetch does.
                headers.retain(|k, _| {
                    !k.eq_ignore_ascii_case("content-encoding")
                        && !k.eq_ignore_ascii_case("content-length")
                });
                Ok(FetchResponse {
                    status,
                    headers,
                    body: FetchBody {
                        call: self.call,
                        buffer: Vec::new(),
                        offset: 0,
                        done: false,
                        idle_timeout: self.idle_timeout,
                    },
                })
            }
            _ => Err(HostError::Protocol(
                "the plugin answered no response".into(),
            )),
        }
    }
}

pub struct Call {
    inner: Arc<Inner>,
    cell: Arc<CallCell>,
    id: u64,
    finished: bool,
    cancellation: Cancellation,
}
impl Call {
    pub fn id(&self) -> u64 {
        self.id
    }
    pub fn cancellation(&self) -> Cancellation {
        self.cancellation.clone()
    }
    pub fn cancel(&self) {
        self.cancellation.cancel();
    }
    pub fn next(&mut self, timeout: Duration) -> Result<Event> {
        let deadline = Instant::now()
            .checked_add(timeout)
            .ok_or(HostError::Timeout)?;
        let mut data = self.cell.data.lock().unwrap();
        loop {
            if let Some(error) = &data.over {
                self.finished = true;
                return Err(error.clone());
            }
            if let Some(event) = data.queue.pop_front() {
                return Ok(event);
            }
            if let Some(answer) = data.terminal.take() {
                drop(data);
                let mut state = self.inner.state.lock().unwrap();
                let mut data = self.cell.data.lock().unwrap();
                self.inner.release_locked(&mut state, self.id, &mut data);
                if let Err(error) = &answer {
                    data.over = Some(error.clone());
                }
                self.finished = true;
                return answer.map(Event::Result);
            }
            if self.finished {
                return Err(HostError::Closed("the call was already consumed".into()));
            }
            let remaining = deadline.saturating_duration_since(Instant::now());
            if remaining.is_zero() {
                drop(data);
                self.inner.cancel(self.id, &self.cell, HostError::Timeout);
                return Err(HostError::Timeout);
            }
            data = self.cell.wake.wait_timeout(data, remaining).unwrap().0;
        }
    }

    /// Charged bytes, not just payload: include FRAME_OVERHEAD once a frame
    /// has actually been consumed. FetchBody handles partial reads correctly.
    pub fn credit(&self, charged_bytes: usize) -> Result<()> {
        if charged_bytes == 0 {
            return Ok(());
        }
        let mut state = self.inner.state.lock().unwrap();
        let mut call = self.cell.data.lock().unwrap();
        if call.phase != Phase::Active {
            return Ok(());
        }
        if charged_bytes > call.owed {
            return Err(HostError::Protocol(
                "credit exceeds bytes received from the plugin".into(),
            ));
        }
        call.owed -= charged_bytes;
        self.inner
            .control_locked(&mut state, self.id, false, charged_bytes);
        Ok(())
    }
}
impl Drop for Call {
    fn drop(&mut self) {
        if !self.finished {
            self.cancel();
        }
    }
}

#[derive(Clone)]
pub struct Cancellation {
    signal: Arc<CancelSignal>,
}
struct CancelSignal {
    inner: Arc<Inner>,
    cancelled: AtomicBool,
    claimed: AtomicBool,
    binding: Mutex<Option<(u64, Weak<CallCell>)>>,
}
impl Cancellation {
    pub fn is_cancelled(&self) -> bool {
        self.signal.cancelled.load(Ordering::Acquire)
    }
    pub fn cancel(&self) {
        self.signal.cancelled.store(true, Ordering::Release);
        // Do not hold the binding lock while taking the lifecycle lock.
        let binding = self.signal.binding.lock().unwrap().clone();
        if let Some((id, cell)) = binding {
            if let Some(cell) = cell.upgrade() {
                self.signal.inner.cancel(id, &cell, HostError::Cancelled);
            }
        }
        // Admission waits may not have a registered call to wake yet.
        let _state = self.signal.inner.state.lock().unwrap();
        self.signal.inner.wake.notify_all();
    }
}

pub struct FetchResponse {
    pub status: u16,
    pub headers: BTreeMap<String, String>,
    pub body: FetchBody,
}
pub struct FetchBody {
    call: Call,
    buffer: Vec<u8>,
    offset: usize,
    done: bool,
    idle_timeout: Duration,
}
impl FetchBody {
    pub fn cancellation(&self) -> Cancellation {
        self.call.cancellation()
    }
    pub fn cancel(&self) {
        self.call.cancel();
    }
    pub fn close(&mut self) {
        self.call.cancel();
        self.buffer.clear();
        self.done = true;
    }
}
impl Read for FetchBody {
    fn read(&mut self, target: &mut [u8]) -> io::Result<usize> {
        if target.is_empty() {
            return Ok(0);
        }
        loop {
            if let Some(error) = &self.call.cell.data.lock().unwrap().over {
                return Err(io::Error::other(error.clone()));
            }
            if self.done {
                return Ok(0);
            }
            if self.offset < self.buffer.len() {
                let count = target.len().min(self.buffer.len() - self.offset);
                target[..count].copy_from_slice(&self.buffer[self.offset..self.offset + count]);
                self.offset += count;
                let overhead = if self.offset == self.buffer.len() {
                    FRAME_OVERHEAD
                } else {
                    0
                };
                self.call
                    .credit(count + overhead)
                    .map_err(io::Error::other)?;
                if overhead != 0 {
                    self.buffer.clear();
                    self.offset = 0;
                }
                return Ok(count);
            }
            match self
                .call
                .next(self.idle_timeout)
                .map_err(io::Error::other)?
            {
                Event::Chunk(bytes) => {
                    self.buffer = bytes;
                    self.offset = 0;
                }
                Event::Result(_) => {
                    self.done = true;
                    return Ok(0);
                }
                Event::Head { .. } => {
                    return Err(io::Error::other("the plugin sent a second response head"))
                }
            }
        }
    }
}

pub struct PluginHost {
    client: HostClient,
    child: Arc<Mutex<Child>>,
    workers: Vec<JoinHandle<()>>,
    closed: bool,
}

impl PluginHost {
    pub fn spawn(mut command: Command, options: HostOptions) -> Result<Self> {
        if options.notification_capacity == 0 || options.queued_write_bytes == 0 {
            return Err(HostError::Protocol(
                "host queue capacities must be positive".into(),
            ));
        }
        let mut child = command
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::inherit())
            .spawn()?;
        let input = child.stdin.take().expect("piped host stdin");
        let output = child.stdout.take().expect("piped host stdout");
        let inner = Arc::new(Inner {
            state: Mutex::new(State {
                next: 0,
                calls: HashMap::new(),
                streams: 0,
                outbound: VecDeque::new(),
                request_count: 0,
                request_bytes: 0,
                controls: HashMap::new(),
                notifications: VecDeque::new(),
                dead: None,
            }),
            wake: Condvar::new(),
            options,
        });
        let mut host = Self {
            client: HostClient {
                inner: inner.clone(),
            },
            child: Arc::new(Mutex::new(child)),
            workers: Vec::new(),
            closed: false,
        };
        let writer = inner.clone();
        host.workers.push(
            thread::Builder::new()
                .name("plugin-host-writer".into())
                .spawn(move || writer_loop(writer, input))?,
        );
        let reader = inner.clone();
        host.workers.push(
            thread::Builder::new()
                .name("plugin-host-reader".into())
                .spawn(move || {
                    let result = read_loop(&reader, output);
                    reader.fail(result.err().unwrap_or_else(|| {
                        HostError::Closed("the plugin host output closed".into())
                    }));
                })?,
        );
        let child = host.child.clone();
        host.workers.push(
            thread::Builder::new()
                .name("plugin-host-exit".into())
                .spawn(move || loop {
                    // Wait independently of stdout: a plugin child may inherit a pipe.
                    match child.lock().unwrap().try_wait() {
                        Ok(Some(status)) => {
                            inner.fail(HostError::Closed(format!(
                                "the plugin host exited: {status}"
                            )));
                            return;
                        }
                        Err(error) => {
                            inner.fail(error.into());
                            return;
                        }
                        Ok(None) => {}
                    }
                    if inner.state.lock().unwrap().dead.is_some() {
                        return;
                    }
                    thread::sleep(Duration::from_millis(50));
                })?,
        );
        Ok(host)
    }
    pub fn client(&self) -> HostClient {
        self.client.clone()
    }
    pub fn pid(&self) -> u32 {
        self.child.lock().unwrap().id()
    }
    pub fn close(&mut self) -> Result<ExitStatus> {
        self.client
            .inner
            .fail(HostError::Closed("the plugin host was stopped".into()));
        let deadline = Instant::now() + self.client.inner.options.shutdown_timeout;
        let status = loop {
            if let Some(status) = self.child.lock().unwrap().try_wait()? {
                break status;
            }
            if Instant::now() >= deadline {
                let mut child = self.child.lock().unwrap();
                child.kill()?;
                break child.wait()?;
            }
            thread::sleep(Duration::from_millis(10));
        };
        let join_deadline = Instant::now() + self.client.inner.options.shutdown_timeout;
        while self.workers.iter().any(|w| !w.is_finished()) && Instant::now() < join_deadline {
            thread::sleep(Duration::from_millis(10));
        }
        self.closed = true;
        let mut pending = Vec::new();
        let mut panicked = false;
        for worker in self.workers.drain(..) {
            if worker.is_finished() {
                panicked |= worker.join().is_err();
            } else {
                pending.push(worker);
            }
        }
        self.workers = pending;
        if !self.workers.is_empty() {
            return Err(HostError::Cleanup(
                "a host pipe is still held; process-tree cleanup is required".into(),
            ));
        }
        if panicked {
            return Err(HostError::Cleanup("a plugin host worker panicked".into()));
        }
        Ok(status)
    }
}
impl Drop for PluginHost {
    fn drop(&mut self) {
        if !self.closed {
            let _ = self.close();
        }
    }
}

fn writer_loop(inner: Arc<Inner>, mut input: impl Write) {
    loop {
        let (bytes, aborted) = {
            let mut state = inner.state.lock().unwrap();
            loop {
                if state.dead.is_some() {
                    return;
                }
                match state.outbound.pop_front() {
                    Some(Outbound::Request { id, bytes }) => {
                        state.request_count -= 1;
                        state.request_bytes -= bytes.len();
                        inner.wake.notify_all();
                        let Some(cell) = state.calls.get(&id) else {
                            continue;
                        };
                        let mut call = cell.data.lock().unwrap();
                        if call.phase != Phase::Active {
                            continue;
                        }
                        call.sent = true;
                        break (bytes, None);
                    }
                    Some(Outbound::Control(id)) => {
                        let Some(control) = state.controls.remove(&id) else {
                            continue;
                        };
                        let value = if control.abort {
                            json!({"method":"abort","params":{"id":id}})
                        } else {
                            json!({"method":"credit","params":{"id":id,"n":control.credit}})
                        };
                        let mut bytes = serde_json::to_vec(&value).expect("serializable control");
                        bytes.push(b'\n');
                        break (bytes, control.abort.then_some(id));
                    }
                    None => {
                        state = inner.wake.wait(state).unwrap();
                    }
                }
            }
        };
        if let Err(error) = input.write_all(&bytes) {
            inner.fail(error.into());
            return;
        }
        if let Some(id) = aborted {
            let mut state = inner.state.lock().unwrap();
            if let Some(cell) = state.calls.get(&id).cloned() {
                let mut call = cell.data.lock().unwrap();
                if call.phase == Phase::Aborting {
                    inner.release_locked(&mut state, id, &mut call);
                }
            }
        }
    }
}

fn chunk_frame(line: &[u8]) -> Option<(u64, &[u8])> {
    let rest = line.strip_prefix(b"{\"id\":")?;
    let comma = rest.iter().position(|&c| c == b',')?;
    if comma == 0 || comma > 18 || !rest[..comma].iter().all(u8::is_ascii_digit) {
        return None;
    }
    let id = std::str::from_utf8(&rest[..comma]).ok()?.parse().ok()?;
    let data = rest[comma..]
        .strip_prefix(b",\"event\":\"chunk\",\"data\":\"")?
        .strip_suffix(b"\"}")?;
    if data.contains(&b'"') || data.contains(&b'\\') {
        return None;
    }
    Some((id, data))
}

fn read_loop(inner: &Inner, output: impl Read) -> Result<()> {
    let mut reader = BufReader::with_capacity(128 << 10, output);
    let mut line = Vec::with_capacity(128 << 10);
    loop {
        line.clear();
        let read = (&mut reader)
            .take((WIRE_LINE_MAX + 1) as u64)
            .read_until(b'\n', &mut line)?;
        if line.len() > WIRE_LINE_MAX {
            return Err(HostError::Protocol(
                "the plugin host sent a line longer than the host reads".into(),
            ));
        }
        if read == 0 {
            return Ok(());
        }
        let raw = line.strip_suffix(b"\n").unwrap_or(&line);
        let raw = raw.strip_suffix(b"\r").unwrap_or(raw);
        if let Some((id, encoded)) = chunk_frame(raw) {
            inner.dispatch_chunk(id, encoded);
        } else if let Ok(message) = serde_json::from_slice(raw) {
            inner.dispatch(message);
        }
        // Do not retain a previous large RPC's allocation for every chunk.
        if line.capacity() > 256 << 10 {
            line = Vec::with_capacity(128 << 10);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use std::net::TcpListener;
    use std::path::PathBuf;
    use std::sync::atomic::{AtomicU64, Ordering};
    use std::sync::mpsc;

    fn isolated(options: HostOptions) -> HostClient {
        HostClient {
            inner: Arc::new(Inner {
                state: Mutex::new(State {
                    next: 0,
                    calls: HashMap::new(),
                    streams: 0,
                    outbound: VecDeque::new(),
                    request_count: 0,
                    request_bytes: 0,
                    controls: HashMap::new(),
                    notifications: VecDeque::new(),
                    dead: None,
                }),
                wake: Condvar::new(),
                options,
            }),
        }
    }
    fn pending(client: &HostClient, stream: bool) -> Call {
        let call = client
            .start_call(
                if stream { "fetch" } else { "providers" },
                json!({}),
                stream,
                Duration::from_secs(2),
            )
            .unwrap();
        // This test peer has already read the request from its fake pipe.
        let mut state = client.inner.state.lock().unwrap();
        let index = state
            .outbound
            .iter()
            .position(|entry| entry.id() == call.id())
            .unwrap();
        if let Some(Outbound::Request { bytes, .. }) = state.outbound.remove(index) {
            state.request_bytes -= bytes.len();
            state.request_count -= 1;
        }
        call.cell.data.lock().unwrap().sent = true;
        drop(state);
        call
    }

    #[test]
    fn slow_stream_does_not_block_unrelated_rpc_and_base64_is_not_retained() {
        let client = isolated(HostOptions::default());
        let slow = pending(&client, true);
        let mut rpc = pending(&client, false);
        client.inner.dispatch(
            json!({"id":slow.id(),"event":"head","status":200,"headers":{"x-test":"kept"}}),
        );
        for _ in 0..7 {
            client
                .inner
                .dispatch_chunk(slow.id(), STANDARD.encode(vec![77; FRAME_MAX]).as_bytes());
        }
        client
            .inner
            .answer(rpc.id(), Ok(json!({"arbitrary":"通用字段"})));
        assert!(
            matches!(rpc.next(Duration::from_secs(1)).unwrap(), Event::Result(v) if v["arbitrary"] == "通用字段")
        );
        let data = slow.cell.data.lock().unwrap();
        assert_eq!(data.owed, 7 * (FRAME_MAX + FRAME_OVERHEAD));
        assert!(matches!(data.queue.back(), Some(Event::Chunk(bytes)) if bytes.len() == FRAME_MAX));
    }

    #[test]
    fn overrun_aborts_only_that_call_and_retains_its_slot_until_written() {
        let client = isolated(HostOptions::default());
        let bad = pending(&client, true);
        let mut other = pending(&client, false);
        for _ in 0..8 {
            client
                .inner
                .dispatch_chunk(bad.id(), STANDARD.encode(vec![42; FRAME_MAX]).as_bytes());
        }
        let state = client.inner.state.lock().unwrap();
        assert!(state.calls.contains_key(&bad.id()));
        assert!(state.controls[&bad.id()].abort);
        assert_eq!(
            bad.cell.data.lock().unwrap().phase as u8,
            Phase::Aborting as u8
        );
        assert!(bad.cell.data.lock().unwrap().queue.is_empty());
        drop(state);
        client.inner.answer(other.id(), Ok(Value::Null));
        assert!(matches!(
            other.next(Duration::from_secs(1)).unwrap(),
            Event::Result(Value::Null)
        ));
    }

    #[test]
    fn duplicate_or_oversized_head_is_not_a_free_unbounded_event() {
        for headers in [json!({}), json!({"large":"x".repeat(HEAD_BYTES_MAX)})] {
            let client = isolated(HostOptions::default());
            let call = pending(&client, true);
            client
                .inner
                .dispatch(json!({"id":call.id(),"event":"head","status":200,"headers":headers}));
            client
                .inner
                .dispatch(json!({"id":call.id(),"event":"head","status":200,"headers":{}}));
            assert!(call.cell.data.lock().unwrap().over.is_some());
        }
    }

    #[test]
    fn a_completed_reply_survives_host_failure_and_drains_before_its_result() {
        let client = isolated(HostOptions::default());
        let mut call = pending(&client, true);
        client.inner.dispatch_chunk(call.id(), b"YWJj");
        client.inner.answer(call.id(), Ok(Value::Null));
        client.inner.fail(HostError::Closed("test exit".into()));
        assert!(
            matches!(call.next(Duration::from_secs(1)).unwrap(), Event::Chunk(v) if v == b"abc")
        );
        assert!(matches!(
            call.next(Duration::from_secs(1)).unwrap(),
            Event::Result(Value::Null)
        ));
        assert!(client.inner.state.lock().unwrap().calls.is_empty());
    }

    #[test]
    fn terminal_stream_error_drains_prior_bytes_and_remains_the_read_error() {
        let client = isolated(HostOptions::default());
        let mut call = pending(&client, true);
        client.inner.dispatch_chunk(call.id(), b"YWJj");
        client.inner.answer(
            call.id(),
            Err(HostError::Rpc("vendor stream failed".into())),
        );
        assert!(
            matches!(call.next(Duration::from_secs(1)).unwrap(), Event::Chunk(v) if v == b"abc")
        );
        for _ in 0..2 {
            assert!(
                matches!(call.next(Duration::from_secs(1)), Err(HostError::Rpc(s)) if s == "vendor stream failed")
            );
        }
        assert!(client.inner.state.lock().unwrap().calls.is_empty());
    }

    #[test]
    fn cancellation_wakes_a_body_without_waiting_for_the_host_writer() {
        let client = isolated(HostOptions::default());
        let call = pending(&client, true);
        let id = call.id();
        let cancel = call.cancellation();
        let mut body = FetchBody {
            call,
            buffer: Vec::new(),
            offset: 0,
            done: false,
            idle_timeout: BODY_IDLE_WAIT,
        };
        let (send, receive) = mpsc::channel();
        let worker = thread::spawn(move || {
            send.send(body.read(&mut [0; 1]).unwrap_err().to_string())
                .unwrap();
        });
        cancel.cancel();
        assert!(receive
            .recv_timeout(Duration::from_secs(2))
            .unwrap()
            .contains("cancelled"));
        worker.join().unwrap();
        assert!(client.inner.state.lock().unwrap().controls[&id].abort);
    }

    #[test]
    fn partial_body_reads_return_payload_and_frame_credit_exactly_once() {
        let client = isolated(HostOptions::default());
        let call = pending(&client, true);
        client.inner.dispatch_chunk(call.id(), b"YWJj");
        let id = call.id();
        let mut body = FetchBody {
            call,
            buffer: Vec::new(),
            offset: 0,
            done: false,
            idle_timeout: BODY_IDLE_WAIT,
        };
        assert_eq!(body.read(&mut [0; 1]).unwrap(), 1);
        assert_eq!(client.inner.state.lock().unwrap().controls[&id].credit, 1);
        assert_eq!(body.read(&mut [0; 8]).unwrap(), 2);
        assert_eq!(
            client.inner.state.lock().unwrap().controls[&id].credit,
            3 + FRAME_OVERHEAD
        );
        assert_eq!(body.call.cell.data.lock().unwrap().owed, 0);
        assert!(body.call.credit(1).is_err());
    }

    #[test]
    fn notifications_are_lossless_and_backpressure_instead_of_being_dropped() {
        let mut options = HostOptions::default();
        options.notification_capacity = 1;
        let client = isolated(options);
        client
            .inner
            .dispatch(json!({"event":"auth","provider":"任意提供商","account":"arbitrary#slot"}));
        let other = client.clone();
        let worker = thread::spawn(move || {
            other
                .inner
                .dispatch(json!({"event":"usage","usage":{"custom":true}}))
        });
        let first = client.next_notification(Duration::from_secs(1)).unwrap();
        assert_eq!(first["provider"], "任意提供商");
        let second = client.next_notification(Duration::from_secs(1)).unwrap();
        assert_eq!(second["usage"]["custom"], true);
        worker.join().unwrap();
    }

    #[test]
    fn crash_wakes_rpc_and_notification_waiters() {
        let client = isolated(HostOptions::default());
        let mut call = pending(&client, false);
        client.inner.fail(HostError::Closed("actual crash".into()));
        assert!(
            matches!(call.next(Duration::from_secs(1)), Err(HostError::Closed(s)) if s == "actual crash")
        );
        assert!(client.next_notification(Duration::from_secs(1)).is_err());
        assert!(client.inner.state.lock().unwrap().calls.is_empty());
    }

    #[test]
    fn real_source_call_limits_preserve_the_rpc_reserve() {
        let client = isolated(HostOptions::default());
        let streams: Vec<_> = (0..STREAM_LIMIT).map(|_| pending(&client, true)).collect();
        assert!(matches!(
            client.start_call("fetch", json!({}), true, Duration::ZERO),
            Err(HostError::TooManyCalls)
        ));
        let rpcs: Vec<_> = (0..RPC_RESERVE).map(|_| pending(&client, false)).collect();
        assert_eq!(client.inner.state.lock().unwrap().calls.len(), CALL_LIMIT);
        assert!(matches!(
            client.start_call("providers", json!({}), false, Duration::from_secs(1)),
            Err(HostError::TooManyCalls)
        ));
        client.inner.fail(HostError::Closed("test complete".into()));
        drop((streams, rpcs));
    }

    #[test]
    fn cancellation_stops_stream_admission_without_sending_a_late_request() {
        let client = isolated(HostOptions::default());
        let streams: Vec<_> = (0..STREAM_LIMIT).map(|_| pending(&client, true)).collect();
        let cancel = client.request_cancellation();
        let waiting = cancel.clone();
        let other = client.clone();
        let (send, receive) = mpsc::channel();
        let worker = thread::spawn(move || {
            let result = other.begin_fetch_cancellable(json!({}), STREAM_WAIT, waiting);
            send.send(matches!(result, Err(HostError::Cancelled)))
                .unwrap();
        });
        let until = Instant::now() + Duration::from_secs(2);
        while !cancel.signal.claimed.load(Ordering::Acquire) && Instant::now() < until {
            thread::yield_now();
        }
        assert!(cancel.signal.claimed.load(Ordering::Acquire));
        cancel.cancel();
        assert!(receive.recv_timeout(Duration::from_secs(2)).unwrap());
        worker.join().unwrap();
        let state = client.inner.state.lock().unwrap();
        assert_eq!(state.calls.len(), STREAM_LIMIT);
        assert!(state.outbound.is_empty());
        drop(state);
        client.inner.fail(HostError::Closed("test complete".into()));
        drop(streams);
    }

    #[test]
    fn cancellation_stops_writer_room_wait_and_removes_unsent_requests() {
        let mut options = HostOptions::default();
        options.queued_write_bytes = 1;
        let client = isolated(options);
        let first = client
            .start_call("providers", json!({}), false, Duration::from_secs(2))
            .unwrap();
        let cancel = client.request_cancellation();
        let waiting = cancel.clone();
        let other = client.clone();
        let (send, receive) = mpsc::channel();
        let worker = thread::spawn(move || {
            let result = other.begin_fetch_cancellable(json!({}), STREAM_WAIT, waiting);
            send.send(matches!(result, Err(HostError::Cancelled)))
                .unwrap();
        });
        let until = Instant::now() + Duration::from_secs(2);
        while client.inner.state.lock().unwrap().calls.len() != 2 && Instant::now() < until {
            thread::yield_now();
        }
        assert_eq!(client.inner.state.lock().unwrap().calls.len(), 2);
        cancel.cancel();
        assert!(receive.recv_timeout(Duration::from_secs(2)).unwrap());
        worker.join().unwrap();
        assert_eq!(client.inner.state.lock().unwrap().calls.len(), 1);
        first.cancel();
        let state = client.inner.state.lock().unwrap();
        assert!(state.outbound.is_empty());
        assert!(state.controls.is_empty());
        assert_eq!(state.request_bytes, 0);
        assert!(state.calls.is_empty());
    }

    static NEXT_TEMP: AtomicU64 = AtomicU64::new(1);
    struct Temporary(PathBuf);
    impl Temporary {
        fn new() -> Self {
            let p = std::env::temp_dir().join(format!(
                "magpie-rust-host-{}-{}",
                std::process::id(),
                NEXT_TEMP.fetch_add(1, Ordering::Relaxed)
            ));
            fs::create_dir(&p).unwrap();
            Self(p)
        }
    }
    impl Drop for Temporary {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    /// Explicit integration gate; no fallback, registry fetch or live HOME.
    /// Run with MAGPIE_TEST_BUN and MAGPIE_TEST_ROOT pointing at real inputs.
    #[test]
    #[ignore = "requires the pinned real Bun binary and unchanged upstream host/modules"]
    fn actual_bun_host_real_plugins_rpc_credit_cancel_and_auth_notice() {
        let bun = std::env::var_os("MAGPIE_TEST_BUN").expect("set MAGPIE_TEST_BUN");
        let root =
            PathBuf::from(std::env::var_os("MAGPIE_TEST_ROOT").expect("set MAGPIE_TEST_ROOT"));
        let home = Temporary::new();
        let auth = home.0.join("plugin-auth.json");
        fs::write(&auth, serde_json::to_vec(&json!({
            "fakeco":{"type":"api","key":"few"},
            "renewco":{"type":"oauth","access":"synthetic-access","refresh":"r-ok-stable","expires":4102444800000_i64}
        })).unwrap()).unwrap();
        let catalog = home.0.join("catalog.json");
        fs::write(&catalog, b"{}").unwrap();
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let origin = format!("http://{}", listener.local_addr().unwrap());
        let (records, received) = mpsc::channel();
        let vendor = thread::spawn(move || {
            let mut workers = Vec::new();
            for _ in 0..4 {
                let (mut socket, _) = listener.accept().unwrap();
                socket
                    .set_read_timeout(Some(Duration::from_secs(5)))
                    .unwrap();
                socket
                    .set_write_timeout(Some(Duration::from_secs(5)))
                    .unwrap();
                let records = records.clone();
                workers.push(thread::spawn(move || {
                    let mut input = BufReader::new(socket.try_clone().unwrap());
                    let mut headers = String::new();
                    loop {
                        let mut line = String::new(); input.read_line(&mut line).unwrap();
                        if line == "\r\n" { break; } headers.push_str(&line);
                    }
                    let size = headers.lines().find_map(|l| l.to_ascii_lowercase().strip_prefix("content-length: ").map(|n| n.parse::<usize>().unwrap())).unwrap();
                    let mut body = vec![0;size]; input.read_exact(&mut body).unwrap();
                    let before_head = body == b"cancel before head";
                    records.send((headers,body)).unwrap();
                    if before_head {
                        let closed = socket.read(&mut [0;1]);
                        assert!(matches!(closed, Ok(0)) || matches!(closed,
                            Err(ref e) if matches!(e.kind(), io::ErrorKind::ConnectionReset | io::ErrorKind::ConnectionAborted)));
                        return;
                    }
                    let _ = socket.write_all(b"HTTP/1.1 200 OK\r\nContent-Type: application/octet-stream\r\nX-Preserved-Header: full-value\r\nContent-Length: 2097152\r\nConnection: close\r\n\r\n");
                    for _ in 0..32 { if socket.write_all(&[91;65536]).is_err() { break; } }
                }));
            }
            for w in workers {
                w.join().unwrap();
            }
        });
        let mut command = Command::new(bun);
        command
            .arg(root.join("internal/plugin/host.js"))
            .env_clear()
            .env("HOME", &home.0)
            .env("XDG_CONFIG_HOME", &home.0)
            .env("XDG_DATA_HOME", &home.0)
            .env("FAKE_BASE", format!("{origin}/v1"))
            .env("RENEW_LOG", home.0.join("renewals.log"));
        let mut host = PluginHost::spawn(command, HostOptions::default()).unwrap();
        let client = host.client();
        let initialized = client.rpc("init", json!({
            "authPath":auth,"directory":home.0,"modelsDevPath":catalog,"config":{},"prefer":{},"options":{},
            "plugins":[
                {"spec":"upstream-original-fake","target":root.join("internal/plugin/testdata/fake/index.js")},
                {"spec":"upstream-original-renew","target":root.join("internal/plugin/testdata/renew/index.js")}
            ]
        }),Duration::from_secs(30)).unwrap();
        assert_eq!(initialized["plugins"].as_array().unwrap().len(), 2);
        assert!(initialized["plugins"]
            .as_array()
            .unwrap()
            .iter()
            .all(|p| p.get("error").is_none()));
        let providers = client
            .rpc("providers", json!({}), Duration::from_secs(10))
            .unwrap();
        assert!(
            providers.to_string().contains("fakeco") && providers.to_string().contains("renewco")
        );
        for (provider, model, credential) in [
            ("fakeco", "fake-1", "few"),
            ("renewco", "renew-1", "synthetic-access"),
        ] {
            let payload = b"arbitrary complete binary request\0\xff";
            let mut response = client.fetch(json!({"provider":provider,"account":provider,"model":model,
                "npm":"@ai-sdk/openai-compatible","url":format!("{origin}/v1/chat/completions"),
                "method":"POST","headers":{"content-type":"application/octet-stream"},"body":STANDARD.encode(payload)}),Duration::from_secs(10)).unwrap();
            assert_eq!(response.status, 200);
            assert_eq!(response.headers["x-preserved-header"], "full-value");
            assert!(!response.headers.contains_key("content-length"));
            let mut count = 0;
            let mut buffer = [0; 8192];
            loop {
                let n = response.body.read(&mut buffer).unwrap();
                if n == 0 {
                    break;
                }
                assert!(buffer[..n].iter().all(|&b| b == 91));
                count += n;
            }
            assert_eq!(count, 2097152);
            let (headers, body) = received.recv_timeout(Duration::from_secs(5)).unwrap();
            assert!(headers
                .to_ascii_lowercase()
                .contains(&format!("authorization: bearer {credential}")));
            assert_eq!(body, payload);
        }
        let mut response = client
            .fetch(
                json!({"provider":"renewco","account":"renewco","model":"renew-1",
            "npm":"@ai-sdk/openai-compatible","url":format!("{origin}/v1/chat/completions"),
            "method":"POST","body":STANDARD.encode(b"cancel me")}),
                Duration::from_secs(10),
            )
            .unwrap();
        let cancel = response.body.cancellation();
        cancel.cancel();
        assert!(response.body.read(&mut [0; 1]).is_err());
        received.recv_timeout(Duration::from_secs(5)).unwrap();
        let cancellation = client.request_cancellation();
        let pending = client
            .begin_fetch_cancellable(
                json!({"provider":"renewco","account":"renewco","model":"renew-1",
            "npm":"@ai-sdk/openai-compatible","url":format!("{origin}/v1/chat/completions"),
            "method":"POST","body":STANDARD.encode(b"cancel before head")}),
                Duration::from_secs(10),
                cancellation.clone(),
            )
            .unwrap();
        let (_, body) = received.recv_timeout(Duration::from_secs(5)).unwrap();
        assert_eq!(body, b"cancel before head");
        let (send, receive) = mpsc::channel();
        let waiter = thread::spawn(move || {
            send.send(matches!(pending.wait_head(), Err(HostError::Cancelled)))
                .unwrap()
        });
        cancellation.cancel();
        assert!(receive.recv_timeout(Duration::from_secs(2)).unwrap());
        waiter.join().unwrap();
        assert_eq!(
            client
                .rpc(
                    "setProviderOptions",
                    json!({"options":{"任意":{"nested":true}}}),
                    Duration::from_secs(5)
                )
                .unwrap(),
            Value::Null
        );
        let imported = client.rpc("import",json!({"provider":"renewco","key":"renewco#third-slot",
            "auth":{"type":"oauth","access":"synthetic-third","refresh":"r-third","expires":4102444800000_i64,"custom":{"保留":true}}}),Duration::from_secs(5)).unwrap();
        assert_eq!(imported["account"], "renewco#third-slot");
        loop {
            let notice = client.next_notification(Duration::from_secs(5)).unwrap();
            if notice["event"] == "auth" && notice["account"] == "renewco#third-slot" {
                break;
            }
        }
        let saved: Value = serde_json::from_slice(&fs::read(&auth).unwrap()).unwrap();
        assert_eq!(saved["renewco#third-slot"]["custom"]["保留"], true);
        assert!(matches!(
            client.rpc("not-a-real-method", Value::Null, Duration::from_secs(5)),
            Err(HostError::Rpc(_))
        ));
        host.close().unwrap();
        assert!(!client.is_alive());
        vendor.join().unwrap();
    }
}
