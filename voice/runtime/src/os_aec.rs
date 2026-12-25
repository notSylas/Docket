//! Opt-in PulseAudio/PipeWire WebRTC echo canceller (`--os-echo-cancel`). It adds one temporary module, leaves the
//! default devices as they were, and is removed on exit; a watcher removes it even if this process is killed.
use std::process::{Command, Stdio};

const PREFIX: &str = "docket_voice_";

fn pactl(args: &[&str]) -> anyhow::Result<String> {
    let o = Command::new("pactl").args(args).output()?;
    anyhow::ensure!(o.status.success(), "pactl {}: {}", args.join(" "), String::from_utf8_lossy(&o.stderr).trim());
    Ok(String::from_utf8_lossy(&o.stdout).trim().to_string())
}

pub struct OsEchoCancel {
    module: String,
    watcher: std::process::Child,
}

impl OsEchoCancel {
    pub fn load() -> anyhow::Result<Self> {
        // Leftovers from a run whose watcher was killed too.
        for line in pactl(&["list", "short", "modules"])?.lines().filter(|l| l.contains(PREFIX)) {
            if let Some(id) = line.split_whitespace().next() {
                let _ = pactl(&["unload-module", id]);
            }
        }
        let (src, sink) = (pactl(&["get-default-source"])?, pactl(&["get-default-sink"])?);
        // The devices the person chose, when they did, are what gets cancelled (V48).
        let (from, to) = (master(std::env::var("PULSE_SOURCE").ok(), &src), master(std::env::var("PULSE_SINK").ok(), &sink));
        let pid = std::process::id();
        let (mic, out) = (format!("{PREFIX}mic_{pid}"), format!("{PREFIX}sink_{pid}"));
        let module = pactl(&["load-module", "module-echo-cancel", "aec_method=webrtc", &format!("source_name={mic}"),
                             &format!("sink_name={out}"), &format!("source_master={from}"), &format!("sink_master={to}")])?;
        let mut cmd = Command::new("sh");
        cmd.args(["-c", "while kill -0 \"$1\" 2>/dev/null; do sleep 0.5; done; pactl unload-module \"$2\" 2>/dev/null", "watch",
                  &pid.to_string(), &module])
            .stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
        std::os::unix::process::CommandExt::process_group(&mut cmd, 0);
        let watcher = cmd.spawn()?;
        let guard = OsEchoCancel { module, watcher };
        // Only put the defaults back if loading moved them.
        if pactl(&["get-default-source"])? != src {
            pactl(&["set-default-source", &src])?;
        }
        if pactl(&["get-default-sink"])? != sink {
            pactl(&["set-default-sink", &sink])?;
        }
        // Route this process only. Set before any audio or helper thread exists.
        std::env::set_var("PULSE_SOURCE", &mic);
        std::env::set_var("PULSE_SINK", &out);
        std::thread::sleep(std::time::Duration::from_millis(500));
        Ok(guard)
    }
}

fn master(chosen: Option<String>, default: &str) -> String {
    chosen.filter(|c| !c.is_empty()).unwrap_or_else(|| default.to_string())
}

impl Drop for OsEchoCancel {
    fn drop(&mut self) {
        let _ = pactl(&["unload-module", &self.module]);
        let _ = self.watcher.kill();
        let _ = self.watcher.wait();
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn the_chosen_device_is_cancelled_else_the_default() {
        assert_eq!(super::master(Some("usb_mic".into()), "built_in"), "usb_mic");
        assert_eq!(super::master(None, "built_in"), "built_in");
    }
}
