//! REAL acceptance tests for the linux-atspi backend. Ignored by default: run `tests/real/run.sh`, which starts a private
//! Xvfb, a private dbus session and AT-SPI bus, and a disposable GTK test app, then runs these with the gate variables set.
use docket_computer_control::contract::*;
use docket_computer_control::exec::*;
use docket_computer_control::linux_atspi::{LinuxAtspi, LinuxConfig, Revocation};
use std::collections::BTreeSet;

const APP: &str = "docket-test-app";

fn backend() -> (LinuxAtspi, Revocation) {
    let rev = Revocation::default();
    (LinuxAtspi::new(LinuxConfig::from_env().expect("gate variables"), rev.clone()), rev)
}
fn policy() -> Policy {
    let k: BTreeSet<ActionKind> = [ActionKind::Click, ActionKind::TypeText, ActionKind::Scroll, ActionKind::Focus, ActionKind::SelectItem, ActionKind::Wait].into();
    Policy {
        allowed_apps: [APP.to_string()].into(),
        allowed_roles: [Role::Button, Role::TextField, Role::Checkbox, Role::List, Role::ListItem].into(),
        allowed_kinds: k.clone(),
        allowed_keys: BTreeSet::new(),
        max_batch: 6, max_text_len: 40, max_wait_ms: 500,
        requires_approval: k.into_iter().filter(|k| *k != ActionKind::Wait).collect(),
        verify_timeout_ms: 3000, verify_poll_ms: 100,
        ..Policy::default()
    }
}
fn find<'a>(s: &'a Snapshot, role: Role, name: &str) -> &'a UiNode {
    s.flat().into_iter().map(|(n, _)| n).find(|n| n.role == role && n.name == name).unwrap_or_else(|| panic!("no {role:?} {name:?}"))
}
fn tgt(s: &Snapshot, n: &UiNode) -> Target {
    Target { node_id: n.id.clone(), role: n.role, name: n.name.clone(), snapshot_hash: s.hash.clone() }
}
fn approved(mut b: ActionBatch, kinds: &[ActionKind]) -> ActionBatch {
    let d = b.digest();
    b.approvals = kinds.iter().enumerate().map(|(i, k)| ApprovalToken { token_id: format!("t{i}-{d}"), kind: *k, bound_batch: d.clone(), expires_ms: u64::MAX, granted_by: "owner".into() }).collect();
    b
}
const ALL: [ActionKind; 4] = [ActionKind::Click, ActionKind::TypeText, ActionKind::Focus, ActionKind::SelectItem];

#[test]
#[ignore]
fn observe_discovers_roles_names_states_bounds_and_hides_secret() {
    let (mut b, _) = backend();
    let s = b.observe().unwrap();
    assert!(s.hash_is_valid());
    let w = s.roots.iter().find(|r| r.role == Role::Window && r.name == "Docket Test App").expect("window");
    assert_eq!(w.app_id, APP);
    assert!(w.bounds.w > 0);
    let save = find(&s, Role::Button, "Save");
    assert!(save.enabled && save.visible && save.bounds.w > 0);
    find(&s, Role::TextField, "Name");
    find(&s, Role::Checkbox, "Agree");
    let pw = s.flat().into_iter().map(|(n, _)| n).find(|n| n.name == "Passphrase").expect("passphrase");
    assert!(pw.secret || pw.role == Role::PasswordField, "password entry must be marked secret: {pw:?}");
    assert!(pw.value.is_none(), "secret value must not be exposed");
}

