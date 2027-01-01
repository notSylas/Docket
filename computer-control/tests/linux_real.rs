//! REAL acceptance tests for the linux-atspi backend. Ignored by default: run `tests/real/run.sh`, which starts a private
//! Xvfb, a private dbus session and AT-SPI bus, and a disposable GTK test app, then runs these with the gate variables set.
#![cfg(target_os = "linux")]
use docket_computer_control::contract::*;
use docket_computer_control::exec::*;
use docket_computer_control::linux_atspi::{LinuxAtspi, LinuxConfig, Revocation};
use std::collections::BTreeSet;

const APP: &str = "docket-test-app";

fn backend() -> (LinuxAtspi, Revocation) {
    let rev = Revocation::default();
    (
        LinuxAtspi::new(
            LinuxConfig::from_env().expect("gate variables"),
            rev.clone(),
        ),
        rev,
    )
}
fn policy() -> Policy {
    let k: BTreeSet<ActionKind> = [
        ActionKind::Click,
        ActionKind::TypeText,
        ActionKind::Scroll,
        ActionKind::Focus,
        ActionKind::SelectItem,
        ActionKind::Wait,
    ]
    .into();
    Policy {
        allowed_apps: [APP.to_string()].into(),
        allowed_roles: [
            Role::Button,
            Role::TextField,
            Role::Checkbox,
            Role::List,
            Role::ListItem,
        ]
        .into(),
        allowed_kinds: k.clone(),
        allowed_keys: BTreeSet::new(),
        max_batch: 6,
        max_text_len: 40,
        max_wait_ms: 500,
        requires_approval: k.into_iter().filter(|k| *k != ActionKind::Wait).collect(),
        verify_timeout_ms: 3000,
        verify_poll_ms: 100,
        ..Policy::default()
    }
}
/// The GTK test apps' result label: "idle", or "saved:..." after an earlier test pressed Save.
fn result_label(s: &Snapshot) -> UiNode {
    s.flat()
        .into_iter()
        .map(|(n, _)| n)
        .find(|n| n.role == Role::Label && (n.name == "idle" || n.name.starts_with("saved:")))
        .expect("result label")
        .clone()
}
fn find<'a>(s: &'a Snapshot, role: Role, name: &str) -> &'a UiNode {
    s.flat()
        .into_iter()
        .map(|(n, _)| n)
        .find(|n| n.role == role && n.name == name)
        .unwrap_or_else(|| panic!("no {role:?} {name:?}"))
}
fn tgt(s: &Snapshot, n: &UiNode) -> Target {
    Target {
        node_id: n.id.clone(),
        role: n.role,
        name: n.name.clone(),
        snapshot_hash: s.hash.clone(),
    }
}
fn approved(mut b: ActionBatch, kinds: &[ActionKind]) -> ActionBatch {
    let d = b.digest();
    b.approvals = kinds
        .iter()
        .enumerate()
        .map(|(i, k)| ApprovalToken {
            token_id: format!("t{i}-{d}"),
            kind: *k,
            bound_batch: d.clone(),
            expires_ms: u64::MAX,
            granted_by: "owner".into(),
        })
        .collect();
    b
}
const ALL: [ActionKind; 4] = [
    ActionKind::Click,
    ActionKind::TypeText,
    ActionKind::Focus,
    ActionKind::SelectItem,
];

#[test]
#[ignore]
fn observe_discovers_roles_names_states_bounds_and_hides_secret() {
    let (mut b, _) = backend();
    let s = b.observe().unwrap();
    assert!(s.hash_is_valid());
    let w = s
        .roots
        .iter()
        .find(|r| r.role == Role::Window && r.name == "Docket Test App")
        .expect("window");
    assert_eq!(w.app_id, APP);
    assert!(w.bounds.w > 0);
    let save = find(&s, Role::Button, "Save");
    assert!(save.enabled && save.visible && save.bounds.w > 0);
    find(&s, Role::TextField, "Name");
    find(&s, Role::Checkbox, "Agree");
    let pw = s
        .flat()
        .into_iter()
        .map(|(n, _)| n)
        .find(|n| n.name == "Passphrase")
        .expect("passphrase");
    assert!(
        pw.secret || pw.role == Role::PasswordField,
        "password entry must be marked secret: {pw:?}"
    );
    assert!(pw.value.is_none(), "secret value must not be exposed");
}

