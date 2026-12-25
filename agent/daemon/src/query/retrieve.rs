//! Search inside the focus, with the follow-up's standalone wording as a second query, and the additions Python retrieval
//! makes to a ranking: every required document represented, a document's front matter for a question about it, and the
//! passage that defines a printed identifier.

use super::context::Focus;
use super::publish::subject;
use super::turn;
use docket_core::query::{Boundary, Knowledge, ModelProvider, Passage, QueryError, Wording};
use docket_knowledge::references::{asks_document_metadata, front_matter, identifiers, mentions};
use serde_json::json;
use std::cell::RefCell;
use std::collections::BTreeSet;
use std::future::Future;

pub const TOP_K: usize = 12;
const FRONT_PASSAGES: usize = 2;
const MAX_FRONT_DOCUMENTS: usize = 3;
const PASSAGES_PER_IDENTIFIER: usize = 2;
const MAX_IDENTIFIER_PASSAGES: usize = 6;
const PASSAGES_READ_FOR_IDENTIFIERS: usize = 5;
const PASSAGES_CONTINUED: usize = 4;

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

/// The question's vector, or `None` when the embedding model cannot give one: the words are then searched alone,
/// inside the same boundary, and the reply says so.
pub(super) async fn vector(
    model: &dyn ModelProvider,
    text: &str,
) -> Result<Option<Vec<f32>>, QueryError> {
    match model.embed(&docket_knowledge::embedding_text(text)).await {
        Ok(vector) => Ok(Some(vector)),
        Err(QueryError::Model(reason)) => {
            turn::note(|n| n.keyword_only = true);
            turn::trace("embedding_unavailable", || json!(reason));
            Ok(None)
        }
        Err(other) => Err(other),
    }
}

/// A wording and its vector.
type Query<'a> = (&'a str, Option<Vec<f32>>);

