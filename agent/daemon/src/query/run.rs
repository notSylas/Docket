//! One question's lifecycle. Cancelling or passing the deadline drops the work in progress, which closes the connection to
//! the model and stops the generation.

use super::planner::{self, Route};
use super::publish::citations::ABSTENTION;
use super::publish::originals;
use super::publish::showable;
use super::request::Question;
use super::respond::{Outcome, Reply};
use super::{context, prose, retrieve, structured, NativeQuery};
use crate::worker::CancelToken;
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
        let by_phase: serde_json::Map<String, Value> = spent
            .done
            .iter()
            .map(|(name, s)| (name.to_string(), json!(round(*s))))
            .collect();
        json!({"total_s": round(self.started.elapsed().as_secs_f64()), "by_phase": by_phase})
    }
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
            &focus,
        )
        .await?;
        match route {
            // both may repeat column names, row labels and values from the documents
            Route::Clarify(text) => Ok(Reply::abstain(
                if showable(&text) {
                    text
                } else {
                    "Name the column, the rows and the period you mean in the question itself."
                        .to_string()
                },
                Outcome::ClarificationRequired,
            )),
            Route::Unsupported(what) => Err(QueryError::Unsupported(if showable(&what) {
                what
            } else {
                "this calculation over these tables".to_string()
            })),
            Route::Table(planned) => {
                self.clock.enter("compute");
                Ok(structured::answer(&planned.0, &planned.1, boundary))
            }
            Route::Text(passages) => {
                self.prose(&history, &passages, &focus.groups, boundary)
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
                        self.prose(&history, &passages, &focus.groups, boundary)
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

    async fn prose(
        &self,
        history: &[HistoryTurn],
        passages: &[Passage],
        groups: &[Vec<String>],
        boundary: &Boundary,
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
            history,
            passages,
            groups,
            boundary,
        };
        prose::answer(ask, || {
            self.clock.enter("citation_validation");
            (self.emit)(Event::Phase(Phase::Validating));
        })
        .await
        // The person's own wording, never a rewrite, decides whether one reading was picked for them.
        .map(|reply| super::referent::review(&self.question.text, reply))
    }

    /// Everything read must still be readable when the answer is released. A reply without citations that is not the
    /// fixed abstention (a clarification) may name anything that was read, so all of it must still be readable.
    async fn still_authorized(&self, reply: &Reply, read: &Boundary) -> Result<bool, QueryError> {
        if reply.citations.is_empty() && reply.answer == ABSTENTION {
            return Ok(true);
        }
        let now = self.knowledge.boundary(&self.question.scope).await?;
        let readable = |version: &String| now.version_ids.contains(version);
        Ok(if reply.citations.is_empty() {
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
                format!("This question is not supported by the native engine yet: {what}."),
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
        if self.question.stream {
            (self.emit)(Event::Delta(reply.answer.clone()));
        }
        let notes = originals::notes(self.knowledge, &reply.citations).await;
        let mut out = reply.into_json(files, self.clock.timings());
        originals::annotate(&mut out, &notes);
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
            reply = retrieve::once_per_turn(turn.answer()) => Ok(reply?),
        }
    }
}
