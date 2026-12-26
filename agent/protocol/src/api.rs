//! Local HTTP/JSON API types (`/v1/...`) and the worker result shapes.

use crate::status::{IndexCoverage, Readiness, SourceCounts, StatusHealth};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

/// Phases reported while a question runs.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Phase {
    Retrieving,
    Reading,
    Answering,
    /// Streaming only: the answer text is complete and its citations are being
    /// checked against the evidence. The streamed text is not yet trustworthy.
    Validating,
    Done,
}

impl Phase {
    pub fn parse(s: &str) -> Option<Self> {
        match s {
            "retrieving" => Some(Self::Retrieving),
            "reading" => Some(Self::Reading),
            "answering" => Some(Self::Answering),
            "validating" => Some(Self::Validating),
            "done" => Some(Self::Done),
            _ => None,
        }
    }

    pub fn label(self) -> &'static str {
        match self {
            Self::Retrieving => "Searching...",
            Self::Reading => "Reading evidence...",
            Self::Answering => "Writing answer...",
            Self::Validating => "Validating citations...",
            Self::Done => "Done",
        }
    }
}

/// Restricts a question to one source or folder (both optional).
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct Scope {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub source_id: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub folder: Option<String>,
    /// Explicit document selection (`documents.v1`): the backend resolves each
    /// stable document id to its current version and refuses if any is unavailable.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub documents: Option<Vec<String>>,
}

/// Body of `POST /v1/ask` and params of the worker's `query.ask`.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct AskRequest {
    pub question: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub scope: Option<Scope>,
    /// Ask for a final checked answer delta on the SSE stream. Generated drafts
    /// stay private until the mandatory publication checks finish.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub stream: bool,
    /// Earlier turns of this conversation (oldest first), used only to resolve
    /// references such as "that one" in `question`. Retrieval, scope and
    /// authorization are decided from this turn's question and scope alone.
    /// Absent or empty: behaviour is unchanged.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub history: Vec<Turn>,
}

/// One earlier question and its answer.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Turn {
    pub question: String,
    pub answer: String,
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct Citation {
    pub label: String,
    pub source_display_name: String,
    pub chunk_id: String,
    #[serde(default)]
    pub excerpt: String,
    /// Source and evidence version the cited chunk came from. Present
    /// together or not at all; absent from older workers.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub source_id: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub evidence_version_id: Option<String>,
    /// Only for alias remaps: the chunk id the citation was resolved to.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub resolved_chunk_id: Option<String>,
    /// A caveat about the cited file as it is now (its original changed or is gone). The excerpt is still the indexed text.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub note: Option<String>,
}

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct Timings {
    #[serde(default)]
    pub total_s: f64,
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    pub by_phase: BTreeMap<String, f64>,
}

#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct AskResult {
    pub answer: String,
    pub abstained: bool,
    #[serde(default)]
    pub citations: Vec<Citation>,
    #[serde(default)]
    pub timings: Timings,
    /// Why the engine abstained, exactly as it recorded it (closed set, e.g.
    /// `NO_EVIDENCE`). Absent when the engine recorded none (a UI shows
    /// "not recorded"); never inferred here.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub abstention_reason: Option<String>,
    /// How much of the searched library was fully indexed (numbers only).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub index_coverage: Option<IndexCoverage>,
    /// Files in the query scope when it was resolved.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub scope_file_count: Option<u64>,
    /// Closed-code form of the engine's validation warnings.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub warning_codes: Vec<String>,
    /// Answer-level completeness of an explicit multi-document comparison.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub completeness: Option<Box<Completeness>>,
    /// How the question ended, in the worker's closed vocabulary (`complete`, `partial`,
    /// `clarification_required`, `insufficient_evidence`, `unsupported_operation`,
    /// `authorization_failure`, `cancelled`, `infrastructure_failure`). Passed through unchanged;
    /// absent from an older worker. Only `complete` means every applicable check passed.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub answer_outcome: Option<String>,
    /// Kinds (closed codes, no text) of requirements of the question that the answer does not establish.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub unmet_requirements: Vec<String>,
    /// Codes of the citation checks the answer failed.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub citation_violations: Vec<String>,
    /// Development diagnostic trace, passed through unchanged from the worker. Present only when the
    /// worker produced one (opt-in: `DOCKET_DIAG_TRACE=1` or the `diagnostics` request flag); never inferred.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub diagnostic_trace: Option<serde_json::Value>,
    /// The one typed figure a table-engine answer resolved, read from the engine's own record (not from the answer's prose).
    /// Absent unless the engine answered completely with a single figure.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub resolved_value: Option<ResolvedValue>,
    /// Cited chunk id -> stable document identity from the evidence authority (never a display name). Kept beside the
    /// citations, not in them, so that clients that build a `Citation` themselves are unaffected.
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    pub citation_documents: BTreeMap<String, String>,
    /// The model's refused calculation or comparison, labelled. The rest of this result is what it would be without
    /// it, so a reader that ignores the field shows and records only checked text.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub unverified: Option<Box<Unverified>>,
}

