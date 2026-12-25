//! The Memory view, and the reminders and notifications shown with the tasks. The window keeps only the service's last
//! reply; every change is asked of the service. Forgetting from here is asked twice.

use super::*;
use serde_json::Value;
use std::time::Duration;

const OPEN_EVERY: Duration = Duration::from_secs(1);
const CLOSED_EVERY: Duration = Duration::from_secs(5);

#[derive(Default)]
pub(super) struct MemoryState {
    pub(super) data: Value,
    pub(super) search: String,
    /// The record being corrected, and what has been typed for it.
    pub(super) editing: Option<(String, String)>,
    /// The record whose "Forget" was pressed once.
    pub(super) confirming: Option<String>,
    read: Option<Instant>,
    reading: bool,
    pub(super) busy: bool,
    said: Option<String>,
    problem: Option<String>,
}

fn list<'a>(data: &'a Value, key: &str) -> &'a [Value] {
    data[key].as_array().map_or(&[], Vec::as_slice)
}

fn text<'a>(v: &'a Value, key: &str) -> &'a str {
    v[key].as_str().unwrap_or("")
}

fn day(v: &Value, key: &str) -> String {
    let Some(ms) = v[key].as_u64().filter(|m| *m > 0) else {
        return String::new();
    };
    let secs = (ms / 1000) as libc::time_t;
    // SAFETY: `localtime_r` fills the zeroed struct it is given and keeps no reference to either argument.
    let tm = unsafe {
        let mut tm: libc::tm = std::mem::zeroed();
        if libc::localtime_r(&secs, &mut tm).is_null() {
            return String::new();
        }
        tm
    };
    format!(
        "{}-{:02}-{:02} {:02}:{:02}",
        tm.tm_year + 1900,
        tm.tm_mon + 1,
        tm.tm_mday,
        tm.tm_hour,
        tm.tm_min
    )
}

fn section(ui: &mut egui::Ui, title: &str) {
    ui.add_space(12.0);
    ui.label(RichText::new(title).size(13.0).strong());
}

impl DocketApp {
    /// Runs every frame, on the same condition as the Tasks view.
    pub(super) fn memory_tick(&mut self, ctx: &egui::Context) {
        if self.actions.is_none() {
            self.memory = MemoryState::default();
            self.shell.memory = None;
            if self.shell.destination == Destination::Memory {
                self.shell.destination = Destination::Assistant;
            }
            return;
        }
        self.shell.memory = Some(list(&self.memory.data, "proposals").len());
        if let Some(waiting) = &mut self.shell.tasks {
            *waiting += list(&self.memory.data, "notices").len();
        }
        let open = matches!(
            self.shell.destination,
            Destination::Memory | Destination::Tasks
        );
        let every = if open { OPEN_EVERY } else { CLOSED_EVERY };
        if !self.memory.reading && self.memory.read.is_none_or(|at| at.elapsed() >= every) {
            self.memory.read = Some(Instant::now());
            self.memory.reading = true;
            self.backend.memory(None);
        }
        ctx.request_repaint_after(every);
    }

    pub(super) fn apply_memory(&mut self, result: Result<Value, String>, commanded: bool) {
        if commanded {
            self.memory.busy = false;
        } else {
            self.memory.reading = false;
        }
        match result {
            Ok(data) => {
                if commanded {
                    self.memory.said = data["message"].as_str().map(String::from);
                }
                self.memory.data = data;
                self.memory.problem = None;
            }
            Err(why) => self.memory.problem = Some(why),
        }
    }

    fn memory_command(&mut self, verb: &str, id: &str, value: Option<String>) {
        if !std::mem::replace(&mut self.memory.busy, true) {
            self.memory.said = None;
            self.backend
                .memory(Some((verb.to_string(), id.to_string(), value)));
        }
    }

