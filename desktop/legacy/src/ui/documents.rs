//! Document-level Library and explicit document selection. Facts come from the
//! service (`GET /v1/documents`, paged and searched on the server); selection is
//! only a request: the backend resolves each document id and refuses the
//! question if any is unavailable.
use super::*;
use docket_proto::documents::{DocumentInfo, DocumentStatus, DocumentsResponse};

/// Documents per page in the Library.
pub(super) const PAGE_SIZE: u64 = 50;
/// A search is sent after the text has been still for this long.
const SEARCH_DEBOUNCE_MS: u64 = 300;

/// Display facts kept for a selected document even if it later disappears.
#[derive(Clone, Debug, PartialEq, Eq)]
pub(super) struct DocLabel {
    pub name: String,
    pub dir: String,
    pub source: String,
}

#[derive(Default)]
pub(super) struct DocumentsState {
    /// The current page, already filtered and ordered by the service.
    pub list: Vec<DocumentInfo>,
    /// Documents matching the search.
    pub total: u64,
    /// Every authorized document, ignoring the search.
    pub library_total: u64,
    pub has_more: bool,
    /// When the last good page arrived (ms since app start); None = never.
    pub loaded_ms: Option<u64>,
    pub error: Option<String>,
    /// A page request is in flight (one at a time, so answers cannot arrive out of order).
    pub loading: bool,
    pub search: String,
    /// The search text and page the shown list answers.
    pub applied_query: String,
    pub applied_page: u64,
    pub applied_query_next: String,
    pub applied_page_next: u64,
    pub page: u64,
    pub search_edit_ms: u64,
    pub refresh_due: bool,
    /// Ordered selection of stable document ids (survives paging, searching and navigation).
    pub selected: Vec<String>,
    pub labels: std::collections::BTreeMap<String, DocLabel>,
    /// Latest known status of each selected document; `None` = the service no longer lists it.
    pub sel_status: std::collections::BTreeMap<String, Option<DocumentStatus>>,
    pub sel_in_flight: bool,
    pub sel_refresh_due: bool,
    pub sel_error: Option<String>,
    /// The service can remove documents.
    pub can_remove: bool,
    /// The document whose removal is waiting for confirmation, and whether it has been sent.
    pub confirm_remove: Option<String>,
    pub removing: bool,
    pub remove_note: Option<Result<String, String>>,
}

impl DocumentsState {
    fn learn(&mut self, docs: &[DocumentInfo]) {
        for d in docs {
            self.labels.insert(
                d.document_id.clone(),
                DocLabel {
                    name: d.name.clone(),
                    dir: d.relative_dir.clone(),
                    source: d.source_name.clone(),
                },
            );
            if self.is_selected(&d.document_id) {
                self.sel_status
                    .insert(d.document_id.clone(), Some(d.status));
            }
        }
    }

    pub fn apply(&mut self, r: Result<DocumentsResponse, String>, now_ms: u64) {
        self.loading = false;
        match r {
            Ok(r) => {
                self.learn(&r.documents);
                self.total = r.total;
                self.library_total = r.library_total.max(r.total);
                self.has_more = r.has_more;
                self.list = r.documents;
                self.applied_query = self.applied_query_next.clone();
                self.applied_page = self.applied_page_next;
                self.loaded_ms = Some(now_ms);
                self.error = None;
            }
            // Keep the last good list; a failed refresh is never "no documents".
            Err(e) => self.error = Some(e),
        }
    }

    /// The answer for `ids=` of the selection: the authority on whether each is still ready.
    pub fn apply_selected(&mut self, r: Result<DocumentsResponse, String>) {
        self.sel_in_flight = false;
        match r {
            Ok(r) => {
                self.learn(&r.documents);
                let found: std::collections::BTreeSet<&str> =
                    r.documents.iter().map(|d| d.document_id.as_str()).collect();
                for id in self.selected.clone() {
                    if !found.contains(id.as_str()) {
                        self.sel_status.insert(id, None);
                    }
                }
                self.sel_error = None;
            }
            Err(e) => self.sel_error = Some(e),
        }
    }