/// An answer that may be shown only as it stands: its first line is [`crate::turn::UNVERIFIED_LABEL`].
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct Unverified {
    pub answer: String,
    pub citations: Vec<Citation>,
}

impl AskResult {
    /// The worker states each citation's document identity inside the citation; read it from the raw reply.
    pub fn adopt_documents(&mut self, raw: &serde_json::Value) {
        let shown = raw["unverified"]["citations"].as_array();
        for c in raw["citations"]
            .as_array()
            .into_iter()
            .chain(shown)
            .flatten()
        {
            if let (Some(chunk), Some(document)) =
                (c["chunk_id"].as_str(), c["document_id"].as_str())
            {
                self.citation_documents
                    .insert(chunk.into(), document.into());
            }
        }
    }

    /// The identity of the document a citation was read from, or empty when the worker stated none.
    pub fn document_of(&self, chunk_id: &str) -> String {
        self.citation_documents
            .get(chunk_id)
            .cloned()
            .unwrap_or_default()
    }

    /// Closed codes of the worker's citation checks that mean "a figure stated in the answer is not supported for what was asked".
    /// A worker that withheld such a figure reports `figure_withheld` instead, so any of these on an answer means the worker's own
    /// enforcement did not run.
    pub const SUPPORT_CODES: [&'static str; 4] = [
        "numeric_unsupported",
        "figure_unbound",
        "cell_unbound",
        "figure_off_topic",
    ];

    /// The text that stands in for an answer whose unsupported figure could not be removed: no figure, no citation.
    pub const WITHHELD: &'static str = "I don't know based on the available evidence.\nNot established: a figure for this question could not be confirmed from the cited passages, so none is given.";

    /// Whether this is a given answer (not abstained, not a refusal outcome) that still carries a figure the worker's own audit
    /// reported as unsupported.
    pub fn carries_unsupported_figure(&self) -> bool {
        !self.abstained
            && self
                .citation_violations
                .iter()
                .any(|c| Self::SUPPORT_CODES.contains(&c.as_str()))
            && self
                .answer_outcome
                .as_deref()
                .is_none_or(|o| matches!(o, "complete" | "partial"))
    }

    /// Largest serialized diagnostic trace a client is sent.
    pub const TRACE_MAX_BYTES: usize = 64 * 1024;

    /// Whether the development trace is switched on (`DOCKET_DIAG_TRACE=1`), the only way to opt in.
    pub fn trace_enabled() -> bool {
        matches!(
            std::env::var("DOCKET_DIAG_TRACE")
                .ok()
                .as_deref()
                .map(|v| v.trim().to_ascii_lowercase())
                .as_deref(),
            Some("1" | "true" | "yes" | "on")
        )
    }

