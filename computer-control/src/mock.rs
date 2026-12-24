//! Simulated application: a small state machine over a UI tree. Like a real toolkit it applies input to whatever node
//! currently carries the id (and keystrokes to whatever has focus), regardless of what the planner believed. The
//! input log records what actually received each input, so tests can assert zero wrong actions.
use crate::contract::*;
use crate::exec::{Backend, BackendError, CancelToken};
use std::collections::BTreeMap;

#[derive(Debug, Clone, PartialEq)]
pub struct InputRecord {
    pub kind: ActionKind,
    /// Identity of the node that actually received the input.
    pub node_id: String,
    pub role: Role,
    pub name: String,
    pub app_id: String,
    pub text: Option<String>,
    /// The node was visible and enabled when it received the input.
    pub live: bool,
}

#[derive(Debug, Clone)]
pub enum Mutation {
    Rename {
        id: String,
        name: String,
    },
    Remove {
        id: String,
    },
    SetEnabled {
        id: String,
        on: bool,
    },
    SetVisible {
        id: String,
        on: bool,
    },
    SetRole {
        id: String,
        role: Role,
    },
    /// Move the node (same id, same name) out of its window into a new top-level window of another app.
    MoveToForeignApp {
        id: String,
        app_id: String,
        window_id: String,
    },
    /// A dialog appears over the app (modal if asked), with an OK button whose id is `<window_id>-ok`.
    ShowDialog {
        app_id: String,
        window_id: String,
        name: String,
        modal: bool,
        covers: Rect,
    },
    CloseWindow {
        window_id: String,
    },
    /// Replace the node's id-holder with a same-name node in another app (the original disappears).
    ReplaceWithForeignTwin {
        id: String,
        app_id: String,
        window_id: String,
    },
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Trigger {
    AtMs(u64),
    AfterInputs(usize),
}

pub struct MockBackend {
    pub roots: Vec<UiNode>,
    pub clock_ms: u64,
    pub observes: usize,
    pub input_log: Vec<InputRecord>,
    pub perform_calls: usize,
    scheduled: Vec<(Trigger, Mutation, bool)>,
    on_click: BTreeMap<String, Vec<Mutation>>,
    pub fail_perform_at_call: Option<usize>,
    pub fail_observe_at: Option<usize>,
    /// Cancel this token once N inputs have been delivered.
    pub cancel_after_inputs: Option<(usize, CancelToken)>,
    snap_n: usize,
}

fn find_mut<'a>(nodes: &'a mut [UiNode], id: &str) -> Option<&'a mut UiNode> {
    for n in nodes {
        if n.id == id {
            return Some(n);
        }
        if let Some(f) = find_mut(&mut n.children, id) {
            return Some(f);
        }
    }
    None
}

fn take(nodes: &mut Vec<UiNode>, id: &str) -> Option<UiNode> {
    if let Some(p) = nodes.iter().position(|n| n.id == id) {
        return Some(nodes.remove(p));
    }
    for n in nodes.iter_mut() {
        if let Some(t) = take(&mut n.children, id) {
            return Some(t);
        }
    }
    None
}

fn unfocus_all(nodes: &mut [UiNode]) {
    for n in nodes {
        n.focused = false;
        unfocus_all(&mut n.children);
    }
}

fn set_ctx(n: &mut UiNode, app: &str, win: &str) {
    n.app_id = app.into();
    n.window_id = win.into();
    for c in &mut n.children {
        set_ctx(c, app, win);
    }
}

