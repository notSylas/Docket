//! Search inside the boundary, with the follow-up's standalone wording as a second query.

use docket_core::query::{Boundary, Knowledge, ModelProvider, Passage, QueryError};

pub const TOP_K: usize = 12;
const RRF_K: f64 = 60.0;

/// Best first. A passage of a version outside the boundary stops the question: the library broke its contract.
pub async fn search(
    knowledge: &dyn Knowledge,
    model: &dyn ModelProvider,
    queries: &[&str],
    boundary: &Boundary,
) -> Result<Vec<Passage>, QueryError> {
    let mut ranked: Vec<(Passage, f64)> = vec![];
    for query in queries {
        let vector = model
            .embed(&docket_knowledge::embedding_text(query))
            .await?;
        let found = knowledge
            .search(query, Some(&vector), boundary, TOP_K)
            .await?;
        for (rank, passage) in found.into_iter().enumerate() {
            if !boundary.version_ids.contains(&passage.version_id) {
                return Err(QueryError::Unauthorized);
            }
            let score = 1.0 / (RRF_K + rank as f64);
            match ranked
                .iter_mut()
                .find(|(p, _)| p.chunk_id == passage.chunk_id)
            {
                Some(entry) => entry.1 += score,
                None => ranked.push((passage, score)),
            }
        }
    }
    ranked.sort_by(|a, b| b.1.total_cmp(&a.1));
    Ok(ranked.into_iter().take(TOP_K).map(|(p, _)| p).collect())
}
