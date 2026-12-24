//! Q8 desktop checks: the closed answer-status vocabulary on screen, follow-up context, and the settings card.
//! Everything here is automated and headless; it does not replace a person looking at the real window.
use super::tests::{app, draw};
use super::*;
use docket_proto::api::Citation;

fn answer(outcome: Option<&str>, abstained: bool) -> AskResult {
    AskResult {
        answer: if abstained {
            "I don't know based on the available evidence.".into()
        } else {
            "The rent is 42,000 rupees [lease#1].".into()
        },
        abstained,
        answer_outcome: outcome.map(String::from),
        citations: vec![Citation {
            label: "[lease#1]".into(),
            source_display_name: "Lease".into(),
            chunk_id: "c1".into(),
            excerpt: "The rent is 42,000".into(),
            ..Default::default()
        }],
        ..Default::default()
    }
}

fn shown(result: AskResult) -> String {
    let ctx = egui::Context::default();
    let mut a = app(&ctx);
    a.messages = vec![
        Message::User("rent?".into()),
        Message::Answer {
            result,
            wall_s: 0.1,
        },
    ];
    draw(&mut a, &ctx, [900.0, 700.0], vec![]);
    draw(&mut a, &ctx, [900.0, 700.0], vec![])
}

#[test]
fn every_closed_outcome_has_its_own_heading_and_only_complete_is_a_library_response() {
    let table = [
        ("complete", false, "Library response"),
        ("partial", false, "Partial answer"),
        ("clarification_required", false, "Needs clarification"),
        ("insufficient_evidence", true, "Insufficient evidence"),
        ("unsupported_operation", true, "Not supported"),
        ("authorization_failure", false, "Not permitted"),
        ("cancelled", false, "Stopped"),
        ("infrastructure_failure", false, "Service problem"),
    ];
    for (outcome, abstained, heading) in table {
        let v = status_view::outcome_view(&answer(Some(outcome), abstained));
        assert_eq!(v.heading, heading, "{outcome}");
        assert_eq!(
            v.note.is_none(),
            outcome == "complete" || outcome == "insufficient_evidence",
            "{outcome}"
        );
        let text = shown(answer(Some(outcome), abstained));
        assert!(text.contains(heading), "{outcome}: {text}");
        if outcome != "complete" {
            assert!(
                !text.contains("Library response"),
                "{outcome} must not be presented as a complete response: {text}"
            );
        }
    }
}

#[test]
fn a_missing_unknown_or_contradicted_status_is_never_shown_as_complete() {
    // No status recorded: the answer is shown with a plain note that completeness is unknown.
    let none = status_view::outcome_view(&answer(None, false));
    assert_eq!(none.tone, status_view::OutcomeTone::Caution);
    assert!(none.note.as_deref().unwrap().contains("did not record"));
    // A status this build does not know.
    let odd = status_view::outcome_view(&answer(Some("success"), false));
    assert_eq!(
        (odd.heading, odd.tone),
        ("Response", status_view::OutcomeTone::Caution)
    );
    // Contradictions resolve to the less favourable reading.
    assert_eq!(
        status_view::outcome_view(&answer(Some("complete"), true)).heading,
        "Insufficient evidence"
    );
    let mut unmet = answer(Some("complete"), false);
    unmet.unmet_requirements = vec!["period".into()];
    assert_eq!(status_view::outcome_view(&unmet).heading, "Partial answer");
    let mut violated = answer(Some("complete"), false);
    violated.citation_violations = vec!["figure_withheld".into()];
    assert_eq!(
        status_view::outcome_view(&violated).heading,
        "Partial answer"
    );
    // Failures that came with the abstained flag keep their own name.
    assert_eq!(
        status_view::outcome_view(&answer(Some("infrastructure_failure"), true)).heading,
        "Service problem"
    );
    assert!(shown(answer(None, false)).contains("did not record whether the answer is complete"));
}