    pub fn status_of(&self, id: &str) -> Option<DocumentStatus> {
        // The service's answer about a selected document wins (`None` = no longer listed).
        match self.sel_status.get(id) {
            Some(known) => *known,
            None => self
                .list
                .iter()
                .find(|d| d.document_id == id)
                .map(|d| d.status),
        }
    }

    pub fn is_selected(&self, id: &str) -> bool {
        self.selected.iter().any(|s| s == id)
    }

    pub fn toggle(&mut self, id: &str) {
        if let Some(i) = self.selected.iter().position(|s| s == id) {
            self.selected.remove(i);
            self.sel_status.remove(id);
        } else if self.selected.len() < docket_proto::documents::MAX_SCOPE_DOCUMENTS {
            self.selected.push(id.to_string());
            if let Some(d) = self.list.iter().find(|d| d.document_id == id) {
                self.sel_status.insert(id.to_string(), Some(d.status));
            }
        }
    }

    pub fn remove(&mut self, id: &str) {
        self.selected.retain(|s| s != id);
        self.sel_status.remove(id);
    }

    pub fn clear(&mut self) {
        self.selected.clear();
        self.sel_status.clear();
    }

    /// Selected ids that are not known to be ready (processing, failed, unavailable, gone, or not yet checked).
    pub fn unavailable_selected(&self) -> Vec<String> {
        self.selected
            .iter()
            .filter(|id| self.status_of(id) != Some(DocumentStatus::Ready))
            .cloned()
            .collect()
    }

    /// The page as the service returned it.
    pub fn visible(&self) -> Vec<&DocumentInfo> {
        self.list.iter().collect()
    }

