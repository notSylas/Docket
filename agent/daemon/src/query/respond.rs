//! The reply, in the shape of the worker's `query.ask`, so the API, tasks and clients are unchanged.

use serde_json::{json, Map, Value};

const EXCERPT_CHARS: usize = 400;

/// How a question ended, in the worker's closed vocabulary.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Outcome {
    Complete,
    Partial,
    ClarificationRequired,
    InsufficientEvidence,
    UnsupportedOperation,
    AuthorizationFailure,
}

impl Outcome {
    pub fn code(self) -> &'static str {
        match self {
            Self::Complete => "complete",
            Self::Partial => "partial",
            Self::ClarificationRequired => "clarification_required",
            Self::InsufficientEvidence => "insufficient_evidence",
            Self::UnsupportedOperation => "unsupported_operation",
            Self::AuthorizationFailure => "authorization_failure",
        }
    }
}

#[derive(Debug, Clone)]
pub struct Cite {
    pub label: String,
    pub source_display_name: String,
    pub chunk_id: String,
    pub text: String,
    pub source_id: String,
    pub version_id: String,
    pub document_id: Option<String>,
}

#[derive(Debug, Clone)]
pub struct Reply {
    pub answer: String,
    pub abstained: bool,
    pub outcome: Outcome,
    pub citations: Vec<Cite>,
    pub abstention_reason: Option<&'static str>,
    pub violations: Vec<&'static str>,
    pub warnings: Vec<&'static str>,
    pub resolved_value: Option<(String, Option<String>)>,
    /// Which of the required documents the answer used (`publish::completeness`).
    pub completeness: Option<Value>,
    /// The refused calculation, labelled, beside the reply above (`publish::unverified`).
    pub unverified: Option<Unverified>,
}

#[derive(Debug, Clone)]
pub struct Unverified {
    pub answer: String,
    pub citations: Vec<Cite>,
}

impl Cite {
    fn json(&self, grant: bool) -> Value {
        let mut out = json!({"label": self.label, "source_display_name": self.source_display_name,
            "chunk_id": self.chunk_id, "excerpt": excerpt(&self.text)});
        if grant {
            out["source_id"] = json!(self.source_id);
            out["evidence_version_id"] = json!(self.version_id);
            if let Some(d) = self.document_id.as_deref().filter(|d| !d.is_empty()) {
                out["document_id"] = json!(d);
            }
        }
        out
    }
}

/// Line structure kept, runs of spaces collapsed, blank lines dropped, bounded (as `excerpt_text` in the worker).
pub fn excerpt(text: &str) -> String {
    text.lines()
        .map(|l| l.split_whitespace().collect::<Vec<_>>().join(" "))
        .filter(|l| !l.is_empty())
        .collect::<Vec<_>>()
        .join("\n")
        .chars()
        .take(EXCERPT_CHARS)
        .collect()
}

impl Reply {
    pub fn abstain(answer: impl Into<String>, outcome: Outcome) -> Self {
        Self {
            answer: answer.into(),
            abstained: true,
            outcome,
            citations: vec![],
            abstention_reason: None,
            violations: vec![],
            warnings: vec![],
            resolved_value: None,
            completeness: None,
            unverified: None,
        }
    }

    pub fn because(mut self, reason: &'static str) -> Self {
        self.abstention_reason = Some(reason);
        self
    }

    pub fn into_json(self, scope_file_count: Option<usize>, timings: Value) -> Value {
        // Evidence grants only for an answer that was given.
        let citations: Vec<Value> = self
            .citations
            .iter()
            .map(|c| c.json(!self.abstained))
            .collect();
        let mut out = Map::new();
        out.insert("answer".into(), json!(self.answer));
        out.insert("abstained".into(), json!(self.abstained));
        out.insert("answer_outcome".into(), json!(self.outcome.code()));
        out.insert("citations".into(), json!(citations));
        out.insert("timings".into(), timings);
        if let Some(u) = &self.unverified {
            let cited: Vec<Value> = u.citations.iter().map(|c| c.json(true)).collect();
            out.insert(
                "unverified".into(),
                json!({"answer": u.answer, "citations": cited}),
            );
        }
        if let Some(reason) = self.abstention_reason {
            out.insert("abstention_reason".into(), json!(reason));
        }
        if !self.violations.is_empty() {
            out.insert("citation_violations".into(), json!(self.violations));
        }
        if !self.warnings.is_empty() {
            out.insert("warning_codes".into(), json!(self.warnings));
        }
        if let Some(completeness) = self.completeness {
            out.insert("completeness".into(), completeness);
        }
        if let Some(count) = scope_file_count {
            out.insert("scope_file_count".into(), json!(count));
        }
        if let Some((number, unit)) = self.resolved_value {
            let mut value = json!({"number": number});
            if let Some(unit) = unit {
                value["unit"] = json!(unit);
            }
            out.insert("resolved_value".into(), value);
        }
        Value::Object(out)
    }
}
