//! Search inside the focus, with the follow-up's standalone wording as a second query, and the additions Python retrieval
//! makes to a ranking: every required document represented, a document's front matter for a question about it, and the
//! passage that defines a printed identifier.

use super::context::Focus;
use docket_core::query::{Boundary, Knowledge, ModelProvider, Passage, QueryError};
use docket_knowledge::references::{asks_document_metadata, front_matter, identifiers, mentions};
use std::collections::BTreeSet;

pub const TOP_K: usize = 12;
const RRF_K: f64 = 60.0;
const FRONT_PASSAGES: usize = 2;
const MAX_FRONT_DOCUMENTS: usize = 3;
const PASSAGES_PER_IDENTIFIER: usize = 2;
const MAX_IDENTIFIER_PASSAGES: usize = 6;
const PASSAGES_READ_FOR_IDENTIFIERS: usize = 5;

/// A passage of a version outside the boundary stops the question: the library broke its contract.
fn inside(passages: Vec<Passage>, boundary: &Boundary) -> Result<Vec<Passage>, QueryError> {
    if passages
        .iter()
        .any(|p| !boundary.version_ids.contains(&p.version_id))
    {
        return Err(QueryError::Unauthorized);
    }
    Ok(passages)
}

/// Fused over the wordings, best first.
async fn ranked(
    knowledge: &dyn Knowledge,
    queries: &[(&str, Vec<f32>)],
    boundary: &Boundary,
    limit: usize,
) -> Result<Vec<Passage>, QueryError> {
    let mut ranked: Vec<(Passage, f64)> = vec![];
    for (query, vector) in queries {
        let found = knowledge
            .search(query, Some(vector), boundary, limit)
            .await?;
        for (rank, passage) in inside(found, boundary)?.into_iter().enumerate() {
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
    Ok(ranked.into_iter().take(limit).map(|(p, _)| p).collect())
}

/// Every group holds at least one passage, and the best of each comes first so that fitting the prompt keeps it. `None`
/// when a required document has nothing retrievable: a partial comparison is never offered as complete.
async fn represented(
    knowledge: &dyn Knowledge,
    queries: &[(&str, Vec<f32>)],
    focus: &Focus,
    mut passages: Vec<Passage>,
) -> Result<Option<Vec<Passage>>, QueryError> {
    let groups = &focus.groups;
    if groups.len() < 2 {
        return Ok(Some(passages));
    }
    let per_document = (TOP_K / groups.len()).clamp(1, 2);
    let held = |passages: &[Passage], group: &[String]| {
        passages
            .iter()
            .filter(|p| group.contains(&p.version_id))
            .count()
    };
    let mut added = vec![];
    for group in groups {
        let mut have = held(&passages, group);
        if have >= per_document {
            continue;
        }
        let within = Boundary {
            version_ids: group.clone(),
        };
        for passage in ranked(knowledge, queries, &within, per_document * 2).await? {
            if have < per_document && !passages.iter().any(|p| p.chunk_id == passage.chunk_id) {
                have += 1;
                added.push(passage);
            }
        }
    }
    let mut protected: BTreeSet<String> = added.iter().map(|p| p.chunk_id.clone()).collect();
    let mut best = BTreeSet::new();
    for group in groups {
        let mine = passages
            .iter()
            .chain(&added)
            .filter(|p| group.contains(&p.version_id));
        let ids: Vec<String> = mine
            .take(per_document)
            .map(|p| p.chunk_id.clone())
            .collect();
        match ids.first() {
            Some(first) => best.insert(first.clone()),
            None => return Ok(None),
        };
        protected.extend(ids);
    }
    let mut over = (passages.len() + added.len()).saturating_sub(TOP_K);
    for i in (0..passages.len()).rev() {
        if over > 0 && !protected.contains(&passages[i].chunk_id) {
            passages.remove(i);
            over -= 1;
        }
    }
    passages.extend(added);
    passages.sort_by_key(|p| !best.contains(&p.chunk_id));
    Ok(Some(passages))
}

/// The front matter of the documents asked about, each directly after that document's best passage.
async fn with_front_matter(
    knowledge: &dyn Knowledge,
    question: &str,
    focus: &Focus,
    passages: Vec<Passage>,
) -> Result<Vec<Passage>, QueryError> {
    let documents = &focus.documents;
    if passages.is_empty()
        || documents.is_empty()
        || documents.len() > MAX_FRONT_DOCUMENTS
        || !asks_document_metadata(question)
    {
        return Ok(passages);
    }
    let within = Boundary {
        version_ids: documents.clone(),
    };
    let openings = inside(knowledge.openings(&within).await?, &within)?;
    let mut front: Vec<Passage> = vec![];
    for version in documents {
        let mine: Vec<(&str, &str)> = openings
            .iter()
            .filter(|p| p.version_id == *version)
            .map(|p| (p.chunk_id.as_str(), p.text.as_str()))
            .collect();
        let chosen = front_matter(&mine, FRONT_PASSAGES);
        front.extend(
            openings
                .iter()
                .filter(|p| chosen.contains(&p.chunk_id))
                .cloned(),
        );
    }
    let keep: BTreeSet<String> = front.iter().map(|p| p.chunk_id.clone()).collect();
    let length = passages.len().max(TOP_K);
    let mut out: Vec<Passage> = vec![];
    let mut placed = BTreeSet::new();
    let present: BTreeSet<String> = passages.iter().map(|p| p.chunk_id.clone()).collect();
    for passage in passages {
        let version = passage.version_id.clone();
        out.push(passage);
        if placed.insert(version.clone()) {
            out.extend(
                front
                    .iter()
                    .filter(|f| f.version_id == version && !present.contains(&f.chunk_id))
                    .cloned(),
            );
        }
    }
    // a document with no retrieved passage at all still shows its front
    out.extend(
        front
            .into_iter()
            .filter(|f| !placed.contains(&f.version_id)),
    );
    for i in (0..out.len()).rev() {
        if out.len() > length && !keep.contains(&out[i].chunk_id) {
            out.remove(i);
        }
    }
    Ok(out)
}

/// Passages for identifiers the question or the best passages refer to and no retrieved passage defines, appended so that
/// the prompt drops them first.
async fn with_identifiers(
    knowledge: &dyn Knowledge,
    question: &str,
    boundary: &Boundary,
    mut passages: Vec<Passage>,
) -> Result<Vec<Passage>, QueryError> {
    // how many retrieved passages must hold an identifier for it to count as defined there
    let mut wanted: Vec<(String, usize)> =
        identifiers(question).into_iter().map(|i| (i, 1)).collect();
    for passage in passages.iter().take(PASSAGES_READ_FOR_IDENTIFIERS) {
        for ident in identifiers(&passage.text) {
            if !wanted.iter().any(|w| w.0.eq_ignore_ascii_case(&ident)) {
                wanted.push((ident, 2));
            }
        }
    }
    let retrieved = passages.len();
    for (ident, needed) in wanted {
        if passages.len() - retrieved >= MAX_IDENTIFIER_PASSAGES {
            break;
        }
        let holding = passages[..retrieved]
            .iter()
            .filter(|p| mentions(&p.text, &ident))
            .count();
        if holding >= needed {
            continue;
        }
        let limit = PASSAGES_PER_IDENTIFIER + passages.len();
        let found = inside(knowledge.phrase(&ident, boundary, limit).await?, boundary)?;
        let room = MAX_IDENTIFIER_PASSAGES - (passages.len() - retrieved);
        let new: Vec<Passage> = found
            .into_iter()
            .filter(|f| !passages.iter().any(|p| p.chunk_id == f.chunk_id))
            .take(PASSAGES_PER_IDENTIFIER.min(room))
            .collect();
        passages.extend(new);
    }
    Ok(passages)
}

/// The evidence for a question, best first. `None` when a required document has nothing to offer.
pub async fn search(
    knowledge: &dyn Knowledge,
    model: &dyn ModelProvider,
    question: &str,
    standalone: Option<&str>,
    focus: &Focus,
) -> Result<Option<Vec<Passage>>, QueryError> {
    let mut queries = vec![];
    for query in std::iter::once(question).chain(standalone) {
        let vector = model
            .embed(&docket_knowledge::embedding_text(query))
            .await?;
        queries.push((query, vector));
    }
    let found = ranked(knowledge, &queries, &focus.boundary, TOP_K).await?;
    let Some(found) = represented(knowledge, &queries, focus, found).await? else {
        return Ok(None);
    };
    let found = with_front_matter(knowledge, question, focus, found).await?;
    with_identifiers(knowledge, question, &focus.boundary, found)
        .await
        .map(Some)
}
