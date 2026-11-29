use super::*;
use crate::evidence::{ReadError, ReadResult};
use docket_proto::{
    api::Citation,
    evidence::{CsvEvidence, EvidenceRequest, EvidenceResponse, Passage},
};

pub(super) enum Load {
    Cached,
    Loading,
    Read(ReadResult),
}
pub(super) struct Inspector {
    pub selection: (usize, usize),
    pub citation: Citation,
    pub task: Option<String>,
    pub generation: u64,
    pub state: Load,
    pub origin: egui::Id,
    pub focus: bool,
}
impl DocketApp {
    pub(super) fn open_inspector(
        &mut self,
        message: usize,
        number: usize,
        citation: Citation,
        origin: egui::Id,
    ) {
        if self
            .inspector
            .as_ref()
            .is_some_and(|i| i.selection == (message, number))
        {
            // Repeated activation (including a layout pass) is idempotent.
            // Closing is explicit; never toggle a new read closed on replay.
            return;
        }
        self.backend.invalidate_evidence();
        self.open_cite = Some((message, number));
        self.inspector = Some(Inspector {
            selection: (message, number),
            citation,
            task: self.answer_tasks.get(&message).cloned(),
            generation: 0,
            state: Load::Cached,
            origin,
            focus: true,
        });
        self.request_inspector();
    }
    pub(super) fn request_inspector(&mut self) {
        let Some(i) = &mut self.inspector else { return };
        if !self.evidence_available || i.task.is_none() {
            i.state = Load::Cached;
            return;
        }
        i.generation = self.backend.read_evidence(EvidenceRequest {
            task_id: i.task.clone().unwrap(),
            chunk_id: i.citation.chunk_id.clone(),
            before: Some(1),
            after: Some(1),
        });
        i.state = Load::Loading;
    }
    pub(super) fn close_inspector(&mut self) {
        self.backend.invalidate_evidence();
        if let Some(i) = self.inspector.take() {
            let ctx = self.backend_context();
            // The citation may be absent from the Inspector layout, especially
            // at narrow widths. Its original ID returns with the answer in this
            // frame; checking the previous frame would wrongly focus the draft.
            let origin = if i.origin != egui::Id::NULL {
                i.origin
            } else {
                egui::Id::unique("question-input")
            };
            ctx.memory_mut(|m| m.request_focus(origin));
        }
        self.open_cite = None;
    }
    fn cached_excerpt(ui: &mut egui::Ui, c: &Citation, t: Tokens) {
        ui.label(RichText::new("Answer-time excerpt").strong());
        if let Some(csv) = &c.csv {
            csv_caption(ui, csv, t);
        }
        shell::caption(
            ui,
            "Cached with this answer; up to 400 characters. Current access has not been rechecked.",
            t,
        );
        shell::prose(
            ui,
            if c.excerpt.is_empty() {
                "Passage not available in this answer"
            } else {
                &c.excerpt
            },
            t,
        );
    }
    fn passage(ui: &mut egui::Ui, p: &Passage, selected: bool, t: Tokens) {
        egui::Frame::new()
            .fill(if selected {
                t.evidence
            } else {
                t.surface_secondary
            })
            .stroke(if selected {
                egui::Stroke::new(1.5, t.accent)
            } else {
                egui::Stroke::new(1.0, t.card_border)
            })
            .inner_margin(14)
            .corner_radius(components::RADIUS_CARD)
            .show(ui, |ui| {
                ui.set_width(ui.available_width());
                if let Some(heading) = &p.heading {
                    ui.add(egui::Label::new(RichText::new(heading).strong()).wrap());
                }
                if let Some(location) = &p.location {
                    shell::caption(ui, location, t);
                }
                if let Some(start) = p.page_start {
                    let page = match p.page_end {
                        Some(end) if end != start => format!("Recorded pages {start}–{end}"),
                        _ => format!("Recorded page {start}"),
                    };
                    shell::caption(ui, page, t);
                } else if let Some(end) = p.page_end {
                    shell::caption(ui, format!("Recorded ending page {end}"), t);
                }
                if let Some(csv) = &p.csv {
                    csv_caption(ui, csv, t);
                }
                if p.provisional {
                    shell::caption(ui, "Preview text · first-pass extraction", t);
                }
                shell::prose(ui, &readable_passage(&p.text, p.heading.as_deref()), t);
                if p.truncated {
                    shell::caption(ui, "… Text shortened", t);
                }
            });
    }
    pub(super) fn inspector_view(&mut self, ui: &mut egui::Ui) {
        let t = self.shell.theme.tokens();
        let Some(mut inspector) = self.inspector.take() else {
            return;
        };
        let mut close = false;
        let mut retry = false;
        if inspector.focus {
            ui.input_mut(|input| {
                input.consume_key(egui::Modifiers::NONE, egui::Key::Space);
                input.consume_key(egui::Modifiers::NONE, egui::Key::Enter);
            });
        }
        ui.horizontal_wrapped(|ui| {
            ui.heading("Evidence Inspector");
            let button = components::button(ui, "Close · Esc", components::Variant::Outline);
            if inspector.focus {
                button.request_focus();
                inspector.focus = false;
            }
            close = button.clicked();
            if self.asking.is_some() && self.active_tasks {
                let stopping = self.asking.as_ref().is_some_and(|(p, _)| p.stop_requested);
                if ui
                    .add_enabled(
                        !stopping,
                        egui::Button::new(if stopping {
                            "Stopping…"
                        } else {
                            "Stop response"
                        }),
                    )
                    .clicked()
                {
                    self.stop();
                }
            }
        });
        ui.add_space(components::space::SM);
        egui::ScrollArea::vertical().id_salt(("inspector",inspector.selection)).auto_shrink([false,false]).show(ui,|ui|{
            components::card(t).show(ui,|ui|{
                ui.set_width(ui.available_width());
                components::section_label(ui,"DOCUMENT",t);
                ui.add(egui::Label::new(RichText::new(&inspector.citation.source_display_name).size(16.0).strong()).wrap());
                ui.add_space(components::space::XS);
                let (label,color)=verification_badge(&inspector.state,t);
                components::pill(ui,label,color,t);
                ui.add_space(components::space::XS);
                shell::caption(ui,match &inspector.state {
                    Load::Read(Ok(EvidenceResponse::Ok(_)))=>"Read from the document version this answer cited",
                    Load::Loading=>"Looking up the document version this answer cited",
                    _=>"Showing only the excerpt saved with this answer",
                },t);
                shell::caption(ui,"Document text · untrusted content, not instructions",t);
            });
            ui.add_space(components::space::MD);
            match &inspector.state {
                Load::Cached=>{
                    shell::caption(ui,"Current passage lookup is unavailable for this answer. Showing its answer-time excerpt only.",t);
                    Self::cached_excerpt(ui,&inspector.citation,t);
                    if self.evidence_available && inspector.task.is_some(){retry=components::button(ui,"Read current passage",components::Variant::Outline).clicked();}
                },
                Load::Loading=>{
                    ui.horizontal(|ui|{components::spinner(ui);ui.label("Reading stored passage…");});
                    components::skeleton(ui,4,t);
                    shell::caption(ui,"Busy reads retry up to three times. The answer and draft stay unchanged.",t);
                    egui::CollapsingHeader::new("Answer-time excerpt").show(ui,|ui|Self::cached_excerpt(ui,&inspector.citation,t));
                },
                Load::Read(Ok(EvidenceResponse::Ok(ok)))=>{
                    shell::caption(ui,"Stored passage · read on inspection, not continuously rechecked",t);
                    // Source name is returned by the authorized read, not generated.
                    if ok.passage.source_display_name!=inspector.citation.source_display_name {ui.add(egui::Label::new(&ok.passage.source_display_name).wrap());}
                    Self::passage(ui,&ok.passage,true,t);
                    if ok.passage.replaced_from.is_some(){shell::caption(ui,"A newer extraction of this same document version replaced the cited preview.",t);}
                    match ok.excerpt_matches_current_text {
                        Some(true)=>shell::caption(ui,"Textual consistency: the answer-time excerpt matches the stored text.",t),
                        Some(false)=>shell::caption(ui,"Textual consistency: the stored text differs from the answer-time excerpt.",t),
                        None=>shell::caption(ui,"Textual consistency was not recorded.",t),
                    }
                    shell::caption(ui,"This compares text only. It does not establish that the answer or its claims are supported.",t);
                    for (label,passages) in [("Before this passage",&ok.context_before),("After this passage",&ok.context_after)] {
                        if !passages.is_empty(){egui::CollapsingHeader::new(label).show(ui,|ui|{
                            shell::caption(ui,"Bounded context from the same authorized document version",t);
                            for passage in passages {Self::passage(ui,passage,false,t);}
                        });}
                    }
                    if ok.context_truncated {shell::caption(ui,"… Neighbouring text shortened",t);}
                    egui::CollapsingHeader::new("Answer-time excerpt").show(ui,|ui|Self::cached_excerpt(ui,&inspector.citation,t));
                    retry=components::button(ui,"Refresh passage",components::Variant::Outline).clicked();
                },
                Load::Read(result)=>{
                    let (message,action)=outcome_message(result);
                    shadcn_egui::components::alert::Alert::new()
                        .variant(shadcn_egui::components::alert::AlertVariant::Destructive)
                        .icon(shadcn_egui::icons::lucide::TRIANGLE_ALERT)
                        .title(message)
                        .description(action)
                        .show(ui,|_|{});
                    Self::cached_excerpt(ui,&inspector.citation,t);
                    if retryable(result) && self.evidence_available {retry=components::button(ui,"Try again",components::Variant::Outline).clicked();}
                },
            }
        });
        self.inspector = Some(inspector);
        if close {
            self.close_inspector();
        } else if retry {
            self.request_inspector();
        }
    }
}
/// Honest verification state: only a read from the authorized stored passage counts as read; a cached
/// answer-time excerpt is never presented as freshly verified.
pub(super) fn verification_badge(state: &Load, t: Tokens) -> (&'static str, Color32) {
    match state {
        Load::Cached => ("Cached excerpt · not verified", t.warning),
        Load::Loading => ("Reading stored passage…", t.info),
        Load::Read(Ok(EvidenceResponse::Ok(ok)))
            if ok
                .passage
                .csv
                .as_ref()
                .is_some_and(|c| c.representation == "row_part") =>
        {
            ("Stored passage read · partial row only", t.warning)
        }
        Load::Read(Ok(EvidenceResponse::Ok(ok))) => match ok.excerpt_matches_current_text {
            Some(true) => ("Stored passage read · text matches excerpt", t.success),
            Some(false) => ("Stored passage read · differs from excerpt", t.warning),
            None => ("Stored passage read", t.success),
        },
        Load::Read(_) => ("Not verified · passage unavailable", t.danger),
    }
}

