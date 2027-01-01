//! Blocking named pipes with the parts of the Unix stream interface Docket uses: timeouts, cloning and shutdown.
use crate::win::{check, same_user, wide, Owned, OwnerOnlySecurity};
use std::io::{self, Read, Write};
use std::net::Shutdown;
use std::path::Path;
use std::ptr::{null, null_mut};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Arc;
use std::time::Duration;
use windows_sys::Win32::Foundation::{
    ERROR_BROKEN_PIPE, ERROR_IO_PENDING, ERROR_NO_DATA, ERROR_PIPE_BUSY, ERROR_PIPE_CONNECTED,
    ERROR_PIPE_NOT_CONNECTED, GENERIC_READ, GENERIC_WRITE, INVALID_HANDLE_VALUE, WAIT_OBJECT_0,
};
use windows_sys::Win32::Storage::FileSystem::{
    CreateFileW, ReadFile, WriteFile, FILE_FLAG_FIRST_PIPE_INSTANCE, FILE_FLAG_OVERLAPPED,
    OPEN_EXISTING, PIPE_ACCESS_DUPLEX, SECURITY_IDENTIFICATION, SECURITY_SQOS_PRESENT,
};
use windows_sys::Win32::System::Pipes::{
    ConnectNamedPipe, CreateNamedPipeW, GetNamedPipeClientProcessId, GetNamedPipeServerProcessId,
    WaitNamedPipeW, PIPE_REJECT_REMOTE_CLIENTS, PIPE_TYPE_BYTE, PIPE_UNLIMITED_INSTANCES,
};
use windows_sys::Win32::System::Threading::{
    CreateEventW, SetEvent, WaitForMultipleObjects, INFINITE,
};
use windows_sys::Win32::System::IO::{CancelIoEx, GetOverlappedResult, OVERLAPPED};