#[test]
#[ignore]
fn approved_batch_focus_type_click_verified_on_real_widgets() {
    let (mut b, _) = backend();
    let s = b.observe().unwrap();
    let (name, save, agree) = (
        find(&s, Role::TextField, "Name"),
        find(&s, Role::Button, "Save"),
        find(&s, Role::Checkbox, "Agree"),
    );
    let result = result_label(&s);
    let steps = vec![
        Step {
            action: Action::Focus {
                target: tgt(&s, name),
            },
            expect: Expectation::Focused {
                node_id: name.id.clone(),
            },
        },
        Step {
            action: Action::TypeText {
                target: tgt(&s, name),
                text: "hello".into(),
            },
            expect: Expectation::TextEquals {
                node_id: name.id.clone(),
                text: "hello".into(),
            },
        },
        Step {
            action: Action::Click {
                target: tgt(&s, agree),
            },
            expect: Expectation::Checked {
                node_id: agree.id.clone(),
                value: true,
            },
        },
        Step {
            action: Action::Click {
                target: tgt(&s, save),
            },
            expect: Expectation::Present {
                node_id: result.id.clone(),
                role: Role::Label,
                name: "saved:hello".into(),
            },
        },
    ];
    let batch = approved(ActionBatch::new("real-1", &s.hash, steps), &ALL);
    let r = execute(
        &mut b,
        &policy(),
        &batch,
        &s,
        &mut BTreeSet::new(),
        &CancelToken::new(),
    );
    assert_eq!(r.outcome, Outcome::Completed, "{r:?}");
    assert!(r
        .log
        .iter()
        .all(|l| l.revalidated && l.performed && l.verified));
}

#[test]
#[ignore]
fn unapproved_batch_sends_no_input() {
    let (mut b, _) = backend();
    let s = b.observe().unwrap();
    let agree = find(&s, Role::Checkbox, "Agree");
    let batch = ActionBatch::new(
        "real-2",
        &s.hash,
        vec![Step {
            action: Action::Click {
                target: tgt(&s, agree),
            },
            expect: Expectation::None,
        }],
    );
    let r = execute(
        &mut b,
        &policy(),
        &batch,
        &s,
        &mut BTreeSet::new(),
        &CancelToken::new(),
    );
    assert!(matches!(r.outcome, Outcome::Refused { .. }), "{r:?}");
    let after = b.observe().unwrap();
    assert_eq!(
        find(&after, Role::Checkbox, "Agree").checked,
        find(&s, Role::Checkbox, "Agree").checked
    );
}

#[test]
#[ignore]
fn secret_field_and_stale_identity_are_refused_with_no_input() {
    let (mut b, _) = backend();
    let s = b.observe().unwrap();
    let pw = s
        .flat()
        .into_iter()
        .map(|(n, _)| n)
        .find(|n| n.name == "Passphrase")
        .unwrap()
        .clone();
    let batch = approved(
        ActionBatch::new(
            "real-3",
            &s.hash,
            vec![Step {
                action: Action::Focus {
                    target: tgt(&s, &pw),
                },
                expect: Expectation::None,
            }],
        ),
        &ALL,
    );
    let r = execute(
        &mut b,
        &policy(),
        &batch,
        &s,
        &mut BTreeSet::new(),
        &CancelToken::new(),
    );
    assert!(!matches!(r.outcome, Outcome::Completed), "{r:?}");
    // Backend-level identity guard: a target whose name no longer matches is refused by the helper itself.
    let mut wrong = tgt(&s, find(&s, Role::Button, "Save"));
    wrong.name = "Delete everything".into();
    assert!(b
        .perform(&Action::Click { target: wrong })
        .unwrap_err()
        .0
        .contains("identity changed"));
    // Typing into a field that is not focused is refused.
    let name = find(&s, Role::TextField, "Name");
    let _ = b.perform(&Action::Focus {
        target: tgt(&s, find(&s, Role::Button, "Save")),
    });
    let e = b.perform(&Action::TypeText {
        target: tgt(&s, name),
        text: "x".into(),
    });
    assert!(e.is_err(), "typing into an unfocused field must be refused");
}

