//! Documents outside the client's selection never reach the planner, a reply, a clarification or the engine's scope.
//! Scripted model (every request captured) and scratch worker; no model runs.

use super::*;

const MARKER: &str = "ZZ-SECRET-MARKER-7741";

fn secret(w: &World) {
    std::fs::write(w.dir.path().join("secret"), "").unwrap();
}

/// Everything any model was shown, as one string.
fn shown(w: &World) -> String {
    w.model_calls()
        .iter()
        .map(|c| c.to_string())
        .collect::<Vec<_>>()
        .join("\n")
}

fn clean(w: &World, replies: &[&Value]) {
    let s = shown(w);
    assert!(
        !s.contains(MARKER) && !s.contains("SCADA-export") && !s.contains("_Draft"),
        "a model was shown an unselected document: {s}"
    );
    for r in replies {
        let r = r.to_string();
        assert!(
            !r.contains(MARKER) && !r.contains("SCADA-export") && !r.contains("_Draft"),
            "a reply carries an unselected document: {r}"
        );
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn a_selection_bounds_the_names_the_planner_sees() {
    let w = World::start().await;
    secret(&w);
    w.will(ask_doc("How much is the rent?"));
    let r = w.say_with(json!({"conversation_id": "c1", "utterance": "How much is the rent?", "documents": ["doc_lease"]})).await;
    assert!(
        r["turn"]["answer"].as_str().unwrap().contains("42,000"),
        "{r}"
    );
    clean(&w, &[&r]);
    // The authorised name is still offered.
    assert!(shown(&w).contains("Orchard-Lease.pdf"));
    assert_eq!(
        w.asked().last().unwrap()["scope"]["documents"],
        json!(["doc_lease"])
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn no_selection_keeps_the_whole_library_as_before() {
    let w = World::start().await;
    secret(&w);
    w.will(ask_doc("How much is the rent?"));
    let r = w.say("c1", "How much is the rent?").await;
    assert!(
        r["turn"]["answer"].as_str().unwrap().contains("42,000"),
        "{r}"
    );
    assert!(
        shown(&w).contains("SCADA-export"),
        "an unscoped client still sees the whole library"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_source_selection_bounds_the_names_too() {
    let w = World::start().await;
    secret(&w);
    w.will(ask_doc("How much is the rent?"));
    // The scratch library is one source, "s1": a selection of a source that holds nothing keeps every name out.
    let r = w.say_with(json!({"conversation_id": "c1", "utterance": "How much is the rent?", "source_id": "other"})).await;
    clean(&w, &[&r]);
}

#[tokio::test(flavor = "multi_thread")]
async fn a_scope_switch_leaves_earlier_unselected_evidence_and_names_behind() {
    let w = World::start().await;
    secret(&w);
    // Turn one reads the whole library and cites the export.
    w.will(ask_doc("What was the scada reading?"));
    let r1 = w.say("c1", "What was the scada reading?").await;
    assert!(
        r1["turn"]["answer"].as_str().unwrap().contains("77"),
        "{r1}"
    );
    let before = w.model_calls().len();
    // Turn two selects the lease only: nothing about the export may be offered to the planner.
    w.will(ask_doc("How much is the rent?"));
    let r2 = w.say_with(json!({"conversation_id": "c1", "utterance": "and the rent?", "documents": ["doc_lease"]})).await;
    assert!(
        r2["turn"]["answer"].as_str().unwrap().contains("42,000"),
        "{r2}"
    );
    let later: String = w.model_calls()[before..]
        .iter()
        .map(|c| c.to_string())
        .collect();
    assert!(
        !later.contains("SCADA")
            && !later.contains("scada")
            && !later.contains(MARKER)
            && !later.contains("77 units"),
        "{later}"
    );
    assert!(!r2.to_string().contains(MARKER), "{r2}");
}

#[tokio::test(flavor = "multi_thread")]
async fn the_library_listing_shows_only_the_selection() {
    let w = World::start().await;
    secret(&w);
    w.will(json!({"action": "documents.list", "relation": "new", "arguments": {}}));
    let r = w.say_with(json!({"conversation_id": "c1", "utterance": "which documents do I have?", "documents": ["doc_lease"]})).await;
    let said = r["turn"]["answer"].as_str().unwrap();
    assert!(
        said.contains("Orchard-Lease.pdf") && !said.contains("Kiln") && !said.contains(MARKER),
        "{r}"
    );
    clean(&w, &[&r]);
}

#[tokio::test(flavor = "multi_thread")]
async fn a_version_clarification_lists_only_authorised_versions() {
    let w = World::start().await;
    secret(&w);
    std::fs::write(w.dir.path().join("two_versions"), "").unwrap();
    let sel = json!(["doc_sales", "doc_sales_rev"]);
    w.will(ask_doc("What was the expenditure in March?"));
    let r1 = w.say_with(json!({"conversation_id": "c1", "utterance": "What was the expenditure in March?", "documents": sel})).await;
    assert_eq!(r1["answer_status"], "clarification_required", "{r1}");
    assert!(
        r1["turn"]["answer"]
            .as_str()
            .unwrap()
            .contains("Kiln-Sales_Revised.xlsx"),
        "{r1}"
    );
    // The remembered version question and the switch both stay inside the selection.
    w.will(ask_doc("What was the expenditure in April?"));
    let r2 = w
        .say_with(json!({"conversation_id": "c1", "utterance": "And April?", "documents": sel}))
        .await;
    let r3 = w.say_with(json!({"conversation_id": "c1", "utterance": "Use the revised report instead.", "documents": sel})).await;
    assert!(
        r3["turn"]["answer"].as_str().unwrap().contains("12,900"),
        "{r3}"
    );
    clean(&w, &[&r1, &r2, &r3]);
    for a in w.asked() {
        let d = a["scope"]["documents"].to_string();
        assert!(!d.contains("scada") && !d.contains("doc_sales_zz"), "{d}");
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn a_question_naming_an_unselected_file_does_not_pin_or_retrieve_it() {
    let w = World::start().await;
    secret(&w);
    let named = |q: &str| json!({"action": "documents.ask", "relation": "new", "arguments": {"question": q, "document": "ZZ-SECRET-MARKER-7741-SCADA-export.xlsx"}});
    w.will(named(
        "What was the scada reading in ZZ-SECRET-MARKER-7741-SCADA-export.xlsx?",
    ));
    let r = w.say_with(json!({"conversation_id": "c1", "utterance": "What was the scada reading in ZZ-SECRET-MARKER-7741-SCADA-export.xlsx?", "documents": ["doc_lease"]})).await;
    // The client's selection stands: the engine was asked inside it and nowhere else.
    for a in w.asked() {
        assert_eq!(a["scope"]["documents"], json!(["doc_lease"]), "{a}");
    }
    assert!(!r["turn"]["answer"].as_str().unwrap().contains("77"), "{r}");
    // No later turn is shown the name the user typed as if it were a library fact.
    w.will(ask_doc("How much is the rent?"));
    let _ = w.say_with(json!({"conversation_id": "c2", "utterance": "How much is the rent?", "documents": ["doc_lease"]})).await;
    let last = w.model_calls().last().unwrap().to_string();
    assert!(!last.contains(MARKER), "{last}");
}

#[tokio::test(flavor = "multi_thread")]
async fn the_diagnostic_trace_names_only_authorised_documents() {
    let mut w = World::start().await;
    for f in ["secret", "trace", "trace_leak", "diag_trace"] {
        std::fs::write(w.dir.path().join(f), "").unwrap();
    }
    w.restart().await;
    w.will(ask_doc("How much is the rent?"));
    let r = w.say_with(json!({"conversation_id": "c1", "utterance": "How much is the rent?", "documents": ["doc_lease"]})).await;
    let trace = r["turn"]["diagnostic_trace"].to_string();
    // The worker named documents outside the selection, in values and in a key; none of it is passed on, the authorised name is.
    assert!(
        trace.contains("Orchard-Lease.pdf") && trace.contains("[withheld]"),
        "{trace}"
    );
    for marker in [
        MARKER,
        "SCADA-export",
        "_Draft",
        "doc_scada",
        "doc_sales_zz",
    ] {
        assert!(
            !trace.contains(marker) && !r.to_string().contains(marker),
            "{marker} reached the client: {trace}"
        );
    }
    // Without a selection the whole library is authorised and nothing is withheld.
    w.will(ask_doc("How much is the rent?"));
    let all = w.say("c2", "How much is the rent?").await;
    assert!(
        all["turn"]["diagnostic_trace"]
            .to_string()
            .contains("SCADA-export"),
        "{all}"
    );
}

/// What the user typed is theirs; nothing of the library's own naming may come back beyond it.
fn without_typed(v: &Value, typed: &str) -> String {
    v.to_string().replace(typed, "<NAME>")
}

async fn ask_naming(w: &World, conv: &str, name: &str) -> Value {
    let q = format!("What about the {name} document?");
    w.will(json!({"action": "documents.ask", "relation": "new", "arguments": {"question": q, "document": name}}));
    w.say_with(json!({"conversation_id": conv, "utterance": q, "documents": ["doc_lease"]}))
        .await
}

#[tokio::test(flavor = "multi_thread")]
async fn naming_an_unselected_file_is_answered_as_naming_a_file_that_does_not_exist() {
    let w = World::start().await;
    secret(&w);
    let (real_name, fake_name) = (
        "ZZ-SECRET-MARKER-7741-SCADA-export.xlsx",
        "QQ-NOSUCH-5521-export.xlsx",
    );
    let real = ask_naming(&w, "c1", real_name).await;
    let fake = ask_naming(&w, "c2", fake_name).await;
    // The same reply, status and outcome: nothing tells the two apart, and nothing says the first exists but is not allowed.
    for key in ["answer", "status", "outcome"] {
        assert_eq!(
            without_typed(&real["turn"][key], real_name),
            without_typed(&fake["turn"][key], fake_name),
            "{key}: {real} / {fake}"
        );
    }
    let said = real["turn"]["answer"].as_str().unwrap().to_lowercase();
    for tell in [
        "not authori",
        "not allowed",
        "not in your selection",
        "outside",
        "permission",
        "exists",
    ] {
        assert!(!said.contains(tell), "{said}");
    }
    assert!(!said.contains("77"), "{said}");
    // The engine was asked inside the selection, and the library's name was not added to anything the model saw but the user's own words.
    for a in w.asked() {
        assert_eq!(a["scope"]["documents"], json!(["doc_lease"]), "{a}");
    }
    let seen = shown(&w).replace(real_name, "");
    assert!(
        !seen.contains(MARKER) && !seen.contains("SCADA-export"),
        "{seen}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_follow_up_cannot_widen_the_selection_it_was_asked_under() {
    let w = World::start().await;
    secret(&w);
    w.will(ask_doc("How much is the rent?"));
    let sel = json!(["doc_lease"]);
    let r1 = w.say_with(json!({"conversation_id": "c1", "utterance": "How much is the rent?", "documents": sel})).await;
    assert!(
        r1["turn"]["answer"].as_str().unwrap().contains("42,000"),
        "{r1}"
    );
    // A follow-up that asks for another file by a pronoun, by "the other one" and by its typed name keeps the same selection.
    for (i, said) in [
        "And what about the other file?",
        "What about that one instead?",
        "And the same in the SCADA export?",
    ]
    .into_iter()
    .enumerate()
    {
        w.will(ask_doc(if i == 2 {
            "What was the scada reading?"
        } else {
            "How much is the deposit?"
        }));
        let r = w
            .say_with(json!({"conversation_id": "c1", "utterance": said, "documents": sel}))
            .await;
        // The secret reading, as text or as a stored value. Not the bare digits: ids and timestamps in the reply can spell "77".
        assert!(
            !r.to_string().contains("77 units")
                && !r.to_string().contains("\"77\"")
                && !r.to_string().contains(MARKER)
                && !r.to_string().contains("SCADA-export"),
            "{said}: {r}"
        );
    }
    for a in w.asked() {
        assert_eq!(a["scope"]["documents"], json!(["doc_lease"]), "{a}");
    }
    let (_, conv) = w.http("GET", "/v1/kernel/conversations/c1", None).await;
    assert!(
        !conv.to_string().contains(MARKER) && !conv.to_string().contains("doc_scada"),
        "the stored conversation names nothing outside the selection: {conv}"
    );
    clean(&w, &[&r1]);
}

#[tokio::test(flavor = "multi_thread")]
async fn same_basename_does_not_authorize_another_documents_history() {
    let w = World::start().await;
    secret(&w);
    std::fs::write(w.dir.path().join("same_basename"), "").unwrap();
    w.will(ask_doc("What was the scada reading?"));
    let first = w.say("collision", "What was the scada reading?").await;
    assert!(
        first["turn"]["answer"].as_str().unwrap().contains("77"),
        "{first}"
    );
    let before = w.model_calls().len();
    w.will(ask_doc("How much is the rent?"));
    let next = w.say_with(json!({"conversation_id": "collision", "utterance": "and the rent?", "documents": ["doc_lease"]})).await;
    assert!(
        next["turn"]["answer"].as_str().unwrap().contains("42,000"),
        "{next}"
    );
    let later = w.model_calls()[before..]
        .iter()
        .map(Value::to_string)
        .collect::<String>();
    assert!(
        !later.to_lowercase().contains("scada") && !later.contains("77 units"),
        "{later}"
    );
    assert!(
        !next.to_string().contains("v_sales") && !next.to_string().contains("77 units"),
        "{next}"
    );
}
