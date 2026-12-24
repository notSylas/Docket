//! Figures, words and claim lines as the audit reads them.

use crate::decimal::Decimal;
use fancy_regex::Regex;

/// A built-in pattern, compiled once; a pattern that does not compile is a programming error the tests catch.
#[allow(clippy::expect_used)]
pub(crate) fn compile(pattern: &str) -> Regex {
    Regex::new(pattern).expect("a built-in pattern compiles")
}

macro_rules! re {
    ($pattern:expr) => {{
        static RE: std::sync::LazyLock<fancy_regex::Regex> =
            std::sync::LazyLock::new(|| $crate::audit::text::compile($pattern));
        &*RE
    }};
}
pub(crate) use re;

pub(crate) fn is_match(re: &Regex, text: &str) -> bool {
    re.is_match(text).unwrap_or(false)
}

pub(crate) fn find<'a>(
    re: &'a Regex,
    text: &'a str,
) -> impl Iterator<Item = fancy_regex::Match<'a>> {
    re.find_iter(text).filter_map(Result::ok)
}

pub(crate) fn captures<'a>(
    re: &'a Regex,
    text: &'a str,
) -> impl Iterator<Item = fancy_regex::Captures<'a>> {
    re.captures_iter(text).filter_map(Result::ok)
}

pub(crate) fn replace(re: &Regex, text: &str, with: &str) -> String {
    re.replace_all(text, with).into_owned()
}

pub(crate) fn tags(text: &str) -> impl Iterator<Item = &str> {
    find(re!(r"\[[^\[\]]*#[^\[\]]*\]"), text).map(|m| m.as_str())
}

pub(crate) fn without_tags(text: &str) -> String {
    replace(re!(r"\[[^\[\]]*#[^\[\]]*\]"), text, " ")
}

pub(crate) fn push(set: &mut Vec<Decimal>, value: Decimal) {
    if !set.contains(&value) {
        set.push(value);
    }
}

/// A printed number as a value without trailing zeros (Python `Decimal.normalize`), separators ignored.
pub(crate) fn number(text: &str) -> Option<Decimal> {
    let text = text.replace(',', "");
    let text = if text.contains('.') {
        text.trim_end_matches('0').trim_end_matches('.')
    } else {
        &text
    };
    Decimal::parse(text).ok()
}

fn number_word(word: &str) -> Option<(u64, u64)> {
    const UNITS: &str = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen";
    const TENS: &str = "twenty thirty forty fifty sixty seventy eighty ninety";
    if let Some(n) = UNITS.split(' ').position(|u| u == word) {
        return Some((n as u64, 1));
    }
    if let Some(n) = TENS.split(' ').position(|u| u == word) {
        return Some(((n as u64 + 2) * 10, 1));
    }
    let scale = match word {
        "thousand" => 1_000,
        "million" => 1_000_000,
        "billion" => 1_000_000_000,
        "lakh" | "lakhs" => 100_000,
        "crore" | "crores" => 10_000_000,
        _ => return None,
    };
    Some((0, scale))
}

/// The value of a run of number words, when it reads as a figure (20 or more, or with a scale word).
fn parse_words(run: &str) -> Option<u64> {
    let (mut total, mut current, mut scaled) = (0u64, 0u64, false);
    for word in run
        .to_lowercase()
        .split(|c: char| c.is_whitespace() || c == '-')
    {
        match word {
            "" | "and" => {}
            "hundred" => {
                current = current.max(1).checked_mul(100)?;
                scaled = true;
            }
            _ => match number_word(word)? {
                (value, 1) => current = current.checked_add(value)?,
                (_, scale) => {
                    total = total.checked_add(current.max(1).checked_mul(scale)?)?;
                    current = 0;
                    scaled = true;
                }
            },
        }
    }
    let value = total.checked_add(current)?;
    (value >= 20 || scaled).then_some(value)
}

/// Numbers in `text` as values (1,234.50 is 1234.5); dates and ISO periods count by their year only; number words count.
pub fn figures(text: &str) -> Vec<Decimal> {
    let text = replace(re!(r"(?<=\d)\s*\.\s*(?=\d)"), text, ".");
    let text = replace(
        re!(
            r"(?<![\w.,/-])((?:19|20)\d{2})[-/](?:0?[1-9]|1[0-2])(?:[-/](?:0?[1-9]|[12]\d|3[01]))?(?![\w]|[.,]\d)"
        ),
        &text,
        "$1",
    );
    let mut out = vec![];
    for found in find(re!(r"(?<![\w.,])-?\d[\d,]*(?:\.\d+)?(?![\w])"), &text) {
        if let Some(value) = number(found.as_str()) {
            push(&mut out, value);
        }
    }
    let words = re!(
        r"(?i)\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million|billion|lakh|lakhs|crore|crores)\b(?:[\s-]+(?:and[\s-]+)?(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million|billion|lakh|lakhs|crore|crores)\b)*"
    );
    for found in find(words, &text) {
        if let Some(value) = parse_words(found.as_str()) {
            push(&mut out, Decimal::from_u64(value));
        }
    }
    out
}

