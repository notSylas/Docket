//! Step executor: revalidate immediately before each input, verify the post-condition, stop on any mismatch.
//! Never retries, never continues after a failure, never reports Completed for a cancelled batch.
use crate::contract::*;
use crate::validate::{check_target, validate, Context, Verdict};
use serde::{Deserialize, Serialize};
use std::collections::BTreeSet;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct BackendError(pub String);

pub trait Backend {
    fn observe(&mut self) -> Result<Snapshot, BackendError>;
    fn perform(&mut self, action: &Action) -> Result<(), BackendError>;
    /// Wait; a mock advances virtual time.
    fn sleep_ms(&mut self, ms: u64);
    fn now_ms(&self) -> u64;
}

#[derive(Debug, Clone, Default)]
pub struct CancelToken(Arc<AtomicBool>);
impl CancelToken {
    pub fn new() -> Self {
        Self::default()
    }
    pub fn cancel(&self) {
        self.0.store(true, Ordering::SeqCst);
    }
    pub fn is_cancelled(&self) -> bool {
        self.0.load(Ordering::SeqCst)
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(tag = "outcome", rename_all = "snake_case")]
pub enum Outcome {
    Completed,
    /// Whole-batch validation failed; nothing ran and no snapshot beyond the initial one was needed.
    Refused {
        problems: Vec<Problem>,
    },
    /// A target failed revalidation just before input. `completed` steps had fully run and verified.
    StoppedAfterStep {
        completed: usize,
        reasons: Vec<Refusal>,
    },
    VerificationFailed {
        step: usize,
        expected: Expectation,
    },
    BackendFailed {
        step: usize,
        message: String,
    },
    Cancelled {
        completed: usize,
    },
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct StepLog {
    pub step: usize,
    pub kind: ActionKind,
    pub revalidated: bool,
    pub performed: bool,
    pub verified: bool,
    pub note: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Report {
    pub batch_id: String,
    pub verdict: Verdict,
    pub outcome: Outcome,
    pub log: Vec<StepLog>,
}

fn expectation_met(exp: &Expectation, before: &Snapshot, now: &Snapshot) -> bool {
    let flat = now.flat();
    let find = |id: &str| {
        flat.iter()
            .filter(|(n, _)| n.id == id)
            .map(|(n, _)| *n)
            .collect::<Vec<_>>()
    };
    match exp {
        Expectation::None => true,
        Expectation::TextEquals { node_id, text } => {
            matches!(find(node_id).as_slice(), [n] if n.value.as_deref() == Some(text.as_str()))
        }
        Expectation::Focused { node_id } => matches!(find(node_id).as_slice(), [n] if n.focused),
        Expectation::Checked { node_id, value } => {
            matches!(find(node_id).as_slice(), [n] if n.checked == *value)
        }
        Expectation::Selected { node_id } => matches!(find(node_id).as_slice(), [n] if n.selected),
        Expectation::Absent { node_id } => find(node_id).is_empty(),
        Expectation::Present {
            node_id,
            role,
            name,
        } => {
            matches!(find(node_id).as_slice(), [n] if n.role == *role && n.name == *name && n.visible)
        }
        Expectation::WindowChanged { window_id } => {
            let ids = |s: &Snapshot| {
                s.roots
                    .iter()
                    .map(|r| r.window_id.clone())
                    .collect::<BTreeSet<_>>()
            };
            let window = |s: &Snapshot| s.roots.iter().find(|r| &r.window_id == window_id).cloned();
            ids(before) != ids(now) || window(before) != window(now)
        }
        Expectation::WindowAppeared { role, name } => {
            let old: BTreeSet<&str> = before.roots.iter().map(|r| r.window_id.as_str()).collect();
            now.roots.iter().any(|r| {
                r.role == *role
                    && r.name == *name
                    && r.visible
                    && !old.contains(r.window_id.as_str())
            })
        }
    }
}

pub fn execute(
    backend: &mut dyn Backend,
    policy: &Policy,
    batch: &ActionBatch,
    initial: &Snapshot,
    consumed: &mut BTreeSet<String>,
    cancel: &CancelToken,
) -> Report {
    let verdict = validate(
        batch,
        initial,
        policy,
        &Context {
            now_ms: backend.now_ms(),
            consumed_tokens: consumed,
        },
    );
    let mut log = Vec::new();
    let report = |verdict: Verdict, outcome: Outcome, log: Vec<StepLog>| Report {
        batch_id: batch.batch_id.clone(),
        verdict,
        outcome,
        log,
    };
    if !verdict.ok {
        return report(
            verdict.clone(),
            Outcome::Refused {
                problems: verdict.problems.clone(),
            },
            log,
        );
    }
    if cancel.is_cancelled() {
        return report(verdict, Outcome::Cancelled { completed: 0 }, log);
    }
    // Tokens are single use: consumed as the batch starts, whatever happens next.
    for t in &batch.approvals {
        consumed.insert(t.token_id.clone());
    }
    let digest = batch.digest();
    for (i, step) in batch.steps.iter().enumerate() {
        let kind = step.action.kind();
        let mut entry = StepLog {
            step: i,
            kind,
            revalidated: false,
            performed: false,
            verified: false,
            note: String::new(),
        };
        if cancel.is_cancelled() {
            return report(verdict, Outcome::Cancelled { completed: i }, log);
        }
        let before = match backend.observe() {
            Ok(s) => s,
            Err(e) => {
                entry.note = format!("observe failed: {}", e.0);
                log.push(entry);
                return report(
                    verdict,
                    Outcome::BackendFailed {
                        step: i,
                        message: e.0,
                    },
                    log,
                );
            }
        };
        // Approval must still be live at the moment of input.
        if policy.requires_approval.contains(&kind) {
            let live = batch.approvals.iter().any(|t| {
                t.kind == kind && t.bound_batch == digest && backend.now_ms() <= t.expires_ms
            });
            if !live {
                entry.note = "approval expired before input".into();
                log.push(entry);
                return report(
                    verdict,
                    Outcome::StoppedAfterStep {
                        completed: i,
                        reasons: vec![Refusal::ApprovalExpired { kind }],
                    },
                    log,
                );
            }
        }
        if !before.hash_is_valid() {
            entry.note = "observed snapshot failed integrity".into();
            log.push(entry);
            return report(
                verdict,
                Outcome::StoppedAfterStep {
                    completed: i,
                    reasons: vec![Refusal::SnapshotIntegrity],
                },
                log,
            );
        }
        if let Some(binding) = verdict.bindings[i].as_ref() {
            let (reasons, _) = check_target(&before, &step.action, policy, Some(binding));
            if !reasons.is_empty() {
                entry.note = "target failed revalidation; no input sent".into();
                log.push(entry);
                return report(
                    verdict,
                    Outcome::StoppedAfterStep {
                        completed: i,
                        reasons,
                    },
                    log,
                );
            }
        }
        entry.revalidated = true;
        if cancel.is_cancelled() {
            log.push(entry);
            return report(verdict, Outcome::Cancelled { completed: i }, log);
        }
        if let Err(e) = backend.perform(&step.action) {
            entry.note = format!("perform failed: {}", e.0);
            log.push(entry);
            return report(
                verdict,
                Outcome::BackendFailed {
                    step: i,
                    message: e.0,
                },
                log,
            );
        }
        entry.performed = true;
        // Bounded wait for the declared post-condition.
        let mut waited = 0u64;
        let mut verified = step.expect == Expectation::None;
        loop {
            if !verified {
                match backend.observe() {
                    Ok(now) => {
                        verified =
                            now.hash_is_valid() && expectation_met(&step.expect, &before, &now)
                    }
                    Err(e) => {
                        entry.note = format!("observe failed: {}", e.0);
                        log.push(entry);
                        return report(
                            verdict,
                            Outcome::BackendFailed {
                                step: i,
                                message: e.0,
                            },
                            log,
                        );
                    }
                }
            }
            if verified || waited >= policy.verify_timeout_ms {
                break;
            }
            let d = policy
                .verify_poll_ms
                .max(1)
                .min(policy.verify_timeout_ms - waited);
            backend.sleep_ms(d);
            waited += d;
        }
        if !verified {
            entry.note = "post-condition not met within the bound".into();
            log.push(entry);
            return report(
                verdict,
                Outcome::VerificationFailed {
                    step: i,
                    expected: step.expect.clone(),
                },
                log,
            );
        }
        entry.verified = true;
        log.push(entry);
    }
    if cancel.is_cancelled() {
        return report(
            verdict,
            Outcome::Cancelled {
                completed: batch.steps.len(),
            },
            log,
        );
    }
    report(verdict, Outcome::Completed, log)
}
