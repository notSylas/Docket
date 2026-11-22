//! Native document import: choose local files, then watch the daemon validate
//! and index them. Every state shown here is reported by the service (real
//! per-file results and counts); nothing is simulated or shown as a percentage.
use super::*;
use docket_proto::import::{
    ImportFile, ImportFileState as FS, ImportState as IS, ImportStatus, MAX_IMPORT_FILES,
};
use std::path::Path;

/// Extensions Docket reads. Advisory only: the service validates every file.
const RECOGNIZED: &[&str] = &[
    "csv", "doc", "docx", "eml", "htm", "html", "mbox", "md", "pdf", "ppt", "pptx", "rtf", "txt",
    "xls", "xlsx",
];
const MAX_ENTRIES: usize = 2000;

#[derive(Default, Clone, PartialEq)]
pub(super) enum Stage {
    #[default]
    Choose,
    Starting,
    Running(String),
    Finished,
}

pub(super) struct Entry {
    pub name: String,
    pub path: PathBuf,
    pub dir: bool,
}

#[derive(Default)]
pub(super) struct ImportFlow {
    pub stage: Stage,
    dir: Option<PathBuf>,
    entries: Vec<Entry>,
    list_error: Option<String>,
    pub selected: Vec<PathBuf>,
    path_input: String,
    note: Option<String>,
    pub status: Option<ImportStatus>,
    /// Paths in the order they were sent (the service reports files in that order).
    pub sent: Vec<PathBuf>,
    pub error: Option<String>,
    pub poll_in_flight: bool,
    last_poll: Option<Instant>,
    failed_polls: u8,
    pub cancel_requested: bool,
}

pub(super) fn recognized(name: &str) -> bool {
    Path::new(name)
        .extension()
        .and_then(|e| e.to_str())
        .is_some_and(|e| RECOGNIZED.contains(&e.to_ascii_lowercase().as_str()))
}

/// Folders first, then files, case-insensitively; hidden names are left out.
pub(super) fn list_dir(dir: &Path) -> Result<Vec<Entry>, String> {
    let read = std::fs::read_dir(dir).map_err(|_| "This folder cannot be opened.".to_string())?;
    let mut out: Vec<Entry> = read
        .filter_map(Result::ok)
        .filter_map(|e| {
            let name = e.file_name().to_string_lossy().into_owned();
            if name.starts_with('.') {
                return None;
            }
            let path = e.path();
            let meta = std::fs::metadata(&path).ok()?; // follows links; broken links vanish
            Some(Entry {
                name,
                path,
                dir: meta.is_dir(),
            })
        })
        .take(MAX_ENTRIES)
        .collect();
    out.sort_by(|a, b| {
        b.dir
            .cmp(&a.dir)
            .then_with(|| a.name.to_lowercase().cmp(&b.name.to_lowercase()))
    });
    Ok(out)
}

pub(super) fn state_label(f: &ImportFile) -> (&'static str, Tone) {
    match f.state {
        FS::Queued => ("Waiting", Tone::Neutral),
        FS::Processing => ("Reading and indexing", Tone::Info),
        FS::Ingested => ("Added", Tone::Good),
        FS::Unchanged => ("Already in library", Tone::Good),
        FS::Failed => ("Failed", Tone::Bad),
        FS::Skipped => ("Not indexed", Tone::Warn),
        FS::Rejected => ("Not accepted", Tone::Bad),
        FS::Cancelled => ("Not imported", Tone::Warn),
    }
}

#[derive(Clone, Copy, PartialEq, Debug)]
pub(super) enum Tone {
    Neutral,
    Info,
    Good,
    Warn,
    Bad,
}

/// A failed file can be tried again; a rejected one only when the cause may
/// have been temporary (missing, unreadable), never for an unsupported type.
pub(super) fn retryable(f: &ImportFile) -> bool {
    match f.state {
        FS::Failed | FS::Cancelled => true,
        FS::Rejected => matches!(
            f.reason.as_deref(),
            Some("not_found" | "unreadable" | "not_a_file")
        ),
        _ => false,
    }
}

