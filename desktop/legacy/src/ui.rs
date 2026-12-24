use crate::alpha::{Alpha, VoiceTone};
use crate::backend::{Backend, Event};
use crate::components;
use crate::model::{self, Connection, Message, Pending, Segment};
use crate::shell::{self, Command, Destination, Shell};
use crate::status_view::{
    self, AskGate, Chip, SourceView, SourcesState, StatusModel, StatusView, Tone,
};
use crate::theme::{Theme, Tokens};
use crate::thinking_orb::{self, OrbState, ThinkingOrb};
use docket_proto::api::Phase;
use docket_proto::api::{AskResult, Citation, WorkerState};
mod answer;
mod documents;
mod home;
mod import;
mod inspector;
mod library;
mod memory;
mod script;
mod setup;
mod tasks;
use eframe::egui::{self, Color32, RichText};
use inspector::{Inspector, Load};
use std::collections::BTreeMap;
use std::path::PathBuf;
use std::time::Instant;

const SCOPE_UNAVAILABLE: &str =
    "Selected source unavailable. Choose another source or All sources in Library.";

/// Request context captured before dispatch; never follows later UI selection.
#[derive(Debug, Clone, PartialEq, Eq)]
struct SubmittedScope {
    source_id: Option<String>,
    label: String,
    /// Explicit document selection sent with the question (empty = none).
    documents: Vec<String>,
}

/// Acceptance-run hooks for the import flow. Always empty in release builds.
#[derive(Default)]
struct AutoImport {
    paths: Option<Vec<PathBuf>>,
    cancel_after: Option<std::time::Duration>,
    retry_marker: Option<PathBuf>,
    started: Option<Instant>,
    retried: bool,
    /// `DOCKET_APP_AUTOSELECT=name[@source]:name...` (debug builds): select documents once listed.
    select: Option<Vec<String>>,
    /// `DOCKET_APP_AUTOSEARCH=text` (debug builds): put this in the Library search box.
    search: Option<String>,
    /// `DOCKET_APP_AUTOPAGE=n` (debug builds): open this Library page (0-based).
    #[cfg_attr(not(debug_assertions), allow(dead_code))]
    page: Option<u64>,
}

/// Set by the debug screenshot hook once its last frame is written; `render` then closes the window normally.
static QUIT_AFTER_CAPTURE: std::sync::atomic::AtomicBool =
    std::sync::atomic::AtomicBool::new(false);

impl AutoImport {
    #[cfg(debug_assertions)]
    fn from_env() -> Self {
        Self {
            paths: hook_var!("DOCKET_APP_AUTOIMPORT").ok().map(|v| {
                v.split(':')
                    .filter(|p| !p.is_empty())
                    .map(PathBuf::from)
                    .collect()
            }),
            cancel_after: hook_var!("DOCKET_APP_AUTOCANCEL")
                .ok()
                .and_then(|v| v.parse().ok())
                .map(std::time::Duration::from_secs_f64),
            retry_marker: hook_var_os!("DOCKET_APP_AUTORETRY").map(PathBuf::from),
            search: hook_var!("DOCKET_APP_AUTOSEARCH").ok(),
            page: hook_var!("DOCKET_APP_AUTOPAGE")
                .ok()
                .and_then(|v| v.parse().ok()),
            select: hook_var!("DOCKET_APP_AUTOSELECT").ok().map(|v| {
                v.split(':')
                    .filter(|p| !p.is_empty())
                    .map(String::from)
                    .collect()
            }),
            ..Self::default()
        }
    }
    #[cfg(not(debug_assertions))]
    fn from_env() -> Self {
        Self::default()
    }
}

/// Debug-only capture hooks use Docket's own framebuffer, never the desktop.
struct FrameCapture {
    path: PathBuf,
    after: f64,
    frame: usize,
    frames: usize,
}

pub struct DocketApp {
    shell: Shell,
    library: library::LibraryState,
    backend: Backend,
    conn: Connection,
    src: SourcesState,
    status: StatusModel,
    /// Recomputed every frame from `status`.
    view: StatusView,
    epoch: Instant,
    scope: Option<String>,
    /// A successful snapshot invalidated the selection; explicit reselection required.
    scope_invalidated: bool,
    submitted_scopes: BTreeMap<usize, SubmittedScope>,
    answer_tasks: BTreeMap<usize, String>,
    evidence_available: bool,
    inspector: Option<Inspector>,
    input: String,
    messages: Vec<Message>,
    /// What was actually said aloud for a voice answer (message index), shown under its complete visual answer.
    voice_spoken: BTreeMap<usize, Vec<String>>,
    /// Kernel mode: when the conversation list was last asked for.
    kernel_poll: Option<std::time::Instant>,
    /// Stored conversations (alpha gateway): the list, the current one, and a pending delete or rename.
    convs: crate::alpha::ConvState,
    conv_requested: bool,
    voice_note: std::cell::RefCell<Option<String>>,
    voice_report: std::cell::RefCell<Option<String>>,
    conv_search: std::cell::RefCell<String>,
    mics: std::cell::RefCell<Vec<(String, String)>>,
    speakers: std::cell::RefCell<Vec<(String, String)>>,
    conv_delete: std::cell::RefCell<Option<String>>,
    conv_rename: std::cell::RefCell<Option<(String, String)>>,
    asking: Option<(Pending, Instant)>,
    activity_phase: Option<Phase>,
    /// The latest kernel request and what the runtime reported about it.
    task_view: Option<crate::kernel_client::TaskView>,
    /// Kernel path only: which mail is selected, as last reported.
    mail: Option<crate::kernel_client::MailView>,
    mail_note: Option<String>,
    /// Kernel path only: the controlled browser, as last reported. Absent when it is not enabled.
    web: Option<crate::kernel_client::WebView>,
    look_texture: Option<(String, egui::TextureHandle)>,
    /// Kernel path only: the synthetic workspace, when the service has one.
    workspace: Option<crate::kernel_client::WorkspaceView>,
    /// Kernel path only: state-changing actions, when the service has them switched on.
    actions: Option<Vec<crate::kernel_client::ActionView>>,
    actions_read: Option<Instant>,
    actions_open: bool,
    actions_note: Option<String>,
    /// Actions with a decision on its way: their buttons stay disabled.
    deciding: std::collections::HashSet<String>,
    /// Kernel path only: the task list as last fetched, and which task is open.
    tasks: tasks::TasksState,
    memory: memory::MemoryState,
    home: home::HomeState,
    thinking_orb: ThinkingOrb,
    last_latency: Option<f64>,
    alpha: Alpha,
    /// Capability captured for the submitted request, independent of later polls.
    active_tasks: bool,
    stop_error: Option<String>,
    /// The app's own settings (model endpoint), the text being edited, and what the last save said.
    settings: crate::settings::Settings,
    endpoint_edit: String,
    settings_note: Option<(bool, String)>,
    /// (message index, position in that answer's citation numbering)
    open_cite: Option<(usize, usize)>,
    focus_input: bool,
    /// `DOCKET_APP_AUTOASK`: ask once as soon as the service is ready (smoke tests).
    auto_ask: Option<String>,
    /// `DOCKET_APP_AUTOCITE`: open the first citation of the first answer (screenshots, smoke tests).
    auto_cite: bool,
    /// Which citation `DOCKET_APP_AUTOCITE` opens (its numeric value, default the first).
    auto_cite_nth: usize,
    /// Debug capture: `DOCKET_APP_SHOT=file.ppm`, optional `_AFTER` seconds and
    /// `DOCKET_APP_SHOT_FRAMES` (1–300 at 15 fps). Writes only this window, then exits.
    shot: Option<FrameCapture>,
    import: import::ImportFlow,
    import_available: bool,
    docs: documents::DocumentsState,
    documents_available: bool,
    /// Debug builds only (`DOCKET_APP_AUTOIMPORT`, `_AUTOCANCEL`, `_AUTORETRY`): drive the import flow for acceptance runs.
    auto_import: AutoImport,
    /// Debug builds only: `DOCKET_APP_SCRIPT`.
    script: script::Script,
}

/// Only reported phases may select a detailed animation. Pending's default
/// phase is optimistic, so a newly submitted/legacy request stays Working.
fn assistant_activity(phase: Option<Phase>, stopping: bool) -> (OrbState, &'static str) {
    if stopping {
        return (OrbState::Stopped, "Stopping…");
    }
    match phase {
        Some(Phase::Retrieving) => (OrbState::Searching, Phase::Retrieving.label()),
        Some(Phase::Answering) => (OrbState::Generating, Phase::Answering.label()),
        Some(Phase::Reading) => (OrbState::Working, Phase::Reading.label()),
        Some(Phase::Validating) => (OrbState::Working, Phase::Validating.label()),
        Some(Phase::Done) => (OrbState::Completed, Phase::Done.label()),
        None => (OrbState::Working, "Working…"),
    }
}

fn dot(ui: &mut egui::Ui, color: Color32) {
    let (rect, _) = ui.allocate_exact_size(egui::vec2(10.0, 10.0), egui::Sense::hover());
    ui.painter().circle_filled(rect.center(), 4.5, color);
}

fn tone_color(tone: Tone, t: Tokens) -> Color32 {
    match tone {
        Tone::Good => t.success,
        Tone::Info => t.info,
        Tone::Warn => t.warning,
        Tone::Bad => t.danger,
        Tone::Unknown => t.secondary,
    }
}
fn chip_label(chip: &Chip) -> String {
    if chip.stale {
        format!("{}: {} · old", chip.name, chip.value)
    } else {
        chip.display()
    }
}

fn draw_chip(ui: &mut egui::Ui, chip: &Chip, t: Tokens, quiet: bool) {
    // The tone marker is part of the label, so the chip stays one control that wraps as a unit and the
    // state is never conveyed by color alone (the words carry it).
    let label = RichText::new(format!("\u{2022} {}", chip_label(chip)))
        .size(12.0)
        .color(
            if chip.stale || (quiet && matches!(chip.tone, Tone::Good | Tone::Info)) {
                t.secondary
            } else {
                tone_color(chip.tone, t)
            },
        );
    // Each menu is a direct child of the wrapping row, so it moves as one
    // control instead of squeezing its label into the remaining line width.
    ui.menu_button(if chip.stale { label.italics() } else { label }, |ui| {
        ui.set_max_width(320.0);
        // Full age remains available by keyboard/click, not just hover.
        ui.add(egui::Label::new(chip.display()).wrap());
        for line in &chip.tooltip {
            ui.add(egui::Label::new(line).wrap());
        }
    });
}

fn source_details(ui: &mut egui::Ui, sv: &SourceView, old: bool, t: Tokens) {
    let label = |t: &str| {
        let r = RichText::new(t).small();
        if old {
            r.weak()
        } else {
            r
        }
    };
    let readiness = if old {
        format!("Last reported: {}", sv.readiness)
    } else {
        sv.readiness.clone()
    };
    ui.label(label(&readiness).color(if old {
        t.secondary
    } else {
        tone_color(sv.tone, t)
    }));
    for a in &sv.anomalies {
        ui.add(egui::Label::new(RichText::new(a).small().color(t.warning)).wrap());
    }
    match (&sv.counts_line, &sv.legacy_detail) {
        (Some(c), _) => {
            ui.add(egui::Label::new(label(c).weak()).wrap());
        }
        (None, Some(d)) => {
            ui.label(label(d).weak());
        }
        _ => {}
    }
    if let Some(sup) = &sv.superseded {
        ui.add(egui::Label::new(RichText::new(sup).small().weak().italics()).wrap());
    }
    for (title, rows) in [
        ("Skipped by reason", &sv.skipped),
        ("Failed by reason", &sv.failed),
    ] {
        if !rows.is_empty() {
            egui::CollapsingHeader::new(RichText::new(title).small())
                .id_salt((title, &sv.readiness, rows.len()))
                .show(ui, |ui| {
                    for (l, n) in rows {
                        ui.label(RichText::new(format!("{n} · {l}")).small());
                    }
                });
        }
    }
}

/// A plain note when a multi-document comparison may leave out what a selected document says.
fn completeness_note(ui: &mut egui::Ui, result: &AskResult, t: Tokens) {
    let Some(c) = &result.completeness else {
        return;
    };
    let names = |status: &str| {
        c.documents
            .iter()
            .filter(|d| d.status == status)
            .map(|d| d.name.as_str())
            .collect::<Vec<_>>()
            .join(", ")
    };
    match c.status.as_str() {
        "incomplete" => {
            let list = names("incomplete");
            let tail = if list.is_empty() {
                String::new()
            } else {
                format!(" Check {list}.")
            };
            ui.add(
                egui::Label::new(
                    RichText::new(format!(
                        "This comparison may be incomplete: the answer leaves out facts that a selected document contains.{tail}"
                    ))
                    .small()
                    .color(t.warning),
                )
                .wrap(),
            );
        }
        "unverified" => {
            ui.add(
                egui::Label::new(
                    RichText::new("Completeness of this comparison could not be verified.")
                        .small()
                        .weak(),
                )
                .wrap(),
            );
        }
        _ => {}
    }
}

fn answer_meta_lines(ui: &mut egui::Ui, m: &status_view::AnswerMeta, t: Tokens) {
    for w in &m.warnings {
        ui.label(RichText::new(format!("Note: {w}")).small().color(t.warning));
    }
    for t in [&m.coverage, &m.scope_files].into_iter().flatten() {
        ui.label(RichText::new(t).small().weak());
    }
}

