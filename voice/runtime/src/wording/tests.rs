//! Recorded cases: each request with the reply the wording rules must give.
use serde_json::Value;

#[test]
fn every_recorded_request_gets_the_recorded_reply() {
    let cases: Vec<(Value, Value)> = serde_json::from_str(include_str!("../../tests/fixtures/wording.json")).expect("fixture");
    assert!(!cases.is_empty());
    let wrong: Vec<String> = cases.iter().filter_map(|(request, reply)| {
        let got = super::handle(request);
        (got != *reply).then(|| format!("{request}\n  expected {reply}\n  got      {got}"))
    }).collect();
    assert!(wrong.is_empty(), "{} of {} differ:\n{}", wrong.len(), cases.len(), wrong.iter().take(25).cloned().collect::<Vec<_>>().join("\n"));
}

#[test]
fn a_numeral_that_changes_a_figure_is_never_read_out() {
    for text in ["The area grows as 2² here.", "It is 3½ of the total.", "Note 4① applies."] {
        let reply = super::handle(&serde_json::json!({"op": "tts", "text": text}));
        assert!(reply["spoken"].is_null(), "{text}: {reply}");
    }
    let reply = super::handle(&serde_json::json!({"op": "tts", "text": "Add ½ of the flour."}));
    assert_eq!(reply["spoken"], "Add half of the flour.");
}
