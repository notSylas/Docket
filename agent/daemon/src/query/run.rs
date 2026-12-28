//! One question's lifecycle. Cancelling or passing the deadline drops the work in progress, which closes the connection to
//! the model and stops the generation.

use super::planner::{self, Route};
use super::publish::citations::ABSTENTION;
use super::publish::showable;
use super::publish::{notes as answer_notes, originals};
use super::request::Question;
use super::respond::{Outcome, Reply};
use super::{
    context, contradiction, discussed, documents, investigate, prose, retrieve, stated_total,
    structured, turn, NativeQuery,
};
use crate::worker::CancelToken;
use docket_core::plan::{calculates, one_row};
use docket_core::query::{Boundary, Knowledge, Passage, QueryError, ScopeRequest};
use docket_proto::api::{AskRequest, Phase, Turn as HistoryTurn};
use serde_json::{json, Value};
use std::sync::Mutex;
use std::time::Instant;

#[derive(Debug, Clone, PartialEq)]
pub enum Event {
    Phase(Phase),
    /// Answer text. Sent once, after every check: unchecked draft text is never shown.
    Delta(String),
}

#[derive(Debug, PartialEq)]
pub enum Failure {
    BadRequest(&'static str),
    Query(QueryError),
}

impl From<QueryError> for Failure {
    fn from(error: QueryError) -> Self {
        Self::Query(error)
    }
}

/// Seconds spent in each phase.
struct Clock {
    started: Instant,
    spent: Mutex<Spent>,
}

struct Spent {
    since: Instant,
    phase: &'static str,
    done: Vec<(&'static str, f64)>,
}

impl Clock {
    fn new() -> Self {
        let now = Instant::now();
        Self {
            started: now,
            spent: Mutex::new(Spent {
                since: now,
                phase: "scope_resolve",
                done: vec![],
            }),
        }
    }

    fn enter(&self, phase: &'static str) {
        let mut spent = self.spent.lock().unwrap_or_else(|p| p.into_inner());
        let now = Instant::now();
        let entry = (spent.phase, (now - spent.since).as_secs_f64());
        spent.done.push(entry);
        spent.since = now;
        spent.phase = phase;
    }

