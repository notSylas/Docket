//! The process boundary around PDFium. An original PDF is untrusted input to a large C++ parser, so it is only ever
//! opened in a short-lived helper inside `bwrap`: no network, no home, no data directory, no environment, a read-only
//! root holding only the system libraries, the fonts, the helper and PDFium, and limits on memory, CPU and wall time.
//! The document goes in on standard input and one small verdict comes back. The verdict is untrusted too: anything but
//! the two expected shapes, a crash or a timeout refuses the table. Without `bwrap`, PDFium or a registered helper
//! every PDF table is refused; PDFium is never loaded into the calling process.
//!
//! What this cannot do: a helper taken over by a hostile PDF can still answer "sound" about that PDF's own tables, and
//! there is no seccomp filter, so the kernel's system call surface stays reachable from inside the sandbox.

use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::{mpsc, OnceLock};
use std::time::{Duration, Instant};

use serde_json::{json, Value};

use crate::{pdf_check, pdfium};

const BWRAP: &str = "/usr/bin/bwrap";
/// The argument that turns a program that calls [`run`] into the helper.
pub(crate) const COMMAND: &str = "pdf-check";
const HELPER_IN_SANDBOX: &str = "/helper/check";
const LIBRARY_IN_SANDBOX: &str = "/helper/libpdfium.so";
const MAX_ORIGINAL: usize = 256 * 1024 * 1024;
/// The table and the parts of its record that the page checks read.
const MAX_HEADER: usize = 64 * 1024 * 1024;
const MAX_ANSWER: usize = 4 * 1024;
const MAX_REASON: usize = 600;
const WALL: Duration = Duration::from_secs(60);
#[cfg(target_os = "linux")]
const CPU_SECONDS: u64 = 30;
#[cfg(target_os = "linux")]
const ADDRESS_SPACE: u64 = 2 << 30;

const UNAVAILABLE: &str =
    "PDF files cannot be checked here: the isolated PDF reader is not available";
const TOO_SLOW: &str = "the PDF could not be checked in time";
const STOPPED: &str = "the isolated PDF reader stopped while checking the file";
const UNREADABLE: &str = "the isolated PDF reader gave an unreadable answer";

static PROGRAM: OnceLock<PathBuf> = OnceLock::new();

/// Names the program that is started (inside the sandbox) with the argument `pdf-check`. The first call wins.
pub fn use_program(program: PathBuf) {
    let _ = PROGRAM.set(program);
}

/// Why the pages of `original` do not bear the table out; `None` only when the helper said they do.
pub(crate) fn problem(record: &Value, table: &Value, original: &[u8]) -> Option<String> {
    let limit = std::env::var("DOCKET_PARSE_MAX_PAGES")
        .ok()
        .and_then(|v| v.parse::<usize>().ok())
        .filter(|&n| n > 0);
    let request = json!({
        "record": {"tables": record["tables"], "blocks": record["blocks"]},
        "table": table,
        "page_limit": limit,
    });
    let header = request.to_string().into_bytes();
    if original.len() > MAX_ORIGINAL || header.len() > MAX_HEADER {
        return Some("the PDF table is too large to check".into());
    }
    if !cfg!(target_os = "linux") {
        // There is no isolated reader here yet, and the file is never opened without one.
        return Some(UNAVAILABLE.into());
    }
    let program = PROGRAM.get().filter(|p| p.is_file());
    let Some((program, library)) = program.zip(pdfium::location()) else {
        return Some(UNAVAILABLE.into());
    };
    let mut input = (header.len() as u64).to_le_bytes().to_vec();
    input.extend_from_slice(&header);
    input.extend_from_slice(original);
    match supervise(sandbox(program, &library), input, WALL) {
        Ok(found) => found,
        Err(why) => {
            tracing::warn!(why, "PDF table check failed; the table is refused");
            Some(why.into())
        }
    }
}

