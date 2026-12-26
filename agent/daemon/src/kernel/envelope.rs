//! The turn envelope's two derived facts: what a follow-up may still lean on, and how a turn ended.
//!
//! Both are pure functions of the kernel store's records (the authoritative conversation store for the
//! desktop and for `/v1/kernel/turns`): nothing is copied into a second store.

use super::store::{Status, Turn};
use docket_proto::turn::{AnswerOutcome, BoundRef, DropReason, DroppedRef, FollowUp};
use std::collections::{BTreeMap, HashSet};

/// The authorised evidence versions right now: stable document ID -> version ID currently in scope.
/// A reference to any other version is stale or unauthorised and is not carried into the new turn.
pub type ScopeVersions = BTreeMap<String, String>;

/// Resolve the earlier evidence a follow-up may use, from the stored turns (oldest first).
///
/// * Only published, un-revoked, finished turns count (the same rule the kernel's `context` applies).
/// * Evidence whose version is not in scope is dropped and recorded; when the same document is in scope at
///   another version the reason is `superseded_by_new_version` (the user must re-ask against the new one).
/// * An action derived from a dropped action is dropped too, so "the difference" never survives the
///   figures it was computed from.
pub fn resolve_followup(turns: &[Turn], scope: &ScopeVersions) -> FollowUp {
    let in_scope: HashSet<&str> = scope.values().map(String::as_str).collect();
    let mut out = FollowUp::default();
    let mut gone: HashSet<String> = HashSet::new();
    for t in turns
        .iter()
        .filter(|t| !t.unpublished && !t.revoked && t.status != Status::Running)
    {
        let Some(a) = &t.action else { continue };
        if a.evidence.is_empty() && a.derived_from.is_empty() {
            continue;
        }
        let mut dropped_here = false;
        for e in &a.evidence {
            if in_scope.contains(e.version_id.as_str()) {
                continue;
            }
            dropped_here = true;
            let replaced_by = scope.get(&e.document_id).cloned();
            out.dropped.push(DroppedRef {
                action_id: a.id.clone(),
                version_id: e.version_id.clone(),
                name: e.name.clone(),
                reason: if replaced_by.is_some() {
                    DropReason::SupersededByNewVersion
                } else {
                    DropReason::VersionNotInScope
                },
                replaced_by,
            });
        }
        if !dropped_here && a.derived_from.iter().any(|d| gone.contains(d)) {
            dropped_here = true;
            out.dropped.push(DroppedRef {
                action_id: a.id.clone(),
                version_id: a
                    .evidence
                    .first()
                    .map(|e| e.version_id.clone())
                    .unwrap_or_default(),
                name: a
                    .evidence
                    .first()
                    .map(|e| e.name.clone())
                    .unwrap_or_default(),
                reason: DropReason::DerivedFromDropped,
                replaced_by: None,
            });
        }
        if dropped_here {
            gone.insert(a.id.clone());
        } else {
            for e in &a.evidence {
                out.bound.push(BoundRef {
                    action_id: a.id.clone(),
                    version_id: e.version_id.clone(),
                    name: e.name.clone(),
                });
            }
        }
    }
    out
}

/// The earlier turns that `by` replaced through a scope switch, oldest first.
pub fn superseded_by(turns: &[Turn], by: &str) -> Vec<docket_proto::turn::SupersededRef> {
    turns
        .iter()
        .filter(|t| t.thread.as_ref().and_then(|x| x.superseded_by.as_deref()) == Some(by))
        .map(|t| docket_proto::turn::SupersededRef {
            turn_id: t.id.clone(),
            action_id: t.action.as_ref().map(|a| a.id.clone()),
        })
        .collect()
}

/// How a finished turn ended, in the closed vocabulary. `stored` is the worker's own `answer_outcome`.
/// `None` while the turn is still running. A cancelled, failed or denied turn is never a success, and a
/// stored terminal-failure outcome overrides an `Answered` status.
pub fn outcome_of(status: Status, stored: Option<&str>) -> Option<AnswerOutcome> {
    let stored = stored.and_then(AnswerOutcome::parse);
    Some(match status {
        Status::Running => return None,
        Status::Cancelled | Status::Superseded => AnswerOutcome::Cancelled,
        Status::Denied => AnswerOutcome::AuthorizationFailure,
        Status::Failed | Status::Busy | Status::BudgetExhausted => {
            AnswerOutcome::InfrastructureFailure
        }
        Status::NeedsClarification => AnswerOutcome::ClarificationRequired,
        Status::Abstained => stored
            .filter(|o| !o.is_answered())
            .unwrap_or(AnswerOutcome::InsufficientEvidence),
        Status::Answered => match stored {
            Some(o) if !o.is_answered() => o,
            Some(o) => o,
            None => AnswerOutcome::Complete,
        },
    })
}

