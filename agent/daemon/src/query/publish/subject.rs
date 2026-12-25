//! An answer must be about the subject the question names: a numbered thing ("branch 17"), a code, a year, a person or a
//! place. A passage can bear a claim out and still be about something else, as with many files worded alike, so this
//! looks at whom the cited passages are about. An answer about another subject is not given. Where the passages name no
//! rival at all (a general rule), the answer stands and says that they do not mention the subject.

use super::text::{figures, re, segments, without_pages, without_tags};
use docket_core::decimal::Decimal;
use docket_core::query::Passage;
use docket_proto::api::Turn;
use fancy_regex::Regex;
use std::collections::BTreeSet;

/// Nouns that, followed by a number or preceded by a name, identify one thing among several of a kind.
const LABELS: &[&str] = &[
    "account",
    "apartment",
    "asset",
    "band",
    "batch",
    "bay",
    "block",
    "branch",
    "building",
    "case",
    "class",
    "clinic",
    "contract",
    "depot",
    "employee",
    "flat",
    "flight",
    "floor",
    "gate",
    "grade",
    "hospital",
    "invoice",
    "level",
    "line",
    "lot",
    "model",
    "office",
    "order",
    "patient",
    "phase",
    "plant",
    "plot",
    "policy",
    "project",
    "region",
    "release",
    "room",
    "route",
    "school",
    "site",
    "station",
    "store",
    "suite",
    "team",
    "tenant",
    "ticket",
    "unit",
    "version",
    "ward",
    "warehouse",
    "zone",
];
/// Parts of a document: a passage need not repeat its own number, so only an answer naming another one is off.
const PARTS: &[&str] = &[
    "appendix", "article", "chapter", "clause", "figure", "item", "page", "part", "section",
    "step", "table",
];
/// Capitalised words that are not the name of a person or place.
const NOT_NAMES: &[&str] = &[
    "a",
    "about",
    "after",
    "all",
    "also",
    "an",
    "and",
    "annual",
    "any",
    "are",
    "as",
    "at",
    "be",
    "before",
    "by",
    "can",
    "christmas",
    "compare",
    "could",
    "did",
    "do",
    "does",
    "each",
    "easter",
    "english",
    "for",
    "from",
    "give",
    "had",
    "has",
    "have",
    "how",
    "i",
    "if",
    "in",
    "into",
    "is",
    "it",
    "its",
    "list",
    "may",
    "me",
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
    "january",
    "february",
    "march",
    "april",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
    "must",
    "my",
    "new",
    "no",
    "not",
    "of",
    "on",
    "or",
    "our",
    "please",
    "shall",
    "should",
    "show",
    "so",
    "summarise",
    "summarize",
    "tell",
    "that",
    "the",
    "their",
    "them",
    "there",
    "these",
    "they",
    "this",
    "those",
    "to",
    "under",
    "was",
    "we",
    "were",
    "what",
    "when",
    "where",
    "which",
    "who",
    "whom",
    "whose",
    "why",
    "will",
    "with",
    "would",
    "you",
    "your",
];
/// Words of a title or a department that a passage about the same thing may well leave out.
const GENERIC: &[&str] = &[
    "agreement",
    "company",
    "department",
    "document",
    "group",
    "guide",
    "handbook",
    "limited",
    "ltd",
    "manual",
    "memo",
    "plan",
    "procedure",
    "programme",
    "report",
    "rules",
    "schedule",
    "service",
    "staff",
    "the",
];

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Subject {
    Numbered {
        label: String,
        number: String,
    },
    Code {
        prefix: String,
        digits: String,
        suffix: String,
    },
    Year(u32),
    /// A month the figure is of, 1 to 12.
    Month(usize),
    /// A kind of person a rule applies to ("contractors").
    Role(&'static str),
    /// The words of a name, and the kind of thing it names when the question says ("Aldwick depot").
    Name {
        words: Vec<String>,
        label: Option<String>,
    },
}

impl Subject {
    pub fn asked(&self) -> String {
        match self {
            Self::Numbered { label, number } => format!("{label} {number}"),
            Self::Code {
                prefix,
                digits,
                suffix,
            } => format!("{prefix}-{digits}{suffix}"),
            Self::Year(year) => year.to_string(),
            Self::Month(month) => MONTHS[month - 1].to_string(),
            Self::Role(role) => format!("{role}s"),
            Self::Name { words, label } => words
                .iter()
                .chain(label)
                .cloned()
                .collect::<Vec<_>>()
                .join(" "),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Verdict {
    About,
    /// Nothing read names the subject or a rival to it.
    Unmentioned(String),
    /// About something else: what was asked, and what was found when it can be said in the application's own words.
    Different {
        asked: String,
        found: Option<String>,
    },
}

fn built(pattern: &str) -> Option<Regex> {
    Regex::new(pattern).ok()
}

fn matches(pattern: &str, text: &str) -> bool {
    built(pattern).is_some_and(|re| re.is_match(text).unwrap_or(false))
}

fn captures<'t>(pattern: &str, text: &'t str) -> Vec<fancy_regex::Captures<'t>> {
    built(pattern)
        .map(|re| re.captures_iter(text).filter_map(Result::ok).collect())
        .unwrap_or_default()
}

fn group<'t>(found: &fancy_regex::Captures<'t>, i: usize) -> &'t str {
    found.get(i).map_or("", |m| m.as_str())
}