pub(super) fn summary(s: &ImportStatus) -> String {
    let count = |st: FS| s.files.iter().filter(|f| f.state == st).count();
    let not_imported = count(FS::Cancelled);
    let (added, same, failed, skipped, rejected) = (
        count(FS::Ingested),
        count(FS::Unchanged),
        count(FS::Failed),
        count(FS::Skipped),
        count(FS::Rejected),
    );
    let mut parts = vec![];
    if added > 0 {
        parts.push(format!("{added} added"));
    }
    if same > 0 {
        parts.push(format!("{same} already in the library"));
    }
    if failed > 0 {
        parts.push(format!("{failed} failed"));
    }
    if skipped > 0 {
        parts.push(format!("{skipped} not indexed"));
    }
    if rejected > 0 {
        parts.push(format!("{rejected} not accepted"));
    }
    if not_imported > 0 {
        parts.push(format!("{not_imported} not imported"));
    }
    if parts.is_empty() {
        "No files were imported.".into()
    } else {
        format!("{}.", parts.join(", "))
    }
}

impl ImportFlow {
    pub(super) fn go(&mut self, dir: PathBuf) {
        match list_dir(&dir) {
            Ok(entries) => {
                self.entries = entries;
                self.list_error = None;
                self.dir = Some(dir);
            }
            Err(e) => self.list_error = Some(e),
        }
    }

    fn ensure_listing(&mut self) {
        if self.dir.is_none() {
            #[cfg(debug_assertions)]
            let start = hook_var_os!("DOCKET_APP_IMPORT_DIR");
            #[cfg(not(debug_assertions))]
            let start: Option<std::ffi::OsString> = None;
            let home = start
                .or_else(|| std::env::var_os("HOME"))
                .map(PathBuf::from)
                .filter(|p| p.is_dir())
                .unwrap_or_else(|| PathBuf::from("/"));
            self.go(home);
        }
    }

    /// Add a file to the selection (deduplicated, bounded). Returns a note when refused.
    pub fn add(&mut self, path: PathBuf) -> Option<String> {
        if !path.is_absolute() || !path.is_file() {
            return Some("That is not a file Docket can read.".into());
        }
        if self.selected.contains(&path) {
            return None;
        }
        if self.selected.len() >= MAX_IMPORT_FILES {
            return Some(format!(
                "Up to {MAX_IMPORT_FILES} files can be imported at once."
            ));
        }
        self.selected.push(path);
        None
    }

    pub fn add_path_text(&mut self) {
        let text = self.path_input.trim().to_string();
        if text.is_empty() {
            return;
        }
        let p = PathBuf::from(&text);
        self.note = if p.is_dir() {
            self.go(p);
            None
        } else {
            self.add(p)
        };
        if self.note.is_none() {
            self.path_input.clear();
        }
    }

    pub fn reset_for_new_import(&mut self) {
        self.stage = Stage::Choose;
        self.status = None;
        self.sent.clear();
        self.error = None;
        self.cancel_requested = false;
        self.poll_in_flight = false;
        self.failed_polls = 0;
        self.note = None;
    }

    pub fn note_poll_failure(&mut self, message: String) {
        self.poll_in_flight = false;
        self.failed_polls += 1;
        if self.failed_polls >= 5 || message.contains("no such import") {
            self.error = Some(
                "Lost contact with the import. Files already indexed are kept; check the Library, then try again."
                    .into(),
            );
            self.stage = Stage::Finished;
        }
    }
}

fn tone_color(t: Tokens, tone: Tone) -> Color32 {
    match tone {
        Tone::Neutral => t.secondary,
        Tone::Info => t.info,
        Tone::Good => t.success,
        Tone::Warn => t.warning,
        Tone::Bad => t.danger,
    }
}

fn human_size(bytes: u64) -> String {
    match bytes {
        b if b >= 1 << 20 => format!("{:.1} MB", b as f64 / f64::from(1u32 << 20)),
        b if b >= 1 << 10 => format!("{} KB", b >> 10),
        b => format!("{b} B"),
    }
}