#[test]
#[ignore]
fn keys_and_double_click_unsupported_and_revocation_stops_everything() {
    let (mut b, rev) = backend();
    let s = b.observe().unwrap();
    let save = tgt(&s, find(&s, Role::Button, "Save"));
    assert!(b
        .perform(&Action::Key {
            target: save.clone(),
            key: "enter".into()
        })
        .is_err());
    rev.revoke();
    assert_eq!(
        b.perform(&Action::Click {
            target: save.clone()
        })
        .unwrap_err()
        .0,
        "session revoked"
    );
    rev.grant();
    b.observe().unwrap();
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
    assert!(
        s.roots.iter().all(|r| r.app_id == APP),
        "only the allow-listed app is observed"
    );
    // A second backend that is (wrongly) allowed to see the other disposable app still cannot get a batch through policy.
    let mut cfg = LinuxConfig::from_env().unwrap();
    cfg.apps = vec![OTHER.to_string()];
    let mut other = LinuxAtspi::new(cfg, Revocation::default());
    let os = other.observe().unwrap();
    let save = find(&os, Role::Button, "Save");
    let batch = approved(
        ActionBatch::new(
            "other-1",
            &os.hash,
            vec![Step {
                action: Action::Click {
                    target: tgt(&os, save),
                },
                expect: Expectation::None,
            }],
        ),
        &ALL,
    );
    let r = execute(
        &mut other,
        &policy(),
        &batch,
        &os,
        &mut BTreeSet::new(),
        &CancelToken::new(),
    );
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
    let label = |s: &Snapshot| {
        s.flat()
            .into_iter()
            .map(|(n, _)| n.clone())
            .find(|n| n.role == Role::Label && (n.name == "idle" || n.name.starts_with("saved:")))
            .map(|n| n.name)
    };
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
    let (name, agree) = (
        find(&s, Role::TextField, "Name"),
        find(&s, Role::Checkbox, "Agree").clone(),
    );
    let agree = &agree;
    let steps = vec![
        Step {
            action: Action::Focus {
                target: tgt(&s, name),
            },
            expect: Expectation::Focused {
                node_id: name.id.clone(),
            },
        },
        Step {
            action: Action::Click {
                target: tgt(&s, agree),
            },
            expect: Expectation::Checked {
                node_id: agree.id.clone(),
                value: !agree.checked,
            },
        },
    ];
    let batch = approved(ActionBatch::new("cancel-1", &s.hash, steps), &ALL);
    let cancel = CancelToken::new();
    let mut w = CancelAfterFirst {
        inner: &mut b,
        cancel: cancel.clone(),
        performed: 0,
    };
    let r = execute(&mut w, &policy(), &batch, &s, &mut BTreeSet::new(), &cancel);
    assert_eq!(w.performed, 1, "exactly one input before the stop: {r:?}");
    assert!(
        matches!(
            r.outcome,
            Outcome::Cancelled { .. } | Outcome::StoppedAfterStep { .. }
        ),
        "{r:?}"
    );
    let after = b.observe().unwrap();
    assert_eq!(
        find(&after, Role::Checkbox, "Agree").checked,
        agree.checked,
        "the second step never ran"
    );
}

// ---- scrolling -------------------------------------------------------------------------------------------------------

fn visible(s: &Snapshot, name: &str) -> bool {
    s.flat()
        .into_iter()
        .any(|(n, _)| n.name == name && n.visible)
}
fn label<'a>(s: &'a Snapshot, name: &str) -> &'a UiNode {
    find(s, Role::Label, name)
}

