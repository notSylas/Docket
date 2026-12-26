//! Whole turns through `NativeQuery::run` for the guards and the further searches, over an in-memory library and a
//! scripted model.

use super::fakes::{passage, Library, Script};
use super::NativeQuery;
use crate::worker::CancelToken;
use docket_core::query::*;
use docket_proto::api::{AskRequest, Turn};
use serde_json::Value;
use std::sync::atomic::Ordering;
use std::sync::{Arc, Mutex};
use std::time::Duration;

/// The fake library, recording what was searched for and reporting part of it as keyword-only.
struct Recording(Library, Mutex<Vec<String>>);

impl Knowledge for Recording {
    fn boundary<'a>(&'a self, scope: &'a ScopeRequest) -> Pending<'a, Boundary> {
        self.0.boundary(scope)
    }
    fn search<'a>(
        &'a self,
        question: &'a str,
        vector: Option<&'a [f32]>,
        boundary: &'a Boundary,
        limit: usize,
    ) -> Pending<'a, Vec<Passage>> {
        self.1.lock().unwrap().push(question.to_string());
        self.0.search(question, vector, boundary, limit)
    }
    fn phrase<'a>(
        &'a self,
        phrase: &'a str,
        boundary: &'a Boundary,
        limit: usize,
    ) -> Pending<'a, Vec<Passage>> {
        Box::pin(async move {
            let held = |p: &&Passage| {
                boundary.version_ids.contains(&p.version_id)
                    && p.text.to_lowercase().contains(&phrase.to_lowercase())
            };
            Ok(self
                .0
                .passages
                .iter()
                .filter(held)
                .take(limit)
                .cloned()
                .collect())
        })
    }
    fn tables<'a>(&'a self, boundary: &'a Boundary) -> Pending<'a, Vec<TableInfo>> {
        self.0.tables(boundary)
    }
    fn table<'a>(&'a self, id: &'a str, boundary: &'a Boundary) -> Pending<'a, Table> {
        self.0.table(id, boundary)
    }
    fn index_coverage<'a>(&'a self, cited: &'a [String]) -> Pending<'a, Option<IndexCoverage>> {
        Box::pin(async move {
            Ok(Some(IndexCoverage {
                ready: 2,
                keyword_only: 1,
                used_provisional: !cited.is_empty(),
            }))
        })
    }
}

async fn turn(
    name: &str,
    text: &str,
    question: &str,
    replies: &[&str],
) -> (Value, Vec<String>, usize) {
    let mut held = passage("c1", "v1", text);
    held.source_name = name.into();
    over(vec![held], question, replies).await
}

async fn over(
    passages: Vec<Passage>,
    question: &str,
    replies: &[&str],
) -> (Value, Vec<String>, usize) {
    let (reply, searched, model) = conversation(passages, &[], question, replies).await;
    (reply, searched, model.calls.load(Ordering::SeqCst))
}

async fn conversation(
    passages: Vec<Passage>,
    history: &[(&str, &str)],
    question: &str,
    replies: &[&str],
) -> (Value, Vec<String>, Arc<Script>) {
    let library = Arc::new(Recording(Library::with(passages), Mutex::default()));
    let model = Arc::new(Script::saying(replies));
    let native = NativeQuery {
        knowledge: Some(library.clone()),
        model: model.clone(),
        search_first: false,
        document_first: false,
        unverified_calc: false,
    };
    let request = AskRequest {
        question: question.into(),
        scope: None,
        stream: false,
        history: history
            .iter()
            .map(|(q, a)| Turn {
                question: q.to_string(),
                answer: a.to_string(),
            })
            .collect(),
    };
    let deadline = tokio::time::Instant::now() + Duration::from_secs(20);
    let reply = native
        .run(&request, &CancelToken::new(), deadline, &|_| {})
        .await
        .unwrap();
    let searched = library.1.lock().unwrap().clone();
    (reply, searched, model)
}

const PARTS: &str =
    "| Part | Torque | Stock |\n|---|---|---|\n| AX-100 | 12 | 40 |\n| AX-200 | 18 | 55 |";

#[tokio::test]
async fn a_why_question_searches_again_and_a_lookup_does_not() {
    let text = "The launch slipped because the supplier was late.";
    let draft = "The launch slipped because the supplier was late. [policy.txt #c1]";
    let (reply, searched, _) = turn("policy.txt", text, "Why did the launch slip?", &[draft]).await;
    assert!(
        searched.iter().any(|q| q == "the launch slip"),
        "{searched:?}"
    );
    assert_eq!(reply["abstained"], false, "{reply}");
    let (_, searched, _) = turn("policy.txt", text, "When is the launch?", &[draft]).await;
    assert!(
        !searched.iter().any(|q| q.contains("reason for")),
        "{searched:?}"
    );
}

