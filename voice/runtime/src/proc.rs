//! Child services. They die with the runtime, including when it is killed.
use std::net::{TcpListener, TcpStream};
use std::os::unix::process::CommandExt;
use std::process::{Child, Command, Stdio};
use std::sync::mpsc::{channel, Sender};
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant};

pub fn die_with_parent(cmd: &mut Command) -> &mut Command {
    // SAFETY: prctl is async-signal-safe and touches only the child.
    unsafe {
        cmd.pre_exec(|| {
            libc::prctl(libc::PR_SET_PDEATHSIG, libc::SIGTERM);
            // Keep terminal Ctrl-C with the parent, which shuts the children down itself.
            libc::setpgid(0, 0);
            Ok(())
        })
    }
}

/// The credential for this run's speech helpers (SAF-28): each child gets it in its environment and every request to one carries
/// it, so another process on this computer cannot read or replace what they hold.
pub fn helper_token() -> &'static str {
    static TOKEN: OnceLock<String> = OnceLock::new();
    TOKEN.get_or_init(|| {
        let mut bytes = [0u8; 32];
        std::fs::File::open("/dev/urandom").and_then(|mut f| std::io::Read::read_exact(&mut f, &mut bytes)).expect("no random source");
        bytes.iter().map(|b| format!("{b:02x}")).collect()
    })
}

static HELPER_PORTS: Mutex<Vec<u16>> = Mutex::new(Vec::new());

/// Only the helpers started here are sent the credential.
pub fn is_helper(port: u16) -> bool {
    HELPER_PORTS.lock().unwrap().contains(&port)
}

pub fn free_port() -> anyhow::Result<u16> {
    Ok(TcpListener::bind("127.0.0.1:0")?.local_addr()?.port())
}

/// Every child is started by one thread that lives as long as this program. PR_SET_PDEATHSIG fires when the *thread* that
/// started a child ends, so an engine started from a short-lived thread (they load side by side) would die with it.
pub fn spawn(cmd: Command) -> std::io::Result<Child> {
    type Job = (Command, Sender<std::io::Result<Child>>);
    static SPAWNER: OnceLock<Mutex<Sender<Job>>> = OnceLock::new();
    let tx = SPAWNER.get_or_init(|| {
        let (tx, rx) = channel::<Job>();
        std::thread::spawn(move || {
            for (mut cmd, back) in rx {
                let _ = back.send(die_with_parent(&mut cmd).spawn());
            }
        });
        Mutex::new(tx)
    });
    let (back, child) = channel();
    let gone = || std::io::Error::other("the process starter has stopped");
    tx.lock().map_err(|_| gone())?.send((cmd, back)).map_err(|_| gone())?;
    child.recv().map_err(|_| gone())?
}

pub struct Server {
    child: Child,
    pub port: u16,
}

impl Server {
    pub fn start(mut cmd: Command, port: u16, name: &str) -> anyhow::Result<Self> {
        cmd.stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).env("DOCKET_VOICE_TOKEN", helper_token());
        HELPER_PORTS.lock().unwrap().push(port);
        let mut child = spawn(cmd).map_err(|e| anyhow::anyhow!("{name}: {e}"))?;
        let t0 = Instant::now();
        loop {
            if let Some(st) = child.try_wait()? {
                anyhow::bail!("{name} exited during startup: {st}");
            }
            if TcpStream::connect(("127.0.0.1", port)).is_ok() && crate::http::request(port, "GET", "/", "text/plain", b"", None).is_ok() {
                return Ok(Server { child, port });
            }
            if t0.elapsed() > Duration::from_secs(90) {
                let _ = child.kill();
                anyhow::bail!("{name} did not become ready");
            }
            std::thread::sleep(Duration::from_millis(50));
        }
    }
}

impl Drop for Server {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}