    fn timings(&self) -> Value {
        self.enter("done");
        let spent = self.spent.lock().unwrap_or_else(|p| p.into_inner());
        let round = |s: f64| (s * 1000.0).round() / 1000.0;
        // a phase entered twice (checking, around a second draft) is the sum of its spans
        let mut total: std::collections::BTreeMap<&str, f64> = Default::default();
        for (name, s) in &spent.done {
            *total.entry(name).or_default() += s;
        }
        let by_phase: serde_json::Map<String, Value> = total
            .into_iter()
            .map(|(name, s)| (name.to_string(), json!(round(s))))
            .collect();
        json!({"total_s": round(self.started.elapsed().as_secs_f64()), "by_phase": by_phase})
    }
}

/// Files named when an answer was not found, so that there is somewhere to look.
const CLOSEST_FILES: usize = 3;

/// The reply with what this turn learned about its own shortfalls. Added after the checks and the authorization check:
/// nothing here is a claim about a document.
fn said_about(mut reply: Reply) -> Reply {
    turn::read(|n| {
        if n.truncated {
            reply.unverified = None;
        }
        if n.truncated && !reply.abstained {
            reply.outcome = Outcome::Partial;
            reply.warnings.push("answer_truncated");
            reply.answer.push_str(
                "\n\nNote: the answer reached its length limit and may be incomplete. Ask for one part at a time.",
            );
        }
        if n.keyword_only {
            reply.warnings.push("keyword_search_only");
            reply.answer.push_str(
                "\n\nNote: meaning-based search was unavailable, so only the words of the question were searched.",
            );
        }
        if n.rewrite_failed {
            reply.warnings.push("rewrite_failed");
        }
        if n.no_visual_search {
            reply.warnings.push("visual_search_unavailable");
        }
        let not_found = reply.abstained
            && reply.outcome == Outcome::InsufficientEvidence
            && reply.answer.starts_with(ABSTENTION);
        if not_found && !n.closest.is_empty() {
            reply.answer.push_str(&format!(
                "\nThe closest passages were in: {}. None of them settled it; try the wording the file uses.",
                n.closest.join(", ")
            ));
        }
    });
    reply
}

/// The reply when the scope holds nothing to read, or names something that is not available.
fn outside_scope(scope: &ScopeRequest, unavailable: bool) -> Reply {
    let text = match scope {
        ScopeRequest::Documents(_) if unavailable => {
            "One or more of the selected documents are not available. Remove them or choose again."
        }
        _ if unavailable => {
            "The selected scope is not available right now, so nothing in it was searched."
        }
        _ => "Nothing is indexed in the selected scope yet.",
    };
    let reason = if unavailable {
        "SOURCE_UNAVAILABLE"
    } else {
        "NO_EVIDENCE"
    };
    Reply::abstain(text, Outcome::InsufficientEvidence).because(reason)
}

struct Turn<'a> {
    native: &'a NativeQuery,
    knowledge: &'a dyn Knowledge,
    question: &'a Question,
    clock: &'a Clock,
    emit: &'a (dyn Fn(Event) + Send + Sync),
}

impl Turn<'_> {
    async fn reply(&self, boundary: &Boundary) -> Result<Reply, QueryError> {
        let model = self.native.model.as_ref();
        let question = &self.question.text;
        let history = context::trim_history(&self.question.history);
        self.clock.enter("rewrite");
        let standalone = context::standalone(model, question, &history).await?;
        let scope = &self.question.scope;
        let focused = context::focus(
            self.knowledge,
            scope,
            question,
            standalone.as_deref(),
            boundary,
        )
        .await?;
        let focused = match focused {
            Ok(focus) => discussed::resolve(self.knowledge, question, &history, focus).await?,
            refused => refused,
        };
        let focus = match focused {
            Ok(focus) => focus,
            Err(reply) => return Ok(*reply),
        };
        let boundary = &focus.boundary;
        self.clock.enter("plan");
        let route = planner::route(
            self.knowledge,
            model,
            question,
            standalone.as_deref(),
            &history,
            self.question.follows.is_some(),
            &focus,
        )
        .await;
        // a model that picks none of the readings offered has said the tables do not answer this
        let route = match route {
            Err(QueryError::Unsupported(what)) => planner::Route::Unsupported(what),
            route => route?,
        };
        turn::trace(
            "turn",
            || json!({"question": question, "standalone": standalone, "versions": boundary.version_ids}),
        );
        match route {
            // both may repeat column names, row labels and values from the documents
            Route::Clarify {
                text,
                text_may_answer,
            } => {
                let asked_back = Reply::abstain(
                    if showable(&text) {
                        text
                    } else {
                        "Name the column, the rows and the period you mean in the question itself."
                            .to_string()
                    },
                    Outcome::ClarificationRequired,
                );
                if !text_may_answer {
                    return Ok(asked_back);
                }
                self.or_from_text(Ok(asked_back), &history, standalone.as_deref(), &focus)
                    .await
            }
            Route::Unsupported(what) => {
                let refused = Err(QueryError::Unsupported(if showable(&what) {
                    what
                } else {
                    "this calculation over these tables".to_string()
                }));
                self.or_from_text(refused, &history, standalone.as_deref(), &focus)
                    .await
            }
            Route::Table(planned) => {
                // A looked-up figure from a table that search found nothing of: the passages it did find are read first.
                if self.native.search_first && standalone.is_none() && !calculates(question) {
                    let version = &planned.1.info.version_id;
                    if let Some(reply) = self.from_elsewhere(version, &history, &focus).await? {
                        return Ok(reply);
                    }
                }
                self.clock.enter("compute");
                let mut reply = structured::answer(&planned.0, &planned.1, boundary);
                if reply.abstained && reply.outcome != Outcome::AuthorizationFailure {
                    return self
                        .or_from_text(Ok(reply), &history, standalone.as_deref(), &focus)
                        .await;
                }
                reply = stated_total::checked(
                    self.knowledge,
                    standalone.as_deref().unwrap_or(question),
                    &planned.0,
                    &planned.1,
                    reply,
                )
                .await?;
                if let Some(read_as) = turn::read(|n| n.read_as.clone()) {
                    if !reply.abstained && showable(&read_as) {
                        reply.answer = format!("{}\nRead as: {read_as}", reply.answer);
                    }
                }
                Ok(reply)
            }
            Route::Text(passages) => {
                self.investigated(&history, passages, standalone.as_deref(), &focus)
                    .await
            }
            Route::Prose => {
                self.clock.enter("search");
                let found = retrieve::search(
                    self.knowledge,
                    model,
                    question,
                    standalone.as_deref(),
                    &focus,
                )
                .await?;
                match found {
                    Some(passages) => {
                        self.investigated(&history, passages, standalone.as_deref(), &focus)
                            .await
                    }
                    None => Ok(Reply::abstain(
                        "Not every file asked about has searchable content, so no comparison was made.",
                        Outcome::InsufficientEvidence,
                    )
                    .because("NO_EVIDENCE")),
                }
            }
        }
    }

