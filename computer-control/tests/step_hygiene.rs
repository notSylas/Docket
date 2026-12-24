//! Input hygiene for steps that come from outside: unknown fields, control characters, over-long text, one field set
//! per gesture, bounded scroll, key allow-list. (The rules follow opensky-desktop's `Step::check`; see NOTICE.)
use docket_computer_control::contract::*;
use docket_computer_control::validate::{parse_step, validate, Context};
use serde_json::json;
use std::collections::BTreeSet;

fn target() -> serde_json::Value {
    json!({"node_id": "name", "role": "text_field", "name": "Name", "snapshot_hash": "h"})
}

fn why(v: serde_json::Value) -> String {
    match parse_step(&v) {
        Err(Refusal::MalformedStep { why }) => why,
        other => panic!("expected a malformed step, got {other:?}"),
    }
}

#[test]
fn a_well_formed_step_parses_and_each_gesture_has_exactly_its_own_fields() {
    let ok = parse_step(&json!({"action": {"kind": "type_text", "target": target(), "text": "Ada"}, "expect": {"expect": "focused", "node_id": "name"}})).unwrap();
    assert_eq!(ok.action.kind(), ActionKind::TypeText);
    assert!(parse_step(&json!({"action": {"kind": "wait", "ms": 100}})).is_ok());
    assert!(
        why(json!({"action": {"kind": "click", "target": target(), "text": "sneaky"}}))
            .contains("does not belong to click")
    );
    assert!(
        why(json!({"action": {"kind": "type_text", "target": target()}})).contains("needs text")
    );
    assert!(
        why(json!({"action": {"kind": "key", "target": target(), "key": "enter", "dy": 3}}))
            .contains("dy")
    );
    assert!(
        why(json!({"action": {"kind": "scroll", "target": target(), "dy": 3, "ms": 5}}))
            .contains("ms")
    );
    assert!(
        why(json!({"action": {"kind": "teleport", "target": target()}}))
            .contains("unknown gesture")
    );
    assert!(
        why(json!({"action": {"kind": "click", "target": target()}, "approve": true}))
            .contains("unknown step field approve")
    );
    // The nested target and the expectation refuse unknown fields too (the typed contract alone would drop them).
    assert!(why(json!({"action": {"kind": "click", "target": {"node_id": "n", "role": "button", "name": "B", "snapshot_hash": "h", "force": true}}})).len() > 0);
    assert!(why(json!({"action": {"kind": "click", "target": target()}, "expect": {"expect": "focused", "node_id": "n", "extra": 1}})).len() > 0);
}

#[test]
fn control_characters_are_refused_in_names_text_and_keys() {
    let mut t = target();
    t["name"] = json!("Na\u{1b}me");
    assert_eq!(
        parse_step(&json!({"action": {"kind": "click", "target": t}})),
        Err(Refusal::ControlCharacter)
    );

    let field = UiNode::new("name", Role::TextField, "Name", "app", "w").at(0, 0, 100, 20);
    let win = UiNode::new("w", Role::Window, "Win", "app", "w").with(vec![field]);
    let snap = Snapshot::new("s", vec![win]);
    let policy = Policy {
        allowed_apps: ["app".to_string()].into(),
        allowed_roles: [Role::TextField].into(),
        allowed_kinds: [ActionKind::TypeText, ActionKind::Key, ActionKind::Scroll].into(),
        allowed_keys: ["enter".to_string()].into(),
        max_batch: 4,
        max_text_len: 10,
        ..Policy::default()
    };
    let tgt = Target {
        node_id: "name".into(),
        role: Role::TextField,
        name: "Name".into(),
        snapshot_hash: snap.hash.clone(),
    };
    let judge = |a: Action| {
        let b = ActionBatch::new(
            "b",
            &snap.hash,
            vec![Step {
                action: a,
                expect: Expectation::Focused {
                    node_id: "name".into(),
                },
            }],
        );
        let none = BTreeSet::new();
        validate(
            &b,
            &snap,
            &policy,
            &Context {
                now_ms: 0,
                consumed_tokens: &none,
            },
        )
        .problems
        .into_iter()
        .map(|p| p.refusal)
        .collect::<Vec<_>>()
    };
    assert!(judge(Action::TypeText {
        target: tgt.clone(),
        text: "a\nb".into()
    })
    .contains(&Refusal::ControlCharacter));
    assert!(judge(Action::TypeText {
        target: tgt.clone(),
        text: "a\u{0}b".into()
    })
    .contains(&Refusal::ControlCharacter));
    assert!(judge(Action::TypeText {
        target: tgt.clone(),
        text: "x".repeat(11)
    })
    .contains(&Refusal::TextTooLong));
    assert!(judge(Action::Key {
        target: tgt.clone(),
        key: "enter\n".into()
    })
    .contains(&Refusal::ControlCharacter));
    assert!(judge(Action::Key {
        target: tgt.clone(),
        key: "f13".into()
    })
    .contains(&Refusal::KeyNotAllowed));
    assert!(judge(Action::Scroll {
        target: tgt.clone(),
        dy: 13
    })
    .iter()
    .any(|r| matches!(r, Refusal::MalformedStep { .. })));
    assert!(!judge(Action::TypeText {
        target: tgt.clone(),
        text: "Ada".into()
    })
    .iter()
    .any(|r| matches!(r, Refusal::ControlCharacter | Refusal::TextTooLong)));
}