/// The scroll is delivered to the list (a role the kernel's policy allows), approved like any gesture, and verified.
#[test]
#[ignore]
fn approved_scroll_moves_the_gtk3_list_and_back_again() {
    let (mut b, _) = backend();
    let s = b.observe().unwrap();
    let list = s
        .flat()
        .into_iter()
        .map(|(n, _)| n)
        .find(|n| n.role == Role::List && n.visible)
        .expect("list")
        .clone();
    assert!(
        visible(&s, "row 0") && !visible(&s, "row 5"),
        "starts at the top"
    );
    // Twelve units (the contract's bound) clamps at the end, so the last row must come into view. The post-condition is that row being shown.
    let last = label(&s, "row 29").clone();
    let down = Step {
        action: Action::Scroll {
            target: tgt(&s, &list),
            dy: 12,
        },
        expect: Expectation::Present {
            node_id: last.id.clone(),
            role: Role::Label,
            name: "row 29".into(),
        },
    };
    let unapproved = ActionBatch::new("scroll-0", &s.hash, vec![down.clone()]);
    let r = execute(
        &mut b,
        &policy(),
        &unapproved,
        &s,
        &mut BTreeSet::new(),
        &CancelToken::new(),
    );
    assert!(matches!(r.outcome, Outcome::Refused { .. }), "{r:?}");
    assert!(
        visible(&b.observe().unwrap(), "row 0"),
        "an unapproved scroll moves nothing"
    );

    let batch = approved(
        ActionBatch::new("scroll-1", &s.hash, vec![down]),
        &[ActionKind::Scroll],
    );
    let r = execute(
        &mut b,
        &policy(),
        &batch,
        &s,
        &mut BTreeSet::new(),
        &CancelToken::new(),
    );
    assert_eq!(r.outcome, Outcome::Completed, "{r:?}");
    let end = b.observe().unwrap();
    assert!(
        visible(&end, "row 29") && !visible(&end, "row 0"),
        "scrolled to the end"
    );

    let list = end
        .flat()
        .into_iter()
        .map(|(n, _)| n)
        .find(|n| n.role == Role::List && n.visible)
        .unwrap()
        .clone();
    // At the end already: refused out loud, never a claimed success.
    let e = b
        .perform(&Action::Scroll {
            target: tgt(&end, &list),
            dy: 1,
        })
        .unwrap_err()
        .0;
    assert!(e.contains("already at the end"), "{e}");
    b.perform(&Action::Scroll {
        target: tgt(&end, &list),
        dy: -12,
    })
    .unwrap();
    assert!(visible(&b.observe().unwrap(), "row 0"), "back at the top");
}

#[test]
#[ignore]
fn scroll_with_a_wrong_identity_or_outside_a_scroll_pane_is_refused() {
    let (mut b, _) = backend();
    let s = b.observe().unwrap();
    let list = s
        .flat()
        .into_iter()
        .map(|(n, _)| n)
        .find(|n| n.role == Role::List && n.visible)
        .expect("list");
    let mut wrong = tgt(&s, list);
    wrong.name = "Another list".into();
    assert!(b
        .perform(&Action::Scroll {
            target: wrong,
            dy: 1
        })
        .unwrap_err()
        .0
        .contains("identity changed"));
    assert!(
        b.perform(&Action::Scroll {
            target: tgt(&s, find(&s, Role::Button, "Save")),
            dy: 1
        })
        .is_err(),
        "nothing to scroll around a button"
    );
    assert!(visible(&b.observe().unwrap(), "row 0"));
}

// ---- windows, discovery, denial, verification ------------------------------------------------------------------------

#[test]
#[ignore]
fn both_windows_of_the_app_are_identified_and_elements_belong_to_their_window() {
    let (mut b, _) = backend();
    let s = b.observe().unwrap();
    let main = s
        .roots
        .iter()
        .find(|r| r.name == "Docket Test App")
        .expect("main window");
    let notes = s
        .roots
        .iter()
        .find(|r| r.name == "Docket Notes")
        .expect("notes window");
    assert_ne!(main.window_id, notes.window_id);
    assert_eq!(find(&s, Role::Button, "Archive").window_id, notes.window_id);
    assert_eq!(find(&s, Role::Button, "Save").window_id, main.window_id);
    for name in ["Save", "Rename", "Delete"] {
        assert!(
            find(&s, Role::Button, name).bounds.w > 0,
            "{name} has bounds"
        );
    }
}

