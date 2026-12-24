//! Arithmetic follow-ups over the figures a conversation resolved: the difference, the change and the percentage change are
//! computed by code from typed, cited facts, with their direction stated; a deictic period ("that quarter") is read from the
//! thread or asked about. Scripted model and scratch worker only: no model runs.

use super::*;

async fn march_april(w: &World, conv: &str) {
    w.will(ask_doc("What was expenditure in March?"));
    w.say(conv, "What was expenditure in March?").await;
    w.will(ask_doc("What was expenditure in April?"));
    w.say(conv, "And April?").await;
}

fn text(r: &Value) -> &str {
    r["turn"]["answer"].as_str().unwrap()
}

#[tokio::test(flavor = "multi_thread")]
async fn a_difference_names_its_operands_unit_direction_and_sources_and_is_never_a_bare_expression()
{
    let w = World::start().await;
    march_april(&w, "c1").await;
    let planned = w.model_calls().len();
    let r = w.say("c1", "What is the difference?").await;
    assert_eq!(
        (
            r["turn"]["status"].as_str(),
            r["answer_status"].as_str(),
            w.model_calls().len()
        ),
        (Some("answered"), Some("complete"), planned),
        "{r}"
    );
    let a = text(&r);
    // both operands with their labels and unit, which one is higher, the convention, and where the figures come from
    for part in [
        "March",
        "April",
        "8000 INR",
        "6500 INR",
        "1500 INR",
        "March is higher than April",
        "April minus March it is -1500 INR",
        "Kiln-Sales.xlsx",
    ] {
        assert!(a.contains(part), "missing {part:?}: {a}");
    }
    assert_ne!(a, "8000 - 6500 = 1500 INR");
    // provenance: the operands' own citations and actions are carried
    assert_eq!(r["turn"]["citations"].as_array().unwrap().len(), 1, "{r}");
    assert_eq!(
        r["turn"]["action"]["derived_from"]
            .as_array()
            .unwrap()
            .len(),
        2,
        "{r}"
    );
    assert!(
        !r["turn"]["action"]["evidence"]
            .as_array()
            .unwrap()
            .is_empty(),
        "{r}"
    );
    assert_eq!(
        r["turn"]["action"]["values"][0],
        json!({"number": "1500", "unit": "INR"}),
        "{r}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_change_is_counted_from_the_first_figure_to_the_second_with_the_sign_and_the_percentage_on_request(
) {
    let w = World::start().await;
    march_april(&w, "c1").await;
    let planned = w.model_calls().len();
    let r = w.say("c1", "By how much did it change?").await;
    assert_eq!(
        (
            r["turn"]["status"].as_str(),
            w.model_calls().len(),
            r["model_calls"].as_u64()
        ),
        (Some("answered"), planned, Some(0)),
        "{r}"
    );
    let a = text(&r);
    assert!(
        a.contains("Change from March to April: 6500 - 8000 = -1500 INR (a decrease)")
            && a.contains("April minus March")
            && a.contains("Kiln-Sales.xlsx"),
        "{a}"
    );
    assert!(!r["turn"]["citations"].as_array().unwrap().is_empty());
    // a bare percent question
    let r = w.say("c1", "What is the percentage change?").await;
    assert!(
        text(&r).contains("Percentage change relative to March: -18.75%"),
        "{r}"
    );
    assert_eq!(
        r["turn"]["action"]["values"][1],
        json!({"number": "-18.75", "unit": "percent"}),
        "{r}"
    );
    // a question that names its own subject is not read as this follow-up
    w.will(ask_doc("How much did expenditure change in May?"));
    let before = w.asked().len();
    w.say("c1", "How much did expenditure change in May?").await;
    assert_eq!(
        w.asked().len(),
        before + 1,
        "it reached the engine as its own question"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_change_between_two_versions_of_one_measure_reads_the_replaced_turn_and_names_both_documents(
) {
    let w = World::start().await;
    std::fs::write(w.dir.path().join("two_versions"), "").unwrap();
    let named = |q: &str, d: &str| json!({"action": "documents.ask", "relation": "new", "arguments": {"question": q, "document": d}});
    w.will(named(
        "What was the expenditure in March?",
        "Kiln-Sales.xlsx",
    ));
    let r1 = w
        .say(
            "c1",
            "What was the expenditure in March in Kiln-Sales.xlsx?",
        )
        .await;
    assert!(text(&r1).contains("12,400"), "{r1}");
    let r2 = w.say("c1", "Use the revised report instead.").await;
    assert!(text(&r2).contains("12,900"), "{r2}");
    let planned = w.model_calls().len();
    let r = w.say("c1", "By how much did it change?").await;
    assert_eq!(
        (r["turn"]["status"].as_str(), w.model_calls().len()),
        (Some("answered"), planned),
        "{r}"
    );
    let a = text(&r);
    assert!(
        a.contains("12900 - 12400 = 500 INR")
            && a.contains("an increase")
            && a.contains("Kiln-Sales.xlsx")
            && a.contains("Kiln-Sales_Revised.xlsx")
            && a.contains("minus"),
        "{a}"
    );
    let versions: Vec<&str> = r["turn"]["action"]["evidence"]
        .as_array()
        .unwrap()
        .iter()
        .map(|e| e["version_id"].as_str().unwrap())
        .collect();
    assert!(
        versions.contains(&"v_sales_orig") && versions.contains(&"v_sales_rev"),
        "{r}"
    );
    // a plain difference between versions is still not computed
    let r = w.say("c1", "What is the difference?").await;
    assert_eq!(r["turn"]["status"], "needs_clarification", "{r}");
}

#[tokio::test(flavor = "multi_thread")]
async fn figures_in_different_units_or_of_different_entities_are_not_compared() {
    // unit: March in rupees, April in dollars
    let w = World::start().await;
    std::fs::write(w.dir.path().join("usd_april"), "").unwrap();
    march_april(&w, "u1").await;
    for q in ["What is the difference?", "By how much did it change?"] {
        let r = w.say("u1", q).await;
        assert_eq!(
            (r["turn"]["status"].as_str(), r["answer_status"].as_str()),
            (Some("needs_clarification"), Some("clarification_required")),
            "{r}"
        );
        assert!(
            text(&r).contains("INR")
                && text(&r).contains("USD")
                && !text(&r).contains("1500")
                && r["turn"]["action"].is_null(),
            "{r}"
        );
    }
    // entity: two branches in the same month
    let w = World::start().await;
    w.will(ask_doc("What was revenue of the north branch in March?"));
    w.say("e1", "What was revenue of the north branch in March?")
        .await;
    w.will(ask_doc("What was revenue of the south branch in March?"));
    w.say("e1", "And the south branch?").await;
    for q in ["What is the difference?", "By how much did it change?"] {
        let r = w.say("e1", q).await;
        assert_eq!(r["turn"]["status"], "needs_clarification", "{r}");
        assert!(
            text(&r).contains("different questions")
                && !text(&r).contains("200")
                && r["turn"]["action"].is_null(),
            "{r}"
        );
    }
    // the positive twin: the same branch in two months compares
    let w = World::start().await;
    w.will(ask_doc("What was revenue of the north branch in March?"));
    w.say("e2", "What was revenue of the north branch in March?")
        .await;
    w.will(ask_doc("What was revenue of the north branch in April?"));
    w.say("e2", "And April?").await;
    let r = w.say("e2", "By how much did it change?").await;
    assert!(
        text(&r).contains("Change from March to April: 560 - 500 = 60 INR (an increase)"),
        "{r}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn a_figure_of_a_withdrawn_or_qualified_turn_is_never_an_operand() {
    let w = World::start().await;
    w.will(ask_doc("What was expenditure in March?"));
    w.say("w1", "What was expenditure in March?").await;
    let q = "What was expenditure in April? [outcome=partial] [violations=numeric_unsupported]";
    w.will(ask_doc(q));
    w.say("w1", q).await;
    for said in ["By how much did it change?", "What is the difference?"] {
        let r = w.say("w1", said).await;
        assert_ne!(r["turn"]["status"], "answered", "{r}");
        assert!(
            !text(&r).contains("42,000")
                && !text(&r).contains("8000 -")
                && r["turn"]["action"].is_null(),
            "{r}"
        );
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn that_quarter_is_read_from_the_one_period_the_thread_resolved_or_asked_about() {
    let w = World::start().await;
    w.will(ask_doc("What were Beverages net sales in Q3 2024?"));
    w.say("q1", "What were Beverages net sales in Q3 2024?")
        .await;
    let share = "What share of the group net sales in that quarter does that represent?";
    w.will(ask_doc(
        "What share of the group net sales in that quarter does Beverages net sales represent?",
    ));
    let r = w.say("q1", share).await;
    let sent = w.asked().last().unwrap()["question"]
        .as_str()
        .unwrap()
        .to_string();
    assert!(
        sent.contains("Q3 2024") && !sent.contains("that quarter"),
        "{sent}"
    );
    assert_eq!(r["turn"]["refers_to"].as_array().unwrap().len(), 1, "{r}");

    // a planner that already dropped the phrase: the resolved period is still stated to the engine
    let w = World::start().await;
    w.will(ask_doc("What were Beverages net sales in Q3?"));
    w.say("q2", "What were Beverages net sales in Q3?").await;
    w.will(ask_doc(
        "What share of the group net sales does Beverages net sales represent?",
    ));
    w.say("q2", share).await;
    let sent = w.asked().last().unwrap()["question"]
        .as_str()
        .unwrap()
        .to_string();
    assert!(sent.contains("the quarter meant is Q3"), "{sent}");

    // two quarters in the thread: asked, nothing forwarded, nothing computed for all of them
    let w = World::start().await;
    w.will(ask_doc("What were Beverages net sales in Q3?"));
    w.say("q3", "What were Beverages net sales in Q3?").await;
    w.will(ask_doc("What were Beverages net sales in Q4?"));
    w.say("q3", "And Q4?").await;
    let before = w.asked().len();
    w.will(ask_doc(
        "What share of the group net sales in that quarter does Beverages net sales represent?",
    ));
    let r = w.say("q3", share).await;
    assert_eq!(
        (r["turn"]["status"].as_str(), w.asked().len()),
        (Some("needs_clarification"), before),
        "{r}"
    );
    assert!(
        text(&r).contains("Q3") && text(&r).contains("Q4") && text(&r).contains("Which quarter"),
        "{r}"
    );

    // no period resolved anywhere in the thread
    let w = World::start().await;
    w.will(ask_doc("How much is the rent?"));
    w.say("q4", "How much is the rent?").await;
    w.will(ask_doc(
        "What share of the group net sales in that quarter does that represent?",
    ));
    let r = w.say("q4", share).await;
    assert_eq!(
        (r["turn"]["status"].as_str(), w.asked().len()),
        (Some("needs_clarification"), 1),
        "{r}"
    );

    // a month asked for when the thread resolved two months
    let w = World::start().await;
    march_april(&w, "q5").await;
    let before = w.asked().len();
    w.will(ask_doc("What was the total in that month?"));
    let r = w.say("q5", "What was the total in that month?").await;
    assert_eq!(
        (r["turn"]["status"].as_str(), w.asked().len()),
        (Some("needs_clarification"), before),
        "{r}"
    );
}
