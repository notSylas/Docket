//! Child services. They die with the runtime, including when it is killed.
use std::net::{TcpListener, TcpStream};
use std::os::unix::process::CommandExt;
use std::process::{Child, Command, Stdio};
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

pub fn free_port() -> anyhow::Result<u16> {
    Ok(TcpListener::bind("127.0.0.1:0")?.local_addr()?.port())
}

pub struct Server {
    child: Child,
    pub port: u16,
}

impl Server {
    pub fn start(mut cmd: Command, port: u16, name: &str) -> anyhow::Result<Self> {
        cmd.stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
        let mut child = die_with_parent(&mut cmd).spawn().map_err(|e| anyhow::anyhow!("{name}: {e}"))?;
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
