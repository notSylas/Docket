//! The Tasks view: what the service says its long-running tasks are doing. The window keeps only the last reply and which
//! task is open; every change is asked of the service, and approval stays in the Actions panel.

use super::*;
use crate::kernel_client::WorkTask;
use std::time::Duration;

/// How often the list is read while the view is open, and otherwise (for the waiting mark on its entry).
const OPEN_EVERY: Duration = Duration::from_secs(1);
const CLOSED_EVERY: Duration = Duration::from_secs(5);

#[derive(Default)]
pub(super) struct TasksState {
    pub(super) list: Vec<WorkTask>,
    pub(super) selected: Option<String>,
    /// When the list was last asked for, and whether that reply is still due.
    read: Option<Instant>,
    reading: bool,
    /// A button press is on its way: the buttons stay disabled.
    pub(super) busy: bool,
    /// What the service said about the last button press.
    said: Option<String>,
    problem: Option<String>,
}

/// Local date and time, to the second.
fn when(ms: u64) -> String {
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
        "{}-{:02}-{:02} {:02}:{:02}:{:02}",
        tm.tm_year + 1900,
        tm.tm_mon + 1,
        tm.tm_mday,
        tm.tm_hour,
        tm.tm_min,
        tm.tm_sec
    )
}

fn status_color(state: &str, t: Tokens) -> egui::Color32 {
    match state {
        "completed" => t.success,
        "waiting_clarification" | "waiting_approval" | "interrupted" | "outcome_unknown" => {
            t.warning
        }
        "failed" => t.danger,
        _ => t.secondary,
    }
}

fn section(ui: &mut egui::Ui, title: &str) {
    ui.add_space(12.0);
    ui.label(RichText::new(title).size(13.0).strong());
}

impl DocketApp {
    /// Runs every frame. The view exists on the same condition as the Actions panel.
    pub(super) fn tasks_tick(&mut self, ctx: &egui::Context) {
        if self.actions.is_none() {
            self.tasks = TasksState::default();
            self.shell.tasks = None;
            if self.shell.destination == Destination::Tasks {
                self.shell.destination = Destination::Assistant;
            }
            return;
        }
        self.shell.tasks = Some(self.tasks.list.iter().filter(|t| t.needs_you()).count());
        let every = if self.shell.destination == Destination::Tasks {
            OPEN_EVERY
        } else {
            CLOSED_EVERY
        };
        if !self.tasks.reading && self.tasks.read.is_none_or(|at| at.elapsed() >= every) {
            self.tasks.read = Some(Instant::now());
            self.tasks.reading = true;
            self.backend.work(None);
        }
        ctx.request_repaint_after(every);
    }

    pub(super) fn apply_work(
        &mut self,
        result: Result<(Vec<WorkTask>, Option<String>), String>,
        commanded: bool,
    ) {
        if commanded {
            self.tasks.busy = false;
        } else {
            self.tasks.reading = false;
        }
        match result {
            Ok((list, said)) => {
                self.tasks.list = list;
                self.tasks.problem = None;
                if commanded {
                    self.tasks.said = said;
                }
            }
            Err(why) => self.tasks.problem = Some(why),
        }
    }

    fn task_command(&mut self, id: String, verb: String) {
        if !std::mem::replace(&mut self.tasks.busy, true) {
            self.tasks.said = None;
            self.backend.work(Some((id, verb)));
        }
    }

    pub(super) fn tasks_view(&mut self, ui: &mut egui::Ui) {
        let t = self.shell.theme.tokens();
        if let Some(problem) = &self.tasks.problem {
            ui.label(
                RichText::new(format!("{problem} What is shown may be out of date."))
                    .color(t.danger),
            );
        }
        let t = self.shell.theme.tokens();
        self.scheduled_section(ui);
        if self.tasks.list.is_empty() {
            shell::caption(ui, "No tasks yet. Longer requests made in the conversation appear here and stay as history.", t);
            return;
        }
        if ui.available_width() >= 640.0 {
            egui::Panel::left("task-list")
                .resizable(false)
                .exact_size(260.0)
                .frame(egui::Frame::new())
                .show(ui, |ui| {
                    egui::ScrollArea::vertical()
                        .id_salt("task-list")
                        .auto_shrink([false, false])
                        .show(ui, |ui| self.task_list(ui, t));
                });
            egui::CentralPanel::default()
                .frame(egui::Frame::new().inner_margin(egui::Margin {
                    left: 20,
                    ..Default::default()
                }))
                .show(ui, |ui| {
                    egui::ScrollArea::vertical()
                        .id_salt("task-detail")
                        .auto_shrink([false, false])
                        .show(ui, |ui| self.task_detail(ui, t));
                });
        } else {
            egui::ScrollArea::vertical()
                .id_salt("task-narrow")
                .auto_shrink([false, false])
                .show(ui, |ui| {
                    if self.tasks.selected.is_some() {
                        if ui.button("All tasks").clicked() {
                            self.tasks.selected = None;
                        }
                        self.task_detail(ui, t);
                    } else {
                        self.task_list(ui, t);
                    }
                });
        }
    }

