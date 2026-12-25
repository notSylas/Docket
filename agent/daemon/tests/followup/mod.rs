//! The closed answer status on `/v1/kernel/turns`, version-bound follow-ups on the live path, and cancellation leaving no
//! running action behind. Scripted model and scratch worker only: no model runs.

use super::*;

fn followup(r: &Value) -> &Value {
    &r["envelope"]["followup"]
}

fn ids(v: &Value) -> Vec<&str> {
    v.as_array()
        .unwrap()
        .iter()
        .map(|x| x["action_id"].as_str().unwrap())
        .collect()
}

#[tokio::test(flavor = "multi_thread")]
async fn the_reply_carries_the_closed_answer_status() {
    let w = World::start().await;
    w.will(ask_doc("What was expenditure in March?"));
    let r = w.say("c1", "What was expenditure in March?").await;
    assert_eq!(
        (
            r["answer_status"].as_str(),
            r["envelope"]["outcome"].as_str(),
            r["turn"]["outcome"].as_str()
        ),
        (Some("complete"), Some("complete"), Some("complete"))
    );

    // The worker's own outcome passes through: a partial or unsupported answer is never reported as complete.
    let r = w.say("c1", "slow rent question that explodes").await;
    assert_ne!(r["answer_status"], "complete", "{r}");

    // A calculation that did not run (figures with no source) is a clarification, not a result.
    w.will(calc("111 + 222"));
    let r = w.say("c2", "what is the total of those figures?").await;
    assert_eq!(
        (r["turn"]["status"].as_str(), r["answer_status"].as_str()),
        (Some("needs_clarification"), Some("clarification_required")),
        "{r}"
    );

    // The calculator's own result is complete; a figure the model merely wrote out is not.
    let r = w.say("c3", "what is 0.1 plus 0.2?").await;
    assert_eq!(r["answer_status"], "complete");
    w.will(reply("The total comes to 300."));
    let r = w.say("c4", "what is the total of the bill?").await;
    assert_eq!(
        (r["turn"]["status"].as_str(), r["answer_status"].as_str()),
        (Some("answered"), Some("partial")),
        "{r}"
    );

    // A stored conversation shows the same status.
    let (_, c) = w.http("GET", "/v1/kernel/conversations/c4", None).await;
    assert_eq!(c["turns"][0]["outcome"], "partial");
}

