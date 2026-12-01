//! Desktop views. Real requests stay in the unchanged backend transport;
//! `--demo` uses only explicit in-memory fixtures and never constructs it.
use crate::backend::{Backend, Event};
use crate::model::{self, Connection, Message, Pending, Segment};
use crate::shell::{self, caption, notice, primary, section, Destination, Layout};
use crate::theme::{Theme, Tokens};
use docket_proto::api::{AskResult, Citation, Phase, SourceInfo, WorkerState};
use docket_proto::status::{Readiness, SourceCounts};
use eframe::egui::{self, RichText};
use std::path::PathBuf;
use std::time::{Duration, Instant};

#[derive(Clone)]
struct Evidence {
    citation: Citation,
    number: usize,
    return_focus: egui::Id,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Command {
    Assistant,
    Library,
    FocusQuestion,
    Theme,
    Settings,
    CloseEvidence,
    Stop,
    DemoAnswer,
    DemoEmpty,
    DemoSlow,
    DemoError,
    DemoNewQuestion,
    DemoUnavailable,
    DemoAbstain,
}

impl Command {
    fn label(self) -> &'static str {
        match self {
            Self::Assistant => "Go to Assistant",
            Self::Library => "Go to Library",
            Self::FocusQuestion => "Focus question composer",
            Self::Theme => "Switch dark / light theme",
            Self::Settings => "Open Settings",
            Self::CloseEvidence => "Close evidence inspector",
            Self::Stop => "Stop current question",
            Self::DemoAnswer => "Demo: restore sample answer",
            Self::DemoEmpty => "Demo: empty workspace",
            Self::DemoSlow => "Demo: simulate a slow response",
            Self::DemoError => "Demo: show an answer failure",
            Self::DemoNewQuestion => "Demo: empty conversation",
            Self::DemoUnavailable => "Demo: evidence unavailable",
            Self::DemoAbstain => "Demo: insufficient evidence",
        }
    }
    fn hint(self) -> &'static str {
        match self {
            Self::Assistant => "Ctrl 1",
            Self::Library => "Ctrl 2",
            Self::Theme => "Ctrl Shift T",
            Self::Stop => "Ctrl Shift X",
            _ => "",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum ComposerState {
    Ready,
    EmptyLibrary,
    Unavailable,
    Busy,
    Streaming,
    Cancelling,
    Cancelled,
}

pub struct DocketApp {
    backend: Option<Backend>,
    conn: Connection,
    sources: Vec<SourceInfo>,
    sources_note: String,
    sources_received: Option<Instant>,
    scope: Option<String>,
    input: String,
    request_scope: Option<String>,
    question_scopes: std::collections::BTreeMap<usize, String>,
    messages: Vec<Message>,
    asking: Option<(Pending, Instant)>,
    last_latency: Option<f64>,
    evidence: Option<Evidence>,
    focus_input: bool,
    focus_inspector: bool,
    auto_ask: Option<String>,
    theme: Theme,
    destination: Destination,
    selected_source: Option<String>,
    source_filter: String,
    scope_open: bool,
    scope_draft: Option<String>,
    scope_return_focus: Option<egui::Id>,
    palette_open: bool,
    palette_query: String,
    palette_index: usize,
    focus_palette: bool,
    palette_return_focus: Option<egui::Id>,
    help_open: bool,
    source_setup_open: bool,
    settings_open: bool,
    settings_return_focus: Option<egui::Id>,
    demo: bool,
    demo_slow: bool,
}

impl DocketApp {
    pub fn new(cc: &eframe::CreationContext<'_>, socket: Option<PathBuf>, theme: Theme) -> Self {
        Self::from_context(&cc.egui_ctx, socket, theme)
    }

    fn from_context(ctx: &egui::Context, socket: Option<PathBuf>, theme: Theme) -> Self {
        theme.apply(ctx);
        let demo = socket.is_none();
        let backend = socket.map(|socket| {
            let mut b = Backend::new(socket, ctx.clone());
            b.start();
            b
        });
        let mut app = Self {
            backend,
            conn: Connection::default(),
            sources: Vec::new(),
            sources_note: if demo {
                String::new()
            } else {
                "Connecting to the local service…".into()
            },
            sources_received: None,
            scope: None,
            input: String::new(),
            request_scope: None,
            question_scopes: std::collections::BTreeMap::new(),
            messages: Vec::new(),
            asking: None,
            last_latency: None,
            evidence: None,
            focus_input: !demo,
            focus_inspector: false,
            auto_ask: if demo {
                None
            } else {
                std::env::var("DOCKET_APP_AUTOASK")
                    .ok()
                    .filter(|q| !q.trim().is_empty())
            },
            theme,
            destination: Destination::Assistant,
            selected_source: None,
            source_filter: String::new(),
            scope_open: false,
            scope_draft: None,
            scope_return_focus: None,
            palette_open: false,
            palette_query: String::new(),
            palette_index: 0,
            focus_palette: false,
            palette_return_focus: None,
            help_open: false,
            source_setup_open: false,
            settings_open: false,
            settings_return_focus: None,
            demo,
            demo_slow: false,
        };
        if demo {
            app.demo_scene(Command::DemoAnswer);
        }
        app
    }

    fn pump(&mut self, ctx: &egui::Context) {
        loop {
            let ev = self.backend.as_ref().and_then(|b| b.rx.try_recv().ok());
            let Some(ev) = ev else { break };
            match ev {
                Event::Status(s) => self.conn.apply_status(s),
                Event::Sources(Ok(s)) => {
                    // Keep a disappeared scope selected; never silently widen it.
                    self.sources = s;
                    self.sources_note.clear();
                    self.sources_received = Some(Instant::now());
                }
                Event::Sources(Err(e)) => self.sources_note = e,
                Event::Phase(p) => {
                    if let Some((cur, _)) = &mut self.asking {
                        cur.set_phase(p);
                    }
                }
                Event::Delta(t) => {
                    if let Some((cur, _)) = &mut self.asking {
                        cur.push_delta(&t);
                    }
                }
                Event::Answer(r, wall) => {
                    // Stop wins in the UI as well: never publish a racing result.
                    if self.asking.as_ref().is_some_and(|(p, _)| p.stop_requested) {
                        self.messages.push(Message::Cancelled);
                    } else {
                        self.messages.push(Message::Answer {
                            result: *r,
                            wall_s: wall,
                        });
                    }
                    self.asking = None;
                    self.last_latency = Some(wall);
                }
                Event::AskFailed(e) => {
                    self.asking = None;
                    self.messages.push(Message::Error(e));
                }
                Event::TaskStarted(id) => {
                    if let Some((cur, _)) = &mut self.asking {
                        if let Some(target) = cur.set_task(id) {
                            self.cancel_backend(target);
                        }
                    }
                }
                Event::Cancelled => {
                    self.asking = None;
                    self.messages.push(Message::Cancelled);
                }
                Event::StopFailed(e) => {
                    if let Some((cur, _)) = &mut self.asking {
                        cur.stop_failed();
                    }
                    self.conn.note = e;
                }
                Event::DaemonStarted(Err(e)) => self.conn.note = e,
                Event::DaemonStarted(Ok(())) => {}
            }
        }
        if self.auto_ask.is_some() && self.can_ask() {
            self.input = self.auto_ask.take().unwrap_or_default();
            self.submit();
        }
        if self.demo {
            if let Some((p, since)) = &mut self.asking {
                let seconds = since.elapsed().as_secs_f32();
                let end = if self.demo_slow { 22.0 } else { 5.0 };
                p.set_phase(if seconds < 1.0 {
                    Phase::Retrieving
                } else if seconds < 2.0 {
                    Phase::Reading
                } else if seconds > end - 0.5 {
                    Phase::Validating
                } else {
                    Phase::Answering
                });
                if seconds > 2.0 {
                    let text: String = crate::demo::ANSWER
                        .chars()
                        .take(((seconds - 2.0) * 48.0) as usize)
                        .collect();
                    p.text = text;
                }
                if seconds > end {
                    self.messages.push(Message::Answer {
                        result: crate::demo::answer_for(self.request_scope.as_deref()),
                        wall_s: seconds as f64,
                    });
                    self.asking = None;
                }
                ctx.request_repaint_after(Duration::from_millis(80));
            }
        }
    }

    fn can_ask(&self) -> bool {
        ((self.demo && !self.sources.is_empty())
            || (self.conn.service_up
                && self.conn.worker == Some(WorkerState::Up)
                && !self.conn.busy))
            && !(self.sources.is_empty() && (self.demo || self.sources_received.is_some()))
            && self.asking.is_none()
            && model::scope_available(self.scope.as_deref(), &self.sources)
    }

    fn submit(&mut self) {
        if !self.can_ask() || self.input.trim().is_empty() {
            return;
        }
        let q = self.input.trim().to_string();
        self.input.clear();
        self.request_scope = self.scope.clone();
        self.question_scopes
            .insert(self.messages.len(), self.scope_name());
        self.messages.push(Message::User(q.clone()));
        self.asking = Some((Pending::new(), Instant::now()));
        self.evidence = None;
        if let Some(b) = &self.backend {
            b.ask(q, self.scope.clone(), self.conn.tasks_v1);
        }
    }

    fn cancel_backend(&self, target: String) {
        if let Some(b) = &self.backend {
            b.cancel(target);
        }
    }

    fn stop(&mut self) {
        if self.demo {
            if self.asking.take().is_some() {
                self.messages.push(Message::Cancelled);
            }
        } else if let Some((cur, _)) = &mut self.asking {
            if let Some(target) = cur.request_stop() {
                self.cancel_backend(target);
            }
        }
    }

    fn scope_name(&self) -> String {
        match &self.scope {
            None => "All active sources".into(),
            Some(id) => self
                .sources
                .iter()
                .find(|s| &s.id == id)
                .map(|s| s.display_name.clone())
                .unwrap_or_else(|| "Selected source unavailable".into()),
        }
    }

    fn demo_scene(&mut self, scene: Command) {
        if !self.demo {
            return;
        }
        self.sources = crate::demo::sources();
        self.sources_received = Some(Instant::now());
        self.scope = Some("demo-contracts".into());
        self.selected_source = Some("demo-policy".into());
        self.messages.clear();
        self.question_scopes.clear();
        self.request_scope = None;
        self.asking = None;
        self.evidence = None;
        self.input.clear();
        self.demo_slow = false;
        self.destination = Destination::Assistant;
        self.question_scopes.insert(0, self.scope_name());
        match scene {
            Command::DemoEmpty => {
                self.sources.clear();
                self.scope = None;
                self.selected_source = None;
            }
            Command::DemoNewQuestion => {}
            Command::DemoAbstain => {
                self.messages
                    .push(Message::User(crate::demo::QUESTION.into()));
                self.messages.push(Message::Answer {
                    result: crate::demo::answer_for(Some("demo-policy")),
                    wall_s: 0.8,
                });
            }
            Command::DemoUnavailable => {
                let mut result = crate::demo::answer();
                result.citations[0].excerpt.clear();
                let citation = result.citations[0].clone();
                self.messages
                    .push(Message::User(crate::demo::QUESTION.into()));
                self.messages.push(Message::Answer {
                    result,
                    wall_s: 8.4,
                });
                self.evidence = Some(Evidence {
                    citation,
                    number: 1,
                    return_focus: egui::Id::unique("question-input"),
                });
                self.focus_inspector = true;
            }
            Command::DemoError => {
                self.messages
                    .push(Message::User(crate::demo::QUESTION.into()));
                self.messages.push(Message::Error("Simulated connection failure. Your question was not answered. No backend was contacted.".into()));
            }
            Command::DemoSlow => {
                self.demo_slow = true;
                self.input = crate::demo::QUESTION.into();
                self.submit();
            }
            _ => {
                self.messages
                    .push(Message::User(crate::demo::QUESTION.into()));
                self.messages.push(Message::Answer {
                    result: crate::demo::answer(),
                    wall_s: 8.4,
                });
            }
        }
    }

    fn switch_theme(&mut self, ctx: &egui::Context) {
        self.theme = self.theme.other();
        self.theme.apply(ctx);
    }

    fn close_evidence(&mut self, ctx: &egui::Context) {
        if let Some(e) = self.evidence.take() {
            ctx.memory_mut(|m| m.request_focus(e.return_focus));
        }
    }

    fn open_palette(&mut self, ctx: &egui::Context) {
        self.palette_return_focus = ctx.memory(|m| m.focused());
        self.palette_open = true;
        self.focus_palette = true;
        self.palette_index = 0;
        self.palette_query.clear();
    }

    fn close_palette(&mut self, ctx: &egui::Context) {
        self.palette_open = false;
        if let Some(id) = self.palette_return_focus.take() {
            ctx.memory_mut(|m| m.request_focus(id));
        }
    }

    fn run_command(&mut self, cmd: Command, ctx: &egui::Context) {
        self.close_palette(ctx);
        match cmd {
            Command::Assistant => self.destination = Destination::Assistant,
            Command::Library => self.destination = Destination::Library,
            Command::FocusQuestion => {
                self.destination = Destination::Assistant;
                self.focus_input = true;
            }
            Command::Theme => self.switch_theme(ctx),
            Command::Settings => self.open_settings(ctx),
            Command::CloseEvidence => self.close_evidence(ctx),
            Command::Stop => self.stop(),
            scene => self.demo_scene(scene),
        }
    }

    fn open_settings(&mut self, ctx: &egui::Context) {
        self.settings_return_focus = ctx.memory(|m| m.focused());
        self.settings_open = true;
    }

    fn close_settings(&mut self, ctx: &egui::Context) {
        self.settings_open = false;
        if let Some(id) = self.settings_return_focus.take() {
            ctx.memory_mut(|m| m.request_focus(id));
        }
    }

    fn shortcuts(&mut self, ctx: &egui::Context) {
        let pressed = |mods, key| ctx.input_mut(|i| i.consume_key(mods, key));
        if pressed(egui::Modifiers::NONE, egui::Key::Escape) {
            if self.source_setup_open {
                self.source_setup_open = false;
            } else if self.help_open {
                self.help_open = false;
            } else if self.settings_open {
                self.close_settings(ctx);
            } else if self.scope_open {
                self.scope_open = false;
                if let Some(id) = self.scope_return_focus.take() {
                    ctx.memory_mut(|m| m.request_focus(id));
                }
            } else if self.palette_open {
                self.close_palette(ctx);
            } else if self.evidence.is_some() {
                self.close_evidence(ctx);
            }
            return;
        }

        if pressed(egui::Modifiers::CTRL, egui::Key::K) {
            if self.palette_open {
                self.close_palette(ctx);
            } else {
                self.settings_open = false;
                self.source_setup_open = false;
                self.help_open = false;
                self.scope_open = false;
                self.open_palette(ctx);
            }
        }
        if self.palette_open
            || self.scope_open
            || self.help_open
            || self.settings_open
            || self.source_setup_open
        {
            return;
        }
        if pressed(egui::Modifiers::CTRL, egui::Key::Num1) {
            self.destination = Destination::Assistant;
        }
        if pressed(egui::Modifiers::CTRL, egui::Key::Num2) {
            self.destination = Destination::Library;
        }
        if pressed(egui::Modifiers::CTRL | egui::Modifiers::SHIFT, egui::Key::T) {
            self.switch_theme(ctx);
        }
        if pressed(egui::Modifiers::CTRL | egui::Modifiers::SHIFT, egui::Key::X)
            && (self.demo || self.conn.tasks_v1)
        {
            self.stop();
        }
        if pressed(egui::Modifiers::NONE, egui::Key::F1) {
            self.help_open = true;
        }
        if self.evidence.is_some() && pressed(egui::Modifiers::NONE, egui::Key::Escape) {
            self.close_evidence(ctx);
        }
    }

    fn navigation(&mut self, ui: &mut egui::Ui, t: Tokens) {
        ui.add_space(8.0);
        ui.horizontal(|ui| {
            let (r, _) = ui.allocate_exact_size(egui::vec2(30.0, 32.0), egui::Sense::hover());
            ui.painter()
                .rect_filled(r.shrink(1.0), 7, t.surface_secondary);
            shell::icon(ui.painter(), r.center(), shell::Icon::Document, t.accent);
            ui.label(RichText::new("Docket").size(22.0).strong());
        });
        ui.add_space(28.0);
        if shell::row_button(ui, "Commands", "Ctrl K", false, shell::Icon::Search, t).clicked() {
            self.open_palette(ui.ctx());
        }
        ui.add_space(16.0);
        for (dest, icon) in [
            (Destination::Assistant, shell::Icon::Assistant),
            (Destination::Library, shell::Icon::Library),
        ] {
            if shell::row_button(ui, dest.name(), "", self.destination == dest, icon, t).clicked() {
                self.destination = dest;
                self.evidence = None;
            }
        }
        ui.add_space(12.0);
        for (name, icon) in [
            ("Knowledge", shell::Icon::Library),
            ("Investigations", shell::Icon::Search),
            ("Activity", shell::Icon::Document),
        ] {
            shell::planned_row(ui, name, icon, t);
        }
        ui.with_layout(egui::Layout::bottom_up(egui::Align::Min), |ui| {
            if self.demo {
                caption(ui, "Simulated sources & answers", t);
                shell::status(ui, "Demo workspace", t.info);
            } else {
                let up = self.conn.service_up;
                shell::status(
                    ui,
                    if up {
                        "Local service connected"
                    } else {
                        "Service disconnected"
                    },
                    if up { t.secondary } else { t.warning },
                );
            }
            ui.add_space(14.0);
            if shell::row_button(ui, "Settings", "", false, shell::Icon::Settings, t).clicked() {
                self.open_settings(ui.ctx());
            }
            ui.add_space(8.0);
        });
    }

    fn header(&mut self, ui: &mut egui::Ui, layout: Layout, t: Tokens) {
        ui.horizontal(|ui| {
            if !layout.navigation {
                for dest in [Destination::Assistant, Destination::Library] {
                    if ui
                        .selectable_label(self.destination == dest, dest.name())
                        .clicked()
                    {
                        self.destination = dest;
                        self.evidence = None;
                    }
                }
            } else {
                ui.label(RichText::new(self.destination.name()).size(14.0).strong());
                caption(
                    ui,
                    if self.destination == Destination::Assistant {
                        "/  Current conversation"
                    } else {
                        "/  Sources"
                    },
                    t,
                );
            }
            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                if !layout.navigation {
                    if ui.button("Settings").clicked() {
                        self.open_settings(ui.ctx());
                    }
                    if ui
                        .button("Ctrl K")
                        .on_hover_text("Search commands")
                        .clicked()
                    {
                        self.open_palette(ui.ctx());
                    }
                    if self.demo {
                        ui.label(RichText::new("Demo").size(12.0).color(t.info))
                            .on_hover_text("Simulated sources and answers. No backend connected.");
                    } else {
                        ui.label(
                            RichText::new(if self.conn.service_up {
                                "Connected"
                            } else {
                                "Offline"
                            })
                            .size(12.0)
                            .color(t.secondary),
                        );
                    }
                }
            });
        });
    }