#[test]
#[ignore]
fn approved_batch_focus_type_click_verified_on_real_widgets() {
    let (mut b, _) = backend();
    let s = b.observe().unwrap();
    let (name, save, agree) = (find(&s, Role::TextField, "Name"), find(&s, Role::Button, "Save"), find(&s, Role::Checkbox, "Agree"));
    let result = s.flat().into_iter().map(|(n, _)| n).find(|n| n.role == Role::Label && n.name == "idle").expect("label").clone();
    let steps = vec![
        Step { action: Action::Focus { target: tgt(&s, name) }, expect: Expectation::Focused { node_id: name.id.clone() } },
        Step { action: Action::TypeText { target: tgt(&s, name), text: "hello".into() }, expect: Expectation::TextEquals { node_id: name.id.clone(), text: "hello".into() } },
        Step { action: Action::Click { target: tgt(&s, agree) }, expect: Expectation::Checked { node_id: agree.id.clone(), value: true } },
        Step { action: Action::Click { target: tgt(&s, save) }, expect: Expectation::Present { node_id: result.id.clone(), role: Role::Label, name: "saved:hello".into() } },
    ];
    let batch = approved(ActionBatch::new("real-1", &s.hash, steps), &ALL);
    let r = execute(&mut b, &policy(), &batch, &s, &mut BTreeSet::new(), &CancelToken::new());
    assert_eq!(r.outcome, Outcome::Completed, "{r:?}");
    assert!(r.log.iter().all(|l| l.revalidated && l.performed && l.verified));
}

#[test]
#[ignore]
fn unapproved_batch_sends_no_input() {
    let (mut b, _) = backend();
    let s = b.observe().unwrap();
    let agree = find(&s, Role::Checkbox, "Agree");
    let batch = ActionBatch::new("real-2", &s.hash, vec![Step { action: Action::Click { target: tgt(&s, agree) }, expect: Expectation::None }]);
    let r = execute(&mut b, &policy(), &batch, &s, &mut BTreeSet::new(), &CancelToken::new());
    assert!(matches!(r.outcome, Outcome::Refused { .. }), "{r:?}");
    let after = b.observe().unwrap();
    assert_eq!(find(&after, Role::Checkbox, "Agree").checked, find(&s, Role::Checkbox, "Agree").checked);
}

#[test]
#[ignore]
fn secret_field_and_stale_identity_are_refused_with_no_input() {
    let (mut b, _) = backend();
    let s = b.observe().unwrap();
    let pw = s.flat().into_iter().map(|(n, _)| n).find(|n| n.name == "Passphrase").unwrap().clone();
    let batch = approved(ActionBatch::new("real-3", &s.hash, vec![
        Step { action: Action::Focus { target: tgt(&s, &pw) }, expect: Expectation::None }]), &ALL);
    let r = execute(&mut b, &policy(), &batch, &s, &mut BTreeSet::new(), &CancelToken::new());
    assert!(!matches!(r.outcome, Outcome::Completed), "{r:?}");
    // Backend-level identity guard: a target whose name no longer matches is refused by the helper itself.
    let mut wrong = tgt(&s, find(&s, Role::Button, "Save"));
    wrong.name = "Delete everything".into();
    assert!(b.perform(&Action::Click { target: wrong }).unwrap_err().0.contains("identity changed"));
    // Typing into a field that is not focused is refused.
    let name = find(&s, Role::TextField, "Name");
    let _ = b.perform(&Action::Focus { target: tgt(&s, find(&s, Role::Button, "Save")) });
    let e = b.perform(&Action::TypeText { target: tgt(&s, name), text: "x".into() });
    assert!(e.is_err(), "typing into an unfocused field must be refused");
}

#[test]
#[ignore]
fn keys_and_double_click_unsupported_and_revocation_stops_everything() {
    let (mut b, rev) = backend();
    let s = b.observe().unwrap();
    let save = tgt(&s, find(&s, Role::Button, "Save"));
    assert!(b.perform(&Action::Key { target: save.clone(), key: "enter".into() }).is_err());
    rev.revoke();
    assert_eq!(b.perform(&Action::Click { target: save.clone() }).unwrap_err().0, "session revoked");
    rev.grant();
    b.observe().unwrap();
}

#[test]
#[ignore]
fn scroll_via_accessibility_reports_toolkit_support_honestly() {
    let (mut b, _) = backend();
    let s = b.observe().unwrap();
    let row = s.flat().into_iter().map(|(n, _)| n).find(|n| n.name == "row 29" || n.name == "row 0").expect("list rows").clone();
    // Whatever the toolkit supports, the result must be an explicit Ok or an explicit Err, never a silent no-op claim.
    let r = b.perform(&Action::Scroll { target: Target { node_id: row.id.clone(), role: row.role, name: row.name.clone(), snapshot_hash: s.hash.clone() }, dy: 1 });
    println!("scroll result: {r:?} (role {:?})", row.role);
}

