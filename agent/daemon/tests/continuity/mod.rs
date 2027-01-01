//! Continuity and reach of the resolver, as the launchers run it (cognition on): follow-ups and earlier conversations
//! after a restart, what was heard aloud, and reading a page. Scripted model only: no model runs.

use super::*;

/// The resolver without a workspace, with any other flags, in a service started again over the same files.
async fn resolver(flags: &[&str]) -> World {
    let mut w = World::start().await;
    for f in ["cognition"].iter().chain(flags) {
        std::fs::write(w.dir.path().join(f), "").unwrap();
    }
    w.restart().await;
    w
}

fn goal(goal: &str, item: &str, text: &str) -> Value {
    json!({"gist": "", "goal": goal, "item": item, "property": "", "replaces": false, "text": text, "value": ""})
}

fn context_of(call: &Value) -> String {
    call["messages"][1]["content"].as_str().unwrap().to_string()
}

#[tokio::test(flavor = "multi_thread")]
async fn an_earlier_conversation_is_picked_up_after_a_restart_and_followed_up() {
    let mut w = resolver(&[]).await;
    w.will(goal("chat", "", "Lisbon in May is mild and quiet."));
    w.say("trip", "I am planning a holiday in Lisbon").await;
    w.will(goal("chat", "", "Basil likes sun and little water."));
    w.say("garden", "how do I look after basil").await;
    w.restart().await;

    w.will(goal("resume_conversation", "Lisbon holiday", ""));
    let r = w.say("today", "let's carry on with the Lisbon chat").await;
    let answer = text(&r);
    assert!(
        answer.contains("planning a holiday in Lisbon") && answer.contains("mild and quiet"),
        "{r}"
    );
    assert!(!answer.contains("Basil"), "{r}");

    // The next turn is given the earlier conversation as what was said before.
    w.will(goal("chat", "", "Pack a light jacket."));
    w.say("today", "what should I pack?").await;
    let seen = context_of(w.model_calls().last().unwrap());
    let carried = r#""user":"I am planning a holiday in Lisbon""#;
    assert!(seen.contains(carried), "{seen}");
    assert!(!seen.contains("basil"), "{seen}");

    // Deleted means no longer carried. The quotation the user was shown here stays part of this conversation.
    w.http("DELETE", "/v1/kernel/conversations/trip", None)
        .await;
    w.will(goal("chat", "", "All right."));
    w.say("today", "and shoes?").await;
    let seen = context_of(w.model_calls().last().unwrap());
    assert!(!seen.contains(carried), "{seen}");

    w.will(goal("resume_conversation", "quantum physics", ""));
    let r = w
        .say("other", "continue our talk about quantum physics")
        .await;
    assert!(text(&r).contains("can't find"), "{r}");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_follow_up_after_a_restart_still_sees_the_conversation_and_what_was_cut_off() {
    let mut w = resolver(&[]).await;
    w.will(goal(
        "chat",
        "",
        "First boil water. Then add salt. Then add pasta.",
    ));
    let r = w.say("cook", "how do I cook pasta").await;
    let request = r["turn"]["request_id"].as_str().unwrap().to_string();
    let (status, _) = w
        .http(
            "POST",
            "/v1/kernel/turns/heard",
            Some(json!({"conversation_id": "cook", "request_id": request, "spoken": "First boil water.", "completed": false})),
        )
        .await;
    assert_eq!(status, 200);
    let (status, _) = w
        .http(
            "POST",
            "/v1/kernel/turns/heard",
            Some(json!({"conversation_id": "cook", "request_id": "nope", "spoken": "x", "completed": true})),
        )
        .await;
    assert_eq!(status, 404);
    w.restart().await;
    w.will(goal("chat", "", "Next, the salt."));
    w.say("cook", "carry on").await;
    let seen = context_of(w.model_calls().last().unwrap());
    assert!(
        seen.contains("how do I cook pasta")
            && seen.contains("interrupted")
            && seen.contains("First boil water."),
        "{seen}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_page_is_read_only_with_a_reader_and_only_at_the_address_typed() {
    let w = resolver(&[]).await;
    w.will(goal("chat", "", "I can't open pages."));
    w.say("p0", "read http://127.0.0.1:9/x").await;
    let call = w.model_calls().last().unwrap().to_string();
    assert!(!call.contains("read_address"), "{call}");

    let w = resolver(&["pageread"]).await;
    // A private address: the route reaches the reader's own check, which refuses it before anything starts.
    w.will(goal("read_address", "http://example.com/other", ""));
    let r = w.say("p1", "please read http://127.0.0.1:9/x.").await;
    assert!(w.model_calls()[0].to_string().contains("read_address"));
    assert_eq!(r["turn"]["status"], "denied", "{r}");

    w.will(goal("read_address", "http://example.com/", ""));
    let r = w.say("p2", "read that page about tides").await;
    assert_eq!(r["turn"]["status"], "needs_clarification", "{r}");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_follow_up_straight_after_resuming_stays_with_the_file_that_was_cited() {
    let mut w = resolver(&[]).await;
    // The question that is resumed names only one word of the file, and the resume does not name it at all.
    w.will(goal("ask_documents", "", "What is the rent for Orchard?"));
    let first = w.say("lease", "what is the rent for Orchard?").await;
    let file = first["turn"]["citations"][0]["source_display_name"]
        .as_str()
        .unwrap_or_else(|| panic!("{first}"))
        .to_string();
    assert!(w.asked().pop().unwrap()["scope"].is_null(), "{file}");
    w.restart().await;

    w.will(goal("resume_conversation", "rent", ""));
    w.say("today", "let's carry on with the chat about the rent")
        .await;
    w.will(goal(
        "ask_documents",
        "",
        "How much notice would ending it need?",
    ));
    w.say("today", "how much notice would ending it need?")
        .await;
    assert_eq!(
        w.asked().pop().unwrap()["scope"],
        json!({"documents": ["doc_lease"]}),
        "{file}"
    );

    // A question that points at nothing is not narrowed.
    w.will(goal("resume_conversation", "rent", ""));
    w.say("later", "let's carry on with the chat about the rent")
        .await;
    w.will(goal(
        "ask_documents",
        "",
        "What does the handbook say about leave?",
    ));
    w.say("later", "what does the handbook say about leave?")
        .await;
    assert!(w.asked().pop().unwrap()["scope"].is_null());
}

#[tokio::test(flavor = "multi_thread")]
async fn figures_the_person_never_typed_are_looked_for_in_the_documents() {
    let w = resolver(&[]).await;
    let mut wanted = goal("calculate", "", "");
    wanted["value"] = json!("min(deposit 2900, fee 3200)");
    w.will(wanted);
    let asked = "Which is cheaper, the Orchard deposit or the annual fee?";
    w.say("c1", asked).await;
    assert_eq!(w.asked()[0]["question"], asked);
}