/// The question's own figures, small number words included ("ten months").
pub(crate) fn asked(question: &str) -> Vec<Decimal> {
    const SMALL: &str = "two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen";
    let mut out = figures(question);
    for word in question
        .to_lowercase()
        .split(|c: char| !c.is_ascii_lowercase())
    {
        if let Some(n) = SMALL.split(' ').position(|w| w == word) {
            push(&mut out, Decimal::from_u64(n as u64 + 2));
        }
    }
    out
}

/// The answer's claim lines: no list markers, structural ordinals ("Part 1:") or lines the application writes.
pub(crate) fn claim_lines(answer: &str) -> Vec<String> {
    let text = replace(re!(r"(?m)^\s*\d+[.)]\s"), answer, " ");
    let text = replace(
        re!(
            r"(?mi)^\s*(?:part|step|option|reading|alternative|case|scenario|document|source|item)\s+\d{1,2}(?!\d)\s*[:.)\-\u2013]?\s*"
        ),
        &text,
        " ",
    );
    text.lines()
        .filter(|l| {
            !l.trim().is_empty()
                && !is_match(
                    re!(
                        r"(?i)^\s*(?:Note:|Not established:|Computed by Docket|Column headings|Row label as stored|Not verified|Cited source|Only the first passages)"
                    ),
                    l,
                )
        })
        .map(str::to_string)
        .collect()
}

/// A line without citation tags and page locators, which are not figures.
pub(crate) fn bare(line: &str) -> String {
    let line = replace(re!(r"(?i)\bpages?\s+\d+(?:\s*[-\u2013]\s*\d+)?"), line, " ");
    without_tags(&line)
}

pub(crate) fn stated(lines: &[String]) -> Vec<Decimal> {
    let mut out = vec![];
    for line in lines {
        for figure in figures(&bare(line)) {
            push(&mut out, figure);
        }
    }
    out
}

/// Powers of ten that only a scale word produced and the lines never write in digits.
pub(crate) fn scale_constants(lines: &[String]) -> Vec<Decimal> {
    let text = lines.join(" ");
    let written: Vec<Decimal> = find(
        re!(r"(?<![\w.,])-?\d[\d,]*(?:\.\d+)?(?![\w])"),
        &without_tags(&text),
    )
    .filter_map(|m| Decimal::parse(&m.as_str().replace(',', "")).ok())
    .collect();
    let words = [
        (re!(r"(?i)\bthousand\b"), 1_000),
        (re!(r"(?i)\bmillion\b"), 1_000_000),
        (re!(r"(?i)\bbillion\b"), 1_000_000_000),
        (re!(r"(?i)\bhundred\b"), 100),
    ];
    words
        .into_iter()
        .filter(|(re, _)| is_match(re, &text))
        .map(|(_, v)| Decimal::from_u64(v))
        .filter(|v| !written.contains(v))
        .collect()
}

pub(crate) fn is_year(d: &Decimal) -> bool {
    is_match(re!(r"^(?:19\d{2}|20\d{2}|2100)$"), &d.to_string())
}

pub(crate) fn list<'a>(figures: impl Iterator<Item = &'a Decimal>) -> String {
    figures
        .map(Decimal::to_string)
        .collect::<Vec<_>>()
        .join(", ")
}

/// Lower-case runs of letters and digits.
pub(crate) fn words(text: &str) -> Vec<String> {
    text.to_lowercase()
        .split(|c: char| !c.is_ascii_alphanumeric())
        .filter(|w| !w.is_empty())
        .map(str::to_string)
        .collect()
}

/// Month names shortened and plurals reduced.
pub(crate) fn stem(word: &str) -> String {
    const MONTHS: &str =
        " january february march april may june july august september october november december ";
    if word == "sept" {
        return "sep".into();
    }
    if word.len() >= 3 && MONTHS.contains(&format!(" {word} ")) {
        return word[..3].to_string();
    }
    if word.len() > 4 && word.ends_with("ies") {
        return format!("{}y", &word[..word.len() - 3]);
    }
    if word.len() > 3
        && word.ends_with('s')
        && !(word.ends_with("ss") || word.ends_with("us") || word.ends_with("is"))
    {
        return word[..word.len() - 1].to_string();
    }
    word.to_string()
}

pub(crate) fn drop_possessive(text: &str) -> String {
    replace(re!(r"(?i)[\u2019']s\b"), text, "")
}

pub(crate) fn one_of(word: &str, list: &str) -> bool {
    list.split_whitespace().any(|w| w == word)
}