impl DocketApp {
    pub fn new(cc: &eframe::CreationContext<'_>, socket: PathBuf) -> Self {
        // Presentation-only start-up overrides for screenshots and smoke tests; never persisted.
        let theme = match hook_var!("DOCKET_APP_THEME").ok().as_deref() {
            Some("porcelain") => Theme::Porcelain,
            Some(_) => Theme::Obsidian,
            None => Theme::load(),
        };
        theme.apply(&cc.egui_ctx);
        let mut shell = Shell::default();
        shell.theme = theme;
        shell.reduced_motion = thinking_orb::load_reduced_motion();
        if hook_var!("DOCKET_APP_VIEW").as_deref() == Ok("library") {
            shell.destination = Destination::Library;
        }
        #[cfg(debug_assertions)]
        if hook_var!("DOCKET_APP_VIEW").as_deref() == Ok("import")
            || hook_var_os!("DOCKET_APP_AUTOIMPORT").is_some()
        {
            shell.destination = Destination::Import;
        }
        let mut backend = Backend::new(socket, cc.egui_ctx.clone());
        backend.start();
        let loaded_settings = crate::settings::path()
            .map(|f| crate::settings::load(&f))
            .unwrap_or_default();
        Self {
            shell,
            library: library::LibraryState::default(),
            backend,
            conn: Connection::default(),
            src: SourcesState::default(),
            status: StatusModel::default(),
            view: StatusModel::default().view(0, false),
            epoch: Instant::now(),
            scope: None,
            scope_invalidated: false,
            submitted_scopes: BTreeMap::new(),
            answer_tasks: BTreeMap::new(),
            evidence_available: false,
            inspector: None,
            input: String::new(),
            messages: Vec::new(),
            voice_spoken: BTreeMap::new(),
            convs: Default::default(),
            kernel_poll: None,
            conv_requested: false,
            voice_note: Default::default(),
            voice_report: Default::default(),
            conv_search: Default::default(),
            mics: Default::default(),
            speakers: Default::default(),
            conv_delete: Default::default(),
            conv_rename: Default::default(),
            asking: None,
            activity_phase: None,
            task_view: None,
            mail: None,
            mail_note: None,
            web: None,
            look_texture: None,
            workspace: None,
            actions: None,
            actions_read: None,
            actions_open: false,
            actions_note: None,
            deciding: Default::default(),
            tasks: Default::default(),
            memory: Default::default(),
            home: Default::default(),
            thinking_orb: ThinkingOrb::default(),
            last_latency: None,
            alpha: Alpha::from_env(),
            active_tasks: false,
            stop_error: None,
            endpoint_edit: loaded_settings.model_endpoint.clone().unwrap_or_default(),
            settings: loaded_settings,
            settings_note: None,
            open_cite: None,
            focus_input: true,
            auto_ask: hook_var!("DOCKET_APP_AUTOASK")
                .ok()
                .filter(|q| !q.trim().is_empty()),
            auto_cite: hook_var!("DOCKET_APP_AUTOCITE").is_ok(),
            auto_cite_nth: hook_var!("DOCKET_APP_AUTOCITE")
                .ok()
                .and_then(|v| v.parse().ok())
                .unwrap_or(0),
            shot: hook_var!("DOCKET_APP_SHOT").ok().map(|p| {
                let after = hook_var!("DOCKET_APP_SHOT_AFTER")
                    .ok()
                    .and_then(|v| v.parse().ok())
                    .unwrap_or(8.0);
                FrameCapture {
                    path: PathBuf::from(p),
                    after,
                    frame: 0,
                    frames: hook_var!("DOCKET_APP_SHOT_FRAMES")
                        .ok()
                        .and_then(|v| v.parse::<usize>().ok())
                        .unwrap_or(1)
                        .clamp(1, 300),
                }
            }),
            import: import::ImportFlow::default(),
            import_available: false,
            docs: documents::DocumentsState::default(),
            documents_available: false,
            auto_import: AutoImport::from_env(),
            script: script::Script::from_env(),
        }
    }

    fn now_ms(&self) -> u64 {
        self.epoch.elapsed().as_millis() as u64
    }

    fn pump(&mut self) {
        let now = self.now_ms();
        while let Ok(ev) = self.backend.rx.try_recv() {
            self.apply_event(ev, now);
        }
        // Process the latest source/status events before any automatic ask.
        if self.auto_ask.is_some() && self.can_ask() && self.auto_import.select.is_none() {
            self.input = self.auto_ask.take().unwrap_or_default();
            self.submit();
        }
    }

    /// `DOCKET_APP_FORCE_EVIDENCE=cached|loading|timeout|revoked|superseded|notfound`:
    /// presentation-only hook for acceptance screenshots. It can only produce
    /// non-verified states, never a successful read, and cancels the real read.
    /// Compiled out of release builds (`debug_assertions` off).
    #[cfg(not(debug_assertions))]
    fn force_evidence_state_for_screenshots(&mut self) {}

    #[cfg(debug_assertions)]
    fn force_evidence_state_for_screenshots(&mut self) {
        use docket_proto::evidence::EvidenceResponse as R;
        let Ok(mode) = hook_var!("DOCKET_APP_FORCE_EVIDENCE") else {
            return;
        };
        let state = match mode.as_str() {
            "cached" => Load::Cached,
            "loading" => Load::Loading,
            "timeout" => Load::Read(Ok(R::Timeout)),
            "revoked" => Load::Read(Ok(R::SourceUnavailable)),
            "superseded" => Load::Read(Ok(R::Superseded)),
            "notfound" => Load::Read(Ok(R::NotFound)),
            _ => return,
        };
        self.backend.invalidate_evidence();
        if let Some(i) = &mut self.inspector {
            i.generation = 0;
            i.state = state;
        }
    }

    fn apply_event(&mut self, ev: Event, now: u64) {
        match ev {
            Event::Evidence { generation, result } => {
                if let Some(i) = &mut self.inspector {
                    if generation == i.generation && matches!(i.state, Load::Loading) {
                        let result = inspector::checked_for(&i.citation, result);
                        let recheck = matches!(
                            result,
                            Ok(docket_proto::evidence::EvidenceResponse::Unsupported
                                | docket_proto::evidence::EvidenceResponse::WorkerUnavailable)
                                | Err(crate::evidence::ReadError::ServiceUnavailable)
                        );
                        i.state = Load::Read(result);
                        if recheck {
                            self.backend.refresh_status();
                        }
                    }
                }
            }
            Event::Status(s) => {
                crate::kernel_client::note_advertised(
                    s.as_ref().ok().map(|s| s.has_capability("kernel.v1")),
                );
                let available = s.as_ref().is_ok_and(|s| s.has_capability("evidence.v1"));
                if self.evidence_available && !available {
                    self.backend.invalidate_evidence();
                    if let Some(i) = &mut self.inspector {
                        if matches!(
                            i.state,
                            Load::Loading
                                | Load::Read(Ok(docket_proto::evidence::EvidenceResponse::Ok(_)))
                        ) {
                            i.state = Load::Cached;
                        }
                        i.generation = 0;
                    }
                }
                self.import_available = s.as_ref().is_ok_and(|s| s.has_capability("import.v1"));
                let docs_cap = s.as_ref().is_ok_and(|s| s.has_capability("documents.v1"));
                if docs_cap && !self.documents_available {
                    self.docs.refresh_due = true;
                }
                self.documents_available = docs_cap;
                self.docs.can_remove = s
                    .as_ref()
                    .is_ok_and(|s| s.has_capability("documents.remove.v1"));
                self.evidence_available = available;
                self.conn.apply_status(s.clone().map_err(|e| e.to_string()));
                self.status.apply(s, now);
            }
            Event::Sources(Ok(s)) => {
                // A failed fetch never invalidates selection; only an observed
                // snapshot can do so. A later reappearance needs explicit consent.
                if let Some(id) = &self.scope {
                    if !s
                        .iter()
                        .any(|source| &source.id == id && source.status == "active")
                    {
                        self.scope_invalidated = true;
                    }
                }
                self.src.apply(Ok(s), now);
                if self.documents_available && self.asking.is_none() {
                    self.docs.refresh_due = true;
                    self.docs.sel_refresh_due = true;
                }
            }
            Event::Sources(Err(_)) => {
                // Transport errors may contain paths or arbitrary messages.
                // SourcesState retains last-good data and supplies safe age text.
                self.src.apply(Err(()), now);
            }
            Event::Conversations(r) => {
                if crate::kernel_client::enabled() && self.mail.is_none() {
                    self.mail = Some(Default::default());
                    self.backend.mail(None, std::time::Duration::ZERO);
                }
                if crate::kernel_client::enabled() {
                    self.backend.web();
                    self.backend.workspace(None);
                    self.backend.actions(None);
                }
                self.apply_conversations(r)
            }
            Event::Web(Ok(view)) => self.web = view.enabled.then_some(view),
            Event::Web(Err(_)) => self.web = None,
            Event::Workspace(Ok(view)) => self.workspace = view.enabled.then_some(view),
            Event::Workspace(Err(_)) => self.workspace = None,
            Event::Actions(Ok((list, refused))) => {
                let had = self
                    .actions
                    .as_ref()
                    .map_or(0, |a| a.iter().filter(|a| a.waiting()).count());
                if let Some(list) = &list {
                    // A new proposal opens the panel; nothing is ever approved by opening it.
                    if list.iter().filter(|a| a.waiting()).count() > had {
                        self.actions_open = true;
                    }
                    for a in list.iter().filter(|a| !a.waiting()) {
                        self.deciding.remove(&a.id);
                    }
                }
                if refused.is_some() {
                    self.deciding.clear();
                }
                self.actions_note = refused;
                self.actions = list;
                self.actions_read = Some(Instant::now());
            }
            Event::Work { result, commanded } => self.apply_work(result, commanded),
            Event::Memory { result, commanded } => self.apply_memory(result, commanded),
            Event::About(result) => self.apply_about(result),
            Event::Actions(Err(why)) => {
                self.deciding.clear();
                self.actions_note = Some(why);
            }
            Event::Mail(Ok(view)) => {
                if view.state == "waiting_for_consent" {
                    self.backend.mail(None, std::time::Duration::from_secs(2));
                }
                self.mail_note = None;
                self.mail = Some(view);
            }
            Event::Mail(Err(why)) => self.mail_note = Some(why),
            Event::Documents(r) => self.docs.apply(r, now),
            Event::DocumentRemoved(r) => self.document_removed(r),
            Event::SelectedDocuments(r) => self.docs.apply_selected(r),
            Event::ImportStarted(Ok(id)) => {
                self.import.stage = import::Stage::Running(id);
            }
            Event::ImportStarted(Err(message)) => {
                self.import.stage = import::Stage::Choose;
                self.import.error = Some(message);
            }
            Event::ImportStatus(Ok(s)) => {
                self.import.poll_in_flight = false;
                if s.state.is_terminal() {
                    self.import.stage = import::Stage::Finished;
                    self.backend.refresh_sources();
                    self.docs.refresh_due = true;
                    self.docs.sel_refresh_due = true;
                }
                self.import.status = Some(s);
            }
            Event::ImportStatus(Err(message)) => self.import.note_poll_failure(message),
            Event::KernelStep(event, data) => {
                if event == "request" {
                    self.task_view = Some(crate::kernel_client::TaskView::new(
                        data["question"].as_str().unwrap_or(""),
                    ));
                } else if let Some(v) = &mut self.task_view {
                    v.apply(&event, &data);
                }
            }
            Event::Phase(p) => {
                if let Some((cur, _)) = &mut self.asking {
                    cur.set_phase(p);
                    self.activity_phase = Some(p);
                }
            }
            Event::Delta(t) => {
                if let Some((cur, _)) = &mut self.asking {
                    cur.push_delta(&t);
                }
            }
            Event::Answer(r, wall) => {
                if self.alpha.is_alpha() {
                    self.backend.conversations(None); // the gateway has stored the turn: refresh titles and counts
                }
                // A result already accepted before Stop is immutable. If Stop
                // won locally, discard this result without inventing a confirmed
                // server cancellation (the server may already have completed).
                if let Some((pending, _)) = self.asking.take() {
                    self.last_latency = Some(wall);
                    if !pending.stop_requested {
                        if let Some(id) = pending.task_id {
                            self.answer_tasks.insert(self.messages.len(), id);
                        }
                    }
                    self.messages.push(if pending.stop_requested {
                        Message::Discarded
                    } else {
                        Message::Answer {
                            result: *r,
                            wall_s: wall,
                        }
                    });
                    self.stop_error = None;
                }
            }
            Event::AskFailed(e) => {
                if self.asking.take().is_some() {
                    self.messages.push(Message::Error(e));
                    self.stop_error = None;
                }
            }
            Event::TaskStarted(id) => {
                if let Some((cur, _)) = &mut self.asking {
                    if let Some(target) = cur.set_task(id) {
                        self.backend.cancel(target);
                    }
                }
            }
            Event::Cancelled => {
                if self.asking.take().is_some() {
                    self.messages.push(Message::Cancelled);
                    self.stop_error = None;
                }
            }
            Event::StopFailed { task_id, message } => {
                if let Some((cur, _)) = &mut self.asking {
                    // Cancel replies run on another thread: a late failure from
                    // the previous task must never reset this task's Stop intent.
                    if cur.task_id.as_deref() == Some(task_id.as_str()) && cur.stop_requested {
                        cur.stop_failed();
                        self.stop_error = Some(message);
                    }
                }
            }
            Event::DaemonStarted(Err(e)) => self.conn.note = e,
            Event::DaemonStarted(Ok(())) => {}
        }
    }

