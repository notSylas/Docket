//! Everyday requests: replies seen while they are written, long replies, what was just said, timers and greetings.

use super::*;

async fn resolver() -> World {
    World::start_config(None, false, None, None, false, None, None, true).await
}

fn chat(text: &str) -> Value {
    json!({"gist": "talk", "goal": "chat", "item": "", "property": "", "replaces": false, "text": text, "value": ""})
}

/// The events of a streamed turn, in order, with their data.
async fn streamed(w: &World, body: Value) -> Vec<(String, Value)> {
    let (s, body) = (w.sock.clone(), body.to_string());
    let text = tokio::task::spawn_blocking(move || {
        client::request(
            &s,
            "POST",
            "/v1/kernel/turns",
            &[("Content-Type", "application/json")],
            Some(body.as_bytes()),
            Some(T),
        )
        .unwrap()
        .text()
        .unwrap()
    })
    .await
    .unwrap();
    text.lines()
        .filter_map(|l| l.strip_prefix("data: "))
        .map(|d| {
            let v: Value = serde_json::from_str(d).unwrap();
            (v["event"].as_str().unwrap().to_string(), v)
        })
        .collect()
}

fn drafts(events: &[(String, Value)]) -> Vec<&str> {
    events
        .iter()
        .filter(|(e, _)| e == "draft")
        .map(|(_, v)| v["text"].as_str().unwrap())
        .collect()
}