/// The pipe a socket path stands for. A path that already is a pipe name is used as it is.
pub fn pipe_name(path: &Path) -> String {
    let text = path.to_string_lossy();
    if text.starts_with(r"\\.\pipe\") {
        return text.into_owned();
    }
    // FNV-1a over the path as Windows compares it (case and slash direction do not matter).
    let hash = text
        .replace('/', r"\")
        .to_lowercase()
        .bytes()
        .fold(0xcbf2_9ce4_8422_2325u64, |h, b| {
            (h ^ u64::from(b)).wrapping_mul(0x0100_0000_01b3)
        });
    format!(r"\\.\pipe\docket-{hash:016x}")
}

fn event() -> io::Result<Owned> {
    // SAFETY: an unnamed manual-reset event.
    let handle = unsafe { CreateEventW(null(), 1, 0, null()) };
    if handle.is_null() {
        return Err(io::Error::last_os_error());
    }
    Ok(Owned(handle))
}

struct Shared {
    pipe: Owned,
    /// Set by `shutdown`; every pending and later operation then ends.
    closed: Owned,
    is_closed: AtomicBool,
    read_timeout: AtomicU64,
    write_timeout: AtomicU64,
}

impl Shared {
    /// Run one overlapped operation to its end, a timeout or a shutdown. `Ok(None)` means shut down.
    fn run(
        &self,
        timeout: u64,
        start: impl FnOnce(*mut OVERLAPPED) -> i32,
    ) -> io::Result<Option<u32>> {
        if self.is_closed.load(Ordering::SeqCst) {
            return Ok(None);
        }
        let done = event()?;
        // SAFETY: a zeroed OVERLAPPED is valid; it outlives the operation because every path below waits for it.
        let mut overlapped: OVERLAPPED = unsafe { std::mem::zeroed() };
        overlapped.hEvent = done.0;
        let mut count = 0;
        if start(&mut overlapped) == 0 {
            let error = io::Error::last_os_error();
            let code = error.raw_os_error().unwrap_or(0) as u32;
            if code == ERROR_PIPE_CONNECTED {
                return Ok(Some(0));
            }
            if code != ERROR_IO_PENDING {
                return Err(error);
            }
            let events = [done.0, self.closed.0];
            let wait = if timeout == 0 {
                INFINITE
            } else {
                timeout.min(u64::from(INFINITE - 1)) as u32
            };
            // SAFETY: two live event handles.
            let signalled = unsafe { WaitForMultipleObjects(2, events.as_ptr(), 0, wait) };
            if signalled != WAIT_OBJECT_0 {
                // SAFETY: cancels this operation only and waits until the kernel has let go of the buffer.
                unsafe {
                    CancelIoEx(self.pipe.0, &overlapped);
                    let finished = GetOverlappedResult(self.pipe.0, &overlapped, &mut count, 1);
                    if finished != 0 && count > 0 {
                        return Ok(Some(count));
                    }
                }
                if self.is_closed.load(Ordering::SeqCst) {
                    return Ok(None);
                }
                return Err(io::ErrorKind::TimedOut.into());
            }
        }
        // SAFETY: the operation has completed or completed synchronously.
        check(unsafe { GetOverlappedResult(self.pipe.0, &overlapped, &mut count, 1) })?;
        Ok(Some(count))
    }
}

pub struct Stream {
    shared: Arc<Shared>,
}

impl Stream {
    fn wrap(pipe: Owned) -> io::Result<Self> {
        Ok(Self {
            shared: Arc::new(Shared {
                pipe,
                closed: event()?,
                is_closed: AtomicBool::new(false),
                read_timeout: AtomicU64::new(0),
                write_timeout: AtomicU64::new(0),
            }),
        })
    }

    /// Connect to the pipe of `path`, refusing one served by another user.
    pub fn connect(path: impl AsRef<Path>) -> io::Result<Self> {
        Self::connect_named(Path::new(&pipe_name(path.as_ref())))
    }

    /// The process that created this end's pipe.
    pub(crate) fn server_pid(&self) -> io::Result<u32> {
        let mut pid = 0;
        // SAFETY: a connected pipe handle and a local out-value.
        check(unsafe { GetNamedPipeServerProcessId(self.shared.pipe.0, &mut pid) })?;
        Ok(pid)
    }

    pub(crate) fn connect_named(name: &Path) -> io::Result<Self> {
        let wide_name = wide(name);
        for _ in 0..50 {
            // SAFETY: a terminated name; the server may identify but not impersonate this process.
            let handle = unsafe {
                CreateFileW(
                    wide_name.as_ptr(),
                    GENERIC_READ | GENERIC_WRITE,
                    0,
                    null(),
                    OPEN_EXISTING,
                    FILE_FLAG_OVERLAPPED | SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION,
                    null_mut(),
                )
            };
            if handle != INVALID_HANDLE_VALUE {
                let stream = Self::wrap(Owned(handle))?;
                let mut pid = 0;
                // SAFETY: a connected pipe handle and a local out-value.
                check(unsafe { GetNamedPipeServerProcessId(stream.shared.pipe.0, &mut pid) })?;
                // Someone else may have created the name first: never send them anything.
                if !same_user(pid)? {
                    return Err(io::Error::new(
                        io::ErrorKind::PermissionDenied,
                        "the pipe belongs to another user",
                    ));
                }
                return Ok(stream);
            }
            let error = io::Error::last_os_error();
            if error.raw_os_error() != Some(ERROR_PIPE_BUSY as i32) {
                return Err(error);
            }
            // SAFETY: a terminated name.
            unsafe { WaitNamedPipeW(wide_name.as_ptr(), 100) };
        }
        Err(io::ErrorKind::TimedOut.into())
    }

    pub fn set_read_timeout(&self, timeout: Option<Duration>) -> io::Result<()> {
        let ms = timeout.map_or(0, |t| (t.as_millis() as u64).max(1));
        self.shared.read_timeout.store(ms, Ordering::SeqCst);
        Ok(())
    }

    pub fn set_write_timeout(&self, timeout: Option<Duration>) -> io::Result<()> {
        let ms = timeout.map_or(0, |t| (t.as_millis() as u64).max(1));
        self.shared.write_timeout.store(ms, Ordering::SeqCst);
        Ok(())
    }

    pub fn try_clone(&self) -> io::Result<Self> {
        Ok(Self {
            shared: Arc::clone(&self.shared),
        })
    }

    /// Ends reads and writes on this stream and its clones.
    pub fn shutdown(&self, _how: Shutdown) -> io::Result<()> {
        self.shared.is_closed.store(true, Ordering::SeqCst);
        // SAFETY: a live event handle.
        check(unsafe { SetEvent(self.shared.closed.0) })
    }
}

fn ended(error: &io::Error) -> bool {
    let code = error.raw_os_error().unwrap_or(0) as u32;
    matches!(
        code,
        ERROR_BROKEN_PIPE | ERROR_PIPE_NOT_CONNECTED | ERROR_NO_DATA
    )
}

impl Read for &Stream {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        let shared = &self.shared;
        let length = buf.len().min(1 << 20) as u32;
        let result = shared.run(shared.read_timeout.load(Ordering::SeqCst), |overlapped| {
            // SAFETY: `buf` outlives the operation, which `run` always waits for.
            unsafe {
                ReadFile(
                    shared.pipe.0,
                    buf.as_mut_ptr(),
                    length,
                    null_mut(),
                    overlapped,
                )
            }
        });
        match result {
            Ok(count) => Ok(count.unwrap_or(0) as usize),
            Err(e) if ended(&e) => Ok(0),
            Err(e) => Err(e),
        }
    }
}