    fn begin_question(&mut self) -> Option<(String, Option<String>)> {
        let q = self.input.trim().to_string();
        if q.is_empty() || !self.can_ask() || self.shell.modal_open() {
            return None;
        }
        let documents = self.docs.selected.clone();
        let submitted = SubmittedScope {
            source_id: if documents.is_empty() {
                self.scope.clone()
            } else {
                None
            },
            label: if documents.is_empty() {
                self.scope
                    .as_ref()
                    .and_then(|id| self.src.list.iter().find(|s| &s.id == id))
                    .map(|s| s.display_name.clone())
                    .unwrap_or_else(|| "All sources".into())
            } else {
                format!(
                    "{} selected document{}: {}",
                    documents.len(),
                    if documents.len() == 1 { "" } else { "s" },
                    documents
                        .iter()
                        .map(|d| self.docs.short_label(d))
                        .collect::<Vec<_>>()
                        .join(", ")
                )
            },
            documents,
        };
        let source_id = submitted.source_id.clone();
        self.submitted_scopes.insert(self.messages.len(), submitted);
        self.input.clear();
        self.messages.push(Message::User(q.clone()));
        self.activity_phase = None;
        self.thinking_orb.reset();
        self.asking = Some((Pending::new(), Instant::now()));
        self.active_tasks = self.conn.tasks_v1;
        self.stop_error = None;
        self.close_inspector();
        Some((q, source_id))
    }

    fn submit(&mut self) {
        let documents = self.docs.selected.clone();
        if let Some((question, scope)) = self.begin_question() {
            // The conversation so far, as the user's own questions and what was answered: typed and spoken turns share it.
            // The engine reads only the questions to resolve "and April?"; an earlier answer is never evidence.
            let history = self.conversation_history();
            self.backend
                .ask(question, scope, documents, self.active_tasks, history);
        }
    }

    /// Earlier question and answer pairs (the question just typed is last in `messages` and excluded).
    fn conversation_history(&self) -> Vec<docket_proto::api::Turn> {
        let earlier = &self.messages[..self.messages.len().saturating_sub(1)];
        let mut turns = Vec::new();
        let mut question: Option<&String> = None;
        for m in earlier {
            match m {
                Message::User(q) => question = Some(q),
                Message::Answer { result, .. }
                    if !result.abstained && status_view::outcome_view(result).is_answer =>
                {
                    if let Some(q) = question.take() {
                        turns.push(docket_proto::api::Turn {
                            question: q.clone(),
                            answer: result.answer.chars().take(4000).collect(),
                        });
                    }
                }
                _ => question = None,
            }
        }
        let skip = turns.len().saturating_sub(6);
        turns.split_off(skip)
    }

    /// The gateway's reply to a conversation command. A different current conversation replaces what is on screen: its stored
    /// turns, nothing from the old one, and nothing the voice companion logged before this moment.
    fn apply_conversations(&mut self, r: Result<serde_json::Value, String>) {
        let Ok(mut state) = r.and_then(|v| crate::alpha::parse_conversations(&v)) else {
            return;
        };
        let kernel = crate::kernel_client::enabled();
        if kernel && !state.has_turns {
            // A cheap poll: something was said elsewhere (voice, terminal) if the stamp moved. Never while asking here,
            // or the question on screen would be replaced before its answer arrived.
            if state.stamp != self.convs.stamp && self.asking.is_none() {
                self.backend.conversations(None);
            }
            (self.convs.list, self.convs.current) = (state.list, state.current);
            return;
        }
        if kernel && self.asking.is_some() {
            return;
        }
        if kernel {
            crate::kernel_client::show(state.current.clone());
            // A task belongs to the conversation it was asked in.
            if self.convs.current.is_some() && state.current != self.convs.current {
                self.task_view = None;
            }
        }
        // The kernel's record is what is shown, so any difference in it replaces the screen.
        let changed = state.has_turns
            && if kernel {
                state.stamp != self.convs.stamp
            } else {
                state.current != self.convs.current || !self.conv_requested_done()
            };
        if changed {
            // An open source passage stays open when the same citation is still in the rebuilt record.
            let open = self.inspector.take();
            self.messages.clear();
            self.voice_spoken.clear();
            self.answer_tasks.clear();
            self.submitted_scopes.clear();
            self.inspector = None;
            self.open_cite = None;
            for (n, (q, result)) in state.turns.iter().enumerate() {
                self.messages.push(Message::User(q.clone()));
                if let Some((said, cut)) = state.spoken.get(n).filter(|(s, _)| !s.is_empty()) {
                    // Reported by the voice runtime at the end of the turn; "stopped early" when playback was interrupted.
                    let mut said = said.clone();
                    if *cut {
                        said.push("(stopped early)".into());
                    }
                    self.voice_spoken.insert(self.messages.len(), said);
                }
                self.messages.push(Message::Answer {
                    result: result.clone(),
                    wall_s: 0.0,
                });
                // The rebuilt answer can still open its citations against the daemon.
                if let Some(Some(task)) = state.tasks.get(n) {
                    self.answer_tasks
                        .insert(self.messages.len() - 1, task.clone());
                }
            }
            if let Some(mut i) = open {
                let still_there = matches!(self.messages.get(i.selection.0), Some(Message::Answer { result, .. })
                    if result.citations.iter().any(|c| c.chunk_id == i.citation.chunk_id && c.source_id == i.citation.source_id));
                if still_there {
                    i.task = self.answer_tasks.get(&i.selection.0).cloned().or(i.task);
                    self.open_cite = Some(i.selection);
                    self.inspector = Some(i);
                }
            }
            self.alpha.skip_voice_log();
        }
        if !state.has_turns {
            state.stamp = self.convs.stamp.clone();
        }
        self.convs = state;
    }

    fn conv_requested_done(&self) -> bool {
        self.convs.current.is_some()
    }

    /// Voice exchanges the companion has finished become ordinary messages: one conversation, typed and spoken.
    fn take_voice_exchanges(&mut self) {
        if crate::kernel_client::enabled() {
            // The voice log drives the live state and captions only. The exchange itself is read from the kernel.
            let spoke = !self.alpha.poll_voice().is_empty();
            let due = self
                .kernel_poll
                .is_none_or(|at| at.elapsed() > std::time::Duration::from_millis(1500));
            if spoke || (due && self.asking.is_none()) {
                self.kernel_poll = Some(std::time::Instant::now());
                let command = if spoke {
                    None
                } else {
                    Some(serde_json::json!({"action": "list"}))
                };
                self.backend.conversations(command);
            }
            return;
        }
        for item in self.alpha.poll_voice() {
            let i = self.messages.len() + 1;
            self.messages.push(Message::User(item.question));
            let wall = item.result.timings.total_s;
            self.last_latency = Some(wall);
            self.voice_spoken.insert(i, item.spoken);
            self.messages.push(Message::Answer {
                result: item.result,
                wall_s: wall,
            });
        }
    }

    fn select_scope(&mut self, id: Option<String>) {
        self.scope = id;
        self.scope_invalidated = false;
    }

    fn scope_unavailable(&self) -> bool {
        self.scope.as_ref().is_some_and(|id| {
            self.scope_invalidated
                || !self
                    .src
                    .list
                    .iter()
                    .any(|s| &s.id == id && s.status == "active")
        })
    }

    fn service_unavailable(&self) -> bool {
        matches!(
            self.status
                .view(self.now_ms(), self.asking.is_some())
                .overall,
            status_view::Overall::Loading
                | status_view::Overall::Unavailable
                | status_view::Overall::Failed
        )
    }

    fn confirmed_empty_library(&self) -> bool {
        let now = self.now_ms();
        self.src.list.is_empty()
            && self.src.age_ms(now).is_some()
            && !self.src.is_old(now)
            && !self.service_unavailable()
            && self.conn.service_up
            && self.conn.worker == Some(WorkerState::Up)
    }

    fn source_message(&self) -> Option<String> {
        let now = self.now_ms();
        if let Some(note) = self.src.note(now, self.asking.is_some()) {
            return Some(note);
        }
        match self.src.age_ms(now) {
            None if self.src.is_old(now) => Some(
                "Could not load sources. No library snapshot is available. Try Refresh.".into(),
            ),
            None if self.service_unavailable() => {
                Some("Sources are unavailable while connecting to the service.".into())
            }
            None => Some("Loading sources. The library has not been reported yet.".into()),
            Some(age) if self.service_unavailable() => Some(format!(
                "Service unavailable. Showing the source list received {}.",
                status_view::fmt_age(age)
            )),
            _ => None,
        }
    }

    /// The Stop button and Escape: stop speaking, and stop the question this window is waiting on.
    fn stop_everything(&mut self) {
        let (_, _, running) = self.alpha.voice_flags();
        if running || self.alpha.owns_voice() {
            self.alpha.voice_command("x");
        }
        self.stop();
    }

    fn stop(&mut self) {
        if !self.active_tasks || self.shell.modal_open() {
            return;
        }
        self.stop_error = None;
        if let Some((cur, _)) = &mut self.asking {
            if let Some(target) = cur.request_stop() {
                self.backend.cancel(target);
            }
        }
    }

    fn ask_gate(&self) -> AskGate {
        // Re-evaluate from the R2a model, including locally elapsed freshness;
        // a cached view from the previous frame is not admission authority.
        let view = self.status.view(self.now_ms(), self.asking.is_some());
        if let AskGate::Disabled(reason) = view.ask {
            return AskGate::Disabled(reason);
        }
        if self.asking.is_some() {
            return AskGate::Disabled(
                "A question is running. Asking is off until it finishes.".into(),
            );
        }
        if !view.v2 && (!self.conn.service_up || self.conn.worker != Some(WorkerState::Up)) {
            return AskGate::Disabled(
                match self.conn.worker {
                    Some(WorkerState::Starting) => {
                        "Asking is off: the answering process is starting."
                    }
                    Some(WorkerState::Down) => {
                        "Asking is off: the answering process is not running."
                    }
                    _ => "Asking is off: the answering process is unavailable.",
                }
                .into(),
            );
        }
        if self.scope_unavailable() && self.docs.selected.is_empty() {
            return AskGate::Disabled(SCOPE_UNAVAILABLE.into());
        }
        if let Some(reason) = self.documents_gate() {
            return AskGate::Disabled(reason);
        }
        // Keep a last-known empty library blocked even after a failed refresh,
        // without treating that old snapshot as first-run onboarding.
        if self.src.list.is_empty() && self.src.age_ms(self.now_ms()).is_some() {
            return AskGate::Disabled(
                if self.confirmed_empty_library() {
                    "Your library is empty. Add a source before asking."
                } else {
                    "The last available source list is empty. Refresh Library before asking."
                }
                .into(),
            );
        }
        AskGate::Enabled
    }

    fn can_ask(&self) -> bool {
        self.ask_gate() == AskGate::Enabled
    }

    fn ask_off_reason(&self) -> Option<String> {
        if self.asking.is_some() {
            return None;
        }
        match self.ask_gate() {
            AskGate::Enabled => None,
            AskGate::Disabled(reason) => Some(reason),
        }
    }

    fn status_line(&self, ui: &mut egui::Ui) {
        let t = self.shell.theme.tokens();
        if self.view.v2 {
            return self.status_bar(ui);
        }
        ui.horizontal_wrapped(|ui| {
            let tone = |ok: bool| if ok { t.secondary } else { t.danger };
            dot(ui, tone(self.conn.service_up));
            ui.label(if self.conn.service_up {
                "Service connected"
            } else {
                "Service not connected"
            });
            ui.separator();
            let worker_up = self.conn.worker == Some(WorkerState::Up);
            dot(ui, tone(worker_up));
            ui.label(match self.conn.worker {
                Some(WorkerState::Up) => "Worker up",
                Some(WorkerState::Starting) => "Worker starting",
                Some(WorkerState::Down) => "Worker down",
                None => "Worker unknown",
            });
            ui.separator();
            let model = if self.conn.model.is_empty() {
                "-"
            } else {
                self.conn.model.as_str()
            };
            ui.label(format!("Model: {model}"));
            ui.separator();
            match self.last_latency {
                Some(s) => ui.label(format!("Last answer: {s:.1} s")),
                None => ui.label("Last answer: -"),
            };
            if !self.conn.note.is_empty() {
                ui.separator();
                ui.label(RichText::new(&self.conn.note).color(t.warning));
            }
        });
    }