#[test]
#[ignore]
fn actions_the_policy_denies_send_no_input_even_when_approved() {
    let (mut b, _) = backend();
    let s = b.observe().unwrap();
    let agree = find(&s, Role::Checkbox, "Agree").clone();
    let step = || {
        vec![Step {
            action: Action::Click {
                target: tgt(&s, &agree),
            },
            expect: Expectation::Checked {
                node_id: agree.id.clone(),
                value: !agree.checked,
            },
        }]
    };
    let mut no_clicks = policy();
    no_clicks.allowed_kinds.remove(&ActionKind::Click);
    let mut no_checkboxes = policy();
    no_checkboxes.allowed_roles.remove(&Role::Checkbox);
    for (i, p) in [no_clicks, no_checkboxes, Policy::default()]
        .iter()
        .enumerate()
    {
        let batch = approved(
            ActionBatch::new(&format!("deny-{i}"), &s.hash, step()),
            &ALL,
        );
        let r = execute(
            &mut b,
            p,
            &batch,
            &s,
            &mut BTreeSet::new(),
            &CancelToken::new(),
        );
        assert!(
            matches!(r.outcome, Outcome::Refused { .. }) && r.log.is_empty(),
            "policy {i}: {r:?}"
        );
    }
    // An expired approval, and an approval bound to a different batch, are refused too.
    let mut expired = approved(ActionBatch::new("deny-expired", &s.hash, step()), &ALL);
    for t in &mut expired.approvals {
        t.expires_ms = 1;
    }
    let mut foreign = approved(ActionBatch::new("deny-foreign", &s.hash, step()), &ALL);
    for t in &mut foreign.approvals {
        t.bound_batch = "0000000000000000".into();
    }
    for batch in [expired, foreign] {
        let r = execute(
            &mut b,
            &policy(),
            &batch,
            &s,
            &mut BTreeSet::new(),
            &CancelToken::new(),
        );
        assert!(
            matches!(r.outcome, Outcome::Refused { .. }) && r.log.is_empty(),
            "{r:?}"
        );
    }
    assert_eq!(
        find(&b.observe().unwrap(), Role::Checkbox, "Agree").checked,
        agree.checked
    );
}

#[test]
#[ignore]
fn a_declared_result_that_does_not_happen_is_not_success_and_stops_the_batch() {
    let (mut b, _) = backend();
    let s = b.observe().unwrap();
    let agree = find(&s, Role::Checkbox, "Agree").clone();
    let save = find(&s, Role::Button, "Save");
    let result = s
        .flat()
        .into_iter()
        .map(|(n, _)| n)
        .find(|n| n.role == Role::Label && (n.name == "idle" || n.name.starts_with("saved:")))
        .unwrap()
        .clone();
    let steps = vec![
        Step {
            action: Action::Click {
                target: tgt(&s, save),
            },
            expect: Expectation::Present {
                node_id: result.id.clone(),
                role: Role::Label,
                name: "never".into(),
            },
        },
        Step {
            action: Action::Click {
                target: tgt(&s, &agree),
            },
            expect: Expectation::Checked {
                node_id: agree.id.clone(),
                value: !agree.checked,
            },
        },
    ];
    let batch = approved(ActionBatch::new("verify-1", &s.hash, steps), &ALL);
    let r = execute(
        &mut b,
        &policy(),
        &batch,
        &s,
        &mut BTreeSet::new(),
        &CancelToken::new(),
    );
    assert!(
        matches!(r.outcome, Outcome::VerificationFailed { step: 0, .. }),
        "{r:?}"
    );
    assert_eq!(
        find(&b.observe().unwrap(), Role::Checkbox, "Agree").checked,
        agree.checked,
        "the next step never ran"
    );
}

// The tests below change the application for good, so their names sort last (the runner is single-threaded, in name order).