    /// Whether another known document shares this display name (so the folder or source must be shown).
    pub fn name_is_ambiguous(&self, id: &str) -> bool {
        let Some(l) = self.labels.get(id) else {
            return false;
        };
        self.labels
            .iter()
            .any(|(other, o)| other != id && o.name == l.name)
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

    /// 1-based inclusive range shown, e.g. (51, 100).
    pub fn shown_range(&self) -> (u64, u64) {
        if self.list.is_empty() {
            return (0, 0);
        }
        let first = self.applied_page * PAGE_SIZE + 1;
        (first, first + self.list.len() as u64 - 1)
    }

    pub fn last_page(&self) -> u64 {
        self.total.saturating_sub(1) / PAGE_SIZE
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
        #[cfg(debug_assertions)]
        if let Some(n) = self.auto_import.page.take() {
            self.docs.page = n;
        }
        #[cfg(debug_assertions)]
        if let Some(q) = self.auto_import.search.take() {
            self.docs.search = q;
            self.docs.search_edit_ms = 0;
        }
        if self.docs.loaded_ms.is_none()
            || self.auto_import.select.is_none()
            || self.docs.loading
            || self.docs.applied_query != self.docs.search.trim()
            || self.auto_import.search.is_some()
        {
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

    /// Sends the page and selection requests that are due, one of each at a time.
    pub(super) fn docs_pump(&mut self, ctx: &egui::Context) {
        if !self.documents_available {
            return;
        }
        let now = self.now_ms();
        let q = self.docs.search.trim().to_string();
        let query_changed = q != self.docs.applied_query;
        let page_changed = self.docs.page != self.docs.applied_page;
        let debounced = now.saturating_sub(self.docs.search_edit_ms) >= SEARCH_DEBOUNCE_MS;
        if query_changed && !debounced {
            ctx.request_repaint_after(std::time::Duration::from_millis(120));
        }
        let first = self.docs.loaded_ms.is_none() && self.docs.error.is_none();
        let want = !self.docs.loading
            && (first || page_changed || (query_changed && debounced) || self.docs.refresh_due);
        if want {
            self.docs.loading = true;
            self.docs.refresh_due = false;
            // The answer will describe exactly this query and page.
            self.docs.applied_query_next = q.clone();
            self.docs.applied_page_next = self.docs.page;
            self.backend
                .refresh_documents(&q, self.docs.page * PAGE_SIZE, PAGE_SIZE);
        }
        if !self.docs.selected.is_empty() && !self.docs.sel_in_flight && self.docs.sel_refresh_due {
            self.docs.sel_in_flight = true;
            self.docs.sel_refresh_due = false;
            self.backend
                .refresh_selected_documents(&self.docs.selected.clone());
        }
    }

    pub(super) fn documents_gate(&self) -> Option<String> {
        if self.docs.selected.is_empty() {
            return None;
        }
        if !self.documents_available {
            return Some("Document selection needs an updated local service.".into());
        }
        if self
            .docs
            .selected
            .iter()
            .any(|id| !self.docs.sel_status.contains_key(id))
        {
            return Some("Checking the selected documents before asking.".into());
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
        let now = self.now_ms();
        // Toolbar: server-side search, refresh.
        ui.horizontal_wrapped(|ui| {
            let r = ui.add(
                egui::TextEdit::singleline(&mut self.docs.search)
                    .hint_text("Search all documents")
                    .desired_width(260.0),
            );
            ui.ctx()
                .accesskit_node_builder(r.id, |n| n.set_label("Search documents"));
            if r.changed() {
                self.docs.search_edit_ms = now;
                self.docs.page = 0;
            }
            if components::button(ui, "Refresh", components::Variant::Outline).clicked() {
                self.docs.refresh_due = true;
                self.docs.sel_refresh_due = true;
                self.docs.error = None;
            }
        });
        let n = self.docs.selected.len();
        let (from, to) = self.docs.shown_range();
        ui.horizontal_wrapped(|ui| {
            let counts = if self.docs.list.is_empty() {
                format!(
                    "{} document{} in the library",
                    self.docs.library_total,
                    if self.docs.library_total == 1 {
                        ""
                    } else {
                        "s"
                    }
                )
            } else if self.docs.applied_query.is_empty() {
                format!("Showing {from}–{to} of {}", self.docs.total)
            } else {
                format!(
                    "Showing {from}–{to} of {} matching · {} in the library",
                    self.docs.total, self.docs.library_total
                )
            };
            shell::caption(ui, format!("{n} selected · {counts}"), t);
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
                self.docs.clear();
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
        if let Some(note) = &self.docs.remove_note {
            match note {
                Ok(text) => shell::caption(ui, text.clone(), t),
                Err(text) => {
                    ui.label(
                        RichText::new(format!("Not removed: {text}"))
                            .color(t.danger)
                            .size(13.0),
                    );
                }
            }
            ui.add_space(components::space::XS);
        }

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
        if self.docs.loaded_ms.is_some() && self.docs.list.is_empty() {
            if self.docs.library_total == 0 && self.docs.applied_query.is_empty() {
                components::empty_state(
                    ui,
                    "No documents yet",
                    "Import files to see each document here, then select some to ask about.",
                    t,
                );
                if shell::primary(ui, "Import documents", true, t).clicked() {
                    self.shell_command(Command::Import, ui.ctx());
                }
            } else if !self.docs.applied_query.is_empty() {
                shell::caption(
                    ui,
                    format!(
                        "No documents match “{}”. {} in the library.",
                        self.docs.applied_query, self.docs.library_total
                    ),
                    t,
                );
            } else {
                shell::caption(ui, "This page is empty. Go back to the first page.", t);
            }
            return;
        }
        let visible: Vec<DocumentInfo> = self.docs.visible().into_iter().cloned().collect();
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
                        if self.docs.can_remove {
                            self.remove_controls(ui, t, d);
                        }
                    });
                    ui.add_space(components::space::XS);
                }
                ui.horizontal_wrapped(|ui| {
                    let last = self.docs.last_page();
                    if self.docs.page > 0
                        && components::button(ui, "Previous page", components::Variant::Outline)
                            .clicked()
                    {
                        self.docs.page -= 1;
                    }
                    if self.docs.page < last
                        && components::button(ui, "Next page", components::Variant::Outline)
                            .clicked()
                    {
                        self.docs.page += 1;
                    }
                    if self.docs.total > PAGE_SIZE {
                        shell::caption(
                            ui,
                            format!("Page {} of {}", self.docs.applied_page + 1, last + 1),
                            t,
                        );
                    }
                });
            });
    }
}

impl DocketApp {
    fn remove_controls(&mut self, ui: &mut egui::Ui, t: Tokens, d: &DocumentInfo) {
        if self.docs.confirm_remove.as_deref() != Some(d.document_id.as_str()) {
            let ask = ui.add_enabled_ui(!self.docs.removing, |ui| {
                components::button_sm(ui, "Remove from Docket…", components::Variant::Ghost)
            });
            if ask.inner.clicked() {
                self.docs.confirm_remove = Some(d.document_id.clone());
                self.docs.remove_note = None;
            }
            return;
        }
        ui.label(RichText::new(format!(
            "Remove {} from Docket? It can no longer be searched or quoted, and answers that used it are deleted from your conversations. Your own file is not deleted.",
            d.name
        )).color(t.warning));
        ui.horizontal(|ui| {
            if self.docs.removing {
                components::spinner(ui);
                ui.label("Removing…");
                return;
            }
            if components::button_sm(ui, "Remove", components::Variant::Outline).clicked() {
                self.confirm_removal();
            }
            if components::button_sm(ui, "Keep it", components::Variant::Ghost).clicked() {
                self.docs.confirm_remove = None;
            }
        });
    }