    /// Chips with tooltips: one per fact, never one constant "ok".
    /// Conversation switcher (alpha: the gateway stores conversations). Changing is disabled while a question runs, so a late
    /// answer can never land in a conversation it was not asked in.
    fn conversation_menu(&self, ui: &mut egui::Ui, t: Tokens) {
        let (list, current, busy) = (
            self.convs.list.clone(),
            self.convs.current.clone(),
            self.asking.is_some(),
        );
        let title = list
            .iter()
            .find(|c| Some(&c.id) == current.as_ref())
            .map(|c| c.title.clone())
            .unwrap_or_else(|| "Conversation".into());
        let short: String = if title.chars().count() > 28 {
            title.chars().take(27).collect::<String>() + "…"
        } else {
            title
        };
        let mut cmd: Option<serde_json::Value> = None;
        ui.menu_button(format!("Conversation: {short}  (switch)"), |ui| {
            ui.set_min_width(280.0);
            if busy {
                shell::caption(ui, "Stop the current question to change conversation.", t);
            }
            ui.add_enabled_ui(!busy, |ui| {
                if ui.button("New conversation").clicked() {
                    cmd = Some(serde_json::json!({"action": "new"}));
                    ui.close();
                }
                ui.separator();
                {
                    let mut query = self.conv_search.borrow_mut();
                    if ui.add(egui::TextEdit::singleline(&mut *query).hint_text("Search conversations")).changed() {
                        cmd = Some(serde_json::json!({"action": "search", "query": query.clone()}));
                    }
                }
                if list.is_empty() {
                    shell::caption(ui, "No conversation matches.", t);
                }
                for c in &list {
                    let cur = Some(&c.id) == current.as_ref();
                    ui.horizontal(|ui| {
                        let label: String = c.title.chars().take(30).collect();
                        if ui.selectable_label(cur, format!("{label} ({})", c.turns)).clicked() && !cur {
                            cmd = Some(serde_json::json!({"action": "switch", "id": c.id}));
                            ui.close();
                        }
                        // The kernel titles a conversation by its first request; renaming it is not offered there.
                        if !crate::kernel_client::enabled() && ui.small_button("Rename").clicked() {
                            *self.conv_rename.borrow_mut() = Some((c.id.clone(), c.title.clone()));
                        }
                        if ui.small_button("Delete").clicked() {
                            *self.conv_delete.borrow_mut() = Some(c.id.clone());
                        }
                    });
                    if self.conv_delete.borrow().as_deref() == Some(c.id.as_str()) {
                        ui.horizontal(|ui| {
                            ui.label(RichText::new("Delete this conversation for good?").color(t.warning));
                            if ui.small_button("Delete").clicked() {
                                cmd = Some(serde_json::json!({"action": "delete", "id": c.id}));
                                *self.conv_delete.borrow_mut() = None;
                            }
                            if ui.small_button("Keep").clicked() {
                                *self.conv_delete.borrow_mut() = None;
                            }
                        });
                    }
                    let mut editing = self.conv_rename.borrow_mut();
                    if let Some((id, text)) = editing.as_mut().filter(|(id, _)| *id == c.id) {
                        ui.horizontal(|ui| {
                            ui.text_edit_singleline(text);
                            if ui.small_button("Save").clicked() {
                                cmd = Some(serde_json::json!({"action": "rename", "id": id.clone(), "title": text.clone()}));
                            }
                        });
                    }
                }
            });
        });
        if cmd.as_ref().is_some_and(|c| c["action"] == "rename") {
            *self.conv_rename.borrow_mut() = None;
        }
        if let Some(c) = cmd {
            self.backend.conversations(Some(c));
        }
    }