    /// What the tables could not answer is searched for in the text and answered like any other question, under the same
    /// checks. `from_tables` stands unless that gives a cited answer. A figure to be worked out from several rows is never
    /// left to the model: for such a question no table passage is read.
    async fn or_from_text(
        &self,
        from_tables: Result<Reply, QueryError>,
        history: &[HistoryTurn],
        standalone: Option<&str>,
        focus: &context::Focus,
    ) -> Result<Reply, QueryError> {
        self.clock.enter("search");
        let question = &self.question.text;
        let found = retrieve::search(
            self.knowledge,
            self.native.model.as_ref(),
            question,
            standalone,
            focus,
        )
        .await?;
        let Some(mut passages) = found else {
            return from_tables;
        };
        if calculates(question) || standalone.is_some_and(calculates) {
            let asked = standalone.unwrap_or(question);
            passages = self
                .without_tables(passages, asked, &focus.boundary)
                .await?;
        }
        if passages.is_empty() {
            return from_tables;
        }
        match self
            .investigated(history, passages, standalone, focus)
            .await
        {
            Ok(reply) if !reply.abstained && !reply.citations.is_empty() => Ok(reply),
            Err(
                stop @ (QueryError::Cancelled | QueryError::TimedOut | QueryError::Unauthorized),
            ) => Err(stop),
            _ => {
                turn::note(|n| n.closest.clear());
                from_tables
            }
        }
    }

    /// A cited answer from the passages search found, when none of them is of the file `version`.
    async fn from_elsewhere(
        &self,
        version: &str,
        history: &[HistoryTurn],
        focus: &context::Focus,
    ) -> Result<Option<Reply>, QueryError> {
        self.clock.enter("search");
        let found = retrieve::search(
            self.knowledge,
            self.native.model.as_ref(),
            &self.question.text,
            None,
            focus,
        )
        .await?;
        let Some(passages) =
            found.filter(|p| !p.is_empty() && p.iter().all(|p| p.version_id != version))
        else {
            return Ok(None);
        };
        match self.investigated(history, passages, None, focus).await {
            Ok(reply) if !reply.abstained && !reply.citations.is_empty() => Ok(Some(reply)),
            Err(
                stop @ (QueryError::Cancelled | QueryError::TimedOut | QueryError::Unauthorized),
            ) => Err(stop),
            _ => {
                turn::note(|n| n.closest.clear());
                Ok(None)
            }
        }
    }