    fn task_list(&mut self, ui: &mut egui::Ui, t: Tokens) {
        for task in &self.tasks.list {
            let open = self.tasks.selected.as_ref() == Some(&task.id);
            if ui
                .selectable_label(
                    open,
                    RichText::new(format!("{}. {}", task.number, task.title)).strong(),
                )
                .clicked()
            {
                self.tasks.selected = Some(task.id.clone());
                self.tasks.said = None;
            }
            ui.add(egui::Label::new(RichText::new(&task.goal).size(13.0)).truncate());
            ui.label(
                RichText::new(&task.status)
                    .size(13.0)
                    .color(status_color(&task.state, t)),
            );
            ui.separator();
        }
    }

    fn task_detail(&mut self, ui: &mut egui::Ui, t: Tokens) {
        let Some(task) = self
            .tasks
            .list
            .iter()
            .find(|x| Some(&x.id) == self.tasks.selected.as_ref())
            .cloned()
        else {
            shell::caption(ui, "Select a task to see its steps and result.", t);
            return;
        };
        ui.heading(format!("{}. {}", task.number, task.title));
        ui.label(RichText::new(&task.status).color(status_color(&task.state, t)));
        section(ui, "Requested");
        ui.label(&task.goal);
        let enabled = !self.tasks.busy;
        let mut verb = None;
        if !task.choices.is_empty() {
            section(ui, "It is asking which one you mean");
            ui.horizontal_wrapped(|ui| {
                for (at, label) in task.choices.iter().enumerate() {
                    if ui.add_enabled(enabled, egui::Button::new(label)).clicked() {
                        verb = Some(format!("answer-{at}"));
                    }
                }
            });
        }
        if let Some((target, report)) = &task.action {
            section(ui, "Change");
            ui.label(target);
            ui.label(report);
        }
        if task.state == "waiting_approval" && ui.button("Review in Actions").clicked() {
            self.actions_open = true;
            self.backend.actions(None);
            self.shell_command(crate::shell::Command::Assistant, ui.ctx());
        }
        if task.cancel || task.pause || task.resume {
            ui.add_space(8.0);
            ui.horizontal(|ui| {
                for (can, label, name) in [
                    (task.pause, "Pause", "pause"),
                    (task.resume, "Resume", "resume"),
                    (task.cancel, "Cancel task", "cancel"),
                ] {
                    if can && ui.add_enabled(enabled, egui::Button::new(label)).clicked() {
                        verb = Some(name.to_string());
                    }
                }
            });
        }
        if let Some(said) = &self.tasks.said {
            shell::caption(ui, said.clone(), t);
        }
        if !task.error.is_empty() {
            section(ui, "Problem");
            ui.label(RichText::new(&task.error).color(status_color(&task.state, t)));
        }
        if !task.result.is_empty() {
            section(ui, "Result");
            ui.label(&task.result);
        }
        for (title, states) in [
            ("Completed steps", ["done", "done"]),
            ("Pending steps", ["running", "pending"]),
            ("Steps not done", ["failed", "skipped"]),
        ] {
            let steps: Vec<_> = task
                .steps
                .iter()
                .filter(|s| states.contains(&s.1.as_str()))
                .collect();
            if steps.is_empty() {
                continue;
            }
            section(ui, title);
            for (name, state, note) in steps {
                match state.as_str() {
                    "done" | "pending" => ui.label(name),
                    other => ui.label(format!("{name} ({other})")),
                };
                if !note.is_empty() {
                    shell::caption(ui, note.clone(), t);
                }
            }
        }
        if !task.evidence.is_empty() {
            section(ui, "Sources used");
            for name in &task.evidence {
                ui.label(name);
            }
        }
        section(ui, "History");
        shell::caption(ui, format!("Created {}", when(task.created_ms)), t);
        shell::caption(ui, format!("Last updated {}", when(task.updated_ms)), t);
        if let Some(verb) = verb {
            self.task_command(task.id, verb);
        }
    }
}