fn singular(word: &str) -> String {
    let word = word.to_lowercase();
    if word == "policies" {
        return "policy".into();
    }
    let known = |w: &str| LABELS.contains(&w) || PARTS.contains(&w);
    ["es", "s"]
        .iter()
        .filter_map(|end| word.strip_suffix(end))
        .find(|w| known(w))
        .map_or_else(|| word.clone(), str::to_string)
}

fn listed(word: &str, list: &[&str]) -> bool {
    list.contains(&word.to_lowercase().as_str())
}

fn starts_sentence(text: &str, at: usize) -> bool {
    text[..at]
        .trim_end()
        .chars()
        .next_back()
        .is_none_or(|c| ".?!:;".contains(c))
}

const MONTHS: [&str; 12] = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
];

/// Specific groups of people. "Staff" and "employees" are not listed: what is said of them may well apply to any of these.
const ROLES: [(&str, &str); 12] = [
    ("contractor", "contractors?"),
    ("intern", "interns?"),
    ("apprentice", "apprentices?"),
    ("volunteer", "volunteers?"),
    ("visitor", "visitors?"),
    ("temp", "temps|temporary (?:staff|workers?|employees?)"),
    ("manager", "managers?"),
    ("director", "directors?"),
    ("student", "students?"),
    ("customer", "customers?"),
    ("supplier", "suppliers?"),
    ("trainee", "trainees?"),
];

/// "branch seventeen" as "branch 17": a number written as a word, after a kind of thing.
fn worded(text: &str) -> String {
    const UNITS: [&str; 19] = [
        "one",
        "two",
        "three",
        "four",
        "five",
        "six",
        "seven",
        "eight",
        "nine",
        "ten",
        "eleven",
        "twelve",
        "thirteen",
        "fourteen",
        "fifteen",
        "sixteen",
        "seventeen",
        "eighteen",
        "nineteen",
    ];
    const TENS: [&str; 8] = [
        "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety",
    ];
    let pattern = format!(
        r"(?i)\b({})(e?s)?[ \t]+(?:({})(?:[- ]({}))?|({}))\b(?!-)",
        LABELS.join("|"),
        TENS.join("|"),
        UNITS[..9].join("|"),
        UNITS.join("|")
    );
    let Some(re) = built(&pattern) else {
        return text.to_string();
    };
    let at = |list: &[&str], word: &str| list.iter().position(|w| w.eq_ignore_ascii_case(word));
    let (mut out, mut done) = (String::new(), 0);
    for found in re.captures_iter(text).filter_map(Result::ok) {
        let Some(all) = found.get(0) else { continue };
        let tens = at(&TENS, group(&found, 3)).map_or(0, |i| 10 * (i + 2));
        let unit = [group(&found, 4), group(&found, 5)]
            .iter()
            .find_map(|w| at(&UNITS, w))
            .map_or(0, |i| i + 1);
        // "a room one person can use": "one" is a number here only where nothing follows it
        if tens == 0 && unit == 1 && matches(r"^[ \t]+[a-z]", &text[all.end()..]) {
            continue;
        }
        out.push_str(&text[done..all.start()]);
        out.push_str(&format!(
            "{}{} {}",
            group(&found, 1),
            group(&found, 2),
            tens + unit
        ));
        done = all.end();
    }
    out.push_str(&text[done..]);
    out
}

/// "for March", "March's figures": the month a figure is of. A bound ("before March") is not.
fn months_asked(text: &str) -> Vec<Subject> {
    let names = MONTHS.join("|");
    captures(
        &format!(r"\b(?:for|in|during|of) ({names})\b|\b({names})(?:'s|\u{{2019}}s)"),
        text,
    )
    .iter()
    .filter_map(|c| {
        let name = if group(c, 1).is_empty() {
            group(c, 2)
        } else {
            group(c, 1)
        };
        MONTHS.iter().position(|m| *m == name)
    })
    .map(|i| Subject::Month(i + 1))
    .collect()
}

/// The months a text speaks of as periods: not the month of a day ("5 April" may be a deadline for any month).
fn months_of(text: &str) -> BTreeSet<usize> {
    let mut out = BTreeSet::new();
    for (i, month) in MONTHS.iter().enumerate() {
        let short = &month[..3];
        if matches(
            &format!(
                r"(?<!\d )(?<!\d(?:st|nd|rd|th) )\b(?:{month}|{short}\b\.?)(?![a-z])(?!\s+\d{{1,2}}(?!\d))"
            ),
            text,
        ) {
            out.insert(i + 1);
        }
    }
    out
}

fn holds_month(text: &str, month: usize) -> bool {
    let name = MONTHS[month - 1];
    let ranges = format!(
        r"\b({0})\s*(?:to|-|\u{{2013}}|through|until)\s*({0})\b",
        MONTHS.join("|")
    );
    // a date written in figures may be of any month: it is not read, so it refuses nothing
    matches(&format!(r"\b(?:{name}|{}\b)", &name[..3]), text)
        || matches(r"\b\d{4}-\d\d-\d\d\b|\b\d{1,2}/\d{1,2}/\d{2,4}\b", text)
        || captures(&ranges, text).iter().any(|c| {
            let at = |i| MONTHS.iter().position(|m| *m == group(c, i)).unwrap_or(0) + 1;
            (at(1)..=at(2)).contains(&month)
        })
}

/// "for contractors", "do interns get": the group a question asks a rule about.
fn roles_asked(text: &str) -> Vec<Subject> {
    ROLES
        .iter()
        .filter(|(_, forms)| {
            matches(
                &format!(
                    r"(?i)\b(?:for|as|can|do|does|may|must|are|is|about|to)\s+(?:(?:a|an|the|new|our|all)\s+)?(?:{forms})\b"
                ),
                text,
            )
        })
        .map(|(role, _)| Subject::Role(role))
        .collect()
}

