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

fn stt(text: &str, alternative: Option<&str>, words: &[(&str, f64)], vocabulary: &[&str]) -> Vec<String> {
    let reply = super::handle(&serde_json::json!({"op": "stt", "text": text, "alternative": alternative, "words": words, "vocabulary": vocabulary}));
    reply["risks"].as_array().unwrap().iter().filter_map(|r| r.as_str().map(String::from)).collect()
}

#[test]
fn order_sign_and_names_are_part_of_what_was_said() {
    for (a, b) in [("Compare costs from March to April", "Compare costs from April to March"), ("The change was -5 percent", "The change was 5 percent"),
                   ("It was minus five", "It was five"), ("Is March higher than April", "Is April higher than March"),
                   ("Send it to Priya", "Send it to Maria"), ("What did we pay in Pune", "What did we pay in June"),
                   ("Show the Harbor costs", "Show the Harbor sales")] {
        assert!(!stt(a, Some(b), &[], &["Harbor-Sales-2026.xlsx", "Costs.csv"]).is_empty(), "{a} / {b}");
    }
    for (a, b) in [("Compare costs from March to April", "compare costs from march to april."), ("It was -5", "It was negative five"),
                   ("Send it to Priya", "send it to priya")] {
        assert!(stt(a, Some(b), &[], &[]).is_empty(), "{a} / {b}");
    }
    assert!(!stt("Send it to Priya", None, &[("Priya", 0.2)], &[]).is_empty(), "an unsure name is asked about");
    assert!(!stt("It costs 5 core", None, &[], &[]).is_empty(), "a currency sound-alike is asked about");
    assert!(stt("The last thirty days", None, &[], &[]).is_empty());
}

fn said(text: &str) -> String {
    super::handle(&serde_json::json!({"op": "tts", "text": text}))["spoken"].as_str().unwrap_or("").to_string()
}

#[test]
fn speech_cleanup_keeps_operators_and_what_the_sentence_is_about() {
    assert_eq!(said("The area is 2*3."), "The area is two times three.");
    assert_eq!(said("It is **very** *important*."), "It is very important.");
    assert!(said("Based on the table in Sales.xlsx, revenue was 5.").contains("revenue was five"));
    let both = said("On sheet Actuals it was 5, on sheet Budget it was 6.");
    assert!(both.contains("Actuals") && both.contains("Budget"), "{both}");
    assert!(said("The error is in row 5.").contains("row five"));
    assert!(said("The setting is MAX_RETRIES.").contains("MAX RETRIES"));
    assert_eq!(said("Revenue was 5 (row 3)."), "Revenue was five.");
}

#[test]
fn a_shortened_answer_never_drops_a_qualification_or_a_version() {
    let compose = |a: &str| super::handle(&serde_json::json!({"op": "compose", "answer": a}))["sentences"].clone();
    assert!(compose("Staff get these:\n- leave\n- meals\nContractors get none of them.").is_null());
    assert!(!compose("Staff get these:\n- leave\n- meals").is_null());
    let phrase = super::handle(&serde_json::json!({"op": "sources", "names": ["Plan-2025-draft.docx", "Plan-2026-final.docx"]}))["phrase"].clone();
    assert!(phrase.as_str().unwrap().contains("2025") && phrase.as_str().unwrap().contains("2026"), "{phrase}");
}
