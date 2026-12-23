//! Documents outside the client's selection never reach the planner, a reply, a clarification or the engine's scope.
//! Scripted model (every request captured) and scratch worker; no model runs.

use super::*;

const MARKER: &str = "ZZ-SECRET-MARKER-7741";

fn secret(w: &World) {
    std::fs::write(w.dir.path().join("secret"), "").unwrap();
}

/// Everything any model was shown, as one string.
fn shown(w: &World) -> String {
    w.model_calls().iter().map(|c| c.to_string()).collect::<Vec<_>>().join("\n")
}

fn clean(w: &World, replies: &[&Value]) {
    let s = shown(w);
    assert!(!s.contains(MARKER) && !s.contains("SCADA-export") && !s.contains("_Draft"), "a model was shown an unselected document: {s}");
    for r in replies {
        let r = r.to_string();
        assert!(!r.contains(MARKER) && !r.contains("SCADA-export") && !r.contains("_Draft"), "a reply carries an unselected document: {r}");
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn a_selection_bounds_the_names_the_planner_sees() {
    let w = World::start().await;
    secret(&w);
    w.will(ask_doc("How much is the rent?"));
    let r = w.say_with(json!({"conversation_id": "c1", "utterance": "How much is the rent?", "documents": ["doc_lease"]})).await;
    assert!(r["turn"]["answer"].as_str().unwrap().contains("42,000"), "{r}");
    clean(&w, &[&r]);
    // The authorised name is still offered.
    assert!(shown(&w).contains("Orchard-Lease.pdf"));
    assert_eq!(w.asked().last().unwrap()["scope"]["documents"], json!(["doc_lease"]));
}

#[tokio::test(flavor = "multi_thread")]
async fn no_selection_keeps_the_whole_library_as_before() {
    let w = World::start().await;
    secret(&w);
    w.will(ask_doc("How much is the rent?"));
    let r = w.say("c1", "How much is the rent?").await;
    assert!(r["turn"]["answer"].as_str().unwrap().contains("42,000"), "{r}");
    assert!(shown(&w).contains("SCADA-export"), "an unscoped client still sees the whole library");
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
    assert!(r1["turn"]["answer"].as_str().unwrap().contains("77"), "{r1}");
    let before = w.model_calls().len();
    // Turn two selects the lease only: nothing about the export may be offered to the planner.
    w.will(ask_doc("How much is the rent?"));
    let r2 = w.say_with(json!({"conversation_id": "c1", "utterance": "and the rent?", "documents": ["doc_lease"]})).await;
    assert!(r2["turn"]["answer"].as_str().unwrap().contains("42,000"), "{r2}");
    let later: String = w.model_calls()[before..].iter().map(|c| c.to_string()).collect();
    assert!(!later.contains("SCADA") && !later.contains("scada") && !later.contains(MARKER) && !later.contains("77 units"), "{later}");
    assert!(!r2.to_string().contains(MARKER), "{r2}");
}

#[tokio::test(flavor = "multi_thread")]
async fn the_library_listing_shows_only_the_selection() {
    let w = World::start().await;
    secret(&w);
    w.will(json!({"action": "documents.list", "relation": "new", "arguments": {}}));
    let r = w.say_with(json!({"conversation_id": "c1", "utterance": "which documents do I have?", "documents": ["doc_lease"]})).await;
    let said = r["turn"]["answer"].as_str().unwrap();
    assert!(said.contains("Orchard-Lease.pdf") && !said.contains("Kiln") && !said.contains(MARKER), "{r}");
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
    assert!(r1["turn"]["answer"].as_str().unwrap().contains("Kiln-Sales_Revised.xlsx"), "{r1}");
    // The remembered version question and the switch both stay inside the selection.
    w.will(ask_doc("What was the expenditure in April?"));
    let r2 = w.say_with(json!({"conversation_id": "c1", "utterance": "And April?", "documents": sel})).await;
    let r3 = w.say_with(json!({"conversation_id": "c1", "utterance": "Use the revised report instead.", "documents": sel})).await;
    assert!(r3["turn"]["answer"].as_str().unwrap().contains("12,900"), "{r3}");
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
    w.will(named("What was the scada reading in ZZ-SECRET-MARKER-7741-SCADA-export.xlsx?"));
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
