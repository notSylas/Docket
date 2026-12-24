//! The prose path: fit the retrieved passages into the prompt, generate once, publish or abstain.

use super::context::history_block;
use super::publish::citations::ABSTENTION;
use super::publish::screen::{self, Screener};
use super::publish::{publish_screened, Published};
use super::respond::{Cite, Outcome, Reply};
use docket_core::query::{Boundary, Generation, ModelProvider, Passage, QueryError};
use docket_proto::api::Turn;
use std::sync::Arc;

const SYSTEM: &str = include_str!("prompts/system.txt");
const HISTORY_NOTE: &str = include_str!("prompts/history_note.txt");
const NUM_CTX: usize = 8192;
const ANSWER_RESERVE: usize = 1024;

/// An upper estimate of tokens: the daemon has no tokenizer, and overestimating only drops the weakest passage sooner.
fn tokens(text: &str) -> usize {
    text.chars().count().div_ceil(3)
}

fn block(screener: &Screener, passage: &Passage) -> String {
    let mut location = String::new();
    if let Some(section) = passage.section.as_deref().filter(|s| !s.is_empty()) {
        location = format!("Section: {}", screener.screen(section).0.replace('\n', " "));
    }
    if let Some(page) = passage.page {
        location = if location.is_empty() {
            format!("Location: page {page}")
        } else {
            format!("{location} (page {page})")
        };
    }
    if !location.is_empty() {
        location.push('\n');
    }
    format!(
        "{}\n{location}{}",
        passage.citation_label,
        screener.screen(&passage.text).0
    )
}

/// The request and the passages it holds (a prefix of the ranking). `None` when not even the best one fits.
pub fn prompt(
    screener: &Screener,
    question: &str,
    history: &[Turn],
    passages: &[Passage],
) -> Option<(Generation, usize)> {
    let mut system = SYSTEM.to_string();
    let mut head = String::new();
    if !history.is_empty() {
        system.push_str(HISTORY_NOTE);
        head = format!("Conversation so far:\n{}\n\n", history_block(history));
    }
    let mut used = tokens(&system) + tokens(&head) + tokens(question) + 16;
    let mut blocks = vec![];
    screener.prepare(passages.iter().map(|p| p.text.as_str()));
    for passage in passages {
        let text = block(screener, passage);
        used += tokens(&text) + 1;
        if used > NUM_CTX - ANSWER_RESERVE {
            break;
        }
        blocks.push(text);
    }
    let kept = blocks.len();
    let prompt = format!(
        "{head}Context:\n{}\n\nQuestion: {question}\n\nAnswer:",
        blocks.join("\n\n")
    );
    (kept > 0).then_some((
        Generation {
            system,
            prompt,
            schema: None,
            max_tokens: ANSWER_RESERVE as u32,
        },
        kept,
    ))
}

fn without_thinking(text: &str) -> &str {
    let text = text.trim();
    match text.strip_prefix("<think>") {
        Some(rest) => rest.split_once("</think>").map_or("", |p| p.1).trim(),
        None => text,
    }
}

fn reply(published: Published, offered: &[Passage]) -> Reply {
    let citations = published
        .cited
        .iter()
        .filter_map(|id| offered.iter().find(|p| p.chunk_id == *id))
        .map(|p| Cite {
            label: p.citation_label.clone(),
            source_display_name: p.source_name.clone(),
            chunk_id: p.chunk_id.clone(),
            text: p.text.clone(),
            source_id: p.source_id.clone(),
            version_id: p.version_id.clone(),
            document_id: p.document_id.clone(),
        })
        .collect();
    let outcome = if published.clarification {
        Outcome::ClarificationRequired
    } else if published.abstained {
        Outcome::InsufficientEvidence
    } else if published.violations.is_empty() {
        Outcome::Complete
    } else {
        Outcome::Partial
    };
    Reply {
        answer: published.answer,
        abstained: published.abstained,
        outcome,
        citations,
        abstention_reason: published.abstained.then_some("INSUFFICIENT_SUPPORT"),
        violations: published.violations,
        warnings: published.warnings,
        resolved_value: None,
    }
}

/// `checking` is called once the draft exists and before it is examined.
pub async fn answer(
    model: &dyn ModelProvider,
    question: &str,
    history: &[Turn],
    passages: &[Passage],
    boundary: &Boundary,
    checking: impl FnOnce() + Send,
) -> Result<Reply, QueryError> {
    if passages.is_empty() {
        return Ok(Reply::abstain(ABSTENTION, Outcome::InsufficientEvidence).because("NO_EVIDENCE"));
    }
    let screener = Arc::new(Screener::default());
    let built = {
        let (question, history) = (question.to_string(), history.to_vec());
        let passages = passages.to_vec();
        screen::off_thread(&screener, move |s| {
            prompt(s, &question, &history, &passages)
        })
        .await?
    };
    let Some((request, kept)) = built else {
        return Ok(Reply::abstain(ABSTENTION, Outcome::InsufficientEvidence)
            .because("CONTEXT_BUDGET_EXCEEDED"));
    };
    let draft = model.generate(&request).await?;
    checking();
    let offered = passages[..kept].to_vec();
    let (question, boundary) = (question.to_string(), boundary.clone());
    screen::off_thread(&screener, move |s| {
        let draft = without_thinking(&draft);
        let published = publish_screened(s, &question, draft, &offered, &boundary);
        reply(published, &offered)
    })
    .await
}