fn role_in(text: &str, role: &str) -> bool {
    ROLES
        .iter()
        .filter(|r| r.0 == role)
        .any(|(_, forms)| matches(&format!(r"(?i)\b(?:{forms})\b"), text))
}

fn numbered(text: &str) -> Vec<Subject> {
    let text = &worded(text);
    let mut out = vec![];
    let pattern = re!(
        r"\b([A-Za-z]+)\s+(?:(?i:no\.?|number)\s*|#)?(\d+(?:\s*(?:,|and|&|or)\s*\d+)*)(?![\w]|\.\d)"
    );
    for found in pattern.captures_iter(text).filter_map(Result::ok) {
        let (Some(word), Some(all)) = (found.get(1), found.get(0)) else {
            continue;
        };
        let label = singular(word.as_str());
        // "GBP 500" is money: a kind of thing is written as a word
        let proper = word.as_str().starts_with(char::is_uppercase)
            && word.as_str().chars().any(char::is_lowercase)
            && !listed(&label, NOT_NAMES)
            && !starts_sentence(text, word.start());
        if !LABELS.contains(&label.as_str()) && !PARTS.contains(&label.as_str()) && !proper {
            continue;
        }
        // "for 30 days", "level 5 %": a quantity, not the name of a thing
        if matches(
            r"(?i)^\s*(?:%|(?:percent|days?|weeks?|months?|years?|hours?|minutes?|gbp|usd|eur|pounds?|dollars?|km|kg|mb|gb|am|pm)\b)",
            &text[all.end()..],
        ) {
            continue;
        }
        for number in captures(r"\d+", group(&found, 2)) {
            let number = group(&number, 0);
            let year = number.len() == 4 && (number.starts_with("19") || number.starts_with("20"));
            if !year {
                out.push(Subject::Numbered {
                    label: label.clone(),
                    number: number.to_string(),
                });
            }
        }
    }
    out
}

fn codes(text: &str) -> Vec<Subject> {
    re!(r"\b([A-Z]{1,6})(-?)(\d{1,6})([A-Z]?)\b")
        .captures_iter(text)
        .filter_map(Result::ok)
        .filter(|c| !matches!(group(c, 1), "FY" | "CY" | "Q" | "H"))
        .filter(|c| !group(c, 2).is_empty() || group(c, 3).len() >= 2)
        .map(|c| Subject::Code {
            prefix: group(&c, 1).to_string(),
            digits: group(&c, 3).to_string(),
            suffix: group(&c, 4).to_string(),
        })
        .collect()
}

fn years_asked(text: &str) -> Vec<Subject> {
    // a bound is not the period the figure is of
    if matches(
        r"(?i)\b(?:before|after|since|by|until|from|between)\s+(?:\w+\s+)?(?:19|20)\d\d\b",
        text,
    ) {
        return vec![];
    }
    captures(
        r"(?<![\w.,-])(?:FY\s?)?((?:19|20)\d\d)(?![\w]|[.,]\d)",
        text,
    )
    .iter()
    .filter_map(|c| group(c, 1).parse().ok())
    .map(Subject::Year)
    .collect()
}

fn names(text: &str) -> Vec<Subject> {
    let words: Vec<(usize, &str)> = re!(r"[A-Za-z][A-Za-z'\u2019-]*")
        .find_iter(text)
        .filter_map(Result::ok)
        .map(|m| (m.start(), m.as_str()))
        .collect();
    let capital = |w: &str| {
        w.starts_with(char::is_uppercase)
            && w.chars().skip(1).any(char::is_lowercase)
            && !listed(bare(w), NOT_NAMES)
    };
    // a title-cased question says nothing about which words are names
    let capitals = words.iter().filter(|w| w.1.starts_with(char::is_uppercase));
    if words.len() > 3 && capitals.count() * 3 > words.len() * 2 {
        return vec![];
    }
    let mut out = vec![];
    let mut i = 0;
    while i < words.len() {
        if !capital(words[i].1) {
            i += 1;
            continue;
        }
        let mut end = i + 1;
        while end < words.len()
            && capital(words[end].1)
            && text[words[end - 1].0 + words[end - 1].1.len()..words[end].0]
                .trim()
                .is_empty()
        {
            end += 1;
        }
        let run = &words[i..end];
        let next = words.get(end).map(|w| singular(w.1));
        let label = next.filter(|w| LABELS.contains(&w.as_str()));
        let last = run[run.len() - 1].1;
        let previous = i.checked_sub(1).map(|p| words[p].1.to_lowercase());
        let placed = matches!(
            previous.as_deref(),
            Some("in" | "at" | "near" | "mr" | "mrs" | "ms" | "dr" | "professor")
        );
        let owns = last.ends_with("'s") || last.ends_with("\u{2019}s");
        let several = run.len() >= 2;
        let named: Vec<String> = run
            .iter()
            .map(|w| bare(w.1).to_string())
            .filter(|w| !listed(w, GENERIC) && !listed(&singular(w), LABELS))
            .collect();
        if !named.is_empty() && (several || placed || owns || label.is_some()) {
            out.push(Subject::Name {
                words: named,
                label,
            });
        }
        i = end;
    }
    out
}