    /// The daemon's own bounds on the worker's opt-in trace, applied before it goes anywhere: dropped unless `enabled`; every
    /// string that names a document in `withheld` (display names and ids of documents outside the question's authorization) is
    /// replaced by `[withheld]`, as is any key that does; and one larger than `TRACE_MAX_BYTES` is replaced by a stub that says
    /// it was cut. Idempotent. The worker already scopes its own trace; this does not rely on it.
    pub fn guard_trace(&mut self, enabled: bool, withheld: &[String]) {
        let Some(mut trace) = self.diagnostic_trace.take() else {
            return;
        };
        if !enabled {
            return;
        }
        let needles: Vec<String> = withheld
            .iter()
            .filter(|w| w.trim().len() >= 3)
            .map(|w| w.to_lowercase())
            .collect();
        fn hit(s: &str, needles: &[String]) -> bool {
            let low = s.to_lowercase();
            needles.iter().any(|n| low.contains(n.as_str()))
        }
        fn scrub(v: &mut serde_json::Value, needles: &[String]) {
            match v {
                serde_json::Value::String(s) if hit(s, needles) => *s = "[withheld]".into(),
                serde_json::Value::Array(a) => a.iter_mut().for_each(|x| scrub(x, needles)),
                serde_json::Value::Object(o) => {
                    let keys: Vec<String> = o.keys().cloned().collect();
                    for k in keys {
                        if let Some(mut x) = o.remove(&k) {
                            scrub(&mut x, needles);
                            o.insert(
                                if hit(&k, needles) {
                                    "[withheld]".to_string()
                                } else {
                                    k
                                },
                                x,
                            );
                        }
                    }
                }
                _ => {}
            }
        }
        if !needles.is_empty() {
            scrub(&mut trace, &needles);
        }
        let bytes = trace.to_string().len();
        self.diagnostic_trace = Some(if bytes > Self::TRACE_MAX_BYTES {
            serde_json::json!({"schema": trace.get("schema").cloned().unwrap_or(serde_json::Value::Null), "truncated": true, "bytes": bytes})
        } else {
            trace
        });
    }

    /// The daemon's own enforcement of verification: an answer that still carries an unsupported figure is replaced, whole, by a
    /// withdrawal that states no figure and cites nothing (the typed value, the citations and the unmet requirements of the draft go
    /// with it). It does not rely on the worker having done this. Returns whether it acted. Idempotent.
    pub fn enforce_verification(&mut self) -> bool {
        let authorization = self
            .citation_violations
            .iter()
            .any(|c| c == "citation_unauthorized")
            || self.answer_outcome.as_deref() == Some("authorization_failure");
        let unavailable = self
            .citation_violations
            .iter()
            .any(|c| c == "audit_unavailable")
            || self.answer_outcome.as_deref() == Some("infrastructure_failure");
        let unsupported_claim = self.citation_violations.iter().any(|c| {
            matches!(
                c.as_str(),
                "claim_unsupported" | "claim_unverified" | "uncited_answer"
            )
        });
        // What may not be read, or could not be checked, is not shown unverified either.
        if authorization || unavailable || self.carries_unsupported_figure() {
            self.unverified = None;
        }
        if authorization || unavailable || unsupported_claim {
            let outcome = if authorization {
                "authorization_failure"
            } else if unavailable {
                "infrastructure_failure"
            } else {
                "insufficient_evidence"
            };
            let reason = if authorization {
                "PERMISSION_CHANGED"
            } else if unavailable {
                "VERIFIER_UNAVAILABLE"
            } else {
                "INSUFFICIENT_SUPPORT"
            };
            let changed = self.answer != "I don't know based on the available evidence."
                || !self.abstained
                || !self.citations.is_empty()
                || self.diagnostic_trace.is_some()
                || self.resolved_value.is_some();
            self.answer = "I don't know based on the available evidence.".into();
            self.abstained = true;
            self.citations.clear();
            self.citation_documents.clear();
            self.resolved_value = None;
            self.diagnostic_trace = None;
            self.completeness = None;
            self.unmet_requirements.clear();
            self.warning_codes.clear();
            self.answer_outcome = Some(outcome.into());
            self.abstention_reason = Some(reason.into());
            return changed;
        }
        if !self.carries_unsupported_figure() {
            return false;
        }
        self.answer = Self::WITHHELD.to_string();
        self.abstained = true;
        self.citations.clear();
        self.citation_documents.clear();
        self.resolved_value = None;
        self.answer_outcome = Some("insufficient_evidence".into());
        if self.abstention_reason.is_none() {
            self.abstention_reason = Some("INSUFFICIENT_SUPPORT".into());
        }
        if !self
            .citation_violations
            .iter()
            .any(|c| c == "figure_withheld")
        {
            self.citation_violations.push("figure_withheld".into());
        }
        true
    }
}

