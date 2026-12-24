//! Whole-batch validation before any step runs, and the per-target check reused for revalidation before each input.
use crate::contract::*;
use serde::{Deserialize, Serialize};
use std::collections::BTreeSet;

pub struct Context<'a> {
    pub now_ms: u64,
    pub consumed_tokens: &'a BTreeSet<String>,
}

/// What a step was bound to at validation time; revalidation requires the same app and window.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Binding {
    pub node_id: String,
    pub app_id: String,
    pub window_id: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Verdict {
    pub ok: bool,
    pub problems: Vec<Problem>,
    pub bindings: Vec<Option<Binding>>,
}

fn contains_ci(hay: &str, needle: &str) -> bool {
    !needle.is_empty() && hay.to_lowercase().contains(&needle.to_lowercase())
}

/// Largest scroll a single step may ask for.
pub const MAX_SCROLL_LINES: u32 = 12;

fn has_control(s: &str) -> bool {
    s.chars().any(char::is_control)
}

/// The fields each gesture may carry, besides `kind` and the optional `expect`. A field that belongs to another gesture
/// is refused rather than ignored: a step is one gesture, never a gesture with something extra riding along.
fn fields_of(kind: &str) -> Option<&'static [&'static str]> {
    Some(match kind {
        "click" | "double_click" | "focus" | "select_item" => &["target"],
        "type_text" => &["target", "text"],
        "key" => &["target", "key"],
        "scroll" => &["target", "dy"],
        "wait" => &["ms"],
        _ => return None,
    })
}

/// Parse one step from untrusted JSON (a client, never a model's free text) with the input-hygiene rules of a
/// well-formed gesture. Everything the typed contract would silently drop is refused here.
pub fn parse_step(v: &serde_json::Value) -> Result<Step, Refusal> {
    let bad = |why: &str| Refusal::MalformedStep { why: why.into() };
    let action = v
        .get("action")
        .and_then(|a| a.as_object())
        .ok_or_else(|| bad("a step needs an action object"))?;
    if let Some(extra) = v.as_object().and_then(|o| {
        o.keys()
            .find(|k| !matches!(k.as_str(), "action" | "expect"))
    }) {
        return Err(bad(&format!("unknown step field {extra}")));
    }
    let kind = action
        .get("kind")
        .and_then(|k| k.as_str())
        .ok_or_else(|| bad("an action needs a kind"))?;
    let allowed = fields_of(kind).ok_or_else(|| bad("unknown gesture"))?;
    if let Some(extra) = action
        .keys()
        .find(|k| *k != "kind" && !allowed.contains(&k.as_str()))
    {
        return Err(bad(&format!("field {extra} does not belong to {kind}")));
    }
    if let Some(missing) = allowed.iter().find(|f| !action.contains_key(**f)) {
        return Err(bad(&format!("{kind} needs {missing}")));
    }
    let step: Step = serde_json::from_value(v.clone()).map_err(|e| bad(&e.to_string()))?;
    if let Some(t) = step.action.target() {
        if has_control(&t.name) || has_control(&t.node_id) {
            return Err(Refusal::ControlCharacter);
        }
    }
    Ok(step)
}

pub fn is_secret(node: &UiNode, policy: &Policy) -> bool {
    node.secret
        || node.role == Role::PasswordField
        || policy
            .secret_name_markers
            .iter()
            .any(|m| contains_ci(&node.name, m))
}