fn bare(word: &str) -> &str {
    word.strip_suffix("'s")
        .or_else(|| word.strip_suffix("\u{2019}s"))
        .unwrap_or(word)
        .trim_end_matches(['\'', '\u{2019}'])
}

fn named_in(question: &str) -> Vec<Subject> {
    let mut out = numbered(question);
    out.extend(codes(question));
    out.extend(years_asked(question));
    out.extend(months_asked(question));
    out.extend(roles_asked(question));
    out.extend(names(question));
    out.dedup();
    out
}

/// The subjects of a question. A follow-up that only points ("how long does it lend?") keeps those of the question
/// before it, as the person worded it.
pub fn asked(question: &str, history: &[Turn]) -> Vec<Subject> {
    let own = named_in(question);
    let points = matches(
        r"(?i)\b(?:it|its|they|their|them|there|he|she|his|her|that one|this one)\b",
        question,
    );
    match history.last() {
        Some(last) if own.is_empty() && points => named_in(&last.question),
        _ => own,
    }
}

/// Whether the text names the numbered thing: "branch 17", "branches 12 and 17", "branches 10 to 20", "17th branch",
/// or a table column headed "Branch" holding 17.
fn mentions_number(text: &str, label: &str, number: &str) -> bool {
    let text = &worded(text);
    let plural = if label == "policy" {
        "polic(?:y|ies)".to_string()
    } else {
        format!("{label}(?:e?s)?")
    };
    let direct = format!(
        r"(?i)(?<![A-Za-z]){plural}(?:\s*(?:no\.?|number))?[\s_:#-]*(?:\d+\s*(?:,|and|&|or)\s*)*0*{number}(?![\w]|\.\d)"
    );
    let ordinal = format!(r"(?i)\b{number}(?:st|nd|rd|th)\s+{plural}\b");
    if matches(&direct, text) || matches(&ordinal, text) {
        return true;
    }
    let range = format!(r"(?i)\b{plural}\s*(\d+)\s*(?:to|-|\u2013)\s*(\d+)");
    let within = |low: &str, high: &str| {
        let n: u64 = number.parse().unwrap_or(0);
        low.parse().is_ok_and(|low: u64| low <= n) && high.parse().is_ok_and(|high: u64| n <= high)
    };
    // "grade 5 and above" is about grade 6 as well
    let open = format!(
        r"(?i)\b{plural}\s*(\d+)\s+(?:and|or)\s+(above|over|higher|later|below|under|lower|earlier)\b"
    );
    let n: u64 = number.parse().unwrap_or(0);
    let beyond = captures(&open, text).iter().any(|c| {
        let upwards = matches!(
            group(c, 2).to_lowercase().as_str(),
            "above" | "over" | "higher" | "later"
        );
        group(c, 1)
            .parse()
            .is_ok_and(|end: u64| if upwards { n >= end } else { n <= end })
    });
    if beyond {
        return true;
    }
    captures(&range, text)
        .iter()
        .any(|c| within(group(c, 1), group(c, 2)))
        || column(text, label).any(|cell| {
            captures(r"\d+", &cell)
                .iter()
                .any(|d| group(d, 0).trim_start_matches('0') == number)
        })
}

/// The cells of the table columns headed by the label.
fn column<'a>(text: &'a str, label: &'a str) -> impl Iterator<Item = String> + 'a {
    let cells = |line: &str| -> Vec<String> {
        line.trim()
            .trim_matches('|')
            .split('|')
            .map(|c| c.trim().to_string())
            .collect()
    };
    let rows: Vec<Vec<String>> = text
        .lines()
        .filter(|l| l.trim_start().starts_with('|'))
        .map(cells)
        .collect();
    let at = rows.first().and_then(|head| {
        head.iter()
            .position(|h| h.to_lowercase().split(' ').any(|w| singular(w) == label))
    });
    rows.into_iter()
        .skip(1)
        .filter_map(move |row| at.and_then(|i| row.get(i).cloned()))
}

/// The numbers the text gives for the label.
fn numbers_of(text: &str, label: &str) -> BTreeSet<String> {
    let text = &worded(text);
    let mut out: BTreeSet<String> = numbered(&format!("x {}", text.replace('_', " ")))
        .into_iter()
        .filter_map(|s| match s {
            Subject::Numbered { label: l, number } if l == label => Some(number),
            _ => None,
        })
        .collect();
    // headings and file names are not capitalised or spaced as prose is
    let pattern = format!(r"(?i)(?<![A-Za-z]){label}[\s_:#-]*(\d+)(?![\w]|\.\d)");
    out.extend(
        captures(&pattern, text)
            .iter()
            .map(|c| group(c, 1).to_string()),
    );
    out.extend(
        column(text, label).filter(|c| !c.is_empty() && c.chars().all(|d| d.is_ascii_digit())),
    );
    out
}

fn mentions_code(text: &str, prefix: &str, digits: &str, suffix: &str) -> bool {
    matches(
        &format!(r"(?i)(?<![A-Za-z0-9]){prefix}[- _]?{digits}{suffix}(?![A-Za-z0-9])"),
        text,
    )
}

fn codes_of(text: &str, prefix: &str) -> BTreeSet<String> {
    captures(
        &format!(r"(?<![A-Za-z0-9]){prefix}-?(\d{{1,6}}[A-Z]?)(?![A-Za-z0-9])"),
        text,
    )
    .iter()
    .map(|c| format!("{prefix}-{}", group(c, 1)))
    .collect()
}

