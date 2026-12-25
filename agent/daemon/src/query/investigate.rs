//! Further retrieval for a question that asks to relate or gather several pieces of evidence (`intent::classify`): each
//! side of a comparison, the subject of a "why" or an impact question, and a sweep over documents for a "list all". The
//! steps are read from the wording, never generated; their number and size are fixed; and what may be read is asked of
//! the library again before each one.

use super::context::Focus;
use super::intent::{classify, Intent};
use super::publish::text::{is_match, re};
use docket_core::query::{Boundary, Knowledge, ModelProvider, Passage, QueryError, ScopeRequest};
use std::collections::{BTreeMap, BTreeSet};

const MAX_PASSAGES: usize = 18;
const PER_STEP: usize = 6;
const SWEEP: usize = 48;
const PER_DOCUMENT: usize = 2;
const SWEEP_ROUNDS: usize = 3;

/// Said under a list, which retrieval cannot prove complete.
pub const LIST_NOTE: &str = "Note: this lists what the retrieved passages show; it does not establish that there is nothing \
else in the documents.";

/// The wording asks for every one of something, or how many there are.
pub fn asks_for_a_list(question: &str) -> bool {
    is_match(
        re!(concat!(
            r"(?i)\blist all\b|\ball instances of\b|\bevery time\b|\beach place where\b|\bin every document\b",
            r"|\bwhat are all\b|\bwho are all\b|\bwhich are all\b",
            r"|\b(?:list|give me|show me|name|tell me)\s+(?:all|every|each)\b",
            r"|\b(?:list|name)\s+the\s+\w+s\b",
            r"|\bhow many\s+(?!days?\b|weeks?\b|months?\b|years?\b|hours?\b|minutes?\b|times\b)",
            r"(?:\w+\s+)?\w+s\s+(?:are there|are (?:listed|named|mentioned)|do we (?:have|use))\b",
        )),
        question,
    )
}

/// Whether the wording asks to look over many documents.
fn broad(question: &str) -> bool {
    asks_for_a_list(question)
        || is_match(
            re!(
                r"(?i)\bacross\b|\bthroughout\b|\bwhich sources\b|\bhistory of\b|\btimeline of\b|\bover the years\b|\bover time\b"
            ),
            question,
        )
}

/// The narrower searches the wording calls for, at most two.
fn sub_queries(question: &str) -> Vec<String> {
    let question = question.trim().trim_end_matches(['?', '.', '!', ' ']);
    let parts = |re: &fancy_regex::Regex| -> Option<Vec<String>> {
        let found = re.captures(question).ok().flatten()?;
        Some(
            (1..found.len())
                .filter_map(|i| found.get(i))
                .map(|m| m.as_str().trim().to_string())
                .filter(|s| !s.is_empty())
                .collect(),
        )
    };
    for two_sided in [
        re!(r"(?i)\bhow (?:does|do|did)\s+(.+?)\s+differ from\s+(.+)$"),
        re!(
            r"(?i)\bwhich\s+(?:\w+\s+){0,3}(?:more|less|better|worse|longer|shorter|higher|lower)\b[^,:]*[,:]\s*(.+?)\s+or\s+(.+)$"
        ),
        re!(
            r"(?i)^is\s+(.+?)\s+or\s+(.+?)\s+(?:better|worse|cheaper|longer|shorter|higher|lower|preferable)\b"
        ),
        re!(r"(?i)\bcompar(?:e|ison of)\s+(.+?)\s+(?:with|to|and|against|versus|vs\.?)\s+(.+)$"),
        re!(r"(?i)\b(?:differences?|relationship) between\s+(.+?)\s+and\s+(.+)$"),
        re!(r"(?i)\bhow (?:does|do|did)\s+(.+?)\s+affect\s+(.+)$"),
        re!(r"(?i)^(?:.*?\b(?:is|are|better|worse)[,:]?\s+)?(.+?)\s+(?:versus|vs\.?)\s+(.+)$"),
    ] {
        if let Some(found) = parts(two_sided) {
            return found;
        }
    }
    if let Some(subject) = parts(re!(
        r"(?i)\b(?:why (?:did|does|do|is|was|were|are)|what (?:led to|caused)|root cause of)\s+(.+)$"
    ))
    .and_then(|p| p.into_iter().next())
    {
        return vec![format!("reason for {subject}: because, caused by"), subject];
    }
    parts(re!(
        r"(?i)\b(?:impact of|effects? of|history of|timeline of|list all|all instances of|every time|each place where|downstream of|trace)\s+(.+)$"
    ))
    .unwrap_or_default()
}

