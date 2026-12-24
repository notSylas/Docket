//! Sentences of a text document quoted as stored, and those that state an exception, deadline, obligation or condition.

use std::collections::HashSet;

use fancy_regex::Regex;
use serde_json::json;

use super::observe::{pattern, Found};
use crate::pyfmt::one_line;

const BOUNDARY: &str = r#"(?<=[.!?])\s+(?=[A-Z0-9"'(])|\n+"#;

const CONDITIONS: [(&str, &str); 4] = [
    (
        "exception",
        r"(?i)\b(unless|except|however|forfeits?|excluding|does not apply|otherwise)\b",
    ),
    (
        "deadline",
        r"(?i)\bscheduled (for|on)\b|\b(by|within|before|no later than|due|expires?|until|deadline)\b[^.]*\b(\d|monday|tuesday|wednesday|thursday|friday|saturday|sunday|january|february|march|april|may|june|july|august|september|october|november|december|day|week|month)|\b(\d+|one|two|three|four|five|six|seven|fourteen|twenty|thirty|sixty|ninety)([- ]\w+)? (days?|weeks?|months?)('|’)? (of )?(written )?notice",
    ),
    (
        "obligation",
        r"(?i)\b(must|shall|is required|are required|is responsible|are responsible|provides?|keeps?|pays?|payable|agrees? to)\b",
    ),
    (
        "condition",
        r"(?i)\b(if|when|provided that|subject to|in the event)\b",
    ),
];

fn split<'a>(boundary: &Regex, text: &'a str) -> Vec<&'a str> {
    let mut parts = Vec::new();
    let mut from = 0;
    for found in boundary.find_iter(text).filter_map(Result::ok) {
        parts.push(&text[from..found.start()]);
        from = found.end();
    }
    parts.push(&text[from..]);
    parts
}

/// Read the `(chunk id, text)` passages of one document.
pub(super) fn read<'a>(chunks: impl Iterator<Item = (&'a str, &'a str)>, found: &mut Found) {
    let boundary = pattern(BOUNDARY);
    let kinds: Vec<(&str, Regex)> = CONDITIONS
        .iter()
        .map(|(kind, source)| (*kind, pattern(source)))
        .collect();
    let mut seen = HashSet::new();
    for (chunk, text) in chunks {
        for sentence in split(&boundary, text) {
            let sentence = one_line(sentence);
            if !(12..=400).contains(&sentence.chars().count())
                || sentence.starts_with('#')
                || seen.contains(&sentence)
            {
                continue;
            }
            // Every sentence, for setting a document beside a message: "the budget is 2,400" states no condition.
            found
                .sentences
                .push(json!({"text": sentence, "chunk_ids": [chunk]}));
            let matched: Vec<&str> = kinds
                .iter()
                .filter(|(_, p)| p.is_match(&sentence).unwrap_or(false))
                .map(|(kind, _)| *kind)
                .collect();
            let Some((first, also)) = matched.split_first() else {
                continue;
            };
            found
                .items
                .push(json!({"kind": first, "also": also, "text": sentence, "chunk_ids": [chunk]}));
            seen.insert(sentence);
        }
    }
    if !found.items.is_empty() {
        found
            .possible
            .push("list the deadlines, obligations and exceptions".into());
    }
}