#[tokio::test]
async fn an_answer_from_the_next_row_is_replaced_by_the_row_asked_about() {
    let wrong = "The torque of AX-100 is 18. [policy.txt #c1]";
    let question = "What is the torque of AX-100?";
    let (reply, _, calls) = turn("parts.pdf", PARTS, question, &[wrong, wrong]).await;
    let answer = reply["answer"].as_str().unwrap();
    assert!(!answer.contains("torque of AX-100 is 18"), "{reply}");
    assert_eq!(calls, 2, "{reply}");
}

#[tokio::test]
async fn a_badly_read_row_gives_no_value_and_asks_no_model() {
    let rows: String = (1..7)
        .map(|n| format!("| BX-10{n} | {n}0 | 7{n} |\n"))
        .collect();
    let text = format!("| Part | Torque | Stock |\n|---|---|---|\n{rows}| BX-200 | 18 21 | 55 |");
    let (reply, _, calls) = turn("parts.pdf", &text, "What is the torque of BX-200?", &[]).await;
    assert!(
        reply["answer"]
            .as_str()
            .unwrap()
            .starts_with("I can't give reliable values"),
        "{reply}"
    );
    assert_eq!(calls, 0);
    assert_eq!(reply["citations"][0]["chunk_id"], "c1");
}

#[tokio::test]
async fn a_range_the_draft_missed_is_quoted_and_keyword_only_text_is_said() {
    let text = "Employees at Grade 5 and above must give 3 months notice.";
    let draft = "The context does not specify the notice for Grade 6. [policy.txt #c1]";
    let (reply, _, _) = turn(
        "policy.txt",
        text,
        "What notice must Grade 6 give?",
        &[draft],
    )
    .await;
    let answer = reply["answer"].as_str().unwrap();
    assert!(answer.starts_with(text), "{reply}");
    assert!(
        answer.contains("lies in the range \"Grade 5 and above\""),
        "{reply}"
    );
    assert_eq!(reply["index_coverage"]["keyword_only"], 1);
    assert!(reply["validation_warnings"][0]
        .as_str()
        .unwrap()
        .starts_with("2 of 3 files"));
}

#[tokio::test]
async fn an_unproven_draft_is_asked_for_once_more_and_checked_the_same_way() {
    let text = "Claims must be submitted within 30 days of return.";
    let loose = "You need to hand in claims within 30 days. [policy.txt #c1]";
    let exact = "Claims must be submitted within 30 days of return. [policy.txt #c1]";
    let question = "By when must claims be in?";
    let (reply, _, calls) = turn("policy.txt", text, question, &[loose, exact]).await;
    assert_eq!(calls, 2);
    assert_eq!(reply["answer_outcome"], "complete", "{reply}");
    assert_eq!(reply["answer"], exact);
    // still unproven: the passage is quoted, and there is no third call
    let (reply, _, calls) = turn("policy.txt", text, question, &[loose, loose, exact]).await;
    assert_eq!(calls, 2);
    assert_eq!(reply["answer_outcome"], "partial", "{reply}");
}

#[tokio::test]
async fn a_row_repair_uses_the_only_further_call() {
    let wrong = "The torque of AX-100 is 18. [policy.txt #c1]";
    let loose = "AX-100 should be tightened to 12 I think. [policy.txt #c1]";
    let question = "What is the torque of AX-100?";
    let (_, _, calls) = turn("parts.pdf", PARTS, question, &[wrong, loose, loose]).await;
    assert_eq!(calls, 2);
}

/// Files worded alike, one per branch; ranking alone never reaches branch 17, the last of them.
fn branches() -> Vec<Passage> {
    (100..120)
        .chain([17])
        .map(|n| {
            let text = format!("Harbor branch {n} library lends books for {} days.", n + 10);
            passage(&format!("c{n}"), &format!("v{n}"), &text)
        })
        .collect()
}

const WRONG: &str = "The Harbor branch 100 library lends books for 110 days. [policy.txt #c100]";
const RIGHT: &str = "The Harbor branch 17 library lends books for 27 days. [policy.txt #c17]";
const BRANCH_17: &str = "How long does the Harbor branch 17 library lend books for?";