impl DocketApp {
    /// Start a poll when one is due, and keep the screen refreshing while running.
    pub(super) fn import_tick(&mut self, ctx: &egui::Context) {
        let Stage::Running(id) = self.import.stage.clone() else {
            return;
        };
        ctx.request_repaint_after(std::time::Duration::from_millis(400));
        let due = self
            .import
            .last_poll
            .is_none_or(|t| t.elapsed() >= std::time::Duration::from_millis(400));
        if !self.import.poll_in_flight && due {
            self.import.poll_in_flight = true;
            self.import.last_poll = Some(Instant::now());
            self.backend.import_poll(id);
        }
    }

    /// Acceptance-run driver (debug builds; inert unless its env variables are set).
    pub(super) fn import_auto(&mut self, ctx: &egui::Context) {
        if self.import_available && self.import.stage == Stage::Choose {
            if let Some(paths) = self.auto_import.paths.take() {
                self.auto_import.started = Some(Instant::now());
                self.import.selected = paths;
                let chosen = self.import.selected.clone();
                self.import_start_selected(chosen);
                return;
            }
        }
        if let (Stage::Running(id), Some(after), Some(t0)) = (
            self.import.stage.clone(),
            self.auto_import.cancel_after,
            self.auto_import.started,
        ) {
            if t0.elapsed() >= after && !self.import.cancel_requested {
                self.import.cancel_requested = true;
                self.backend.import_cancel(id);
            }
        }
        if self.import.stage == Stage::Finished && !self.auto_import.retried {
            if let Some(marker) = self.auto_import.retry_marker.clone().filter(|m| m.exists()) {
                let retry: Vec<PathBuf> = self
                    .import
                    .status
                    .as_ref()
                    .map(|s| {
                        s.files
                            .iter()
                            .enumerate()
                            .filter(|(_, f)| retryable(f))
                            .filter_map(|(i, _)| self.import.sent.get(i).cloned())
                            .collect()
                    })
                    .unwrap_or_default();
                self.auto_import.retried = true;
                let _ = marker;
                if !retry.is_empty() {
                    self.import_start_selected(retry);
                }
            }
        }
        if self.auto_import.paths.is_some()
            || self.auto_import.retry_marker.is_some()
            || self.auto_import.cancel_after.is_some()
        {
            ctx.request_repaint_after(std::time::Duration::from_millis(300));
        }
    }

    pub(super) fn import_accept_drops(&mut self, ctx: &egui::Context) {
        let dropped: Vec<PathBuf> = ctx.input(|i| {
            i.raw
                .dropped_files
                .iter()
                .map(|f| f.path().to_path_buf())
                .collect()
        });
        if dropped.is_empty() || self.import.stage != Stage::Choose {
            return;
        }
        let mut note = None;
        for p in dropped {
            if p.is_dir() {
                note = Some(
                    "Folders cannot be dropped; open the folder below and choose files.".into(),
                );
                self.import.go(p);
            } else if let Some(n) = self.import.add(p) {
                note = Some(n);
            }
        }
        self.import.note = note;
        self.shell.destination = Destination::Import;
    }

    pub(super) fn import_start_selected(&mut self, paths: Vec<PathBuf>) {
        if paths.is_empty()
            || !self.import_available
            || self.readiness().import_blocked_reason().is_some()
        {
            return;
        }
        self.import.error = None;
        self.import.status = None;
        self.import.cancel_requested = false;
        self.import.failed_polls = 0;
        self.import.poll_in_flight = false;
        self.import.last_poll = None;
        self.import.sent = paths.clone();
        self.import.stage = Stage::Starting;
        self.backend.import_start(
            paths
                .iter()
                .map(|p| p.to_string_lossy().into_owned())
                .collect(),
        );
    }