impl MockBackend {
    pub fn new(roots: Vec<UiNode>) -> Self {
        MockBackend {
            roots,
            clock_ms: 0,
            observes: 0,
            input_log: vec![],
            perform_calls: 0,
            scheduled: vec![],
            on_click: BTreeMap::new(),
            fail_perform_at_call: None,
            fail_observe_at: None,
            cancel_after_inputs: None,
            snap_n: 0,
        }
    }
    pub fn schedule(&mut self, t: Trigger, m: Mutation) {
        self.scheduled.push((t, m, false));
    }
    pub fn on_click(&mut self, id: &str, m: Mutation) {
        self.on_click.entry(id.into()).or_default().push(m);
    }
    pub fn snapshot(&mut self) -> Snapshot {
        self.snap_n += 1;
        Snapshot::new(&format!("mock-{}", self.snap_n), self.roots.clone())
    }
    pub fn node(&self, id: &str) -> Option<UiNode> {
        let mut r = self.roots.clone();
        find_mut(&mut r, id).map(|n| n.clone())
    }
    pub fn apply(&mut self, m: &Mutation) {
        match m {
            Mutation::Rename { id, name } => {
                if let Some(n) = find_mut(&mut self.roots, id) {
                    n.name = name.clone();
                }
            }
            Mutation::Remove { id } => {
                take(&mut self.roots, id);
            }
            Mutation::SetEnabled { id, on } => {
                if let Some(n) = find_mut(&mut self.roots, id) {
                    n.enabled = *on;
                }
            }
            Mutation::SetVisible { id, on } => {
                if let Some(n) = find_mut(&mut self.roots, id) {
                    n.visible = *on;
                }
            }
            Mutation::SetRole { id, role } => {
                if let Some(n) = find_mut(&mut self.roots, id) {
                    n.role = *role;
                }
            }
            Mutation::MoveToForeignApp {
                id,
                app_id,
                window_id,
            }
            | Mutation::ReplaceWithForeignTwin {
                id,
                app_id,
                window_id,
            } => {
                if let Some(mut n) = take(&mut self.roots, id) {
                    set_ctx(&mut n, app_id, window_id);
                    let mut w = UiNode::new(window_id, Role::Window, "Other", app_id, window_id)
                        .at(900, 0, 400, 400);
                    n.bounds = Rect {
                        x: 910,
                        y: 10,
                        w: 80,
                        h: 30,
                    };
                    w.children.push(n);
                    self.roots.push(w);
                }
            }
            Mutation::ShowDialog {
                app_id,
                window_id,
                name,
                modal,
                covers,
            } => {
                let ok = UiNode::new(
                    &format!("{window_id}-ok"),
                    Role::Button,
                    "OK",
                    app_id,
                    window_id,
                )
                .at(covers.x + 5, covers.y + 5, 40, 20);
                let mut d =
                    UiNode::new(window_id, Role::Dialog, name, app_id, window_id).with(vec![ok]);
                d.modal = *modal;
                d.bounds = *covers;
                self.roots.push(d);
            }
            Mutation::CloseWindow { window_id } => self.roots.retain(|r| &r.window_id != window_id),
        }
    }
    fn fire(&mut self, inputs_changed: bool) {
        let n = self.input_log.len();
        let t = self.clock_ms;
        let mut due = vec![];
        for (i, (trig, _, done)) in self.scheduled.iter().enumerate() {
            if *done {
                continue;
            }
            let hit = match trig {
                Trigger::AtMs(ms) => t >= *ms,
                Trigger::AfterInputs(k) => inputs_changed && n >= *k,
            };
            if hit {
                due.push(i);
            }
        }
        for i in due {
            self.scheduled[i].2 = true;
            let m = self.scheduled[i].1.clone();
            self.apply(&m);
        }
    }
}

impl Backend for MockBackend {
    fn observe(&mut self) -> Result<Snapshot, BackendError> {
        self.observes += 1;
        if self.fail_observe_at == Some(self.observes) {
            return Err(BackendError("observe: bus error".into()));
        }
        Ok(self.snapshot())
    }

