//! Native services required by the fixture gateway's transport.
use crate::STOP;
#[cfg(windows)]
use crate::invalid;
use std::io::{self, Read};
use std::net::{TcpListener, TcpStream};
use std::path::Path;
use std::sync::atomic::Ordering::Relaxed;
use std::thread;

pub fn fixture_path(path: &Path) -> io::Result<bool> {
    if !path.is_absolute() {
        return Ok(false);
    }
    let canonical = path.canonicalize()?;
    #[cfg(windows)]
    {
        let actual = canonical.to_str().ok_or_else(|| invalid("fixture path encoding"))?;
        let shown = path.to_str().ok_or_else(|| invalid("fixture path encoding"))?;
        let actual = actual.strip_prefix(r"\\?\").unwrap_or(actual);
        let shown = shown.strip_prefix(r"\\?\").unwrap_or(shown);
        Ok(actual.eq_ignore_ascii_case(&shown.replace('/', "\\")))
    }
    #[cfg(unix)]
    Ok(canonical == path)
}

pub fn accept_blocking(listener: &TcpListener) -> io::Result<TcpStream> {
    let (stream, _) = listener.accept()?;
    // On Darwin and Windows the stream can inherit the listener's nonblocking mode.
    stream.set_nonblocking(false)?;
    Ok(stream)
}

pub fn start_shutdown() -> io::Result<()> {
    let pipe = std::env::var("MAGPIE_LITE_RUST_PARENT_PIPE").as_deref() == Ok("1");
    #[cfg(unix)]
    native::install_signals();
    #[cfg(windows)]
    if !pipe {
        return Err(invalid("Windows fixture requires its isolated parent pipe"));
    }
    if pipe {
        thread::Builder::new().name("fixture-parent-pipe".into()).spawn(|| {
            let mut byte = [0];
            let _ = io::stdin().read(&mut byte);
            STOP.store(true, Relaxed);
        })?;
    }
    Ok(())
}

pub fn peer_closed(stream: &TcpStream) -> bool {
    match native::wait_for_peer(stream) {
        Ok(false) => false,
        Ok(true) => {
            // This worker is the only reader after consuming the request body.
            // Poll readiness does not change the socket mode used by the writer.
            let mut byte = [0];
            closed(stream.peek(&mut byte))
        }
        Err(error) => closed(Err(error)),
    }
}

fn closed(result: io::Result<usize>) -> bool {
    match result {
        Ok(n) => n == 0,
        Err(error) => !matches!(error.kind(), io::ErrorKind::WouldBlock
            | io::ErrorKind::Interrupted | io::ErrorKind::TimedOut),
    }
}

pub use native::fill_random;

#[cfg(unix)]
mod native {
    use super::*;
    use std::ffi::{c_int, c_short};
    use std::fs::File;
    use std::os::fd::AsRawFd;

    #[cfg(target_os = "macos")]
    type FdCount = u32;
    #[cfg(target_os = "linux")]
    type FdCount = std::ffi::c_ulong;

    #[repr(C)]
    struct PollFd { fd: c_int, events: c_short, revents: c_short }

    type Handler = extern "C" fn(c_int);
    unsafe extern "C" {
        fn poll(fds: *mut PollFd, nfds: FdCount, timeout_ms: c_int) -> c_int;
        fn signal(number: c_int, handler: Handler) -> usize;
    }

    extern "C" fn stop(_: c_int) { STOP.store(true, Relaxed); }

    pub fn install_signals() {
        unsafe { signal(2, stop); signal(15, stop); }
    }

    pub fn wait_for_peer(stream: &TcpStream) -> io::Result<bool> {
        let mut fd = PollFd { fd: stream.as_raw_fd(), events: 0x0001, revents: 0 }; // POLLIN
        let result = unsafe { poll(&mut fd, 1, 0) };
        if result < 0 { Err(io::Error::last_os_error()) } else { Ok(result > 0) }
    }

    pub fn fill_random(bytes: &mut [u8]) -> io::Result<()> {
        File::open("/dev/urandom")?.read_exact(bytes)
    }
}

#[cfg(windows)]
mod native {
    use super::*;
    use std::ffi::{c_int, c_short, c_void};
    use std::os::windows::io::AsRawSocket;
    use std::ptr;

    #[repr(C)]
    struct WsaPollFd { fd: usize, events: c_short, revents: c_short }

    #[link(name = "ws2_32")]
    unsafe extern "system" {
        fn WSAPoll(fds: *mut WsaPollFd, nfds: u32, timeout_ms: c_int) -> c_int;
        fn WSAGetLastError() -> c_int;
    }

    #[link(name = "bcrypt")]
    unsafe extern "system" {
        fn BCryptGenRandom(algorithm: *mut c_void, data: *mut u8, len: u32, flags: u32) -> i32;
    }

    pub fn wait_for_peer(stream: &TcpStream) -> io::Result<bool> {
        let mut fd = WsaPollFd { fd: stream.as_raw_socket() as usize, events: 0x0100, revents: 0 }; // POLLRDNORM
        let result = unsafe { WSAPoll(&mut fd, 1, 0) };
        if result < 0 {
            Err(io::Error::from_raw_os_error(unsafe { WSAGetLastError() }))
        } else {
            Ok(result > 0)
        }
    }

    pub fn fill_random(bytes: &mut [u8]) -> io::Result<()> {
        let len = u32::try_from(bytes.len()).map_err(|_| invalid("oversized random request"))?;
        const BCRYPT_USE_SYSTEM_PREFERRED_RNG: u32 = 2;
        let status = unsafe {
            BCryptGenRandom(ptr::null_mut(), bytes.as_mut_ptr(), len, BCRYPT_USE_SYSTEM_PREFERRED_RNG)
        };
        if status == 0 { Ok(()) } else {
            Err(io::Error::other(format!("BCryptGenRandom failed with {status:#x}")))
        }
    }
}