    /// Choose the simulated mailbox or Gmail, and connect or disconnect. Changing either reloads the conversation, so
    /// that nothing erased stays on screen.
    fn mail_menu(&mut self, ui: &mut egui::Ui, t: Tokens) {
        let Some(view) = self
            .mail
            .clone()
            .filter(|v| v.simulated || !v.state.is_empty())
        else {
            return;
        };
        let mut action: Option<(&'static str, serde_json::Value)> = None;
        let menu = ui.menu_button(view.label(), |ui| {
            ui.set_min_width(340.0);
            ui.set_max_width(380.0);
            if view.simulated && ui.radio(!view.gmail_selected, "Simulated mailbox (made-up mail, no account)").clicked() {
                action = Some(("select", serde_json::json!({"provider": "simulated"})));
            }
            let enabled = view.state != "disabled" && !view.state.is_empty();
            if ui.add_enabled(enabled, egui::RadioButton::new(view.gmail_selected, "Gmail, read only")).clicked() {
                action = Some(("select", serde_json::json!({"provider": "gmail"})));
            }
            ui.separator();
            if !enabled {
                shell::caption(ui, "Gmail is off. It needs a test-account client file given when the service starts.", t);
            } else {
                shell::caption(ui, match (view.state.as_str(), &view.account) {
                    ("connected", Some(a)) => format!("Connected: {a}"),
                    ("waiting_for_consent", _) => "Waiting for consent in your browser.".to_string(),
                    _ => "Not connected.".to_string(),
                }, t);
                if view.state == "connected" {
                    if ui.button("Disconnect and erase mail answers").clicked() {
                        action = Some(("disconnect", serde_json::json!({})));
                    }
                } else if ui.button("Connect a Gmail account…").clicked() {
                    action = Some(("connect", serde_json::json!({})));
                }
                shell::caption(ui, view.permission.clone(), t);
                shell::caption(ui, view.retention.clone(), t);
            }
            if let Some(e) = view.error.as_ref().or(self.mail_note.as_ref()) {
                shell::caption(ui, e.clone(), t);
            }
        });
        if std::mem::take(&mut self.script.open_mail) {
            egui::Popup::open_id(ui.ctx(), egui::Popup::default_response_id(&menu.response));
        }
        if let Some(a) = action {
            self.mail_action(a);
        }
    }

    /// The controlled browser. Opening and closing are ordinary requests, so they appear in the conversation, run as
    /// tasks and can be stopped like anything else.
    fn web_menu(&mut self, ui: &mut egui::Ui, t: Tokens) {
        let Some(view) = self.web.clone() else { return };
        // The picture is uploaded once for each new look.
        let texture = view
            .look
            .as_ref()
            .map(|look| {
                if self
                    .look_texture
                    .as_ref()
                    .is_none_or(|(id, _)| *id != look.id)
                {
                    let image = egui::ColorImage::from_rgba_unmultiplied(look.size, &look.rgba);
                    self.look_texture = Some((
                        look.id.clone(),
                        ui.ctx()
                            .load_texture("look", image, egui::TextureOptions::LINEAR),
                    ));
                }
                self.look_texture.as_ref().map(|(_, t)| t.clone())
            })
            .flatten();
        let mut ask: Option<&str> = None;
        let can = self.can_ask();
        let menu = ui.menu_button(view.label(), |ui| {
            ui.set_min_width(380.0);
            ui.set_max_width(440.0);
            shell::caption(ui, "An isolated browser over a synthetic test portal. It has no network and cannot see your own browser.".to_string(), t);
            ui.horizontal(|ui| {
                if ui.add_enabled(can && !view.open, egui::Button::new("Open browser")).clicked() {
                    ask = Some("Open the browser.");
                }
                if ui.add_enabled(can && view.open, egui::Button::new("Close browser")).clicked() {
                    ask = Some("Close the browser.");
                }
                if ui.button("Refresh").clicked() {
                    self.backend.web();
                }
            });
            if view.open {
                ui.separator();
                ui.label(RichText::new(&view.title).size(13.0).strong());
                shell::caption(ui, view.url.clone(), t);
                shell::caption(ui, format!("Page reading {} · {} controls · tabs: {}", view.version, view.elements, view.tabs.join(", ")), t);
                if let (Some(look), Some(texture)) = (&view.look, &texture) {
                    let width = ui.available_width().min(420.0);
                    let scale = width / look.size[0] as f32;
                    let shown = egui::vec2(width, look.size[1] as f32 * scale);
                    let picture = ui.add(egui::Image::new((texture.id(), shown)));
                    for [x, y, w, h] in &look.marked {
                        let at = egui::Rect::from_min_size(picture.rect.min + egui::vec2(*x, *y) * scale, egui::vec2(*w, *h) * scale);
                        ui.painter().rect_stroke(at, 2.0, egui::Stroke::new(2.0, egui::Color32::from_rgb(0x16, 0xA3, 0x4A)), egui::StrokeKind::Outside);
                    }
                    let stale = if look.version == view.version { "" } else { " · the page has changed since" };
                    shell::caption(ui, format!("Picture of the test application, reading {}{stale}. {} lines of text read from it.", look.version, look.lines.len()), t);
                    ui.collapsing("Text read from the picture", |ui| {
                        for line in &look.lines {
                            ui.label(line);
                        }
                    });
                }
                for (label, value) in &view.fields {
                    ui.label(format!("{label}: {value}"));
                }
                if view.fields.is_empty() {
                    ui.label(view.text.chars().take(360).collect::<String>());
                }
                if !view.blocked.is_empty() {
                    shell::caption(ui, format!("Blocked from loading: {}", view.blocked.join(", ")), t);
                }
            }
        });
        if std::mem::take(&mut self.script.open_web) {
            egui::Popup::open_id(ui.ctx(), egui::Popup::default_response_id(&menu.response));
        }
        if let Some(said) = ask {
            self.input = said.to_string();
            self.submit();
        }
    }

    /// The synthetic workspace: what is permitted, the files, the registered applications and what is open. Changes are
    /// asked for in the conversation and approved in the Actions panel; here permission can only be taken away.
    fn workspace_menu(&mut self, ui: &mut egui::Ui, t: Tokens) {
        let Some(view) = self.workspace.clone() else {
            return;
        };
        let mut action: Option<(&'static str, serde_json::Value)> = None;
        let mut refresh = false;
        let label = if view.revoked {
            "Workspace: off"
        } else {
            "Workspace"
        };
        let menu = ui.menu_button(label, |ui| {
            ui.set_min_width(380.0);
            ui.set_max_width(440.0);
            shell::caption(
                ui,
                "Made-up scratch files for trying this out. Not your own folders.".to_string(),
                t,
            );
            // Menus justify text, which spreads a path with no spaces letter by letter across the panel.
            ui.with_layout(egui::Layout::top_down(egui::Align::Min), |ui| {
                shell::caption(ui, view.root.clone(), t)
            });
            ui.horizontal(|ui| {
                ui.label(view.permission());
                if ui
                    .add_enabled(!view.revoked, egui::Button::new("Revoke"))
                    .clicked()
                {
                    action = Some(("revoke", serde_json::json!({})));
                }
                refresh = ui.button("Refresh").clicked();
            });
            if !view.files.is_empty() {
                ui.separator();
                egui::ScrollArea::vertical()
                    .max_height(260.0)
                    .show(ui, |ui| {
                        for (path, size, dir) in &view.files {
                            ui.horizontal(|ui| {
                                ui.label(if *dir {
                                    format!("{path}/")
                                } else {
                                    path.clone()
                                });
                                if !*dir {
                                    shell::caption(ui, format!("{size} bytes"), t);
                                }
                            });
                        }
                    });
            }
            if !view.apps.is_empty() {
                ui.separator();
                ui.label(
                    RichText::new("Registered test applications")
                        .size(13.0)
                        .strong(),
                );
                for (name, types) in &view.apps {
                    shell::caption(ui, format!("{name}: {types}"), t);
                }
                for (id, app, path, state) in &view.open {
                    ui.horizontal(|ui| {
                        ui.label(format!("{app}: {path} ({state})"));
                        if state == "running" && ui.small_button("Close").clicked() {
                            action = Some(("close", serde_json::json!({"id": id})));
                        }
                    });
                }
            }
        });
        if std::mem::take(&mut self.script.open_workspace) {
            egui::Popup::open_id(ui.ctx(), egui::Popup::default_response_id(&menu.response));
        }
        if refresh {
            self.backend.workspace(None);
        }
        if let Some(a) = action {
            let revoking = a.0 == "revoke";
            self.backend.workspace(Some(a));
            // What was erased must not stay on screen.
            if revoking && self.asking.is_none() {
                self.close_inspector();
                self.messages.clear();
                self.task_view = None;
                self.tasks.list.clear();
                self.convs.stamp = Default::default();
                self.backend.conversations(None);
                self.backend.actions(None);
            }
        }
    }

    /// The review panel for changes. The only place an approval can be given.
    fn actions_panel(&mut self, ui: &mut egui::Ui, t: Tokens) {
        let Some(list) = self.actions.clone() else {
            return;
        };
        let waiting = list.iter().filter(|a| a.waiting()).count();
        let label = if waiting > 0 {
            format!("Actions: {waiting} waiting")
        } else {
            "Actions".to_string()
        };
        if ui.selectable_label(self.actions_open, label).clicked() {
            self.actions_open = !self.actions_open;
            self.backend.actions(None);
        }
        if !self.actions_open {
            return;
        }
        // Kept current while it is open, for the countdown and for work in progress.
        if self
            .actions_read
            .is_none_or(|at| at.elapsed() > std::time::Duration::from_secs(2))
        {
            self.actions_read = Some(Instant::now());
            self.backend.actions(None);
        }
        ui.ctx()
            .request_repaint_after(std::time::Duration::from_secs(1));
        let since = self
            .actions_read
            .map_or(0, |at| at.elapsed().as_millis() as u64);
        let mut open = true;
        let mut decision: Option<(String, &'static str, String)> = None;
        // As tall as the app window allows, so the buttons under a preview are not cut off.
        let tall = (ui.ctx().content_rect().height() - 150.0).max(300.0);
        egui::Window::new("Actions").open(&mut open).collapsible(false).default_width(520.0).min_height(tall)
            .anchor(egui::Align2::RIGHT_TOP, egui::vec2(-12.0, 80.0)).show(ui.ctx(), |ui| {
            ui.label(RichText::new("Simulated applications only: nothing here sends real mail or touches a real site.").size(12.0).color(t.warning));
            if let Some(note) = &self.actions_note {
                ui.label(RichText::new(format!("Not done: {note}.")).color(t.danger));
            }
            egui::ScrollArea::vertical().max_height(tall - 40.0).auto_shrink([false, false]).show(ui, |ui| {
                if list.is_empty() {
                    shell::caption(ui, "No actions yet. Ask for a change and it will appear here before anything happens.".to_string(), t);
                }
                // Waiting first, then the newest history.
                let mut shown: Vec<&crate::kernel_client::ActionView> = list.iter().rev().collect();
                shown.sort_by_key(|a| !a.waiting());
                for (at, a) in shown.into_iter().enumerate().take(12) {
                    ui.separator();
                    let color = match a.state.as_str() {
                        "succeeded" => t.success,
                        "awaiting_approval" | "outcome_unknown" | "reconciliation_required" => t.warning,
                        "failed" | "denied" | "invalidated" => t.danger,
                        _ => t.secondary,
                    };
                    ui.label(RichText::new(format!("{} · {}", a.badge(), a.target)).strong().color(color));
                    // The full preview for what needs a decision and the newest item; older ones are one line.
                    if a.waiting() || at == 0 {
                        for (k, v) in &a.preview {
                            // Short fields share a line; a message or an explanation gets its own.
                            if v.contains('\n') || v.chars().count() > 48 {
                                shell::caption(ui, k.clone(), t);
                                ui.label(v);
                            } else {
                                ui.horizontal(|ui| {
                                    shell::caption(ui, k.clone(), t);
                                    ui.label(v);
                                });
                            }
                        }
                    }
                    ui.label(&a.report);
                    let busy = self.deciding.contains(&a.id);
                    ui.horizontal(|ui| {
                        if a.waiting() {
                            let left = a.expires_in_ms.saturating_sub(since) / 1000;
                            if ui.add_enabled(!busy && left > 0, egui::Button::new("Approve")).clicked() {
                                decision = Some((a.id.clone(), "approve", a.digest.clone()));
                            }
                            if ui.add_enabled(!busy, egui::Button::new("Reject")).clicked() {
                                decision = Some((a.id.clone(), "reject", a.digest.clone()));
                            }
                            shell::caption(ui, format!("Expires in {left} s"), t);
                        }
                        if matches!(a.state.as_str(), "executing" | "verifying") && ui.button("Cancel").clicked() {
                            decision = Some((a.id.clone(), "cancel", a.digest.clone()));
                        }
                        if matches!(a.state.as_str(), "outcome_unknown" | "reconciliation_required") && ui.add_enabled(!busy, egui::Button::new("Check what happened")).clicked() {
                            decision = Some((a.id.clone(), "reconcile", a.digest.clone()));
                        }
                    });
                }
            });
        });
        self.actions_open = open;
        if let Some(d) = decision {
            self.decide(d);
        }
    }

    fn decide(&mut self, decision: (String, &'static str, String)) {
        if decision.1 != "cancel" && !self.deciding.insert(decision.0.clone()) {
            return;
        }
        self.backend.actions(Some(decision));
    }

    fn mail_action(&mut self, action: (&'static str, serde_json::Value)) {
        let reload = action.0 != "connect";
        self.backend.mail(Some(action), std::time::Duration::ZERO);
        if reload && self.asking.is_none() {
            self.close_inspector();
            self.messages.clear();
            self.task_view = None;
            self.tasks.list.clear();
            self.convs.stamp = Default::default();
            self.backend.conversations(None);
        }
    }

    /// Start and stop the voice companion this app owns, and choose how it starts. Nothing here touches a companion that was
    /// started elsewhere, and a second start is refused while one holds the microphone.
    fn voice_menu(&self, ui: &mut egui::Ui, t: Tokens) {
        let owned = self.alpha.owns_voice();
        let (_, muted, running) = self.alpha.voice_flags();
        let label = match (owned, running) {
            (true, _) => "Voice: on",
            (false, true) => "Voice: on (terminal)",
            _ => "Voice: off",
        };
        ui.menu_button(label, |ui| {
            ui.set_min_width(300.0);
            if owned {
                if ui.button("Stop listening").clicked() {
                    self.alpha.stop_voice();
                    ui.close();
                }
            } else if ui.button("Start listening").clicked() {
                if let Err(e) = self.alpha.start_voice() {
                    *self.voice_note.borrow_mut() = Some(e);
                } else {
                    *self.voice_note.borrow_mut() = Some("Starting. The first start takes a few seconds while the models load.".into());
                }
            }
            if let Some(n) = self.voice_note.borrow().as_ref() {
                shell::caption(ui, n.clone(), t);
            }
            if running && self.alpha.can_control_voice() {
                if ui.button(if muted { "Unmute microphone" } else { "Mute microphone" }).clicked() {
                    self.alpha.voice_command("m");
                }
                if ui.button("Stop speaking").clicked() {
                    self.alpha.voice_command("x");
                }
            }
            ui.separator();
            shell::caption(ui, if owned { "Changes apply the next time voice starts." } else { "Choose before starting." }, t);
            let mut p = self.alpha.prefs.lock().map(|g| g.clone()).unwrap_or_default();
            let before = p.clone();
            egui::ComboBox::from_label("Voice").selected_text(if p.voice.is_empty() { "Saved choice" } else { p.voice.as_str() }).show_ui(ui, |ui| {
                ui.selectable_value(&mut p.voice, String::new(), "Saved choice");
                for (name, _, _) in crate::alpha::VOICES {
                    ui.selectable_value(&mut p.voice, name.to_string(), name);
                }
            });
            egui::ComboBox::from_label("Proactivity").selected_text(p.proactivity.clone()).show_ui(ui, |ui| {
                for l in ["off", "low", "balanced", "high"] {
                    ui.selectable_value(&mut p.proactivity, l.to_string(), l);
                }
            });
            let mics = self.mics.borrow();
            egui::ComboBox::from_label("Microphone").selected_text(if p.mic.is_empty() { "System default" } else { p.mic.as_str() }).show_ui(ui, |ui| {
                ui.selectable_value(&mut p.mic, String::new(), "System default");
                for (name, short) in mics.iter() {
                    ui.selectable_value(&mut p.mic, name.clone(), short.clone());
                }
            });
            let speakers = self.speakers.borrow();
            egui::ComboBox::from_label("Speaker").selected_text(if p.speaker.is_empty() { "System default" } else { p.speaker.as_str() }).show_ui(ui, |ui| {
                ui.selectable_value(&mut p.speaker, String::new(), "System default");
                for (name, short) in speakers.iter() {
                    ui.selectable_value(&mut p.speaker, name.clone(), short.clone());
                }
            });
            shell::caption(ui, "Volume and input level are set in your system's sound settings; Docket does not change them.", t);
            ui.checkbox(&mut p.wake, "Wake phrase (otherwise always listening while on)");
            ui.checkbox(&mut p.barge_in, "Let me interrupt by talking (experimental; use headphones)");
            let chosen = if p.voice.is_empty() { self.alpha.default_voice } else { p.voice.as_str() };
            if crate::alpha::supports_rate(chosen) {
                ui.add(egui::Slider::new(&mut p.rate, 0.8..=1.4).step_by(0.05).text("Speaking rate"));
            } else {
                shell::caption(ui, "This voice has no speaking-rate setting.", t);
            }
            let chosen = if p.voice.is_empty() { self.alpha.default_voice } else { p.voice.as_str() };
            if ui.button("Play a sample of this voice").clicked() {
                self.alpha.preview_voice(chosen);
            }
            if p != before {
                self.alpha.save_prefs(p);
            }
            ui.separator();
            if ui.button("Voice diagnostics (last session)").clicked() {
                *self.voice_report.borrow_mut() = Some(self.alpha.diagnostics());
            }
            let close = self.voice_report.borrow().as_ref().is_some_and(|report| {
                egui::ScrollArea::vertical().max_height(220.0).show(ui, |ui| ui.monospace(report.as_str()));
                ui.small_button("Hide").clicked()
            });
            if close {
                *self.voice_report.borrow_mut() = None;
            }
        });
    }

    fn status_bar(&self, ui: &mut egui::Ui) {
        let t = self.shell.theme.tokens();
        ui.style_mut().wrap_mode = Some(egui::TextWrapMode::Extend);
        ui.spacing_mut().interact_size.y = 24.0;
        ui.spacing_mut().button_padding = egui::vec2(6.0, 4.0);
        ui.horizontal_wrapped(|ui| {
            for chip in &self.view.chips {
                draw_chip(
                    ui,
                    chip,
                    t,
                    self.shell.destination == Destination::Assistant,
                );
                ui.add_space(6.0);
            }
            if let Some(s) = self.last_latency {
                shell::caption(ui, format!("Last answer: {s:.1} s"), t);
            } else if self.shell.destination != Destination::Assistant {
                ui.label("Last answer: -");
            }
            if self.alpha.voice_enabled() {
                ui.ctx()
                    .request_repaint_after(std::time::Duration::from_millis(500));
                if let Some((label, tone)) = self.alpha.voice_state() {
                    ui.add_space(6.0);
                    dot(
                        ui,
                        match tone {
                            VoiceTone::Active => t.info,
                            VoiceTone::Warn => t.warning,
                            VoiceTone::Bad => t.danger,
                            VoiceTone::Idle => t.secondary,
                        },
                    );
                    shell::caption(ui, format!("Voice: {label}"), t);
                }
                let (awake, muted, running) = self.alpha.voice_flags();
                if running {
                    ui.add_space(6.0);
                    shell::caption(
                        ui,
                        if muted {
                            "Mic muted"
                        } else if awake {
                            "Awake"
                        } else {
                            "Standby (say the wake phrase)"
                        },
                        t,
                    );
                    if self.alpha.can_control_voice() {
                        if ui
                            .small_button(if muted { "Unmute" } else { "Mute" })
                            .on_hover_text(
                                "Stops or resumes listening. A muted microphone is never used.",
                            )
                            .clicked()
                        {
                            self.alpha.voice_command("m");
                        }
                        if ui
                            .small_button("Stop speaking")
                            .on_hover_text(
                                "Interrupts KIVON now and discards the rest of its reply.",
                            )
                            .clicked()
                        {
                            self.alpha.voice_command("x");
                        }
                    }
                }
            }
            if !self.conn.note.is_empty() && self.conn.note.starts_with("could not stop") {
                // A generic vertical separator fills the available row height.
                // Bound it so wrapped rows cannot stretch and center labels
                // outside this small status viewport.
                let (r, _) = ui.allocate_exact_size(egui::vec2(8.0, 24.0), egui::Sense::hover());
                ui.painter().line_segment(
                    [
                        r.center_top() + egui::vec2(0.0, 2.0),
                        r.center_bottom() - egui::vec2(0.0, 2.0),
                    ],
                    egui::Stroke::new(1.0, t.border),
                );
                ui.label(RichText::new(&self.conn.note).color(t.warning));
            }
        });
    }

    fn banners(&self, ui: &mut egui::Ui) {
        use shadcn_egui::components::alert::{Alert, AlertVariant};
        use shadcn_egui::icons::lucide;
        for b in &self.view.banners {
            Alert::new()
                .variant(if matches!(b.tone, Tone::Bad) {
                    AlertVariant::Destructive
                } else {
                    AlertVariant::Default
                })
                .icon(if matches!(b.tone, Tone::Bad | Tone::Warn) {
                    lucide::TRIANGLE_ALERT
                } else {
                    lucide::INFO
                })
                .description(b.text.clone())
                .show(ui, |_| {});
        }
    }

    /// Composer choices: "All sources" first, then every active source; the index of the current scope.
    fn scope_options(&self) -> (Vec<String>, Vec<Option<String>>, usize) {
        let mut labels = vec!["All sources".to_string()];
        let mut ids: Vec<Option<String>> = vec![None];
        for s in self.src.list.iter().filter(|s| s.status == "active") {
            labels.push(s.display_name.clone());
            ids.push(Some(s.id.clone()));
        }
        let current = ids.iter().position(|i| *i == self.scope).unwrap_or(0);
        (labels, ids, current)
    }

    fn scope_name(&self) -> String {
        let selected = self.docs.selected.len();
        if selected > 0 {
            return format!(
                "{selected} selected document{}",
                if selected == 1 { "" } else { "s" }
            );
        }
        if self.scope_unavailable() {
            return "Selected source unavailable".into();
        }
        self.scope
            .as_ref()
            .and_then(|id| self.src.list.iter().find(|s| &s.id == id))
            .map(|s| s.display_name.clone())
            .unwrap_or_else(|| "All sources".into())
    }

    fn question_view(&self, ui: &mut egui::Ui, index: usize, question: &str, t: Tokens) {
        let width = (ui.available_width() * 0.92).min(660.0);
        ui.horizontal_top(|ui| {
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
                            if let Some(scope) = self.submitted_scopes.get(&index) {
                                shell::caption(
                                    ui,
                                    format!("Scope at submission: {}", scope.label),
                                    t,
                                );
                            }
                        });
                        ui.add_space(4.0);
                        ui.add(
                            egui::Label::new(
                                RichText::new(question).size(16.0).line_height(Some(27.0)),
                            )
                            .selectable(true)
                            .wrap(),
                        );
                    });
                });
        });
    }

    fn citation_control(
        &mut self,
        ui: &mut egui::Ui,
        idx: usize,
        n: usize,
        citation: &Citation,
        inline_at: Option<(usize, usize)>,
        t: Tokens,
    ) {
        let open = self.open_cite == Some((idx, n));
        // Citation identity must survive side-panel changes and text wrapping.
        // Inline occurrences are distinct even when they cite the same passage.
        let response = ui
            .scope_builder(
                egui::UiBuilder::new().scope_id(egui::Id::unique((
                    "answer-citation",
                    idx,
                    n,
                    inline_at,
                ))),
                |ui| {
                    if inline_at.is_some() {
                        ui.add(
                            egui::Button::new(
                                RichText::new(format!("[{}]", n + 1))
                                    .size(13.0)
                                    .color(t.accent),
                            )
                            .fill(t.selection)
                            .selected(open),
                        )
                    } else {
                        shell::citation_link(
                            ui,
                            n + 1,
                            &citation.source_display_name,
                            open,
                            self.evidence_available && self.answer_tasks.contains_key(&idx),
                            t,
                        )
                    }
                },
            )
            .inner;
        let response = response.on_hover_text(
            if self.evidence_available && self.answer_tasks.contains_key(&idx) {
                "Inspect stored passage"
            } else {
                "Show answer-time excerpt only"
            },
        );
        if response.clicked() {
            self.open_inspector(idx, n, citation.clone(), response.id);
        }
    }

    fn cited_prose(
        &mut self,
        ui: &mut egui::Ui,
        idx: usize,
        result: &AskResult,
        order: &[usize],
        t: Tokens,
    ) {
        for (pi, paragraph) in result.answer.split("\n\n").enumerate() {
            ui.push_id(("paragraph", idx, pi), |ui| {
                self.answer_paragraph(ui, idx, pi, paragraph, result, order, t);
            });
            ui.add_space(16.0);
        }
    }

    fn copy_answer(result: &AskResult) -> String {
        let references = result
            .citations
            .iter()
            .map(|c| format!("{} {}", c.label, c.source_display_name))
            .collect::<Vec<_>>()
            .join("\n");
        if references.is_empty() {
            result.answer.clone()
        } else {
            format!("{}\n\nSources:\n{references}", result.answer)
        }
    }

    fn answer_card(&mut self, ui: &mut egui::Ui, idx: usize, result: &AskResult, wall_s: f64) {
        let t = self.shell.theme.tokens();
        let status = status_view::outcome_view(result);
        shell::response_heading(ui, status.heading, t);
        if let Some(note) = &status.note {
            ui.add_space(4.0);
            let colour = if status.tone == status_view::OutcomeTone::Problem {
                t.danger
            } else {
                t.warning
            };
            ui.add(egui::Label::new(RichText::new(note.as_str()).small().color(colour)).wrap());
        }
        ui.add_space(18.0);
        let (_, order) = model::layout(&result.answer, &result.citations);
        if !status.is_answer && result.abstained {
            const STANDARD: &str = "I don't know based on the available evidence.";
            if result.answer.trim().is_empty() || result.answer.trim() == STANDARD {
                // The service's refusal is the standard sentence: say it once.
                ui.label(RichText::new(STANDARD).color(t.warning));
            } else {
                ui.label(RichText::new(STANDARD).color(t.warning));
                shell::prose(ui, &result.answer, t);
            }
        } else {
            self.cited_prose(ui, idx, result, &order, t);
        }
        completeness_note(ui, result, t);
        // Render only closed labels supplied by the existing R2a metadata model.
        if self.view.v2 {
            let meta = status_view::answer_meta(result);
            if let Some(reason) = &meta.abstention {
                shell::caption(ui, format!("Reason: {reason}"), t);
            }
            answer_meta_lines(ui, &meta, t);
        }
        if !order.is_empty() {
            ui.add_space(8.0);
            shell::caption(
                ui,
                format!("Sources · {} · Select a citation to inspect", order.len()),
                t,
            );
            ui.add_space(8.0);
            // One per line: in a wrapping row each chip is sized from the space left on it, and long names collapse.
            ui.vertical(|ui| {
                ui.spacing_mut().item_spacing = egui::vec2(8.0, 8.0);
                for (n, ci) in order.iter().enumerate() {
                    ui.push_id(("source", idx, n), |ui| {
                        self.citation_control(ui, idx, n, &result.citations[*ci], None, t)
                    });
                }
            });
        }
        ui.add_space(8.0);
        // Only an answer is copied as one: a refusal, a stop or a failure is not something to paste as the library's answer.
        if status.is_answer
            && components::button(ui, "Copy answer with sources", components::Variant::Outline)
                .clicked()
        {
            ui.ctx().copy_text(Self::copy_answer(result));
        }
        egui::CollapsingHeader::new("Answer details")
            .id_salt(("answer-details", idx))
            .show(ui, |ui| {
                shell::caption(ui, format!("Completed in {wall_s:.1} s"), t);
                shell::caption(
                    ui,
                    "Citation resolution at answer time does not independently verify every claim.",
                    t,
                );
                for (phase, seconds) in &result.timings.by_phase {
                    shell::caption(ui, format!("{phase}: {seconds:.2} s"), t);
                }
            });
    }

    fn composer(&mut self, ui: &mut egui::Ui) {
        let t = self.shell.theme.tokens();
        let pending = self.asking.is_some();
        let stopping = self.asking.as_ref().is_some_and(|(p, _)| p.stop_requested);
        let reason = self
            .stop_error
            .clone()
            .or_else(|| self.ask_off_reason())
            .or_else(|| self.scope_unavailable().then(|| SCOPE_UNAVAILABLE.into()));
        egui::Panel::bottom("composer")
            .exact_size(
                (if reason.is_some() { 184.0 } else { 154.0 })
                    + if self.docs.selected.is_empty() { 0.0 } else { 62.0 },
            )
            .resizable(false)
            .frame(
                egui::Frame::new()
                    .fill(t.canvas)
                    .inner_margin(egui::Margin::symmetric(16, 8)),
            )
            .show(ui, |ui| {
                let width = ui.available_width().min(crate::shell::READING_WIDTH);
                ui.horizontal_top(|ui| {
                    ui.add_space(((ui.available_width() - width) / 2.0).max(0.0));
                    ui.vertical(|ui| {
                        ui.set_width(width);
                        ui.spacing_mut().item_spacing.y = 4.0;
                        ui.spacing_mut().interact_size.y = 28.0;
                        ui.spacing_mut().button_padding.y = 5.0;
                        if let Some(reason) = reason {
                            egui::ScrollArea::vertical()
                                .id_salt("composer-reason")
                                .max_height(28.0)
                                .show(ui, |ui| {
                                    ui.add(
                                        egui::Label::new(
                                            RichText::new(reason).small().color(t.warning),
                                        )
                                        .wrap(),
                                    );
                                });
                        }
                        let focused = ui
                            .ctx()
                            .memory(|m| m.has_focus(egui::Id::unique("question-input")));
                        shell::input_frame(t)
                            .stroke(egui::Stroke::new(
                                if focused { 2.0 } else { 1.0 },
                                if focused { t.focus } else { t.border },
                            ))
                            .corner_radius(10)
                            .inner_margin(14)
                            .show(ui, |ui| {
                                let send_shortcut = !self.shell.modal_open()
                                    && ui.ctx().memory(|m| {
                                        m.has_focus(egui::Id::unique("question-input"))
                                    })
                                    && ui.input_mut(|i| {
                                        i.consume_key(egui::Modifiers::CTRL, egui::Key::Enter)
                                    });
                                let response = egui::ScrollArea::vertical()
                                    .id_salt("composer-draft-scroll")
                                    .max_height(40.0)
                                    .min_scrolled_height(40.0)
                                    .auto_shrink([false, false])
                                    .show(ui, |ui| {
                                        let r = ui.add(
                                            egui::TextEdit::multiline(&mut self.input)
                                                .id(egui::Id::unique("question-input"))
                                                .hint_text(if pending {
                                                    "Draft your next question…"
                                                } else {
                                                    "Ask about your library…"
                                                })
                                                .frame(egui::Frame::NONE)
                                                .desired_rows(2)
                                                .margin(0),
                                        );
                                        // A placeholder is not a name; give assistive technology one.
                                        ui.ctx().accesskit_node_builder(r.id, |n| {
                                            n.set_label("Question for your library");
                                        });
                                        r
                                    })
                                    .inner;
                                if self.focus_input && !self.shell.modal_open() {
                                    response.request_focus();
                                    self.focus_input = false;
                                }
                                self.selection_bar(ui, t);
                                ui.horizontal(|ui| {
                                    let scope = format!("Next scope: {}", self.scope_name());
                                    if !self.docs.selected.is_empty() {
                                        shell::caption(ui, "Scope: selected documents only (not all sources)", t);
                                        ui.with_layout(
                                            egui::Layout::right_to_left(egui::Align::Center),
                                            |ui| {
                                                if components::button_sm(ui, "Library", components::Variant::Ghost).clicked() {
                                                    self.shell_command(Command::Library, ui.ctx());
                                                }
                                            },
                                        );
                                    } else if self.scope_unavailable() {
                                        // The remembered source is gone: say so and send the user to the Library.
                                        ui.with_layout(
                                            egui::Layout::right_to_left(egui::Align::Center),
                                            |ui| {
                                                if components::button_sm(ui, "Change", components::Variant::Outline).clicked() {
                                                    self.shell_command(Command::Library, ui.ctx());
                                                }
                                                ui.with_layout(
                                                    egui::Layout::left_to_right(egui::Align::Center),
                                                    |ui| {
                                                        ui.add(egui::Label::new(RichText::new(&scope).small().color(t.warning)).truncate())
                                                            .on_hover_text(scope);
                                                    },
                                                );
                                            },
                                        );
                                    } else {
                                        // Source selection is visible and one step away: choose it here, no Library detour.
                                        let (labels, ids, mut current) = self.scope_options();
                                        let before = current;
                                        shell::caption(ui, "Ask in", t);
                                        let opts: Vec<&str> = labels.iter().map(String::as_str).collect();
                                        ui.add(
                                            shadcn_egui::components::select::Select::new("composer-scope", &mut current, &opts)
                                                .width((ui.available_width() - 110.0).clamp(100.0, 240.0)),
                                        );
                                        if current != before {
                                            self.select_scope(ids.get(current).cloned().flatten());
                                        }
                                        ui.with_layout(
                                            egui::Layout::right_to_left(egui::Align::Center),
                                            |ui| {
                                                if components::button_sm(ui, "Library", components::Variant::Ghost).clicked() {
                                                    self.shell_command(Command::Library, ui.ctx());
                                                }
                                            },
                                        );
                                    }
                                });
                                ui.horizontal(|ui| {
                                    let label = if pending && !self.active_tasks {
                                        "Answering · Stop unavailable on this daemon"
                                    } else if stopping {
                                        "Stopping · partial text discarded"
                                    } else if pending {
                                        "Answering · next draft stays editable"
                                    } else {
                                        "Enter for a new line"
                                    };
                                    ui.add(
                                        egui::Label::new(
                                            RichText::new(label).size(12.0).color(t.secondary),
                                        )
                                        .wrap(),
                                    );
                                    ui.with_layout(
                                        egui::Layout::right_to_left(egui::Align::Center),
                                        |ui| {
                                            if pending && self.active_tasks {
                                                if ui
                                                    .add_enabled(
                                                        !stopping,
                                                        shadcn_egui::components::button::Button::new(if stopping {
                                                            "Stopping…"
                                                        } else {
                                                            "Stop · Ctrl Shift X"
                                                        })
                                                        .variant(shadcn_egui::components::button::ButtonVariant::Outline),
                                                    )
                                                    .clicked()
                                                {
                                                    self.stop_everything();
                                                }
                                            } else if shell::primary(
                                                ui,
                                                "Ask · Ctrl Enter",
                                                self.can_ask() && !self.input.trim().is_empty(),
                                                t,
                                            )
                                            .clicked()
                                            {
                                                self.submit();
                                            }
                                        },
                                    );
                                });
                                if send_shortcut && !self.shell.modal_open() {
                                    self.submit();
                                }
                            });
                    });
                });
            });
    }

    fn chat(&mut self, ui: &mut egui::Ui) {
        let t = self.shell.theme.tokens();
        self.composer(ui);
        if let Some(task) = &self.task_view {
            egui::Panel::bottom("task-view")
                .exact_size(48.0)
                .resizable(false)
                .frame(
                    egui::Frame::new()
                        .fill(t.canvas)
                        .inner_margin(egui::Margin::symmetric(16, 4)),
                )
                .show(ui, |ui| {
                    let status = task.outcome.as_deref().unwrap_or("Running");
                    let request: String = task.request.chars().take(80).collect();
                    ui.label(
                        RichText::new(format!("Task: {request} — {status}"))
                            .size(13.0)
                            .color(t.text),
                    );
                    ui.add(
                        egui::Label::new(RichText::new(task.line()).size(12.0).color(t.secondary))
                            .truncate(),
                    );
                });
        }
        if let Some(problem) = self.alpha.voice_problem() {
            ui.ctx()
                .request_repaint_after(std::time::Duration::from_millis(500));
            egui::Panel::bottom("audio-problem")
                .exact_size(30.0)
                .resizable(false)
                .frame(
                    egui::Frame::new()
                        .fill(t.canvas)
                        .inner_margin(egui::Margin::symmetric(16, 4)),
                )
                .show(ui, |ui| {
                    ui.label(
                        RichText::new(format!("Microphone: {problem}"))
                            .size(13.0)
                            .color(t.danger),
                    );
                });
        }
        if let Some(text) = self.alpha.voice_partial() {
            ui.ctx()
                .request_repaint_after(std::time::Duration::from_millis(250));
            egui::Panel::bottom("hearing")
                .exact_size(26.0)
                .resizable(false)
                .frame(
                    egui::Frame::new()
                        .fill(t.canvas)
                        .inner_margin(egui::Margin::symmetric(16, 2)),
                )
                .show(ui, |ui| {
                    ui.label(
                        RichText::new(format!("Hearing (provisional): {text} …"))
                            .italics()
                            .size(13.0)
                            .color(t.secondary),
                    );
                });
        }
        if self.alpha.is_alpha() {
            egui::Panel::top("conversation-bar")
                .exact_size(34.0)
                .resizable(false)
                .frame(egui::Frame::new().fill(t.canvas).inner_margin(egui::Margin::symmetric(16, 4)))
                .show(ui, |ui| {
                    ui.horizontal(|ui| {
                        self.conversation_menu(ui, t);
                        if self.alpha.can_launch_voice() {
                            self.voice_menu(ui, t);
                        }
                        self.mail_menu(ui, t);
                        self.web_menu(ui, t);
                        self.workspace_menu(ui, t);
                        self.actions_panel(ui, t);
                        // Always visible here: the status bar clips at ordinary window widths.
                        if let Some(banner) = &self.alpha.banner {
                            ui.add_space(12.0);
                            ui.label(RichText::new(banner).size(13.0).color(t.warning)).on_hover_text(
                                "Experimental intelligence. A diagnostic check scored about 72%, with known wrong and refused answers. \
                                 Always open the cited source. Not for consequential decisions.");
                        }
                    });
                });
        }
        egui::CentralPanel::default().frame(egui::Frame::new().fill(t.canvas).inner_margin(16)).show(ui, |ui| {
            egui::ScrollArea::vertical().id_salt("conversation").stick_to_bottom(true).auto_shrink([false, false]).show(ui, |ui| {
                let width = ui.available_width().min(crate::shell::READING_WIDTH);
                ui.horizontal_top(|ui| {
                    ui.add_space(((ui.available_width() - width) / 2.0).max(0.0));
                    ui.vertical(|ui| {
                        ui.set_width(width);
                        if self.messages.is_empty() && self.asking.is_none() {
                            ui.add_space(24.0);
                            components::card(t).show(ui, |ui| {
                                ui.set_width(ui.available_width());
                                ui.add_space(components::space::SM);
                                ui.heading("A question is a good place to start.");
                                ui.add_space(8.0);
                                shell::prose(ui, "Ask across your sources, then follow the citations to the excerpts returned with your answer.", t);
                                ui.add_space(components::space::MD);
                                ui.horizontal_wrapped(|ui| {
                                    if shell::primary(ui, "Browse Library", true, t).clicked() { self.shell_command(Command::Library, ui.ctx()); }
                                    shell::caption(ui, format!("Asking: {}", self.scope_name()), t);
                                });
                                ui.add_space(components::space::LG);
                                components::section_label(ui, "TRY ASKING (fills the box; nothing is sent)", t);
                                ui.add_space(components::space::XS);
                                for example in ["Summarize the key terms of a contract in my library", "Compare the payment terms in two documents", "Find a specific figure and show where it comes from"] {
                                    if ui.add(egui::Button::new(RichText::new(example).color(t.accent)).wrap()).clicked() {
                                        self.input = example.to_string();
                                        self.focus_input = true;
                                    }
                                }
                            });
                        }
                        let msgs = std::mem::take(&mut self.messages);
                        for (i, message) in msgs.iter().enumerate() {
                            ui.push_id(("message", i), |ui| match message {
                                Message::User(q) => self.question_view(ui, i, q, t),
                                Message::Answer { result, wall_s } => {
                                    let t = self.shell.theme.tokens();
                                    components::card(t).inner_margin(22).corner_radius(8).shadow(egui::Shadow::NONE).show(ui, |ui| { ui.set_width(ui.available_width()); self.answer_card(ui, i, result, *wall_s) });
                                    if let Some(said) = self.voice_spoken.get(&i).filter(|s| !s.is_empty()) {
                                        ui.add_space(6.0);
                                        shell::caption(ui, format!("Spoken: {}", said.join(" ")), t);
                                    }
                                },
                                Message::Cancelled => { shell::response_heading(ui, "Stopped", t); shell::caption(ui, model::STOPPED_TITLE, t); shell::caption(ui, model::STOPPED_NOTE, t); }
                                Message::Discarded => { shell::response_heading(ui, "Response discarded after Stop", t); shell::caption(ui, "The answer completed before cancellation was confirmed. Its text was discarded. Docket cannot confirm that the language model stopped generating.", t); }
                                Message::Error(error) => { shell::response_heading(ui, "Answer unavailable", t); ui.add(egui::Label::new(RichText::new(error).color(t.danger)).wrap()); shell::caption(ui, "Your next draft is kept. Review the local service or edit your question, then try again.", t); }
                            });
                            ui.add_space(24.0);
                        }
                        self.messages = msgs;
                        if let Some((pending, since)) = &self.asking {
                            shell::response_heading(ui, if pending.stop_requested { "Stopping · partial text discarded" } else if pending.is_validating() { "Draft · checking citations" } else { "Draft · citations not checked" }, t);
                            ui.add_space(8.0);
                            let (orb_state, activity_label) = assistant_activity(self.activity_phase, pending.stop_requested);
                            // The fixed-size activity slot keeps each animation and phase
                            // transition out of the conversation's layout calculations.
                            ui.horizontal(|ui| {
                                self.thinking_orb.show(ui, orb_state, 28.0, t, self.shell.reduced_motion);
                                shell::caption(ui, format!("{activity_label} · {:.0} s", since.elapsed().as_secs_f32()), t);
                            });
                            if pending.is_draft() && !pending.stop_requested { ui.scope(|ui| { ui.visuals_mut().override_text_color = Some(t.secondary); shell::prose(ui, &pending.text, Tokens { text: t.secondary, ..t }); }); }
                        }
                    });
                });
            });
        });
    }
}

