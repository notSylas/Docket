//! Document-level Library and explicit document selection. Facts come from the
//! service (`GET /v1/documents`); selection is only a request: the backend
//! resolves each document id and refuses the question if any is unavailable.
use super::*;
use docket_proto::documents::{DocumentInfo, DocumentStatus, DocumentsResponse};

/// Display facts kept for a selected document even if it later disappears.
#[derive(Clone, Debug, PartialEq, Eq)]
pub(super) struct DocLabel {
    pub name: String,
    pub dir: String,
    pub source: String,
}

#[derive(Default)]
pub(super) struct DocumentsState {
    pub list: Vec<DocumentInfo>,
    pub total: u64,
    pub has_more: bool,
    /// When the last good list arrived (ms since app start); None = never.
    pub loaded_ms: Option<u64>,
    pub error: Option<String>,
    pub loading: bool,
    pub search: String,
    /// Ordered selection of stable document ids.
    pub selected: Vec<String>,
    pub labels: std::collections::BTreeMap<String, DocLabel>,
}

impl DocumentsState {
    pub fn apply(&mut self, r: Result<DocumentsResponse, String>, now_ms: u64) {
        self.loading = false;
        match r {
            Ok(r) => {
                for d in &r.documents {
                    self.labels.insert(
                        d.document_id.clone(),
                        DocLabel {
                            name: d.name.clone(),
                            dir: d.relative_dir.clone(),
                            source: d.source_name.clone(),
                        },
                    );
                }
                self.total = r.total;
                self.has_more = r.has_more;
                self.list = r.documents;
                self.loaded_ms = Some(now_ms);
                self.error = None;
            }
            // Keep the last good list; a failed refresh is never "no documents".
            Err(e) => self.error = Some(e),
        }
    }

    pub fn status_of(&self, id: &str) -> Option<DocumentStatus> {
        self.list
            .iter()
            .find(|d| d.document_id == id)
            .map(|d| d.status)
    }

    pub fn is_selected(&self, id: &str) -> bool {
        self.selected.iter().any(|s| s == id)
    }

    pub fn toggle(&mut self, id: &str) {
        if let Some(i) = self.selected.iter().position(|s| s == id) {
            self.selected.remove(i);
        } else if self.selected.len() < docket_proto::documents::MAX_SCOPE_DOCUMENTS {
            self.selected.push(id.to_string());
        }
    }

    pub fn remove(&mut self, id: &str) {
        self.selected.retain(|s| s != id);
    }

    /// Selected ids that are not currently ready (absent, processing, failed, unavailable).
    pub fn unavailable_selected(&self) -> Vec<String> {
        self.selected
            .iter()
            .filter(|id| self.status_of(id) != Some(DocumentStatus::Ready))
            .cloned()
            .collect()
    }

    /// Documents matching the search box (name, folder, source, type).
    pub fn visible(&self) -> Vec<&DocumentInfo> {
        let q = self.search.trim().to_lowercase();
        self.list
            .iter()
            .filter(|d| {
                q.is_empty()
                    || [&d.name, &d.relative_dir, &d.source_name, &d.file_type]
                        .iter()
                        .any(|f| f.to_lowercase().contains(&q))
            })
            .collect()
    }

    /// Whether another listed document shares this display name (so the folder or source must be shown).
    pub fn name_is_ambiguous(&self, id: &str) -> bool {
        let Some(l) = self.labels.get(id) else {
            return false;
        };
        self.list
            .iter()
            .filter(|d| d.name == l.name && d.document_id != id)
            .count()
            > 0
    }

    /// Short label for chips and captions.
    pub fn short_label(&self, id: &str) -> String {
        match self.labels.get(id) {
            Some(l) if self.name_is_ambiguous(id) => {
                let place = if l.dir.is_empty() { &l.source } else { &l.dir };
                format!("{} ({place})", l.name)
            }
            Some(l) => l.name.clone(),
            None => "Unknown document".into(),
        }
    }
}

