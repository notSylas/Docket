//! The turn envelope: one explicit, versioned record of a user turn as it moves through the daemon.
//!
//! Every field except `v`, `turn_id` and `input` is optional on the wire, and unknown fields are ignored,
//! so older clients and older records keep working. The envelope carries *references*: the conversation is
//! named by the id of the authoritative store (`ConversationRef`), never copied into the envelope.

use serde::{Deserialize, Serialize};

pub const ENVELOPE_VERSION: u32 = 1;

/// The closed vocabulary for how a question ended. Mirrors the worker's `AnswerOutcome` (INT-05);
/// only `complete` means every check that applies passed.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum AnswerOutcome {
    Complete,
    Partial,
    ClarificationRequired,
    InsufficientEvidence,
    UnsupportedOperation,
    AuthorizationFailure,
    Cancelled,
    InfrastructureFailure,
    /// The model's own calculation or comparison, shown after the checks refused it: never verified.
    #[serde(rename = "unverified_calculation")]
    Unverified,
}

/// The first line of an unverified calculation. Written by code; a draft holding these words is never shown.
pub const UNVERIFIED_LABEL: &str = "Calculated by the AI, not verified";
/// The grounding of a turn that shows one. Nothing that trusts documents or computed figures matches it.
pub const UNVERIFIED_GROUNDING: &str = "unverified";

impl AnswerOutcome {
    pub fn parse(s: &str) -> Option<Self> {
        Some(match s {
            "complete" => Self::Complete,
            "partial" => Self::Partial,
            "clarification_required" => Self::ClarificationRequired,
            "insufficient_evidence" => Self::InsufficientEvidence,
            "unsupported_operation" => Self::UnsupportedOperation,
            "authorization_failure" => Self::AuthorizationFailure,
            "cancelled" => Self::Cancelled,
            "infrastructure_failure" => Self::InfrastructureFailure,
            "unverified_calculation" => Self::Unverified,
            _ => return None,
        })
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Self::Complete => "complete",
            Self::Partial => "partial",
            Self::ClarificationRequired => "clarification_required",
            Self::InsufficientEvidence => "insufficient_evidence",
            Self::UnsupportedOperation => "unsupported_operation",
            Self::AuthorizationFailure => "authorization_failure",
            Self::Cancelled => "cancelled",
            Self::InfrastructureFailure => "infrastructure_failure",
            Self::Unverified => "unverified_calculation",
        }
    }

    /// An answer was given (possibly qualified, possibly unverified).
    pub fn is_answered(self) -> bool {
        matches!(self, Self::Complete | Self::Partial | Self::Unverified)
    }

    /// Terminal failures that no other route may paper over (same set as the worker's `allows_fallback`).
    pub fn allows_fallback(self) -> bool {
        !matches!(
            self,
            Self::Cancelled | Self::InfrastructureFailure | Self::AuthorizationFailure
        )
    }
}

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ExecutionState {
    #[default]
    Accepted,
    Running,
    Finished,
}

/// Where the conversation lives. `store` names the authoritative store; the content stays there.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ConversationRef {
    pub store: String,
    pub conversation_id: String,
}

