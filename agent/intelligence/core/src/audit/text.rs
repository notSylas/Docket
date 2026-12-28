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

/// `digits` times ten to the `zeros`, as digits: "1.5" by 6 is "1500000".
fn shifted(digits: &str, zeros: usize) -> String {
    let digits = digits.replace(',', "");
    let (whole, fraction) = digits.split_once('.').unwrap_or((&digits, ""));
    if fraction.len() > zeros {
        return format!("{whole}{}.{}", &fraction[..zeros], &fraction[zeros..]);
    }
    let out = format!("{whole}{fraction}{}", "0".repeat(zeros - fraction.len()));
    let trimmed = out.trim_start_matches('0');
    if trimmed.is_empty() {
        "0".into()
    } else {
        trimmed.into()
    }
}

/// A figure written with a scale word, as digits.
const SCALED: &str =
    r"(?i)(?<![\w.,])(\d[\d,]*(?:\.\d+)?)[\s-]?(thousand|million|billion|lakhs?|crores?)\b";

fn unscaled(c: &fancy_regex::Captures) -> String {
    let zeros = match c[2].to_lowercase().as_str() {
        "thousand" => 3,
        "lakh" | "lakhs" => 5,
        "million" => 6,
        "crore" | "crores" => 7,
        _ => 9,
    };
    shifted(&c[1], zeros)
}

/// One way of writing a figure: "1.5 million" as "1500000", "three months" as "3 months", "per cent" as "%". Applied to
/// the draft and to the passages alike, so that how a number is written decides nothing.
pub fn canonical_numbers(text: &str) -> String {
    let text = re!(SCALED).replace_all(text, unscaled).into_owned();
    canonical_words(&text)
}

/// A draft line with a figure written as the evidence writes it, where the two are the same value written two ways
/// ("1,500,000" for a printed "1.5 million", or the reverse). Any other figure is left as the draft has it.
pub(crate) fn in_evidence_spelling(line: &str, evidence: &[&str]) -> String {
    let figure = re!(
        r"(?i)(?<![\w.,])\d[\d,]*(?:\.\d+)?(?:[\s-]?(?:thousand|million|billion|lakhs?|crores?)\b)?(?![\w]|[.,]\d)"
    );
    let value = |spelled: &str| {
        let digits = re!(SCALED).replace_all(spelled, unscaled).replace(',', "");
        number(&digits).map(|v| v.to_string())
    };
    let printed: Vec<&str> = evidence
        .iter()
        .flat_map(|text| find(figure, text).map(|m| m.as_str()))
        .collect();
    figure
        .replace_all(line, |c: &fancy_regex::Captures| {
            let said = c[0].to_string();
            let Some(want) = value(&said) else {
                return said;
            };
            let same: Vec<&&str> = printed
                .iter()
                .filter(|p| value(p).as_ref() == Some(&want))
                .collect();
            let as_written = |p: &&&str| {
                p.replace(',', "")
                    .eq_ignore_ascii_case(&said.replace(',', ""))
            };
            match same.first() {
                Some(first) if !same.iter().any(as_written) => first.to_string(),
                _ => said,
            }
        })
        .into_owned()
}

/// A line without the figures that are part of a name a cited passage's heading prints: "25 tonne mobile crane" under
/// "25 Tonne Mobile Crane". Only the whole name counts, a number followed by at least two words of it; never a number
/// with one word, a word that would make it a quantity of time, money or share, or a question asking for that quantity.
pub(crate) fn without_heading_names(line: &str, headings: &[&str], question: &str) -> String {
    let named = re!(r"(?<![\w.,$£€₹-])(\d+)[\s-]([A-Za-z]{2,}(?:[\s-][A-Za-z]{2,})+)");
    let measure = re!(
        r"(?i)^(?:days?|weeks?|months?|years?|hours?|minutes?|percent|per|pct|gbp|usd|eur|inr|pounds?|dollars?|euros?|rupees?|pence|thousand|million|billion|lakhs?|crores?|to|and|or|of|in|on|at|from|for)$"
    );
    let mut out = line.to_string();
    for found in headings.iter().flat_map(|h| captures(named, h)) {
        let words: Vec<&str> = found[2]
            .split(|c: char| c == '-' || c.is_whitespace())
            .collect();
        if is_match(measure, words[0]) {
            continue;
        }
        let name = compile(&format!(
            r"(?i)(?<![\w.,$£€₹-]){}([\s-]{})(?![\w])",
            &found[1],
            words.join(r"[\s-]+")
        ));
        if asks_quantity(&replace(&name, question, " "), &words) {
            continue;
        }
        out = replace(&name, &out, "$1");
    }
    out
}

/// Whether the question asks how much there is of what a name counts: it says the word after the number ("tonnes",
/// "tonnage"), asks for a size, or asks how many of any word of the name.
fn asks_quantity(question: &str, name: &[&str]) -> bool {
    let asked = words(question);
    if (question.to_lowercase().contains("how many")
        || question.to_lowercase().contains("number of"))
        && name
            .iter()
            .any(|n| asked.iter().any(|w| stem(w) == stem(&n.to_lowercase())))
    {
        return true;
    }
    let unit = stem(&name[0].to_lowercase());
    let start = if unit.len() > 4 {
        &unit[..unit.len() - 1]
    } else {
        &unit
    };
    asked.iter().any(|w| {
        w.starts_with(start) || one_of(w, "capacity weight load size rating heavy big long")
    })
}

/// "three months" as "3 months" and "5 per cent" as "5%".
fn canonical_words(text: &str) -> String {
    let text = re!(
        r"(?i)\b(?<!\d[\s-])((?:(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand)(?:[\s-]+(?:and[\s-]+)?)?)+?)(?=[\s-]*(?:(?:working|business|calendar)\s+)?(?:days?|weeks?|months?|years?|hours?|minutes?|percent|per\s?cent)\b)"
    )
    .replace_all(text, |c: &fancy_regex::Captures| {
        let run = c[1].trim_end_matches([' ', '-', '\t', '\n']);
        match word_value(run) {
            Some((value, _)) => format!("{value}{}", &c[1][run.len()..]),
            None => c[1].to_string(),
        }
    })
    .into_owned();
    replace(re!(r"(?i)(?<=\d)\s*per\s?cent\b"), &text, "%")
}

/// The value of a run of number words, when it reads as a figure (20 or more, or with a scale word).
fn parse_words(run: &str) -> Option<u64> {
    word_value(run).and_then(|(value, scaled)| (value >= 20 || scaled).then_some(value))
}

/// The value of a run of number words, and whether it has a hundred or scale word.
fn word_value(run: &str) -> Option<(u64, bool)> {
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
    Some((total.checked_add(current)?, scaled))
}

/// Numbers in `text` as values (1,234.50 is 1234.5); dates and ISO periods count by their year only; number words count.
pub fn figures(text: &str) -> Vec<Decimal> {
    let text = replace(re!(r"(?<=\d)\s*\.\s*(?=\d)"), text, ".");
    let text = canonical_words(&text);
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
