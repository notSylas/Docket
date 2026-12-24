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
        Ok(Self {
            text: request.question.clone(),
            scope: scope(request)?,
            history: request.history.clone(),
            stream: request.stream,
        })
    }
}