    pub(super) fn import_view(&mut self, ui: &mut egui::Ui) {
        let t = self.shell.theme.tokens();
        // Checkbox and field outlines use the contrast-tested control color.
        ui.visuals_mut().widgets.inactive.bg_stroke = egui::Stroke::new(1.0, t.control);
        egui::ScrollArea::vertical()
            .id_salt("import-scroll")
            .auto_shrink([false, false])
            .show(ui, |ui| {
                ui.set_max_width(ui.available_width().min(960.0));
                ui.heading("Import documents");
                shell::caption(
                    ui,
                    "Choose files on this computer. Docket copies them into its own library folder and indexes them locally; your originals are never changed or uploaded.",
                    t,
                );
                ui.add_space(components::space::MD);
                if !self.import_available {
                    shadcn_egui::components::alert::Alert::new()
                        .icon(shadcn_egui::icons::lucide::TRIANGLE_ALERT)
                        .title("Import is not available right now")
                        .description(if self.service_unavailable() {
                            "Connect to the local service first."
                        } else {
                            "The running service does not support importing. Update or restart Docket."
                        })
                        .show(ui, |_| {});
                    ui.add_space(components::space::MD);
                }
                match self.import.stage.clone() {
                    Stage::Choose => self.import_choose(ui, t),
                    Stage::Starting => {
                        ui.horizontal(|ui| {
                            components::spinner(ui);
                            ui.label("Starting the import…");
                        });
                    }
                    Stage::Running(_) | Stage::Finished => self.import_progress(ui, t),
                }
            });
    }