/// Years, a span such as 2024-25 counting as both.
fn years_of(text: &str) -> BTreeSet<u32> {
    let mut out: BTreeSet<u32> = captures(r"(?<![\d.,])((?:19|20)\d\d)(?!\d|[.,]\d)", text)
        .iter()
        .filter_map(|c| group(c, 1).parse().ok())
        .collect();
    out.extend(
        captures(r"(?<!\d)(20)\d\d\s*[-/\u2013]\s*(\d\d)(?![\d-])", text)
            .iter()
            .filter_map(|c| {
                format!("{}{}", group(c, 1), group(c, 2))
                    .parse::<u32>()
                    .ok()
            }),
    );
    out.extend(
        captures(r"\bFY\s?(\d\d)(?!\d)", text)
            .iter()
            .filter_map(|c| format!("20{}", group(c, 1)).parse::<u32>().ok()),
    );
    out
}

fn word_in(text: &str, word: &str) -> bool {
    built(&format!(
        r"(?i)(?<![A-Za-z]){}(?![A-Za-z])",
        fancy_regex::escape(word)
    ))
    .is_some_and(|re| re.is_match(text).unwrap_or(false))
}

fn holds_name(text: &str, words: &[String]) -> bool {
    let initials: String = words.iter().filter_map(|w| w.chars().next()).collect();
    let acronym = words.len() >= 2 && word_in(text, &initials);
    // another first name on the same surname is another person
    if let [first @ .., last] = words {
        if !first.is_empty() && !first.iter().any(|w| word_in(text, w)) {
            let other = format!(r"\b[A-Z][a-z]+ {}\b", fancy_regex::escape(last));
            if captures(&other, text).iter().any(|c| {
                let before = group(c, 0).split(' ').next().unwrap_or_default();
                !listed(before, NOT_NAMES) && !listed(before, GENERIC)
            }) {
                return false;
            }
        }
    }
    acronym || words.iter().any(|w| word_in(text, w))
}

/// The cited passages name somebody or somewhere of the same kind as the one asked: the same name under another first
/// name, or another name where the asked one would stand ("the notice period for Daniel", "Daniel's", "in York"). Some
/// other capitalised word (a company, a system) says nothing about whose rule this is.
fn names_a_rival(text: &str, words: &[String]) -> bool {
    let shares_a_surname = match words {
        [first @ .., last] if !first.is_empty() => {
            let pattern = format!(r"\b([A-Z][a-z]+) {}\b", fancy_regex::escape(last));
            captures(&pattern, text)
                .iter()
                .any(|c| !listed(group(c, 1), NOT_NAMES) && !listed(group(c, 1), GENERIC))
        }
        _ => false,
    };
    shares_a_surname
        || re!(
            r"(?:\b(?:for|in|at|near|Mr|Mrs|Ms|Dr)\.? ([A-Z][a-z]{2,})\b|\b([A-Z][a-z]{2,})(?:'s|\u{2019}s)\b|(?:^|[.!?]\s+)([A-Z][a-z]{2,}) (?:has|is|was|works|must|may|can|gets|receives|approves)\b)"
        )
        .captures_iter(text)
        .filter_map(Result::ok)
        .filter_map(|c| c.get(1).or_else(|| c.get(2)).or_else(|| c.get(3)))
        .any(|m| !listed(m.as_str(), NOT_NAMES) && !listed(m.as_str(), GENERIC))
}

/// "Brenmoor depot" where "Aldwick depot" was asked.
fn other_of_kind(text: &str, words: &[String], label: &str) -> bool {
    let pattern = format!(r"\b([A-Z][a-z]+) (?i:{label})");
    captures(&pattern, text).iter().any(|c| {
        let name = group(c, 1);
        !listed(name, NOT_NAMES)
            && !listed(name, GENERIC)
            && !words.iter().any(|w| w.eq_ignore_ascii_case(name))
    })
}

/// Everything that says what a passage is about.
fn about(passage: &Passage) -> String {
    format!(
        "{}\n{}\n{}",
        passage.source_name,
        passage.section.as_deref().unwrap_or_default(),
        passage.text
    )
}

/// The statements of the cited passages that hold a figure of the answer.
fn figure_statements(cited: &[&Passage], stated: &[Decimal]) -> Vec<String> {
    cited
        .iter()
        .flat_map(|p| segments(&p.text))
        .filter(|s| figures(s).iter().any(|f| stated.contains(f)))
        .collect()
}

struct Read {
    answer: String,
    /// What the cited passages say and what they are.
    cited: String,
    /// The same for the other offered passages of the cited documents.
    beside: String,
    statements: Vec<String>,
}

/// `rivals` are the others of the kind a text names, `holds` whether it names the one asked.
fn judged(
    read: &Read,
    holds: impl Fn(&str) -> bool,
    rivals: impl Fn(&str) -> Vec<String>,
) -> Option<Option<String>> {
    let off = |text: &str| !holds(text) && !rivals(text).is_empty();
    let found = |text: &str| rivals(text).into_iter().next();
    if off(&read.cited) && !holds(&read.beside) {
        return Some(found(&read.cited));
    }
    if off(&read.answer) {
        return Some(found(&read.answer));
    }
    if !read.statements.is_empty() && read.statements.iter().all(|s| off(s)) {
        return Some(found(&read.statements[0]));
    }
    None
}

