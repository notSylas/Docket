//! What a question or a passage refers to beyond its own words: printed identifiers (`knowledge/retrieval/id_followup.py`)
//! and a document's own front matter (`knowledge/documents/reference_resolution.py`). Pure.

use std::sync::LazyLock;

use fancy_regex::Regex;

fn pattern(text: &str) -> Regex {
    Regex::new(text).expect("pattern")
}

/// Identifier-like tokens ("AB-12", "Clause 4.1", "Section 7") in the order they appear, each once.
pub fn identifiers(text: &str) -> Vec<String> {
    static IDS: LazyLock<[Regex; 3]> = LazyLock::new(|| {
        [
            pattern(r"\b[A-Z]{1,4}-\d+\b"),
            pattern(r"(?i)\bClauses?\s+\d+(?:\.\d+)*"),
            pattern(r"(?i)\bSection\s+\d+(?:\.\d+)*"),
        ]
    });
    let mut found: Vec<(usize, String)> = vec![];
    for regex in IDS.iter() {
        for m in regex.find_iter(text).filter_map(|m| m.ok()) {
            let mut ident = m.as_str().split_whitespace().collect::<Vec<_>>().join(" ");
            if ident.to_lowercase().starts_with("clauses ") {
                ident = format!("Clause {}", &ident[8..]);
            }
            found.push((m.start(), ident));
        }
    }
    found.sort();
    let mut out: Vec<String> = vec![];
    for (_, ident) in found {
        if !out.iter().any(|o| o.eq_ignore_ascii_case(&ident)) {
            out.push(ident);
        }
    }
    out
}

/// Whether `text` holds the identifier as whole words.
pub fn mentions(text: &str, identifier: &str) -> bool {
    let normal = |t: &str| {
        let words: Vec<String> = t
            .to_lowercase()
            .split(|c: char| !(c.is_alphanumeric() || c == '_'))
            .filter(|w| !w.is_empty())
            .map(str::to_string)
            .collect();
        format!(" {} ", words.join(" "))
    };
    normal(text).contains(&normal(identifier))
}

/// True for a question about the title, author, date or name of a document.
pub fn asks_document_metadata(question: &str) -> bool {
    static ASKS: LazyLock<Regex> = LazyLock::new(|| {
        pattern(
            r"(?i)\b(?:(?:titles?|authors?)\s+of|what(?:'s|\s+is|\s+are|\s+was|\s+were)\s+(?:the\s+)?(?:full\s+|official\s+|exact\s+)?names?\s+of\s+(?:the|this|that)\s+(?:document|file|paper|report|standard|specification)|what\s+(?:is|are|was|were)\s+[^?.]{1,60}?\s+called|who\s+(?:wrote|authored|is\s+the\s+author|are\s+the\s+authors|were\s+the\s+authors)|when\s+(?:was|were)\s+[^?.]{1,60}?\s+(?:published|dated|issued|released|written|authored))\b",
        )
    });
    static NOT_THE_DOCUMENT: LazyLock<Regex> = LazyLock::new(|| {
        pattern(
            r"(?i)\b(?:titles?|authors?)\s+of\s+(?:the\s+)?(?:section|clause|article|chapter|part|paragraph|exhibit|schedule|appendix|table|figure|page|property|land|vehicle|borrower|lender|party|parties|company|employee|tenant|landlord|person|officer|director|seller|buyer|licensor|licensee)",
        )
    });
    ASKS.is_match(question).unwrap_or(false)
        && !NOT_THE_DOCUMENT.is_match(question).unwrap_or(false)
}

/// Of a document's opening passages `(id, text)` in position order, the front matter: the first that says something,
/// and more only while what was taken is short.
pub fn front_matter(openings: &[(&str, &str)], count: usize) -> Vec<String> {
    static JUNK: LazyLock<Regex> =
        LazyLock::new(|| pattern(r"(?i)^[\s_\-–—=*#|.]*$|^\s*page\s*\d+\s*$"));
    let mut out = vec![];
    let mut words = 0;
    for (id, body) in openings {
        let said: usize = body
            .lines()
            .filter(|line| !JUNK.is_match(line).unwrap_or(false))
            .map(|line| line.split_whitespace().count())
            .sum();
        if said < 4 {
            continue;
        }
        out.push(id.to_string());
        words += said;
        if out.len() == count || words >= 60 {
            break;
        }
    }
    out
}