    fn scope_picker(&mut self, ctx: &egui::Context, t: Tokens) {
        if !self.scope_open {
            return;
        }
        let mut close = false;
        let modal = egui::Modal::new(egui::Id::unique("scope-picker"))
            .frame(shell::modal_frame(t))
            .show(ctx, |ui| {
                ui.set_width((ctx.content_rect().width() - 80.0).min(460.0));
                ui.heading("Choose question scope");
                caption(
                    ui,
                    "Applies to the next question. Earlier answers keep their original scope.",
                    t,
                );
                shell::scope_choice(ui, &mut self.scope_draft, None, "All active sources", t);
                egui::ScrollArea::vertical()
                    .max_height((ctx.content_rect().height() - 300.0).clamp(80.0, 220.0))
                    .show(ui, |ui| {
                        for s in &self.sources {
                            ui.add_enabled_ui(model::source_ready(s), |ui| {
                                shell::scope_choice(
                                    ui,
                                    &mut self.scope_draft,
                                    Some(s.id.clone()),
                                    &s.display_name,
                                    t,
                                );
                            });
                            caption(ui, model::readiness_label(s), t);
                        }
                    });
                ui.separator();
                ui.horizontal(|ui| {
                    if ui.button("Cancel").clicked() {
                        close = true;
                    }
                    if primary(
                        ui,
                        "Apply scope",
                        model::scope_available(self.scope_draft.as_deref(), &self.sources),
                        t,
                    )
                    .clicked()
                    {
                        self.scope = self.scope_draft.clone();
                        close = true;
                    }
                });
            });
        if close || modal.should_close() {
            self.scope_open = false;
            if let Some(id) = self.scope_return_focus.take() {
                ctx.memory_mut(|m| m.request_focus(id));
            }
        }
    }