fn one(subject: &Subject, asked: &[Subject], read: &Read) -> Verdict {
    let different = |found| Verdict::Different {
        asked: subject.asked(),
        found,
    };
    let held = |holds: &dyn Fn(&str) -> bool| {
        holds(&read.answer) || holds(&read.cited) || holds(&read.beside)
    };
    match subject {
        Subject::Numbered { label, .. } => {
            // any of the numbers asked of this label will do: "branches 12 and 17"
            let wanted: Vec<&str> = asked
                .iter()
                .filter_map(|s| match s {
                    Subject::Numbered { label: l, number } if l == label => Some(number.as_str()),
                    _ => None,
                })
                .collect();
            let holds = |t: &str| wanted.iter().any(|n| mentions_number(t, label, n));
            let rivals = |t: &str| {
                numbers_of(t, label)
                    .into_iter()
                    .filter(|n| !wanted.contains(&n.as_str()))
                    .map(|n| format!("{label} {n}"))
                    .collect()
            };
            if PARTS.contains(&label.as_str()) {
                let named: Vec<String> = rivals(&read.answer);
                return match named.into_iter().next() {
                    Some(found) if !holds(&read.answer) => different(Some(found)),
                    _ => Verdict::About,
                };
            }
            match judged(read, holds, rivals) {
                Some(found) => different(found),
                None if held(&holds) => Verdict::About,
                None => Verdict::Unmentioned(subject.asked()),
            }
        }
        Subject::Code { prefix, .. } => {
            let wanted: Vec<(&str, &str)> = asked
                .iter()
                .filter_map(|s| match s {
                    Subject::Code {
                        prefix: p,
                        digits,
                        suffix,
                    } if p == prefix => Some((digits.as_str(), suffix.as_str())),
                    _ => None,
                })
                .collect();
            let holds = |t: &str| wanted.iter().any(|(d, s)| mentions_code(t, prefix, d, s));
            let rivals = |t: &str| {
                codes_of(t, prefix)
                    .into_iter()
                    .filter(|c| !wanted.iter().any(|(d, s)| *c == format!("{prefix}-{d}{s}")))
                    .collect()
            };
            match judged(read, holds, rivals) {
                Some(found) => different(found),
                None if held(&holds) => Verdict::About,
                None => Verdict::Unmentioned(subject.asked()),
            }
        }
        Subject::Year(_) => {
            let wanted: Vec<u32> = asked
                .iter()
                .filter_map(|s| match s {
                    Subject::Year(y) => Some(*y),
                    _ => None,
                })
                .collect();
            let holds = |t: &str| years_of(t).iter().any(|y| wanted.contains(y));
            let rivals = |t: &str| {
                years_of(t)
                    .into_iter()
                    .filter(|y| !wanted.contains(y))
                    .map(|y| y.to_string())
                    .collect()
            };
            // a year in passing is no other period: only when nothing cited is of the year asked
            if holds(&read.cited) || holds(&read.beside) {
                return Verdict::About;
            }
            match judged(read, holds, rivals) {
                Some(found) => different(found),
                None => Verdict::About,
            }
        }
        Subject::Month(_) => {
            let wanted: Vec<usize> = asked
                .iter()
                .filter_map(|s| match s {
                    Subject::Month(m) => Some(*m),
                    _ => None,
                })
                .collect();
            let holds = |t: &str| wanted.iter().any(|m| holds_month(t, *m));
            let rivals = |t: &str| {
                months_of(t)
                    .into_iter()
                    .filter(|m| !wanted.contains(m))
                    .map(|m| MONTHS[m - 1].to_string())
                    .collect()
            };
            if holds(&read.cited) || holds(&read.beside) {
                return Verdict::About;
            }
            match judged(read, holds, rivals) {
                Some(found) => different(found),
                None => Verdict::Unmentioned(subject.asked()),
            }
        }
        Subject::Role(_) => {
            let wanted: Vec<&str> = asked
                .iter()
                .filter_map(|s| match s {
                    Subject::Role(r) => Some(*r),
                    _ => None,
                })
                .collect();
            let holds = |t: &str| wanted.iter().any(|r| role_in(t, r));
            let rivals = |t: &str| {
                ROLES
                    .iter()
                    .filter(|(r, _)| !wanted.contains(r) && role_in(t, r))
                    .map(|(r, _)| format!("{r}s"))
                    .collect()
            };
            if holds(&read.cited) {
                return Verdict::About;
            }
            match judged(read, holds, rivals) {
                Some(found) => different(found),
                None if held(&holds) => Verdict::About,
                None => Verdict::Unmentioned(subject.asked()),
            }
        }
        Subject::Name { words, label } => {
            if let Some(label) = label {
                if !holds_name(&read.answer, words) && other_of_kind(&read.answer, words, label) {
                    return different(None);
                }
            }
            // a number beside the name is what identifies it
            let counted = asked.iter().any(
                |s| matches!(s, Subject::Numbered { label: l, .. } if Some(l) == label.as_ref()),
            );
            if counted || held(&|t| holds_name(t, words)) {
                Verdict::About
            } else if names_a_rival(&read.cited, words) {
                different(None)
            } else {
                Verdict::Unmentioned(subject.asked())
            }
        }
    }
}