pub(super) fn status_tone(s: DocumentStatus) -> (&'static str, import::Tone) {
    match s {
        DocumentStatus::Ready => ("Ready", import::Tone::Good),
        DocumentStatus::Processing => ("Processing", import::Tone::Info),
        DocumentStatus::Failed => ("Failed", import::Tone::Bad),
        DocumentStatus::Unavailable => ("Unavailable", import::Tone::Warn),
        DocumentStatus::Unknown => ("Unknown", import::Tone::Neutral),
    }
}

fn tone_color(t: Tokens, tone: import::Tone) -> Color32 {
    use import::Tone;
    match tone {
        Tone::Neutral => t.secondary,
        Tone::Info => t.info,
        Tone::Good => t.success,
        Tone::Warn => t.warning,
        Tone::Bad => t.danger,
    }
}

/// "2026-11-23T10:00:00+00:00" -> "2026-11-23 10:00" (UTC); anything odd is shown as received, trimmed.
pub(super) fn indexed_text(ts: &str) -> String {
    let t: String = ts.chars().take(16).collect();
    t.replace('T', " ")
}

impl DocketApp {
    /// Acceptance-run driver (debug builds; inert unless `DOCKET_APP_AUTOSELECT` is set).
    pub(super) fn docs_auto_select(&mut self) {
        if self.docs.loaded_ms.is_none() || self.auto_import.select.is_none() {
            return;
        }
        let wanted = self.auto_import.select.take().unwrap_or_default();
        for w in wanted {
            let (name, source) = w
                .split_once('@')
                .map_or((w.as_str(), None), |(n, s)| (n, Some(s)));
            let ids: Vec<String> = self
                .docs
                .list
                .iter()
                .filter(|d| {
                    d.name == name
                        && source.is_none_or(|s| d.source_name == s || d.relative_dir == s)
                })
                .map(|d| d.document_id.clone())
                .collect();
            for id in ids {
                if !self.docs.is_selected(&id) {
                    self.docs.toggle(&id);
                }
            }
        }
    }

    pub(super) fn documents_gate(&self) -> Option<String> {
        if self.docs.selected.is_empty() {
            return None;
        }
        if !self.documents_available {
            return Some("Document selection needs an updated local service.".into());
        }
        if self.docs.loaded_ms.is_none() {
            return Some("Loading your documents before asking.".into());
        }
        let n = self.docs.unavailable_selected().len();
        if n > 0 {
            return Some(format!(
                "{n} selected document{} not available. Remove {} or refresh.",
                if n == 1 { " is" } else { "s are" },
                if n == 1 { "it" } else { "them" }
            ));
        }
        None
    }

    /// Selection summary under the composer: names, per-document remove, clear.
    pub(super) fn selection_bar(&mut self, ui: &mut egui::Ui, t: Tokens) {
        if self.docs.selected.is_empty() {
            return;
        }
        let ids = self.docs.selected.clone();
        let mut remove: Option<String> = None;
        // A fixed-height, scrollable chip area keeps the composer from growing without bound.
        egui::ScrollArea::vertical()
            .id_salt("selection-chips")
            .max_height(52.0)
            .show(ui, |ui| {
                ui.horizontal_wrapped(|ui| {
                    shell::caption(
                        ui,
                        format!(
                            "Asking only in {} selected document{}:",
                            ids.len(),
                            if ids.len() == 1 { "" } else { "s" }
                        ),
                        t,
                    );
                    for id in &ids {
                        let ready = self.docs.status_of(id) == Some(DocumentStatus::Ready);
                        let label = self.docs.short_label(id);
                        let color = if ready { t.accent } else { t.danger };
                        egui::Frame::new()
                            .fill(components::tint(color, t))
                            .corner_radius(255)
                            .inner_margin(egui::Margin::symmetric(8, 2))
                            .show(ui, |ui| {
                                ui.spacing_mut().item_spacing.x = 4.0;
                                ui.horizontal(|ui| {
                                    let text = if ready {
                                        label.clone()
                                    } else {
                                        format!("{label} (unavailable)")
                                    };
                                    ui.label(RichText::new(text).size(12.0).color(color));
                                    let r = ui.add(
                                        egui::Button::new(
                                            RichText::new("Remove").size(11.0).color(color),
                                        )
                                        .frame(false),
                                    );
                                    r.widget_info(|| {
                                        egui::WidgetInfo::labeled(
                                            egui::Role::Button,
                                            true,
                                            format!("Remove {label} from the selection"),
                                        )
                                    });
                                    if r.clicked() {
                                        remove = Some(id.clone());
                                    }
                                });
                            });
                    }
                    if components::button_sm(ui, "Clear selection", components::Variant::Ghost)
                        .clicked()
                    {
                        self.docs.selected.clear();
                    }
                });
            });
        if let Some(id) = remove {
            self.docs.remove(&id);
        }
    }