/// What of this turn's boundary is readable now. Losing a version something was already read from stops the question.
async fn readable(
    knowledge: &dyn Knowledge,
    scope: &ScopeRequest,
    focus: &Focus,
    read: &[Vec<Passage>],
) -> Result<Boundary, QueryError> {
    let now: BTreeSet<String> = knowledge
        .boundary(scope)
        .await?
        .version_ids
        .into_iter()
        .collect();
    if read.iter().flatten().any(|p| !now.contains(&p.version_id)) {
        return Err(QueryError::Unauthorized);
    }
    let version_ids = focus
        .boundary
        .version_ids
        .iter()
        .filter(|v| now.contains(*v))
        .cloned()
        .collect();
    Ok(Boundary { version_ids })
}

async fn search(
    knowledge: &dyn Knowledge,
    model: &dyn ModelProvider,
    query: &str,
    within: &Boundary,
    limit: usize,
) -> Result<Vec<Passage>, QueryError> {
    let vector = super::retrieve::vector(model, query).await?;
    let found = knowledge
        .search(query, vector.as_deref(), within, limit)
        .await?;
    if found
        .iter()
        .any(|p| !within.version_ids.contains(&p.version_id))
    {
        return Err(QueryError::Unauthorized);
    }
    Ok(found)
}

/// The best of each step in turn, without repeats, so that fitting the prompt keeps every step represented.
fn interleave(steps: Vec<Vec<Passage>>) -> Vec<Passage> {
    let longest = steps.iter().map(Vec::len).max().unwrap_or(0);
    let mut seen = BTreeSet::new();
    let mut out = vec![];
    for rank in 0..longest {
        for passage in steps.iter().filter_map(|step| step.get(rank)) {
            if out.len() < MAX_PASSAGES && seen.insert(passage.chunk_id.clone()) {
                out.push(passage.clone());
            }
        }
    }
    out
}

/// The searches for a question that needs two facts without saying "compare": two questions asked at once, or one thing
/// held against another. Both may be in different files.
pub fn joined_facts(question: &str) -> Vec<String> {
    let question = question.trim().trim_end_matches(['?', '.', '!', ' ']);
    if let Ok(Some(found)) = re!(
        r"(?i)^(?:is|are|was|were|does|do|did|can|will|would)\s+(.+?)\s+(?:longer|shorter|higher|lower|larger|smaller|bigger|greater|more|less|cheaper|earlier|later|sooner)\s+than\s+(.+)$"
    )
    .captures(question)
    {
        // "more than 30 days" holds a thing against a figure, not against another thing
        if !found[2].starts_with(|c: char| c.is_ascii_digit()) {
            return vec![found[1].to_string(), found[2].to_string()];
        }
    }
    let mut parts = vec![];
    let mut at = 0;
    for cut in re!(
        r"(?i)(?:\?\s+(?:and\s+)?|,?\s+and\s+(?:also\s+)?)(?=(?:what|how|who|when|where|which|can|does|do|is|are|will|must)\b)"
    )
    .find_iter(question)
    .filter_map(Result::ok)
    {
        parts.push(question[at..cut.start()].trim().to_string());
        at = cut.end();
    }
    parts.push(question[at..].trim().to_string());
    if parts.len() < 2 || parts.iter().any(|p| p.split_whitespace().count() < 3) {
        return vec![];
    }
    parts.truncate(3);
    parts
}

/// Whether an answer to the question relates facts that may stand in different files.
pub fn relates(question: &str) -> bool {
    classify(question) == Intent::Investigation || !joined_facts(question).is_empty()
}