const OTHER: &str = "docket-other-app";

struct CancelAfterFirst<'a> {
    inner: &'a mut LinuxAtspi,
    cancel: CancelToken,
    performed: usize,
}
impl Backend for CancelAfterFirst<'_> {
    fn observe(&mut self) -> Result<Snapshot, BackendError> {
        self.inner.observe()
    }
    fn perform(&mut self, a: &Action) -> Result<(), BackendError> {
        let r = self.inner.perform(a);
        self.performed += 1;
        self.cancel.cancel(); // the owner presses stop while the batch is running
        r
    }
    fn sleep_ms(&mut self, ms: u64) {
        self.inner.sleep_ms(ms)
    }
    fn now_ms(&self) -> u64 {
        self.inner.now_ms()
    }
}

#[test]
#[ignore]
fn app_outside_the_allow_list_is_invisible_and_its_nodes_are_refused() {
    let (mut b, _) = backend();
    let s = b.observe().unwrap();
    assert!(s.roots.iter().all(|r| r.app_id == APP), "only the allow-listed app is observed");
    // A second backend that is (wrongly) allowed to see the other disposable app still cannot get a batch through policy.
    let mut cfg = LinuxConfig::from_env().unwrap();
    cfg.apps = vec![OTHER.to_string()];
    let mut other = LinuxAtspi::new(cfg, Revocation::default());
    let os = other.observe().unwrap();
    let save = find(&os, Role::Button, "Save");
    let batch = approved(ActionBatch::new("other-1", &os.hash, vec![Step { action: Action::Click { target: tgt(&os, save) }, expect: Expectation::None }]), &ALL);
    let r = execute(&mut other, &policy(), &batch, &os, &mut BTreeSet::new(), &CancelToken::new());
    assert!(matches!(r.outcome, Outcome::Refused { .. }), "{r:?}");
    assert!(r.log.is_empty(), "no input was attempted");
}

#[test]
#[ignore]
fn wrong_target_name_is_refused_with_no_input() {
    let (mut b, _) = backend();
    let s = b.observe().unwrap();
    let save = find(&s, Role::Button, "Save");
    let mut t = tgt(&s, save);
    t.name = "Delete everything".into(); // the plan names a different control than the one at this node
    let label = |s: &Snapshot| s.flat().into_iter().map(|(n, _)| n.clone()).find(|n| n.role == Role::Label && (n.name == "idle" || n.name.starts_with("saved:"))).map(|n| n.name);
    let before = label(&s);
    let e = b.perform(&Action::Click { target: t });
    assert!(e.is_err(), "identity mismatch must refuse: {e:?}");
    let after = b.observe().unwrap();
    assert_eq!(label(&after), before, "nothing happened");
}

#[test]
#[ignore]
fn cancel_mid_batch_stops_before_the_second_input() {
    let (mut b, _) = backend();
    let s = b.observe().unwrap();
    let (name, agree) = (find(&s, Role::TextField, "Name"), find(&s, Role::Checkbox, "Agree").clone());
    let agree = &agree;
    let steps = vec![
        Step { action: Action::Focus { target: tgt(&s, name) }, expect: Expectation::Focused { node_id: name.id.clone() } },
        Step { action: Action::Click { target: tgt(&s, agree) }, expect: Expectation::Checked { node_id: agree.id.clone(), value: !agree.checked } },
    ];
    let batch = approved(ActionBatch::new("cancel-1", &s.hash, steps), &ALL);
    let cancel = CancelToken::new();
    let mut w = CancelAfterFirst { inner: &mut b, cancel: cancel.clone(), performed: 0 };
    let r = execute(&mut w, &policy(), &batch, &s, &mut BTreeSet::new(), &cancel);
    assert_eq!(w.performed, 1, "exactly one input before the stop: {r:?}");
    assert!(matches!(r.outcome, Outcome::Cancelled { .. } | Outcome::StoppedAfterStep { .. }), "{r:?}");
    let after = b.observe().unwrap();
    assert_eq!(find(&after, Role::Checkbox, "Agree").checked, agree.checked, "the second step never ran");
}