#[tokio::test(flavor = "multi_thread")]
async fn a_march_april_difference_revised_report_sequence_binds_versions() {
    let w = World::start().await;
    w.will(ask_doc("What was expenditure in March?"));
    let r1 = w.say("c1", "expenditure in March?").await;
    assert!(
        r1["turn"]["answer"].as_str().unwrap().contains("8,000"),
        "{r1}"
    );
    assert!(followup(&r1)["bound"].as_array().unwrap().is_empty());
    let a1 = r1["turn"]["action"]["id"].as_str().unwrap().to_string();

    w.will(ask_doc("What was expenditure in April?"));
    let r2 = w.say("c1", "And April?").await;
    assert!(
        r2["turn"]["answer"].as_str().unwrap().contains("6,500"),
        "{r2}"
    );
    // The measure (expenditure) and the document carry over; the period is the one asked for.
    assert_eq!(
        w.asked().last().unwrap()["question"],
        "What was expenditure in April?"
    );
    assert_eq!(ids(&followup(&r2)["bound"]), [a1.as_str()]);
    assert_eq!(followup(&r2)["bound"][0]["version_id"], "v_sales");
    let a2 = r2["turn"]["action"]["id"].as_str().unwrap().to_string();

    // Read by code from the two figures the earlier turns resolved: the planner is not asked.
    let planned = w.model_calls().len();
    let r3 = w.say("c1", "What is the difference?").await;
    assert_eq!(
        (w.model_calls().len(), r3["model_calls"].as_u64()),
        (planned, Some(0))
    );
    // Labelled operands, unit, direction and sources: never a bare expression.
    let said = r3["turn"]["answer"].as_str().unwrap();
    assert!(
        said.contains("8000 - 6500 = 1500 INR")
            && said.contains("March")
            && said.contains("April")
            && said.contains("April minus March it is -1500 INR")
            && said.contains("Kiln-Sales.xlsx"),
        "{r3}"
    );
    assert!(
        !r3["turn"]["citations"].as_array().unwrap().is_empty(),
        "{r3}"
    );
    assert_eq!(r3["answer_status"], "complete");
    assert_eq!(r3["turn"]["action"]["derived_from"], json!([a1, a2]));
    assert_eq!(ids(&followup(&r3)["bound"]), [a1.as_str(), a2.as_str()]);
    let a3 = r3["turn"]["action"]["id"].as_str().unwrap().to_string();

    // "Use the revised report instead": version 2 replaces version 1.
    std::fs::write(w.dir.path().join("gone_v_sales"), "").unwrap();
    std::fs::write(w.dir.path().join("revised"), "").unwrap();
    let r4 = w.say("c1", "Use the revised report instead.").await;
    let answer = r4["turn"]["answer"].as_str().unwrap();
    assert!(
        answer.contains("8,500") && answer.contains("6,000") && answer.contains("2500"),
        "{r4}"
    );
    assert!(
        !answer.contains("8,000") && !answer.contains("6,500") && !answer.contains("1500"),
        "{r4}"
    );
    assert_eq!(
        r4["turn"]["action"]["evidence"][0]["version_id"],
        "v_sales2"
    );
    // Nothing from version 1 was carried in: the planner was not asked at all, and each drop is recorded.
    assert_eq!(
        (w.model_calls().len(), r4["model_calls"].as_u64()),
        (planned, Some(0))
    );
    let f = followup(&r4);
    assert!(f["bound"].as_array().unwrap().is_empty());
    assert_eq!(ids(&f["dropped"]), [a1.as_str(), a2.as_str(), a3.as_str()]);
    assert_eq!(
        (
            f["dropped"][0]["reason"].as_str(),
            f["dropped"][0]["replaced_by"].as_str()
        ),
        (Some("superseded_by_new_version"), Some("v_sales2"))
    );
    // The difference now carries its operands' own evidence, so it is dropped for the same reason as they are.
    assert_eq!(f["dropped"][2]["reason"], "superseded_by_new_version");

    // The revised figures are what a later follow-up leans on, and the old difference never returns.
    w.will(ask_doc("What was expenditure in April?"));
    let r5 = w.say("c1", "And April?").await;
    let shown = w.model_calls().last().unwrap().to_string();
    assert!(
        !shown.contains("8,000") && !shown.contains("6,500") && !shown.contains("1500"),
        "{shown}"
    );
    assert!(
        r5["turn"]["answer"].as_str().unwrap().contains("6,000"),
        "{r5}"
    );
    assert_eq!(
        ids(&followup(&r5)["bound"]),
        [r4["turn"]["action"]["id"].as_str().unwrap()]
    );
    let (_, c) = w.http("GET", "/v1/kernel/conversations/c1", None).await;
    assert_eq!(
        c["turns"]
            .as_array()
            .unwrap()
            .iter()
            .map(|t| t["revoked"].as_bool().unwrap_or(false))
            .collect::<Vec<_>>(),
        [true, true, true, false, false]
    );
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
    assert!(
        r2["turn"]["answer"].as_str().unwrap().contains("42,000"),
        "{r2}"
    );
    let f = followup(&r2);
    assert!(f["bound"].as_array().unwrap().is_empty());
    assert_eq!(
        (ids(&f["dropped"]), f["dropped"][0]["reason"].as_str()),
        (vec![a1.as_str()], Some("version_not_in_scope"))
    );
    let shown = w.model_calls().last().unwrap().to_string();
    assert!(!shown.contains("8,000"), "{shown}");
    // Not revoked: with the selection lifted it is usable again.
    w.will(ask_doc("What was expenditure in April?"));
    let r3 = w.say("c1", "And April?").await;
    assert_eq!(
        ids(&followup(&r3)["bound"]),
        [a1.as_str(), r2["turn"]["action"]["id"].as_str().unwrap()]
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_cancelled_turn_never_leaves_a_running_action() {
    let w = Arc::new(World::start().await);
    w.will(ask_doc("slow rent question"));
    let pending = {
        let w = w.clone();
        tokio::spawn(async move {
            w.say_with(json!({"conversation_id": "c1", "request_id": "r1", "utterance": "slow rent question"})).await
        })
    };
    dispatched(&w, 1).await;
    // The document work is running now: the action is recorded and in flight.
    let (_, c) = w.http("GET", "/v1/kernel/conversations/c1", None).await;
    assert_eq!(c["turns"][0]["status"], "running");
    let (_, c) = w
        .http(
            "POST",
            "/v1/kernel/cancel",
            Some(json!({"scope": "task", "request_id": "r1"})),
        )
        .await;
    assert_eq!(c["matched"], 1);
    let r = pending.await.unwrap();
    assert_eq!(
        (r["turn"]["status"].as_str(), r["answer_status"].as_str()),
        (Some("cancelled"), Some("cancelled")),
        "{r}"
    );

    for _ in 0..2 {
        let (_, c) = w.http("GET", "/v1/kernel/conversations/c1", None).await;
        for t in c["turns"].as_array().unwrap() {
            assert_ne!(t["status"], "running", "{c}");
            assert!(
                t["action"].is_null() || t["action"]["status"] != "running",
                "{c}"
            );
        }
        assert_eq!(c["turns"][0]["action"]["status"], "cancelled");
        assert_eq!(c["turns"][0]["outcome"], "cancelled");
        tokio::time::sleep(Duration::from_millis(300)).await;
    }
    // Nor does it survive a restart as something still running.
    let stored =
        std::fs::read_to_string(w.dir.path().join("kernel/conversations/c1.json")).unwrap();
    assert!(!stored.contains("\"running\""), "{stored}");
}

// ---- two authorised versions of one report (the real-model sequence), scripted -------------------------------------------

fn two_versions(w: &World) {
    std::fs::write(w.dir.path().join("two_versions"), "").unwrap();
    std::fs::write(w.dir.path().join("count_gen"), "").unwrap();
}

fn scopes(w: &World) -> Vec<Value> {
    w.asked()
        .iter()
        .map(|a| a["scope"]["documents"].clone())
        .collect()
}

fn turns(c: &Value) -> &Vec<Value> {
    c["turns"].as_array().unwrap()
}

#[tokio::test(flavor = "multi_thread")]
async fn the_four_turn_sequence_over_two_authorised_versions_ends_in_the_revised_figures() {
    let w = World::start().await;
    two_versions(&w);
    w.will(ask_doc("What was the expenditure in March?"));
    let r1 = w.say("c1", "What was the expenditure in March?").await;
    // Two versions could answer: the safe abstention, remembered as a pending clarification, never a figure picked by policy.
    // One vocabulary: the engine asked a question, so the turn status says so (never "abstained" beside a clarification outcome).
    assert_eq!(
        (r1["turn"]["status"].as_str(), r1["answer_status"].as_str()),
        (Some("needs_clarification"), Some("clarification_required")),
        "{r1}"
    );
    assert!(
        r1["envelope"]["scope"]["document_ids"]
            .as_array()
            .is_none_or(|d| d.is_empty()),
        "the whole library was read, nothing narrower is claimed: {r1}"
    );
    assert!(
        !r1["turn"]["answer"].as_str().unwrap().contains("12,"),
        "{r1}"
    );
    // Every generation of the turn is counted from the shared counter: the planner's and the engine's.
    assert_eq!(
        (
            r1["model_calls"].as_u64(),
            r1["envelope"]["generations"]["calls_used"].as_u64()
        ),
        (Some(2), Some(2)),
        "{r1}"
    );
    let (_, c) = w.http("GET", "/v1/kernel/conversations/c1", None).await;
    assert_eq!(
        turns(&c)[0]["thread"]["pending"].as_array().unwrap().len(),
        2,
        "{c}"
    );

    w.will(ask_doc("What was the expenditure in April?"));
    let r2 = w.say("c1", "And April?").await;
    // The open version question is remembered: the engine is not asked again, and no version is picked by policy.
    assert_eq!(
        (r2["turn"]["status"].as_str(), r2["answer_status"].as_str()),
        (Some("needs_clarification"), Some("clarification_required")),
        "{r2}"
    );
    assert_eq!(
        w.asked().len(),
        1,
        "the engine was asked once, for March: {r2}"
    );
    assert_eq!(
        (
            r2["model_calls"].as_u64(),
            r2["envelope"]["generations"]["calls_used"].as_u64()
        ),
        (Some(1), Some(1)),
        "the planner only: {r2}"
    );
    assert!(
        r2["turn"]["answer"]
            .as_str()
            .unwrap()
            .contains("Kiln-Sales.xlsx or Kiln-Sales_Revised.xlsx")
            && !r2["turn"]["answer"].as_str().unwrap().contains("12,"),
        "{r2}"
    );
    assert_eq!(
        scopes(&w),
        [Value::Null],
        "an unanswered version question is not settled by policy"
    );

    // "The difference" is read from what the earlier turns resolved, which is nothing yet: no model, no file names.
    let planned = w.model_calls().len();
    let r3 = w.say("c1", "What is the difference?").await;
    assert_eq!(
        (
            r3["turn"]["status"].as_str(),
            r3["answer_status"].as_str(),
            r3["model_calls"].as_u64()
        ),
        (
            Some("needs_clarification"),
            Some("clarification_required"),
            Some(0)
        ),
        "{r3}"
    );
    assert_eq!(w.model_calls().len(), planned);
    assert_eq!(
        w.asked().len(),
        1,
        "nothing was asked of the engine for the difference"
    );
    assert!(
        r3["turn"]["answer"]
            .as_str()
            .unwrap()
            .contains("which version"),
        "{r3}"
    );

    // "Use the revised report instead": the earlier questions are asked again of that version, and the difference with them.
    let r4 = w.say("c1", "Use the revised report instead.").await;
    let answer = r4["turn"]["answer"].as_str().unwrap();
    assert_eq!(
        (r4["turn"]["status"].as_str(), r4["answer_status"].as_str()),
        (Some("answered"), Some("complete")),
        "{r4}"
    );
    assert!(
        answer.contains("12,900")
            && answer.contains("14,950")
            && answer.contains("14950 - 12900 = 2050 INR"),
        "{r4}"
    );
    assert!(
        !answer.contains("12,400") && !answer.contains("15,150"),
        "no figure of the other version: {r4}"
    );
    // Both waiting questions (March and the remembered April) were asked again of the chosen version, and nothing else.
    assert_eq!(
        scopes(&w)[1..],
        [json!(["doc_sales_rev"]), json!(["doc_sales_rev"])]
    );
    assert_eq!(
        w.asked()
            .iter()
            .skip(1)
            .map(|a| a["question"].as_str().unwrap().to_string())
            .collect::<Vec<_>>(),
        [
            "What was the expenditure in March?",
            "What was the expenditure in April?"
        ]
    );
    // The envelope says what happened: the scope read, the turns replaced, and nothing carried over or dropped.
    assert_eq!(
        r4["envelope"]["scope"]["document_ids"],
        json!(["doc_sales_rev"]),
        "{r4}"
    );
    let f4 = followup(&r4);
    assert_eq!(f4["superseded"].as_array().unwrap().len(), 3, "{r4}");
    assert!(
        f4["bound"].as_array().unwrap().is_empty() && f4["dropped"].as_array().unwrap().is_empty(),
        "{r4}"
    );
    assert!(
        r4["turn"]["action"]["evidence"]
            .as_array()
            .unwrap()
            .iter()
            .all(|e| e["version_id"] == "v_sales_rev"),
        "{r4}"
    );
    assert_eq!(
        (
            w.model_calls().len(),
            r4["model_calls"].as_u64(),
            r4["envelope"]["generations"]["calls_used"].as_u64()
        ),
        (planned, Some(2), Some(2)),
        "two engine generations, no planner"
    );
    // The turns it replaces are marked superseded; their ids are on record.
    let (_, c) = w.http("GET", "/v1/kernel/conversations/c1", None).await;
    let by = r4["turn"]["id"].as_str().unwrap();
    assert_eq!(
        turns(&c)
            .iter()
            .take(3)
            .map(|t| t["thread"]["superseded_by"].as_str())
            .collect::<Vec<_>>(),
        [Some(by), Some(by), Some(by)],
        "{c}"
    );

    // The conversation stays on the revised version, and the superseded turns never come back as context.
    w.will(ask_doc("What was the expenditure in April?"));
    let r5 = w.say("c1", "And April?").await;
    assert!(
        r5["turn"]["answer"].as_str().unwrap().contains("14,950"),
        "{r5}"
    );
    assert_eq!(scopes(&w).last().unwrap(), &json!(["doc_sales_rev"]));
    let shown = w.model_calls().last().unwrap().to_string();
    assert!(
        !shown.contains("12,400") && !shown.contains("15,150"),
        "{shown}"
    );
    // "The difference" now is April minus March of the revised report, from the switch turn's resolved figures.
    let r6 = w.say("c1", "What is the difference?").await;
    assert!(
        r6["turn"]["answer"]
            .as_str()
            .unwrap()
            .contains("14950 - 12900 = 2050 INR"),
        "{r6}"
    );
    assert_eq!(
        (r6["answer_status"].as_str(), r6["model_calls"].as_u64()),
        (Some("complete"), Some(0)),
        "{r6}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn an_open_version_question_does_not_hold_back_a_continuation_about_something_else() {
    let w = World::start().await;
    two_versions(&w);
    w.will(ask_doc("What was the expenditure in March?"));
    let r1 = w.say("c1", "What was the expenditure in March?").await;
    assert_eq!(r1["answer_status"], "clarification_required");
    // Same subject: remembered, the engine is not asked. Different subject: the engine is asked.
    w.will(ask_doc("What was the expenditure in April?"));
    let r2 = w.say("c1", "And April?").await;
    assert_eq!(
        (r2["answer_status"].as_str(), w.asked().len()),
        (Some("clarification_required"), 1),
        "{r2}"
    );
    w.will(ask_doc("How much is the rent?"));
    let r3 = w.say("c1", "And the rent?").await;
    assert_eq!(
        w.asked().len(),
        2,
        "the engine was asked about the rent: {r3}"
    );
    assert_eq!(
        w.asked().last().unwrap()["question"],
        "How much is the rent?"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_version_named_in_the_first_question_binds_the_scope_and_the_rest_of_the_conversation() {
    let w = World::start().await;
    two_versions(&w);
    let named = |q: &str| json!({"action": "documents.ask", "relation": "new", "arguments": {"question": q, "document": "Kiln-Sales_Revised.xlsx"}});
    w.will(named("What was the expenditure in March?"));
    let r1 = w
        .say(
            "c1",
            "What was the expenditure in March in Kiln-Sales_Revised.xlsx?",
        )
        .await;
    assert_eq!(
        (r1["turn"]["status"].as_str(), r1["answer_status"].as_str()),
        (Some("answered"), Some("complete")),
        "{r1}"
    );
    assert!(
        r1["turn"]["answer"].as_str().unwrap().contains("12,900"),
        "{r1}"
    );
    // The scope says which version was read; nothing earlier existed to carry or drop.
    assert_eq!(
        r1["envelope"]["scope"]["document_ids"],
        json!(["doc_sales_rev"]),
        "{r1}"
    );
    let f1 = followup(&r1);
    assert!(
        f1["bound"].as_array().unwrap().is_empty()
            && f1["dropped"].as_array().unwrap().is_empty()
            && f1["superseded"].is_null(),
        "{r1}"
    );
    let a1 = r1["turn"]["action"]["id"].as_str().unwrap().to_string();

    // "And April?" stays with the version chosen: the engine is asked about it alone, the first answer is bound.
    w.will(ask_doc("What was the expenditure in April?"));
    let r2 = w.say("c1", "And April?").await;
    assert!(
        r2["turn"]["answer"].as_str().unwrap().contains("14,950"),
        "{r2}"
    );
    assert_eq!(
        r2["envelope"]["scope"]["document_ids"],
        json!(["doc_sales_rev"]),
        "{r2}"
    );
    assert_eq!(ids(&followup(&r2)["bound"]), [a1.as_str()]);
    assert_eq!(followup(&r2)["bound"][0]["version_id"], "v_sales_rev");
    let a2 = r2["turn"]["action"]["id"].as_str().unwrap().to_string();
    assert_eq!(
        scopes(&w),
        [json!(["doc_sales_rev"]), json!(["doc_sales_rev"])]
    );

    let planned = w.model_calls().len();
    let r3 = w.say("c1", "What is the difference?").await;
    assert!(
        r3["turn"]["answer"]
            .as_str()
            .unwrap()
            .contains("14950 - 12900 = 2050 INR")
            && r3["turn"]["answer"]
                .as_str()
                .unwrap()
                .contains("April minus March"),
        "{r3}"
    );
    assert_eq!(
        (r3["answer_status"].as_str(), w.model_calls().len()),
        (Some("complete"), planned),
        "{r3}"
    );
    assert_eq!(ids(&followup(&r3)["bound"]), [a1.as_str(), a2.as_str()]);

    // A later choice of the other version replaces all three: scope, supersession and figures say so, and nothing of the revised one stays.
    let r4 = w.say("c1", "Actually use the original report").await;
    let answer = r4["turn"]["answer"].as_str().unwrap();
    assert!(
        answer.contains("12,400")
            && answer.contains("15,150")
            && answer.contains("15150 - 12400 = 2750 INR")
            && !answer.contains("12,900"),
        "{r4}"
    );
    assert_eq!(
        r4["envelope"]["scope"]["document_ids"],
        json!(["doc_sales"]),
        "{r4}"
    );
    let f4 = followup(&r4);
    assert_eq!(
        f4["superseded"]
            .as_array()
            .unwrap()
            .iter()
            .map(|x| x["turn_id"].as_str().unwrap())
            .collect::<Vec<_>>(),
        turns(&w.http("GET", "/v1/kernel/conversations/c1", None).await.1)
            .iter()
            .take(3)
            .map(|t| t["id"].as_str().unwrap())
            .collect::<Vec<_>>(),
        "{r4}"
    );
    assert!(
        r4["turn"]["action"]["evidence"]
            .as_array()
            .unwrap()
            .iter()
            .all(|e| e["version_id"] == "v_sales_orig"),
        "{r4}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_reply_naming_the_version_resolves_the_remembered_clarification_and_a_vague_one_does_not()
{
    let w = World::start().await;
    two_versions(&w);
    w.will(ask_doc("What was the expenditure in March?"));
    w.say("c1", "What was the expenditure in March?").await;
    // Not saying which version leaves the abstention exactly as it was: no engine call, no figure.
    let r = w.say("c1", "Use the other one instead.").await;
    assert_eq!(
        (
            r["turn"]["status"].as_str(),
            r["answer_status"].as_str(),
            w.asked().len()
        ),
        (
            Some("needs_clarification"),
            Some("clarification_required"),
            1
        ),
        "{r}"
    );
    assert!(
        r["turn"]["answer"]
            .as_str()
            .unwrap()
            .contains("Kiln-Sales.xlsx or Kiln-Sales_Revised.xlsx"),
        "{r}"
    );
    // The reply that names it settles the question that was waiting, with no planner call.
    let planned = w.model_calls().len();
    let r = w.say("c1", "the revised one").await;
    assert_eq!(
        (
            r["turn"]["status"].as_str(),
            r["answer_status"].as_str(),
            w.model_calls().len()
        ),
        (Some("answered"), Some("complete"), planned),
        "{r}"
    );
    assert!(
        r["turn"]["answer"]
            .as_str()
            .unwrap()
            .contains("Expenditure in March was 12,900"),
        "{r}"
    );
    assert_eq!(
        w.asked().last().unwrap()["question"],
        "What was the expenditure in March?"
    );
    // Another switch, to the original: bound to that version, nothing of the revised one kept.
    let r = w.say("c1", "Actually use the original report").await;
    let answer = r["turn"]["answer"].as_str().unwrap();
    assert!(
        answer.contains("12,400") && !answer.contains("12,900"),
        "{r}"
    );
    assert_eq!(scopes(&w).last().unwrap(), &json!(["doc_sales"]));
    // A bare "revised" with nothing pending is not a switch: it goes to the ordinary path.
    let w2 = World::start().await;
    w2.will(reply("Sure."));
    let r = w2.say("c1", "the revised one").await;
    assert_eq!(
        (r["turn"]["grounding"].as_str(), w2.asked().len()),
        (Some("model"), 0),
        "{r}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_scope_switch_is_read_the_same_through_the_semantic_resolver() {
    let w = World::start_workspace().await;
    two_versions(&w);
    w.will(want(
        "ask_documents",
        "",
        "",
        "What was the expenditure in March?",
    ));
    let r = w.say("c1", "What was the expenditure in March?").await;
    assert_eq!(r["answer_status"], "clarification_required", "{r}");
    w.will(want(
        "ask_documents",
        "",
        "",
        "What was the expenditure in April?",
    ));
    w.say("c1", "And April?").await;
    let planned = w.model_calls().len();
    let r = w.say("c1", "What is the difference?").await;
    assert_eq!(
        (r["answer_status"].as_str(), w.model_calls().len()),
        (Some("clarification_required"), planned),
        "{r}"
    );
    let r = w.say("c1", "Use the revised report instead.").await;
    assert!(
        r["turn"]["answer"]
            .as_str()
            .unwrap()
            .contains("14950 - 12900 = 2050 INR"),
        "{r}"
    );
    // the second question asked again of the revised file is read with the first, and with no figure from the other one
    let again = w.asked().last().unwrap().clone();
    assert_eq!(
        again["history"][0]["question"], "What was the expenditure in March?",
        "{again}"
    );
    assert!(!again["history"].to_string().contains("12,400"), "{again}");
    assert_eq!(w.model_calls().len(), planned);
}

#[tokio::test(flavor = "multi_thread")]
async fn a_calculator_with_nothing_to_calculate_is_refused_with_a_precise_status() {
    let w = World::start().await;
    w.will(calc(" "));
    let r = w.say("c1", "what is the total of the bill?").await;
    assert_eq!(
        (r["turn"]["status"].as_str(), r["answer_status"].as_str()),
        (Some("needs_clarification"), Some("clarification_required")),
        "{r}"
    );
    assert!(r["turn"]["action"].is_null(), "no tool was dispatched: {r}");
    // Present but not arithmetic: an operation this assistant does not have, not a broken service.
    w.will(calc("revised report minus original"));
    let r = w
        .say("c1", "what is the gap between the two reports?")
        .await;
    assert_eq!(
        (r["turn"]["status"].as_str(), r["answer_status"].as_str()),
        (Some("abstained"), Some("unsupported_operation")),
        "{r}"
    );
    assert!(r["turn"]["action"].is_null(), "{r}");
}

#[tokio::test(flavor = "multi_thread")]
async fn only_an_engine_failure_is_labelled_an_infrastructure_failure() {
    let w = World::start().await;
    w.will(ask_doc("a question the engine rejects: badparams"));
    let r = w
        .say("c1", "a question the engine rejects: badparams")
        .await;
    assert_eq!(
        (r["turn"]["status"].as_str(), r["answer_status"].as_str()),
        (Some("abstained"), Some("unsupported_operation")),
        "{r}"
    );
    w.will(ask_doc("a question about an empty library: nocontent"));
    let r = w
        .say("c1", "a question about an empty library: nocontent")
        .await;
    assert_eq!(
        (r["turn"]["status"].as_str(), r["answer_status"].as_str()),
        (Some("abstained"), Some("insufficient_evidence")),
        "{r}"
    );
    w.will(ask_doc("a rent question that explodes"));
    let r = w.say("c1", "a rent question that explodes").await;
    assert_eq!(
        (r["turn"]["status"].as_str(), r["answer_status"].as_str()),
        (Some("failed"), Some("infrastructure_failure")),
        "{r}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn the_envelope_counts_every_generation_of_the_turn_from_the_shared_counter() {
    let w = World::start().await;
    std::fs::write(w.dir.path().join("count_gen"), "").unwrap();
    w.will(ask_doc("What was expenditure in March?"));
    let r = w.say("c1", "expenditure in March?").await;
    // One planner call and one engine call, both on the one counter file.
    assert_eq!(
        (
            r["model_calls"].as_u64(),
            r["envelope"]["generations"]["calls_used"].as_u64()
        ),
        (Some(2), Some(2)),
        "{r}"
    );
    let lines = std::fs::read_to_string(w.dir.path().join("generations.jsonl")).unwrap();
    assert_eq!(lines.lines().count(), 2, "{lines}");
    // A turn that asks nothing of any model counts none.
    let r = w.say("c1", "what is 0.1 plus 0.2?").await;
    assert_eq!(r["envelope"]["generations"]["calls_used"], 0);
}

#[tokio::test(flavor = "multi_thread")]
async fn figures_from_table_form_answers_are_carried_as_typed_values_for_the_difference_and_a_pronoun_follow_up(
) {
    let w = World::start().await;
    std::fs::write(w.dir.path().join("table_form"), "").unwrap();
    w.will(ask_doc("What was expenditure in March?"));
    let r1 = w.say("c1", "expenditure in March?").await;
    // The answer text holds several numbers (a caption, a period range, a year); the typed figure is the engine's own.
    assert!(
        r1["turn"]["answer"]
            .as_str()
            .unwrap()
            .contains("Computed by Docket"),
        "{r1}"
    );
    let (_, conv) = w.http("GET", "/v1/kernel/conversations/c1", None).await;
    assert_eq!(
        turns(&conv)[0]["thread"]["facts"][0]["value"],
        json!({"number": "8000", "unit": "rupees"}),
        "{conv}"
    );

    // A pronoun follow-up forwards the earlier question; its own table-form answer is carried the same way.
    w.will(ask_doc("By how much did it change?"));
    w.say("c1", "By how much did it change?").await;
    let (_, conv) = w.http("GET", "/v1/kernel/conversations/c1", None).await;
    assert!(
        !turns(&conv)[1]["thread"]["facts"][0]["value"].is_null(),
        "{conv}"
    );

    w.will(ask_doc("What was expenditure in April?"));
    w.say("c1", "And April?").await;
    let planned = w.model_calls().len();
    let r3 = w.say("c1", "What is the difference?").await;
    assert!(
        r3["turn"]["answer"]
            .as_str()
            .unwrap()
            .contains("8000 - 6500 = 1500 rupees"),
        "{r3}"
    );
    assert_eq!(
        (r3["answer_status"].as_str(), w.model_calls().len()),
        (Some("complete"), planned),
        "{r3}"
    );

    // A prose answer with no typed value still resolves through its single stated figure, as before.
    let w = World::start().await;
    w.will(ask_doc("What was expenditure in March?"));
    w.say("c2", "expenditure in March?").await;
    let (_, conv) = w.http("GET", "/v1/kernel/conversations/c2", None).await;
    assert_eq!(
        turns(&conv)[0]["thread"]["facts"][0]["value"]["number"],
        "8000",
        "single-figure prose still resolves: {conv}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn three_figures_of_one_measure_make_a_bare_difference_ask_which_two_and_a_named_pair_is_then_not_guessed(
) {
    let w = World::start().await;
    for (q, say) in [
        ("What was expenditure in March?", "expenditure in March?"),
        ("What was expenditure in April?", "And April?"),
        ("What was expenditure in May?", "And May?"),
    ] {
        w.will(ask_doc(q));
        w.say("c1", say).await;
    }
    let planned = w.model_calls().len();
    let r = w.say("c1", "How much higher is it?").await;
    let answer = r["turn"]["answer"].as_str().unwrap();
    assert!(
        answer.contains("Which two do you mean?")
            && answer.contains("March")
            && answer.contains("April")
            && answer.contains("May"),
        "{r}"
    );
    assert_eq!(
        (r["turn"]["status"].as_str(), w.model_calls().len()),
        (Some("needs_clarification"), planned),
        "{r}"
    );
    assert!(
        !answer.contains(" = "),
        "no figure is computed from a guessed pair: {answer}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_kernel_turn_carries_the_workers_opt_in_trace_only_when_the_daemon_opted_in_and_the_worker_sent_one(
) {
    let mut w = World::start().await;
    w.will(ask_doc("What was expenditure in March?"));
    let r = w.say("c1", "expenditure in March?").await;
    assert!(
        r["turn"].get("diagnostic_trace").is_none(),
        "no trace unless the worker produced one: {r}"
    );
    // A worker that produces a trace under a daemon that has not opted in: nothing reaches the client, the task result or the store.
    std::fs::write(w.dir.path().join("trace"), "").unwrap();
    w.will(ask_doc("What was expenditure in April?"));
    let r = w.say("c1", "And April?").await;
    assert!(
        r["turn"].get("diagnostic_trace").is_none(),
        "the daemon did not opt in: {r}"
    );
    // Opted in (`DOCKET_DIAG_TRACE=1`, here the config flag the test sets before the restart): the trace is passed on.
    std::fs::write(w.dir.path().join("diag_trace"), "").unwrap();
    w.restart().await;
    w.will(ask_doc("What was expenditure in April?"));
    let r = w.say("c2", "expenditure in April?").await;
    assert_eq!(
        r["turn"]["diagnostic_trace"],
        json!({"schema": 1, "evidence_selected": []}),
        "{r}"
    );
    let (_, conv) = w.http("GET", "/v1/kernel/conversations/c2", None).await;
    assert!(
        turns(&conv)[0].get("diagnostic_trace").is_none(),
        "a trace is never stored with the conversation"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn an_oversized_trace_is_cut_to_a_stub_that_says_so() {
    let mut w = World::start().await;
    for f in ["trace", "trace_big", "diag_trace"] {
        std::fs::write(w.dir.path().join(f), "").unwrap();
    }
    w.restart().await;
    w.will(ask_doc("What was expenditure in March?"));
    let r = w.say("c1", "expenditure in March?").await;
    let t = &r["turn"]["diagnostic_trace"];
    assert_eq!(t["truncated"], true, "{t}");
    assert!(
        t["bytes"].as_u64().unwrap() > 200_000 && r.to_string().len() < 70_000,
        "the filler must not travel: {} bytes",
        r.to_string().len()
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn naming_a_file_once_does_not_hide_the_others_from_the_next_question() {
    let w = World::start().await;
    w.will(json!({"action": "documents.ask", "relation": "new", "arguments": {"question": "How much is the rent in the Orchard lease?", "document": "Orchard-Lease"}}));
    w.say("c1", "How much is the rent in the Orchard lease?")
        .await;
    // An elliptical follow-up stays with it; a question that stands on its own searches everything.
    w.will(ask_doc("And the deposit?"));
    w.say("c1", "And the deposit?").await;
    w.will(ask_doc("When are flour invoices payable to Millstone?"));
    w.say("c1", "When are flour invoices payable to Millstone?")
        .await;
    assert_eq!(
        scopes(&w),
        [json!(["doc_lease"]), json!(["doc_lease"]), Value::Null]
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_partial_answer_keeps_what_the_engine_said_was_missing() {
    let w = World::start().await;
    let q = "How much is the rent? [outcome=partial] [violations=figure_withheld] [coverage]";
    w.will(ask_doc(q));
    w.say("c1", q).await;
    let (_, c) = w.http("GET", "/v1/kernel/conversations/c1", None).await;
    let t = &c["turns"][0];
    assert_eq!(t["outcome"], "partial", "{t}");
    assert_eq!(t["citation_violations"], json!(["figure_withheld"]));
    assert_eq!(t["warning_codes"], json!(["no_citations"]));
    assert_eq!(t["abstention_reason"], "INSUFFICIENT_SUPPORT");
    assert_eq!(t["completeness"]["documents"][0]["status"], "incomplete");
}
