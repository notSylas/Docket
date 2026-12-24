//! Which files a question names. Mirrors `intelligence/query/signals.py` (`extract_signals`, `find_named_sources`): a
//! mention only narrows what is searched, and a file that cannot be searched is never silently left out. Pure.

use std::collections::{BTreeMap, BTreeSet};
use std::sync::LazyLock;

use fancy_regex::{escape, Regex};

const MIN_STEM_TOKENS: usize = 2;
const NOUNS: &str =
    "file|workbook|spreadsheet|sheet|deck|presentation|memo|document|doc|xlsx|pptx|docx";
const QUOTE_OPEN: &str = "\"'`“‘";
const QUOTE_CLOSE: &str = "\"'`”’";
const EXTENSIONS: &str = "txt|pdf|docx?|xlsx?|csv|pptx?|md|html?|eml|msg|rtf";
const PROSE_WORDS: &str = "the a an of to in for is are was were be this that it its and or on at by with from as not do \
does did can may must should will would which what who whom how when where why if then than";

/// Files named in a question, by lower-cased name.
#[derive(Debug, Default, Clone, PartialEq, Eq)]
pub struct Named {
    /// Held by at least one version that may be searched.
    pub available: Vec<String>,
    /// Held only by versions that may not be searched (removed, superseded, pending, failed).
    pub unavailable: Vec<String>,
    /// Quoted (or, next to a real file, bare) file names the library never held.
    pub unknown: Vec<String>,
    /// The one available file the question's words narrow the search to.
    pub single: Option<String>,
}

fn pattern(text: &str) -> Regex {
    Regex::new(text).expect("pattern")
}

fn found(regex: &str, text: &str) -> Option<(usize, usize)> {
    pattern(regex)
        .find(text)
        .ok()
        .flatten()
        .map(|m| (m.start(), m.end()))
}

fn split_name(name: &str) -> (&str, &str) {
    match name.rfind('.') {
        Some(at) if at > 0 && at + 1 < name.len() => name.split_at(at),
        _ => (name, ""),
    }
}

fn tokens(stem: &str) -> Vec<String> {
    stem.to_lowercase()
        .split(|c: char| c.is_whitespace() || matches!(c, '-' | '_' | '.'))
        .filter(|t| !t.is_empty())
        .map(str::to_string)
        .collect()
}

/// A cheap test before the patterns are compiled, which is done per file name and question: every pattern of [`explicit`]
/// needs every part of the stem in the question. Only ASCII is judged, where lower-casing and `(?i)` agree.
fn may_hold(question: &str, parts: &[String]) -> bool {
    if !question.is_ascii() || !parts.iter().all(|p| p.is_ascii()) {
        return true;
    }
    let lowered = question.to_ascii_lowercase();
    parts.iter().all(|p| lowered.contains(p.as_str()))
}

/// The full name with its extension, the quoted stem, or the stem next to a word such as "file".
fn explicit(question: &str, name: &str) -> Option<(usize, usize)> {
    let (stem, suffix) = split_name(name);
    let parts = tokens(stem);
    if parts.len() < MIN_STEM_TOKENS || !may_hold(question, &parts) {
        return None;
    }
    let body = parts
        .iter()
        .map(|t| escape(t).into_owned())
        .collect::<Vec<_>>()
        .join(r"[-_.\s]+");
    let left = r"(?<![A-Za-z0-9])(?<![-_.]\w)";
    let right = r"(?![A-Za-z0-9])(?![-_.]\w)";
    if !suffix.is_empty() {
        let full = format!(
            r"(?i)(?<![A-Za-z0-9_-]){body}{}(?![A-Za-z0-9])",
            escape(suffix)
        );
        if let Some(span) = found(&full, question) {
            return Some(span);
        }
    }
    [
        format!(r"(?i)[{QUOTE_OPEN}]\s*{body}\s*[{QUOTE_CLOSE}]"),
        format!(r"(?i)(?<![A-Za-z0-9])(?:{NOUNS})s?\s+(?:\w+\s+)?{left}{body}{right}"),
        format!(r"(?i){left}{body}{right}\s+(?:\w+\s+)?(?:{NOUNS})s?(?![A-Za-z0-9])"),
    ]
    .iter()
    .find_map(|regex| found(regex, question))
}

/// The whole file name as written, at word boundaries.
fn verbatim(question: &str, name: &str) -> Option<(usize, usize)> {
    let name = name.trim().to_lowercase();
    let lowered = question.to_lowercase();
    if name.is_empty() || !name.contains('.') || lowered.len() != question.len() {
        return None;
    }
    lowered.match_indices(&name).find_map(|(at, _)| {
        let end = at + name.len();
        let before = lowered[..at].chars().next_back();
        let after = lowered[end..].chars().next();
        let left = !before.is_some_and(|c| c == '_' || c == '-' || c.is_ascii_alphanumeric());
        let right = !after.is_some_and(|c| c.is_ascii_alphanumeric());
        (left && right).then_some((at, end))
    })
}