#[test]
#[ignore]
fn z1_a_dialog_blocks_the_window_behind_it_and_its_buttons_work_when_approved() {
    let (mut b, _) = backend();
    let s = b.observe().unwrap();
    let delete = find(&s, Role::Button, "Delete");
    let agree = find(&s, Role::Checkbox, "Agree").clone();
    // The dialog appears after step 0; step 1 aims behind it and must not be delivered.
    let steps = vec![
        Step {
            action: Action::Click {
                target: tgt(&s, delete),
            },
            expect: Expectation::WindowAppeared {
                role: Role::Dialog,
                name: "Confirm delete".into(),
            },
        },
        Step {
            action: Action::Click {
                target: tgt(&s, &agree),
            },
            expect: Expectation::Checked {
                node_id: agree.id.clone(),
                value: !agree.checked,
            },
        },
    ];
    let batch = approved(ActionBatch::new("dialog-1", &s.hash, steps), &ALL);
    let r = execute(
        &mut b,
        &policy(),
        &batch,
        &s,
        &mut BTreeSet::new(),
        &CancelToken::new(),
    );
    assert!(
        matches!(r.outcome, Outcome::StoppedAfterStep { completed: 1, .. }),
        "{r:?}"
    );
    let open = b.observe().unwrap();
    assert_eq!(
        find(&open, Role::Checkbox, "Agree").checked,
        agree.checked,
        "nothing reached the window behind the dialog"
    );

    let confirm = find(&open, Role::Button, "Confirm");
    let step = vec![Step {
        action: Action::Click {
            target: tgt(&open, confirm),
        },
        expect: Expectation::Absent {
            node_id: confirm.id.clone(),
        },
    }];
    let unapproved = ActionBatch::new("dialog-2", &open.hash, step.clone());
    assert!(matches!(
        execute(
            &mut b,
            &policy(),
            &unapproved,
            &open,
            &mut BTreeSet::new(),
            &CancelToken::new()
        )
        .outcome,
        Outcome::Refused { .. }
    ));
    let batch = approved(ActionBatch::new("dialog-3", &open.hash, step), &ALL);
    let r = execute(
        &mut b,
        &policy(),
        &batch,
        &open,
        &mut BTreeSet::new(),
        &CancelToken::new(),
    );
    assert_eq!(r.outcome, Outcome::Completed, "{r:?}");
    let after = b.observe().unwrap();
    assert!(
        after.roots.iter().all(|w| w.name != "Confirm delete"),
        "dialog gone"
    );
    assert!(visible(&after, "deleted"));
}

#[test]
#[ignore]
fn z2_a_control_that_changed_after_the_plan_is_not_clicked() {
    let (mut b, _) = backend();
    let planned = b.observe().unwrap();
    let save = find(&planned, Role::Button, "Save");
    let batch = approved(
        ActionBatch::new(
            "changed-1",
            &planned.hash,
            vec![Step {
                action: Action::Click {
                    target: tgt(&planned, save),
                },
                expect: Expectation::None,
            }],
        ),
        &ALL,
    );
    // The application changes by itself between the approval and the execution.
    b.perform(&Action::Click {
        target: tgt(&planned, find(&planned, Role::Button, "Rename")),
    })
    .unwrap();
    let before = b.observe().unwrap();
    let r = execute(
        &mut b,
        &policy(),
        &batch,
        &planned,
        &mut BTreeSet::new(),
        &CancelToken::new(),
    );
    assert!(
        matches!(
            r.outcome,
            Outcome::StoppedAfterStep { completed: 0, .. } | Outcome::Refused { .. }
        ),
        "{r:?}"
    );
    assert!(r.log.iter().all(|l| !l.performed), "{r:?}");
    let after = b.observe().unwrap();
    let text = |s: &Snapshot| {
        s.flat()
            .into_iter()
            .map(|(n, _)| n.name.clone())
            .filter(|n| n == "idle" || n.starts_with("saved:"))
            .collect::<Vec<_>>()
    };
    assert_eq!(
        text(&after),
        text(&before),
        "the renamed button was not pressed"
    );
}