/// What the turn may read. Chosen by the client or the daemon; never widened by a model.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct EvidenceScope {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub source_id: Option<String>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub document_ids: Vec<String>,
}

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct GenerationAccounting {
    pub calls_used: u32,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub limit: Option<u32>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ToolResult {
    pub tool: String,
    /// The tool action's status, as the store records it.
    pub status: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub action_id: Option<String>,
}

/// An earlier cited piece of evidence that a follow-up may still lean on.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct BoundRef {
    pub action_id: String,
    pub version_id: String,
    pub name: String,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum DropReason {
    /// The version is no longer in the authorised scope and nothing replaced it.
    VersionNotInScope,
    /// A newer version of the same document is in scope: the reference must be re-asked, not carried over.
    SupersededByNewVersion,
    /// It was computed from a dropped reference.
    DerivedFromDropped,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct DroppedRef {
    pub action_id: String,
    pub version_id: String,
    pub name: String,
    pub reason: DropReason,
    /// For `superseded_by_new_version`: the version now in scope.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub replaced_by: Option<String>,
}

/// Follow-up context resolved from the authoritative store.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct FollowUp {
    pub bound: Vec<BoundRef>,
    pub dropped: Vec<DroppedRef>,
    /// Earlier turns that this turn replaced by switching the document version: their figures are never carried forward.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub superseded: Vec<SupersededRef>,
}

/// An earlier turn replaced by this turn's scope switch (the turn is kept in the store, marked superseded).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct SupersededRef {
    pub turn_id: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub action_id: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TurnEnvelope {
    pub v: u32,
    pub turn_id: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub session_id: Option<String>,
    pub input: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub context: Option<ConversationRef>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub followup: Option<FollowUp>,
    #[serde(default)]
    pub scope: EvidenceScope,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub permissions: Vec<String>,
    /// Capability the turn was routed to, once known (a tool name such as `documents.ask`).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub capability: Option<String>,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub model_config_ids: Vec<String>,
    /// The id a client passes to cancel this turn (the request id).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub cancel_id: Option<String>,
    #[serde(default)]
    pub generations: GenerationAccounting,
    #[serde(default)]
    pub state: ExecutionState,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub tool_results: Vec<ToolResult>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub outcome: Option<AnswerOutcome>,
}

impl TurnEnvelope {
    pub fn new(turn_id: impl Into<String>, input: impl Into<String>) -> Self {
        Self {
            v: ENVELOPE_VERSION,
            turn_id: turn_id.into(),
            session_id: None,
            input: input.into(),
            context: None,
            followup: None,
            scope: EvidenceScope::default(),
            permissions: vec![],
            capability: None,
            model_config_ids: vec![],
            cancel_id: None,
            generations: GenerationAccounting::default(),
            state: ExecutionState::Accepted,
            tool_results: vec![],
            outcome: None,
        }
    }

    /// Close the envelope. A cancelled or failed turn can never carry a success outcome.
    pub fn finish(&mut self, outcome: AnswerOutcome) {
        self.state = ExecutionState::Finished;
        self.outcome = Some(outcome);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn minimal_and_unknown_field_envelopes_decode() {
        let e: TurnEnvelope =
            serde_json::from_value(json!({"v":1,"turn_id":"t","input":"q","future_field":1}))
                .unwrap();
        assert_eq!(e.state, ExecutionState::Accepted);
        assert!(e.outcome.is_none() && e.followup.is_none());
    }

    #[test]
    fn roundtrip_and_closed_outcome_names() {
        let mut e = TurnEnvelope::new("t", "q");
        e.context = Some(ConversationRef {
            store: "kernel".into(),
            conversation_id: "c1".into(),
        });
        e.finish(AnswerOutcome::InsufficientEvidence);
        let s = serde_json::to_string(&e).unwrap();
        assert!(s.contains("\"insufficient_evidence\""));
        assert_eq!(serde_json::from_str::<TurnEnvelope>(&s).unwrap(), e);
        for name in [
            "complete",
            "partial",
            "clarification_required",
            "insufficient_evidence",
            "unsupported_operation",
            "authorization_failure",
            "cancelled",
            "infrastructure_failure",
            "unverified_calculation",
        ] {
            let o = AnswerOutcome::parse(name).unwrap();
            assert_eq!(o.as_str(), name);
            assert_eq!(serde_json::to_value(o).unwrap(), json!(name));
        }
        assert!(AnswerOutcome::parse("success").is_none());
    }

    #[test]
    fn fallback_and_answered_rules_match_the_worker() {
        for o in [
            AnswerOutcome::Cancelled,
            AnswerOutcome::InfrastructureFailure,
            AnswerOutcome::AuthorizationFailure,
        ] {
            assert!(!o.allows_fallback() && !o.is_answered());
        }
        assert!(AnswerOutcome::InsufficientEvidence.allows_fallback());
        assert!(AnswerOutcome::Partial.is_answered());
    }
}
