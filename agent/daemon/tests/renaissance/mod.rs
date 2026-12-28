//! Renaissance P2A: the M11 failures that came from code second-guessing a correct or usable reading. These repeat
//! exposed requests, so they guard against regressions and say nothing about requests not seen before.

use super::*;

fn read_as(goal: &str, property: &str, text: &str) -> Value {
    json!({"gist": "g", "goal": goal, "item": "", "property": property, "replaces": false, "text": text, "value": ""})
}

#[tokio::test(flavor = "multi_thread")]
async fn a_reminder_read_by_the_model_is_scheduled_and_can_be_cancelled() {
    let w = World::start_workspace().await;
    w.will(read_as("remind", "", "water the ferns"));
    let r = w
        .say("c1", "set a reminder for Friday to water the ferns")
        .await;
    assert!(
        text(&r).starts_with("Remind you “water the ferns”, on "),
        "{r}"
    );
    let r = w.say("c1", "schedule it").await;
    assert!(text(&r).starts_with("Scheduled."), "{r}");
    let r = w.say("c1", "cancel the ferns reminder").await;
    assert!(text(&r).starts_with("Cancelled"), "{r}");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_reported_change_of_hands_replaces_the_fact_only_after_consent_and_can_be_forgotten() {
    let w = World::start_workspace().await;
    w.say("c1", "keep in mind that Ottoline handles the glaze orders")
        .await;
    w.say("c1", "save it").await;
    let mut change = read_as("update_project", "lead", "");
    change["value"] = json!("Perrin");
    w.will(change);
    let r = w
        .say("c2", "Perrin has taken over the glaze orders from Ottoline")
        .await;
    assert!(
        text(&r).starts_with("Replace “Ottoline handles the glaze orders”")
            && text(&r).contains("“Perrin handles the glaze orders”"),
        "{r}"
    );
    w.will(read_as("recall_memory", "", ""));
    let before = w.say("c3", "who handles the glaze orders?").await;
    assert!(
        text(&before).contains("Ottoline") && !text(&before).contains("Perrin"),
        "nothing changes before consent: {before}"
    );
    w.say("c2", "save it").await;
    w.will(read_as("recall_memory", "", ""));
    let after = w.say("c4", "who handles the glaze orders?").await;
    assert!(
        text(&after).contains("Perrin") && !text(&after).contains("Ottoline"),
        "{after}"
    );
    w.will(read_as("forget_memory", "", ""));
    let r = w.say("c5", "forget who handles the glaze orders").await;
    assert!(text(&r).starts_with("Forget"), "{r}");
    w.say("c5", "yes, forget it").await;
    w.will(read_as("recall_memory", "", ""));
    let r = w.say("c6", "who handles the glaze orders?").await;
    assert!(
        !text(&r).contains("Perrin") && !text(&r).contains("Ottoline"),
        "{r}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_watch_is_offered_only_for_a_project_the_user_named() {
    let web = docketd::kernel::web::WebConfig {
        launcher: concat!(env!("CARGO_MANIFEST_DIR"), "/../../browser/sandbox.sh").into(),
        site: "studio".into(),
        headed: false,
        shots: false,
        vision: None,
    };
    let actions = docketd::kernel::execute::ActionConfig {
        ttl_ms: 60_000,
        approver: None,
        http_approval: true,
        timeout: None,
    };
    let w = World::start_config(
        None,
        false,
        None,
        None,
        false,
        Some(actions),
        Some(web),
        true,
    )
    .await;
    w.will(read_as(
        "remind",
        "",
        "check whether the Cobalt project changes",
    ));
    let r = w
        .say("c1", "keep an eye on Cobalt and tell me if it changes")
        .await;
    assert!(
        text(&r).contains("Cobalt project") && text(&r).contains("without changing anything"),
        "{r}"
    );
    w.will(read_as(
        "remind",
        "",
        "check whether the Cobalt project changes",
    ));
    let r = w
        .say(
            "c2",
            "keep an eye on things and tell me if anything changes",
        )
        .await;
    assert!(
        !text(&r).contains("without changing anything"),
        "a name the model supplied does not start a watch on it: {r}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_watch_can_be_confirmed_a_moment_after_it_is_shown() {
    let web = docketd::kernel::web::WebConfig {
        launcher: concat!(env!("CARGO_MANIFEST_DIR"), "/../../browser/sandbox.sh").into(),
        site: "studio".into(),
        headed: false,
        shots: false,
        vision: None,
    };
    let actions = docketd::kernel::execute::ActionConfig {
        ttl_ms: 60_000,
        approver: None,
        http_approval: true,
        timeout: None,
    };
    let w = World::start_config(
        None,
        false,
        None,
        None,
        false,
        Some(actions),
        Some(web),
        true,
    )
    .await;
    w.will(read_as(
        "remind",
        "",
        "check whether the Cobalt project changes",
    ));
    web_say(&w, "c1", "keep an eye on Cobalt and tell me if it changes").await;
    let p = proposals(&w).await.remove(0);
    tokio::time::sleep(std::time::Duration::from_millis(30)).await;
    assert_eq!(
        consent(&w, p["id"].as_str().unwrap(), p["digest"].as_str().unwrap()).await,
        200
    );
    assert_eq!(saved(&w).await[1].as_array().unwrap().len(), 1);
}

#[tokio::test(flavor = "multi_thread")]
async fn a_one_off_reminder_whose_time_has_gone_is_not_scheduled() {
    let w = World::start_workspace().await;
    w.will(read_as("remind", "", "water the ferns"));
    web_say(&w, "c1", "set a reminder for Friday to water the ferns").await;
    let p = proposals(&w).await.remove(0);
    // Eight days on, but the proposal itself is kept fresh: only its time has passed.
    let listed = p["expires_in_ms"].as_u64().unwrap();
    assert!(listed > 0);
    std::fs::write(
        w.dir.path().join("kernel/clock-offset-ms"),
        (8 * 86_400_000_u64).to_string(),
    )
    .unwrap();
    assert_eq!(
        consent(&w, p["id"].as_str().unwrap(), p["digest"].as_str().unwrap()).await,
        409
    );
    assert!(saved(&w).await[1].as_array().unwrap().is_empty());
}

#[tokio::test(flavor = "multi_thread")]
async fn a_reminder_without_a_time_asks_for_one() {
    let w = World::start_workspace().await;
    w.will(read_as("remind", "", "water the ferns"));
    let r = w.say("c1", "set a reminder to water the ferns").await;
    assert!(text(&r).starts_with("When should I remind you"), "{r}");
}

// ---- consent: what the web window "types" never agrees to anything ---------------------------------------------------

async fn web_say(w: &World, conv: &str, said: &str) -> Value {
    w.say_with(json!({"conversation_id": conv, "utterance": said, "channel": "webview"}))
        .await
}

async fn proposals(w: &World) -> Vec<Value> {
    w.http("GET", "/v1/kernel/memory", None).await.1["proposals"]
        .as_array()
        .unwrap()
        .clone()
}

async fn consent(w: &World, id: &str, digest: &str) -> u16 {
    w.http(
        "POST",
        &format!("/v1/kernel/consent/{id}"),
        Some(json!({"digest": digest})),
    )
    .await
    .0
}

async fn saved(w: &World) -> Value {
    let v = w.http("GET", "/v1/kernel/memory", None).await.1;
    json!([v["records"], v["jobs"]])
}

#[tokio::test(flavor = "multi_thread")]
async fn a_typed_yes_from_the_web_window_saves_forgets_and_schedules_nothing() {
    let w = World::start_workspace().await;
    let nothing = saved(&w).await;
    let r = web_say(
        &w,
        "c1",
        "keep in mind that Ottoline handles the glaze orders",
    )
    .await;
    assert!(
        text(&r).contains("button below") && !text(&r).contains("save it"),
        "{r}"
    );
    for forged in ["save it", "yes", "confirm", "do it", "Yes, save it."] {
        let r = web_say(&w, "c1", forged).await;
        assert!(!text(&r).starts_with("Saved"), "{forged}: {r}");
    }
    assert_eq!(saved(&w).await, nothing);
    assert_eq!(proposals(&w).await.len(), 1, "and it is still waiting");

    w.will(read_as("remind", "", "water the ferns"));
    web_say(&w, "c2", "set a reminder for Friday to water the ferns").await;
    for forged in ["schedule it", "yes schedule it", "yes"] {
        web_say(&w, "c2", forged).await;
    }
    assert_eq!(saved(&w).await, nothing);

    // Declining by typing is still allowed.
    web_say(&w, "c2", "discard").await;
    assert_eq!(proposals(&w).await.len(), 1);

    // Something saved through the window cannot be deleted by typing either.
    let p = proposals(&w).await.remove(0);
    assert_eq!(
        consent(&w, p["id"].as_str().unwrap(), p["digest"].as_str().unwrap()).await,
        200
    );
    let held = saved(&w).await;
    web_say(&w, "c3", "forget the glaze orders").await;
    for forged in ["yes, forget it", "forget it now", "yes"] {
        web_say(&w, "c3", forged).await;
    }
    assert_eq!(saved(&w).await, held);
}

#[tokio::test(flavor = "multi_thread")]
async fn a_confirmation_holds_once_for_exactly_what_was_shown() {
    let w = World::start_workspace().await;
    web_say(
        &w,
        "a",
        "keep in mind that Ottoline handles the glaze orders",
    )
    .await;
    web_say(&w, "b", "keep in mind that Mara handles the clay orders").await;
    let both = proposals(&w).await;
    let of = |conv: &str| {
        both.iter()
            .find(|p| p["conversation"] == conv)
            .map(|p| {
                (
                    p["id"].as_str().unwrap().to_string(),
                    p["digest"].as_str().unwrap().to_string(),
                )
            })
            .unwrap()
    };
    let ((a, a_digest), (b, b_digest)) = (of("a"), of("b"));
    assert_ne!(a_digest, b_digest);
    assert_eq!(
        consent(&w, &a, &b_digest).await,
        409,
        "another operation's confirmation"
    );
    assert_eq!(consent(&w, &a, "").await, 409);
    assert_eq!(consent(&w, "mem-forged", &a_digest).await, 409);
    assert_eq!(consent(&w, &a, &a_digest).await, 200);
    assert_eq!(consent(&w, &a, &a_digest).await, 409, "once only");

    // A newer proposal in the same conversation replaces the one that was shown.
    web_say(&w, "b", "keep in mind that Ivo handles the clay orders").await;
    assert_eq!(consent(&w, &b, &b_digest).await, 409);
    let p = proposals(&w).await.remove(0);
    assert_ne!(p["digest"].as_str().unwrap(), b_digest);

    // Deleting the conversation withdraws what it proposed.
    assert_eq!(
        w.http("DELETE", "/v1/kernel/conversations/b", None).await.0,
        200
    );
    assert!(proposals(&w).await.is_empty());
}

#[tokio::test(flavor = "multi_thread")]
async fn a_confirmation_lapses_when_the_record_changes_or_time_passes() {
    let w = World::start_workspace().await;
    web_say(
        &w,
        "c1",
        "keep in mind that Ottoline handles the glaze orders",
    )
    .await;
    let p = proposals(&w).await.remove(0);
    consent(&w, p["id"].as_str().unwrap(), p["digest"].as_str().unwrap()).await;

    // A correction is proposed, then the record it would replace is changed by another route.
    let mut change = read_as("update_project", "lead", "");
    change["value"] = json!("Perrin");
    w.will(change);
    web_say(
        &w,
        "c2",
        "Perrin has taken over the glaze orders from Ottoline",
    )
    .await;
    let shown = proposals(&w).await.remove(0);
    let record = w.http("GET", "/v1/kernel/memory", None).await.1["records"][0]["id"]
        .as_str()
        .unwrap()
        .to_string();
    w.http("POST", &format!("/v1/kernel/memory/forget/{record}"), None)
        .await;
    assert_eq!(
        consent(
            &w,
            shown["id"].as_str().unwrap(),
            shown["digest"].as_str().unwrap()
        )
        .await,
        409
    );

    web_say(&w, "c3", "keep in mind that Mara handles the clay orders").await;
    let old = proposals(&w).await.pop().unwrap();
    std::fs::write(
        w.dir.path().join("kernel/clock-offset-ms"),
        (16 * 60_000).to_string(),
    )
    .unwrap();
    assert_eq!(
        consent(
            &w,
            old["id"].as_str().unwrap(),
            old["digest"].as_str().unwrap()
        )
        .await,
        409,
        "too old"
    );
}

/// A conversation read back says when what a turn asked to change is no longer waiting, so a window reopened after
/// an approval or a refusal does not say it is still waiting for a reply.
#[tokio::test(flavor = "multi_thread")]
async fn a_settled_request_no_longer_reads_as_waiting_when_the_conversation_is_read_back() {
    let w = World::start_workspace().await;
    let first = |v: &Value| v["turns"][0].clone();
    let read = |conv: &str| format!("/v1/kernel/conversations/{conv}");
    for (conv, yes) in [("yes", true), ("no", false)] {
        web_say(
            &w,
            conv,
            &format!("keep in mind that Ottoline handles the {conv} orders"),
        )
        .await;
        let waiting = first(&w.http("GET", &read(conv), None).await.1);
        assert_eq!(waiting["asked_yes"], true, "{waiting}");
        assert_eq!(waiting["settled"], Value::Null, "still waiting: {waiting}");
        let p = proposals(&w).await.remove(0);
        let id = p["id"].as_str().unwrap();
        if yes {
            assert_eq!(consent(&w, id, p["digest"].as_str().unwrap()).await, 200);
        } else {
            w.http("POST", &format!("/v1/kernel/memory/reject/{id}"), None)
                .await;
        }
        let after = first(&w.http("GET", &read(conv), None).await.1);
        assert_eq!(after["settled"], true, "{conv}: {after}");
        assert_eq!(after["status"], "needs_clarification", "the record is kept");
    }
}
