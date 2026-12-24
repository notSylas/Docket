//! The same inputs through the Python modules and these ones. Regenerate the cases with
//! `parity/generate_context_cases.py`.

use super::context::{rewrite_prompt, trim_history, usable_rewrite};
use super::intent::{classify, Intent};
use super::referent::{check, clarification};
use docket_proto::api::Turn;
use serde_json::Value;

fn cases(name: &str) -> Vec<Value> {
    let all: Value = serde_json::from_str(include_str!("parity/context_cases.json")).unwrap();
    let cases = all[name].as_array().unwrap().clone();
    assert!(!cases.is_empty(), "{name}");
    cases
}

fn text(value: &Value) -> &str {
    value.as_str().unwrap()
}

fn turns(value: &Value) -> Vec<Turn> {
    value
        .as_array()
        .unwrap()
        .iter()
        .map(|t| Turn {
            question: text(&t[0]).into(),
            answer: text(&t[1]).into(),
        })
        .collect()
}

#[test]
fn intent_matches_the_python_classifier() {
    for case in cases("intent") {
        let question = text(&case["question"]);
        let investigation = classify(question) == Intent::Investigation;
        assert_eq!(investigation, text(&case["mode"]) == "agent", "{question}");
    }
}

#[test]
fn referent_ambiguity_matches_python() {
    for case in cases("referents") {
        let cited: Vec<&str> = case["cited"].as_array().unwrap().iter().map(text).collect();
        let found = check(text(&case["question"]), text(&case["answer"]), cited);
        let said = found.as_ref().map(clarification);
        assert_eq!(said.as_deref(), case["clarification"].as_str(), "{case}");
    }
}

#[test]
fn history_and_the_rewrite_request_match_python() {
    for case in cases("history") {
        let history = turns(&case["history"]);
        let kept = trim_history(&history);
        assert_eq!(kept, turns(&case["kept"]));
        let question = text(&case["question"]);
        if !kept.is_empty() {
            assert_eq!(rewrite_prompt(&kept, question), text(&case["prompt"]));
        }
    }
    for case in cases("rewrites") {
        let got = usable_rewrite(text(&case["reply"]), text(&case["question"]));
        assert_eq!(got.as_deref(), case["used"].as_str(), "{case}");
    }
}
