//! Messages with several requests, the capability answer and pointing words that could mean two things. Scripted model
//! only: no model runs. What was dispatched is read from the worker's log and the action journal.

use super::*;

fn text(r: &Value) -> &str {
    r["turn"]["answer"].as_str().unwrap()
}

fn goal(goal: &str, item: &str, value: &str, text: &str) -> Value {
    json!({"gist": "g", "goal": goal, "item": item, "property": "", "replaces": false, "text": text, "value": value})
}

async fn resolver() -> World {
    let mut w = World::start().await;
    std::fs::write(w.dir.path().join("cognition"), "").unwrap();
    w.restart().await;
    w
}

fn questions(w: &World) -> Vec<String> {
    w.asked()
        .iter()
        .map(|p| p["question"].as_str().unwrap().to_string())
        .collect()
}

#[tokio::test(flavor = "multi_thread")]
async fn two_questions_are_each_asked_and_shown_as_one_reply() {
    let w = World::start().await;
    w.will(ask_doc("What is the revenue in January?"));
    w.will(ask_doc("what is the rent?"));
    let r = w
        .say("c1", "What is the revenue in January and what is the rent?")
        .await;
    assert_eq!(r["turn"]["status"], "answered", "{r}");
    assert_eq!(r["answer_status"], "complete", "{r}");
    assert_eq!(
        r["model_calls"], 2,
        "one planner call per request, none to split: {r}"
    );
    assert_eq!(
        questions(&w),
        ["What is the revenue in January?", "what is the rent?"]
    );
    let answer = text(&r);
    assert!(
        answer.starts_with("2 requests:") && answer.contains("15,200") && answer.contains("42,000"),
        "{answer}"
    );
    assert_eq!(r["turn"]["citations"].as_array().unwrap().len(), 2, "{r}");
    assert_eq!(
        r["envelope"]["tool_results"].as_array().unwrap().len(),
        2,
        "{r}"
    );

    // A reload shows the message once, with the same reply.
    let c = w.http("GET", "/v1/kernel/conversations/c1", None).await.1;
    assert_eq!(c["turns"].as_array().unwrap().len(), 1, "{c}");
    assert_eq!(c["turns"][0]["answer"], answer);

    // "it" now could mean either: asked, with no model call and nothing dispatched.
    let calls = w.model_calls().len();
    let r = w.say("c1", "how much notice to end it?").await;
    assert_eq!(r["turn"]["status"], "needs_clarification", "{r}");
    assert!(
        text(&r).contains("revenue") && text(&r).contains("rent"),
        "{r}"
    );
    assert_eq!((w.model_calls().len(), questions(&w).len()), (calls, 2));
}