    pub(super) fn memory_view(&mut self, ui: &mut egui::Ui) {
        let t = self.shell.theme.tokens();
        if let Some(problem) = &self.memory.problem {
            ui.label(
                RichText::new(format!("{problem} What is shown may be out of date."))
                    .color(t.danger),
            );
        }
        let data = self.memory.data.clone();
        let enabled = !self.memory.busy;
        let mut ask: Option<(&str, String, Option<String>)> = None;
        egui::ScrollArea::vertical().id_salt("memory").auto_shrink([false, false]).show(ui, |ui| {
            let on = data["enabled"].as_bool().unwrap_or(true);
            ui.horizontal_wrapped(|ui| {
                ui.label(if on { "Memory is on." } else { "Memory is off: nothing saved is used or added." });
                if ui.add_enabled(enabled, egui::Button::new(if on { "Turn memory off" } else { "Turn memory on" })).clicked() {
                    ask = Some((if on { "disable" } else { "enable" }, "all".into(), None));
                }
            });
            if let Some(said) = &self.memory.said {
                shell::caption(ui, said.clone(), t);
            }
            if !list(&data, "proposals").is_empty() {
                section(ui, "Waiting for your decision");
                for p in list(&data, "proposals") {
                    ui.label(text(p, "preview"));
                    ui.horizontal(|ui| {
                        for (label, verb) in [("Accept", "accept"), ("Discard", "reject")] {
                            if ui.add_enabled(enabled, egui::Button::new(label)).clicked() {
                                // Agreement is bound to exactly what is shown here.
                                let shown = (verb == "accept").then(|| text(p, "digest").to_string());
                                ask = Some((verb, text(p, "id").into(), shown));
                            }
                        }
                    });
                    ui.separator();
                }
            }
            section(ui, "Saved");
            ui.add(egui::TextEdit::singleline(&mut self.memory.search).hint_text("Search memory"));
            let wanted = self.memory.search.to_lowercase();
            let shown: Vec<&Value> = list(&data, "records").iter().filter(|r| ["statement", "category", "project", "provenance", "validity"].iter()
                .map(|k| text(r, k)).collect::<Vec<_>>().join(" ").to_lowercase().contains(&wanted)).collect();
            if shown.is_empty() {
                shell::caption(ui, if wanted.is_empty() { "Nothing is saved. Say \u{201c}remember that\u{2026}\u{201d} in the conversation." } else { "Nothing matches." }, t);
            }
            for r in shown {
                let id = text(r, "id").to_string();
                ui.add_space(6.0);
                ui.label(RichText::new(text(r, "statement")).strong());
                let mut about = format!("{} \u{00b7} {} on {}", text(r, "category"), text(r, "provenance"), day(r, "observed_ms"));
                if r["current"] != true {
                    about.push_str(&format!(" \u{00b7} not current ({})", text(r, "validity")));
                }
                if !day(r, "expires_ms").is_empty() {
                    about.push_str(&format!(" \u{00b7} expires {}", day(r, "expires_ms")));
                }
                if !matches!(text(r, "sensitivity"), "general" | "project" | "") {
                    about.push_str(&format!(" \u{00b7} {}", text(r, "sensitivity")));
                }
                if let Some(p) = r["project"].as_str() {
                    about.push_str(&format!(" \u{00b7} project {p}"));
                }
                if let Some(old) = r["replaces"].as_str() {
                    about.push_str(&format!(" \u{00b7} replaced \u{201c}{old}\u{201d}"));
                }
                shell::caption(ui, about, t);
                if self.memory.editing.as_ref().is_some_and(|(e, _)| *e == id) {
                    ui.horizontal(|ui| {
                        if let Some((_, typed)) = &mut self.memory.editing {
                            ui.add(egui::TextEdit::singleline(typed).hint_text("New value"));
                        }
                        if ui.add_enabled(enabled, egui::Button::new("Save correction")).clicked() {
                            ask = self.memory.editing.take().map(|(id, v)| ("correct", id, Some(v)));
                        }
                        if ui.button("Keep as it is").clicked() {
                            self.memory.editing = None;
                        }
                    });
                } else {
                    ui.horizontal(|ui| {
                        if r["current"] == true && ui.add_enabled(enabled, egui::Button::new("Correct")).clicked() {
                            self.memory.editing = Some((id.clone(), text(r, "value").to_string()));
                        }
                        if self.memory.confirming.as_ref() == Some(&id) {
                            if ui.add_enabled(enabled, egui::Button::new("Confirm forget")).clicked() {
                                ask = Some(("forget", id.clone(), None));
                                self.memory.confirming = None;
                            }
                            if ui.button("Keep").clicked() {
                                self.memory.confirming = None;
                            }
                        } else if ui.add_enabled(enabled, egui::Button::new("Forget")).clicked() {
                            self.memory.confirming = Some(id.clone());
                        }
                    });
                }
                ui.separator();
            }
        });
        if let Some((verb, id, value)) = ask {
            self.memory_command(verb, &id, value);
        }
    }

    /// Notifications and what is scheduled, above the task list.
    pub(super) fn scheduled_section(&mut self, ui: &mut egui::Ui) {
        let t = self.shell.theme.tokens();
        let data = self.memory.data.clone();
        let (notices, jobs) = (list(&data, "notices"), list(&data, "jobs"));
        if notices.is_empty() && jobs.is_empty() {
            return;
        }
        let enabled = !self.memory.busy;
        let mut ask: Option<(&str, String)> = None;
        // Room is left for the task list only when there is one.
        let height = if self.tasks.list.is_empty() {
            (ui.available_height() - 60.0).max(120.0)
        } else {
            260.0
        };
        egui::ScrollArea::vertical()
            .id_salt("scheduled")
            .max_height(height)
            .auto_shrink([false, true])
            .show(ui, |ui| {
                if !notices.is_empty() {
                    section(ui, "Notifications");
                    for n in notices {
                        ui.label(text(n, "text"));
                        ui.horizontal(|ui| {
                            shell::caption(ui, day(n, "at_ms"), t);
                            for (label, verb) in
                                [("Dismiss", "dismiss"), ("Snooze 1 hour", "snooze")]
                            {
                                if ui.add_enabled(enabled, egui::Button::new(label)).clicked() {
                                    ask = Some((verb, text(n, "id").into()));
                                }
                            }
                        });
                    }
                }
                if !jobs.is_empty() {
                    section(ui, "Scheduled");
                    for j in jobs {
                        ui.label(text(j, "say"));
                        let mut about = text(j, "state").to_string();
                        if !day(j, "last_ms").is_empty() {
                            about.push_str(&format!(
                                " \u{00b7} last {}: {}",
                                day(j, "last_ms"),
                                text(j, "last_outcome")
                            ));
                        }
                        ui.horizontal(|ui| {
                            shell::caption(ui, about, t);
                            if j["open"] != true {
                                return;
                            }
                            let (label, verb) = if text(j, "state") == "paused" {
                                ("Resume", "resume")
                            } else {
                                ("Pause", "pause")
                            };
                            for (label, verb) in [(label, verb), ("Cancel", "cancel")] {
                                if ui.add_enabled(enabled, egui::Button::new(label)).clicked() {
                                    ask = Some((verb, text(j, "id").into()));
                                }
                            }
                        });
                    }
                }
            });
        if let Some(said) = &self.memory.said {
            shell::caption(ui, said.clone(), t);
        }
        ui.separator();
        if let Some((verb, id)) = ask {
            self.memory_command(verb, &id, None);
        }
    }
}