impl DocketApp {
    fn backend_context(&self) -> egui::Context {
        self.backend.context()
    }
    fn shell_command(&mut self, command: Command, ctx: &egui::Context) {
        if matches!(
            command,
            Command::Assistant
                | Command::Library
                | Command::Import
                | Command::Setup
                | Command::Tasks
                | Command::Memory
                | Command::Home
                | Command::FocusQuestion
        ) {
            self.close_inspector();
        }
        self.shell.apply(command, ctx);
        match command {
            Command::FocusQuestion => self.focus_input = true,
            Command::Stop if self.asking.is_some() && self.active_tasks => self.stop_everything(),
            _ => {}
        }
    }
    fn status_scroll(&self, ui: &mut egui::Ui) -> egui::scroll_area::ScrollAreaOutput<()> {
        // egui's default minimum scroll viewport is 64 points; our footer can
        // be smaller. Explicitly allow it to fit its allocated panel.
        egui::ScrollArea::vertical()
            .id_salt("status-scroll")
            .min_scrolled_height(0.0)
            .auto_shrink([false, false])
            .max_height(ui.available_height().max(0.0))
            .show(ui, |ui| self.status_line(ui))
    }

    fn status_height(&self, ui: &egui::Ui) -> f32 {
        if !self.view.v2 {
            return 88.0_f32.min(ui.ctx().content_rect().height() * 0.25);
        }
        let available = (ui.available_width() - 48.0).max(100.0);
        let mut used = 0.0;
        let mut rows = 1;
        let labels = self.view.chips.iter().map(chip_label).chain(
            (self.last_latency.is_some() || self.shell.destination != Destination::Assistant)
                .then(|| "Last answer: 999.9 s".into()),
        );
        for label in labels {
            let width = ui
                .painter()
                .layout_no_wrap(
                    label,
                    egui::FontId::proportional(12.0),
                    egui::Color32::WHITE,
                )
                .size()
                .x
                + 40.0;
            if used > 0.0 && used + width > available {
                rows += 1;
                used = 0.0;
            }
            used += width;
        }
        (rows as f32 * 32.0 + 12.0)
            .max(48.0)
            .min((ui.ctx().content_rect().height() * 0.25).max(48.0))
    }

