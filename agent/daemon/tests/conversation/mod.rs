//! Conversation state and answer status: a pronoun or elliptical follow-up is resolved from the thread or asked about, and a
//! turn's status is never more favourable than the engine's outcome. Scripted model and scratch worker only: no model runs.

use super::*;

#[tokio::test(flavor = "multi_thread")]
async fn a_pronoun_follow_up_is_resolved_from_the_thread_before_it_reaches_the_engine() {
    let w = World::start().await;
    w.will(ask_doc("What was expenditure in March?"));
    let r1 = w.say("c1", "What was expenditure in March?").await;
    assert!(
        r1["turn"]["answer"].as_str().unwrap().contains("8,000"),
        "{r1}"
    );
    // The planner forwards the follow-up verbatim: the referent "it" is still open.
    w.will(ask_doc("By how much did it change?"));
    let r2 = w.say("c1", "By how much did it change?").await;
    let sent = w.asked().last().unwrap()["question"]
        .as_str()
        .unwrap()
        .to_string();
    assert!(
        sent.starts_with("By how much did it change?")
            && sent.contains("What was expenditure in March?"),
        "{sent}"
    );
    assert_eq!(r2["turn"]["refers_to"].as_array().unwrap().len(), 1, "{r2}");
    assert_eq!(
        r2["turn"]["action"]["args"]["question"]["origin"]["from"], "context_reference",
        "{r2}"
    );
    // The planner already made it standalone: nothing is added.
    w.will(ask_doc("What was expenditure in April?"));
    w.say("c1", "And what about that in April?").await;
    assert_eq!(
        w.asked().last().unwrap()["question"],
        "What was expenditure in April?"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_referent_with_no_antecedent_or_no_single_one_is_asked_about_and_nothing_is_forwarded() {
    let w = World::start().await;
    w.will(ask_doc("By how much did it change?"));
    let r = w.say("c1", "By how much did it change?").await;
    assert_eq!(
        (r["turn"]["status"].as_str(), r["answer_status"].as_str()),
        (Some("needs_clarification"), Some("clarification_required")),
        "{r}"
    );
    assert!(w.asked().is_empty(), "no question reached the engine");
    assert_eq!(r["model_calls"], 1);

    // After one resolved fact, "the other" has nothing to be the other of: it is asked about, listing the fact.
    w.will(ask_doc("What was expenditure in March?"));
    w.say("c2", "What was expenditure in March?").await;
    let before = w.asked().len();
    w.will(ask_doc("And for the other?"));
    let r = w.say("c2", "And for the other?").await;
    assert_eq!(r["turn"]["status"], "needs_clarification", "{r}");
    assert!(
        r["turn"]["answer"]
            .as_str()
            .unwrap()
            .contains("What was expenditure in March?"),
        "{r}"
    );
    assert_eq!(w.asked().len(), before);
}

#[tokio::test(flavor = "multi_thread")]
async fn the_turn_status_is_never_more_favourable_than_the_engine_outcome() {
    let w = World::start().await;
    for (i, (outcome, status, answer_status)) in [
        ("complete", "answered", "complete"),
        ("partial", "answered", "partial"),
        // A guard text the engine returns as a cited answer: it classifies it insufficient, so the turn is not answered.
        (
            "insufficient_evidence",
            "abstained",
            "insufficient_evidence",
        ),
        (
            "unsupported_operation",
            "abstained",
            "unsupported_operation",
        ),
        (
            "clarification_required",
            "needs_clarification",
            "clarification_required",
        ),
    ]
    .into_iter()
    .enumerate()
    {
        let q = format!("What is the rent? [outcome={outcome}]");
        w.will(ask_doc(&q));
        let conv = format!("o{i}");
        let r = w.say(&conv, &q).await;
        assert_eq!(
            (
                r["turn"]["status"].as_str(),
                r["answer_status"].as_str(),
                r["turn"]["outcome"].as_str()
            ),
            (Some(status), Some(answer_status), Some(answer_status)),
            "{outcome}: {r}"
        );
        // The stored conversation shows the same pair, and an answered turn never carries a non-answer outcome.
        let (_, c) = w
            .http("GET", &format!("/v1/kernel/conversations/{conv}"), None)
            .await;
        let t = &c["turns"][0];
        assert_eq!(
            (t["status"].as_str(), t["outcome"].as_str()),
            (Some(status), Some(answer_status)),
            "{c}"
        );
        if t["status"] == "answered" {
            assert!(matches!(
                t["outcome"].as_str(),
                Some("complete" | "partial")
            ));
        }
        if status != "answered" {
            // A non-answer binds no figure for later turns to lean on.
            assert!(t["thread"]["facts"][0]["value"].is_null(), "{t}");
        }
    }
}

// ---- P0-A: verification is authoritative at the daemon boundary (MT07/MT08 mechanism) ------------------------------------

/// The text of a turn must not state any figure of the draft the worker's audit called unsupported.
fn assert_withheld(r: &Value, figure: &str) {
    let text = r["turn"]["answer"].as_str().unwrap();
    assert!(
        !text.contains(figure) && !text.chars().any(|c| c.is_ascii_digit()),
        "an unsupported figure survived: {r}"
    );
    assert_eq!(
        (
            r["turn"]["status"].as_str(),
            r["answer_status"].as_str(),
            r["turn"]["outcome"].as_str()
        ),
        (
            Some("abstained"),
            Some("insufficient_evidence"),
            Some("insufficient_evidence")
        ),
        "{r}"
    );
    assert!(
        r["turn"]["citations"].as_array().unwrap().is_empty(),
        "a withdrawn answer keeps no citation: {r}"
    );
    assert!(
        r["turn"]["action"]["values"]
            .as_array()
            .is_none_or(|v| v.is_empty()),
        "no figure is traced for a withdrawn answer: {r}"
    );
    assert!(
        r["turn"]["thread"]["facts"][0]["value"].is_null(),
        "a withdrawn answer binds no figure for later turns: {r}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_worker_answer_that_still_carries_an_unsupported_figure_is_withdrawn_by_the_daemon() {
    let w = World::start().await;
    // MT07: the worker called the figure unsupported (partial) but left it in the text; the turn used to end "answered".
    for (i, codes) in [
        "numeric_unsupported",
        "figure_unbound",
        "cell_unbound",
        "figure_off_topic",
        "citation_irrelevant,numeric_unsupported",
    ]
    .into_iter()
    .enumerate()
    {
        let q = format!("What is the rent? [outcome=partial] [violations={codes}]");
        w.will(ask_doc(&q));
        let r = w.say(&format!("u{i}"), &q).await;
        assert_withheld(&r, "42,000");
        // The stored conversation shows the same.
        let (_, c) = w
            .http("GET", &format!("/v1/kernel/conversations/u{i}"), None)
            .await;
        assert_eq!(c["turns"][0]["status"], "abstained", "{c}");
        assert!(
            !c["turns"][0]["answer"].as_str().unwrap().contains("42,000"),
            "{c}"
        );
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn a_complete_status_does_not_excuse_an_unsupported_figure() {
    let w = World::start().await;
    let q = "What is the rent? [outcome=complete] [violations=numeric_unsupported]";
    w.will(ask_doc(q));
    assert_withheld(&w.say("c1", q).await, "42,000");
}

#[tokio::test(flavor = "multi_thread")]
async fn an_answer_the_worker_already_cleaned_is_accepted_unchanged_and_other_violations_stay_partial(
) {
    let w = World::start().await;
    let q = "What is the rent? [outcome=partial] [withheld]";
    w.will(ask_doc(q));
    let r = w.say("c1", q).await;
    assert_eq!(
        (r["turn"]["status"].as_str(), r["answer_status"].as_str()),
        (Some("answered"), Some("partial")),
        "{r}"
    );
    assert!(
        r["turn"]["answer"].as_str().unwrap().contains("withheld")
            && !r["turn"]["answer"].as_str().unwrap().contains("42,000"),
        "{r}"
    );
    // a partial answer binds no figure for a follow-up either
    assert!(r["turn"]["thread"]["facts"][0]["value"].is_null(), "{r}");
    // a violation that is not about a figure's support does not withdraw (the worker's own outcome stands)
    let q = "What is the rent? [outcome=partial] [violations=citation_irrelevant]";
    w.will(ask_doc(q));
    let r = w.say("c2", q).await;
    assert_eq!(
        (r["turn"]["status"].as_str(), r["answer_status"].as_str()),
        (Some("answered"), Some("partial")),
        "{r}"
    );
    // and a valid answer is untouched
    let q = "What is the rent? [outcome=complete]";
    w.will(ask_doc(q));
    let r = w.say("c3", q).await;
    assert_eq!(
        (r["turn"]["status"].as_str(), r["answer_status"].as_str()),
        (Some("answered"), Some("complete")),
        "{r}"
    );
    assert!(
        r["turn"]["answer"].as_str().unwrap().contains("42,000"),
        "{r}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_follow_up_never_inherits_a_figure_from_a_withdrawn_or_partial_turn() {
    let w = World::start().await;
    // turn 1 withdrawn, turn 2 withdrawn: "the difference" has nothing sound to compute from and says so, with no figure.
    for (i, q) in [
        "What is the rent? [outcome=partial] [violations=numeric_unsupported]",
        "What is the deposit? [outcome=partial] [violations=cell_unbound]",
    ]
    .into_iter()
    .enumerate()
    {
        w.will(ask_doc(q));
        w.say("d1", q).await;
        let _ = i;
    }
    w.will(json!({"action": "calculator", "relation": "continue", "arguments": {"expression": "1 + 1"}}));
    let r = w.say("d1", "what is the difference?").await;
    let text = r["turn"]["answer"].as_str().unwrap();
    assert!(
        !text.contains("42,000") && r["turn"]["status"] != "answered",
        "{r}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_follow_up_that_changes_only_the_period_carries_the_earlier_question_to_the_engine() {
    let w = World::start().await;
    w.will(ask_doc("What was expenditure in March?"));
    w.say("p1", "What was expenditure in March?").await;
    // the planner forwards the elliptical follow-up as it was said: its entity, measure and unit must come from the earlier question
    let q = "And what was the total for the first half of the financial year?";
    w.will(ask_doc(q));
    let r = w.say("p1", q).await;
    let sent = w.asked().last().unwrap()["question"]
        .as_str()
        .unwrap()
        .to_string();
    assert!(
        sent.starts_with(q)
            && sent.contains("this follows the earlier question: What was expenditure in March?"),
        "{sent}"
    );
    assert_eq!(r["turn"]["refers_to"].as_array().unwrap().len(), 1, "{r}");
    // a follow-up that names its own subject is forwarded untouched
    let own = "What was the total expenditure for the first half of the financial year?";
    w.will(ask_doc(own));
    w.say("p1", own).await;
    assert_eq!(w.asked().last().unwrap()["question"], own);
}