impl Write for &Stream {
    fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
        let shared = &self.shared;
        let length = buf.len().min(1 << 20) as u32;
        let result = shared.run(shared.write_timeout.load(Ordering::SeqCst), |overlapped| {
            // SAFETY: as for reading.
            unsafe { WriteFile(shared.pipe.0, buf.as_ptr(), length, null_mut(), overlapped) }
        });
        match result {
            Ok(Some(count)) => Ok(count as usize),
            Ok(None) => Err(io::ErrorKind::BrokenPipe.into()),
            Err(e) if ended(&e) => Err(io::ErrorKind::BrokenPipe.into()),
            Err(e) => Err(e),
        }
    }

    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

impl Read for Stream {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        (&*self).read(buf)
    }
}

impl Write for Stream {
    fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
        (&*self).write(buf)
    }

    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

pub struct Listener {
    name: Vec<u16>,
    first: std::sync::Mutex<Option<Owned>>,
}

fn instance(name: &[u16], first: bool) -> io::Result<Owned> {
    let security = OwnerOnlySecurity::new(false)?;
    let attributes = security.attributes();
    let mode = PIPE_ACCESS_DUPLEX
        | FILE_FLAG_OVERLAPPED
        | if first {
            FILE_FLAG_FIRST_PIPE_INSTANCE
        } else {
            0
        };
    // SAFETY: a terminated name and attributes that live until the call returns.
    let handle = unsafe {
        CreateNamedPipeW(
            name.as_ptr(),
            mode,
            PIPE_TYPE_BYTE | PIPE_REJECT_REMOTE_CLIENTS,
            PIPE_UNLIMITED_INSTANCES,
            1 << 16,
            1 << 16,
            0,
            &attributes,
        )
    };
    if handle == INVALID_HANDLE_VALUE {
        return Err(io::Error::last_os_error());
    }
    Ok(Owned(handle))
}

impl Listener {
    pub fn bind(path: impl AsRef<Path>) -> io::Result<Self> {
        let name = wide(pipe_name(path.as_ref()));
        let first = instance(&name, true)?;
        Ok(Self {
            name,
            first: std::sync::Mutex::new(Some(first)),
        })
    }

    /// The second value stands where a Unix listener returns the caller's address.
    pub fn accept(&self) -> io::Result<(Stream, ())> {
        loop {
            let waiting = self
                .first
                .lock()
                .unwrap_or_else(std::sync::PoisonError::into_inner)
                .take();
            let pipe = match waiting {
                Some(pipe) => pipe,
                None => instance(&self.name, false)?,
            };
            let stream = Stream::wrap(pipe)?;
            let shared = Arc::clone(&stream.shared);
            shared.run(0, |overlapped| {
                // SAFETY: a pipe server handle; `run` waits for the operation.
                unsafe { ConnectNamedPipe(shared.pipe.0, overlapped) }
            })?;
            // Keep one instance waiting, so a caller never finds the name missing.
            *self
                .first
                .lock()
                .unwrap_or_else(std::sync::PoisonError::into_inner) =
                Some(instance(&self.name, false)?);
            let mut pid = 0;
            // SAFETY: a connected pipe handle and a local out-value.
            check(unsafe { GetNamedPipeClientProcessId(shared.pipe.0, &mut pid) })?;
            if same_user(pid).unwrap_or(false) {
                return Ok((stream, ()));
            }
        }
    }

    pub fn incoming(&self) -> impl Iterator<Item = io::Result<Stream>> + '_ {
        std::iter::from_fn(move || Some(self.accept().map(|(stream, ())| stream)))
    }
}