#[test]
fn a_partial_answer_keeps_its_citations_and_a_refusal_shows_the_standard_sentence_once() {
    let text = shown(answer(Some("partial"), false));
    assert!(
        text.contains("Only part of what you asked")
            && text.contains("Select a citation to inspect"),
        "{text}"
    );
    let refused = shown(answer(Some("insufficient_evidence"), true));
    assert_eq!(
        refused
            .matches("I don't know based on the available evidence.")
            .count(),
        1,
        "{refused}"
    );
}

#[test]
fn only_complete_or_partial_answers_become_context_for_the_next_question() {
    let ctx = egui::Context::default();
    let mut a = app(&ctx);
    let mut push = |q: &str, r: AskResult| {
        a.messages.push(Message::User(q.into()));
        a.messages.push(Message::Answer {
            result: r,
            wall_s: 0.1,
        });
    };
    push("q1", answer(Some("complete"), false));
    push("q2", answer(Some("insufficient_evidence"), true));
    push("q3", answer(Some("partial"), false));
    push("q4", answer(Some("infrastructure_failure"), false));
    push("q5", answer(Some("cancelled"), false));
    a.messages.push(Message::User("follow-up".into()));
    let history = a.conversation_history();
    let asked: Vec<_> = history.iter().map(|t| t.question.as_str()).collect();
    assert_eq!(
        asked,
        ["q1", "q3"],
        "a refusal, a failure or a stopped turn is not evidence for the next question"
    );
}

#[test]
fn a_model_endpoint_off_this_computer_is_refused_before_anything_is_saved() {
    let ctx = egui::Context::default();
    let mut a = app(&ctx);
    a.endpoint_edit = "203.0.113.9:11434".into();
    a.save_endpoint();
    let (ok, note) = a.settings_note.clone().unwrap();
    assert!(!ok && note.contains("on this computer"), "{note}");
    assert!(a.settings.model_endpoint.is_none());
    a.shell.destination = Destination::Setup;
    let text = draw(&mut a, &ctx, [1200.0, 2400.0], vec![]);
    let text = format!("{text}{}", draw(&mut a, &ctx, [1200.0, 2400.0], vec![]));
    assert!(
        text.contains("Model endpoint") && text.contains("Save endpoint"),
        "{text}"
    );
}

#[test]
fn a_citation_still_opens_its_passage_after_the_screen_is_rebuilt_from_the_stored_record() {
    let record = |current: &str| {
        serde_json::json!({"current": current, "conversations": [{"id": current, "title": "t", "turns": 1}], "stamp": current,
            "turns": [{"question": "rent?", "answer": "The rent is 42,000 [lease#1].", "abstained": false, "answer_outcome": "partial", "task_id": "task-9",
                       "citations": [{"label": "[lease#1]", "source_display_name": "Lease", "chunk_id": "c1", "excerpt": "The rent is 42,000", "source_id": "s1", "evidence_version_id": "v1"}]}]})
    };
    let ctx = egui::Context::default();
    let mut a = app(&ctx);
    a.apply_event(Event::Conversations(Ok(record("c-1"))), 0);
    assert_eq!(
        a.answer_tasks.get(&1).map(String::as_str),
        Some("task-9"),
        "the answer remembers which daemon task it came from"
    );
    let Some(Message::Answer { result, .. }) = a.messages.get(1) else {
        panic!()
    };
    assert_eq!(
        result.answer_outcome.as_deref(),
        Some("partial"),
        "the stored status comes back with the stored answer"
    );
    let citation = result.citations[0].clone();
    a.open_inspector(1, 0, citation, egui::Id::NULL);
    assert_eq!(
        a.inspector.as_ref().unwrap().task.as_deref(),
        Some("task-9")
    );
    // The record changes (another conversation's stamp): the open passage is kept because its citation is still there.
    a.apply_event(Event::Conversations(Ok(record("c-2"))), 0);
    let i = a
        .inspector
        .as_ref()
        .expect("the open source passage survived the rebuild");
    assert_eq!((i.selection, i.task.as_deref()), ((1, 0), Some("task-9")));
    // A record that no longer holds that citation closes it.
    let mut other = record("c-3");
    other["turns"][0]["citations"][0]["chunk_id"] = serde_json::json!("c-other");
    a.apply_event(Event::Conversations(Ok(other)), 0);
    assert!(a.inspector.is_none());
}