    /// The passages that are not spreadsheets and hold no row of a stored table. With search-first on, one row the
    /// question singles out (and its column headings) is kept: a lookup of it takes nothing from any other row.
    async fn without_tables(
        &self,
        passages: Vec<Passage>,
        question: &str,
        boundary: &Boundary,
    ) -> Result<Vec<Passage>, QueryError> {
        let mut spreadsheets = std::collections::BTreeSet::new();
        let mut rows = std::collections::BTreeSet::new();
        let mut tables = vec![];
        for info in self.knowledge.tables(boundary).await? {
            if !passages.iter().any(|p| p.version_id == info.version_id) {
                continue;
            }
            let name = info.source_name.to_lowercase();
            if [".csv", ".tsv", ".xlsx", ".xls", ".ods"]
                .iter()
                .any(|e| name.ends_with(e))
            {
                spreadsheets.insert(info.version_id.clone());
                if !self.native.search_first {
                    continue;
                }
            }
            let table = self.knowledge.table(&info.table_id, boundary).await?;
            for row in &table.rows {
                rows.extend(row.chunk_id.clone());
                rows.extend(row.cell_chunk_ids.iter().flatten().cloned());
            }
            tables.push(table);
        }
        let mut kept = std::collections::BTreeSet::new();
        if self.native.search_first {
            if let Some((t, r)) = one_row(question, &tables) {
                let row = &tables[t].rows[r];
                kept.extend(row.chunk_id.clone());
                kept.extend(row.cell_chunk_ids.iter().flatten().cloned());
                let id = &tables[t].info.table_id;
                kept.extend(
                    self.knowledge
                        .headings(id, boundary)
                        .await?
                        .into_iter()
                        .flatten(),
                );
                // a passage that also holds another row (a whole table in one chunk) is not one row
                for (i, table) in tables.iter().enumerate() {
                    for (j, other) in table.rows.iter().enumerate() {
                        if (i, j) != (t, r) {
                            for id in other.chunk_id.iter() {
                                kept.remove(id);
                            }
                            for id in other.cell_chunk_ids.iter().flatten() {
                                kept.remove(id);
                            }
                        }
                    }
                }
            }
        }
        Ok(passages
            .into_iter()
            .filter(|p| {
                kept.contains(&p.chunk_id)
                    || !spreadsheets.contains(&p.version_id) && !rows.contains(&p.chunk_id)
            })
            .collect())
    }

    /// Prose over the single-pass evidence, after the further searches the wording calls for.
    async fn investigated(
        &self,
        history: &[HistoryTurn],
        passages: Vec<Passage>,
        standalone: Option<&str>,
        focus: &context::Focus,
    ) -> Result<Reply, QueryError> {
        let wording = standalone.unwrap_or(&self.question.text);
        let passages = investigate::extend(
            self.knowledge,
            self.native.model.as_ref(),
            &self.question.scope,
            wording,
            focus,
            passages,
        )
        .await?;
        // a figure worked out from several rows is never left to the model, so no further passages are sought for it
        let passages = if self.native.document_first && !calculates(wording) {
            documents::extend(
                self.knowledge,
                self.native.model.as_ref(),
                wording,
                focus,
                passages,
            )
            .await?
        } else {
            passages
        };
        let mut reply = self.prose(history, &passages, standalone, focus).await?;
        if !reply.abstained && investigate::asks_for_a_list(wording) {
            let documents: std::collections::BTreeSet<&str> =
                passages.iter().map(|p| p.version_id.as_str()).collect();
            reply.answer = format!(
                "{}\n\n{} Passages from {} of {} files in scope were read.",
                reply.answer,
                investigate::LIST_NOTE,
                documents.len(),
                focus.boundary.version_ids.len()
            );
        }
        if reply.abstained {
            let names: std::collections::BTreeSet<String> = passages
                .iter()
                .map(|p| p.source_name.clone())
                .filter(|n| showable(n))
                .collect();
            turn::note(|n| n.closest = names.into_iter().take(CLOSEST_FILES).collect());
        }
        Ok(reply)
    }