    fn render(&mut self, ui: &mut egui::Ui) {
        let ctx = ui.ctx().clone();
        if QUIT_AFTER_CAPTURE.load(std::sync::atomic::Ordering::SeqCst) {
            ctx.send_viewport_cmd(egui::ViewportCommand::Close);
        }
        self.pump();
        self.run_script(&ctx);
        let now = self.now_ms();
        self.view = self.status.view(now, self.asking.is_some());
        let can_stop =
            self.asking.as_ref().is_some_and(|(p, _)| !p.stop_requested) && self.active_tasks;
        if let Some(command) = self.shell.shortcuts(&ctx, can_stop) {
            self.shell_command(command, &ctx);
        }
        if !self.shell.modal_open()
            && self.inspector.is_some()
            && ctx.input_mut(|i| i.consume_key(egui::Modifiers::NONE, egui::Key::Escape))
        {
            self.close_inspector();
        }
        // Escape with nothing else to close silences a reply that is being spoken.
        if !self.shell.modal_open()
            && self.alpha.owns_voice()
            && ctx.input_mut(|i| i.consume_key(egui::Modifiers::NONE, egui::Key::Escape))
        {
            self.alpha.voice_command("x");
        }
        if let Some(capture) = &mut self.shot {
            let now = self.epoch.elapsed().as_secs_f64();
            if capture.frame < capture.frames && now >= capture.after {
                let path = if capture.frames == 1 {
                    capture.path.clone()
                } else {
                    capture.path.with_file_name(format!(
                        "{}-{:04}.ppm",
                        capture
                            .path
                            .file_stem()
                            .unwrap_or_default()
                            .to_string_lossy(),
                        capture.frame
                    ))
                };
                capture.frame += 1;
                capture.after = now + 1.0 / 15.0;
                let last = capture.frame == capture.frames;
                ctx.request_screenshot(move |img| {
                    use std::io::Write;
                    let [w, h] = img.size;
                    let mut out = format!("P6\n{w} {h}\n255\n").into_bytes();
                    for px in &img.pixels {
                        out.extend_from_slice(&[px.r(), px.g(), px.b()]);
                    }
                    if let Ok(mut f) = std::fs::File::create(&path) {
                        let _ = f.write_all(&out);
                    }
                    if last {
                        // Close the window through the normal path so the app's `Drop` stops the daemon it launched
                        // (`process::exit` skipped it and left an orphaned daemon and import behind).
                        QUIT_AFTER_CAPTURE.store(true, std::sync::atomic::Ordering::SeqCst);
                    }
                });
            }
            ctx.request_repaint_after(std::time::Duration::from_millis(66));
        }
        if self.auto_cite && self.inspector.is_none() {
            let nth = self.auto_cite_nth;
            let first = self.messages.iter().enumerate().find_map(|(i, m)| match m {
                Message::Answer { result, .. } if !result.citations.is_empty() => {
                    let n = nth.min(result.citations.len() - 1);
                    Some((i, n, result.citations[n].clone()))
                }
                _ => None,
            });
            if let Some((i, n, citation)) = first {
                self.auto_cite = false;
                self.open_inspector(i, n, citation, egui::Id::NULL);
                self.force_evidence_state_for_screenshots();
            }
        }
        self.tasks_tick(&ctx);
        self.memory_tick(&ctx);
        self.home_tick();
        let t = self.shell.theme.tokens();
        let compact = Shell::compact(ctx.content_rect().width());
        if !compact {
            egui::Panel::left("workspace-navigation")
                .exact_size(shell::NAV_WIDTH)
                .resizable(false)
                .frame(egui::Frame::new().fill(t.nav).inner_margin(16))
                .show(ui, |ui| {
                    if let Some(command) = self.shell.navigation(ui) {
                        self.shell_command(command, &ctx);
                    }
                });
        }
        egui::Panel::top("workspace-header")
            .resizable(false)
            .frame(
                egui::Frame::new()
                    .fill(t.canvas)
                    .inner_margin(egui::Margin::symmetric(24, 10)),
            )
            .show(ui, |ui| {
                if let Some(command) = self.shell.header(ui, compact) {
                    self.shell_command(command, &ctx);
                }
            });
        // Bound auxiliary regions to keep existing Ask/Stop controls reachable.
        egui::Panel::bottom("status")
            .exact_size(self.status_height(ui))
            .resizable(false)
            .frame(
                egui::Frame::new()
                    .fill(if self.shell.destination == Destination::Assistant {
                        t.canvas
                    } else {
                        t.surface_secondary
                    })
                    .inner_margin(egui::Margin::symmetric(16, 6)),
            )
            .show(ui, |ui| {
                self.status_scroll(ui);
            });
        if self.shell.destination != Destination::Setup && self.readiness().blocking() {
            egui::Panel::top("setup-banner")
                .resizable(false)
                .frame(
                    egui::Frame::new()
                        .fill(t.canvas)
                        .inner_margin(egui::Margin::symmetric(16, 8)),
                )
                .show(ui, |ui| self.setup_banner(ui, t));
        }
        if !self.view.banners.is_empty() {
            egui::Panel::top("banners")
                .exact_size(
                    (self.view.banners.len() as f32 * 40.0 + 8.0)
                        .min(ctx.content_rect().height() * 0.24),
                )
                .resizable(false)
                .frame(
                    egui::Frame::new()
                        .fill(t.canvas)
                        .inner_margin(egui::Margin::symmetric(8, 4)),
                )
                .show(ui, |ui| {
                    egui::ScrollArea::vertical()
                        .id_salt("banner-scroll")
                        .max_height(72.0)
                        .show(ui, |ui| self.banners(ui));
                });
        }
        self.shell.trail = match self.shell.destination {
            Destination::Assistant => "Current conversation",
            Destination::Import => "Add files",
            Destination::Setup => "What Docket needs",
            Destination::Library if self.documents_available && !self.library.sources_view => {
                "Documents"
            }
            Destination::Library => "Sources",
            Destination::Tasks => "Current and past",
            Destination::Memory => "What you asked me to keep",
            Destination::Home => "What is available",
        }
        .into();
        self.import_accept_drops(&ctx);
        self.import_tick(&ctx);
        self.import_auto(&ctx);
        self.docs_pump(&ctx);
        self.docs_auto_select();
        self.backend.set_asking(self.asking.is_some());
        ctx.request_repaint_after(std::time::Duration::from_secs(1));
        match self.shell.destination {
            Destination::Assistant => {
                if self.inspector.is_some() && ctx.content_rect().width() >= 1220.0 {
                    let max = (ui.available_width() - 360.0).clamp(340.0, 480.0);
                    egui::Panel::right("evidence-inspector")
                        .default_size(408.0)
                        .size_range(340.0..=max)
                        .resizable(true)
                        .frame(egui::Frame::new().fill(t.surface).inner_margin(16))
                        .show(ui, |ui| self.inspector_view(ui));
                    self.chat(ui);
                } else if self.inspector.is_some() {
                    egui::CentralPanel::default()
                        .frame(egui::Frame::new().fill(t.surface).inner_margin(16))
                        .show(ui, |ui| self.inspector_view(ui));
                } else {
                    self.chat(ui);
                }
            }
            Destination::Setup => {
                egui::CentralPanel::default()
                    .frame(egui::Frame::new().fill(t.canvas).inner_margin(if compact {
                        16
                    } else {
                        shell::GUTTER
                    }))
                    .show(ui, |ui| self.setup_view(ui));
            }
            Destination::Import => {
                egui::CentralPanel::default()
                    .frame(egui::Frame::new().fill(t.canvas).inner_margin(if compact {
                        16
                    } else {
                        shell::GUTTER
                    }))
                    .show(ui, |ui| self.import_view(ui));
            }
            Destination::Library => {
                egui::CentralPanel::default()
                    .frame(egui::Frame::new().fill(t.canvas).inner_margin(if compact {
                        16
                    } else {
                        shell::GUTTER
                    }))
                    .show(ui, |ui| self.library(ui));
            }
            Destination::Home => {
                egui::CentralPanel::default()
                    .frame(egui::Frame::new().fill(t.canvas).inner_margin(if compact {
                        16
                    } else {
                        shell::GUTTER
                    }))
                    .show(ui, |ui| self.home_view(ui));
            }
            Destination::Memory => {
                egui::CentralPanel::default()
                    .frame(egui::Frame::new().fill(t.canvas).inner_margin(if compact {
                        16
                    } else {
                        shell::GUTTER
                    }))
                    .show(ui, |ui| self.memory_view(ui));
            }
            Destination::Tasks => {
                egui::CentralPanel::default()
                    .frame(egui::Frame::new().fill(t.canvas).inner_margin(if compact {
                        16
                    } else {
                        shell::GUTTER
                    }))
                    .show(ui, |ui| self.tasks_view(ui));
            }
        }
        if let Some(command) = self.shell.dialogs(&ctx, can_stop) {
            self.shell_command(command, &ctx);
        }
    }
}
impl eframe::App for DocketApp {
    fn ui(&mut self, ui: &mut egui::Ui, _frame: &mut eframe::Frame) {
        if !self.conv_requested && self.alpha.is_alpha() {
            self.conv_requested = true;
            self.backend.conversations(None);
            *self.mics.borrow_mut() = self.alpha.microphones();
            *self.speakers.borrow_mut() = self.alpha.speakers();
        }
        self.take_voice_exchanges();
        self.render(ui);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use docket_proto::api::{SourceInfo, StatusResponse};
    use serde_json::json;

    pub(super) fn app(ctx: &egui::Context) -> DocketApp {
        // Unstarted Backend owns no process and performs no I/O.
        let snapshot: StatusResponse = serde_json::from_value(json!({
            "service":"ok", "version":"0.1.0", "busy":false,
            "worker":{"state":"up", "restarts":0, "model":"fixture", "chunks":3},
            "capabilities":["status.v2","tasks.v1"],
            "health":{"v":1,"worker_process":{"state":"up","restarts":0,"crashes":0,"since_ms":0,"checked_at_ms":0,"responsiveness":"responsive"},
                "models":{"state":"ok","code":"ok","age_ms":0,"stale":false,"ollama":"yes","answer":{"name":"fixture","installed":"yes","reachable":"yes","resident":"yes"},"embed":{"name":"fixture","installed":"yes","reachable":"yes","resident":"no"}},
                "database":{"state":"unavailable","code":"db_busy","age_ms":0,"stale":false,"readable":"no","at_head":"yes"},
                "refresh_interval_ms":15000,"stale_after_ms":45000,"refresh_skipped_busy":0}
        })).unwrap();
        let source: SourceInfo = serde_json::from_value(json!({"id":"test-source", "display_name":"Fixture source", "path":"/fixture", "status":"active", "files":3, "readiness":"partial"})).unwrap();
        let mut status = StatusModel::default();
        status.apply(Ok(snapshot.clone()), 0);
        let mut conn = Connection::default();
        conn.apply_status(Ok(snapshot));
        let mut src = SourcesState::default();
        src.apply(Ok(vec![source]), 0);
        DocketApp {
            shell: Shell::default(),
            library: library::LibraryState::default(),
            backend: Backend::new(PathBuf::from("/nonexistent-c1-test-socket"), ctx.clone()),
            conn,
            src,
            view: status.view(0, false),
            status,
            epoch: Instant::now(),
            scope: Some("test-source".into()),
            scope_invalidated: false,
            submitted_scopes: BTreeMap::new(),
            answer_tasks: BTreeMap::new(),
            evidence_available: false,
            inspector: None,
            input: "Keep my draft".into(),
            messages: vec![Message::User("Keep my conversation".into())],
            voice_spoken: BTreeMap::new(),
            convs: Default::default(),
            kernel_poll: None,
            conv_requested: false,
            voice_note: Default::default(),
            voice_report: Default::default(),
            conv_search: Default::default(),
            mics: Default::default(),
            speakers: Default::default(),
            conv_delete: Default::default(),
            conv_rename: Default::default(),
            asking: None,
            activity_phase: None,
            task_view: None,
            mail: None,
            mail_note: None,
            web: None,
            look_texture: None,
            workspace: None,
            actions: None,
            actions_read: None,
            actions_open: false,
            actions_note: None,
            deciding: Default::default(),
            tasks: Default::default(),
            memory: Default::default(),
            home: Default::default(),
            thinking_orb: ThinkingOrb::default(),
            last_latency: None,
            alpha: Alpha::from_env(),
            active_tasks: false,
            stop_error: None,
            settings: Default::default(),
            endpoint_edit: String::new(),
            settings_note: None,
            open_cite: None,
            focus_input: false,
            auto_ask: None,
            auto_cite: false,
            auto_cite_nth: 0,
            shot: None,
            import: import::ImportFlow::default(),
            import_available: false,
            docs: documents::DocumentsState::default(),
            documents_available: false,
            auto_import: AutoImport::default(),
            script: Default::default(),
        }
    }
    pub(super) fn draw(
        app: &mut DocketApp,
        ctx: &egui::Context,
        size: [f32; 2],
        events: Vec<egui::Event>,
    ) -> String {
        let mut output = ctx.run_ui(
            egui::RawInput {
                screen_rect: Some(egui::Rect::from_min_size(
                    egui::Pos2::ZERO,
                    egui::vec2(size[0], size[1]),
                )),
                events,
                ..Default::default()
            },
            |ui| app.render(ui),
        );
        fn texts(shape: &egui::epaint::Shape, clip: egui::Rect, out: &mut String) {
            match shape {
                egui::epaint::Shape::Text(t)
                    if clip
                        .expand(0.5)
                        .contains_rect(t.galley.rect.translate(t.pos.to_vec2())) =>
                {
                    out.push_str(&t.galley.job.text);
                    out.push('\n');
                }
                egui::epaint::Shape::Vec(v) => {
                    for shape in v {
                        texts(shape, clip, out);
                    }
                }
                _ => {}
            }
        }
        output.textures_delta.clear();
        let mut text = String::new();
        for shape in &output.shapes {
            texts(&shape.shape, shape.clip_rect, &mut text);
        }
        text
    }
    #[test]
    fn empty_assistant_names_the_selected_document_scope_before_submission() {
        let ctx = egui::Context::default();
        let mut a = app(&ctx);
        a.messages.clear();
        a.scope = None;
        a.docs.selected = vec!["first".into(), "second".into()];
        for id in a.docs.selected.clone() {
            a.docs
                .sel_status
                .insert(id, Some(docket_proto::documents::DocumentStatus::Ready));
        }
        assert_eq!(a.scope_name(), "2 selected documents");
        draw(&mut a, &ctx, [1280.0, 1000.0], vec![]);
        let text = draw(&mut a, &ctx, [1280.0, 1000.0], vec![]);
        assert!(text.contains("Asking: 2 selected documents"), "{text}");
        assert!(!text.contains("Asking: All sources"), "{text}");
        a.scope = Some("unavailable-source".into());
        assert_eq!(
            a.scope_name(),
            "2 selected documents",
            "explicit documents take precedence over a remembered source"
        );
        a.docs.selected.pop();
        assert_eq!(a.scope_name(), "1 selected document");
        a.docs.clear();
        assert_eq!(a.scope_name(), "Selected source unavailable");
        a.scope = None;
        assert_eq!(a.scope_name(), "All sources");
    }

    #[test]
    fn both_themes_and_sizes_keep_real_status_library_and_draft() {
        for theme in [Theme::Obsidian, Theme::Porcelain] {
            for size in [[1440.0, 900.0], [800.0, 600.0], [640.0, 420.0]] {
                let ctx = egui::Context::default();
                theme.apply(&ctx);
                let mut app = app(&ctx);
                app.shell.theme = theme;
                for dest in [
                    Destination::Assistant,
                    Destination::Library,
                    Destination::Assistant,
                ] {
                    app.shell.destination = dest;
                    draw(&mut app, &ctx, size, vec![]);
                    let text = draw(&mut app, &ctx, size, vec![]);
                    for name in ["Service:", "Worker:", "Model:", "Index:", "Database:"] {
                        assert!(text.contains(name), "{size:?}: {name}: {text}");
                    }
                    assert!(
                        text.contains("Database: unreadable."),
                        "warning remains visible: {text}"
                    );
                    assert!(text.contains(if dest == Destination::Library {
                        "Fixture source"
                    } else {
                        "Ask"
                    }));
                    assert_eq!(app.input, "Keep my draft");
                    assert_eq!(app.scope.as_deref(), Some("test-source"));
                    assert_eq!(app.messages.len(), 1);
                }
            }
        }
    }
    #[test]
    fn palette_navigation_theme_and_escape_do_not_submit_or_cancel() {
        let ctx = egui::Context::default();
        Theme::Obsidian.apply(&ctx);
        let mut app = app(&ctx);
        let key = |key, modifiers| egui::Event::Key {
            key,
            physical_key: None,
            pressed: true,
            repeat: false,
            modifiers,
        };
        draw(
            &mut app,
            &ctx,
            [800.0, 600.0],
            vec![key(egui::Key::K, egui::Modifiers::CTRL)],
        );
        assert!(app.shell.modal_open());
        draw(
            &mut app,
            &ctx,
            [800.0, 600.0],
            vec![key(egui::Key::Escape, egui::Modifiers::NONE)],
        );
        assert!(!app.shell.modal_open());
        draw(
            &mut app,
            &ctx,
            [800.0, 600.0],
            vec![key(egui::Key::Num2, egui::Modifiers::CTRL)],
        );
        assert_eq!(app.shell.destination, Destination::Library);
        draw(
            &mut app,
            &ctx,
            [800.0, 600.0],
            vec![key(
                egui::Key::T,
                egui::Modifiers::CTRL | egui::Modifiers::SHIFT,
            )],
        );
        assert_eq!(app.shell.theme, Theme::Porcelain);
        assert_eq!(app.shell.destination, Destination::Library);
        assert_eq!(app.input, "Keep my draft");
        assert!(app.asking.is_none());
        assert_eq!(app.messages.len(), 1);
    }
}

#[cfg(test)]
mod state_bridge_tests;

#[cfg(test)]
mod assistant_tests;

#[cfg(test)]
mod inspector_tests;

#[cfg(test)]
mod library_tests;

#[cfg(test)]
mod acceptance_tests;

#[cfg(test)]
mod keyboard_tests;

#[cfg(test)]
mod orb_tests;

#[cfg(test)]
mod voice_tests;

#[cfg(test)]
mod home_tests;
#[cfg(test)]
mod memory_tests;
#[cfg(test)]
mod q8_tests;
#[cfg(test)]
mod tasks_tests;
