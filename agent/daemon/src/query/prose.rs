//! The prose path: fit the retrieved passages into the prompt, generate once, publish or abstain.

use super::context::history_block;
use super::publish::citations::ABSTENTION;
use super::publish::completeness::{self, Report};
use super::publish::{publish, screen, Published};
use super::respond::{Cite, Outcome, Reply};
use docket_core::query::{Boundary, Generation, Knowledge, ModelProvider, Passage, QueryError};
use docket_proto::api::Turn;

const SYSTEM: &str = include_str!("prompts/system.txt");
const HISTORY_NOTE: &str = include_str!("prompts/history_note.txt");
const NUM_CTX: usize = 8192;
const ANSWER_RESERVE: usize = 1024;

/// An upper estimate of tokens: the daemon has no tokenizer, and overestimating only drops the weakest passage sooner.
fn tokens(text: &str) -> usize {
    text.chars().count().div_ceil(3)
}

fn block(passage: &Passage) -> String {
    let mut location = String::new();
    if let Some(section) = passage.section.as_deref().filter(|s| !s.is_empty()) {
        location = format!("Section: {}", screen::screen(section).0.replace('\n', " "));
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
        screen::screen(&passage.text).0
    )
}

/// The request and the passages it holds (a prefix of the ranking). `None` when not even the best one fits.
pub fn prompt(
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
    for passage in passages {
        let text = block(passage);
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
        completeness: None,
    }
}

/// One question over retrieved passages.
pub struct Ask<'a> {
    pub model: &'a dyn ModelProvider,
    pub library: &'a dyn Knowledge,
    pub question: &'a str,
    pub history: &'a [Turn],
    pub passages: &'a [Passage],
    /// Documents that must each be used by the answer: the files named, or the documents selected.
    pub groups: &'a [Vec<String>],
    pub boundary: &'a Boundary,
}

/// How completely `published` uses the required documents. A quoted or abstaining answer is not a synthesis to measure.
fn measured(ask: &Ask, published: &Published, offered: &[Passage]) -> Option<Report> {
    if published.abstained || published.violations.contains(&"prose_limited") {
        return None;
    }
    let trusted: Vec<Passage> = offered
        .iter()
        .map(|p| Passage {
            text: screen::trusted_text(&p.text),
            ..p.clone()
        })
        .collect();
    completeness::check(ask.question, &published.answer, &trusted, ask.groups)
}

/// `checking` is called once the draft exists and before it is examined.
pub async fn answer(ask: Ask<'_>, checking: impl FnOnce() + Send) -> Result<Reply, QueryError> {
    if ask.passages.is_empty() {
        return Ok(Reply::abstain(ABSTENTION, Outcome::InsufficientEvidence).because("NO_EVIDENCE"));
    }
    let Some((mut request, kept)) = prompt(ask.question, ask.history, ask.passages) else {
        return Ok(Reply::abstain(ABSTENTION, Outcome::InsufficientEvidence)
            .because("CONTEXT_BUDGET_EXCEEDED"));
    };
    let draft = ask.model.generate(&request).await?;
    checking();
    let offered = &ask.passages[..kept];
    let mut readable: Vec<String> = offered
        .iter()
        .map(|p| p.version_id.clone())
        .filter(|v| ask.boundary.version_ids.contains(v))
        .collect();
    readable.sort();
    readable.dedup();
    let versions = ask.library.version_records(&readable).await?;
    let judge = |draft: &str| {
        publish(
            ask.question,
            without_thinking(draft),
            offered,
            ask.boundary,
            &versions,
        )
    };
    let mut published = judge(&draft);
    let mut report = measured(&ask, &published, offered);
    if let Some(first) = report
        .as_ref()
        .filter(|r| r.status == completeness::INCOMPLETE)
    {
        // one repair over the same context; kept only if it passes every check and omits less
        request.prompt.push_str(&first.repair_instruction());
        if let Ok(again) = ask.model.generate(&request).await {
            let candidate = judge(&again);
            if candidate.violations.is_empty() {
                if let Some(second) = measured(&ask, &candidate, offered) {
                    if second.weight() < first.weight() {
                        (published, report) = (candidate, Some(second));
                    }
                }
            }
        }
    }
    let mut reply = reply(published, offered);
    if let Some(report) = report {
        if report.status != completeness::VERIFIED {
            reply.outcome = Outcome::Partial;
        }
        reply.completeness = Some(report.metadata());
    }
    Ok(reply)
}