/// Check one target against a snapshot. `bound` is Some during revalidation (then the snapshot hash is not compared,
/// because earlier steps legitimately change the UI, and the node must still sit in the same app and window).
/// Returns every problem found for the target, plus the binding when the node was uniquely found.
pub fn check_target(
    snap: &Snapshot,
    action: &Action,
    policy: &Policy,
    bound: Option<&Binding>,
) -> (Vec<Refusal>, Option<Binding>) {
    let mut out = Vec::new();
    let Some(target) = action.target() else {
        return (out, None);
    };
    if bound.is_none() && target.snapshot_hash != snap.hash {
        out.push(Refusal::TargetHashMismatch);
    }
    let flat = snap.flat();
    let found: Vec<_> = flat
        .iter()
        .filter(|(n, _)| n.id == target.node_id)
        .collect();
    if found.is_empty() {
        out.push(Refusal::TargetMissing);
        return (out, None);
    }
    if found.len() > 1 {
        out.push(Refusal::Ambiguous {
            matches: found.len(),
        });
        return (out, None);
    }
    let (node, root) = *found[0];
    let binding = Binding {
        node_id: node.id.clone(),
        app_id: node.app_id.clone(),
        window_id: node.window_id.clone(),
    };
    if node.role == Role::Unknown || target.role == Role::Unknown {
        out.push(Refusal::UnknownRole);
    } else if node.role != target.role || node.name != target.name {
        out.push(Refusal::IdentityMismatch {
            found_role: node.role,
            found_name: node.name.clone(),
        });
    }
    // Same role and name elsewhere in the same window: ambiguous, whatever the id says.
    let twins = flat
        .iter()
        .filter(|(n, r)| {
            n.role == node.role && n.name == node.name && r.window_id == root.window_id && n.visible
        })
        .count();
    if twins > 1 {
        out.push(Refusal::Ambiguous { matches: twins });
    }
    if !node.visible {
        out.push(Refusal::NotVisible);
    }
    if !node.enabled {
        out.push(Refusal::Disabled);
    }
    if node.app_id != root.app_id || node.window_id != root.window_id {
        out.push(Refusal::TreeInconsistent);
    }
    if !policy.allowed_apps.contains(&node.app_id) {
        out.push(Refusal::AppNotAllowed {
            app_id: node.app_id.clone(),
        });
    }
    if !policy.allowed_roles.contains(&node.role) {
        out.push(Refusal::RoleNotAllowed { role: node.role });
    }
    if let Some(b) = bound {
        if b.app_id != node.app_id {
            out.push(Refusal::AppChanged {
                was: b.app_id.clone(),
                now: node.app_id.clone(),
            });
        }
        if b.window_id != node.window_id {
            out.push(Refusal::WindowChanged {
                was: b.window_id.clone(),
                now: node.window_id.clone(),
            });
        }
    }
    // Occlusion: a modal dialog of the same app that does not contain the target, or any visible dialog covering it.
    for (d, droot) in &flat {
        if d.role == Role::Dialog
            && d.visible
            && std::ptr::eq(*d, *droot)
            && d.window_id != root.window_id
        {
            let same_app = d.app_id == root.app_id;
            if (d.modal && same_app) || d.bounds.contains_center_of(&node.bounds) {
                out.push(Refusal::Occluded {
                    by_window: d.window_id.clone(),
                });
            }
        }
    }
    match action {
        Action::TypeText { text, .. } => {
            if has_control(text) {
                out.push(Refusal::ControlCharacter);
            }
            if is_secret(node, policy) {
                out.push(Refusal::SecretField);
            }
            if node.role != Role::TextField {
                out.push(Refusal::NotTextInput);
            }
            if policy
                .denied_text_patterns
                .iter()
                .any(|p| contains_ci(text, p))
            {
                out.push(Refusal::DeniedText);
            }
            if text.chars().count() > policy.max_text_len {
                out.push(Refusal::TextTooLong);
            }
        }
        Action::Key { key, .. } => {
            if has_control(key) {
                out.push(Refusal::ControlCharacter);
            }
            if is_secret(node, policy) {
                out.push(Refusal::SecretField);
            }
            if !policy.allowed_keys.contains(key) {
                out.push(Refusal::KeyNotAllowed);
            }
        }
        Action::Scroll { dy, .. } if dy.unsigned_abs() > MAX_SCROLL_LINES => {
            out.push(Refusal::MalformedStep {
                why: format!("scroll beyond {MAX_SCROLL_LINES} lines"),
            })
        }
        _ => {}
    }
    // Keystrokes go to the focused widget, so the target must already have focus (only checkable at execution time).
    if bound.is_some()
        && matches!(action, Action::TypeText { .. } | Action::Key { .. })
        && !node.focused
    {
        out.push(Refusal::NotFocused);
    }
    (out, Some(binding))
}

pub fn validate(batch: &ActionBatch, snap: &Snapshot, policy: &Policy, ctx: &Context) -> Verdict {
    let mut problems: Vec<Problem> = Vec::new();
    let mut add = |step: Option<usize>, refusal: Refusal| problems.push(Problem { step, refusal });
    if batch.version != CONTRACT_VERSION {
        add(None, Refusal::UnsupportedVersion);
    }
    if batch.steps.is_empty() {
        add(None, Refusal::EmptyBatch);
    }
    if batch.steps.len() > policy.max_batch {
        add(
            None,
            Refusal::BatchTooLarge {
                max: policy.max_batch,
                len: batch.steps.len(),
            },
        );
    }
    if !snap.hash_is_valid() {
        add(None, Refusal::SnapshotIntegrity);
    }
    if batch.snapshot_hash != snap.hash {
        add(None, Refusal::StaleSnapshot);
    }
    let mut bindings = Vec::new();
    let mut apps: BTreeSet<String> = BTreeSet::new();
    for (i, step) in batch.steps.iter().enumerate() {
        let kind = step.action.kind();
        if !policy.allowed_kinds.contains(&kind) {
            add(Some(i), Refusal::KindNotAllowed { kind });
        }
        if policy.require_expectations
            && kind != ActionKind::Wait
            && step.expect == Expectation::None
        {
            add(Some(i), Refusal::ExpectationMissing);
        }
        if let Action::Wait { ms } = &step.action {
            if *ms > policy.max_wait_ms {
                add(Some(i), Refusal::WaitTooLong);
            }
            bindings.push(None);
            continue;
        }
        let (refs, binding) = check_target(snap, &step.action, policy, None);
        for r in refs {
            add(Some(i), r);
        }
        if let Some(b) = &binding {
            apps.insert(b.app_id.clone());
        }
        bindings.push(binding);
    }
    if apps.len() > 1 && !policy.allow_cross_app_batch {
        add(None, Refusal::CrossAppBatch);
    }
    // Approvals: one valid, unexpired, unused token bound to this exact batch for each gated kind present.
    let digest = batch.digest();
    let gated: BTreeSet<ActionKind> = batch
        .steps
        .iter()
        .map(|s| s.action.kind())
        .filter(|k| policy.requires_approval.contains(k))
        .collect();
    for kind in gated {
        let mine: Vec<_> = batch.approvals.iter().filter(|t| t.kind == kind).collect();
        if mine.is_empty() {
            if batch.approvals.is_empty() {
                add(None, Refusal::ApprovalMissing { kind });
            } else {
                add(None, Refusal::ApprovalWrongKind { needed: kind });
            }
            continue;
        }
        let good = mine.iter().any(|t| {
            t.bound_batch == digest
                && ctx.now_ms <= t.expires_ms
                && !ctx.consumed_tokens.contains(&t.token_id)
        });
        if !good {
            let t = mine[0];
            if t.bound_batch != digest {
                add(None, Refusal::ApprovalWrongBatch { kind });
            } else if ctx.consumed_tokens.contains(&t.token_id) {
                add(None, Refusal::ApprovalUsed { kind });
            } else {
                add(None, Refusal::ApprovalExpired { kind });
            }
        }
    }
    Verdict {
        ok: problems.is_empty(),
        problems,
        bindings,
    }
}