/// `found` is the single-pass evidence; a lookup gets it back unchanged.
pub async fn extend(
    knowledge: &dyn Knowledge,
    model: &dyn ModelProvider,
    scope: &ScopeRequest,
    question: &str,
    focus: &Focus,
    found: Vec<Passage>,
) -> Result<Vec<Passage>, QueryError> {
    if !relates(question) {
        return Ok(found);
    }
    let queries = match classify(question) {
        Intent::Investigation => sub_queries(question),
        Intent::Lookup => joined_facts(question),
    };
    let mut steps = vec![found];
    for query in queries {
        let within = readable(knowledge, scope, focus, &steps).await?;
        steps.push(search(knowledge, model, &query, &within, PER_STEP).await?);
    }
    if broad(question) {
        let mut within = readable(knowledge, scope, focus, &steps).await?;
        let mut held: BTreeMap<String, usize> = BTreeMap::new();
        let mut swept = vec![];
        // a document with many matching passages fills the pool: search again without the documents already covered
        for _ in 0..SWEEP_ROUNDS {
            let mut found = search(knowledge, model, question, &within, SWEEP).await?;
            let filled = found.len() == SWEEP;
            found.retain(|p| {
                let taken = held.entry(p.version_id.clone()).or_default();
                *taken += 1;
                *taken <= PER_DOCUMENT
            });
            swept.extend(found);
            within.version_ids.retain(|v| !held.contains_key(v));
            if !filled || held.len() >= MAX_PASSAGES || within.version_ids.is_empty() {
                break;
            }
        }
        steps.push(swept);
    }
    readable(knowledge, scope, focus, &steps).await?;
    Ok(interleave(steps))
}

#[cfg(test)]
mod tests {
    use super::super::fakes::{passage, Library, Script};
    use super::*;

    #[test]
    fn comparisons_and_lists_are_recognised_in_ordinary_wording() {
        for (question, sides) in [
            ("How does plan A differ from plan B?", ["plan A", "plan B"]),
            (
                "Which costs more, the X100 or the X200?",
                ["the X100", "the X200"],
            ),
            ("Is Leeds or York better for storage?", ["Leeds", "York"]),
        ] {
            assert_eq!(sub_queries(question), sides, "{question}");
            assert_eq!(classify(question), Intent::Investigation, "{question}");
        }
        for listed in [
            "What are all the notice periods?",
            "How many suppliers are there?",
            "Give me every penalty",
        ] {
            assert!(asks_for_a_list(listed), "{listed}");
        }
        for one in [
            "How many days of leave do staff get?",
            "What is the notice period?",
            "Is it late or not?",
        ] {
            assert!(!asks_for_a_list(one), "{one}");
        }
    }

    #[test]
    fn the_wording_names_the_steps() {
        assert_eq!(
            sub_queries("Compare the X100 warranty with the X200 warranty?"),
            ["the X100 warranty", "the X200 warranty"]
        );
        assert_eq!(
            sub_queries("Why did the launch slip?")[1],
            "the launch slip"
        );
        assert_eq!(
            sub_queries("List all supplier penalties."),
            ["supplier penalties"]
        );
        assert!(sub_queries("Where is it used across sites?").is_empty());
    }

    #[tokio::test]
    async fn a_sweep_reaches_past_one_document_that_fills_the_pool() {
        let mut passages: Vec<Passage> = (0..SWEEP + 5)
            .map(|i| passage(&format!("a{i}"), "va", "penalty"))
            .collect();
        passages.push(passage("b1", "vb", "penalty"));
        let library = Library::with(passages);
        let focus = Focus {
            boundary: Boundary {
                version_ids: vec!["va".into(), "vb".into()],
            },
            ..Focus::default()
        };
        let found = extend(
            &library,
            &Script::default(),
            &ScopeRequest::All,
            "Which sources mention penalties?",
            &focus,
            vec![],
        )
        .await
        .unwrap();
        assert!(found.iter().any(|p| p.version_id == "vb"));
    }

    #[tokio::test]
    async fn a_step_stops_when_what_was_read_is_revoked() {
        let library = Library::with(vec![
            passage("c1", "v1", "X100: two years."),
            passage("c2", "v2", "X200: one year."),
        ]);
        let focus = Focus {
            boundary: Boundary {
                version_ids: vec!["v1".into(), "v2".into()],
            },
            ..Focus::default()
        };
        let model = Script::default();
        let ask = |found| {
            extend(
                &library,
                &model,
                &ScopeRequest::All,
                "Compare X100 and X200",
                &focus,
                found,
            )
        };
        let first = library.passages[..1].to_vec();
        assert_eq!(ask(first.clone()).await.unwrap().len(), 2);
        library.versions.lock().unwrap().remove(0);
        assert!(matches!(ask(first).await, Err(QueryError::Unauthorized)));
    }
}