    async fn prose(
        &self,
        history: &[HistoryTurn],
        passages: &[Passage],
        standalone: Option<&str>,
        focus: &context::Focus,
    ) -> Result<Reply, QueryError> {
        (self.emit)(Event::Phase(Phase::Reading));
        (self.emit)(Event::Phase(Phase::Answering));
        self.clock.enter("generation");
        let model = self.native.model.as_ref();
        let question = &self.question.text;
        let ask = prose::Ask {
            model,
            library: self.knowledge,
            question,
            standalone,
            history,
            passages,
            groups: &focus.groups,
            boundary: &focus.boundary,
            period_open: focus.documents.is_empty(),
            unverified_calc: self.native.unverified_calc,
        };
        let reply = prose::answer_timed(
            ask,
            || {
                self.clock.enter("citation_validation");
                (self.emit)(Event::Phase(Phase::Validating));
            },
            |writing| {
                self.clock.enter(if writing {
                    "regeneration"
                } else {
                    "citation_validation"
                });
            },
        )
        .await?;
        // The person's own wording, never a rewrite, decides whether one reading was picked for them.
        let reply = super::referent::review(&self.question.text, reply);
        let mut reply = contradiction::review(self.knowledge, reply, passages).await?;
        if reply.outcome == Outcome::ClarificationRequired
            || reply.violations.contains(&docket_core::audit::CONFLICT)
        {
            reply.unverified = None;
        }
        Ok(reply)
    }

    /// Everything read must still be readable when the answer is released. A reply without citations that is not the
    /// fixed abstention (a clarification) may name anything that was read, so all of it must still be readable.
    async fn still_authorized(&self, reply: &Reply, read: &Boundary) -> Result<bool, QueryError> {
        if reply.citations.is_empty() && reply.answer == ABSTENTION && reply.unverified.is_none() {
            return Ok(true);
        }
        let now = self.knowledge.boundary(&self.question.scope).await?;
        let readable = |version: &String| now.version_ids.contains(version);
        let shown = reply.unverified.iter().flat_map(|u| &u.citations);
        Ok(shown.clone().all(|c| readable(&c.version_id))
            && if reply.citations.is_empty() {
                read.version_ids.iter().all(readable)
            } else {
                reply.citations.iter().all(|c| readable(&c.version_id))
            })
    }