#[tokio::test]
async fn the_passage_naming_the_subject_is_found_among_files_worded_alike() {
    let (reply, _, calls) = over(branches(), BRANCH_17, &[RIGHT]).await;
    assert!(
        reply["answer"].as_str().unwrap().contains("27 days"),
        "{reply}"
    );
    assert_eq!(reply["citations"][0]["chunk_id"], "c17", "{reply}");
    assert_eq!(calls, 1);
}

#[tokio::test]
async fn an_answer_about_another_subject_is_asked_for_again_and_never_published() {
    let (reply, _, calls) = over(branches(), BRANCH_17, &[WRONG, RIGHT]).await;
    assert_eq!(reply["citations"][0]["chunk_id"], "c17", "{reply}");
    assert_eq!(calls, 2);

    let (reply, _, calls) = over(branches(), BRANCH_17, &[WRONG, WRONG]).await;
    assert_eq!(reply["abstained"], true, "{reply}");
    assert!(
        !reply["answer"].as_str().unwrap().contains("110"),
        "{reply}"
    );
    assert_eq!(calls, 2);
}

#[tokio::test]
async fn nothing_is_published_about_a_subject_no_file_is_about() {
    let text = "Harbor branch 122 library lends books for 132 days.";
    let draft = "The Harbor branch 122 library lends books for 132 days. [policy.txt #c1]";
    let (reply, _, calls) = turn("policy.txt", text, BRANCH_17, &[draft]).await;
    assert_eq!(reply["abstained"], true, "{reply}");
    assert!(
        reply["answer"]
            .as_str()
            .unwrap()
            .starts_with("Nothing was found for branch 17"),
        "{reply}"
    );
    assert!(reply["citations"].as_array().unwrap().is_empty());
    assert_eq!(calls, 1);
}

#[tokio::test]
async fn a_follow_up_is_read_with_the_conversation_and_kept_to_its_subject() {
    let text = "Branch 122 opens at 9 and closes at 17.";
    let history = [(
        "When does branch 17 lend books?",
        "Branch 17 lends books on weekdays.",
    )];
    let rewrite = "branch 17 opening hours";
    let draft = "Branch 122 opens at 9 and closes at 17. [policy.txt #c1]";
    let (reply, _, model) = conversation(
        vec![passage("c1", "v1", text)],
        &history,
        "And the opening hours?",
        &[rewrite, draft, draft],
    )
    .await;
    let prompts = model.prompts.lock().unwrap();
    assert!(
        prompts[1].contains("the question asks: branch 17 opening hours"),
        "{}",
        prompts[1]
    );
    assert!(
        !reply["answer"].as_str().unwrap().contains("opens at 9"),
        "{reply}"
    );
    // a rewording that brings in words nobody said is not shown to the model
    let (_, _, model) = conversation(
        vec![passage("c1", "v1", text)],
        &history,
        "And the opening hours?",
        &["branch 17 Sunday opening hours", draft, draft],
    )
    .await;
    assert!(!model.prompts.lock().unwrap()[1].contains("the question asks"));
}

#[tokio::test]
async fn facts_from_two_files_are_each_cited() {
    let mut notice = passage("c1", "v1", "The notice period is 30 days.");
    notice.source_name = "handbook.txt".into();
    notice.citation_label = "[handbook.txt #c1]".into();
    let mut probation = passage("c2", "v2", "The probation period is 90 days.");
    probation.source_name = "contract.txt".into();
    probation.citation_label = "[contract.txt #c2]".into();
    let draft = "The notice period is 30 days. [handbook.txt #c1]\nThe probation period is 90 days. [contract.txt #c2]";
    let question = "What is the notice period and how long is the probation period?";
    let (reply, searched, model) =
        conversation(vec![notice, probation], &[], question, &[draft, draft]).await;
    assert!(
        searched
            .iter()
            .any(|q| q == "how long is the probation period"),
        "{searched:?}"
    );
    assert!(model.prompts.lock().unwrap()[0].contains("may be in different files"));
    assert_eq!(reply["answer_outcome"], "complete", "{reply}");
    assert_eq!(reply["citations"].as_array().unwrap().len(), 2, "{reply}");
}

#[test]
fn two_facts_asked_without_saying_compare_are_searched_apart() {
    use super::investigate::joined_facts;
    assert_eq!(
        joined_facts("Is the notice period longer than the probation period?"),
        ["the notice period", "the probation period"]
    );
    for one in [
        "Is the notice period longer than 30 days?",
        "What are the terms and conditions?",
        "Who approves travel and expenses?",
    ] {
        assert!(joined_facts(one).is_empty(), "{one}");
    }
}