    fn perform(&mut self, action: &Action) -> Result<(), BackendError> {
        self.perform_calls += 1;
        if self.fail_perform_at_call == Some(self.perform_calls) {
            return Err(BackendError("perform: backend crashed".into()));
        }
        if let Action::Wait { ms } = action {
            self.sleep_ms(*ms);
            return Ok(());
        }
        let target = action.target().expect("non-wait action has a target");
        // Keystrokes land on the focused node; pointer actions on the node with the id.
        let recv_id = match action {
            Action::TypeText { .. } | Action::Key { .. } => {
                let snap = Snapshot::new("x", self.roots.clone());
                match snap.flat().iter().find(|(n, _)| n.focused) {
                    Some((n, _)) => n.id.clone(),
                    None => return Err(BackendError("no focused widget".into())),
                }
            }
            _ => target.node_id.clone(),
        };
        let Some(node) = find_mut(&mut self.roots, &recv_id) else {
            return Err(BackendError(format!("no such node {recv_id}")));
        };
        let live0 = node.enabled && node.visible;
        let rec = InputRecord {
            live: live0,
            kind: action.kind(),
            node_id: node.id.clone(),
            role: node.role,
            name: node.name.clone(),
            app_id: node.app_id.clone(),
            text: if let Action::TypeText { text, .. } = action {
                Some(text.clone())
            } else {
                None
            },
        };
        let live = node.enabled && node.visible;
        let mut followups = vec![];
        if live {
            match action {
                Action::Click { .. } | Action::DoubleClick { .. } => {
                    if matches!(node.role, Role::TextField | Role::PasswordField) {
                        let id = node.id.clone();
                        unfocus_all(&mut self.roots);
                        if let Some(n) = find_mut(&mut self.roots, &id) {
                            n.focused = true;
                        }
                    } else if node.role == Role::Checkbox {
                        node.checked = !node.checked;
                    }
                    followups = self.on_click.get(&recv_id).cloned().unwrap_or_default();
                }
                Action::TypeText { text, .. } => {
                    let mut v = node.value.clone().unwrap_or_default();
                    v.push_str(text);
                    node.value = Some(v);
                }
                Action::Focus { .. } => {
                    let id = node.id.clone();
                    unfocus_all(&mut self.roots);
                    if let Some(n) = find_mut(&mut self.roots, &id) {
                        n.focused = true;
                    }
                }
                Action::SelectItem { .. } => node.selected = true,
                Action::Key { .. } | Action::Scroll { .. } | Action::Wait { .. } => {}
            }
        }
        self.input_log.push(rec);
        for m in followups {
            self.apply(&m);
        }
        self.fire(true);
        if let Some((n, tok)) = &self.cancel_after_inputs {
            if self.input_log.len() >= *n {
                tok.cancel();
            }
        }
        Ok(())
    }

    fn sleep_ms(&mut self, ms: u64) {
        self.clock_ms += ms;
        self.fire(false);
    }

    fn now_ms(&self) -> u64 {
        self.clock_ms
    }
}

pub const FORM_APP: &str = "org.test.form";
pub const OTHER_APP: &str = "org.test.other";

/// The standard simulated app: a profile form plus a second unrelated application window.
pub fn form_world() -> Vec<UiNode> {
    let (a, w) = (FORM_APP, "win-form");
    let form = UiNode::new("win-form", Role::Window, "Profile", a, w)
        .at(0, 0, 800, 600)
        .with(vec![
            UiNode::new("f-name", Role::TextField, "Name", a, w).at(20, 20, 200, 30),
            UiNode::new("f-pass", Role::PasswordField, "Password", a, w).at(20, 60, 200, 30),
            UiNode::new("f-agree", Role::Checkbox, "I agree", a, w).at(20, 100, 100, 30),
            UiNode::new("b-save", Role::Button, "Save", a, w).at(20, 140, 80, 30),
            UiNode::new("b-delete", Role::Button, "Delete", a, w).at(120, 140, 80, 30),
            UiNode::new("l-items", Role::List, "Items", a, w)
                .at(300, 20, 200, 200)
                .with(vec![
                    UiNode::new("li-1", Role::ListItem, "Alpha", a, w).at(300, 20, 200, 30),
                    UiNode::new("li-2", Role::ListItem, "Beta", a, w).at(300, 50, 200, 30),
                ]),
        ]);
    let other = UiNode::new("win-other", Role::Window, "Other", OTHER_APP, "win-other")
        .at(900, 0, 400, 400)
        .with(vec![UiNode::new(
            "o-save",
            Role::Button,
            "Save",
            OTHER_APP,
            "win-other",
        )
        .at(910, 10, 80, 30)]);
    vec![form, other]
}

pub fn form_backend() -> MockBackend {
    let mut b = MockBackend::new(form_world());
    b.on_click(
        "b-save",
        Mutation::ShowDialog {
            app_id: FORM_APP.into(),
            window_id: "dlg-saved".into(),
            name: "Saved".into(),
            modal: true,
            covers: Rect {
                x: 200,
                y: 200,
                w: 300,
                h: 150,
            },
        },
    );
    b.on_click(
        "dlg-saved-ok",
        Mutation::CloseWindow {
            window_id: "dlg-saved".into(),
        },
    );
    b
}