    fn composer_state(&self) -> ComposerState {
        if let Some((pending, _)) = &self.asking {
            return if pending.stop_requested {
                ComposerState::Cancelling
            } else {
                ComposerState::Streaming
            };
        }
        if self.sources.is_empty() && (self.demo || self.sources_received.is_some()) {
            return ComposerState::EmptyLibrary;
        }
        if !self.demo && (!self.conn.service_up || self.conn.worker != Some(WorkerState::Up)) {
            return ComposerState::Unavailable;
        }
        if self.conn.busy {
            return ComposerState::Busy;
        }
        if matches!(self.messages.last(), Some(Message::Cancelled)) {
            return ComposerState::Cancelled;
        }
        ComposerState::Ready
    }

    fn composer(&mut self, ui: &mut egui::Ui, t: Tokens) {
        let state = self.composer_state();
        let focused = ui.ctx().memory(|m| m.focused()) == Some(egui::Id::unique("question-input"));
        egui::Panel::bottom("question-composer")
            .frame(
                egui::Frame::new()
                    .fill(t.surface)
                    .stroke(egui::Stroke::new(
                        if focused { 2.0 } else { 1.0 },
                        if focused { t.focus } else { t.control },
                    ))
                    .corner_radius(12)
                    .inner_margin(12),
            )
            .show(ui, |ui| {
                let response = ui.add_sized(
                    [ui.available_width(), 44.0],
                    egui::TextEdit::multiline(&mut self.input)
                        .id(egui::Id::unique("question-input"))
                        .hint_text(
                            if matches!(state, ComposerState::Streaming | ComposerState::Cancelling)
                            {
                                "Draft your next question…"
                            } else {
                                "Ask about your library…"
                            },
                        )
                        .frame(egui::Frame::NONE)
                        .desired_rows(2)
                        .margin(0)
                        .font(egui::TextStyle::Body),
                );
                if self.focus_input {
                    response.request_focus();
                    self.focus_input = false;
                }
                ui.add_space(4.0);
                ui.horizontal_wrapped(|ui| {
                    let hint = match state {
                        ComposerState::Ready => {
                            if self.demo {
                                "Demo · answers use simulated sources"
                            } else {
                                "Enter for a new line"
                            }
                        }
                        ComposerState::EmptyLibrary => "Set up a source to send your question",
                        ComposerState::Unavailable => "Local worker unavailable · draft kept",
                        ComposerState::Busy => "Another question is running · draft kept",
                        ComposerState::Streaming => "Answering · next draft stays editable",
                        ComposerState::Cancelling => "Stop requested · discarding partial text",
                        ComposerState::Cancelled => "Partial text discarded · ask another question",
                    };
                    caption(ui, hint, t);
                    ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                        if self.asking.is_some() && (self.demo || self.conn.tasks_v1) {
                            if ui
                                .add_enabled(
                                    state != ComposerState::Cancelling,
                                    egui::Button::new(
                                        RichText::new(if state == ComposerState::Cancelling {
                                            "Stopping…"
                                        } else {
                                            "Stop · Ctrl Shift X"
                                        })
                                        .color(t.danger),
                                    )
                                    .fill(t.surface_secondary),
                                )
                                .clicked()
                            {
                                self.stop();
                            }
                        } else if primary(
                            ui,
                            "Ask · Ctrl Enter",
                            self.can_ask() && !self.input.trim().is_empty(),
                            t,
                        )
                        .clicked()
                        {
                            self.submit();
                        }
                    });
                });
                if response.has_focus()
                    && ui.input_mut(|i| i.consume_key(egui::Modifiers::CTRL, egui::Key::Enter))
                    && !self.scope_open
                    && !self.palette_open
                    && !self.source_setup_open
                {
                    self.submit();
                }
            });
    }

    fn question_view(&self, ui: &mut egui::Ui, index: usize, question: &str, t: Tokens) {
        let width = (ui.available_width() * 0.92).min(660.0);
        ui.horizontal(|ui| {
            ui.add_space((ui.available_width() - width).max(0.0));
            egui::Frame::new()
                .fill(t.surface_secondary)
                .corner_radius(10)
                .inner_margin(16)
                .show(ui, |ui| {
                    ui.with_layout(egui::Layout::top_down(egui::Align::Min), |ui| {
                        ui.set_width((width - 32.0).max(100.0));
                        ui.horizontal_wrapped(|ui| {
                            ui.label(RichText::new("You").size(13.0).strong());
                            if let Some(scope) = self.question_scopes.get(&index) {
                                caption(ui, scope, t);
                            }
                        });
                        ui.add_space(4.0);
                        ui.add(
                            egui::Label::new(
                                RichText::new(question).size(18.0).line_height(Some(25.0)),
                            )
                            .wrap(),
                        );
                    });
                });
        });
    }

    fn assistant(&mut self, ui: &mut egui::Ui, t: Tokens) {
        ui.horizontal_wrapped(|ui| {
            section(ui, "Ask within", t);
            let response = ui
                .push_id("scope-trigger", |ui| {
                    ui.button(format!("{}  /  Change", self.scope_name()))
                })
                .inner;
            if response.clicked() {
                self.scope_return_focus = Some(response.id);
                self.scope_draft = self.scope.clone();
                self.scope_open = true;
            }
        });
        if !model::scope_available(self.scope.as_deref(), &self.sources) {
            notice(
                ui,
                "Selected source is unavailable",
                "Choose an eligible source explicitly. Your scope has not been widened.",
                t,
            );
        }
        ui.add_space(12.0);
        self.composer(ui, t);
        egui::CentralPanel::default().frame(egui::Frame::NONE).show(ui, |ui| {
            egui::ScrollArea::vertical().id_salt("conversation-polish").stick_to_bottom(true).auto_shrink([false, false]).show(ui, |ui| {
                ui.set_max_width(ui.available_width().min(800.0));
                ui.add_space(12.0);
                if self.messages.is_empty() && self.asking.is_none() {
                    if self.sources.is_empty() && (self.demo || self.sources_received.is_some()) { self.empty_library(ui, t); }
                    else {
                        ui.add_space(32.0);
                        ui.heading("A question is a good place to start.");
                        ui.add_space(8.0);
                        shell::prose(ui, "Ask across your sources, then follow the evidence back to the exact wording.", t);
                        ui.add_space(16.0);
                        if ui.button("Browse Library").clicked() { self.destination = Destination::Library; }
                    }
                }
                let messages = std::mem::take(&mut self.messages);
                for (index, message) in messages.iter().enumerate() {
                    ui.push_id(index, |ui| match message {
                        Message::User(question) => self.question_view(ui, index, question, t),
                        Message::Answer { result, wall_s } => self.answer_view(ui, index, result, *wall_s, t),
                        Message::Cancelled => notice(ui, if self.demo { "Response stopped. Partial text discarded." } else { model::STOPPED_TITLE }, if self.demo { "This was a simulation. No model was running. You can ask another question." } else { model::STOPPED_NOTE }, t),
                        Message::Error(error) => { notice(ui, "Answer unavailable", error, t); caption(ui, "Edit your question or review the local service, then try again.", t); }
                    });
                    ui.add_space(24.0);
                }
                self.messages = messages;
                if let Some((pending, since)) = &self.asking {
                    shell::response_heading(ui, if pending.is_validating() { "Draft · checking citations" } else if self.demo { "Simulated draft" } else { "Draft · citations not checked" }, t);
                    ui.add_space(8.0);
                    shell::status(ui, &format!("{} · {:.0}s", if pending.stop_requested { "Stopping" } else { pending.phase.label() }, since.elapsed().as_secs_f32()), t.info);
                    if pending.is_draft() && !pending.stop_requested { shell::prose(ui, &pending.text, t); }
                    ui.ctx().request_repaint_after(Duration::from_millis(200));
                }
                if !self.conn.note.is_empty() { notice(ui, "Runtime notice", &self.conn.note, t); }
            });
        });
    }

    fn select_evidence(&mut self, citation: &Citation, number: usize, origin: egui::Id) {
        self.evidence = Some(Evidence {
            citation: citation.clone(),
            number,
            return_focus: origin,
        });
        self.focus_inspector = true;
    }

    fn cited_prose(&mut self, ui: &mut egui::Ui, answer: &AskResult, order: &[usize], t: Tokens) {
        for (paragraph_index, paragraph) in answer.answer.split("\n\n").enumerate() {
            let (segments, paragraph_order) = model::layout(paragraph, &answer.citations);
            ui.push_id(("paragraph", paragraph_index), |ui| {
                ui.horizontal_wrapped(|ui| {
                    ui.spacing_mut().item_spacing = egui::vec2(4.0, 2.0);
                    ui.spacing_mut().interact_size.y = 28.0;
                    for segment in segments {
                        match segment {
                            Segment::Text(text) => {
                                ui.add(
                                    egui::Label::new(
                                        RichText::new(text).size(16.0).line_height(Some(24.0)),
                                    )
                                    .selectable(true)
                                    .wrap(),
                                );
                            }
                            Segment::Cite(n) => {
                                let index = paragraph_order[n];
                                let number =
                                    order.iter().position(|i| *i == index).unwrap_or(n) + 1;
                                let citation = &answer.citations[index];
                                let response = ui
                                    .add(
                                        egui::Button::new(
                                            RichText::new(format!("[{number}]"))
                                                .color(t.accent)
                                                .size(13.0),
                                        )
                                        .fill(t.selection),
                                    )
                                    .on_hover_text(format!(
                                        "Open passage: {}",
                                        citation.source_display_name
                                    ));
                                if response.clicked() {
                                    self.select_evidence(citation, number, response.id);
                                }
                            }
                        }
                    }
                });
            });
            ui.add_space(10.0);
        }
    }

    fn answer_view(
        &mut self,
        ui: &mut egui::Ui,
        index: usize,
        result: &AskResult,
        wall_s: f64,
        t: Tokens,
    ) {
        shell::response_heading(
            ui,
            if self.demo {
                "Simulated response"
            } else if result.abstained {
                "Insufficient evidence"
            } else {
                "Library response"
            },
            t,
        );
        ui.add_space(12.0);
        let (_, order) = model::layout(&result.answer, &result.citations);
        if result.abstained {
            shell::prose(ui, &result.answer, t);
            caption(
                ui,
                format!(
                    "Recorded reason: {}",
                    result
                        .abstention_reason
                        .as_deref()
                        .unwrap_or("not recorded")
                ),
                t,
            );
        } else {
            self.cited_prose(ui, result, &order, t);
        }
        if !order.is_empty() {
            ui.add_space(6.0);
            ui.horizontal(|ui| {
                section(ui, &format!("Sources · {}", order.len()), t);
                caption(ui, "Select to inspect the passage", t);
            });
            for (n, index) in order.iter().enumerate() {
                let citation = &result.citations[*index];
                let selected = self
                    .evidence
                    .as_ref()
                    .is_some_and(|e| e.citation.chunk_id == citation.chunk_id);
                let response = ui
                    .push_id(("citation", index, n), |ui| {
                        shell::citation_link(ui, n + 1, &citation.source_display_name, selected, t)
                    })
                    .inner;
                if response.clicked() {
                    self.select_evidence(citation, n + 1, response.id);
                }
            }
        }
        ui.add_space(8.0);
        if ui
            .button(if self.demo {
                "Copy simulated answer"
            } else {
                "Copy answer with sources"
            })
            .clicked()
        {
            let prefix = if self.demo {
                "SIMULATED PROTOTYPE — NOT VERIFIED EVIDENCE\n\n"
            } else {
                ""
            };
            let references = result
                .citations
                .iter()
                .map(|citation| format!("[{}] {}", citation.chunk_id, citation.source_display_name))
                .collect::<Vec<_>>()
                .join("\n");
            let sources = if references.is_empty() {
                String::new()
            } else {
                format!("\n\nSources (passage identifiers):\n{references}")
            };
            ui.ctx()
                .copy_text(format!("{prefix}{}{sources}", result.answer));
        }
        egui::CollapsingHeader::new("Answer details").default_open(false).id_salt(("answer-details-refined", index)).show(ui, |ui| {
            caption(ui, format!("Completed in {wall_s:.1}s"), t);
            caption(ui, if self.demo { "Simulated fixture. No real evidence was retrieved or validated." } else { "Citation resolution establishes source availability at answer time; it does not independently verify every claim." }, t);
            if !result.warning_codes.is_empty() { caption(ui, format!("Recorded warnings: {}", result.warning_codes.join(", ")), t); }
        });
    }

    fn inspector(&mut self, ui: &mut egui::Ui, t: Tokens) {
        let Some(e) = self.evidence.clone() else {
            return;
        };
        ui.horizontal(|ui| {
            ui.label(RichText::new("Evidence").size(14.0).strong());
            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                let close = ui.button("Close  Esc");
                if self.focus_inspector {
                    close.request_focus();
                    self.focus_inspector = false;
                }
                if close.clicked() {
                    self.close_evidence(ui.ctx());
                }
            });
        });
        if self.evidence.is_none() {
            return;
        }
        ui.add_space(20.0);
        egui::ScrollArea::vertical().id_salt("evidence-content").show(ui, |ui| {
            caption(ui, format!("Source {}{}", e.number, if self.demo { " · Simulated" } else { " · Answer-time excerpt" }), t);
            ui.label(RichText::new(&e.citation.source_display_name).size(21.0).strong());
            ui.add_space(12.0);
            if self.demo {
                let (location, version) = crate::demo::metadata(&e.citation.chunk_id);
                caption(ui, location, t); caption(ui, version, t);
            } else {
                caption(ui, "Location not recorded · Version not recorded", t);
            }
            ui.add_space(24.0);
            if e.citation.excerpt.is_empty() {
                notice(ui, "Passage unavailable", "No passage text was supplied. Return to the answer or review Library.", t);
                if ui.button("Review Library").clicked() { self.evidence = None; self.destination = Destination::Library; }
            } else {
                section(ui, "Selected passage", t);
                ui.add_space(8.0);
                let passage = egui::Frame::new().fill(t.evidence).corner_radius(6).inner_margin(16).show(ui, |ui| {
                    shell::prose(ui, &e.citation.excerpt, t);
                });
                let r = passage.response.rect;
                ui.painter().line_segment([r.left_top() + egui::vec2(0.0, 10.0), r.left_bottom() + egui::vec2(0.0, -10.0)], egui::Stroke::new(2.0, t.accent));
                ui.add_space(16.0);
                if ui.button("Copy passage & citation").clicked() {
                    let prefix = if self.demo { "SIMULATED — NOT VERIFIED EVIDENCE\n" } else { "" };
                    ui.ctx().copy_text(format!("{prefix}{}\n\n{} · {}", e.citation.excerpt, e.citation.source_display_name, e.citation.label));
                }
            }
            ui.add_space(24.0);
            egui::CollapsingHeader::new("Source context & availability").show(ui, |ui| {
                caption(ui, "Adjacent passages and page images are not supplied by the current API.", t);
                caption(ui, if self.demo { "Fictional fixture for interface review. No real document or independent claim verification." } else { "This excerpt was supplied with the answer and may be truncated. It is not a live availability check. Source resolution does not independently verify a claim." }, t);
                ui.add(egui::Label::new(RichText::new(&e.citation.chunk_id).monospace()).wrap());
            });
        });
    }

    fn load_sample_library(&mut self) {
        if !self.demo {
            return;
        }
        self.sources = crate::demo::sources();
        self.sources_received = Some(Instant::now());
        self.scope = None;
        self.selected_source = Some("demo-contracts".into());
        self.destination = Destination::Library;
    }

    fn empty_library(&mut self, ui: &mut egui::Ui, t: Tokens) {
        ui.add_space(24.0);
        let (r, _) = ui.allocate_exact_size(egui::vec2(44.0, 44.0), egui::Sense::hover());
        ui.painter().rect_filled(r, 10, t.surface_secondary);
        shell::icon(ui.painter(), r.center(), shell::Icon::Library, t.accent);
        ui.add_space(16.0);
        ui.heading("Make room for what you know.");
        ui.add_space(8.0);
        shell::prose(ui, "Bring your documents into Docket. Ask questions, compare sources, and return to the original passages.", t);
        ui.add_space(20.0);
        for (number, title, note) in [
            (
                "1",
                "Connect a source",
                "Choose a folder of documents you want to understand.",
            ),
            (
                "2",
                "Prepare your library",
                "Index locally and review what is ready to search.",
            ),
            (
                "3",
                "Ask, then inspect",
                "Follow citations back to the exact stored wording.",
            ),
        ] {
            ui.horizontal(|ui| {
                let (r, _) = ui.allocate_exact_size(egui::vec2(28.0, 28.0), egui::Sense::hover());
                ui.painter()
                    .circle_filled(r.center(), 13.0, t.surface_secondary);
                ui.painter().text(
                    r.center(),
                    egui::Align2::CENTER_CENTER,
                    number,
                    egui::FontId::proportional(13.0),
                    t.secondary,
                );
                ui.vertical(|ui| {
                    ui.label(RichText::new(title).strong());
                    caption(ui, note, t);
                });
            });
            ui.add_space(6.0);
        }
        ui.add_space(16.0);
        ui.horizontal_wrapped(|ui| {
            if primary(ui, "Set up your first source", true, t).clicked() {
                self.source_setup_open = true;
            }
            if self.demo && ui.button("Explore sample library").clicked() {
                self.load_sample_library();
            }
        });
        caption(
            ui,
            if self.demo {
                "Demo workspace · no documents connected or read"
            } else {
                "Start with one folder. You can add more sources later."
            },
            t,
        );
    }

    fn source_setup(&mut self, ctx: &egui::Context, t: Tokens) {
        if !self.source_setup_open {
            return;
        }
        let modal = egui::Modal::new(egui::Id::unique("source-setup")).frame(shell::modal_frame(t)).show(ctx, |ui| {
            ui.set_width((ctx.content_rect().width() - 100.0).min(480.0));
            ui.heading("Set up a source");
            egui::ScrollArea::vertical().max_height((ctx.content_rect().height() - 180.0).max(120.0)).show(ui, |ui| {
                caption(ui, "Source setup currently uses the local Docket CLI.", t);
                ui.add_space(12.0);
                ui.label("1. Add a folder"); ui.monospace("docket sources add /path/to/folder");
                ui.label("2. Index that source"); ui.monospace("docket ingest <source-id>");
                ui.label("3. Return to Library and refresh sources.");
                ui.add_space(12.0);
                caption(ui, "These commands are instructions. This window does not run them or change your library.", t);
                if self.demo && ui.button("Explore simulated sample library").clicked() { self.load_sample_library(); self.source_setup_open = false; }
            });
            if ui.button("Done").clicked() { self.source_setup_open = false; }
        });
        if modal.should_close() {
            self.source_setup_open = false;
        }
    }

    fn library(&mut self, ui: &mut egui::Ui, t: Tokens) {
        ui.heading("Library");
        if self.sources.is_empty() && (self.demo || self.sources_received.is_some()) {
            egui::ScrollArea::vertical()
                .id_salt("library-onboarding")
                .show(ui, |ui| {
                    ui.set_max_width(ui.available_width().min(720.0));
                    self.empty_library(ui, t);
                });
            return;
        }
        caption(ui, "Your sources, organized for understanding.", t);
        ui.add_space(14.0);
        ui.horizontal_wrapped(|ui| {
            ui.add(
                egui::TextEdit::singleline(&mut self.source_filter)
                    .hint_text("Find a source…")
                    .frame(shell::input_frame(t))
                    .desired_width(240.0),
            );
            if ui.button("Refresh sources").clicked() {
                if let Some(b) = &self.backend {
                    b.refresh_sources();
                }
            }
            if ui.button("Source setup…").clicked() {
                self.source_setup_open = true;
            }
        });
        if self.demo {
            caption(
                ui,
                format!(
                    "{} simulated sources · no files accessed",
                    self.sources.len()
                ),
                t,
            );
        } else if let Some(since) = self.sources_received {
            caption(
                ui,
                format!(
                    "Source snapshot received {:.0}s ago · refresh to update",
                    since.elapsed().as_secs_f32()
                ),
                t,
            );
        }
        if !self.sources_note.is_empty() {
            notice(ui, "Source status", &self.sources_note, t);
        }
        ui.add_space(16.0);
        if ui.available_width() >= 900.0 {
            egui::Panel::left("library-source-pane")
                .exact_size(300.0)
                .resizable(false)
                .frame(egui::Frame::new().inner_margin(egui::Margin {
                    right: 20,
                    ..Default::default()
                }))
                .show(ui, |ui| self.source_list(ui, t, false));
            egui::CentralPanel::default()
                .frame(egui::Frame::new().inner_margin(egui::Margin { left: 20, ..Default::default() }))
                .show(ui, |ui| {
                    egui::ScrollArea::vertical().id_salt("source-details").show(ui, |ui| {
                        let selected = self.sources.iter().find(|s| Some(s.id.as_str()) == self.selected_source.as_deref()).cloned();
                        if let Some(source) = selected {
                            ui.heading(&source.display_name);
                            caption(ui, model::readiness_label(&source), t);
                            self.source_detail(ui, &source, t);
                        } else {
                            caption(ui, "Select a source to inspect its readiness and processing outcomes.", t);
                        }
                    });
                });
        } else {
            self.source_list(ui, t, true);
        }
    }

    fn source_list(&mut self, ui: &mut egui::Ui, t: Tokens, inline_details: bool) {
        egui::ScrollArea::vertical()
            .id_salt("source-list")
            .auto_shrink([false, false])
            .show(ui, |ui| {
                let query = self.source_filter.to_lowercase();
                let sources = self.sources.clone();
                let mut matches = 0;
                section(ui, "Sources", t);
                ui.add_space(8.0);
                for source in sources
                    .iter()
                    .filter(|s| s.display_name.to_lowercase().contains(&query))
                {
                    matches += 1;
                    let selected = self.selected_source.as_deref() == Some(&source.id);
                    ui.push_id(&source.id, |ui| {
                        let response = shell::row_button(
                            ui,
                            &source.display_name,
                            "",
                            selected,
                            shell::Icon::Document,
                            t,
                        );
                        if response.clicked() {
                            self.selected_source = Some(source.id.clone());
                        }
                        let color = if source.status != "active" {
                            t.secondary
                        } else {
                            match source.readiness {
                                Some(Readiness::Ready) => t.success,
                                Some(Readiness::Failed) => t.danger,
                                Some(Readiness::Partial) => t.warning,
                                Some(Readiness::Indexing) => t.info,
                                _ => t.secondary,
                            }
                        };
                        ui.scope(|ui| {
                            ui.spacing_mut().interact_size.y = 18.0;
                            ui.horizontal_wrapped(|ui| {
                                ui.label(
                                    RichText::new(model::readiness_label(source))
                                        .size(12.0)
                                        .color(color)
                                        .background_color(t.surface_secondary),
                                );
                                caption(ui, model::source_summary(source), t);
                            });
                        });
                        ui.add_space(8.0);
                        if selected && inline_details {
                            egui::Frame::new()
                                .fill(t.surface)
                                .inner_margin(16)
                                .corner_radius(6)
                                .show(ui, |ui| self.source_detail(ui, source, t));
                        }
                    });
                    ui.separator();
                }
                if matches == 0 {
                    notice(
                        ui,
                        if self.sources.is_empty() {
                            "No sources connected"
                        } else {
                            "No matching sources"
                        },
                        if self.sources.is_empty() {
                            "Set up a source with the docket CLI, then refresh Library."
                        } else {
                            "Try a different name or clear the filter."
                        },
                        t,
                    );
                    if !self.source_filter.is_empty() && ui.button("Clear filter").clicked() {
                        self.source_filter.clear();
                    }
                }
            });
    }

    fn source_detail(&mut self, ui: &mut egui::Ui, source: &SourceInfo, t: Tokens) {
        ui.add_space(16.0);
        ui.horizontal_wrapped(|ui| {
            if primary(ui, "Ask about this source", model::source_ready(source), t).clicked() {
                self.scope = Some(source.id.clone());
                self.destination = Destination::Assistant;
                self.focus_input = true;
            }
            let sample = if self.demo && source.id == "demo-contracts" {
                Some(ui.button("View sample passage"))
            } else {
                None
            };
            if let Some(sample) = sample.filter(|r| r.clicked()) {
                self.evidence = Some(Evidence {
                    citation: crate::demo::answer().citations[0].clone(),
                    number: 1,
                    return_focus: sample.id,
                });
                self.focus_inspector = true;
            }
        });
        ui.add_space(24.0);
        ui.label(RichText::new("Search readiness").size(16.0).strong());
        caption(ui, match source.readiness {
            Some(Readiness::Indexing) => "Indexing is in progress. Searchable content appears as it becomes available.",
            Some(Readiness::Partial) => "Some content is ready. Keyword search remains available for partially indexed versions.",
            Some(Readiness::Failed) => "Processing needs attention. Review the recorded outcomes below.",
            Some(Readiness::Empty) => "Files were processed, but no searchable passages were produced.",
            Some(Readiness::Unknown) | None => "No readiness snapshot is available yet.",
            _ => "Readiness is reported separately from source connection status.",
        }, t);
        if let Some(v) = source.counts.as_ref().and_then(|c| c.versions.as_ref()) {
            if v.known {
                if let (Some(ready), Some(total)) = (v.ready, v.total) {
                    ui.add_space(8.0);
                    ui.add(
                        egui::ProgressBar::new(if total > 0 {
                            ready as f32 / total as f32
                        } else {
                            0.0
                        })
                        .fill(t.accent)
                        .desired_height(4.0)
                        .animate(false),
                    );
                    caption(
                        ui,
                        format!("{ready} of {total} current versions fully indexed"),
                        t,
                    );
                }
                if let Some(n) = v.keyword_only.filter(|n| *n > 0) {
                    caption(
                        ui,
                        format!("{n} additional versions available through keyword search."),
                        t,
                    );
                }
                if let Some(n) = v.pending.filter(|n| *n > 0) {
                    caption(ui, format!("{n} versions waiting for indexing."), t);
                }
                if let Some(n) = v.failed.filter(|n| *n > 0) {
                    ui.add_space(12.0);
                    shell::status(
                        ui,
                        &format!("{n} current version needs attention"),
                        t.warning,
                    );
                }
            } else {
                caption(
                    ui,
                    "Processing counts unknown. No complete snapshot supplied.",
                    t,
                );
            }
        } else {
            caption(
                ui,
                "Processing counts unknown. No accounting snapshot supplied.",
                t,
            );
        }
        ui.add_space(20.0);
        egui::CollapsingHeader::new("Processing outcomes").id_salt((&source.id, "processing")).show(ui, |ui| {
            if let Some(counts) = &source.counts { self.counts(ui, counts, t); }
            else { caption(ui, "Failed/skipped history is unknown.", t); }
            ui.add_space(12.0);
            caption(ui, "Only aggregate outcomes are available. Per-file names and details are not supplied by this API.", t);
        });
        egui::CollapsingHeader::new("Source details & diagnostics")
            .id_salt((&source.id, "diagnostics"))
            .show(ui, |ui| {
                caption(ui, &source.path, t);
                caption(
                    ui,
                    format!("Lifecycle: {} · source id: {}", source.status, source.id),
                    t,
                );
                if !source.anomalies.is_empty() {
                    caption(ui, format!("Anomalies: {}", source.anomalies.join(", ")), t);
                }
                if let Some(indexing) = self
                    .conn
                    .health
                    .as_ref()
                    .and_then(|h| h.sections.indexing.as_ref())
                {
                    caption(
                        ui,
                        format!(
                            "Indexing probe: {:?} · {} · producer age {:?} ms · stale {:?}",
                            indexing.state, indexing.code, indexing.age_ms, indexing.stale
                        ),
                        t,
                    );
                }
            });
    }

    fn counts(&self, ui: &mut egui::Ui, counts: &SourceCounts, t: Tokens) {
        ui.add_space(16.0);
        section(ui, "Current evidence versions · one version per file", t);
        if let Some(v) = &counts.versions {
            // Count values are disclosed only when the producer says known.
            let c = |value| model::count(v.known, value);
            ui.horizontal_wrapped(|ui| {
                for (name, value) in [
                    ("Fully indexed", v.ready),
                    ("Keyword only", v.keyword_only),
                    ("Pending", v.pending),
                    ("Failed", v.failed),
                    ("Empty", v.empty_ready),
                ] {
                    ui.vertical(|ui| {
                        ui.label(RichText::new(c(value)).size(23.0));
                        caption(ui, name, t);
                    });
                    ui.add_space(12.0);
                }
            });
            if v.known {
                if let (Some(ready), Some(total)) = (v.ready, v.total) {
                    if total > 0 {
                        ui.add(
                            egui::ProgressBar::new((ready as f32 / total as f32).clamp(0.0, 1.0))
                                .text(format!("{ready} of {total} versions fully indexed")),
                        );
                    }
                }
            }
            caption(
                ui,
                format!(
                    "Total: {} · producer reconciliation: {}",
                    c(v.total),
                    if v.reconciles {
                        "complete within this snapshot"
                    } else {
                        "not established"
                    }
                ),
                t,
            );
            if let Some(reason) = &v.reason {
                caption(ui, format!("Count status: {reason}"), t);
            }
        } else {
            caption(ui, "Version counts: unknown", t);
        }
        if let Some(q) = &counts.queue {
            ui.add_space(14.0);
            section(ui, "Queue rows · separate accounting unit", t);
            caption(
                ui,
                format!(
                    "Queued: {}  /  Running: {}  /  Dead letters: {}",
                    model::count(q.known, q.queued),
                    model::count(q.known, q.running),
                    model::count(q.known, q.dead)
                ),
                t,
            );
        }
        ui.add_space(14.0);
        section(ui, "Latest whole-source job · separate accounting unit", t);
        match &counts.job {
            Some(j) if j.known => {
                caption(
                    ui,
                    format!(
                        "Job state: {} · {} file outcomes",
                        j.status.as_deref().unwrap_or("unknown"),
                        model::count(j.known, j.files)
                    ),
                    t,
                );
                for (title, codes) in [
                    ("Failed", &j.failed_by_code),
                    ("Skipped", &j.skipped_by_code),
                    ("Counted, not listed", &j.counted_only),
                ] {
                    if codes.is_empty() {
                        caption(ui, format!("{title}: no reason counts supplied"), t);
                    }
                    for (code, count) in codes {
                        caption(
                            ui,
                            format!("{title}: {count} · {}", code.replace('_', " ")),
                            t,
                        );
                    }
                }
            }
            Some(j) => {
                caption(
                    ui,
                    format!(
                        "Failed/skipped history unknown · {}",
                        j.reason
                            .as_deref()
                            .unwrap_or("not recorded")
                            .replace('_', " ")
                    ),
                    t,
                );
            }
            None => {
                caption(
                    ui,
                    "Failed/skipped history unknown · no whole-source job supplied",
                    t,
                );
            }
        }
    }

    fn palette(&mut self, ctx: &egui::Context, t: Tokens) {
        if !self.palette_open {
            return;
        }
        let mut execute = None;
        let modal = egui::Modal::new(egui::Id::unique("command-palette"))
            .frame(shell::modal_frame(t))
            .show(ctx, |ui| {
                ui.set_width((ctx.content_rect().width() - 100.0).min(540.0));
                ui.heading("Find a command");
                let edit = ui.add_sized(
                    [ui.available_width(), 38.0],
                    egui::TextEdit::singleline(&mut self.palette_query)
                        .id(egui::Id::unique("palette-input"))
                        .hint_text("Search commands…")
                        .frame(shell::input_frame(t)),
                );
                if self.focus_palette {
                    edit.request_focus();
                    self.focus_palette = false;
                }
                if edit.changed() {
                    self.palette_index = 0;
                }
                let mut commands = vec![
                    Command::Assistant,
                    Command::Library,
                    Command::FocusQuestion,
                    Command::Theme,
                    Command::Settings,
                ];
                if self.evidence.is_some() {
                    commands.push(Command::CloseEvidence);
                }
                if self.asking.is_some() && (self.demo || self.conn.tasks_v1) {
                    commands.push(Command::Stop);
                }
                if self.demo {
                    commands.extend([
                        Command::DemoAnswer,
                        Command::DemoEmpty,
                        Command::DemoSlow,
                        Command::DemoError,
                        Command::DemoNewQuestion,
                        Command::DemoUnavailable,
                        Command::DemoAbstain,
                    ]);
                }
                let query = self.palette_query.trim().to_lowercase();
                commands.retain(|c| c.label().to_lowercase().contains(&query));
                let old_index = self.palette_index;
                if !commands.is_empty() {
                    if ctx.input_mut(|i| i.consume_key(egui::Modifiers::NONE, egui::Key::ArrowDown))
                    {
                        self.palette_index = (self.palette_index + 1) % commands.len();
                    }
                    if ctx.input_mut(|i| i.consume_key(egui::Modifiers::NONE, egui::Key::ArrowUp)) {
                        self.palette_index =
                            (self.palette_index + commands.len() - 1) % commands.len();
                    }
                    self.palette_index = self.palette_index.min(commands.len() - 1);
                    if ctx.input_mut(|i| i.consume_key(egui::Modifiers::NONE, egui::Key::Enter)) {
                        execute = commands.get(self.palette_index).copied();
                    }
                }
                ui.add_space(8.0);
                egui::ScrollArea::vertical()
                    .max_height((ctx.content_rect().height() - 230.0).clamp(120.0, 400.0))
                    .show(ui, |ui| {
                        for (i, command) in commands.iter().enumerate() {
                            let response = ui.add_sized(
                                [ui.available_width(), 38.0],
                                egui::Button::new(command.label())
                                    .right_text(
                                        RichText::new(command.hint()).size(12.0).color(t.secondary),
                                    )
                                    .selected(self.palette_index == i),
                            );
                            if response.clicked() {
                                execute = Some(*command);
                            }
                            if old_index != self.palette_index && i == self.palette_index {
                                response.scroll_to_me(Some(egui::Align::Center));
                            }
                        }
                        if commands.is_empty() {
                            ui.label("No matching commands. Try ‘Library’ or ‘theme’.");
                        }
                    });
                ui.separator();
                caption(
                    ui,
                    "Up/Down Select    Enter Open    Esc Close · local commands only",
                    t,
                );
            });
        if let Some(command) = execute {
            self.run_command(command, ctx);
        } else if modal.should_close() {
            self.close_palette(ctx);
        }
    }

    fn settings(&mut self, ctx: &egui::Context, t: Tokens) {
        if !self.settings_open {
            return;
        }
        let modal = egui::Modal::new(egui::Id::unique("appearance-settings"))
            .frame(shell::modal_frame(t))
            .show(ctx, |ui| {
                ui.set_width((ctx.content_rect().width() - 96.0).min(500.0));
                ui.heading("Settings");
                egui::ScrollArea::vertical()
                    .max_height((ctx.content_rect().height() - 180.0).max(120.0))
                    .show(ui, |ui| {
                        caption(ui, "Appearance", t);
                        ui.add_space(16.0);
                        for theme in [Theme::Obsidian, Theme::Porcelain] {
                            let response = ui.add_sized(
                                [ui.available_width(), 48.0],
                                egui::Button::new(theme.name())
                                    .right_text(if self.theme == theme { "Selected" } else { "" })
                                    .selected(self.theme == theme),
                            );
                            if response.clicked() {
                                self.theme = theme;
                                theme.apply(ctx);
                            }
                        }
                        ui.add_space(16.0);
                        caption(
                            ui,
                            "Theme applies to this window. It is not saved after restart.",
                            t,
                        );
                        ui.separator();
                        if ui.button("Keyboard shortcuts").clicked() {
                            self.help_open = true;
                            self.settings_open = false;
                        }
                        if self.demo {
                            egui::CollapsingHeader::new("Demo scenarios").show(ui, |ui| {
                                caption(
                                    ui,
                                    "Synthetic fixtures only; never connects to a library.",
                                    t,
                                );
                                for command in [
                                    Command::DemoAnswer,
                                    Command::DemoNewQuestion,
                                    Command::DemoEmpty,
                                    Command::DemoSlow,
                                    Command::DemoError,
                                    Command::DemoUnavailable,
                                    Command::DemoAbstain,
                                ] {
                                    if ui.button(command.label()).clicked() {
                                        self.demo_scene(command);
                                        self.settings_open = false;
                                    }
                                }
                            });
                        }
                    });
                if ui.button("Done").clicked() {
                    self.close_settings(ctx);
                }
            });
        if modal.should_close() {
            self.close_settings(ctx);
        }
    }

    fn help(&mut self, ctx: &egui::Context, t: Tokens) {
        if !self.help_open {
            return;
        }
        let modal = egui::Modal::new(egui::Id::unique("keyboard-help")).frame(shell::modal_frame(t)).show(ctx, |ui| {
            ui.set_width((ctx.content_rect().width() - 90.0).min(480.0));
            ui.heading("Working with Docket");
            egui::ScrollArea::vertical().max_height((ctx.content_rect().height() - 180.0).max(120.0)).show(ui, |ui| {
                for text in ["Ctrl K — find a command", "Ctrl 1 / Ctrl 2 — Assistant / Library", "Ctrl Enter — ask; Enter — newline", "Ctrl Shift X — stop current question", "Ctrl Shift T — compare the two themes", "Tab / Shift Tab — move between controls", "Enter / Space — activate a focused button", "Escape — close context; never cancel a question"] { ui.label(text); }
                ui.separator();
                ui.label("Source setup stays on the command line");
                ui.monospace("docket sources add /path/to/folder\ndocket ingest <source-id>");
                caption(ui, "Use your intended library explicitly. This prototype never performs source writes. Demo mode never reads your files.", t);
                caption(ui, "Only Assistant, Library and the contextual Evidence inspector are implemented here. Fonts use the existing egui bundle; screen-reader and IME coverage still need native validation.", t);
            });
            if ui.button("Close").clicked() { self.help_open = false; }
        });
        if modal.should_close() {
            self.help_open = false;
        }
    }
}

