//! The request, held to the same limits as the worker's `query.ask`.

use docket_core::query::ScopeRequest;
use docket_proto::api::{AskRequest, Turn};

const MAX_TURNS: usize = 12;
const MAX_TURN_CHARS: usize = 20_000;
const MAX_ID_CHARS: usize = 200;
const MAX_DOCUMENT_IDS: usize = 500;
const MAX_DOCUMENTS: usize = 50;

#[derive(Debug, Clone, PartialEq)]
pub struct Question {
    pub text: String,
    pub scope: ScopeRequest,
    pub history: Vec<Turn>,
    /// The earlier question these words lean on, when the caller resolved one. It is context, never part of `text`.
    pub follows: Option<String>,
    pub stream: bool,
}

fn scope(request: &AskRequest) -> Result<ScopeRequest, &'static str> {
    let Some(scope) = &request.scope else {
        return Ok(ScopeRequest::All);
    };
    if let Some(ids) = &scope.documents {
        let valid =
            |i: &String| !i.is_empty() && i.chars().count() <= MAX_ID_CHARS && !i.contains('\0');
        let mut unique: Vec<String> = vec![];
        for id in ids {
            if !unique.contains(id) {
                unique.push(id.clone());
            }
        }
        if ids.is_empty()
            || ids.len() > MAX_DOCUMENT_IDS
            || unique.len() > MAX_DOCUMENTS
            || !ids.iter().all(valid)
        {
            return Err("scope.documents must be 1..50 document id strings");
        }
        return Ok(ScopeRequest::Documents(unique));
    }
    match (&scope.source_id, &scope.folder) {
        (Some(source), _) if !source.is_empty() => Ok(ScopeRequest::Source(source.clone())),
        (_, Some(folder)) if !folder.is_empty() => Ok(ScopeRequest::Folder(folder.clone())),
        _ => Err("scope must be a source id or {source_id|folder}"),
    }
}

/// How a follow-up is written where only one string can travel (the kernel's records and the Python engine).
pub const FOLLOWS_MARKER: &str = "(this follows the earlier question:";

/// The words the person typed, and the earlier question they follow, if the string carries one. A chain of follow-ups
/// nests; the innermost, self-contained question is the one kept.
pub fn split_follow_up(question: &str) -> (String, Option<String>) {
    let Some((said, rest)) = question.split_once(FOLLOWS_MARKER) else {
        return (question.to_string(), None);
    };
    let depth = 1 + rest.matches(FOLLOWS_MARKER).count();
    let mut earlier = rest.rsplit(FOLLOWS_MARKER).next().unwrap_or(rest).trim();
    for _ in 0..depth {
        earlier = earlier.strip_suffix(')').unwrap_or(earlier);
    }
    let (said, earlier) = (said.trim(), earlier.trim());
    if said.is_empty() || earlier.is_empty() {
        return (question.to_string(), None);
    }
    (said.to_string(), Some(earlier.to_string()))
}

impl Question {
    pub fn parse(request: &AskRequest) -> Result<Self, &'static str> {
        if request.question.trim().is_empty() {
            return Err("question must be a non-empty string");
        }
        if request.history.len() > MAX_TURNS
            || request.history.iter().any(|t| {
                t.question.chars().count() > MAX_TURN_CHARS
                    || t.answer.chars().count() > MAX_TURN_CHARS
            })
        {
            return Err("history must be up to 12 {question, answer} strings");
        }
        let (text, follows) = split_follow_up(&request.question);
        let mut history = request.history.clone();
        // the earlier question is read with the conversation, whether or not the caller also sent it there
        if let Some(earlier) = &follows {
            if !history.iter().any(|t| t.question == *earlier) {
                history.push(Turn {
                    question: earlier.clone(),
                    answer: String::new(),
                });
            }
        }
        Ok(Self {
            text,
            scope: scope(request)?,
            history,
            follows,
            stream: request.stream,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_earlier_question_is_split_from_the_words_typed() {
        let wrapped = format!("And Q2? {FOLLOWS_MARKER} What was rent (net) in Q1?)");
        assert_eq!(
            split_follow_up(&wrapped),
            ("And Q2?".into(), Some("What was rent (net) in Q1?".into()))
        );
        let chain = format!("And Q3? {FOLLOWS_MARKER} {wrapped})");
        assert_eq!(
            split_follow_up(&chain),
            ("And Q3?".into(), Some("What was rent (net) in Q1?".into()))
        );
        assert_eq!(
            split_follow_up("plain (words)"),
            ("plain (words)".into(), None)
        );
    }
}
