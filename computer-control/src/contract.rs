//! Versioned, language-independent contract. Everything here is plain serde JSON.
use serde::{Deserialize, Serialize};
use std::collections::BTreeSet;

pub const CONTRACT_VERSION: u32 = 1;

#[derive(
    Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize, Default,
)]
#[serde(rename_all = "snake_case")]
pub enum Role {
    Window,
    Dialog,
    Button,
    TextField,
    PasswordField,
    Label,
    Checkbox,
    List,
    ListItem,
    MenuItem,
    /// Any role this contract does not know. Never targetable.
    #[default]
    #[serde(other)]
    Unknown,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ActionKind {
    Click,
    DoubleClick,
    TypeText,
    Key,
    Scroll,
    Focus,
    SelectItem,
    Wait,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize, Default)]
pub struct Rect {
    pub x: i32,
    pub y: i32,
    pub w: i32,
    pub h: i32,
}

impl Rect {
    pub fn contains_center_of(&self, other: &Rect) -> bool {
        let (cx, cy) = (other.x + other.w / 2, other.y + other.h / 2);
        cx >= self.x && cx < self.x + self.w && cy >= self.y && cy < self.y + self.h
    }
}

/// One accessibility node. Booleans default to false when absent: a node that does not say it is visible and enabled
/// is treated as neither.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, Default)]
pub struct UiNode {
    pub id: String,
    pub role: Role,
    pub name: String,
    #[serde(default)]
    pub value: Option<String>,
    #[serde(default)]
    pub focused: bool,
    #[serde(default)]
    pub enabled: bool,
    #[serde(default)]
    pub visible: bool,
    #[serde(default)]
    pub modal: bool,
    #[serde(default)]
    pub checked: bool,
    #[serde(default)]
    pub selected: bool,
    /// Marked secret by the source (for example AT-SPI "password text" or an explicit flag).
    #[serde(default)]
    pub secret: bool,
    #[serde(default)]
    pub bounds: Rect,
    pub app_id: String,
    pub window_id: String,
    #[serde(default)]
    pub children: Vec<UiNode>,
}

