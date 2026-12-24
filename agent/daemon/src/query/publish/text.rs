//! Figures, citation tags and claim boundaries as the publication checks read them.

use super::screen;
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

fn push(set: &mut Vec<Decimal>, value: Decimal) {
    if !contains(set, &value) {
        set.push(value);
    }
}

/// Numbers in `text` as values (1,234.50 is 1234.5); dates and ISO periods count by their year only; number words count.
pub fn figures(text: &str) -> Vec<Decimal> {
    let text = replace_all(re!(r"(?<=\d)\s*\.\s*(?=\d)"), text, ".");
    let text = replace_all(
        re!(
            r"(?<![\w.,/-])((?:19|20)\d{2})[-/](?:0?[1-9]|1[0-2])(?:[-/](?:0?[1-9]|[12]\d|3[01]))?(?![\w]|[.,]\d)"
        ),
        &text,
        "$1",
    );
    let mut out = vec![];
    for found in find_all(re!(r"(?<![\w.,])-?\d[\d,]*(?:\.\d+)?(?![\w])"), &text) {
        if let Ok(value) = Decimal::parse(&found.replace(',', "")) {
            push(&mut out, value);
        }
    }
    for (_, _, value) in screen::number_word_values(&text) {
        push(&mut out, Decimal::from_u64(value));
    }
    out
}

/// Sentences and lines, trailing citation tags kept with their sentence.
pub fn segments(text: &str) -> Vec<String> {
    let mut out = vec![];
    let mut add = |s: &str| {
        if !s.trim().is_empty() {
            out.push(s.trim().to_string());
        }
    };
    let tag_at = |line: &str, at: usize| {
        CITATION_TAG
            .find(&line[at..])
            .ok()
            .flatten()
            .filter(|m| m.start() == 0)
            .map(|m| at + m.end())
    };
    for line in text.lines() {
        let (mut start, mut pos) = (0, 0);
        while pos < line.len() {
            let Some(c) = line[pos..].chars().next() else {
                break;
            };
            if c == '[' {
                if let Some(end) = tag_at(line, pos) {
                    pos = end;
                    continue;
                }
            }
            let ends = matches!(c, '.' | '!' | '?')
                && line[pos + 1..]
                    .chars()
                    .next()
                    .is_none_or(char::is_whitespace);
            if !ends {
                pos += c.len_utf8();
                continue;
            }
            let mut end = pos + 1;
            loop {
                let at = end + line[end..].len() - line[end..].trim_start().len();
                let Some(tag_end) = tag_at(line, at) else {
                    break;
                };
                end = tag_end;
            }
            add(&line[start..end]);
            start = end;
            pos = end;
        }
        add(&line[start..]);
    }
    out
}
