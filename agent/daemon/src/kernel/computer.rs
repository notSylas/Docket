//! Computer control as one permissioned tool, `computer.act`. Off unless `DOCKET_KERNEL_COMPUTER` names a backend, and the
//! providers are the simulated application (`fixture`) and explicitly configured real Linux AT-SPI.
//! Every input still requires a native approval bound to the exact steps and selected window, followed by
//! per-step validation, post-condition checks, revocation and cancellation.
//!
//! Observation, selection and emergency revocation are local-owner-global. Keyed sessions identify conversation
//! callers; they do not isolate mutually hostile programs running as the same OS owner (see sessions.rs).
//! Delegated clients must not treat these routes as a per-session desktop capability.

use super::actions::Record;
use super::execute::{Actions, Done};
use super::store::now_ms;
use axum::extract::{RawQuery, State};
use axum::http::{HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::Json;
use docket_computer_control::mock::{form_backend, InputRecord, MockBackend};
use docket_computer_control::validate::{parse_step, validate, Context};
use docket_computer_control::{
    execute, ActionBatch, ActionKind, ApprovalToken, Backend, BackendError,
    CancelToken as StepCancel, Outcome, Policy, Role, Snapshot, Step, UiNode,
};
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::sync::{Arc, Mutex, PoisonError};

pub const TOOL: &str = "computer.act";
const MAX_STEPS: usize = 8;
const MAX_TEXT: usize = 200;
const KEYS: [&str; 11] = [
    "enter",
    "tab",
    "escape",
    "up",
    "down",
    "left",
    "right",
    "home",
    "end",
    "page_up",
    "page_down",
];

/// Where the windows come from and whether inputs are simulated. Unknown providers default to real.
pub trait Provider: Send + Sync {
    fn name(&self) -> String;
    fn simulated(&self) -> bool {
        false
    }
    fn open(&self) -> Result<Box<dyn Backend + Send>, String>;
    /// The person revoked the selected window: a real backend stops delivering anything until the next selection.
    fn revoke(&self) {}
    fn grant(&self) {}
}

/// Real Linux backend (AT-SPI on a disposable display and bus). Only built from `DOCKET_KERNEL_COMPUTER=linux-atspi`.
pub struct LinuxProvider {
    cfg: docket_computer_control::linux_atspi::LinuxConfig,
    rev: docket_computer_control::linux_atspi::Revocation,
}

impl Provider for LinuxProvider {
    fn name(&self) -> String {
        format!(
            "linux-atspi (display {}, disposable session bus)",
            self.cfg.display
        )
    }
    fn open(&self) -> Result<Box<dyn Backend + Send>, String> {
        Ok(Box::new(
            docket_computer_control::linux_atspi::LinuxAtspi::new(
                self.cfg.clone(),
                self.rev.clone(),
            ),
        ))
    }
    fn revoke(&self) {
        self.rev.revoke()
    }
    fn grant(&self) {
        self.rev.grant()
    }
}

/// A simulated desktop shared by every session of the kernel, so that a test can look at what actually received input.
#[derive(Clone)]
pub struct Fixture(pub Arc<Mutex<MockBackend>>);

impl Fixture {
    pub fn new() -> Self {
        Fixture(Arc::new(Mutex::new(form_backend())))
    }
    /// What each simulated widget actually received, in order.
    pub fn inputs(&self) -> Vec<InputRecord> {
        self.0
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .input_log
            .clone()
    }
    pub fn node(&self, id: &str) -> Option<UiNode> {
        self.0
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .node(id)
    }
    pub fn with<R>(&self, f: impl FnOnce(&mut MockBackend) -> R) -> R {
        f(&mut self.0.lock().unwrap_or_else(PoisonError::into_inner))
    }
}

impl Default for Fixture {
    fn default() -> Self {
        Self::new()
    }
}

struct Shared(Arc<Mutex<MockBackend>>);

impl Backend for Shared {
    fn observe(&mut self) -> Result<Snapshot, BackendError> {
        self.0
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .observe()
    }
    fn perform(&mut self, a: &docket_computer_control::Action) -> Result<(), BackendError> {
        self.0
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .perform(a)
    }
    fn sleep_ms(&mut self, ms: u64) {
        self.0
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .sleep_ms(ms)
    }
    fn now_ms(&self) -> u64 {
        self.0
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .now_ms()
    }
}

impl Provider for Fixture {
    fn simulated(&self) -> bool {
        true
    }
    fn name(&self) -> String {
        "fixture (simulated application; no real display)".into()
    }
    fn open(&self) -> Result<Box<dyn Backend + Send>, String> {
        Ok(Box::new(Shared(self.0.clone())))
    }
}

#[derive(Clone)]
pub struct ComputerConfig {
    pub provider: Arc<dyn Provider>,
}

impl std::fmt::Debug for ComputerConfig {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "ComputerConfig({})", self.provider.name())
    }
}