fn sandbox(program: &Path, library: &Path) -> Command {
    let mut command = Command::new(BWRAP);
    command.env_clear().args([
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        "--clearenv",
        "--cap-drop",
        "ALL",
    ]);
    for shared in [
        "/usr/lib",
        "/usr/lib64",
        "/usr/share/fonts",
        "/etc/ld.so.cache",
    ] {
        command.args(["--ro-bind-try", shared, shared]);
    }
    for top in ["/lib", "/lib64"] {
        // a link stays a link, as on a merged-/usr system
        match std::fs::read_link(top) {
            Ok(target) => command.arg("--symlink").arg(target).arg(top),
            Err(_) => command.args(["--ro-bind-try", top, top]),
        };
    }
    command
        .arg("--ro-bind")
        .arg(program)
        .arg(HELPER_IN_SANDBOX)
        .arg("--ro-bind")
        .arg(library)
        .arg(LIBRARY_IN_SANDBOX)
        .args(["--remount-ro", "/", "--chdir", "/", "--"])
        .args([HELPER_IN_SANDBOX, COMMAND, LIBRARY_IN_SANDBOX]);
    command
}

/// Limits inherited by `bwrap` and the helper; the helper cannot raise them again.
#[cfg(target_os = "linux")]
fn restrict() -> std::io::Result<()> {
    for (resource, value) in [
        (libc::RLIMIT_AS, ADDRESS_SPACE),
        (libc::RLIMIT_CPU, CPU_SECONDS),
        (libc::RLIMIT_FSIZE, 0),
        (libc::RLIMIT_NOFILE, 64),
        (libc::RLIMIT_CORE, 0),
    ] {
        let limit = libc::rlimit {
            rlim_cur: value as libc::rlim_t,
            rlim_max: value as libc::rlim_t,
        };
        // SAFETY: a plain system call on a local value.
        if unsafe { libc::setrlimit(resource, &limit) } != 0 {
            return Err(std::io::Error::last_os_error());
        }
    }
    // nothing but the three pipes is handed on; a kernel without this call relies on close-on-exec alone
    // SAFETY: only marks descriptors close-on-exec.
    unsafe {
        libc::syscall(
            libc::SYS_close_range,
            3u32,
            u32::MAX,
            libc::CLOSE_RANGE_CLOEXEC,
        );
    }
    Ok(())
}

/// Runs one helper to its end or its deadline. `Ok` carries its verdict, `Err` why there is none.
fn supervise(
    mut command: Command,
    input: Vec<u8>,
    wall: Duration,
) -> Result<Option<String>, &'static str> {
    command
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    #[cfg(target_os = "linux")]
    // SAFETY: `restrict` makes only async-signal-safe system calls and allocates nothing.
    unsafe {
        std::os::unix::process::CommandExt::pre_exec(&mut command, restrict)
    };
    let mut child = command.spawn().map_err(|_| UNAVAILABLE)?;
    let deadline = Instant::now() + wall;
    let (Some(mut stdin), Some(stdout)) = (child.stdin.take(), child.stdout.take()) else {
        let _ = child.kill();
        let _ = child.wait();
        return Err(STOPPED);
    };
    // on threads of their own, so a helper that neither reads nor writes cannot hold the caller past the deadline
    std::thread::spawn(move || stdin.write_all(&input));
    let (send, receive) = mpsc::channel();
    std::thread::spawn(move || {
        let mut answer = vec![];
        let read = stdout.take(MAX_ANSWER as u64 + 1).read_to_end(&mut answer);
        let _ = send.send(read.map(|_| answer));
    });
    let answer = receive.recv_timeout(wall);
    let status = loop {
        match child.try_wait() {
            Ok(Some(status)) => break Some(status),
            Ok(None) if Instant::now() < deadline => std::thread::sleep(Duration::from_millis(5)),
            _ => break None,
        }
    };
    let Some(status) = status else {
        // `--die-with-parent` takes the sandboxed process with `bwrap`
        let _ = child.kill();
        let _ = child.wait();
        return Err(TOO_SLOW);
    };
    let answer = answer.map_err(|_| TOO_SLOW)?.map_err(|_| STOPPED)?;
    if answer.len() > MAX_ANSWER {
        return Err(UNREADABLE);
    }
    if !status.success() {
        return Err(STOPPED);
    }
    verdict(&answer)
}