#[test]
#[ignore]
fn z3_an_application_that_disappears_is_a_failure_not_a_success() {
    let (mut b, _) = backend();
    let s = b.observe().unwrap();
    let agree = find(&s, Role::Checkbox, "Agree");
    let batch = approved(
        ActionBatch::new(
            "gone-1",
            &s.hash,
            vec![Step {
                action: Action::Click {
                    target: tgt(&s, agree),
                },
                expect: Expectation::None,
            }],
        ),
        &ALL,
    );
    // Only the disposable app this run started.
    let pid = std::env::var("DOCKET_TEST_APP_PID").expect("set by run.sh");
    assert!(std::process::Command::new("kill")
        .arg(&pid)
        .status()
        .unwrap()
        .success());
    std::thread::sleep(std::time::Duration::from_millis(800));
    let r = execute(
        &mut b,
        &policy(),
        &batch,
        &s,
        &mut BTreeSet::new(),
        &CancelToken::new(),
    );
    assert!(!matches!(r.outcome, Outcome::Completed), "{r:?}");
    assert!(r.log.iter().all(|l| !l.performed), "{r:?}");
}

// ---- other toolkits --------------------------------------------------------------------------------------------------

fn other_backend(app: &str) -> (LinuxAtspi, Policy, Snapshot) {
    let mut cfg = LinuxConfig::from_env().unwrap();
    cfg.apps = vec![app.to_string()];
    let mut b = LinuxAtspi::new(cfg, Revocation::default());
    let s = b.observe().unwrap();
    let mut p = policy();
    p.allowed_apps = [app.to_string()].into();
    (b, p, s)
}

/// Press Save through the approved path and require the toolkit's own view of the result.
fn click_save(app: &str, title: &str, expect: impl Fn(&Snapshot) -> Expectation) {
    let (mut b, p, s) = other_backend(app);
    assert!(
        s.roots
            .iter()
            .any(|r| r.role == Role::Window && r.name == title),
        "window: {:?}",
        s.roots.iter().map(|r| &r.name).collect::<Vec<_>>()
    );
    let save = find(&s, Role::Button, "Save");
    let steps = vec![Step {
        action: Action::Click {
            target: tgt(&s, save),
        },
        expect: expect(&s),
    }];
    let unapproved = ActionBatch::new("toolkit-0", &s.hash, steps.clone());
    assert!(matches!(
        execute(
            &mut b,
            &p,
            &unapproved,
            &s,
            &mut BTreeSet::new(),
            &CancelToken::new()
        )
        .outcome,
        Outcome::Refused { .. }
    ));
    let batch = approved(ActionBatch::new("toolkit-1", &s.hash, steps), &ALL);
    let r = execute(
        &mut b,
        &p,
        &batch,
        &s,
        &mut BTreeSet::new(),
        &CancelToken::new(),
    );
    assert_eq!(r.outcome, Outcome::Completed, "{r:?}");
    assert!(
        r.log
            .iter()
            .all(|l| l.revalidated && l.performed && l.verified),
        "{r:?}"
    );
}

#[test]
#[ignore]
fn gtk4_click_is_delivered_and_verified() {
    click_save("docket-gtk4-app", "Docket GTK4 App", |s| {
        Expectation::Present {
            node_id: result_label(s).id,
            role: Role::Label,
            name: "saved:".into(),
        }
    });
}

/// A known limit (GTK 4.14 has no GrabFocus over AT-SPI): text entry is not possible there, and it must say so.
#[test]
#[ignore]
fn gtk4_focus_is_refused_honestly_and_nothing_is_typed() {
    let (mut b, p, s) = other_backend("docket-gtk4-app");
    let name = find(&s, Role::TextField, "Name");
    let steps = vec![
        Step {
            action: Action::Focus {
                target: tgt(&s, name),
            },
            expect: Expectation::Focused {
                node_id: name.id.clone(),
            },
        },
        Step {
            action: Action::TypeText {
                target: tgt(&s, name),
                text: "hello".into(),
            },
            expect: Expectation::TextEquals {
                node_id: name.id.clone(),
                text: "hello".into(),
            },
        },
    ];
    let r = execute(
        &mut b,
        &p,
        &approved(ActionBatch::new("gtk4-type", &s.hash, steps), &ALL),
        &s,
        &mut BTreeSet::new(),
        &CancelToken::new(),
    );
    if !name.focused {
        assert!(
            matches!(r.outcome, Outcome::BackendFailed { step: 0, .. }),
            "{r:?}"
        );
        assert!(find(&b.observe().unwrap(), Role::TextField, "Name")
            .value
            .as_deref()
            .unwrap_or("")
            .is_empty());
    }
}