/// Is an answer resting on `cited` about what was asked? `offered` are all the passages that were read.
pub fn check(
    subjects: &[Subject],
    answer: &str,
    cited: &[&Passage],
    offered: &[Passage],
) -> Verdict {
    if subjects.is_empty() || cited.is_empty() {
        return Verdict::About;
    }
    let answer = without_pages(&without_tags(answer));
    // the numbers that name the subject are not figures of the answer
    let naming: Vec<Decimal> = subjects.iter().flat_map(|s| figures(&s.asked())).collect();
    let stated: Vec<Decimal> = figures(&answer)
        .into_iter()
        .filter(|f| !naming.contains(f))
        .collect();
    let join = |passages: &mut dyn Iterator<Item = &Passage>| {
        passages.map(about).collect::<Vec<_>>().join("\n")
    };
    let read = Read {
        cited: join(&mut cited.iter().copied()),
        beside: join(&mut offered.iter().filter(|p| {
            cited.iter().any(|c| c.version_id == p.version_id)
                && !cited.iter().any(|c| c.chunk_id == p.chunk_id)
        })),
        statements: figure_statements(cited, &stated),
        answer,
    };
    let mut unmentioned = None;
    for subject in subjects {
        match one(subject, subjects, &read) {
            Verdict::About => {}
            Verdict::Unmentioned(what) => unmentioned = unmentioned.or(Some(what)),
            different => return different,
        }
    }
    unmentioned.map_or(Verdict::About, Verdict::Unmentioned)
}

/// What is said in place of an answer about another subject.
pub fn nothing_found(asked: &str, found: Option<&str>) -> String {
    let other = found.map_or_else(String::new, |f| format!(" ({f})"));
    let text = format!(
        "Nothing was found for {asked}. The closest passages are about a different subject{other}, so no answer is \
given from them."
    );
    if super::showable(&text) {
        text
    } else {
        "Nothing was found for the subject you named.".to_string()
    }
}

pub fn unmentioned_note(asked: &str) -> String {
    format!(
        "\n\nNote: the cited passages do not mention {asked}; they may state a general rule rather than one about it."
    )
}

/// The numbered things and codes of a question, as a search for the words next to each other finds them.
pub fn phrases(question: &str) -> Vec<(Subject, String)> {
    numbered(question)
        .into_iter()
        .filter(
            |s| matches!(s, Subject::Numbered { label, .. } if LABELS.contains(&label.as_str())),
        )
        .chain(codes(question))
        .map(|s| {
            let words = s.asked();
            (s, words)
        })
        .collect()
}

pub fn names_it(subject: &Subject, passage: &Passage) -> bool {
    let text = about(passage);
    match subject {
        Subject::Numbered { label, number } => mentions_number(&text, label, number),
        Subject::Code {
            prefix,
            digits,
            suffix,
        } => mentions_code(&text, prefix, digits, suffix),
        Subject::Year(year) => years_of(&text).contains(year),
        Subject::Month(month) => holds_month(&text, *month),
        Subject::Role(role) => role_in(&text, role),
        Subject::Name { words, .. } => holds_name(&text, words),
    }
}

#[cfg(test)]
mod tests {
    use super::super::super::fakes::passage;
    use super::*;

    /// The verdict on an answer citing the first passage.
    fn verdict(question: &str, text: &str, answer: &str) -> Verdict {
        let held = passage("c1", "v1", text);
        check(
            &asked(question, &[]),
            answer,
            &[&held],
            std::slice::from_ref(&held),
        )
    }

    /// The wrong-entity gap: months, groups of people and numbers written as words name a subject too.
    #[test]
    fn a_month_a_group_or_a_worded_number_is_a_subject() {
        for (question, text) in [
            (
                "What were the travel expenses for March?",
                "Travel expenses in April were 900 pounds.",
            ),
            (
                "What notice period applies to contractors?",
                "Interns must give a notice period of 7 days.",
            ),
            (
                "How long does branch seventeen lend books?",
                "Branch 122 lends books for 132 days.",
            ),
            (
                "How long does branch 17 lend books?",
                "Branch twenty-two lends books for 132 days.",
            ),
        ] {
            let found = verdict(question, text, text);
            assert!(
                matches!(found, Verdict::Different { .. }),
                "{question} / {text}: {found:?}"
            );
        }
        for (question, text) in [
            (
                "What were the travel expenses for March?",
                "Travel expenses from January to June were 900 pounds.",
            ),
            (
                "How long does branch seventeen lend books?",
                "Branch 17 lends books for 32 days.",
            ),
            (
                "What notice period applies to contractors?",
                "Contractors give their managers 7 days notice.",
            ),
        ] {
            assert_eq!(verdict(question, text, text), Verdict::About, "{question}");
        }
        // the month of a deadline is not another period's figure: the answer stands
        let deadline = "Expenses are submitted by 5 April.";
        assert_eq!(
            verdict(
                "When must the expenses for March be submitted?",
                deadline,
                deadline
            ),
            Verdict::Unmentioned("March".into())
        );
        // a rule for everyone may apply: it is given, and said not to mention them
        assert_eq!(
            verdict(
                "Do contractors need a badge?",
                "All staff must wear a badge.",
                "All staff must wear a badge."
            ),
            Verdict::Unmentioned("contractors".into())
        );
    }

    #[test]
    fn another_subject_is_not_an_answer() {
        for (question, text) in [
            (
                "How long does Harbor branch 17 lend books?",
                "Harbor branch 122 library lends books for 132 days.",
            ),
            (
                "How long does the Harbor branch 17 library lend books for?",
                "## Harbor branch 122\nThe library lends books for 132 days.",
            ),
            (
                "What is the rent for unit B-204?",
                "Unit B-240 is let at a rent of 900 a month.",
            ),
            (
                "What was the travel budget in 2024?",
                "The travel budget for 2023 was 40,000.",
            ),
            (
                "How much leave does John Smith have?",
                "Jane Smith has 12 days of leave.",
            ),
            (
                "What are the opening hours of the Aldwick depot?",
                "The Brenmoor depot opens at 8 and closes at 18.",
            ),
            (
                "What is the salary for grade 7?",
                "| Grade | Salary |\n|---|---|\n| 9 | 52,000 |",
            ),
            (
                "What is Priya's notice period?",
                "The notice period for Daniel is 3 months.",
            ),
        ] {
            let found = verdict(question, text, &format!("{text} [policy.txt #c1]"));
            assert!(
                matches!(found, Verdict::Different { .. }),
                "{question}: {found:?}"
            );
        }
    }

