//! What a turn may read and what it refers to. The boundary is asked of the library for every turn; earlier turns only
//! help to word the search query, and are never evidence.

use super::publish::citations::ABSTENTION;
use super::publish::text::{replace_all, without_tags, CITATION_TAG};
use docket_core::query::{Generation, ModelProvider, QueryError};
use docket_proto::api::Turn;

const MAX_TURNS: usize = 6;
const MAX_CHARS: usize = 6000;
const MAX_REWRITE_CHARS: usize = 300;
const REWRITE_SYSTEM: &str = include_str!("prompts/rewrite.txt");

/// The most recent turns within both limits, order kept; a single oversized last turn keeps its question.
pub fn trim_history(history: &[Turn]) -> Vec<Turn> {
    let mut kept = vec![];
    let mut total = 0;
    for turn in history.iter().rev().take(MAX_TURNS) {
        let size = turn.question.chars().count() + turn.answer.chars().count();
        if total + size > MAX_CHARS {
            if kept.is_empty() {
                let room = MAX_CHARS.saturating_sub(turn.question.chars().count() + 3);
                kept.push(Turn {
                    question: turn.question.clone(),
                    answer: turn.answer.chars().take(room).collect::<String>() + "...",
                });
            }
            break;
        }
        total += size;
        kept.push(turn.clone());
    }
    kept.reverse();
    kept
}

pub fn history_block(history: &[Turn]) -> String {
    history
        .iter()
        .map(|t| format!("User: {}\nAssistant: {}", t.question, t.answer))
        .collect::<Vec<_>>()
        .join("\n")
}

/// The follow-up as a standalone search query, or `None` when there is no history or the rewrite is unusable.
pub async fn standalone(
    model: &dyn ModelProvider,
    question: &str,
    history: &[Turn],
) -> Result<Option<String>, QueryError> {
    if history.is_empty() {
        return Ok(None);
    }
    let clean: Vec<Turn> = history
        .iter()
        .map(|t| Turn {
            question: without_tags(&t.question).trim().to_string(),
            answer: replace_all(&CITATION_TAG, &t.answer, "").trim().to_string(),
        })
        .collect();
    let request = Generation {
        system: REWRITE_SYSTEM.to_string(),
        prompt: format!(
            "Conversation so far:\n{}\n\nLatest question: {question}\n\nStandalone search query:",
            history_block(&clean)
        ),
        schema: None,
        max_tokens: 96,
    };
    let candidate = match model.generate(&request).await {
        Ok(text) => text.trim().to_string(),
        Err(stop @ (QueryError::Cancelled | QueryError::TimedOut)) => return Err(stop),
        Err(_) => return Ok(None),
    };
    let usable = !candidate.is_empty()
        && !candidate.contains(['\n', '\r'])
        && candidate.chars().count() <= MAX_REWRITE_CHARS
        && !candidate
            .to_lowercase()
            .contains(&ABSTENTION.to_lowercase())
        && candidate != question.trim();
    Ok(usable.then_some(candidate))
}
