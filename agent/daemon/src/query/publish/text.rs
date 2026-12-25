//! Figures, citation tags and claim boundaries as the publication checks read them.

pub use docket_core::audit::text::figures;
use docket_core::decimal::Decimal;
use fancy_regex::Regex;
use std::sync::LazyLock;

/// A built-in pattern. Compiled once; a pattern that does not compile is a programming error caught by the tests.
#[allow(clippy::expect_used)]
pub fn regex(pattern: &str) -> Regex {
    Regex::new(pattern).expect("a built-in pattern compiles")
}

macro_rules! re {
    ($pattern:expr) => {{
        static RE: std::sync::LazyLock<fancy_regex::Regex> =
            std::sync::LazyLock::new(|| $crate::query::publish::text::regex($pattern));
        &*RE
    }};
}
pub(crate) use re;

pub fn is_match(re: &Regex, text: &str) -> bool {
    re.is_match(text).unwrap_or(false)
}

pub fn find_all<'a>(re: &'a Regex, text: &'a str) -> impl Iterator<Item = &'a str> + 'a {
    re.find_iter(text)
        .filter_map(Result::ok)
        .map(|m| m.as_str())
}

pub fn replace_all(re: &Regex, text: &str, with: &str) -> String {
    re.replace_all(text, with).into_owned()
}

pub static CITATION_TAG: LazyLock<Regex> = LazyLock::new(|| regex(r"\[[^\[\]]*#[^\[\]]*\]"));

pub fn without_tags(text: &str) -> String {
    replace_all(&CITATION_TAG, text, " ")
}

/// Page locators are not figures.
pub fn without_pages(text: &str) -> String {
    replace_all(re!(r"(?i)\bpages?\s+\d+(?:\s*[-\u2013]\s*\d+)?"), text, " ")
}

pub fn contains(set: &[Decimal], value: &Decimal) -> bool {
    set.iter().any(|d| d == value)
}

/// Words whose full stop does not end a sentence.
const ABBREVIATIONS: &str = " dr mr mrs ms prof sr jr st mt vs e.g i.e cf approx dept fig inc ltd co corp no vol eq sec para art ref rev gen lt col capt sgt hon messrs viz ca al jan feb mar apr jun jul aug sep sept oct nov dec ";

/// Whether the full stop at `dot` ends the sentence that started at `start`.
fn full_stop(line: &str, start: usize, dot: usize) -> bool {
    let before = &line[start..dot];
    let after = line[dot + 1..].trim_start();
    let next = after.chars().next();
    // "1." and "a." open a list item
    if is_match(
        re!(r"^\s*(?:(?:[-*•]|#{1,6})\s+)?\**(?:\d{1,3}|[A-Za-z])$"),
        before,
    ) {
        return false;
    }
    let word = before
        .rsplit(|c: char| c.is_whitespace() || "([\"'*".contains(c))
        .next()
        .unwrap_or("");
    let lower = word.to_lowercase();
    if lower == "etc" {
        return !next.is_some_and(char::is_lowercase);
    }
    // "No." answers a question unless a number follows; months are abbreviated only before one
    if lower == "no"
        || "jan feb mar apr jun jul aug sep sept oct nov dec"
            .split(' ')
            .any(|m| m == lower)
    {
        return !next.is_some_and(|c| c.is_ascii_digit());
    }
    if !lower.is_empty() && ABBREVIATIONS.contains(&format!(" {lower} ")) {
        return false;
    }
    // "J. Smith", not "Plan A. The fee ..."
    let initial = word.len() == 1 && word.starts_with(|c: char| c.is_ascii_uppercase() && c != 'I');
    !(initial
        && next.is_some_and(char::is_uppercase)
        && !is_match(
            re!(
                r"^(?:The|This|These|That|Those|It|They|He|She|We|You|There|However|But|Except|Only|Unless|A|An|In|On|If|For|All|No|Not|Each|Every)\b"
            ),
            after,
        ))
}

/// Where each sentence of one line starts and ends, trailing citation tags kept with their sentence.
pub fn sentence_spans(line: &str) -> Vec<(usize, usize)> {
    let mut out = vec![];
    let tag_at = |at: usize| {
        CITATION_TAG
            .find(&line[at..])
            .ok()
            .flatten()
            .filter(|m| m.start() == 0)
            .map(|m| at + m.end())
    };
    let mut add = |a: usize, b: usize| {
        let piece = &line[a..b];
        if !piece.trim().is_empty() {
            let from = a + piece.len() - piece.trim_start().len();
            out.push((from, from + piece.trim().len()));
        }
    };
    let (mut start, mut pos) = (0, 0);
    while pos < line.len() {
        let Some(c) = line[pos..].chars().next() else {
            break;
        };
        if c == '[' {
            if let Some(end) = tag_at(pos) {
                pos = end;
                continue;
            }
        }
        let spaced = || {
            line[pos + c.len_utf8()..]
                .chars()
                .next()
                .is_none_or(char::is_whitespace)
        };
        let ends = match c {
            '.' => spaced() && full_stop(line, start, pos),
            '!' | '?' => spaced(),
            '。' | '！' | '？' | '।' | '॥' => true,
            _ => false,
        };
        let mut end = pos + c.len_utf8();
        if !ends {
            pos = end;
            continue;
        }
        loop {
            let at = end + line[end..].len() - line[end..].trim_start().len();
            let Some(tag_end) = tag_at(at) else {
                break;
            };
            end = tag_end;
        }
        add(start, end);
        start = end;
        pos = end;
    }
    add(start, line.len());
    out
}

/// Sentences and lines, trailing citation tags kept with their sentence.
pub fn segments(text: &str) -> Vec<String> {
    text.lines()
        .flat_map(|line| {
            sentence_spans(line)
                .into_iter()
                .map(|(a, b)| line[a..b].to_string())
        })
        .collect()
}