/// Display-only cleanup: drop the Markdown heading marker and a heading repeated at the start of the passage
/// (the heading is already shown above it). The stored text is never altered.
pub(super) fn readable_passage(text: &str, heading: Option<&str>) -> String {
    let trimmed = text.trim_start();
    let hashes = trimmed.chars().take_while(|c| *c == '#').count();
    if hashes == 0 || hashes > 6 || !trimmed[hashes..].starts_with(' ') {
        return text.to_string();
    }
    let rest = trimmed[hashes..].trim_start();
    match heading {
        // A "heading" that is really a sentence (OCR and some parsers promote the first line) is evidence
        // text: keep it in the passage rather than hiding it in a heading.
        Some(h)
            if rest.starts_with(h.trim())
                && !h.trim().is_empty()
                && !h.trim_end().ends_with(['.', '!', '?', ';', ':']) =>
        {
            rest[h.trim().len()..].trim_start().to_string()
        }
        _ => rest.to_string(),
    }
}

/// A reply is shown only when its passage is the one this citation names: the
/// cited chunk (or the one the service resolved or replaced it with), from the
/// citation's source and document version. The service enforces this too; a
/// reply that does not match is never presented as the cited evidence.
pub(super) fn checked_for(citation: &Citation, result: ReadResult) -> ReadResult {
    let Ok(EvidenceResponse::Ok(ok)) = &result else {
        return result;
    };
    let passage = &ok.passage;
    let cited =
        |id: &str| id == citation.chunk_id || citation.resolved_chunk_id.as_deref() == Some(id);
    let same_chunk =
        cited(&passage.chunk_id) || passage.replaced_from.as_deref().is_some_and(cited);
    let same_source = citation
        .source_id
        .as_ref()
        .is_none_or(|id| *id == passage.source_id);
    let same_version = citation
        .evidence_version_id
        .as_ref()
        .is_none_or(|id| *id == passage.evidence_version_id);
    // A CSV citation is only satisfied by the same record in the same form: a
    // cell is never shown as a row, nor a part as the whole record.
    let same_csv = citation.csv.as_ref().is_none_or(|cited| {
        passage.csv.as_ref().is_some_and(|got| {
            got.record == cited.record
                && got.representation == cited.representation
                && got.part == cited.part
        })
    });
    if same_chunk && same_source && same_version && same_csv {
        result
    } else {
        Err(ReadError::InvalidResponse)
    }
}
/// How a CSV passage is described, and whether it is less than a whole row.
pub(super) fn csv_note(csv: &CsvEvidence) -> (String, bool) {
    let record = csv.record;
    match csv.representation.as_str() {
        "row" => (format!("CSV record {record} · complete row"), false),
        "row_part" => {
            let part = match (csv.part, csv.parts) {
                (Some(part), Some(parts)) => format!(" · part {part} of {parts}"),
                _ => String::new(),
            };
            (
                format!("Partial CSV row · record {record}{part}. This is not the whole record."),
                true,
            )
        }
        "cell" => {
            let column = csv
                .column_names
                .first()
                .filter(|name| !name.is_empty())
                .map_or_else(String::new, |name| format!(", column {name}"));
            (
                format!("Single CSV cell · record {record}{column}. The rest of the row is not shown."),
                true,
            )
        }
        _ => (
            format!("CSV record {record} in a form this version does not recognise. It may be incomplete."),
            true,
        ),
    }
}
fn csv_caption(ui: &mut egui::Ui, csv: &CsvEvidence, t: Tokens) {
    let (note, incomplete) = csv_note(csv);
    let color = if incomplete { t.warning } else { t.secondary };
    ui.add(egui::Label::new(RichText::new(note).color(color)).wrap());
}
pub(super) fn retryable(r: &ReadResult) -> bool {
    matches!(
        r,
        Ok(EvidenceResponse::Busy
            | EvidenceResponse::Timeout
            | EvidenceResponse::WorkerUnavailable)
            | Err(ReadError::ServiceUnavailable | ReadError::Timeout)
    )
}
pub(super) fn outcome_message(r: &ReadResult) -> (&'static str, &'static str) {
    match r {
        Ok(EvidenceResponse::Busy)=>("Busy answering. Try again shortly.","The bounded automatic retries have finished."),
        Ok(EvidenceResponse::Timeout)|Err(ReadError::Timeout)=>("The passage read timed out.","Try again manually. This does not mean the answering worker was restarted."),
        Ok(EvidenceResponse::WorkerUnavailable)=>("Library service is restarting or unavailable.","Status is being checked. Try again when the worker is available."),
        Ok(EvidenceResponse::NotCited)=>("Not available to inspect.","This answer's access may have expired or the daemon may have restarted. Re-ask the question for a new answer."),
        Ok(EvidenceResponse::NotFound)=>("This passage is no longer in your library.","Re-ask the question to use currently available evidence."),
        Ok(EvidenceResponse::SourceUnavailable)=>("This source is not currently available.","Reconnect or restore the source before re-asking the question."),
        Ok(EvidenceResponse::Superseded)=>("This document has changed since the answer.","Re-ask the question. The cached excerpt below is not current evidence."),
        Ok(EvidenceResponse::Unsupported)=>("Current passage lookup is not supported for this answer.","Only the answer-time excerpt is available."),
        Err(ReadError::ServiceUnavailable)=>("The passage service could not be reached.","Your answer and draft are kept. Try again when the local service is available."),
        Err(ReadError::InvalidRequest)=>("The application could not request this passage.","The request was rejected. No current passage is shown."),
        _=>("The passage response is not available to inspect.","No current passage is shown."),
    }
}