/// The outcome recorded with a finished turn: `outcome_of`, plus one rule. A figure the calculator did not compute is
/// never presented as a complete answer: a computation asked for of the documents (when the worker reported no outcome
/// of its own) or answered in the model's own words is at best `partial`.
pub fn final_outcome(turn: &Turn) -> Option<AnswerOutcome> {
    let o = outcome_of(turn.status, turn.outcome.as_deref())?;
    let asks = super::semantics::asks_to_compute(&turn.original);
    let uncomputed = match turn.grounding.as_str() {
        "documents" => turn.outcome.is_none(),
        "model" => turn.answer.chars().any(|c| c.is_ascii_digit()),
        _ => false,
    };
    Some(
        if o == AnswerOutcome::Complete && turn.status == Status::Answered && asks && uncomputed {
            AnswerOutcome::Partial
        } else {
            o
        },
    )
}

/// The turn status an outcome allows. A turn recorded as answered whose outcome says it was not (insufficient evidence,
/// unsupported, a clarification, a failure) takes the status that outcome names; `partial` and `complete` keep it. Every other
/// status already says the turn was not answered and is left alone. So the status is never more favourable than the outcome.
pub fn reconcile(status: Status, outcome: Option<&str>) -> Status {
    if status != Status::Answered {
        return status;
    }
    match outcome.and_then(AnswerOutcome::parse) {
        None
        | Some(AnswerOutcome::Complete | AnswerOutcome::Partial | AnswerOutcome::Unverified) => {
            status
        }
        Some(AnswerOutcome::InsufficientEvidence | AnswerOutcome::UnsupportedOperation) => {
            Status::Abstained
        }
        Some(AnswerOutcome::ClarificationRequired) => Status::NeedsClarification,
        Some(AnswerOutcome::AuthorizationFailure) => Status::Denied,
        Some(AnswerOutcome::Cancelled) => Status::Cancelled,
        Some(AnswerOutcome::InfrastructureFailure) => Status::Failed,
    }
}

/// After the turn: a dropped version of a document that this turn's own evidence now cites at another version was
/// replaced by it, not merely lost.
pub fn note_replacements(
    f: &mut FollowUp,
    held: &[super::store::Evidence],
    fresh: &[super::store::Evidence],
) {
    for d in f
        .dropped
        .iter_mut()
        .filter(|d| d.reason == DropReason::VersionNotInScope && !d.name.is_empty())
    {
        let identity = held
            .iter()
            .find(|e| e.version_id == d.version_id && !e.document_id.is_empty())
            .map(|e| e.document_id.as_str());
        if let Some(e) = fresh
            .iter()
            .find(|e| identity == Some(e.document_id.as_str()) && e.version_id != d.version_id)
        {
            d.reason = DropReason::SupersededByNewVersion;
            d.replaced_by = Some(e.version_id.clone());
        }
    }
}