/// A figure the engine resolved: the number as printed without separators, and its unit when the table states one.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct ResolvedValue {
    pub number: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub unit: Option<String>,
}

/// Whether the answer states what each required document says about the question.
/// Names are display names only; `status` is `verified`, `incomplete` or `unverified`.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct Completeness {
    pub status: String,
    #[serde(default)]
    pub documents: Vec<CompletenessDoc>,
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct CompletenessDoc {
    pub name: String,
    /// `complete`, `incomplete` or `unverified`.
    pub status: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct SourceInfo {
    pub id: String,
    pub display_name: String,
    pub path: String,
    pub status: String,
    /// Files usable now: READY or keyword-only versions that have chunks.
    #[serde(default)]
    pub files: u32,
    /// Readiness (needs the `status.v2` capability); absent from old workers.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub readiness: Option<Readiness>,
    /// Closed-set anomaly flags, e.g. `empty_ready`, `interrupted_job`.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub anomalies: Vec<String>,
    /// Counts by accounting unit; see `docket_proto::status`.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub counts: Option<SourceCounts>,
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct SourcesResponse {
    pub sources: Vec<SourceInfo>,
}

/// Result of the worker's `status` method.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct WorkerStatus {
    #[serde(default)]
    pub model: String,
    #[serde(default)]
    pub embed_model: String,
    #[serde(default)]
    pub chunks: Option<u64>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum WorkerState {
    Starting,
    Up,
    Down,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct WorkerInfo {
    pub state: WorkerState,
    pub restarts: u64,
    #[serde(default)]
    pub model: String,
    #[serde(default)]
    pub chunks: Option<u64>,
    /// No worker process is running and none is needed: the next call that wants one starts it. `state` is then `up`.
    /// Only ever true with `DOCKET_WORKER_LIFECYCLE=on_demand`, and absent from the JSON otherwise.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub standby: bool,
}

/// Response of `GET /v1/status`.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct StatusResponse {
    pub service: String,
    pub version: String,
    pub worker: WorkerInfo,
    pub busy: bool,
    /// Optional feature flags, e.g. `"tasks.v1"`. Absent from the JSON when
    /// empty, so older clients see exactly the old document.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub capabilities: Vec<String>,
    /// Health sections with freshness (only with the `status.v2` capability).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub health: Option<Box<StatusHealth>>,
}

impl StatusResponse {
    pub fn has_capability(&self, name: &str) -> bool {
        self.capabilities.iter().any(|c| c == name)
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ErrorBody {
    pub code: String,
    pub message: String,
    pub request_id: String,
}

/// Error envelope for every non-2xx response and SSE `error` event.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ApiError {
    pub error: ErrorBody,
}

/// One decoded server-sent event of `POST /v1/ask`.
#[derive(Debug, Clone, PartialEq)]
pub enum AskEvent {
    Phase(Phase),
    /// A piece of the answer text. Unvalidated until `Result` arrives.
    Delta(String),
    /// Final, authoritative answer; replaces any streamed text.
    Result(Box<AskResult>),
    Error(String),
}

/// Decode an SSE event by name and data. `None` for unknown events and for
/// malformed data, so a newer daemon never breaks an older client.
pub fn parse_ask_event(event: &str, data: &str) -> Option<AskEvent> {
    match event {
        "phase" => {
            let v: serde_json::Value = serde_json::from_str(data).ok()?;
            Phase::parse(v.get("phase")?.as_str()?).map(AskEvent::Phase)
        }
        "delta" => {
            let v: serde_json::Value = serde_json::from_str(data).ok()?;
            Some(AskEvent::Delta(v.get("text")?.as_str()?.to_string()))
        }
        "result" => serde_json::from_str(data)
            .ok()
            .map(|r| AskEvent::Result(Box::new(r))),
        "error" => Some(AskEvent::Error(
            serde_json::from_str::<ApiError>(data)
                .map(|e| e.error.message)
                .unwrap_or_else(|_| "the question could not be answered".into()),
        )),
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn parses_ask_events() {
        assert_eq!(
            parse_ask_event("phase", r#"{"phase":"validating"}"#),
            Some(AskEvent::Phase(Phase::Validating))
        );
        assert_eq!(
            parse_ask_event("delta", r#"{"text":"2,6"}"#),
            Some(AskEvent::Delta("2,6".into()))
        );
        assert!(matches!(
            parse_ask_event("result", r#"{"answer":"a","abstained":false}"#),
            Some(AskEvent::Result(_))
        ));
        assert_eq!(
            parse_ask_event(
                "error",
                r#"{"error":{"code":"x","message":"boom","request_id":"r"}}"#
            ),
            Some(AskEvent::Error("boom".into()))
        );
        assert_eq!(
            parse_ask_event("error", "garbage"),
            Some(AskEvent::Error("the question could not be answered".into()))
        );
        // Unknown event names and malformed payloads are skipped, not fatal.
        assert_eq!(parse_ask_event("future", "{}"), None);
        assert_eq!(parse_ask_event("delta", r#"{"nope":1}"#), None);
        assert_eq!(parse_ask_event("phase", r#"{"phase":"???"}"#), None);
        assert_eq!(parse_ask_event("result", "{"), None);
    }

    #[test]
    fn stream_flag_is_omitted_unless_set() {
        let mut a = AskRequest {
            question: "q".into(),
            scope: None,
            stream: false,
            history: Vec::new(),
        };
        assert_eq!(serde_json::to_value(&a).unwrap(), json!({"question":"q"}));
        a.stream = true;
        assert_eq!(
            serde_json::to_value(&a).unwrap(),
            json!({"question":"q","stream":true})
        );
        let old: AskRequest = serde_json::from_value(json!({"question":"q"})).unwrap();
        assert!(!old.stream);
    }

    #[test]
    fn ask_result_round_trip() {
        let r = AskResult {
            answer: "2,650 [a#1]".into(),
            abstained: false,
            citations: vec![Citation {
                label: "[a#1]".into(),
                source_display_name: "a.txt".into(),
                chunk_id: "c1".into(),
                excerpt: "x".into(),
                ..Default::default()
            }],
            timings: Timings {
                total_s: 1.5,
                by_phase: BTreeMap::from([("generation".to_string(), 1.2)]),
            },
            ..Default::default()
        };
        let s = serde_json::to_string(&r).unwrap();
        assert_eq!(serde_json::from_str::<AskResult>(&s).unwrap(), r);
    }

    #[test]
    fn resolved_value_passes_through_and_is_omitted_when_absent() {
        let none: AskResult =
            serde_json::from_value(json!({"answer":"a","abstained":false})).unwrap();
        assert!(
            none.resolved_value.is_none()
                && !serde_json::to_string(&none)
                    .unwrap()
                    .contains("resolved_value")
        );
        let with: AskResult = serde_json::from_value(
            json!({"answer":"a","abstained":false,"resolved_value":{"number":"1090","unit":"mwh"}}),
        )
        .unwrap();
        assert_eq!(
            with.resolved_value,
            Some(ResolvedValue {
                number: "1090".into(),
                unit: Some("mwh".into())
            })
        );
    }

    fn with_trace(trace: serde_json::Value) -> AskResult {
        serde_json::from_value(
            json!({"answer": "a", "abstained": false, "diagnostic_trace": trace}),
        )
        .unwrap()
    }

    #[test]
    fn guard_trace_is_opt_in_scoped_and_bounded() {
        let mut r = with_trace(json!({"schema": 1}));
        r.guard_trace(false, &[]);
        assert!(
            r.diagnostic_trace.is_none(),
            "dropped unless the daemon opted in"
        );

        let mut r = with_trace(
            json!({"schema": 1, "docs": ["Orchard.pdf", "SECRET-ledger.xlsx", {"id": "doc_secret", "note": "see Secret-Ledger.xlsx p2"}],
                                      "by": {"secret-LEDGER.xlsx": 2, "ok": 1}}),
        );
        r.guard_trace(
            true,
            &[
                "SECRET-ledger.xlsx".into(),
                "doc_secret".into(),
                "ab".into(),
            ],
        );
        let t = r.diagnostic_trace.clone().unwrap().to_string();
        assert!(
            !t.to_lowercase().contains("secret")
                && t.contains("Orchard.pdf")
                && t.contains("\"ok\":1"),
            "{t}"
        );
        // idempotent
        let before = r.diagnostic_trace.clone();
        r.guard_trace(true, &["SECRET-ledger.xlsx".into()]);
        assert_eq!(r.diagnostic_trace, before);

        let mut r =
            with_trace(json!({"schema": 1, "filler": "x".repeat(AskResult::TRACE_MAX_BYTES + 1)}));
        r.guard_trace(true, &[]);
        let t = r.diagnostic_trace.unwrap();
        assert_eq!(
            (t["truncated"].clone(), t["schema"].clone()),
            (json!(true), json!(1))
        );
        assert!(t.to_string().len() < 200);
    }

    #[test]
    fn diagnostic_trace_passes_through_and_is_omitted_when_absent() {
        let none: AskResult =
            serde_json::from_value(json!({"answer":"a","abstained":false})).unwrap();
        assert!(none.diagnostic_trace.is_none());
        assert!(!serde_json::to_string(&none)
            .unwrap()
            .contains("diagnostic_trace"));
        let with: AskResult = serde_json::from_value(
            json!({"answer":"a","abstained":false,"diagnostic_trace":{"v":1,"x":[1,2]}}),
        )
        .unwrap();
        assert_eq!(with.diagnostic_trace, Some(json!({"v":1,"x":[1,2]})));
        let back: AskResult = serde_json::from_str(&serde_json::to_string(&with).unwrap()).unwrap();
        assert_eq!(back, with);
    }

    #[test]
    fn citation_new_fields_are_optional_and_omitted() {
        let old =
            r#"{"label":"[a#1]","source_display_name":"a.txt","chunk_id":"c1","excerpt":"x"}"#;
        let c: Citation = serde_json::from_str(old).unwrap();
        assert_eq!(
            (&c.source_id, &c.evidence_version_id, &c.resolved_chunk_id),
            (&None, &None, &None)
        );
        assert_eq!(serde_json::to_string(&c).unwrap(), old);
        let new = r#"{"label":"l","source_display_name":"a","chunk_id":"c","excerpt":"","source_id":"s","evidence_version_id":"v","resolved_chunk_id":"r"}"#;
        let c: Citation = serde_json::from_str(new).unwrap();
        assert_eq!(c.source_id.as_deref(), Some("s"));
        assert_eq!(serde_json::to_string(&c).unwrap(), new);
    }

    #[test]
    fn worker_shape_deserializes_with_defaults() {
        let r: AskResult =
            serde_json::from_value(json!({"answer":"I don't know.","abstained":true})).unwrap();
        assert!(r.abstained && r.citations.is_empty() && r.timings.total_s == 0.0);
    }

    #[test]
    fn scope_and_phase_wire_names() {
        let a = AskRequest {
            question: "q".into(),
            scope: Some(Scope {
                source_id: Some("s".into()),
                folder: None,
                documents: None,
            }),
            stream: false,
            history: Vec::new(),
        };
        assert_eq!(
            serde_json::to_value(&a).unwrap(),
            json!({"question":"q","scope":{"source_id":"s"}})
        );
        assert_eq!(
            serde_json::to_value(Phase::Reading).unwrap(),
            json!("reading")
        );
        assert_eq!(Phase::parse("done"), Some(Phase::Done));
        assert_eq!(Phase::parse("bogus"), None);
    }

    #[test]
    fn status_round_trip() {
        let s = StatusResponse {
            service: "ok".into(),
            version: "0.1.0".into(),
            worker: WorkerInfo {
                state: WorkerState::Up,
                restarts: 2,
                model: "qwen3:14b".into(),
                chunks: Some(9),
                standby: false,
            },
            busy: false,
            capabilities: vec![],
            health: None,
        };
        let v = serde_json::to_string(&s).unwrap();
        assert!(v.contains(r#""state":"up""#));
        assert!(!v.contains("capabilities"), "old shape when empty");
        assert_eq!(serde_json::from_str::<StatusResponse>(&v).unwrap(), s);
        let with = StatusResponse {
            capabilities: vec!["tasks.v1".into()],
            ..s
        };
        let v = serde_json::to_string(&with).unwrap();
        assert!(v.contains(r#""capabilities":["tasks.v1"]"#));
        assert!(with.has_capability("tasks.v1") && !with.has_capability("x"));
        assert_eq!(serde_json::from_str::<StatusResponse>(&v).unwrap(), with);
    }
    #[test]
    fn old_documents_are_byte_identical_when_new_fields_are_absent() {
        let status = r#"{"service":"ok","version":"0.1.0","worker":{"state":"up","restarts":0,"model":"m","chunks":1},"busy":false}"#;
        let s: StatusResponse = serde_json::from_str(status).unwrap();
        assert_eq!(serde_json::to_string(&s).unwrap(), status);
        let src = r#"{"sources":[{"id":"s","display_name":"d","path":"/p","status":"active","files":3}]}"#;
        let r: SourcesResponse = serde_json::from_str(src).unwrap();
        assert_eq!(serde_json::to_string(&r).unwrap(), src);
        let ask = r#"{"answer":"a","abstained":true,"citations":[],"timings":{"total_s":0.5}}"#;
        let a: AskResult = serde_json::from_str(ask).unwrap();
        assert_eq!(serde_json::to_string(&a).unwrap(), ask);
        assert!(a.abstention_reason.is_none() && a.warning_codes.is_empty());
    }

    #[test]
    fn an_answer_that_still_carries_an_unsupported_figure_is_withdrawn_whole() {
        let draft = |outcome: &str, codes: &[&str]| -> AskResult {
            let mut r: AskResult = serde_json::from_value(json!({
                "answer": "The cost was 211. [a.pdf #c1]", "abstained": false, "answer_outcome": outcome,
                "citations": [{"citation_label": "[a.pdf #c1]", "chunk_id": "c1", "source_display_name": "a.pdf", "label": "[a.pdf #c1]", "excerpt": "x"}],
                "resolved_value": {"number": "211"}, "unmet_requirements": ["period"]
            })).unwrap();
            r.citation_violations = codes.iter().map(|c| c.to_string()).collect();
            r
        };
        // every support code, on a partial or a (wrongly) complete answer
        for code in AskResult::SUPPORT_CODES {
            for outcome in ["partial", "complete"] {
                let mut r = draft(outcome, &["citation_irrelevant", code]);
                assert!(r.carries_unsupported_figure());
                assert!(r.enforce_verification());
                assert!(
                    r.abstained && r.citations.is_empty() && r.resolved_value.is_none(),
                    "{code} {outcome}"
                );
                assert!(
                    !r.answer.chars().any(|c| c.is_ascii_digit()),
                    "{}",
                    r.answer
                );
                assert_eq!(r.answer_outcome.as_deref(), Some("insufficient_evidence"));
                assert!(r.citation_violations.iter().any(|c| c == "figure_withheld"));
                assert!(!r.enforce_verification(), "idempotent");
            }
        }
        // what is not a support violation, an abstention, a refusal outcome or an already-withheld answer is left alone
        for (outcome, codes) in [
            ("partial", vec!["citation_irrelevant"]),
            ("partial", vec!["figure_withheld"]),
            ("partial", vec![]),
            ("complete", vec![]),
        ] {
            let mut r = draft(outcome, &codes);
            let before = r.clone();
            assert!(
                !r.enforce_verification() && r == before,
                "{outcome} {codes:?}"
            );
        }
        let mut abst = draft("insufficient_evidence", &["numeric_unsupported"]);
        abst.abstained = true;
        assert!(!abst.enforce_verification());
    }

    /// The worker's wire shapes at final publication: a failed mandatory check closes the whole result, and passages quoted
    /// in place of an unproved answer are published as sent.
    #[test]
    fn publication_closes_failed_checks_and_keeps_limited_quotations() {
        let wire = |code: &str, outcome: &str| -> AskResult {
            serde_json::from_value(json!({
                "answer": "SYNTHETIC-TEXT 991", "abstained": false, "answer_outcome": outcome, "citation_violations": [code],
                "citations": [{"label": "[p.txt #c]", "source_display_name": "p.txt", "chunk_id": "c"}],
            }))
            .unwrap()
        };
        for code in [
            "citation_unauthorized",
            "audit_unavailable",
            "claim_unsupported",
            "claim_unverified",
            "uncited_answer",
        ] {
            let mut r = wire(code, "partial");
            assert!(r.enforce_verification(), "{code}");
            assert!(
                r.abstained && r.citations.is_empty() && !r.answer.contains("SYNTHETIC"),
                "{code}: {r:?}"
            );
        }
        let mut quoted = wire("prose_limited", "partial");
        let before = quoted.clone();
        assert!(!quoted.enforce_verification() && quoted == before);
    }

    #[test]
    fn answer_outcome_passes_through_unchanged() {
        let a: AskResult = serde_json::from_value(json!({
            "answer":"x","abstained":false,"answer_outcome":"partial",
            "unmet_requirements":["period"],"citation_violations":["numeric_unsupported"]
        }))
        .unwrap();
        assert_eq!(a.answer_outcome.as_deref(), Some("partial"));
        assert_eq!(a.unmet_requirements, vec!["period".to_string()]);
        let back = serde_json::to_value(&a).unwrap();
        assert_eq!(back["answer_outcome"], "partial");
        assert_eq!(back["citation_violations"][0], "numeric_unsupported");
    }

    #[test]
    fn new_ask_and_source_fields_round_trip() {
        let a: AskResult = serde_json::from_value(json!({
            "answer":"x","abstained":true,"abstention_reason":"NO_EVIDENCE","scope_file_count":4,
            "index_coverage":{"indexed":3,"total":5,"keyword_only":2,"used_provisional":true},
            "warning_codes":["no_citations"]
        }))
        .unwrap();
        assert_eq!(a.abstention_reason.as_deref(), Some("NO_EVIDENCE"));
        assert_eq!(a.index_coverage.as_ref().unwrap().total, 5);
        assert_eq!(
            serde_json::from_str::<AskResult>(&serde_json::to_string(&a).unwrap()).unwrap(),
            a
        );
        let r: SourcesResponse = serde_json::from_value(json!({"sources":[{
            "id":"s","display_name":"d","path":"/p","status":"active","files":1,"readiness":"partial",
            "anomalies":["empty_ready"],"counts":{"versions":{"known":true,"total":2,"ready":1,"empty_ready":1,"reconciles":true}}
        }]})).unwrap();
        let s = &r.sources[0];
        assert_eq!(s.readiness, Some(Readiness::Partial));
        assert_eq!(
            s.counts
                .as_ref()
                .unwrap()
                .versions
                .as_ref()
                .unwrap()
                .empty_ready,
            Some(1)
        );
        let odd: SourceInfo = serde_json::from_value(
            json!({"id":"s","display_name":"d","path":"p","status":"a","readiness":"???"}),
        )
        .unwrap();
        assert_eq!(odd.readiness, Some(Readiness::Unknown));
    }
}