/// Fused over the wordings, best first.
async fn ranked(
    knowledge: &dyn Knowledge,
    queries: &[Query<'_>],
    boundary: &Boundary,
    limit: usize,
) -> Result<Vec<Passage>, QueryError> {
    let wordings: Vec<Wording> = queries.iter().map(|(q, v)| (*q, v.as_deref())).collect();
    inside(
        knowledge.search_queries(&wordings, boundary, limit).await?,
        boundary,
    )
}

/// The rest of a sentence a retrieved passage breaks off in, directly after it.
async fn with_continuations(
    knowledge: &dyn Knowledge,
    boundary: &Boundary,
    mut passages: Vec<Passage>,
) -> Result<Vec<Passage>, QueryError> {
    let ids: Vec<String> = passages
        .iter()
        .take(PASSAGES_CONTINUED)
        .map(|p| p.chunk_id.clone())
        .collect();
    for (after, next) in knowledge.continuations(&ids, boundary).await? {
        if !boundary.version_ids.contains(&next.version_id) {
            return Err(QueryError::Unauthorized);
        }
        if passages.iter().any(|p| p.chunk_id == next.chunk_id) {
            continue;
        }
        if let Some(at) = passages.iter().position(|p| p.chunk_id == after) {
            passages.insert(at + 1, next);
        }
    }
    Ok(passages)
}

/// Every group holds at least one passage, and the best of each comes first so that fitting the prompt keeps it. `None`
/// when a required document has nothing retrievable: a partial comparison is never offered as complete.
async fn represented(
    knowledge: &dyn Knowledge,
    queries: &[Query<'_>],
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

/// Passages naming the numbered thing or code asked about come first. Among many files worded alike, ranking alone
/// puts the one about another of the kind ahead.
async fn subjects_first(
    knowledge: &dyn Knowledge,
    question: &str,
    boundary: &Boundary,
    mut passages: Vec<Passage>,
) -> Result<Vec<Passage>, QueryError> {
    let wanted = subject::phrases(question);
    if wanted.is_empty() {
        return Ok(passages);
    }
    let length = passages.len().max(TOP_K);
    let mut naming: Vec<Passage> = vec![];
    for (subject, words) in &wanted {
        let found = inside(
            knowledge
                .phrase(words, boundary, MAX_IDENTIFIER_PASSAGES)
                .await?,
            boundary,
        )?;
        for passage in found {
            let held = |p: &Passage| p.chunk_id == passage.chunk_id;
            if subject::names_it(subject, &passage)
                && !passages.iter().any(held)
                && !naming.iter().any(held)
            {
                naming.push(passage);
            }
        }
    }
    naming.append(&mut passages);
    naming.sort_by_key(|p| !wanted.iter().any(|(s, _)| subject::names_it(s, p)));
    naming.truncate(length);
    Ok(naming)
}

type Found = Option<Vec<Passage>>;

/// Everything a search depends on within one turn.
#[derive(PartialEq)]
struct Asked {
    question: String,
    standalone: Option<String>,
    versions: Vec<String>,
    groups: Vec<Vec<String>>,
    documents: Vec<String>,
}

tokio::task_local! {
    static SEARCHED: RefCell<Vec<(Asked, Found)>>;
}

/// Run one turn so that a search it asks for twice (the planner looks at the text before the prose path does) runs once.
/// Nothing is kept after the turn, and what an answer cites is still checked against the library when it is released.
pub async fn once_per_turn<T>(turn: impl Future<Output = T>) -> T {
    SEARCHED.scope(RefCell::default(), turn).await
}

/// The evidence for a question, best first. `None` when a required document has nothing to offer.
pub async fn search(
    knowledge: &dyn Knowledge,
    model: &dyn ModelProvider,
    question: &str,
    standalone: Option<&str>,
    focus: &Focus,
) -> Result<Found, QueryError> {
    let asked = Asked {
        question: question.to_string(),
        standalone: standalone.map(str::to_string),
        versions: focus.boundary.version_ids.clone(),
        groups: focus.groups.clone(),
        documents: focus.documents.clone(),
    };
    let held = SEARCHED.try_with(|s| {
        let held = s.borrow();
        held.iter()
            .find(|(a, _)| *a == asked)
            .map(|(_, f)| f.clone())
    });
    if let Ok(Some(found)) = held {
        return Ok(found);
    }
    let found = fresh(knowledge, model, question, standalone, focus).await?;
    // outside a turn nothing is remembered
    let _ = SEARCHED.try_with(|s| s.borrow_mut().push((asked, found.clone())));
    Ok(found)
}

async fn fresh(
    knowledge: &dyn Knowledge,
    model: &dyn ModelProvider,
    question: &str,
    standalone: Option<&str>,
    focus: &Focus,
) -> Result<Found, QueryError> {
    // the two wordings are embedded side by side
    let queries = match standalone {
        Some(reworded) => {
            let (first, second) = tokio::join!(vector(model, question), vector(model, reworded));
            vec![(question, first?), (reworded, second?)]
        }
        None => vec![(question, vector(model, question).await?)],
    };
    let found = ranked(knowledge, &queries, &focus.boundary, TOP_K).await?;
    let Some(found) = represented(knowledge, &queries, focus, found).await? else {
        return Ok(None);
    };
    let found = with_front_matter(knowledge, question, focus, found).await?;
    let found = with_identifiers(knowledge, question, &focus.boundary, found).await?;
    let found = subjects_first(
        knowledge,
        standalone.unwrap_or(question),
        &focus.boundary,
        found,
    )
    .await?;
    let found = with_continuations(knowledge, &focus.boundary, found).await?;
    turn::trace("retrieved", || {
        json!(found
            .iter()
            .map(|p| json!({"chunk": p.chunk_id, "version": p.version_id, "score": p.score, "text": p.text}))
            .collect::<Vec<_>>())
    });
    Ok(Some(found))
}

#[cfg(test)]
mod tests {
    use super::super::fakes::{passage, Library, Script};
    use super::*;
    use docket_core::query::{Pending, ScopeRequest, Table, TableInfo};
    use std::sync::atomic::{AtomicUsize, Ordering};

    struct Counting(Library, AtomicUsize);

    impl Knowledge for Counting {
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
            self.1.fetch_add(1, Ordering::SeqCst);
            self.0.search(question, vector, boundary, limit)
        }
        fn tables<'a>(&'a self, boundary: &'a Boundary) -> Pending<'a, Vec<TableInfo>> {
            self.0.tables(boundary)
        }
        fn table<'a>(&'a self, id: &'a str, boundary: &'a Boundary) -> Pending<'a, Table> {
            self.0.table(id, boundary)
        }
    }

    /// Records how many wordings reach one fusion.
    struct Fusing(Library, AtomicUsize);

    impl Knowledge for Fusing {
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
            self.0.search(question, vector, boundary, limit)
        }
        fn search_queries<'a>(
            &'a self,
            wordings: &'a [Wording<'a>],
            boundary: &'a Boundary,
            limit: usize,
        ) -> Pending<'a, Vec<Passage>> {
            self.1.store(wordings.len(), Ordering::SeqCst);
            self.0.search("", None, boundary, limit)
        }
        fn tables<'a>(&'a self, boundary: &'a Boundary) -> Pending<'a, Vec<TableInfo>> {
            self.0.tables(boundary)
        }
        fn table<'a>(&'a self, id: &'a str, boundary: &'a Boundary) -> Pending<'a, Table> {
            self.0.table(id, boundary)
        }
    }

    #[tokio::test]
    async fn a_follow_ups_wordings_are_fused_by_the_library_in_one_step() {
        let knowledge = Fusing(
            Library::with(vec![passage("c1", "v1", "Loans last 14 days.")]),
            AtomicUsize::new(0),
        );
        let focus = Focus {
            boundary: Boundary {
                version_ids: vec!["v1".into()],
            },
            ..Focus::default()
        };
        let model = Script::default();
        search(&knowledge, &model, "and fines?", Some("loan fines"), &focus)
            .await
            .unwrap();
        assert_eq!(knowledge.1.load(Ordering::SeqCst), 2);
    }

    #[tokio::test]
    async fn one_turn_searches_the_same_thing_once() {
        let knowledge = Counting(
            Library::with(vec![passage("c1", "v1", "Loans last 14 days.")]),
            AtomicUsize::new(0),
        );
        let model = Script::default();
        let focus = Focus {
            boundary: Boundary {
                version_ids: vec!["v1".into()],
            },
            ..Focus::default()
        };
        let ask = || search(&knowledge, &model, "How long do loans last?", None, &focus);
        once_per_turn(async {
            let first = ask().await.unwrap();
            assert_eq!(ask().await.unwrap(), first);
        })
        .await;
        assert_eq!(knowledge.1.load(Ordering::SeqCst), 1);
        ask().await.unwrap();
        assert_eq!(knowledge.1.load(Ordering::SeqCst), 2);
    }
}