    async fn answer(&self) -> Result<Value, QueryError> {
        (self.emit)(Event::Phase(Phase::Retrieving));
        let scope = &self.question.scope;
        let explicit = *scope != ScopeRequest::All;
        let mut files = None;
        let reply = match self.knowledge.boundary(scope).await {
            Ok(boundary) if !boundary.version_ids.is_empty() => {
                files = explicit.then_some(boundary.version_ids.len());
                match self.reply(&boundary).await {
                    Ok(reply) => match self.still_authorized(&reply, &boundary).await {
                        Ok(true) => Ok(reply),
                        Ok(false) => Err(QueryError::Unauthorized),
                        Err(e) => Err(e),
                    },
                    Err(e) => Err(e),
                }
            }
            Ok(_) if explicit => Ok(outside_scope(scope, false)),
            Ok(_) => Err(QueryError::NoContent),
            Err(QueryError::NoContent) if explicit => Ok(outside_scope(scope, false)),
            Err(QueryError::Unauthorized) if explicit => Ok(outside_scope(scope, true)),
            Err(e) => Err(e),
        };
        let reply = match reply {
            Ok(reply) => reply,
            Err(QueryError::Unsupported(what)) => Reply::abstain(
                format!(
                    "Docket cannot work this out yet: {what}. You can ask for a total, average, highest, lowest, count \
or difference, naming the column and rows as the file prints them."
                ),
                Outcome::UnsupportedOperation,
            ),
            Err(QueryError::Unauthorized) => {
                let mut reply = Reply::abstain(ABSTENTION, Outcome::AuthorizationFailure)
                    .because("PERMISSION_CHANGED");
                reply.violations.push("citation_unauthorized");
                reply
            }
            Err(e) => return Err(e),
        };
        let reply = said_about(reply);
        if reply.outcome != Outcome::AuthorizationFailure {
            if let (Some(folder), Some(events)) =
                (std::env::var_os(turn::TRACE_DIR_ENV), turn::take_trace())
            {
                let mut events = events;
                events.push(json!({"event": "reply", "detail": {"answer": reply.answer,
                    "outcome": reply.outcome.code(), "reason": reply.abstention_reason,
                    "violations": reply.violations, "warnings": reply.warnings}}));
                turn::write(std::path::Path::new(&folder), events);
            }
        }
        if self.question.stream {
            (self.emit)(Event::Delta(reply.answer.clone()));
        }
        let notes = originals::notes(self.knowledge, &reply.citations).await;
        let cited: Vec<String> = reply.citations.iter().map(|c| c.chunk_id.clone()).collect();
        // advisory, as in the worker: a failed count never fails an answer
        let coverage = self.knowledge.index_coverage(&cited).await.ok().flatten();
        let mut out = reply.into_json(files, self.clock.timings());
        originals::annotate(&mut out, &notes);
        if let Some(coverage) = coverage {
            out["index_coverage"] = json!({"indexed": coverage.ready,
                "total": coverage.ready + coverage.keyword_only, "keyword_only": coverage.keyword_only,
                "indexing": true, "used_provisional": coverage.used_provisional});
            if coverage.used_provisional {
                out["validation_warnings"] = json!([answer_notes::coverage_statement(&coverage)]);
            }
        }
        Ok(out)
    }
}

impl NativeQuery {
    /// Answer one question, in the shape of the worker's `query.ask` reply.
    pub async fn run(
        &self,
        request: &AskRequest,
        cancel: &CancelToken,
        deadline: tokio::time::Instant,
        emit: &(dyn Fn(Event) + Send + Sync),
    ) -> Result<Value, Failure> {
        let question = Question::parse(request).map_err(Failure::BadRequest)?;
        let Some(knowledge) = self.knowledge.as_deref() else {
            let reply = Reply::abstain(
                "This question is not supported by the native engine yet: the native library is not connected.",
                Outcome::UnsupportedOperation,
            );
            return Ok(reply.into_json(None, json!({"total_s": 0.0})));
        };
        let clock = Clock::new();
        let turn = Turn {
            native: self,
            knowledge,
            question: &question,
            clock: &clock,
            emit,
        };
        tokio::select! {
            biased;
            _ = cancel.cancelled() => Err(QueryError::Cancelled.into()),
            _ = tokio::time::sleep_until(deadline) => Err(QueryError::TimedOut.into()),
            reply = turn::scoped(retrieve::once_per_turn(turn.answer())) => Ok(reply?),
        }
    }
}

#[cfg(test)]
mod clock_tests {
    use super::*;

    #[test]
    fn a_phase_entered_twice_is_summed_and_a_second_draft_is_its_own() {
        let clock = Clock::new();
        for phase in [
            "generation",
            "citation_validation",
            "regeneration",
            "citation_validation",
        ] {
            clock.enter(phase);
            std::thread::sleep(std::time::Duration::from_millis(5));
        }
        let by_phase = &clock.timings()["by_phase"];
        assert!(
            by_phase["citation_validation"].as_f64().unwrap() >= 0.009,
            "{by_phase}"
        );
        assert!(
            by_phase["regeneration"].as_f64().unwrap() >= 0.004,
            "{by_phase}"
        );
    }
}