/// A reference dropped because its document is outside the client's selection keeps its action and reason, and loses the
/// document's name and version: those identify a document the client was not given.
pub fn redact_out_of_scope(f: &mut FollowUp) {
    for d in f
        .dropped
        .iter_mut()
        .filter(|d| d.reason == DropReason::VersionNotInScope)
    {
        d.name.clear();
        d.version_id.clear();
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::kernel::store::{Action, Evidence};
    use serde_json::json;

    fn turn(id: &str, q: &str, doc: &str, ver: &str, derived: &[&str]) -> Turn {
        let action = Action {
            id: format!("a-{id}"),
            tool: "documents.ask".into(),
            version: 1,
            args: Default::default(),
            status: Status::Answered,
            task_id: None,
            values: vec![],
            evidence: if ver.is_empty() {
                vec![]
            } else {
                vec![Evidence {
                    chunk_id: format!("ch-{id}"),
                    version_id: ver.into(),
                    document_id: doc.into(),
                    name: doc.into(),
                }]
            },
            derived_from: derived.iter().map(|d| format!("a-{d}")).collect(),
            cancellation: None,
            entities: vec![],
            brief: String::new(),
        };
        serde_json::from_value(json!({
            "id": id, "request_id": format!("r-{id}"), "original": q, "normalized": q, "channel": "typed", "status": "answered",
            "proposal": null, "relation": "", "refers_to": [], "path": "model", "action": action, "answer": "x", "grounding": "documents"
        })).unwrap()
    }

    fn scope(pairs: &[(&str, &str)]) -> ScopeVersions {
        pairs
            .iter()
            .map(|(a, b)| (a.to_string(), b.to_string()))
            .collect()
    }

    #[test]
    fn same_basename_never_confers_scope_or_replacement_identity() {
        let mut hidden = turn("hidden", "secret question", "report.txt", "hidden-v", &[]);
        hidden.action.as_mut().unwrap().evidence[0].document_id = "doc-hidden".into();
        let mut allowed = turn("allowed", "public question", "report.txt", "allowed-v", &[]);
        allowed.action.as_mut().unwrap().evidence[0].document_id = "doc-allowed".into();
        let scope = BTreeMap::from([("doc-allowed".into(), "allowed-v".into())]);
        let prior = vec![hidden, allowed.clone()];
        let mut out = resolve_followup(&prior, &scope);
        assert_eq!(out.bound.len(), 1);
        assert_eq!(out.bound[0].version_id, "allowed-v");
        assert_eq!(out.dropped[0].reason, DropReason::VersionNotInScope);
        let held: Vec<_> = prior
            .iter()
            .filter_map(|t| t.action.as_ref())
            .flat_map(|a| a.evidence.clone())
            .collect();
        note_replacements(&mut out, &held, &allowed.action.unwrap().evidence);
        assert_eq!(out.dropped[0].reason, DropReason::VersionNotInScope);
        redact_out_of_scope(&mut out);
        assert!(out.dropped[0].version_id.is_empty() && out.dropped[0].name.is_empty());
    }

    #[test]
    fn revenue_follow_up_sequence_with_version_rebinding() {
        let mut turns = vec![turn("1", "What was revenue in March?", "Report", "v1", &[])];
        // "And April?" and "What is the difference?" lean on the March answer: all in scope at v1.
        let f = resolve_followup(&turns, &scope(&[("Report", "v1")]));
        assert_eq!((f.bound.len(), f.dropped.len()), (1, 0));
        turns.push(turn("2", "And April?", "Report", "v1", &[]));
        turns.push(turn(
            "3",
            "What is the difference?",
            "Report",
            "v1",
            &["1", "2"],
        ));
        let f = resolve_followup(&turns, &scope(&[("Report", "v1")]));
        assert_eq!(
            f.bound
                .iter()
                .map(|b| b.action_id.as_str())
                .collect::<Vec<_>>(),
            ["a-1", "a-2", "a-3"]
        );

        // "Use the revised report instead": v2 replaces v1. Nothing from v1 is carried; each drop is recorded.
        let f = resolve_followup(&turns, &scope(&[("Report", "v2")]));
        assert!(f.bound.is_empty());
        assert_eq!(f.dropped.len(), 3);
        assert!(f
            .dropped
            .iter()
            .take(2)
            .all(|d| d.reason == DropReason::SupersededByNewVersion
                && d.replaced_by.as_deref() == Some("v2")));
        // The difference was computed from the dropped figures, and its own evidence is stale too.
        assert_eq!(f.dropped[2].action_id, "a-3");

        // Answered against v2, then "Compare it with last year": only the v2 answer is usable; last year's document
        // is in scope but nothing earlier cites it.
        turns.push(turn(
            "4",
            "Use the revised report instead",
            "Report",
            "v2",
            &[],
        ));
        let f = resolve_followup(&turns, &scope(&[("Report", "v2"), ("Report 2025", "w1")]));
        assert_eq!(
            f.bound
                .iter()
                .map(|b| b.action_id.as_str())
                .collect::<Vec<_>>(),
            ["a-4"]
        );
        assert_eq!(f.dropped.len(), 3);
    }

    #[test]
    fn derived_answer_is_dropped_even_when_its_own_version_is_in_scope() {
        let turns = vec![
            turn("1", "q1", "A", "a1", &[]),
            turn("2", "diff", "B", "b1", &["1"]),
        ];
        let f = resolve_followup(&turns, &scope(&[("B", "b1")]));
        assert!(f.bound.is_empty());
        assert_eq!(f.dropped[1].reason, DropReason::DerivedFromDropped);
    }

    #[test]
    fn unauthorised_revoked_unpublished_and_running_turns_are_never_bound() {
        let mut t1 = turn("1", "q", "A", "a1", &[]);
        t1.unpublished = true;
        let mut t2 = turn("2", "q", "A", "a1", &[]);
        t2.revoked = true;
        let mut t3 = turn("3", "q", "A", "a1", &[]);
        t3.status = Status::Running;
        let f = resolve_followup(&[t1, t2, t3], &scope(&[("A", "a1")]));
        assert!(f.bound.is_empty() && f.dropped.is_empty());
        // A version outside the authorised scope with no replacement is not superseded, just out of scope.
        let f = resolve_followup(
            &[turn("4", "q", "Secret", "s1", &[])],
            &scope(&[("A", "a1")]),
        );
        assert_eq!(f.dropped[0].reason, DropReason::VersionNotInScope);
        assert!(f.dropped[0].replaced_by.is_none());
    }

    #[test]
    fn a_status_is_never_more_favourable_than_the_outcome() {
        use Status::*;
        let all = [
            Running,
            Answered,
            Abstained,
            NeedsClarification,
            Denied,
            Failed,
            Cancelled,
            Superseded,
            Busy,
            BudgetExhausted,
        ];
        let outcomes = [
            "complete",
            "partial",
            "clarification_required",
            "insufficient_evidence",
            "unsupported_operation",
            "authorization_failure",
            "cancelled",
            "infrastructure_failure",
        ];
        for s in all {
            for o in outcomes {
                let st = reconcile(s, Some(o));
                // Only complete or partial may sit on an answered status.
                if st == Answered {
                    assert!(matches!(o, "complete" | "partial"), "{s:?} {o}");
                }
                // The recorded outcome of the reconciled status is the outcome itself, or one the status already forces.
                if let Some(rec) = outcome_of(st, Some(o)) {
                    assert!(
                        !(st != Answered && rec.is_answered()),
                        "{s:?} {o} -> {st:?} {rec:?}"
                    );
                }
                // Reconciling twice changes nothing.
                assert_eq!(reconcile(st, Some(o)), st);
            }
        }
        assert_eq!(
            reconcile(Answered, Some("insufficient_evidence")),
            Abstained
        );
        assert_eq!(reconcile(Answered, Some("partial")), Answered);
        assert_eq!(reconcile(Answered, None), Answered);
    }

    #[test]
    fn outcomes_are_closed_and_failures_are_never_success() {
        use Status::*;
        assert_eq!(outcome_of(Running, None), None);
        assert_eq!(outcome_of(Answered, None), Some(AnswerOutcome::Complete));
        assert_eq!(
            outcome_of(Answered, Some("partial")),
            Some(AnswerOutcome::Partial)
        );
        assert_eq!(
            outcome_of(Answered, Some("cancelled")),
            Some(AnswerOutcome::Cancelled)
        );
        assert_eq!(
            outcome_of(Abstained, None),
            Some(AnswerOutcome::InsufficientEvidence)
        );
        assert_eq!(
            outcome_of(Abstained, Some("unsupported_operation")),
            Some(AnswerOutcome::UnsupportedOperation)
        );
        assert_eq!(
            outcome_of(Abstained, Some("complete")),
            Some(AnswerOutcome::InsufficientEvidence)
        );
        assert_eq!(
            outcome_of(Cancelled, Some("complete")),
            Some(AnswerOutcome::Cancelled)
        );
        assert_eq!(outcome_of(Superseded, None), Some(AnswerOutcome::Cancelled));
        assert_eq!(
            outcome_of(Denied, None),
            Some(AnswerOutcome::AuthorizationFailure)
        );
        assert_eq!(
            outcome_of(Failed, None),
            Some(AnswerOutcome::InfrastructureFailure)
        );
        assert_eq!(
            outcome_of(BudgetExhausted, None),
            Some(AnswerOutcome::InfrastructureFailure)
        );
        assert_eq!(
            outcome_of(NeedsClarification, None),
            Some(AnswerOutcome::ClarificationRequired)
        );
    }
}