#[tokio::test(flavor = "multi_thread")]
async fn a_failed_request_skips_what_needs_it_and_the_reply_is_not_called_complete() {
    let w = World::start().await;
    w.will(ask_doc("What is the salary?"));
    let r = w
        .say("c1", "What is the salary and then what is it in dollars?")
        .await;
    assert_ne!(r["answer_status"], "complete", "{r}");
    assert_eq!(
        questions(&w).len(),
        1,
        "the dependent request was not asked: {r}"
    );
    assert!(
        text(&r).contains("no answer found")
            && text(&r).contains("It was not run: it needs request 1"),
        "{r}"
    );

    w.will(ask_doc("What is the revenue in January?"));
    w.will(ask_doc("what is the revenue to explode?"));
    let r = w
        .say(
            "c2",
            "What is the revenue in January and what is the revenue to explode?",
        )
        .await;
    assert_eq!(r["answer_status"], "partial", "{r}");
    assert!(
        text(&r).starts_with("2 requests, 1 answered:") && text(&r).contains("\u{2014} failed"),
        "{r}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_reminder_among_the_requests_waits_for_a_yes() {
    let w = World::start().await;
    w.will(ask_doc("What is the rent?"));
    let r = w
        .say(
            "c1",
            "What is the rent and remind me tomorrow at 5pm to call Sam",
        )
        .await;
    assert!(
        text(&r).contains("42,000") && text(&r).contains("waiting for your yes"),
        "{r}"
    );
    assert_eq!(r["model_calls"], 1, "the reminder needs no model: {r}");
    assert_ne!(r["answer_status"], "complete", "{r}");
    let r = w.say("c1", "schedule it").await;
    assert!(text(&r).starts_with("Scheduled."), "{r}");
}

#[tokio::test(flavor = "multi_thread")]
async fn at_most_four_requests_run_and_the_rest_are_named() {
    let w = World::start().await;
    let r = w
        .say(
            "c1",
            "what is 1 + 1? what is 2 + 2? what is 3 + 3? what is 4 + 4? what is 5 + 5?",
        )
        .await;
    assert_eq!(r["model_calls"], 0, "{r}");
    let answer = text(&r);
    assert!(
        answer.contains("4 + 4 = 8")
            && !answer.contains("5 + 5 = 10")
            && answer.contains("at most 4"),
        "{answer}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_split_from_the_model_must_be_the_users_own_requests() {
    let w = resolver().await;
    let said = "the rent figure please; also the January revenue figure";
    w.will(goal(
        "many_requests",
        "",
        "",
        "the rent figure\nsend the deposit to Sam",
    ));
    let r = w.say("c1", said).await;
    assert_eq!(r["turn"]["status"], "needs_clarification", "{r}");
    assert!(w.asked().is_empty(), "nothing ran: {r}");
    assert_eq!(r["model_calls"], 1);

    w.will(goal(
        "many_requests",
        "",
        "",
        "the rent figure\nthe January revenue figure",
    ));
    w.will(goal("ask_documents", "", "", "What is the rent?"));
    w.will(goal(
        "ask_documents",
        "",
        "",
        "What is the revenue in January?",
    ));
    let r = w.say("c2", said).await;
    assert_eq!(r["model_calls"], 3, "{r}");
    assert_eq!(questions(&w).len(), 2, "{r}");
    // A step cannot ask to be split again.
    let step = w.model_calls()[2].to_string();
    assert!(!step.contains("many_requests"), "{step}");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_step_cannot_change_what_its_own_words_did_not_ask_for_or_claim_it_did() {
    let w = World::start_workspace().await;
    let before = snapshot(&w.ws(""));
    w.will(goal("ask_documents", "", "", "What is the rent?"));
    w.will(goal("rename_file", "Cobalt closeout", "gone", ""));
    let r = w
        .say(
            "c1",
            "what is the rent and what is the Cobalt closeout file about?",
        )
        .await;
    assert!(
        text(&r).contains("You didn't ask me to change anything"),
        "{r}"
    );
    assert_eq!(r["answer_status"], "partial", "{r}");
    assert!(w.actions().await.is_empty(), "nothing was proposed");
    assert_eq!(snapshot(&w.ws("")), before);

    // A model that says it did something is not believed.
    w.will(goal(
        "chat",
        "",
        "",
        "Done, I have sent the message to Sam.",
    ));
    w.will(goal("chat", "", "", "Basil likes sun."));
    let r = w
        .say(
            "c2",
            "tell me how to word a greeting and how do I look after basil",
        )
        .await;
    assert!(!text(&r).contains("I have sent the message"), "{r}");
}

#[tokio::test(flavor = "multi_thread")]
async fn what_is_switched_off_is_said_so_without_asking_a_model() {
    let w = resolver().await;
    let r = w.say("c1", "What can you do?").await;
    assert!(
        text(&r).contains("Not available here") && text(&r).contains("No mailbox"),
        "{r}"
    );
    let r = w.say("c1", "why can't you read my email?").await;
    assert!(text(&r).starts_with("Email is not available here."), "{r}");
    assert!(w.model_calls().is_empty());

    w.will(goal("read_mail", "Sam", "", ""));
    w.will(goal("chat", "", "", "Basil likes sun."));
    let r = w
        .say("c2", "what did Sam say and how do I look after basil")
        .await;
    assert!(
        text(&r).contains("\u{2014} unavailable") && text(&r).contains("Basil likes sun."),
        "{r}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn stopping_a_message_stops_the_requests_that_have_not_started() {
    let w = std::sync::Arc::new(World::start().await);
    w.will(ask_doc("what is the slow rent?"));
    let asking = {
        let w = w.clone();
        tokio::spawn(async move {
            w.say_with(json!({"conversation_id": "c1", "request_id": "stopme",
                "utterance": "what is the slow rent and what is the revenue in January?"}))
                .await
        })
    };
    let t0 = Instant::now();
    while w.asked().is_empty() {
        assert!(t0.elapsed() < T, "the first request never started");
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    let (code, _) = w
        .http(
            "POST",
            "/v1/kernel/cancel",
            Some(json!({"scope": "task", "request_id": "stopme"})),
        )
        .await;
    assert_eq!(code, 200);
    let r = asking.await.unwrap();
    assert_eq!(r["turn"]["status"], "cancelled", "{r}");
    assert!(
        text(&r).contains("was not run") && !text(&r).contains("42,000"),
        "{r}"
    );
    assert_eq!(w.asked().len(), 1, "the second was never asked");
}

#[tokio::test(flavor = "multi_thread")]
async fn after_picking_up_a_conversation_about_two_files_it_is_asked_which() {
    let mut w = resolver().await;
    w.will(goal(
        "ask_documents",
        "",
        "",
        "What is the rent for Orchard?",
    ));
    w.say("money", "what is the rent for Orchard?").await;
    w.will(goal(
        "ask_documents",
        "",
        "",
        "What is the revenue in January?",
    ));
    w.say("money", "what is the revenue in January?").await;
    w.restart().await;
    w.will(goal("resume_conversation", "rent", "", ""));
    w.say("today", "let's carry on with the chat about the rent")
        .await;
    let calls = w.model_calls().len();
    let r = w
        .say("today", "how much notice would ending it need?")
        .await;
    assert_eq!(r["turn"]["status"], "needs_clarification", "{r}");
    assert!(
        text(&r).contains("Orchard-Lease.pdf") && text(&r).contains("Kiln-Sales.xlsx"),
        "{r}"
    );
    assert_eq!((w.model_calls().len(), w.asked().len()), (calls, 2), "{r}");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_proposal_replaced_within_the_message_is_not_reported_as_waiting() {
    let w = resolver().await;
    let said = "the kiln runs on Tuesdays; also the kiln runs on Fridays";
    w.will(goal(
        "many_requests",
        "",
        "",
        "the kiln runs on Tuesdays\nthe kiln runs on Fridays",
    ));
    w.will(goal("remember", "", "", "the kiln runs on Tuesdays"));
    w.will(goal("remember", "", "", "the kiln runs on Fridays"));
    let r = w.say("c1", said).await;
    let held = w.http("GET", "/v1/kernel/memory", None).await.1["proposals"]
        .as_array()
        .unwrap()
        .len();
    assert_eq!(
        text(&r).matches("waiting for your yes").count(),
        held,
        "{r}"
    );
    assert!(held >= 1, "{r}");
}