/// Exactly `{"sound":true}` or `{"problem":"..."}` with a short printable reason.
fn verdict(answer: &[u8]) -> Result<Option<String>, &'static str> {
    let value: Value = serde_json::from_slice(answer).map_err(|_| UNREADABLE)?;
    let fields = value
        .as_object()
        .filter(|o| o.len() == 1)
        .ok_or(UNREADABLE)?;
    if fields.get("sound") == Some(&Value::Bool(true)) {
        return Ok(None);
    }
    fields
        .get("problem")
        .and_then(Value::as_str)
        .filter(|why| {
            !why.is_empty() && why.len() <= MAX_REASON && !why.chars().any(char::is_control)
        })
        .map(|why| Some(why.to_string()))
        .ok_or(UNREADABLE)
}

/// The helper's side: one request on standard input, one verdict on standard output. A process that could not answer
/// exits with a failure, which the caller takes as a refusal.
pub fn run() {
    let Some(answer) = answer() else {
        std::process::exit(1);
    };
    if std::io::stdout()
        .write_all(answer.to_string().as_bytes())
        .is_err()
    {
        std::process::exit(1);
    }
}

fn answer() -> Option<Value> {
    let library = PathBuf::from(std::env::args_os().nth(2)?);
    let mut input = std::io::stdin().lock();
    let mut length = [0; 8];
    input.read_exact(&mut length).ok()?;
    let length = usize::try_from(u64::from_le_bytes(length)).ok()?;
    if length > MAX_HEADER {
        return None;
    }
    let mut header = vec![0; length];
    input.read_exact(&mut header).ok()?;
    let request: Value = serde_json::from_slice(&header).ok()?;
    let mut original = vec![];
    input
        .take(MAX_ORIGINAL as u64)
        .read_to_end(&mut original)
        .ok()?;
    let limit = request["page_limit"].as_u64().map(|n| n as usize);
    let found = pdf_check::against_pages(
        &library,
        &request["record"],
        &request["table"],
        limit,
        original,
    );
    Some(match found {
        None => json!({"sound": true}),
        Some(why) => {
            // short and printable, or the caller will not take it
            let mut why: String = why.chars().filter(|c| !c.is_control()).collect();
            while why.len() > MAX_REASON {
                why.pop();
            }
            json!({"problem": why})
        }
    })
}

// The stand-in helpers are shell scripts.
#[cfg(all(test, unix))]
mod tests {
    use super::*;

    fn stand_in(script: &str, wall: Duration) -> Result<Option<String>, &'static str> {
        let mut command = Command::new("/bin/sh");
        command.args(["-c", script]);
        supervise(command, vec![0; 1 << 20], wall)
    }

    #[test]
    fn only_a_clean_exit_with_a_known_answer_is_taken() {
        let wall = Duration::from_secs(10);
        let run = |script| stand_in(script, wall);
        assert_eq!(run(r#"cat >/dev/null; echo '{"sound":true}'"#), Ok(None));
        assert_eq!(
            run(r#"echo '{"problem":"no such value"}'"#),
            Ok(Some("no such value".into()))
        );
        // crashed, even after saying the table is sound
        assert_eq!(run(r#"echo '{"sound":true}'; kill -SEGV $$"#), Err(STOPPED));
        assert_eq!(run("exit 3"), Err(STOPPED));
        for said in [
            "",
            "sound",
            r#"{"sound":false}"#,
            r#"{"sound":true,"problem":"x"}"#,
            r#"{"problem":"a\nb"}"#,
            r#"{"problem":""}"#,
            "[true]",
        ] {
            let script = format!("printf '%s' '{said}'");
            assert_eq!(stand_in(&script, wall), Err(UNREADABLE), "{said}");
        }
        assert_eq!(run("head -c 100000 /dev/zero"), Err(UNREADABLE));
    }

    #[test]
    fn a_helper_that_hangs_is_stopped_at_the_deadline() {
        let start = Instant::now();
        let wall = Duration::from_millis(300);
        assert_eq!(stand_in("exec sleep 30", wall), Err(TOO_SLOW));
        assert_eq!(stand_in("exec >&-; exec sleep 30", wall), Err(TOO_SLOW));
        assert!(start.elapsed() < Duration::from_secs(5));
    }
}
