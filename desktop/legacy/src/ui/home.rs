//! Home: what Docket can do as it is running now, where its data is, and the first steps. Everything about capabilities
//! comes from the service; the window claims nothing of its own.

use super::*;
use serde_json::Value;
use std::time::Duration;

const EVERY: Duration = Duration::from_secs(5);

#[derive(Default)]
pub(super) struct HomeState {
    pub(super) data: Value,
    read: Option<Instant>,
    reading: bool,
    welcomed: bool,
}

fn section(ui: &mut egui::Ui, title: &str) {
    ui.add_space(16.0);
    ui.label(RichText::new(title).size(15.0).strong());
    ui.add_space(4.0);
}

impl DocketApp {
    pub(super) fn home_tick(&mut self) {
        if self.actions.is_none() {
            self.home = HomeState::default();
            self.shell.home = false;
            if self.shell.destination == Destination::Home {
                self.shell.destination = Destination::Assistant;
            }
            return;
        }
        self.shell.home = true;
        let every = if self.shell.destination == Destination::Home {
            Duration::from_secs(1)
        } else {
            EVERY
        };
        if !self.home.reading && self.home.read.is_none_or(|at| at.elapsed() >= every) {
            self.home.read = Some(Instant::now());
            self.home.reading = true;
            self.backend.about();
        }
    }

    pub(super) fn apply_about(&mut self, result: Result<Value, String>) {
        self.home.reading = false;
        let Ok(data) = result else { return };
        // The first time against this data folder, the window opens here.
        if !std::mem::replace(&mut self.home.welcomed, true) {
            if let Some(mark) = data["data_dir"]
                .as_str()
                .map(|d| std::path::Path::new(d).join("home-seen"))
            {
                if !mark.exists() && std::fs::write(&mark, b"").is_ok() {
                    self.shell.destination = Destination::Home;
                }
            }
        }
        self.home.data = data;
    }

    pub(super) fn home_view(&mut self, ui: &mut egui::Ui) {
        let t = self.shell.theme.tokens();
        let data = self.home.data.clone();
        let readiness = self.readiness();
        let mut go = None;
        egui::ScrollArea::vertical().id_salt("home").auto_shrink([false, false]).show(ui, |ui| {
            ui.set_max_width(ui.available_width().min(960.0));
            ui.heading("Home");
            shell::caption(ui, "Docket runs on this computer. This is an experimental build: use test data.", t);

            section(ui, "Getting started");
            ui.horizontal_wrapped(|ui| {
                ui.label(if readiness.can_ask == Some(true) { "1. The local models are ready." } else { "1. Check that the local models are ready." });
                if components::button_sm(ui, "Open Setup", components::Variant::Outline).clicked() {
                    go = Some(Command::Setup);
                }
            });
            ui.horizontal_wrapped(|ui| {
                ui.label("2. Ask a first question. Answers about your documents quote them.");
                if components::button_sm(ui, "Start a conversation", components::Variant::Outline).clicked() {
                    go = Some(Command::Assistant);
                }
            });
            ui.label("3. Voice is optional. Choose a microphone and speaker in the voice menu, top right, then Start listening.");
            ui.label("4. Nothing is changed without your approval: the exact change is shown first, and you approve or reject it.");
            ui.horizontal_wrapped(|ui| {
                ui.label("5. Nothing is remembered unless you agree to it.");
                if components::button_sm(ui, "Open Memory", components::Variant::Outline).clicked() {
                    go = Some(Command::Memory);
                }
            });

            section(ui, "What is available now");
            for c in data["capabilities"].as_array().into_iter().flatten() {
                let (name, state, note) = (c["name"].as_str().unwrap_or(""), c["state"].as_str().unwrap_or(""), c["note"].as_str().unwrap_or(""));
                let color = match state {
                    "on" => t.success,
                    "simulated" => t.warning,
                    _ => t.secondary,
                };
                ui.horizontal_wrapped(|ui| {
                    components::pill(ui, match state {
                        "on" => "On",
                        "simulated" => "Test data",
                        _ => "Off",
                    }, color, t);
                    ui.label(RichText::new(name).strong());
                    shell::caption(ui, note, t);
                });
            }
            let never: Vec<&str> = data["never"].as_array().into_iter().flatten().filter_map(Value::as_str).collect();
            if !never.is_empty() {
                ui.add_space(4.0);
                shell::caption(ui, format!("Docket does not: {}.", never.join(", ")), t);
            }

            section(ui, "Your data");
            ui.label(format!("Kept on this computer under {}", data["data_dir"].as_str().unwrap_or("(not known yet)")));
            if data["encrypted"].as_bool() == Some(true) {
                ui.label("Conversations, memory, reminders, tasks and action records are encrypted, with the key in your desktop keyring.");
                shell::caption(ui, "Not encrypted: imported documents and their index, and pictures of test applications. Programs running as you can still read the key.", t);
            } else {
                ui.label(RichText::new("Stored without encryption, readable only by your user account.").color(t.warning));
                shell::caption(ui, "Do not keep sensitive information in memory or conversations. Encryption can be switched on when Docket is started.", t);
            }
            let memory = if data["memory_enabled"].as_bool() == Some(false) { "off" } else { "on" };
            ui.label(format!("Memory is {memory}, with {} saved entries. Turning it off does not delete them.", data["saved"].as_u64().unwrap_or(0)));
            shell::caption(ui, "Forgetting deletes Docket's copies. It is not forensic erasure: the disk and any backup may still hold old bytes.", t);
            shell::caption(ui, format!("Model: {}.", data["model"].as_str().unwrap_or("not known yet")), t);
        });
        if let Some(cmd) = go {
            self.shell_command(cmd, ui.ctx());
        }
    }
}
