//! Conversation state and answer status: a pronoun or elliptical follow-up is resolved from the thread or asked about, and a
//! turn's status is never more favourable than the engine's outcome. Scripted model and scratch worker only: no model runs.

use super::*;

#[tokio::test(flavor = "multi_thread")]
async fn a_pronoun_follow_up_is_resolved_from_the_thread_before_it_reaches_the_engine() {
    let w = World::start().await;
    w.will(ask_doc("What was expenditure in March?"));
    let r1 = w.say("c1", "What was expenditure in March?").await;
    assert!(r1["turn"]["answer"].as_str().unwrap().contains("8,000"), "{r1}");
    // The planner forwards the follow-up verbatim: the referent "it" is still open.
    w.will(ask_doc("By how much did it change?"));
    let r2 = w.say("c1", "By how much did it change?").await;
    let sent = w.asked().last().unwrap()["question"].as_str().unwrap().to_string();
    assert!(sent.starts_with("By how much did it change?") && sent.contains("What was expenditure in March?"), "{sent}");
    assert_eq!(r2["turn"]["refers_to"].as_array().unwrap().len(), 1, "{r2}");
    assert_eq!(r2["turn"]["action"]["args"]["question"]["origin"]["from"], "context_reference", "{r2}");
    // The planner already made it standalone: nothing is added.
    w.will(ask_doc("What was expenditure in April?"));
    w.say("c1", "And what about that in April?").await;
    assert_eq!(w.asked().last().unwrap()["question"], "What was expenditure in April?");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_referent_with_no_antecedent_or_no_single_one_is_asked_about_and_nothing_is_forwarded() {
    let w = World::start().await;
    w.will(ask_doc("By how much did it change?"));
    let r = w.say("c1", "By how much did it change?").await;
    assert_eq!((r["turn"]["status"].as_str(), r["answer_status"].as_str()), (Some("needs_clarification"), Some("clarification_required")), "{r}");
    assert!(w.asked().is_empty(), "no question reached the engine");
    assert_eq!(r["model_calls"], 1);

    // After one resolved fact, "the other" has nothing to be the other of: it is asked about, listing the fact.
    w.will(ask_doc("What was expenditure in March?"));
    w.say("c2", "What was expenditure in March?").await;
    let before = w.asked().len();
    w.will(ask_doc("And for the other?"));
    let r = w.say("c2", "And for the other?").await;
    assert_eq!(r["turn"]["status"], "needs_clarification", "{r}");
    assert!(r["turn"]["answer"].as_str().unwrap().contains("What was expenditure in March?"), "{r}");
    assert_eq!(w.asked().len(), before);
}

#[tokio::test(flavor = "multi_thread")]
async fn the_turn_status_is_never_more_favourable_than_the_engine_outcome() {
    let w = World::start().await;
    for (i, (outcome, status, answer_status)) in [
        ("complete", "answered", "complete"),
        ("partial", "answered", "partial"),
        // A guard text the engine returns as a cited answer: it classifies it insufficient, so the turn is not answered.
        ("insufficient_evidence", "abstained", "insufficient_evidence"),
        ("unsupported_operation", "abstained", "unsupported_operation"),
        ("clarification_required", "needs_clarification", "clarification_required"),
    ].into_iter().enumerate() {
        let q = format!("What is the rent? [outcome={outcome}]");
        w.will(ask_doc(&q));
        let conv = format!("o{i}");
        let r = w.say(&conv, &q).await;
        assert_eq!((r["turn"]["status"].as_str(), r["answer_status"].as_str(), r["turn"]["outcome"].as_str()), (Some(status), Some(answer_status), Some(answer_status)), "{outcome}: {r}");
        // The stored conversation shows the same pair, and an answered turn never carries a non-answer outcome.
        let (_, c) = w.http("GET", &format!("/v1/kernel/conversations/{conv}"), None).await;
        let t = &c["turns"][0];
        assert_eq!((t["status"].as_str(), t["outcome"].as_str()), (Some(status), Some(answer_status)), "{c}");
        if t["status"] == "answered" {
            assert!(matches!(t["outcome"].as_str(), Some("complete" | "partial")));
        }
        if status != "answered" {
            // A non-answer binds no figure for later turns to lean on.
            assert!(t["thread"]["facts"][0]["value"].is_null(), "{t}");
        }
    }
}