fn may_name_a_file(question: &str) -> bool {
    static HINTS: LazyLock<Regex> = LazyLock::new(|| {
        pattern(&format!(
            r"(?i)(?<![A-Za-z0-9])[{QUOTE_OPEN}]|\.[A-Za-z0-9]{{1,8}}(?![A-Za-z0-9])|(?<![A-Za-z0-9])(?:{NOUNS})s?(?![A-Za-z0-9])"
        ))
    });
    HINTS.is_match(question).unwrap_or(false)
}

/// Whether a quoted string ending in a known extension is a file name rather than quoted prose.
fn looks_like_file(quoted: &str) -> bool {
    static SENTENCE: LazyLock<Regex> = LazyLock::new(|| pattern(r"\.\s+\S"));
    static NAMELIKE: LazyLock<Regex> =
        LazyLock::new(|| pattern(r"[0-9_(),\-]|[A-Z]{2,}|[a-z][A-Z]"));
    let q = quoted.trim();
    if q.is_empty()
        || q.contains(['?', '!', ';', ':', '\n'])
        || SENTENCE.is_match(q).unwrap_or(false)
        || q.split_whitespace().count() > 12
    {
        return false;
    }
    if NAMELIKE.is_match(q).unwrap_or(false) {
        return true;
    }
    !tokens(split_name(q).0)
        .iter()
        .any(|w| PROSE_WORDS.split(' ').any(|p| p == w))
}

/// Keys whose match does not lie inside a longer name's match.
fn outermost(spans: &BTreeMap<String, (usize, usize)>) -> Vec<&String> {
    spans
        .iter()
        .filter(|(_, a)| !spans.values().any(|b| *a != b && b.0 <= a.0 && a.1 <= b.1))
        .map(|(k, _)| k)
        .collect()
}

fn captures(regex: &Regex, text: &str) -> Vec<String> {
    regex
        .captures_iter(text)
        .filter_map(|c| c.ok()?.get(1).map(|m| m.as_str().to_string()))
        .collect()
}

/// `eligible` are the names that may be searched, `ineligible` the names of versions that may not.
pub fn named_files(question: &str, eligible: &[&str], ineligible: &[&str]) -> Named {
    let lowered = question.to_lowercase();
    let explicit_spans: BTreeMap<String, (usize, usize)> = eligible
        .iter()
        .filter_map(|n| Some((n.to_lowercase(), explicit(question, n)?)))
        .collect();
    let single = match outermost(&explicit_spans)[..] {
        [one] => Some(one.clone()),
        _ => None,
    };
    let mut named = Named {
        single,
        ..Named::default()
    };
    if !may_name_a_file(question) {
        return named;
    }
    let available: BTreeSet<String> = eligible.iter().map(|n| n.to_lowercase()).collect();
    let held: BTreeSet<String> = available
        .iter()
        .cloned()
        .chain(ineligible.iter().map(|n| n.to_lowercase()))
        .collect();
    let mut spans = BTreeMap::new();
    for key in &held {
        let parts = tokens(split_name(key).0);
        if parts.len() < MIN_STEM_TOKENS || !parts.iter().all(|t| lowered.contains(t.as_str())) {
            continue;
        }
        if let Some(span) = explicit(question, key).or_else(|| verbatim(question, key)) {
            spans.insert(key.clone(), span);
        }
    }
    let keep = outermost(&spans);
    let overlaps = |name: &str| spans.keys().any(|k| k.contains(name) || name.contains(k));
    static QUOTED: LazyLock<Regex> = LazyLock::new(|| {
        pattern(&format!(
            r"(?i)[{QUOTE_OPEN}]\s*([^{QUOTE_OPEN}{QUOTE_CLOSE}\n]{{3,200}}?\.(?:{EXTENSIONS}))\s*[{QUOTE_CLOSE}]"
        ))
    });
    static BARE: LazyLock<Regex> = LazyLock::new(|| {
        pattern(&format!(
            r"(?i)(?<![\w./\\-])([A-Za-z0-9][\w-]*(?:[.][\w-]+)*\.(?:{EXTENSIONS}))(?![\w-])"
        ))
    });
    for quoted in captures(&QUOTED, question) {
        let name = quoted.trim().to_lowercase();
        if held.contains(&name) || overlaps(&name) || !looks_like_file(&quoted) {
            continue;
        }
        if tokens(split_name(&name).0).len() < MIN_STEM_TOKENS && keep.is_empty() {
            continue;
        }
        if !named.unknown.contains(&name) {
            named.unknown.push(name);
        }
    }
    if !keep.is_empty() {
        for bare in captures(&BARE, question) {
            let name = bare.trim().to_lowercase();
            if held.contains(&name) || named.unknown.contains(&name) || overlaps(&name) {
                continue;
            }
            if name.contains(|c: char| c == '-' || c == '_' || c.is_ascii_digit())
                && looks_like_file(&bare)
            {
                named.unknown.push(name);
            }
        }
    }
    for key in keep {
        if available.contains(key) {
            named.available.push(key.clone());
        } else {
            named.unavailable.push(key.clone());
        }
    }
    named
}