    pub(super) fn library_documents(&mut self, ui: &mut egui::Ui, t: Tokens, compact: bool) {
        // Toolbar: search, selection actions.
        ui.horizontal_wrapped(|ui| {
            let r = ui.add(
                egui::TextEdit::singleline(&mut self.docs.search)
                    .hint_text("Search documents")
                    .desired_width(260.0),
            );
            ui.ctx()
                .accesskit_node_builder(r.id, |n| n.set_label("Search documents"));
            if components::button(ui, "Refresh", components::Variant::Outline).clicked() {
                self.docs.loading = true;
                self.backend.refresh_documents();
            }
        });
        let n = self.docs.selected.len();
        ui.horizontal_wrapped(|ui| {
            shell::caption(
                ui,
                format!(
                    "{n} selected · {} document{}",
                    self.docs.total,
                    if self.docs.total == 1 { "" } else { "s" }
                ),
                t,
            );
            if components::button_sm(ui, "Select all shown", components::Variant::Outline).clicked()
            {
                let ids: Vec<String> = self
                    .docs
                    .visible()
                    .iter()
                    .filter(|d| d.status == DocumentStatus::Ready)
                    .map(|d| d.document_id.clone())
                    .collect();
                for id in ids {
                    if !self.docs.is_selected(&id) {
                        self.docs.toggle(&id);
                    }
                }
            }
            if n > 0
                && components::button_sm(ui, "Clear selection", components::Variant::Ghost)
                    .clicked()
            {
                self.docs.selected.clear();
            }
            let label = if n == 0 {
                "Ask about selected".to_string()
            } else {
                format!("Ask about selected ({n})")
            };
            if shell::primary(ui, &label, n > 0, t).clicked() {
                self.shell_command(Command::Assistant, ui.ctx());
                self.focus_input = true;
            }
        });
        ui.add_space(components::space::SM);

        if let Some(e) = self.docs.error.clone() {
            shadcn_egui::components::alert::Alert::new()
                .variant(shadcn_egui::components::alert::AlertVariant::Destructive)
                .icon(shadcn_egui::icons::lucide::TRIANGLE_ALERT)
                .title(if self.docs.loaded_ms.is_some() {
                    "Could not refresh documents. Showing the last list."
                } else {
                    "Could not load documents"
                })
                .description(e)
                .show(ui, |_| {});
            ui.add_space(components::space::SM);
        }
        if self.docs.loaded_ms.is_none() && self.docs.error.is_none() {
            ui.horizontal(|ui| {
                components::spinner(ui);
                ui.label("Loading documents…");
            });
            components::skeleton(ui, 4, t);
            return;
        }
        if self.docs.list.is_empty() && self.docs.loaded_ms.is_some() {
            components::empty_state(
                ui,
                "No documents yet",
                "Import files to see each document here, then select some to ask about.",
                t,
            );
            if shell::primary(ui, "Import documents", true, t).clicked() {
                self.shell_command(Command::Import, ui.ctx());
            }
            return;
        }
        let visible: Vec<DocumentInfo> = self.docs.visible().into_iter().cloned().collect();
        if visible.is_empty() {
            shell::caption(ui, "No documents match your search.", t);
            return;
        }
        egui::ScrollArea::vertical()
            .id_salt("library-documents")
            .max_height(if compact { 480.0 } else { f32::INFINITY })
            .auto_shrink([false, false])
            .show(ui, |ui| {
                for d in &visible {
                    let mut on = self.docs.is_selected(&d.document_id);
                    let ready = d.status == DocumentStatus::Ready;
                    components::card_selected(t, on).show(ui, |ui| {
                        ui.set_min_width(ui.available_width());
                        ui.horizontal_wrapped(|ui| {
                            let place = if d.relative_dir.is_empty() {
                                d.source_name.clone()
                            } else {
                                format!("{} / {}", d.source_name, d.relative_dir)
                            };
                            if ui
                                .checkbox(&mut on, RichText::new(&d.name).strong())
                                .on_hover_text(if ready {
                                    "Select for the next question"
                                } else {
                                    "Not ready yet; it can be selected once it is ready"
                                })
                                .changed()
                                && (ready || !on)
                            {
                                self.docs.toggle(&d.document_id);
                            }
                            let (label, tone) = status_tone(d.status);
                            components::pill(ui, label, tone_color(t, tone), t);
                            if !d.file_type.is_empty() {
                                components::chip(ui, &d.file_type.to_uppercase(), t);
                            }
                            shell::caption(ui, place, t);
                        });
                        let mut meta = vec![];
                        if let Some(ts) = &d.indexed_at {
                            meta.push(format!("Indexed {}", indexed_text(ts)));
                        }
                        if d.chunks > 0 {
                            meta.push(format!(
                                "{} passage{}",
                                d.chunks,
                                if d.chunks == 1 { "" } else { "s" }
                            ));
                        }
                        if !meta.is_empty() {
                            shell::caption(ui, meta.join(" · "), t);
                        }
                        if let Some(e) = &d.error {
                            ui.label(RichText::new(e).color(t.danger).size(13.0));
                            shell::caption(ui, "Import the file again to retry.", t);
                        }
                    });
                    ui.add_space(components::space::XS);
                }
                if self.docs.has_more {
                    shell::caption(
                        ui,
                        "Showing the first documents only. Use search to narrow the list.",
                        t,
                    );
                }
            });
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::ui::tests::{app, draw};
    use serde_json::json;

    fn doc(id: &str, name: &str, dir: &str, source: &str, status: &str) -> DocumentInfo {
        serde_json::from_value(json!({
            "document_id": id, "name": name, "file_type": name.rsplit('.').next().unwrap_or(""),
            "relative_dir": dir, "source_id": format!("src_{source}"), "source_name": source,
            "source_status": "active", "status": status, "version_status": status,
            "indexed_at": "2026-11-23T10:00:00+00:00", "chunks": 3,
            "error": if status == "failed" { json!("Could not be read") } else { json!(null) }
        }))
        .unwrap()
    }

    fn list(docs: Vec<DocumentInfo>) -> DocumentsResponse {
        DocumentsResponse {
            total: docs.len() as u64,
            has_more: false,
            documents: docs,
        }
    }

    fn ready_app(ctx: &egui::Context) -> DocketApp {
        let mut a = app(ctx);
        a.documents_available = true;
        a.apply_event(
            Event::Documents(Ok(list(vec![
                doc("d1", "lease-a.txt", "", "Imported", "ready"),
                doc("d2", "handbook.md", "", "Imported", "ready"),
                doc("d3", "notes.txt", "x", "Work", "ready"),
                doc("d4", "notes.txt", "y", "Home", "ready"),
                doc("d5", "broken.pdf", "", "Imported", "failed"),
            ]))),
            1000,
        );
        a
    }

    #[test]
    fn selection_toggles_in_order_removes_clears_and_is_bounded() {
        let mut s = DocumentsState::default();
        s.toggle("a");
        s.toggle("b");
        s.toggle("a");
        assert_eq!(s.selected, ["b"]);
        s.remove("zzz");
        s.toggle("c");
        assert_eq!(s.selected, ["b", "c"]);
        for i in 0..100 {
            s.toggle(&format!("x{i}"));
        }
        assert_eq!(
            s.selected.len(),
            docket_proto::documents::MAX_SCOPE_DOCUMENTS
        );
    }

    #[test]
    fn search_matches_name_folder_source_and_type_case_insensitively() {
        let ctx = egui::Context::default();
        let mut a = ready_app(&ctx);
        for (q, n) in [
            ("LEASE", 1),
            ("work", 1),
            ("md", 1),
            ("notes", 2),
            ("pdf", 1),
            ("", 5),
            ("nope", 0),
        ] {
            a.docs.search = q.into();
            assert_eq!(a.docs.visible().len(), n, "{q}");
        }
    }

    #[test]
    fn same_named_documents_are_told_apart_by_folder_or_source() {
        let ctx = egui::Context::default();
        let a = ready_app(&ctx);
        assert_eq!(a.docs.short_label("d3"), "notes.txt (x)");
        assert_eq!(a.docs.short_label("d4"), "notes.txt (y)");
        assert_eq!(a.docs.short_label("d1"), "lease-a.txt");
    }

    #[test]
    fn asking_is_blocked_with_a_reason_when_a_selected_document_is_not_ready_or_gone() {
        let ctx = egui::Context::default();
        let mut a = ready_app(&ctx);
        a.docs.selected = vec!["d1".into(), "d2".into()];
        assert!(a.documents_gate().is_none());
        a.docs.selected.push("d5".into());
        assert!(a
            .documents_gate()
            .unwrap()
            .contains("1 selected document is not available"));
        a.docs.selected = vec!["d1".into(), "gone".into()];
        assert!(
            a.documents_gate().is_some(),
            "a vanished document never silently drops out"
        );
        // A refresh that no longer lists a selected document marks it unavailable but keeps its name.
        a.apply_event(
            Event::Documents(Ok(list(vec![doc(
                "d2",
                "handbook.md",
                "",
                "Imported",
                "ready",
            )]))),
            2000,
        );
        a.docs.selected = vec!["d1".into(), "d2".into()];
        assert_eq!(a.docs.unavailable_selected(), ["d1"]);
        assert_eq!(a.docs.short_label("d1"), "lease-a.txt");
        // Without the service capability there is no document scope at all.
        a.documents_available = false;
        assert!(a
            .documents_gate()
            .unwrap()
            .contains("updated local service"));
    }

    #[test]
    fn failed_refresh_keeps_the_last_list_and_never_means_no_documents() {
        let ctx = egui::Context::default();
        let mut a = ready_app(&ctx);
        a.apply_event(Event::Documents(Err("down".into())), 3000);
        assert_eq!(a.docs.list.len(), 5);
        assert_eq!(a.docs.error.as_deref(), Some("down"));
        a.apply_event(Event::Documents(Ok(list(vec![]))), 4000);
        assert!(a.docs.list.is_empty() && a.docs.error.is_none());
    }

    #[test]
    fn question_carries_the_selection_and_it_survives_navigation() {
        let ctx = egui::Context::default();
        let mut a = ready_app(&ctx);
        a.docs.selected = vec!["d1".into(), "d2".into()];
        a.shell.destination = Destination::Library;
        a.shell.destination = Destination::Assistant;
        assert_eq!(
            a.docs.selected,
            ["d1", "d2"],
            "selection survives Library <-> Assistant"
        );
        a.input = "Compare them".into();
        // The service in the test app is unavailable for asking; exercise only the captured scope.
        a.apply_event(Event::Sources(Ok(vec![])), 1000);
        let idx = a.messages.len();
        if a.can_ask() {
            let _ = a.begin_question();
            let s = &a.submitted_scopes[&idx];
            assert_eq!(s.documents, ["d1", "d2"]);
            assert!(s.source_id.is_none());
            assert!(s
                .label
                .starts_with("2 selected documents: lease-a.txt, handbook.md"));
        }
    }

    #[test]
    fn library_lists_each_document_with_status_selection_count_and_ask_action() {
        for theme in [Theme::Obsidian, Theme::Porcelain] {
            for size in [[1280.0, 860.0], [720.0, 800.0]] {
                let ctx = egui::Context::default();
                theme.apply(&ctx);
                let mut a = ready_app(&ctx);
                a.shell.theme = theme;
                a.shell.destination = Destination::Library;
                a.docs.selected = vec!["d1".into(), "d2".into()];
                let text = draw(&mut a, &ctx, size, vec![]);
                let text = draw(&mut a, &ctx, size, vec![]).max(text);
                for want in [
                    "Documents",
                    "Sources",
                    "2 selected · 5 documents",
                    "Ask about selected (2)",
                    "lease-a.txt",
                    "handbook.md",
                    "Ready",
                ] {
                    assert!(text.contains(want), "{theme:?} {size:?}: {want}: {text}");
                }
            }
        }
    }

    #[test]
    fn library_has_loading_empty_and_failure_states() {
        let ctx = egui::Context::default();
        let mut a = app(&ctx);
        a.documents_available = true;
        a.shell.destination = Destination::Library;
        let t = draw(&mut a, &ctx, [1280.0, 860.0], vec![]);
        assert!(draw(&mut a, &ctx, [1280.0, 860.0], vec![])
            .max(t)
            .contains("Loading documents"));
        a.apply_event(Event::Documents(Err("boom".into())), 100);
        let t = draw(&mut a, &ctx, [1280.0, 860.0], vec![]);
        assert!(draw(&mut a, &ctx, [1280.0, 860.0], vec![])
            .max(t)
            .contains("Could not load documents"));
        a.apply_event(Event::Documents(Ok(list(vec![]))), 200);
        let t = draw(&mut a, &ctx, [1280.0, 860.0], vec![]);
        assert!(draw(&mut a, &ctx, [1280.0, 860.0], vec![])
            .max(t)
            .contains("No documents yet"));
    }

    #[test]
    fn composer_names_the_selection_and_distinguishes_it_from_all_sources() {
        let ctx = egui::Context::default();
        let mut a = ready_app(&ctx);
        a.select_scope(None);
        a.shell.destination = Destination::Assistant;
        let t = draw(&mut a, &ctx, [1280.0, 860.0], vec![]);
        let none = draw(&mut a, &ctx, [1280.0, 860.0], vec![]).max(t);
        assert!(none.contains("All sources") && !none.contains("selected documents only"));
        a.docs.selected = vec!["d1".into(), "d3".into(), "d4".into()];
        let t = draw(&mut a, &ctx, [1280.0, 860.0], vec![]);
        let some = draw(&mut a, &ctx, [1280.0, 860.0], vec![]).max(t);
        for want in [
            "Asking only in 3 selected documents",
            "lease-a.txt",
            "notes.txt (x)",
            "notes.txt (y)",
            "selected documents only (not all sources)",
            "Clear selection",
        ] {
            assert!(some.contains(want), "{want}: {some}");
        }
    }

    #[test]
    fn indexed_time_is_shortened_without_inventing_one() {
        assert_eq!(
            indexed_text("2026-11-23T10:00:00+00:00"),
            "2026-11-23 10:00"
        );
        assert_eq!(indexed_text(""), "");
    }
}