impl ComputerConfig {
    /// Explicit fixture or disposable Linux backend. Unknown values are refused rather than silently disabled.
    pub fn from_env() -> Result<Option<Self>, String> {
        match std::env::var("DOCKET_KERNEL_COMPUTER").ok().map(|v| v.trim().to_string()).filter(|v| !v.is_empty() && v != "off") {
            None => Ok(None),
            Some(v) if v == "fixture" => Ok(Some(ComputerConfig { provider: Arc::new(Fixture::new()) })),
            Some(v) if v == "linux-atspi" => {
                let cfg = docket_computer_control::linux_atspi::LinuxConfig::from_env()?;
                Ok(Some(ComputerConfig { provider: Arc::new(LinuxProvider { cfg, rev: Default::default() }) }))
            }
            Some(v) => Err(format!("DOCKET_KERNEL_COMPUTER={v}: unknown backend; `fixture` (simulated) and `linux-atspi` (disposable display only) exist")),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Selection {
    pub app_id: String,
    pub window_id: String,
    pub title: String,
}

pub struct Computer {
    provider: Arc<dyn Provider>,
    selection: Mutex<Option<Selection>>,
    /// Step-level approval tokens already used in this run of the service.
    consumed: Mutex<BTreeSet<String>>,
}

/// Roles a step may target. A menu or a window is not an input target.
fn roles() -> BTreeSet<Role> {
    [
        Role::Button,
        Role::TextField,
        Role::Checkbox,
        Role::List,
        Role::ListItem,
        Role::MenuItem,
    ]
    .into()
}

fn kinds() -> BTreeSet<ActionKind> {
    [
        ActionKind::Click,
        ActionKind::TypeText,
        ActionKind::Key,
        ActionKind::Scroll,
        ActionKind::Focus,
        ActionKind::SelectItem,
        ActionKind::Wait,
    ]
    .into()
}

impl Computer {
    pub fn new(cfg: ComputerConfig) -> Self {
        Computer {
            provider: cfg.provider,
            selection: Mutex::new(None),
            consumed: Mutex::new(BTreeSet::new()),
        }
    }

    /// Whether inputs go to a stand-in application.
    pub fn simulated(&self) -> bool {
        self.provider.simulated()
    }

    pub fn selection(&self) -> Option<Selection> {
        self.selection
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .clone()
    }

    /// Permission for one operation: exactly the selected window, nothing else.
    pub fn allows(&self, account: &str, resource: &str) -> bool {
        self.selection()
            .is_some_and(|s| s.app_id == account && s.window_id == resource)
    }

    /// Fail closed: the policy names the one selected app, bounded text and an allow-listed key set. Approval is required
    /// for every gesture that sends input; `gated` is false only for the proposal-time judgement.
    fn policy(&self, app: &str, gated: bool) -> Policy {
        let k = kinds();
        Policy {
            allowed_apps: [app.to_string()].into(),
            allowed_roles: roles(),
            allowed_kinds: k.clone(),
            allowed_keys: KEYS.iter().map(|s| s.to_string()).collect(),
            denied_text_patterns: vec![],
            max_batch: MAX_STEPS,
            max_text_len: MAX_TEXT,
            max_wait_ms: 2000,
            requires_approval: if gated {
                k.into_iter().filter(|k| *k != ActionKind::Wait).collect()
            } else {
                BTreeSet::new()
            },
            require_expectations: true,
            allow_cross_app_batch: false,
            verify_timeout_ms: 1500,
            verify_poll_ms: 100,
            ..Policy::default()
        }
    }

    fn observe(&self) -> Result<(Box<dyn Backend + Send>, Snapshot), String> {
        let mut b = self.provider.open()?;
        let s = b.observe().map_err(|e| e.0)?;
        Ok((b, s))
    }

    /// Every top-level window, by name only: what the person chooses from.
    pub fn windows(&self) -> Result<Vec<Value>, String> {
        let (_, snap) = self.observe()?;
        Ok(snap
            .roots
            .iter()
            .filter(|r| r.role == Role::Window && r.visible)
            .map(|r| json!({"app_id": r.app_id, "window_id": r.window_id, "title": r.name}))
            .collect())
    }

    pub fn select(&self, app_id: &str, window_id: &str) -> Result<Selection, String> {
        let (_, snap) = self.observe()?;
        let root = snap
            .roots
            .iter()
            .find(|r| {
                r.role == Role::Window
                    && r.visible
                    && r.app_id == app_id
                    && r.window_id == window_id
            })
            .ok_or("there is no such window")?;
        let s = Selection {
            app_id: app_id.into(),
            window_id: window_id.into(),
            title: root.name.clone(),
        };
        *self
            .selection
            .lock()
            .unwrap_or_else(PoisonError::into_inner) = Some(s.clone());
        self.provider.grant();
        Ok(s)
    }

    pub fn deselect(&self) -> bool {
        self.provider.revoke();
        self.selection
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .take()
            .is_some()
    }

    /// The selected window as observed now, for code that names a control in it.
    pub(super) fn window_tree(&self) -> Result<UiNode, String> {
        let sel = self.selection().ok_or("no window is selected")?;
        let (_, snap) = self.observe()?;
        snap.roots
            .into_iter()
            .find(|r| r.app_id == sel.app_id && r.window_id == sel.window_id)
            .ok_or_else(|| "the selected window is gone".into())
    }

    /// The selected window's own tree. Values of secret fields are never included.
    pub fn view(&self) -> Result<Value, String> {
        let sel = self.selection().ok_or("no window is selected")?;
        let (_, snap) = self.observe()?;
        fn shown(n: &UiNode) -> Value {
            let hidden = n.secret || n.role == Role::PasswordField;
            json!({"id": n.id, "role": n.role, "name": n.name, "value": if hidden { Value::Null } else { json!(n.value) }, "focused": n.focused, "enabled": n.enabled,
                   "visible": n.visible, "checked": n.checked, "selected": n.selected, "children": n.children.iter().map(shown).collect::<Vec<_>>()})
        }
        let root = snap
            .roots
            .iter()
            .find(|r| r.app_id == sel.app_id && r.window_id == sel.window_id)
            .ok_or("the selected window is gone")?;
        Ok(
            json!({"app_id": sel.app_id, "window_id": sel.window_id, "title": sel.title, "snapshot": snap.hash, "tree": shown(root)}),
        )
    }

    /// Turn a client's steps (`node` plus the gesture's own fields) into the executable steps, bound to what is on screen now,
    /// and judge the whole batch. Returns the arguments of the proposal.
    pub fn prepare(
        &self,
        steps: &Value,
    ) -> Result<(BTreeMap<String, String>, Selection, String), String> {
        let sel = self
            .selection()
            .ok_or("No window is selected. Choose the one window I may operate first.")?;
        let list = steps
            .as_array()
            .filter(|a| !a.is_empty())
            .ok_or("steps must be a non-empty list")?;
        if list.len() > MAX_STEPS {
            return Err(format!("at most {MAX_STEPS} steps in one batch"));
        }
        let (_, snap) = self.observe()?;
        let flat = snap.flat();
        let mut parsed: Vec<Step> = vec![];
        for (i, raw) in list.iter().enumerate() {
            let mut v = raw.clone();
            if let Some(action) = v.get_mut("action").and_then(Value::as_object_mut) {
                if let Some(node) = action.remove("node") {
                    let id = node
                        .as_str()
                        .ok_or_else(|| format!("step {}: node must be text", i + 1))?;
                    let found = flat.iter().filter(|(n, _)| n.id == id).collect::<Vec<_>>();
                    let [(n, root)] = found.as_slice() else {
                        return Err(format!(
                            "step {}: {} nodes match {id:?}",
                            i + 1,
                            found.len()
                        ));
                    };
                    // Only inside the selected window; another window's widgets are not even named.
                    if root.app_id != sel.app_id || root.window_id != sel.window_id {
                        return Err(format!(
                            "step {}: that is not in the selected window",
                            i + 1
                        ));
                    }
                    action.insert("target".into(), json!({"node_id": n.id, "role": n.role, "name": n.name, "snapshot_hash": snap.hash}));
                }
            }
            parsed.push(parse_step(&v).map_err(|r| format!("step {}: {r:?}", i + 1))?);
        }
        let batch = ActionBatch::new("proposal", &snap.hash, parsed.clone());
        let none = BTreeSet::new();
        let verdict = validate(
            &batch,
            &snap,
            &self.policy(&sel.app_id, false),
            &Context {
                now_ms: 0,
                consumed_tokens: &none,
            },
        );
        if !verdict.ok {
            return Err(format!(
                "refused before anything ran: {}",
                verdict
                    .problems
                    .iter()
                    .map(|p| format!("{p:?}"))
                    .collect::<Vec<_>>()
                    .join("; ")
            ));
        }
        if verdict
            .bindings
            .iter()
            .flatten()
            .any(|b| b.app_id != sel.app_id || b.window_id != sel.window_id)
        {
            return Err("every step must be inside the selected window".into());
        }
        let args = BTreeMap::from([(
            "steps".to_string(),
            serde_json::to_string(&parsed).map_err(|e| e.to_string())?,
        )]);
        Ok((args, sel, snap.hash))
    }

    /// Carry out one approved batch. The kernel's approval was consumed before this; here every input is revalidated again.
    pub(super) async fn perform(
        self: &Arc<Self>,
        actions: Arc<Actions>,
        r: &Record,
        cancel: &crate::worker::CancelToken,
    ) -> Done {
        let (me, record) = (self.clone(), r.clone());
        let ttl = actions.journal.ttl_ms;
        let step_cancel = StepCancel::new();
        let watch = {
            let (c, s) = (cancel.clone(), step_cancel.clone());
            tokio::spawn(async move {
                c.cancelled().await;
                s.cancel();
            })
        };
        let run = tokio::task::spawn_blocking(move || {
            me.run(&record, &step_cancel, ttl, &|| {
                actions.journal.begin_commit(&record.id)
            })
        });
        let done = run.await;
        watch.abort();
        done.unwrap_or_else(|_| Done::Unknown("the input task stopped unexpectedly".into()))
    }

    fn run(&self, r: &Record, cancel: &StepCancel, ttl_ms: u64, commit: &dyn Fn() -> bool) -> Done {
        let changed = |why: &str| Done::Changed(why.to_string());
        let Some(sel) = self
            .selection()
            .filter(|s| s.app_id == r.account && s.window_id == r.resource)
        else {
            return changed("the window is no longer the one selected");
        };
        let steps: Vec<Step> = match serde_json::from_str(r.arg("steps")) {
            Ok(s) => s,
            Err(_) => return changed("the recorded steps cannot be read"),
        };
        let (mut backend, snap) = match self.observe() {
            Ok(x) => x,
            Err(e) => return Done::NotApplied(format!("the window could not be observed: {e}")),
        };
        // The window must still be exactly what was shown when the preview was made.
        if snap.hash != r.precondition {
            return changed("the window changed after the preview");
        }
        let mut batch = ActionBatch::new(&r.id, &snap.hash, steps);
        let digest = batch.digest();
        let expires = backend.now_ms() + ttl_ms.max(1000);
        let policy = self.policy(&sel.app_id, true);
        for kind in batch
            .steps
            .iter()
            .map(|s| s.action.kind())
            .filter(|k| policy.requires_approval.contains(k))
            .collect::<BTreeSet<_>>()
        {
            batch.approvals.push(ApprovalToken {
                token_id: format!("{}:{kind:?}", r.id),
                kind,
                bound_batch: digest.clone(),
                expires_ms: expires,
                granted_by: "kernel approval control".into(),
            });
        }
        // Judge it once more with approvals attached, and confirm every binding is in the selected window.
        let consumed = self
            .consumed
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .clone();
        let verdict = validate(
            &batch,
            &snap,
            &policy,
            &Context {
                now_ms: backend.now_ms(),
                consumed_tokens: &consumed,
            },
        );
        if !verdict.ok {
            return changed(&format!(
                "it no longer passes validation: {}",
                verdict
                    .problems
                    .iter()
                    .map(|p| format!("{:?}", p.refusal))
                    .collect::<Vec<_>>()
                    .join(", ")
            ));
        }
        if verdict
            .bindings
            .iter()
            .flatten()
            .any(|b| b.app_id != sel.app_id || b.window_id != sel.window_id)
        {
            return changed("a step is outside the selected window");
        }
        // The commit point: from here an input may be delivered.
        if !commit() {
            return Done::Cancelled;
        }
        let mut used = consumed;
        let report = execute(&mut *backend, &policy, &batch, &snap, &mut used, cancel);
        *self.consumed.lock().unwrap_or_else(PoisonError::into_inner) = used;
        let sent = report.log.iter().filter(|l| l.performed).count();
        match report.outcome {
            Outcome::Completed => Done::Applied,
            Outcome::Refused { problems } => changed(&format!("refused before any input: {problems:?}")),
            Outcome::StoppedAfterStep { completed, reasons } if sent == 0 => Done::NotApplied(format!("stopped before any input at step {}: {reasons:?}", completed + 1)),
            Outcome::StoppedAfterStep { completed, reasons } => Done::Unknown(format!("stopped after {completed} verified step(s) when a target no longer passed ({reasons:?}); the rest was not sent")),
            Outcome::VerificationFailed { step, expected } => Done::Unknown(format!("step {} was sent but its result was not seen ({expected:?})", step + 1)),
            Outcome::BackendFailed { step, message } if sent == 0 => Done::NotApplied(format!("step {} could not be sent: {message}", step + 1)),
            Outcome::BackendFailed { step, message } => Done::Unknown(format!("step {} failed after earlier input: {message}", step + 1)),
            Outcome::Cancelled { completed } if sent == 0 => {
                let _ = completed;
                Done::Cancelled
            }
            Outcome::Cancelled { completed } => Done::Unknown(format!("cancelled after {completed} verified step(s); input already sent was not undone")),
        }
    }
}

/// One line per step, derived from the recorded steps and nothing else.
pub fn describe(steps_json: &str) -> Vec<String> {
    use docket_computer_control::Action::*;
    use docket_computer_control::Expectation as E;
    let Ok(steps) = serde_json::from_str::<Vec<Step>>(steps_json) else {
        return vec!["(the recorded steps cannot be read)".into()];
    };
    steps
        .iter()
        .enumerate()
        .map(|(i, s)| {
            let what = |t: &docket_computer_control::Target| {
                let role = format!("{:?}", t.role).to_lowercase();
                if t.name.is_empty() {
                    role
                } else {
                    format!("{role} “{}”", t.name.to_lowercase())
                }
            };
            let line = match &s.action {
                Click { target } => format!("click the {}", what(target)),
                DoubleClick { target } => format!("double-click the {}", what(target)),
                TypeText { target, text } => format!("type “{text}” into the {}", what(target)),
                Key { target, key } => format!("press {key} in the {}", what(target)),
                Scroll { target, dy } => format!(
                    "scroll the {} {}",
                    what(target),
                    if *dy < 0 { "up" } else { "down" }
                ),
                Focus { target } => format!("focus the {}", what(target)),
                SelectItem { target } => format!("select the {}", what(target)),
                Wait { ms } => format!("wait {ms} ms"),
            };
            let check = match &s.expect {
                E::None => String::new(),
                E::TextEquals { text, .. } => format!("the box reads “{text}”"),
                E::Focused { .. } => "it has the cursor".into(),
                E::Checked { value, .. } => {
                    format!("it is {}", if *value { "ticked" } else { "not ticked" })
                }
                E::Selected { .. } => "it is selected".into(),
                E::Absent { .. } => "it is gone".into(),
                E::Present { name, .. } if name.is_empty() => "more of it comes into view".into(),
                E::Present { name, .. } => format!("“{name}” comes into view"),
                E::WindowChanged { .. } => "something in the window changes".into(),
                E::WindowAppeared { name, .. } => format!("a “{name}” window appears"),
            };
            if check.is_empty() {
                format!("{}. {line}", i + 1)
            } else {
                format!("{}. {line}; then check that {check}", i + 1)
            }
        })
        .collect()
}

// ---- the service's routes ---------------------------------------------------------------------------------------------

use super::Kernel;

fn off() -> Response {
    (
        StatusCode::NOT_FOUND,
        Json(json!({"enabled": false, "error": {"message": "computer control is off"}})),
    )
        .into_response()
}

fn bad(code: StatusCode, message: &str) -> Response {
    (code, Json(json!({"error": {"message": message}}))).into_response()
}

fn status_value(computer: Option<&Computer>) -> Value {
    let Some(c) = computer else {
        return json!({"enabled": false});
    };
    let sel = c.selection();
    json!({"enabled": true, "backend": c.provider.name(), "simulated": c.provider.simulated(),
           "scope": "local_owner", "session_isolation": false,
           "selected": sel.map(|s| json!({"app_id": s.app_id, "window_id": s.window_id, "title": s.title}))})
}

pub async fn status(State(k): State<Arc<Kernel>>) -> Response {
    Json(status_value(k.computer.as_deref())).into_response()
}

pub async fn windows(State(k): State<Arc<Kernel>>) -> Response {
    let Some(c) = k.computer.clone() else {
        return off();
    };
    match tokio::task::spawn_blocking(move || c.windows()).await {
        Ok(Ok(w)) => Json(json!({"windows": w})).into_response(),
        Ok(Err(e)) => bad(StatusCode::BAD_GATEWAY, &e),
        Err(_) => bad(
            StatusCode::INTERNAL_SERVER_ERROR,
            "windows could not be listed",
        ),
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Pick {
    app_id: String,
    window_id: String,
}

pub async fn select(State(k): State<Arc<Kernel>>, Json(p): Json<Pick>) -> Response {
    let Some(c) = k.computer.clone() else {
        return off();
    };
    match tokio::task::spawn_blocking(move || c.select(&p.app_id, &p.window_id)).await {
        Ok(Ok(s)) => Json(
            json!({"selected": {"app_id": s.app_id, "window_id": s.window_id, "title": s.title}}),
        )
        .into_response(),
        Ok(Err(e)) => bad(StatusCode::BAD_REQUEST, &e),
        Err(_) => bad(StatusCode::INTERNAL_SERVER_ERROR, "selection failed"),
    }
}

/// Stop: the permission goes, waiting proposals are void, a batch in progress is told to stop before its next input.
pub async fn revoke(State(k): State<Arc<Kernel>>) -> Response {
    let Some(c) = &k.computer else { return off() };
    let had = c.deselect();
    let mut stopped = 0;
    if let Some(a) = &k.actions {
        stopped = a.withdraw_computer("permission for the window was withdrawn");
    }
    Json(json!({"revoked": had, "stopped": stopped})).into_response()
}

pub async fn view(State(k): State<Arc<Kernel>>) -> Response {
    let Some(c) = k.computer.clone() else {
        return off();
    };
    match tokio::task::spawn_blocking(move || c.view()).await {
        Ok(Ok(v)) => Json(v).into_response(),
        Ok(Err(e)) => bad(StatusCode::CONFLICT, &e),
        Err(_) => bad(StatusCode::INTERNAL_SERVER_ERROR, "view failed"),
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Propose {
    steps: Value,
    #[serde(default)]
    conversation_id: Option<String>,
}

/// A proposal, never an action: the steps are recorded against the selected window and wait for the approval control.
pub async fn propose(
    State(k): State<Arc<Kernel>>,
    RawQuery(q): RawQuery,
    headers: HeaderMap,
    Json(body): Json<Propose>,
) -> Response {
    let session = match k.caller(q, &headers) {
        Ok(s) => s,
        Err(r) => return r,
    };
    let (Some(c), Some(a)) = (k.computer.clone(), k.actions.clone()) else {
        return off();
    };
    let steps = body.steps;
    let prepared = {
        let c = c.clone();
        tokio::task::spawn_blocking(move || c.prepare(&steps)).await
    };
    let (args, sel, hash) = match prepared {
        Ok(Ok(x)) => x,
        Ok(Err(e)) => return bad(StatusCode::UNPROCESSABLE_ENTITY, &e),
        Err(_) => return bad(StatusCode::INTERNAL_SERVER_ERROR, "preparing failed"),
    };
    if !k.may(TOOL, &sel.app_id, &sel.window_id, &session) {
        return bad(StatusCode::FORBIDDEN, "no permission for that window");
    }
    let Some(contract) = super::actions::contract(TOOL) else {
        return off();
    };
    // The proposal belongs to a real conversation of this session (the approval checks that it still exists): the one named,
    // else the session's current one, else a new one.
    let conversation = body
        .conversation_id
        .or_else(|| k.store.current(&session))
        .unwrap_or_else(|| k.id("c"));
    if !super::store::valid_id(&conversation) {
        return bad(
            StatusCode::BAD_REQUEST,
            "ids may hold letters, digits, - and _",
        );
    }
    if k.store.update(&conversation, &session, |_| ()).is_err() {
        return bad(StatusCode::CONFLICT, "that conversation cannot be used");
    }
    if k.store.current(&session).is_none() {
        let _ = k.store.set_current(&session, &conversation);
    }
    let record = Record {
        id: k.id("act"),
        tool: TOOL.into(),
        version: contract.version,
        effect: contract.effect,
        conversation,
        turn: String::new(),
        session,
        real: !c.provider.simulated(),
        account: sel.app_id.clone(),
        resource: sel.window_id.clone(),
        target: sel.title.clone(),
        precondition: hash,
        digest: String::new(),
        approval: None,
        state: super::actions::State::AwaitingApproval,
        committing: false,
        cancel_requested: false,
        applied: None,
        outcome: String::new(),
        attempts: 0,
        created_ms: now_ms(),
        events: vec![],
        args,
    };
    match a.journal.propose(record) {
        Ok((r, fresh)) => Json(json!({"fresh": fresh, "action": {"id": r.id, "digest": r.digest, "state": r.state, "preview": r.preview(), "report": r.report()}})).into_response(),
        Err(refused) => bad(StatusCode::CONFLICT, &refused.0),
    }
}

#[cfg(test)]
mod provider_metadata_tests {
    use super::*;

    #[cfg(target_os = "linux")]
    #[test]
    fn status_distinguishes_disabled_fixture_and_real_without_delivering_input() {
        assert_eq!(status_value(None), json!({"enabled": false}));
        let fixture = Fixture::new();
        let simulated = Computer::new(ComputerConfig {
            provider: Arc::new(fixture.clone()),
        });
        assert_eq!(status_value(Some(&simulated))["simulated"], true);
        assert!(fixture.inputs().is_empty());
        let cfg = docket_computer_control::linux_atspi::LinuxConfig::validate(
            ":99",
            "unix:path=/tmp/docket-synthetic-bus-not-opened",
            true,
            Some(":0"),
            None,
            "/usr/bin/python3",
            "",
        )
        .unwrap();
        let real = Computer::new(ComputerConfig {
            provider: Arc::new(LinuxProvider {
                cfg,
                rev: Default::default(),
            }),
        });
        let status = status_value(Some(&real));
        assert_eq!(status["simulated"], false);
        assert!(status["backend"]
            .as_str()
            .unwrap()
            .starts_with("linux-atspi"));
        assert_eq!(status["scope"], "local_owner");
        assert_eq!(status["session_isolation"], false);
    }

    #[test]
    fn owner_global_selection_and_emergency_revoke_are_explicit() {
        let c = Arc::new(Computer::new(ComputerConfig {
            provider: Arc::new(Fixture::new()),
        }));
        let first_client = c.clone();
        let second_client = c.clone();
        let w = first_client.windows().unwrap().remove(0);
        first_client
            .select(
                w["app_id"].as_str().unwrap(),
                w["window_id"].as_str().unwrap(),
            )
            .unwrap();
        assert_eq!(first_client.selection(), second_client.selection());
        second_client.deselect();
        assert!(first_client.selection().is_none());
        assert_eq!(status_value(Some(&c))["session_isolation"], false);
    }
}
