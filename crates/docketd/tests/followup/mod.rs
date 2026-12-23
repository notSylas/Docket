//! The closed answer status on `/v1/kernel/turns`, version-bound follow-ups on the live path, and cancellation leaving no
//! running action behind. Scripted model and scratch worker only: no model runs.

use super::*;

fn followup(r: &Value) -> &Value {
    &r["envelope"]["followup"]
}

fn ids(v: &Value) -> Vec<&str> {
    v.as_array().unwrap().iter().map(|x| x["action_id"].as_str().unwrap()).collect()
}

#[tokio::test(flavor = "multi_thread")]
async fn the_reply_carries_the_closed_answer_status() {
    let w = World::start().await;
    w.will(ask_doc("What was expenditure in March?"));
    let r = w.say("c1", "What was expenditure in March?").await;
    assert_eq!((r["answer_status"].as_str(), r["envelope"]["outcome"].as_str(), r["turn"]["outcome"].as_str()), (Some("complete"), Some("complete"), Some("complete")));

    // The worker's own outcome passes through: a partial or unsupported answer is never reported as complete.
    let r = w.say("c1", "slow rent question that explodes").await;
    assert_ne!(r["answer_status"], "complete", "{r}");

    // A calculation that did not run (figures with no source) is a clarification, not a result.
    w.will(calc("111 + 222"));
    let r = w.say("c2", "what is the total of those figures?").await;
    assert_eq!((r["turn"]["status"].as_str(), r["answer_status"].as_str()), (Some("needs_clarification"), Some("clarification_required")), "{r}");

    // The calculator's own result is complete; a figure the model merely wrote out is not.
    let r = w.say("c3", "what is 0.1 plus 0.2?").await;
    assert_eq!(r["answer_status"], "complete");
    w.will(reply("The total comes to 300."));
    let r = w.say("c4", "what is the total of the bill?").await;
    assert_eq!((r["turn"]["status"].as_str(), r["answer_status"].as_str()), (Some("answered"), Some("partial")), "{r}");

    // A stored conversation shows the same status.
    let (_, c) = w.http("GET", "/v1/kernel/conversations/c4", None).await;
    assert_eq!(c["turns"][0]["outcome"], "partial");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_march_april_difference_revised_report_sequence_binds_versions() {
    let w = World::start().await;
    w.will(ask_doc("What was expenditure in March?"));
    let r1 = w.say("c1", "expenditure in March?").await;
    assert!(r1["turn"]["answer"].as_str().unwrap().contains("8,000"), "{r1}");
    assert!(followup(&r1)["bound"].as_array().unwrap().is_empty());
    let a1 = r1["turn"]["action"]["id"].as_str().unwrap().to_string();

    w.will(ask_doc("What was expenditure in April?"));
    let r2 = w.say("c1", "And April?").await;
    assert!(r2["turn"]["answer"].as_str().unwrap().contains("6,500"), "{r2}");
    // The measure (expenditure) and the document carry over; the period is the one asked for.
    assert_eq!(w.asked().last().unwrap()["question"], "What was expenditure in April?");
    assert_eq!(ids(&followup(&r2)["bound"]), [a1.as_str()]);
    assert_eq!(followup(&r2)["bound"][0]["version_id"], "v_sales");
    let a2 = r2["turn"]["action"]["id"].as_str().unwrap().to_string();

    w.will(calc("8000 - 6500"));
    let r3 = w.say("c1", "What is the difference?").await;
    assert_eq!(r3["turn"]["answer"], "8000 - 6500 = 1500 INR", "{r3}");
    assert_eq!(r3["answer_status"], "complete");
    assert_eq!(r3["turn"]["action"]["derived_from"], json!([a1, a2]));
    assert_eq!(ids(&followup(&r3)["bound"]), [a1.as_str(), a2.as_str()]);
    let a3 = r3["turn"]["action"]["id"].as_str().unwrap().to_string();

    // "Use the revised report instead": version 2 replaces version 1.
    std::fs::write(w.dir.path().join("gone_v_sales"), "").unwrap();
    std::fs::write(w.dir.path().join("revised"), "").unwrap();
    w.will(ask_doc("What was expenditure in March?"));
    let r4 = w.say("c1", "Use the revised report instead.").await;
    let answer = r4["turn"]["answer"].as_str().unwrap();
    assert!(answer.contains("8,500") && !answer.contains("8,000"), "{r4}");
    assert_eq!(r4["turn"]["action"]["evidence"][0]["version_id"], "v_sales2");
    // Nothing from version 1 was carried in: the model was shown none of the old figures, and each drop is recorded.
    let shown = w.model_calls().last().unwrap().to_string();
    assert!(!shown.contains("8,000") && !shown.contains("6,500") && !shown.contains("1500"), "{shown}");
    let f = followup(&r4);
    assert!(f["bound"].as_array().unwrap().is_empty());
    assert_eq!(ids(&f["dropped"]), [a1.as_str(), a2.as_str(), a3.as_str()]);
    assert_eq!((f["dropped"][0]["reason"].as_str(), f["dropped"][0]["replaced_by"].as_str()), (Some("superseded_by_new_version"), Some("v_sales2")));
    assert_eq!(f["dropped"][2]["reason"], "derived_from_dropped");

    // The revised figures are what a later follow-up leans on, and the old difference never returns.
    w.will(ask_doc("What was expenditure in April?"));
    let r5 = w.say("c1", "And April?").await;
    assert!(r5["turn"]["answer"].as_str().unwrap().contains("6,000"), "{r5}");
    assert_eq!(ids(&followup(&r5)["bound"]), [r4["turn"]["action"]["id"].as_str().unwrap()]);
    let (_, c) = w.http("GET", "/v1/kernel/conversations/c1", None).await;
    assert_eq!(c["turns"].as_array().unwrap().iter().map(|t| t["revoked"].as_bool().unwrap_or(false)).collect::<Vec<_>>(), [true, true, true, false, false]);
}

#[tokio::test(flavor = "multi_thread")]
async fn evidence_outside_the_clients_selection_is_not_carried_into_a_follow_up() {
    let w = World::start().await;
    w.will(ask_doc("What was expenditure in March?"));
    let r1 = w.say("c1", "expenditure in March?").await;
    let a1 = r1["turn"]["action"]["id"].as_str().unwrap().to_string();

    // The client now selects only the lease: the sales figures are not authorised for this turn.
    w.will(ask_doc("How much is the rent?"));
    let r2 = w.say_with(json!({"conversation_id": "c1", "utterance": "and the rent?", "documents": ["doc_lease"]})).await;
    assert!(r2["turn"]["answer"].as_str().unwrap().contains("42,000"), "{r2}");
    let f = followup(&r2);
    assert!(f["bound"].as_array().unwrap().is_empty());
    assert_eq!((ids(&f["dropped"]), f["dropped"][0]["reason"].as_str()), (vec![a1.as_str()], Some("version_not_in_scope")));
    let shown = w.model_calls().last().unwrap().to_string();
    assert!(!shown.contains("8,000"), "{shown}");
    // Not revoked: with the selection lifted it is usable again.
    w.will(ask_doc("What was expenditure in April?"));
    let r3 = w.say("c1", "And April?").await;
    assert_eq!(ids(&followup(&r3)["bound"]), [a1.as_str(), r2["turn"]["action"]["id"].as_str().unwrap()]);
}

#[tokio::test(flavor = "multi_thread")]
async fn a_cancelled_turn_never_leaves_a_running_action() {
    let w = Arc::new(World::start().await);
    w.will(ask_doc("slow rent question"));
    let pending = { let w = w.clone(); tokio::spawn(async move { w.say_with(json!({"conversation_id": "c1", "request_id": "r1", "utterance": "slow rent question"})).await }) };
    dispatched(&w, 1).await;
    // The document work is running now: the action is recorded and in flight.
    let (_, c) = w.http("GET", "/v1/kernel/conversations/c1", None).await;
    assert_eq!(c["turns"][0]["status"], "running");
    let (_, c) = w.http("POST", "/v1/kernel/cancel", Some(json!({"scope": "task", "request_id": "r1"}))).await;
    assert_eq!(c["matched"], 1);
    let r = pending.await.unwrap();
    assert_eq!((r["turn"]["status"].as_str(), r["answer_status"].as_str()), (Some("cancelled"), Some("cancelled")), "{r}");

    for _ in 0..2 {
        let (_, c) = w.http("GET", "/v1/kernel/conversations/c1", None).await;
        for t in c["turns"].as_array().unwrap() {
            assert_ne!(t["status"], "running", "{c}");
            assert!(t["action"].is_null() || t["action"]["status"] != "running", "{c}");
        }
        assert_eq!(c["turns"][0]["action"]["status"], "cancelled");
        assert_eq!(c["turns"][0]["outcome"], "cancelled");
        tokio::time::sleep(Duration::from_millis(300)).await;
    }
    // Nor does it survive a restart as something still running.
    let stored = std::fs::read_to_string(w.dir.path().join("kernel/conversations/c1.json")).unwrap();
    assert!(!stored.contains("\"running\""), "{stored}");
}