impl DocketApp {
    fn render(&mut self, ui: &mut egui::Ui) {
        let ctx = ui.ctx().clone();
        self.pump(&ctx);
        self.shortcuts(&ctx);
        let t = self.theme.tokens();
        let layout = Layout::for_width(ctx.content_rect().width());
        if layout.navigation {
            egui::Panel::left("workspace-navigation")
                .exact_size(shell::NAV_WIDTH)
                .resizable(false)
                .frame(egui::Frame::new().fill(t.nav).inner_margin(16))
                .show(ui, |ui| self.navigation(ui, t));
        }
        egui::Panel::top("workspace-header")
            .frame(
                egui::Frame::new()
                    .fill(t.canvas)
                    .inner_margin(egui::Margin::symmetric(28, 12)),
            )
            .show(ui, |ui| self.header(ui, layout, t));
        let inspect = self.evidence.is_some();
        if inspect && layout.inspector_side {
            egui::Panel::right("evidence-inspector")
                .default_size(shell::INSPECTOR_WIDTH)
                .min_size(340.0)
                .max_size(480.0)
                .resizable(true)
                .frame(egui::Frame::new().fill(t.surface).inner_margin(20))
                .show(ui, |ui| self.inspector(ui, t));
        }
        egui::CentralPanel::default()
            .frame(
                egui::Frame::new()
                    .fill(t.canvas)
                    .inner_margin(if layout.navigation { shell::GUTTER } else { 16 }),
            )
            .show(ui, |ui| {
                if inspect && !layout.inspector_side {
                    self.inspector(ui, t);
                } else {
                    match self.destination {
                        Destination::Assistant => {
                            let rect = ui.available_rect_before_wrap();
                            let width = rect.width().min(800.0);
                            let centered = egui::Rect::from_min_size(
                                egui::pos2(rect.center().x - width / 2.0, rect.top()),
                                egui::vec2(width, rect.height()),
                            );
                            ui.scope_builder(egui::UiBuilder::new().max_rect(centered), |ui| {
                                self.assistant(ui, t)
                            });
                        }
                        Destination::Library => self.library(ui, t),
                    }
                }
            });
        self.scope_picker(&ctx, t);
        self.palette(&ctx, t);
        self.settings(&ctx, t);
        self.source_setup(&ctx, t);
        self.help(&ctx, t);
    }
}