#[tokio::test(flavor = "multi_thread")]
async fn a_chat_reply_is_seen_sentence_by_sentence_only_when_asked_for() {
    let w = resolver().await;
    let answer = "Bread rises because yeast makes gas. The dough traps it. Heat then sets it.";
    w.will(chat(answer));
    let events = streamed(&w, json!({"conversation_id": "c1", "utterance": "Why does bread rise?", "stream": true, "drafts": true})).await;
    let seen = drafts(&events);
    assert_eq!(
        seen.first(),
        Some(&"Bread rises because yeast makes gas."),
        "{events:?}"
    );
    assert!(seen.len() >= 2 && answer.starts_with(seen.last().unwrap()));
    let result = &events.last().unwrap().1;
    assert_eq!(result["turn"]["answer"], answer);

    w.will(chat(answer));
    let events = streamed(
        &w,
        json!({"conversation_id": "c2", "utterance": "Why does bread rise?", "stream": true}),
    )
    .await;
    assert!(drafts(&events).is_empty(), "{events:?}");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_draft_is_withdrawn_when_it_claims_a_change() {
    let w = resolver().await;
    w.will(chat(
        "Here is a thought. I have sent the email to Sam. Anything else?",
    ));
    let events = streamed(&w, json!({"conversation_id": "c1", "utterance": "What do you think?", "stream": true, "drafts": true})).await;
    assert_eq!(drafts(&events), ["Here is a thought.", ""], "{events:?}");
    let answer = events.last().unwrap().1["turn"]["answer"]
        .as_str()
        .unwrap()
        .to_string();
    assert!(!answer.contains("I have sent"), "{answer}");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_reply_that_does_not_fit_the_goal_is_written_on_its_own_and_remembered() {
    let w = resolver().await;
    w.will(json!(r#"{"gist":"a plan","goal":"chat","item":"","property":"","replaces":false,"text":"Day one: start"#));
    let plan = format!(
        "{}Day thirty: rest.",
        "Day one: walk for a while and note how it felt. ".repeat(60)
    );
    w.will(json!(plan.clone()));
    let r = w.say("c1", "Give me a long walking plan").await;
    assert_eq!(
        (
            r["turn"]["status"].as_str(),
            r["turn"]["answer"].as_str(),
            r["model_calls"].as_u64()
        ),
        (Some("answered"), Some(plan.as_str()), Some(2)),
        "{r}"
    );
    let calls = w.model_calls();
    assert!(calls[1]["format"].is_null());
    assert_eq!(calls[1]["options"]["num_predict"], 2048);

    // The next request is read with that reply nearly whole, so its end can be asked about.
    w.will(chat("On day thirty you rest."));
    w.say("c1", "What did you say about the last day?").await;
    let seen = w.model_calls()[2]["messages"][1]["content"]
        .as_str()
        .unwrap()
        .to_string();
    assert!(seen.matches("note how it felt").count() > 40, "{seen}");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_greeting_and_a_timer_need_no_model() {
    let w = resolver().await;
    let r = w.say("c1", "Hello!").await;
    assert_eq!(
        (r["model_calls"].as_u64(), r["turn"]["answer"].as_str()),
        (Some(0), Some("Hello. What can I do for you?")),
        "{r}"
    );

    let r = w.say("c2", "Set a timer for 10 minutes").await;
    let answer = r["turn"]["answer"].as_str().unwrap();
    assert!(
        r["model_calls"] == 0 && answer.contains("Your timer for 10 minutes is up"),
        "{r}"
    );
    // It waits to be confirmed like any reminder.
    assert!(answer.contains("schedule it"), "{answer}");

    let r = w.say("c3", "Wake me up at 7 am").await;
    assert!(
        r["turn"]["answer"].as_str().unwrap().contains("Alarm"),
        "{r}"
    );
    let r = w.say("c4", "Set an alarm for 7").await;
    assert_eq!(r["turn"]["status"], "needs_clarification", "{r}");
}

#[tokio::test(flavor = "multi_thread")]
async fn yes_after_did_you_mean_that_runs_what_was_heard() {
    let w = resolver().await;
    w.will(chat("Ask me anything."));
    w.say("c1", "Can we talk about building?").await;
    let r = w.say_with(json!({"conversation_id": "c1", "utterance": "timber.", "channel": "voice", "heard": {"raw": "timber.", "confidence": 0.3}})).await;
    assert_eq!(r["turn"]["status"], "needs_clarification", "{r}");
    w.will(chat("Timber is wood prepared for building."));
    let r = w.say("c1", "Yes.").await;
    assert_eq!(
        (r["turn"]["original"].as_str(), r["turn"]["answer"].as_str()),
        (Some("Yes."), Some("Timber is wood prepared for building.")),
        "{r}"
    );
    let sent = &w.model_calls()[1]["messages"][2]["content"];
    assert_eq!(sent, "timber.");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_spoken_question_keeps_to_the_ticked_documents_and_conversations_can_be_found_and_named()
{
    let w = World::start().await;
    w.will(ask_doc("How much is the rent?"));
    w.say_with(
        json!({"conversation_id": "c1", "utterance": "How much is the rent?", "documents": ["d1"]}),
    )
    .await;
    w.will(ask_doc("When is it due?"));
    let r = w.say_with(json!({"conversation_id": "c1", "utterance": "When is the rent due?", "channel": "voice"})).await;
    assert_eq!(r["envelope"]["scope"]["document_ids"], json!(["d1"]), "{r}");

    // Unticking holds at once, before anything is typed.
    let (code, v) = w
        .http(
            "POST",
            "/v1/kernel/conversations/c1/scope",
            Some(json!({"documents": []})),
        )
        .await;
    assert_eq!(code, 200, "{v}");
    w.will(ask_doc("Who is the landlord?"));
    let r = w.say_with(json!({"conversation_id": "c1", "utterance": "Who is the landlord?", "channel": "voice"})).await;
    assert!(r["envelope"]["scope"]["document_ids"].is_null(), "{r}");

    let (code, v) = w
        .http(
            "POST",
            "/v1/kernel/conversations/c1/rename",
            Some(json!({"title": "The lease"})),
        )
        .await;
    assert_eq!(
        (code, v["conversations"][0]["title"].as_str()),
        (200, Some("The lease")),
        "{v}"
    );
    for (q, found) in [("the%20lease", 1), ("landlord", 1), ("zebra", 0)] {
        let (_, v) = w
            .http("GET", &format!("/v1/kernel/conversations?q={q}"), None)
            .await;
        assert_eq!(
            v["conversations"].as_array().unwrap().len(),
            found,
            "{q}: {v}"
        );
    }
    let (code, _) = w
        .http(
            "POST",
            "/v1/kernel/conversations/none/rename",
            Some(json!({"title": "x"})),
        )
        .await;
    assert_eq!(code, 404);
}
