//! Document-level search (`DOCKET_DOCUMENT_FIRST=on`): the documents the question most likely means are searched one by
//! one, so that look-alike files do not crowd them out. What they add is appended to the ordinary ranking, never put in
//! place of it, so a wrong choice hides nothing and the prompt drops these passages first.

use super::context::Focus;
use super::retrieve;
use super::turn;
use docket_core::query::{Boundary, Knowledge, ModelProvider, Passage, QueryError};
use serde_json::json;

const PER_DOCUMENT: usize = 3;
const MAX_ADDED: usize = 8;

pub async fn extend(
    knowledge: &dyn Knowledge,
    model: &dyn ModelProvider,
    question: &str,
    focus: &Focus,
    mut passages: Vec<Passage>,
) -> Result<Vec<Passage>, QueryError> {
    let documents = knowledge
        .likely_documents(question, &focus.boundary)
        .await?;
    if documents.is_empty() {
        return Ok(passages);
    }
    turn::trace("likely_documents", || json!(documents));
    let vector = retrieve::vector(model, question).await?;
    let mut found = vec![];
    for versions in documents {
        // never wider than what this turn may read, whatever the library answered
        let within = Boundary {
            version_ids: versions
                .into_iter()
                .filter(|v| focus.boundary.version_ids.contains(v))
                .collect(),
        };
        if within.version_ids.is_empty() {
            return Err(QueryError::Unauthorized);
        }
        let ranked = knowledge
            .search_queries(&[(question, vector.as_deref())], &within, PER_DOCUMENT)
            .await?;
        if ranked
            .iter()
            .any(|p| !within.version_ids.contains(&p.version_id))
        {
            return Err(QueryError::Unauthorized);
        }
        found.push(ranked);
    }
    // the best of each document before the second of any
    let mut added = 0;
    for rank in 0..PER_DOCUMENT {
        for ranked in &found {
            let Some(passage) = ranked.get(rank) else {
                continue;
            };
            if added < MAX_ADDED && !passages.iter().any(|p| p.chunk_id == passage.chunk_id) {
                passages.push(passage.clone());
                added += 1;
            }
        }
    }
    Ok(passages)
}