#[test]
#[ignore]
fn gtk4_scroll_moves_the_list() {
    let (mut b, _, s) = other_backend("docket-gtk4-app");
    let list = s
        .flat()
        .into_iter()
        .map(|(n, _)| n)
        .find(|n| n.role == Role::List && n.visible)
        .expect("list")
        .clone();
    b.perform(&Action::Scroll {
        target: tgt(&s, &list),
        dy: 1,
    })
    .unwrap();
    let after = b.observe().unwrap();
    let list = after
        .flat()
        .into_iter()
        .map(|(n, _)| n)
        .find(|n| n.role == Role::List && n.visible)
        .unwrap()
        .clone();
    b.perform(&Action::Scroll {
        target: tgt(&after, &list),
        dy: -12,
    })
    .unwrap();
    let e = b
        .perform(&Action::Scroll {
            target: tgt(&after, &list),
            dy: -1,
        })
        .unwrap_err()
        .0;
    assert!(e.contains("already at the start"), "{e}");
}

#[test]
#[ignore]
fn webkit_click_is_delivered_and_verified() {
    // Web page text is not part of the snapshot, so this page also writes the result into its input.
    click_save("docket-web-app", "Docket Web App", |s| {
        Expectation::TextEquals {
            node_id: find(s, Role::TextField, "Name").id.clone(),
            text: "saved:".into(),
        }
    });
}

/// A known limit (WebKitGTK entries have no EditableText interface): typing must fail out loud.
#[test]
#[ignore]
fn webkit_typing_is_refused_honestly() {
    let (mut b, p, s) = other_backend("docket-web-app");
    let name = find(&s, Role::TextField, "Name");
    let steps = vec![
        Step {
            action: Action::Focus {
                target: tgt(&s, name),
            },
            expect: Expectation::Focused {
                node_id: name.id.clone(),
            },
        },
        Step {
            action: Action::TypeText {
                target: tgt(&s, name),
                text: "hello".into(),
            },
            expect: Expectation::TextEquals {
                node_id: name.id.clone(),
                text: "hello".into(),
            },
        },
    ];
    let r = execute(
        &mut b,
        &p,
        &approved(ActionBatch::new("web-type", &s.hash, steps), &ALL),
        &s,
        &mut BTreeSet::new(),
        &CancelToken::new(),
    );
    assert!(
        matches!(r.outcome, Outcome::BackendFailed { step: 1, .. }),
        "{r:?}"
    );
    assert!(r.log.iter().all(|l| l.step == 0 || !l.performed), "{r:?}");
}

#[test]
#[ignore]
fn gtk4_disabled_control_is_refused() {
    let (mut b, p, s) = other_backend("docket-gtk4-app");
    let locked = find(&s, Role::Button, "Locked");
    assert!(
        !locked.enabled,
        "a disabled GTK4 button must not read as enabled"
    );
    assert!(find(&s, Role::Button, "Save").enabled);
    let batch = approved(
        ActionBatch::new(
            "locked-1",
            &s.hash,
            vec![Step {
                action: Action::Click {
                    target: tgt(&s, locked),
                },
                expect: Expectation::Present {
                    node_id: locked.id.clone(),
                    role: Role::Button,
                    name: "Locked".into(),
                },
            }],
        ),
        &ALL,
    );
    let r = execute(
        &mut b,
        &p,
        &batch,
        &s,
        &mut BTreeSet::new(),
        &CancelToken::new(),
    );
    assert!(
        matches!(r.outcome, Outcome::Refused { .. }) && r.log.is_empty(),
        "{r:?}"
    );
    assert!(b
        .perform(&Action::Click {
            target: tgt(&s, locked)
        })
        .unwrap_err()
        .0
        .contains("not visible and enabled"));
}
