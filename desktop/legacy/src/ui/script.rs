//! Debug builds only: `DOCKET_APP_SCRIPT=file` drives the running window for acceptance runs, one step per line, by
//! calling the same methods its buttons and keys call. It is not physical input and is reported as a debug-hook run.
//!   ready | wait SECONDS | ask TEXT | idle | new | switch INDEX | delete INDEX | stop | menu-voice NAME | rate X
//!   voice-start | voice-stop | web-menu | actions | approve | reject | mail-menu | tasks | task INDEX | mail-select PROVIDER | source INDEX | shot FILE.ppm | note TEXT | quit

use super::*;
use std::time::{Duration, Instant};

#[derive(Default)]
pub(super) struct Script {
    steps: std::collections::VecDeque<String>,
    until: Option<Instant>,
    shooting: std::sync::Arc<std::sync::atomic::AtomicBool>,
    /// Set by `mail-menu`: open the mail button's menu on the next frame.
    pub(super) open_mail: bool,
    /// Set by `web-menu`.
    pub(super) open_web: bool,
    /// Set by `workspace-menu`.
    pub(super) open_workspace: bool,
}

impl Script {
    pub(super) fn from_env() -> Self {
        let steps = hook_var!("DOCKET_APP_SCRIPT")
            .ok()
            .and_then(|p| std::fs::read_to_string(p).ok())
            .unwrap_or_default();
        Self {
            steps: steps
                .lines()
                .map(str::trim)
                .filter(|l| !l.is_empty() && !l.starts_with('#'))
                .map(String::from)
                .collect(),
            ..Self::default()
        }
    }
}

impl DocketApp {
    pub(super) fn run_script(&mut self, ctx: &egui::Context) {
        if self.script.steps.is_empty() {
            return;
        }
        ctx.request_repaint_after(Duration::from_millis(50));
        if self.script.until.is_some_and(|t| Instant::now() < t)
            || self
                .script
                .shooting
                .load(std::sync::atomic::Ordering::SeqCst)
        {
            return;
        }
        self.script.until = None;
        let Some(step) = self.script.steps.front().cloned() else {
            return;
        };
        let (verb, rest) = step.split_once(' ').unwrap_or((step.as_str(), ""));
        // Steps that wait for the app stay at the front until it is ready for them.
        let waiting = match verb {
            "ready" => !self.can_ask() || self.convs.current.is_none(),
            "idle" => self.asking.is_some(),
            "ask" => !self.can_ask(),
            _ => false,
        };
        if waiting {
            return;
        }
        self.script.steps.pop_front();
        eprintln!("script: {step}");
        match verb {
            "ready" | "idle" => {} // the wait above was the whole step
            "wait" => {
                self.script.until = rest
                    .parse::<f64>()
                    .ok()
                    .map(|s| Instant::now() + Duration::from_secs_f64(s))
            }
            "ask" => {
                self.input = rest.to_string();
                self.submit();
            }
            "new" => self
                .backend
                .conversations(Some(serde_json::json!({"action": "new"}))),
            "switch" | "delete" => {
                let at: usize = rest.parse().unwrap_or(0);
                match self.convs.list.get(at) {
                    Some(c) => self
                        .backend
                        .conversations(Some(serde_json::json!({"action": verb, "id": c.id}))),
                    None => eprintln!("script: no conversation {at}"),
                }
            }
            "stop" => self.stop_everything(),
            "mail-menu" => self.script.open_mail = true,
            "workspace-menu" => {
                self.backend.workspace(None);
                self.script.open_workspace = true;
            }
            "web-menu" => {
                self.backend.web();
                self.script.open_web = true;
            }
            "actions" => {
                self.actions_open = true;
                self.backend.actions(None);
            }
            "tasks" => self.shell_command(crate::shell::Command::Tasks, ctx),
            "memory" => self.shell_command(crate::shell::Command::Memory, ctx),
            "home" => self.shell_command(crate::shell::Command::Home, ctx),
            "task" => match self.tasks.list.get(rest.parse().unwrap_or(0)) {
                Some(task) => self.tasks.selected = Some(task.id.clone()),
                None => eprintln!("script: no task {rest}"),
            },
            "approve" | "reject" => {
                let what = if verb == "approve" {
                    "approve"
                } else {
                    "reject"
                };
                match self.actions.iter().flatten().rev().find(|a| a.waiting()) {
                    Some(a) => {
                        let d = (a.id.clone(), what, a.digest.clone());
                        self.decide(d);
                    }
                    None => eprintln!("script: nothing waiting"),
                }
            }
            "mail-select" => self.mail_action(("select", serde_json::json!({"provider": rest}))),
            "source" => {
                let found = self
                    .messages
                    .iter()
                    .enumerate()
                    .rev()
                    .find_map(|(i, m)| match m {
                        Message::Answer { result, .. } => result
                            .citations
                            .get(rest.parse().unwrap_or(0))
                            .map(|c| (i, c.clone())),
                        _ => None,
                    });
                match found {
                    Some((i, citation)) => {
                        self.open_inspector(i, rest.parse().unwrap_or(0), citation, egui::Id::NULL)
                    }
                    None => eprintln!("script: no source {rest}"),
                }
            }
            "voice-start" => {
                if let Err(e) = self.alpha.start_voice() {
                    eprintln!("script: voice did not start: {e}");
                }
            }
            "voice-stop" => self.alpha.stop_voice(),
            "menu-voice" | "rate" => {
                let mut p = self.alpha.prefs();
                if verb == "rate" {
                    p.rate = rest.parse().unwrap_or(p.rate);
                } else {
                    p.voice = rest.to_string();
                }
                self.alpha.save_prefs(p);
            }
            "shot" => {
                let (path, busy) = (PathBuf::from(rest), self.script.shooting.clone());
                busy.store(true, std::sync::atomic::Ordering::SeqCst);
                ctx.request_screenshot(move |img| {
                    let [w, h] = img.size;
                    let mut out = format!("P6\n{w} {h}\n255\n").into_bytes();
                    img.pixels
                        .iter()
                        .for_each(|px| out.extend_from_slice(&[px.r(), px.g(), px.b()]));
                    let _ = std::fs::write(&path, out);
                    busy.store(false, std::sync::atomic::Ordering::SeqCst);
                });
            }
            "note" => eprintln!("script note: {rest}"),
            "quit" => ctx.send_viewport_cmd(egui::ViewportCommand::Close),
            _ => eprintln!("script: unknown step {step}"),
        }
    }
}