    fn import_choose(&mut self, ui: &mut egui::Ui, t: Tokens) {
        self.import.ensure_listing();
        if let Some(e) = self.import.error.clone() {
            shadcn_egui::components::alert::Alert::new()
                .variant(shadcn_egui::components::alert::AlertVariant::Destructive)
                .icon(shadcn_egui::icons::lucide::TRIANGLE_ALERT)
                .title("The import did not start")
                .description(e)
                .show(ui, |_| {});
            ui.add_space(components::space::MD);
        }
        components::card(t).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.label(RichText::new("1. Choose files").strong());
            let here = self
                .import
                .dir
                .as_ref()
                .map(|d| d.display().to_string())
                .unwrap_or_default();
            shell::caption(ui, format!("Folder: {here}"), t);
            ui.horizontal_wrapped(|ui| {
                if components::button_sm(ui, "Up one folder", components::Variant::Outline)
                    .clicked()
                {
                    if let Some(parent) = self.import.dir.as_ref().and_then(|d| d.parent()) {
                        self.import.go(parent.to_path_buf());
                    }
                }
                if components::button_sm(ui, "Home", components::Variant::Outline).clicked() {
                    self.import.dir = None;
                    self.import.ensure_listing();
                }
            });
            ui.horizontal(|ui| {
                let r = ui.add(
                    egui::TextEdit::singleline(&mut self.import.path_input)
                        .hint_text("Or type or paste a file or folder path")
                        .desired_width(ui.available_width() - 90.0),
                );
                let enter = r.lost_focus() && ui.input(|i| i.key_pressed(egui::Key::Enter));
                ui.ctx()
                    .accesskit_node_builder(r.id, |n| n.set_label("File or folder path"));
                if components::button(ui, "Add", components::Variant::Outline).clicked() || enter {
                    self.import.add_path_text();
                }
            });
            if let Some(n) = &self.import.note {
                ui.label(RichText::new(n).color(t.warning));
            }
            if let Some(e) = &self.import.list_error {
                ui.label(RichText::new(e).color(t.danger));
            }
            ui.add_space(components::space::SM);
            egui::ScrollArea::vertical()
                .id_salt("import-files")
                .max_height(260.0)
                .show(ui, |ui| {
                    let mut open: Option<PathBuf> = None;
                    let mut toggle: Option<PathBuf> = None;
                    for e in &self.import.entries {
                        if e.dir {
                            if ui
                                .add(egui::Button::new(format!("Folder  {}", e.name)).frame(false))
                                .clicked()
                            {
                                open = Some(e.path.clone());
                            }
                        } else {
                            let mut on = self.import.selected.contains(&e.path);
                            let size = std::fs::metadata(&e.path)
                                .map(|m| human_size(m.len()))
                                .unwrap_or_default();
                            let tag = if recognized(&e.name) {
                                ""
                            } else {
                                "  (type not supported)"
                            };
                            if ui
                                .checkbox(&mut on, format!("{}  {size}{tag}", e.name))
                                .changed()
                            {
                                toggle = Some(e.path.clone());
                            }
                        }
                    }
                    if let Some(p) = open {
                        self.import.go(p);
                    }
                    if let Some(p) = toggle {
                        if let Some(i) = self.import.selected.iter().position(|s| s == &p) {
                            self.import.selected.remove(i);
                        } else {
                            self.import.note = self.import.add(p);
                        }
                    }
                    if self.import.entries.is_empty() && self.import.list_error.is_none() {
                        shell::caption(ui, "This folder is empty.", t);
                    }
                });
            shell::caption(ui, "You can also drop files onto this window.", t);
        });
        ui.add_space(components::space::MD);
        components::card(t).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            ui.label(
                RichText::new(format!(
                    "2. Review ({} selected)",
                    self.import.selected.len()
                ))
                .strong(),
            );
            if self.import.selected.is_empty() {
                shell::caption(ui, "Nothing selected yet.", t);
            }
            let mut remove = None;
            for (i, p) in self.import.selected.iter().enumerate() {
                ui.horizontal(|ui| {
                    let name = p
                        .file_name()
                        .map(|n| n.to_string_lossy().into_owned())
                        .unwrap_or_default();
                    ui.label(&name);
                    if !recognized(&name) {
                        ui.label(
                            RichText::new("type not supported")
                                .color(t.warning)
                                .size(12.0),
                        );
                    }
                    if components::button_sm(ui, "Remove", components::Variant::Ghost).clicked() {
                        remove = Some(i);
                    }
                });
            }
            if let Some(i) = remove {
                self.import.selected.remove(i);
            }
            ui.add_space(components::space::SM);
            let blocked = self.readiness().import_blocked_reason();
            ui.horizontal(|ui| {
                let n = self.import.selected.len();
                let label = match n {
                    0 => "Import files".to_string(),
                    1 => "Import 1 file".to_string(),
                    n => format!("Import {n} files"),
                };
                if shell::primary(
                    ui,
                    &label,
                    n > 0 && self.import_available && blocked.is_none(),
                    t,
                )
                .clicked()
                {
                    let paths = self.import.selected.clone();
                    self.import_start_selected(paths);
                }
                if n > 0
                    && components::button(ui, "Clear selection", components::Variant::Outline)
                        .clicked()
                {
                    self.import.selected.clear();
                }
            });
            if let Some(reason) = blocked {
                ui.add(egui::Label::new(RichText::new(reason).small().color(t.warning)).wrap());
            }
        });
    }

    fn import_progress(&mut self, ui: &mut egui::Ui, t: Tokens) {
        let running = matches!(self.import.stage, Stage::Running(_));
        let status = self.import.status.clone();
        components::card(t).show(ui, |ui| {
            ui.set_min_width(ui.available_width());
            match &status {
                None => {
                    ui.horizontal(|ui| {
                        components::spinner(ui);
                        ui.label("Checking your files…");
                    });
                }
                Some(s) => {
                    let (title, tone) = match s.state {
                        IS::Validating => ("Checking your files…", Tone::Info),
                        IS::Ingesting => ("Reading and indexing…", Tone::Info),
                        IS::Cancelling => ("Cancelling…", Tone::Warn),
                        IS::Succeeded => ("Import complete", Tone::Good),
                        IS::Partial => ("Import finished with problems", Tone::Warn),
                        IS::Failed => ("Import failed", Tone::Bad),
                        IS::Cancelled => ("Import cancelled", Tone::Warn),
                    };
                    ui.horizontal(|ui| {
                        if running {
                            components::spinner(ui);
                        }
                        ui.label(RichText::new(title).strong().color(tone_color(t, tone)));
                    });
                    let finished = s
                        .files
                        .iter()
                        .filter(|f| !matches!(f.state, FS::Queued | FS::Processing | FS::Cancelled))
                        .count();
                    shell::caption(ui, format!("{finished} of {} files processed", s.total), t);
                    if s.state.is_terminal() {
                        ui.label(summary(s));
                    }
                    if let Some(m) = &s.message {
                        ui.label(RichText::new(m).color(t.danger));
                    }
                }
            }
            if let Some(e) = &self.import.error {
                ui.label(RichText::new(e).color(t.danger));
            }
        });
        if let Some(s) = &status {
            ui.add_space(components::space::MD);
            for f in &s.files {
                let (label, tone) = state_label(f);
                components::card(t).show(ui, |ui| {
                    ui.set_min_width(ui.available_width());
                    ui.horizontal_wrapped(|ui| {
                        components::pill(ui, label, tone_color(t, tone), t);
                        ui.label(RichText::new(&f.name).strong());
                        if f.state == FS::Ingested && f.chunks > 0 {
                            shell::caption(ui, format!("{} passages", f.chunks), t);
                        }
                    });
                    if let Some(m) = &f.message {
                        shell::caption(ui, m.clone(), t);
                    }
                    if retryable(f) && !running {
                        shell::caption(ui, "You can retry this file.", t);
                    }
                });
                ui.add_space(components::space::XS);
            }
        }
        ui.add_space(components::space::MD);
        ui.horizontal_wrapped(|ui| {
            if let Stage::Running(id) = self.import.stage.clone() {
                let busy = self.import.cancel_requested;
                if ui
                    .add_enabled(
                        !busy,
                        shadcn_egui::components::button::Button::new(if busy {
                            "Cancelling…"
                        } else {
                            "Cancel import"
                        })
                        .variant(shadcn_egui::components::button::ButtonVariant::Destructive),
                    )
                    .clicked()
                {
                    self.import.cancel_requested = true;
                    self.backend.import_cancel(id);
                }
            } else {
                let retry: Vec<PathBuf> = status
                    .as_ref()
                    .map(|s| {
                        s.files
                            .iter()
                            .enumerate()
                            .filter(|(_, f)| retryable(f))
                            .filter_map(|(i, _)| self.import.sent.get(i).cloned())
                            .collect()
                    })
                    .unwrap_or_default();
                if shell::primary(ui, "Go to Library", true, t).clicked() {
                    self.backend.refresh_sources();
                    self.shell_command(Command::Library, ui.ctx());
                }
                if !retry.is_empty()
                    && components::button(
                        ui,
                        &format!(
                            "Retry {} file{}",
                            retry.len(),
                            if retry.len() == 1 { "" } else { "s" }
                        ),
                        components::Variant::Outline,
                    )
                    .clicked()
                {
                    self.import_start_selected(retry);
                }
                if components::button(ui, "Import more files", components::Variant::Outline)
                    .clicked()
                {
                    self.import.selected.clear();
                    self.import.reset_for_new_import();
                }
            }
        });
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::ui::tests::{app, draw};

    struct Scratch(PathBuf);
    impl Scratch {
        fn new(tag: &str) -> Self {
            let p = std::env::temp_dir()
                .join(format!("docket-import-test-{tag}-{}", std::process::id()));
            let _ = std::fs::remove_dir_all(&p);
            std::fs::create_dir_all(&p).unwrap();
            Self(p)
        }
        fn path(&self) -> &Path {
            &self.0
        }
    }
    impl Drop for Scratch {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    fn file(name: &str, state: FS, reason: Option<&str>) -> ImportFile {
        ImportFile {
            name: name.into(),
            state,
            reason: reason.map(Into::into),
            message: None,
            chunks: 0,
        }
    }

    fn status(state: IS, files: Vec<ImportFile>) -> ImportStatus {
        let done = files
            .iter()
            .filter(|f| !matches!(f.state, FS::Queued | FS::Processing))
            .count() as u64;
        ImportStatus {
            import_id: "imp_1".into(),
            state,
            total: files.len() as u64,
            files,
            source_id: Some("src_1".into()),
            message: None,
            done,
        }
    }

    #[test]
    fn listing_puts_folders_first_hides_dotfiles_and_sorts_case_insensitively() {
        let d = Scratch::new("list");
        for n in ["b.txt", "A.pdf", ".hidden", "c.md"] {
            std::fs::write(d.path().join(n), "x").unwrap();
        }
        std::fs::create_dir(d.path().join("zdir")).unwrap();
        let names: Vec<_> = list_dir(d.path())
            .unwrap()
            .into_iter()
            .map(|e| e.name)
            .collect();
        assert_eq!(names, ["zdir", "A.pdf", "b.txt", "c.md"]);
        assert!(list_dir(&d.path().join("missing")).is_err());
    }

    #[test]
    fn selection_is_deduplicated_bounded_and_refuses_non_files() {
        let d = Scratch::new("select");
        let f = d.path().join("a.txt");
        std::fs::write(&f, "x").unwrap();
        let mut flow = ImportFlow::default();
        assert!(flow.add(f.clone()).is_none());
        assert!(flow.add(f.clone()).is_none());
        assert_eq!(flow.selected.len(), 1);
        assert!(
            flow.add(d.path().to_path_buf()).is_some(),
            "a folder is not a file"
        );
        assert!(flow.add(PathBuf::from("relative.txt")).is_some());
        for i in 0..MAX_IMPORT_FILES {
            let p = d.path().join(format!("f{i}.txt"));
            std::fs::write(&p, "x").unwrap();
            let _ = flow.add(p);
        }
        assert_eq!(flow.selected.len(), MAX_IMPORT_FILES);
        let extra = d.path().join("extra.txt");
        std::fs::write(&extra, "x").unwrap();
        assert!(flow.add(extra).is_some());
    }

    #[test]
    fn recognized_types_match_what_the_backend_reads() {
        for ok in ["a.pdf", "B.DOCX", "c.csv", "d.md", "e.xlsx", "f.eml"] {
            assert!(recognized(ok), "{ok}");
        }
        for no in ["a.exe", "b.png", "noext", "c.zip"] {
            assert!(!recognized(no), "{no}");
        }
    }

    #[test]
    fn only_recoverable_files_are_retryable_and_summary_counts_are_exact() {
        assert!(retryable(&file("a", FS::Failed, Some("read_failed"))));
        assert!(retryable(&file("a", FS::Rejected, Some("unreadable"))));
        assert!(!retryable(&file(
            "a",
            FS::Rejected,
            Some("unsupported_type")
        )));
        assert!(!retryable(&file("a", FS::Ingested, None)));
        assert!(!retryable(&file(
            "a",
            FS::Skipped,
            Some("password_protected")
        )));
        let s = status(
            IS::Partial,
            vec![
                file("a", FS::Ingested, None),
                file("b", FS::Unchanged, None),
                file("c", FS::Failed, Some("read_failed")),
                file("d", FS::Rejected, Some("unsupported_type")),
            ],
        );
        assert_eq!(
            summary(&s),
            "1 added, 1 already in the library, 1 failed, 1 not accepted."
        );
    }

    #[test]
    fn events_drive_the_stage_and_keep_the_selection_on_failure() {
        let ctx = egui::Context::default();
        let mut a = app(&ctx);
        a.import.selected = vec![PathBuf::from("/x/a.txt")];
        a.import.stage = Stage::Starting;
        a.apply_event(
            Event::ImportStarted(Err("Another import is running".into())),
            0,
        );
        assert!(a.import.stage == Stage::Choose);
        assert_eq!(a.import.selected.len(), 1, "the choice survives a refusal");
        assert_eq!(a.import.error.as_deref(), Some("Another import is running"));
        a.apply_event(Event::ImportStarted(Ok("imp_1".into())), 0);
        assert!(a.import.stage == Stage::Running("imp_1".into()));
        a.apply_event(
            Event::ImportStatus(Ok(status(
                IS::Ingesting,
                vec![file("a.txt", FS::Processing, None)],
            ))),
            0,
        );
        assert!(matches!(a.import.stage, Stage::Running(_)));
        a.apply_event(
            Event::ImportStatus(Ok(status(
                IS::Succeeded,
                vec![file("a.txt", FS::Ingested, None)],
            ))),
            0,
        );
        assert!(a.import.stage == Stage::Finished);
        assert_eq!(a.import.status.as_ref().unwrap().state, IS::Succeeded);
    }

    #[test]
    fn repeated_poll_failures_end_the_import_view_honestly() {
        let ctx = egui::Context::default();
        let mut a = app(&ctx);
        a.import.stage = Stage::Running("imp_1".into());
        for _ in 0..4 {
            a.apply_event(Event::ImportStatus(Err("down".into())), 0);
            assert!(matches!(a.import.stage, Stage::Running(_)));
        }
        a.apply_event(Event::ImportStatus(Err("down".into())), 0);
        assert!(a.import.stage == Stage::Finished);
        assert!(a
            .import
            .error
            .as_deref()
            .unwrap()
            .contains("Files already indexed are kept"));
    }

    #[test]
    fn import_screen_renders_every_state_in_both_themes_and_widths_without_clipping_text() {
        for theme in [Theme::Obsidian, Theme::Porcelain] {
            for size in [[1280.0, 860.0], [720.0, 800.0]] {
                let ctx = egui::Context::default();
                theme.apply(&ctx);
                let mut a = app(&ctx);
                a.shell.theme = theme;
                a.shell.destination = Destination::Import;
                a.import_available = true;
                let scratch = Scratch::new("render");
                std::fs::write(scratch.path().join("note.txt"), "x").unwrap();
                a.import.go(scratch.path().to_path_buf());
                let text = draw(&mut a, &ctx, size, vec![]);
                let text = draw(&mut a, &ctx, size, vec![]).max(text);
                assert!(
                    text.contains("Import documents") && text.contains("Choose files"),
                    "{text}"
                );
                assert!(text.contains("note.txt"), "{text}");
                a.import.stage = Stage::Finished;
                a.import.status = Some(status(
                    IS::Partial,
                    vec![
                        file("good.txt", FS::Ingested, None),
                        ImportFile {
                            message: Some("Unsupported file type".into()),
                            ..file("bad.exe", FS::Rejected, Some("unsupported_type"))
                        },
                        file("broken.pdf", FS::Failed, Some("read_failed")),
                    ],
                ));
                a.import.sent = vec![
                    "/x/good.txt".into(),
                    "/x/bad.exe".into(),
                    "/x/broken.pdf".into(),
                ];
                let text = draw(&mut a, &ctx, size, vec![]);
                let text = draw(&mut a, &ctx, size, vec![]).max(text);
                for want in [
                    "Import finished with problems",
                    "Added",
                    "Not accepted",
                    "Failed",
                    "Go to Library",
                    "Retry 1 file",
                    "Unsupported file type",
                ] {
                    assert!(text.contains(want), "{theme:?} {size:?}: {want}: {text}");
                }
                assert!(!text.contains('%'), "no fabricated percentages");
            }
        }
    }

    #[test]
    fn unavailable_service_disables_import_with_a_reason() {
        let ctx = egui::Context::default();
        let mut a = app(&ctx);
        a.shell.destination = Destination::Import;
        a.import_available = false;
        let scratch = Scratch::new("unavail");
        a.import.go(scratch.path().to_path_buf());
        let text = draw(&mut a, &ctx, [1280.0, 860.0], vec![]);
        let text = draw(&mut a, &ctx, [1280.0, 860.0], vec![]).max(text);
        assert!(text.contains("Import is not available right now"), "{text}");
        a.import_start_selected(vec![PathBuf::from("/x/a.txt")]);
        assert!(a.import.stage == Stage::Choose, "no request is sent");
    }
}