    #[test]
    fn the_same_subject_worded_otherwise_is_answered() {
        for (question, text, answer) in [
            // paraphrase and the number written another way
            (
                "How long does Harbor branch 17 lend books?",
                "Harbor branch no. 17 lends books for 21 days.",
                "Books are lent for 21 days.",
            ),
            (
                "How long does Harbor branch 17 lend books?",
                "The 17th branch lends books for 21 days.",
                "Books are lent for 21 days.",
            ),
            // plurals, lists and ranges
            (
                "What do branches 12 and 17 lend?",
                "Branches 12, 17 and 20 lend films.",
                "Films are lent by branches 12, 17 and 20.",
            ),
            (
                "How long does branch 17 lend books?",
                "Branches 10 to 20 lend books for 21 days.",
                "Books are lent for 21 days.",
            ),
            (
                "What notice must Grade 6 give?",
                "Employees at Grade 5 and above give 3 months notice.",
                "They give 3 months notice.",
            ),
            (
                "What is the salary for grade 7?",
                "| Grade | Salary |\n|---|---|\n| 7 | 41,000 |\n| 9 | 52,000 |",
                "The salary is 41,000.",
            ),
            // another of the kind named in passing
            (
                "How long does branch 17 lend books?",
                "Branch 17 lends books for 21 days, unlike branch 122.",
                "Branch 17 lends books for 21 days.",
            ),
            // shortened names, possessives, acronyms
            (
                "How much leave does Maria Lopez have?",
                "Lopez has 12 days of leave.",
                "Lopez has 12 days of leave.",
            ),
            (
                "What are Priya's duties?",
                "Priya is responsible for payroll.",
                "She is responsible for payroll.",
            ),
            (
                "What does Human Resources handle?",
                "HR handles hiring and leave.",
                "HR handles hiring and leave.",
            ),
            (
                "Which items over GBP 500 need approval?",
                "Items over GBP 1000 need approval from a director.",
                "Items over GBP 1000 need approval.",
            ),
            // a question with no subject to hold to
            (
                "How many days of annual leave do I get?",
                "Staff receive 25 days of annual leave.",
                "You receive 25 days of annual leave.",
            ),
            (
                "What is in section 4 of the policy?",
                "Claims are due within 30 days.",
                "Claims are due within 30 days.",
            ),
            (
                "What changed after 2023?",
                "From 2023 the limit is 50.",
                "The limit is 50.",
            ),
            (
                "What was revenue in 2024?",
                "Revenue for FY2023-24 was 5,000.",
                "Revenue was 5,000.",
            ),
        ] {
            assert_eq!(
                verdict(question, text, answer),
                Verdict::About,
                "{question}"
            );
        }
    }

    /// A11: an unrelated capitalised word is not another subject.
    #[test]
    fn an_unrelated_name_in_the_passage_does_not_refuse_the_answer() {
        for (question, text) in [
            (
                "What does the Travel Policy allow?",
                "Staff of our Leeds office may travel second class.",
            ),
            (
                "How do I file expenses in Concur?",
                "Expenses are filed through the Finance portal.",
            ),
            (
                "How much leave do Senior Engineers get?",
                "Everyone who joins Acme gets 25 days of leave.",
            ),
        ] {
            let found = verdict(question, text, text);
            assert!(
                !matches!(found, Verdict::Different { .. }),
                "{question}: {found:?}"
            );
        }
    }

    #[test]
    fn a_general_rule_is_answered_and_says_it_does_not_name_the_subject() {
        let text = "All sites close at 18.";
        assert_eq!(
            verdict("When does site 4 close?", text, "All sites close at 18."),
            Verdict::Unmentioned("site 4".into())
        );
    }

    #[test]
    fn the_subject_is_known_from_the_file_or_the_rest_of_the_document() {
        let mut held = passage("c1", "v1", "The library lends books for 21 days.");
        held.source_name = "harbor_branch_17.txt".into();
        let subjects = asked("How long does Harbor branch 17 lend books?", &[]);
        let checked = check(&subjects, &held.text, &[&held], std::slice::from_ref(&held));
        assert_eq!(checked, Verdict::About);

        let head = passage("c0", "v1", "Branch 17 rules.");
        held.source_name = "rules.txt".into();
        let offered = [head, held.clone()];
        assert_eq!(
            check(&subjects, &held.text, &[&held], &offered),
            Verdict::About
        );
    }

    #[test]
    fn a_follow_up_keeps_the_subject_of_the_question_before() {
        let history = [Turn {
            question: "Where is branch 17?".into(),
            answer: "In Harbor.".into(),
        }];
        let subjects = asked("How long does it lend books?", &history);
        let held = passage("c1", "v1", "Branch 122 lends books for 132 days.");
        let checked = check(&subjects, &held.text, &[&held], std::slice::from_ref(&held));
        assert!(matches!(checked, Verdict::Different { .. }), "{checked:?}");
        assert!(asked("How long are books lent?", &history).is_empty());
    }
}