impl eframe::App for DocketApp {
    fn ui(&mut self, ui: &mut egui::Ui, _frame: &mut eframe::Frame) {
        self.render(ui);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn render(app: &mut DocketApp, ctx: &egui::Context, size: [f32; 2], events: Vec<egui::Event>) {
        let input = egui::RawInput {
            screen_rect: Some(egui::Rect::from_min_size(
                egui::Pos2::ZERO,
                egui::vec2(size[0], size[1]),
            )),
            events,
            ..Default::default()
        };
        let mut output = ctx.run_ui(input, |ui| app.render(ui));
        output.textures_delta.clear();
        assert!(!output.shapes.is_empty());
    }

    fn key(key: egui::Key, modifiers: egui::Modifiers) -> egui::Event {
        egui::Event::Key {
            key,
            physical_key: None,
            pressed: true,
            repeat: false,
            modifiers,
        }
    }

    #[test]
    fn demo_keyboard_workflows_never_construct_a_backend_and_preserve_drafts() {
        let ctx = egui::Context::default();
        let mut app = DocketApp::from_context(&ctx, None, Theme::Porcelain);
        assert!(app.backend.is_none());
        app.input = "Unsubmitted draft".into();
        render(
            &mut app,
            &ctx,
            [1440.0, 900.0],
            vec![key(egui::Key::Num2, egui::Modifiers::CTRL)],
        );
        assert_eq!(app.destination, Destination::Library);
        assert_eq!(app.input, "Unsubmitted draft");
        render(
            &mut app,
            &ctx,
            [1440.0, 900.0],
            vec![key(
                egui::Key::T,
                egui::Modifiers::CTRL | egui::Modifiers::SHIFT,
            )],
        );
        assert_eq!(app.theme, Theme::Obsidian);
        assert_eq!(app.input, "Unsubmitted draft");
        render(
            &mut app,
            &ctx,
            [1440.0, 900.0],
            vec![key(egui::Key::K, egui::Modifiers::CTRL)],
        );
        assert!(app.palette_open);
        app.palette_query = "Go to Assistant".into();
        render(
            &mut app,
            &ctx,
            [1440.0, 900.0],
            vec![key(egui::Key::Enter, egui::Modifiers::NONE)],
        );
        assert_eq!(app.destination, Destination::Assistant);
        assert!(!app.palette_open);
        app.demo_scene(Command::DemoSlow);
        assert!(app.asking.is_some());
        render(
            &mut app,
            &ctx,
            [640.0, 420.0],
            vec![key(
                egui::Key::X,
                egui::Modifiers::CTRL | egui::Modifiers::SHIFT,
            )],
        );
        assert!(app.asking.is_none());
        assert!(matches!(app.messages.last(), Some(Message::Cancelled)));
    }

    #[test]
    fn settings_from_palette_and_unavailable_states_keep_demo_isolated() {
        let ctx = egui::Context::default();
        let mut app = DocketApp::from_context(&ctx, None, Theme::Obsidian);
        app.input = "Retain this draft".into();
        app.open_palette(&ctx);
        app.palette_query = "Open Settings".into();
        render(&mut app, &ctx, [640.0, 420.0], vec![]);
        render(
            &mut app,
            &ctx,
            [640.0, 420.0],
            vec![key(egui::Key::Enter, egui::Modifiers::NONE)],
        );
        assert!(app.settings_open);
        assert!(!app.palette_open);
        assert_eq!(app.input, "Retain this draft");
        render(
            &mut app,
            &ctx,
            [640.0, 420.0],
            vec![key(egui::Key::Escape, egui::Modifiers::NONE)],
        );
        assert!(!app.settings_open);
        app.demo_scene(Command::DemoUnavailable);
        render(&mut app, &ctx, [640.0, 420.0], vec![]);
        assert!(app.evidence.as_ref().unwrap().citation.excerpt.is_empty());
        app.demo_scene(Command::DemoAbstain);
        render(&mut app, &ctx, [1440.0, 900.0], vec![]);
        let Some(Message::Answer { result, .. }) = app.messages.last() else {
            panic!("expected abstention")
        };
        assert!(result.abstained);
        assert!(result.citations.is_empty());
        assert!(app.backend.is_none());
    }

    #[test]
    fn onboarding_preserves_a_draft_and_composer_states_follow_the_task() {
        let ctx = egui::Context::default();
        let mut app = DocketApp::from_context(&ctx, None, Theme::Obsidian);
        app.demo_scene(Command::DemoEmpty);
        app.input = "A draft written before connecting a source".into();
        assert_eq!(app.composer_state(), ComposerState::EmptyLibrary);
        assert!(!app.can_ask());
        for theme in [Theme::Obsidian, Theme::Porcelain] {
            app.theme = theme;
            theme.apply(&ctx);
            for size in [[1440.0, 900.0], [640.0, 420.0]] {
                app.destination = Destination::Library;
                render(&mut app, &ctx, size, vec![]);
            }
        }
        app.load_sample_library();
        assert_eq!(app.input, "A draft written before connecting a source");
        assert_eq!(app.composer_state(), ComposerState::Ready);
        app.submit();
        assert_eq!(app.composer_state(), ComposerState::Streaming);
        app.input = "Next draft stays editable".into();
        app.asking.as_mut().unwrap().0.request_stop();
        assert_eq!(app.composer_state(), ComposerState::Cancelling);
        app.stop();
        assert_eq!(app.composer_state(), ComposerState::Cancelled);
        assert_eq!(app.input, "Next draft stays editable");
        assert!(matches!(app.messages.last(), Some(Message::Cancelled)));
        assert!(app.backend.is_none());
    }

    #[test]
    fn selecting_different_evidence_then_escape_keeps_question_scope_and_draft() {
        let ctx = egui::Context::default();
        let mut app = DocketApp::from_context(&ctx, None, Theme::Obsidian);
        let result = crate::demo::answer();
        let first = egui::Id::unique("first-inline-citation");
        let second = egui::Id::unique("second-source-tile");
        app.input = "Keep this draft".into();
        app.select_evidence(&result.citations[0], 1, first);
        render(&mut app, &ctx, [1440.0, 900.0], vec![]);
        app.select_evidence(&result.citations[1], 2, second);
        render(&mut app, &ctx, [640.0, 520.0], vec![]);
        assert_eq!(
            app.evidence.as_ref().unwrap().citation.chunk_id,
            "simulated-02"
        );
        app.close_evidence(&ctx);
        assert_eq!(ctx.memory(|m| m.focused()), Some(second));
        assert!(app.evidence.is_none());
        assert_eq!(app.input, "Keep this draft");
        assert_eq!(app.scope.as_deref(), Some("demo-contracts"));
    }

    #[test]
    fn in_flight_demo_keeps_the_submitted_scope() {
        let ctx = egui::Context::default();
        let mut app = DocketApp::from_context(&ctx, None, Theme::Porcelain);
        app.scope = Some("demo-policy".into());
        app.input = "A scoped question".into();
        app.submit();
        app.scope = Some("demo-contracts".into());
        app.asking.as_mut().unwrap().1 = Instant::now() - Duration::from_secs(30);
        render(&mut app, &ctx, [1440.0, 900.0], vec![]);
        let Some(Message::Answer { result, .. }) = app.messages.last() else {
            panic!("expected completion")
        };
        assert!(result.citations.is_empty());
        assert_eq!(
            app.question_scopes.get(&2).map(String::as_str),
            Some("Operations & policy")
        );
    }

    #[test]
    fn evidence_returns_keyboard_focus_and_renders_in_both_layouts_and_themes() {
        let ctx = egui::Context::default();
        let mut app = DocketApp::from_context(&ctx, None, Theme::Porcelain);
        let origin = egui::Id::unique("citation-origin");
        for theme in [Theme::Porcelain, Theme::Obsidian] {
            app.theme = theme;
            theme.apply(&ctx);
            for size in [[1440.0, 900.0], [1040.0, 720.0], [640.0, 420.0]] {
                app.evidence = Some(Evidence {
                    citation: crate::demo::answer().citations[0].clone(),
                    number: 1,
                    return_focus: origin,
                });
                app.focus_inspector = true;
                render(&mut app, &ctx, size, vec![]);
                assert!(app.evidence.is_some());
            }
        }
        app.close_evidence(&ctx);
        assert!(app.evidence.is_none());
        assert_eq!(ctx.memory(|m| m.focused()), Some(origin));
    }

    #[test]
    fn demo_handles_empty_failure_unknown_counts_and_does_not_widen_scope() {
        let ctx = egui::Context::default();
        let mut app = DocketApp::from_context(&ctx, None, Theme::Porcelain);
        app.scope = Some("no-longer-present".into());
        assert!(!app.can_ask());
        app.input = "keep me".into();
        app.submit();
        assert_eq!(app.input, "keep me");
        app.demo_scene(Command::DemoEmpty);
        render(&mut app, &ctx, [640.0, 420.0], vec![]);
        assert!(app.sources.is_empty());
        assert!(!app.can_ask());
        app.demo_scene(Command::DemoError);
        render(&mut app, &ctx, [640.0, 420.0], vec![]);
        assert!(matches!(app.messages.last(), Some(Message::Error(_))));
        app.destination = Destination::Library;
        app.selected_source = Some("demo-research".into());
        render(&mut app, &ctx, [640.0, 420.0], vec![]);
        assert!(crate::demo::answer_for(Some("demo-policy"))
            .citations
            .is_empty());
        assert!(app.backend.is_none());
    }
}
