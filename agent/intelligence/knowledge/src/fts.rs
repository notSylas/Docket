//! The keyword leg: the same FTS5 query expression and SQL as `knowledge/retrieval/hybrid.py`.

use std::collections::BTreeSet;
use std::sync::LazyLock;

use fancy_regex::Regex;
use rusqlite::{params_from_iter, Connection};

use crate::storage::{placeholders, storage, Result};

const STOPWORDS: &[&str] = &[
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being", "what", "which", "who",
    "whom", "whose", "when", "where", "why", "how", "of", "to", "in", "on", "at", "by", "for",
    "with", "from", "as", "into", "and", "or", "not", "do", "does", "did", "this", "that", "these",
    "those",
];
const MAX_IN_LIST: usize = 5000;

/// Python's `\w+`: letters, numbers and underscore.
static WORD: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"[\p{L}\p{N}_]+").expect("pattern"));
static GROUPED_NUMBER: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(
        r"(?<![\p{L}\p{N}_.,])-?\d{1,3}(?:,\d{3})+(?:\.\d+)?(?![\p{L}\p{N}_])(?!,\d)(?!\.\d)",
    )
    .expect("pattern")
});

fn words(text: &str) -> Vec<String> {
    WORD.find_iter(&text.to_lowercase())
        .filter_map(|m| m.ok().map(|m| m.as_str().to_string()))
        .collect()
}

/// `1,234.56` as it is stored in a cell, `1234.56`.
fn number_forms(text: &str) -> Vec<String> {
    let mut forms: Vec<String> = Vec::new();
    for found in GROUPED_NUMBER.find_iter(text).filter_map(|m| m.ok()) {
        let form = found.as_str().replace(',', "");
        if !forms.contains(&form) {
            forms.push(form);
        }
    }
    forms
}

/// The text to embed for a question (the caller embeds; this keeps it equal to the Python vector leg's).
pub fn embedding_text(question: &str) -> String {
    let forms = number_forms(question);
    if forms.is_empty() {
        question.to_string()
    } else {
        format!("{question} {}", forms.join(" "))
    }
}

/// Content words, each quoted, joined with OR; empty when the question has no word at all.
pub fn match_expression(question: &str) -> String {
    let mut all = words(question);
    let forms = number_forms(question);
    if !forms.is_empty() {
        for extra in words(&forms.join(" ")) {
            if !all.contains(&extra) {
                all.push(extra);
            }
        }
    }
    let mut terms: Vec<&String> = all
        .iter()
        .filter(|w| !STOPWORDS.contains(&w.as_str()))
        .collect();
    if terms.is_empty() {
        terms = all.iter().collect();
    }
    terms
        .iter()
        .map(|t| format!("\"{t}\""))
        .collect::<Vec<_>>()
        .join(" OR ")
}

/// Chunk ids by bm25, best first. `scope` of `None` means every active, servable version.
pub(crate) fn search(
    connection: &Connection,
    question: &str,
    limit: usize,
    scope: Option<&BTreeSet<&str>>,
) -> Result<Vec<String>> {
    run(connection, match_expression(question), limit, scope)
}

/// The words of `text` as one phrase.
pub(crate) fn phrase(
    connection: &Connection,
    text: &str,
    limit: usize,
    scope: Option<&BTreeSet<&str>>,
) -> Result<Vec<String>> {
    let words = words(text);
    let expression = (!words.is_empty()).then(|| format!("\"{}\"", words.join(" ")));
    run(connection, expression.unwrap_or_default(), limit, scope)
}

fn run(
    connection: &Connection,
    expression: String,
    limit: usize,
    scope: Option<&BTreeSet<&str>>,
) -> Result<Vec<String>> {
    if expression.is_empty() || scope.is_some_and(BTreeSet::is_empty) {
        return Ok(Vec::new());
    }
    let mut values = vec![expression];
    let restriction = match scope {
        None => String::new(),
        Some(ids) if ids.len() > MAX_IN_LIST => {
            values.push(serde_json::to_string(ids).map_err(storage)?);
            "AND evidence_versions.id IN (SELECT value FROM json_each(?)) ".to_string()
        }
        Some(ids) => {
            values.extend(ids.iter().map(|id| id.to_string()));
            format!("AND evidence_versions.id IN ({}) ", placeholders(ids.len()))
        }
    };
    let sql = format!(
        "SELECT fts_chunks.chunk_id FROM fts_chunks \
         JOIN chunks ON chunks.id = fts_chunks.chunk_id \
         JOIN sources ON sources.id = chunks.source_id \
         JOIN evidence_versions ON evidence_versions.id = chunks.evidence_version_id \
         WHERE fts_chunks MATCH ? AND sources.status = 'ACTIVE' \
         AND evidence_versions.status IN ('READY', 'TEXT_READY') {restriction}ORDER BY bm25(fts_chunks) LIMIT {limit}"
    );
    let mut statement = connection.prepare(&sql).map_err(storage)?;
    let rows = statement
        .query_map(params_from_iter(values), |r| r.get(0))
        .map_err(storage)?;
    rows.collect::<std::result::Result<_, _>>().map_err(storage)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn expression_matches_python() {
        assert_eq!(
            match_expression("What is the total of 1,234.50?"),
            r#""total" OR "1" OR "234" OR "50" OR "1234""#
        );
        assert_eq!(
            match_expression("what is the"),
            r#""what" OR "is" OR "the""#
        );
        assert_eq!(match_expression("?!"), "");
    }

    #[test]
    fn lists_are_not_grouped_numbers() {
        assert_eq!(
            embedding_text("steps 1,2,3 and 1,234,5"),
            "steps 1,2,3 and 1,234,5"
        );
        assert_eq!(
            embedding_text("paid 6,545,000 once"),
            "paid 6,545,000 once 6545000"
        );
    }
}