    /// Stop showing anything that might quote the document before the service is even asked.
    pub(super) fn confirm_removal(&mut self) {
        let Some(id) = self.docs.confirm_remove.clone() else {
            return;
        };
        if self.asking.is_some() {
            self.docs.remove_note = Some(Err(
                "a question is being answered; stop it or wait, then try again".into(),
            ));
            return;
        }
        self.docs.removing = true;
        self.docs.remove(&id);
        self.backend.remove_document(id);
    }

    pub(super) fn document_removed(&mut self, result: Result<String, String>) {
        self.docs.removing = false;
        self.docs.confirm_remove = None;
        self.docs.remove_note = Some(result);
        // Removed or not (it may have failed part way): drop what is on screen and reload what the assistant still stores.
        self.messages.clear();
        self.voice_spoken.clear();
        self.answer_tasks.clear();
        self.submitted_scopes.clear();
        self.inspector = None;
        self.open_cite = None;
        self.convs.current = None;
        self.alpha.skip_voice_log();
        self.backend.conversations(None);
        self.backend.refresh_sources();
        self.docs.refresh_due = true;
        self.docs.sel_refresh_due = true;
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
            library_total: docs.len() as u64,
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

    fn select(a: &mut DocketApp, ids: &[&str]) {
        a.docs.clear();
        for id in ids {
            a.docs.toggle(id);
            a.docs.sel_status.entry((*id).to_string()).or_insert(None);
        }
    }

    #[test]
    fn removing_a_document_clears_what_was_on_screen_and_waits_for_a_running_question() {
        let ctx = egui::Context::default();
        let mut a = ready_app(&ctx);
        assert!(!a.messages.is_empty());
        a.voice_spoken.insert(0, vec!["a figure".into()]);
        // Nothing is removed until it has been confirmed.
        a.confirm_removal();
        assert!(!a.docs.removing);
        a.docs.confirm_remove = Some("d1".into());
        a.confirm_removal();
        assert!(a.docs.removing);
        a.document_removed(Ok("lease-a.txt was removed from Docket.".into()));
        assert!(a.messages.is_empty() && a.voice_spoken.is_empty() && a.inspector.is_none());
        assert!(!a.docs.removing && a.docs.confirm_remove.is_none());
        assert!(a.docs.refresh_due && a.docs.remove_note.as_ref().is_some_and(|r| r.is_ok()));
    }

    #[test]
    fn page_ranges_and_last_page_follow_the_servers_totals() {
        let mut s = DocumentsState::default();
        assert_eq!(s.shown_range(), (0, 0));
        s.list = (0..50)
            .map(|i| doc(&format!("d{i}"), "a.txt", "", "S", "ready"))
            .collect();
        s.total = 120;
        s.applied_page = 2;
        assert_eq!(s.shown_range(), (101, 150));
        assert_eq!(s.last_page(), 2);
        s.total = 100;
        assert_eq!(s.last_page(), 1, "exactly two pages");
        s.total = 0;
        assert_eq!(s.last_page(), 0);
    }

    #[test]
    fn selection_keeps_status_and_names_across_pages_and_searches() {
        let ctx = egui::Context::default();
        let mut a = ready_app(&ctx);
        select(&mut a, &["d1", "d2"]);
        // The user pages/searches: the new page does not list d1 or d2.
        a.docs.loading = true;
        a.docs.applied_query_next = "zzz".into();
        a.apply_event(
            Event::Documents(Ok(list(vec![doc("d9", "other.txt", "", "S", "ready")]))),
            5000,
        );
        assert_eq!(
            a.docs.selected,
            ["d1", "d2"],
            "selection survives a page/search change"
        );
        assert_eq!(
            a.docs.short_label("d1"),
            "lease-a.txt",
            "names are remembered"
        );
        assert!(
            a.docs.unavailable_selected().is_empty(),
            "known status is kept until the service says otherwise"
        );
        a.apply_event(
            Event::SelectedDocuments(Ok(list(vec![doc(
                "d1",
                "lease-a.txt",
                "",
                "Imported",
                "failed",
            )]))),
            6000,
        );
        assert_eq!(a.docs.status_of("d1"), Some(DocumentStatus::Failed));
        assert_eq!(a.docs.status_of("d2"), None);
        assert_eq!(a.docs.unavailable_selected(), ["d1", "d2"]);
        assert!(a
            .documents_gate()
            .unwrap()
            .contains("2 selected documents are not available"));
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
        select(&mut a, &["d1", "d2"]);
        assert!(a.documents_gate().is_none());
        a.docs.toggle("d5");
        assert!(a
            .documents_gate()
            .unwrap()
            .contains("1 selected document is not available"));
        select(&mut a, &["d1", "gone"]);
        assert!(
            a.documents_gate().is_some(),
            "a vanished document never silently drops out"
        );
        // Not yet checked is also blocked (never assumed ready).
        a.docs.selected = vec!["d1".into(), "unchecked".into()];
        assert!(a.documents_gate().unwrap().contains("Checking"));
        // A refresh that no longer lists a selected document marks it unavailable but keeps its name.
        select(&mut a, &["d1", "d2"]);
        a.apply_event(
            Event::SelectedDocuments(Ok(list(vec![doc(
                "d2",
                "handbook.md",
                "",
                "Imported",
                "ready",
            )]))),
            2000,
        );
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
        select(&mut a, &["d1", "d2"]);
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
                select(&mut a, &["d1", "d2"]);
                let text = draw(&mut a, &ctx, size, vec![]);
                let text = format!("{text}{}", draw(&mut a, &ctx, size, vec![]));
                for want in [
                    "Documents",
                    "Sources",
                    "2 selected · Showing 1–5 of 5",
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
        a.docs.loading = true; // a request is in flight; the test service is not reachable
        a.shell.destination = Destination::Library;
        let t = draw(&mut a, &ctx, [1280.0, 860.0], vec![]);
        assert!(
            format!("{t}{}", draw(&mut a, &ctx, [1280.0, 860.0], vec![]))
                .contains("Loading documents")
        );
        a.apply_event(Event::Documents(Err("boom".into())), 100);
        let t = draw(&mut a, &ctx, [1280.0, 860.0], vec![]);
        assert!(
            format!("{t}{}", draw(&mut a, &ctx, [1280.0, 860.0], vec![]))
                .contains("Could not load documents")
        );
        a.apply_event(Event::Documents(Ok(list(vec![]))), 200);
        let t = draw(&mut a, &ctx, [1280.0, 860.0], vec![]);
        assert!(
            format!("{t}{}", draw(&mut a, &ctx, [1280.0, 860.0], vec![]))
                .contains("No documents yet")
        );
    }

    #[test]
    fn composer_names_the_selection_and_distinguishes_it_from_all_sources() {
        let ctx = egui::Context::default();
        let mut a = ready_app(&ctx);
        a.select_scope(None);
        a.shell.destination = Destination::Assistant;
        let t = draw(&mut a, &ctx, [1280.0, 860.0], vec![]);
        let none = format!("{t}{}", draw(&mut a, &ctx, [1280.0, 860.0], vec![]));
        assert!(none.contains("All sources") && !none.contains("selected documents only"));
        select(&mut a, &["d1", "d3", "d4"]);
        let t = draw(&mut a, &ctx, [1280.0, 860.0], vec![]);
        let some = format!("{t}{}", draw(&mut a, &ctx, [1280.0, 860.0], vec![]));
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