impl UiNode {
    pub fn new(id: &str, role: Role, name: &str, app: &str, window: &str) -> Self {
        UiNode {
            id: id.into(),
            role,
            name: name.into(),
            enabled: true,
            visible: true,
            app_id: app.into(),
            window_id: window.into(),
            ..Default::default()
        }
    }
    pub fn with(mut self, children: Vec<UiNode>) -> Self {
        self.children = children;
        self
    }
    pub fn at(mut self, x: i32, y: i32, w: i32, h: i32) -> Self {
        self.bounds = Rect { x, y, w, h };
        self
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Snapshot {
    pub version: u32,
    pub snapshot_id: String,
    /// Hash of the tree content only (not of the id), so an unchanged UI keeps its hash. FNV-1a 64: change detection,
    /// not a security boundary. Kernel wiring should bind approvals with the kernel's SHA-256 digest.
    pub hash: String,
    /// Top-level windows. Each root defines the app and window of its descendants.
    pub roots: Vec<UiNode>,
}

pub fn fnv1a_hex(bytes: &[u8]) -> String {
    let mut h: u64 = 0xcbf29ce484222325;
    for b in bytes {
        h ^= *b as u64;
        h = h.wrapping_mul(0x100000001b3);
    }
    format!("{h:016x}")
}

impl Snapshot {
    pub fn new(snapshot_id: &str, roots: Vec<UiNode>) -> Self {
        let hash = Self::hash_roots(&roots);
        Snapshot {
            version: CONTRACT_VERSION,
            snapshot_id: snapshot_id.into(),
            hash,
            roots,
        }
    }
    pub fn hash_roots(roots: &[UiNode]) -> String {
        fnv1a_hex(serde_json::to_string(roots).unwrap_or_default().as_bytes())
    }
    pub fn hash_is_valid(&self) -> bool {
        self.version == CONTRACT_VERSION && self.hash == Self::hash_roots(&self.roots)
    }
    /// Every node with its top-level root.
    pub fn flat(&self) -> Vec<(&UiNode, &UiNode)> {
        fn walk<'a>(n: &'a UiNode, root: &'a UiNode, out: &mut Vec<(&'a UiNode, &'a UiNode)>) {
            out.push((n, root));
            for c in &n.children {
                walk(c, root, out);
            }
        }
        let mut out = Vec::new();
        for r in &self.roots {
            walk(r, r, &mut out);
        }
        out
    }
}

/// Identity predicate: stable id plus the role and name the planner saw.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Target {
    pub node_id: String,
    pub role: Role,
    pub name: String,
    pub snapshot_hash: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case", deny_unknown_fields)]
pub enum Action {
    Click { target: Target },
    DoubleClick { target: Target },
    TypeText { target: Target, text: String },
    Key { target: Target, key: String },
    Scroll { target: Target, dy: i32 },
    Focus { target: Target },
    SelectItem { target: Target },
    Wait { ms: u64 },
}

impl Action {
    pub fn kind(&self) -> ActionKind {
        match self {
            Action::Click { .. } => ActionKind::Click,
            Action::DoubleClick { .. } => ActionKind::DoubleClick,
            Action::TypeText { .. } => ActionKind::TypeText,
            Action::Key { .. } => ActionKind::Key,
            Action::Scroll { .. } => ActionKind::Scroll,
            Action::Focus { .. } => ActionKind::Focus,
            Action::SelectItem { .. } => ActionKind::SelectItem,
            Action::Wait { .. } => ActionKind::Wait,
        }
    }
    pub fn target(&self) -> Option<&Target> {
        match self {
            Action::Click { target }
            | Action::DoubleClick { target }
            | Action::Focus { target }
            | Action::SelectItem { target } => Some(target),
            Action::TypeText { target, .. }
            | Action::Key { target, .. }
            | Action::Scroll { target, .. } => Some(target),
            Action::Wait { .. } => None,
        }
    }
}

/// Declared post-condition, checked against a fresh observation with a bounded wait.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, Default)]
#[serde(tag = "expect", rename_all = "snake_case", deny_unknown_fields)]
pub enum Expectation {
    /// Allowed only when the policy does not require expectations.
    #[default]
    None,
    TextEquals {
        node_id: String,
        text: String,
    },
    Focused {
        node_id: String,
    },
    Checked {
        node_id: String,
        value: bool,
    },
    Selected {
        node_id: String,
    },
    Absent {
        node_id: String,
    },
    Present {
        node_id: String,
        role: Role,
        name: String,
    },
    /// A top-level window with this role and name that was not in the snapshot before the step.
    WindowAppeared {
        role: Role,
        name: String,
    },
    /// Something in this window changed, or a window opened or closed. For a click whose effect cannot be named in
    /// advance: it shows the click did something, not that it did what was wanted.
    WindowChanged {
        window_id: String,
    },
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Step {
    pub action: Action,
    #[serde(default)]
    pub expect: Expectation,
}

/// Single-use permission for one action kind in one exact batch.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ApprovalToken {
    pub token_id: String,
    pub kind: ActionKind,
    /// `ActionBatch::digest()` of the batch it approves.
    pub bound_batch: String,
    pub expires_ms: u64,
    pub granted_by: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ActionBatch {
    pub version: u32,
    pub batch_id: String,
    /// Hash of the snapshot this batch was planned against.
    pub snapshot_hash: String,
    pub steps: Vec<Step>,
    #[serde(default)]
    pub approvals: Vec<ApprovalToken>,
}

impl ActionBatch {
    pub fn new(batch_id: &str, snapshot_hash: &str, steps: Vec<Step>) -> Self {
        ActionBatch {
            version: CONTRACT_VERSION,
            batch_id: batch_id.into(),
            snapshot_hash: snapshot_hash.into(),
            steps,
            approvals: vec![],
        }
    }
    /// Digest of what would be executed (steps and snapshot binding; not the approvals themselves).
    pub fn digest(&self) -> String {
        let c = serde_json::json!([self.version, self.snapshot_hash, self.steps]).to_string();
        fnv1a_hex(c.as_bytes())
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Policy {
    pub allowed_apps: BTreeSet<String>,
    pub allowed_roles: BTreeSet<Role>,
    pub allowed_kinds: BTreeSet<ActionKind>,
    pub allowed_keys: BTreeSet<String>,
    /// Case-insensitive substrings that may not appear in typed text.
    pub denied_text_patterns: Vec<String>,
    /// Case-insensitive substrings in a node name that mark it secret.
    pub secret_name_markers: Vec<String>,
    pub max_batch: usize,
    pub max_text_len: usize,
    pub max_wait_ms: u64,
    pub requires_approval: BTreeSet<ActionKind>,
    pub require_expectations: bool,
    pub allow_cross_app_batch: bool,
    pub verify_timeout_ms: u64,
    pub verify_poll_ms: u64,
}

impl Default for Policy {
    /// Deny everything.
    fn default() -> Self {
        Policy {
            allowed_apps: BTreeSet::new(),
            allowed_roles: BTreeSet::new(),
            allowed_kinds: BTreeSet::new(),
            allowed_keys: BTreeSet::new(),
            denied_text_patterns: vec![],
            secret_name_markers: [
                "password",
                "passcode",
                "secret",
                "token",
                "pin code",
                "api key",
                "credit card",
            ]
            .iter()
            .map(|s| s.to_string())
            .collect(),
            max_batch: 0,
            max_text_len: 0,
            max_wait_ms: 0,
            requires_approval: BTreeSet::new(),
            require_expectations: true,
            allow_cross_app_batch: false,
            verify_timeout_ms: 1000,
            verify_poll_ms: 100,
        }
    }
}

/// Typed refusal reasons. Free text from the UI never appears as an instruction; names are carried only as data.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "reason", rename_all = "snake_case")]
pub enum Refusal {
    EmptyBatch,
    BatchTooLarge {
        max: usize,
        len: usize,
    },
    UnsupportedVersion,
    StaleSnapshot,
    SnapshotIntegrity,
    TargetHashMismatch,
    MissingTarget,
    TargetMissing,
    Ambiguous {
        matches: usize,
    },
    IdentityMismatch {
        found_role: Role,
        found_name: String,
    },
    UnknownRole,
    NotVisible,
    Disabled,
    Occluded {
        by_window: String,
    },
    TreeInconsistent,
    AppNotAllowed {
        app_id: String,
    },
    AppChanged {
        was: String,
        now: String,
    },
    WindowChanged {
        was: String,
        now: String,
    },
    CrossAppBatch,
    RoleNotAllowed {
        role: Role,
    },
    KindNotAllowed {
        kind: ActionKind,
    },
    KeyNotAllowed,
    NotTextInput,
    NotFocused,
    SecretField,
    DeniedText,
    TextTooLong,
    WaitTooLong,
    ExpectationMissing,
    ApprovalMissing {
        kind: ActionKind,
    },
    ApprovalWrongKind {
        needed: ActionKind,
    },
    ApprovalWrongBatch {
        kind: ActionKind,
    },
    ApprovalExpired {
        kind: ActionKind,
    },
    ApprovalUsed {
        kind: ActionKind,
    },
    /// Text, key or name carries a control character (newline, escape, NUL ...).
    ControlCharacter,
    /// A step that is not one well-formed gesture: unknown field, a field that belongs to another gesture, a bound exceeded.
    MalformedStep {
        why: String,
    },
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Problem {
    pub step: Option<usize>,
    pub refusal: Refusal,
}
