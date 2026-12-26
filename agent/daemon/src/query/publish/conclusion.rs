//! "Which is cheaper, the deposit or the annual fee?", "what is the difference between them?" and "what do these add up
//! to?" have answers that stand in no file, so no source sentence can prove them. They are computed here from the question
//! and the passages alone: the draft's wording and arithmetic are never used.
//!
//! Each thing the question names is bound to exactly one source sentence holding one figure of the right kind, or nothing
//! is concluded. The figures must then agree in kind, currency and period before anything is compared or added; when they
//! are bound but do not agree, the answer says why. Every figure shown is printed in a cited sentence or computed from one.

use super::text::re;
use std::cmp::Ordering;
use std::collections::BTreeSet;

/// A sentence of a passage.
#[derive(Clone, Debug)]
pub struct Fact {
    pub text: String,
    /// Its passage's headings and file name, which say what it is about.
    pub about: String,
    pub chunk_id: String,
    pub label: String,
    /// The next sentence takes something back from this one.
    pub excepted: bool,
}

/// The answer computed from the passages.
#[derive(Debug)]
pub struct Drawn {
    pub answer: String,
    pub cited: Vec<String>,
}

/// Figures are held as fixed-point integers, four decimal places.
const PLACES: i64 = 10_000;

const NUMBER: &str =
    r"one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|[\d][\d,]*(?:\.\d{1,4})?";
const UNIT: &str = r"days?|weeks?|months?|years?|hours?|minutes?|pounds?|dollars?|euros?|gbp|usd|eur|inr|rupees?|percent|per cent";
const WORDS: [&str; 12] = [
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven",
    "twelve",
];

#[derive(Clone, Copy, Debug, PartialEq)]
enum Kind {
    Money(&'static str),
    Time,
    Percent,
}

/// What a comparison is about: money (any currency, checked afterwards), a length of time or a rate.
#[derive(Clone, Copy, Debug, PartialEq)]
enum Dim {
    Money,
    Time,
    Percent,
}

#[derive(Clone, Debug, PartialEq)]
struct Quantity {
    value: i64,
    kind: Kind,
    /// "month", "day" and so on for a length of time.
    unit: &'static str,
    /// As printed.
    printed: String,
    at: usize,
}

impl Quantity {
    fn dim(&self) -> Dim {
        match self.kind {
            Kind::Money(_) => Dim::Money,
            Kind::Time => Dim::Time,
            Kind::Percent => Dim::Percent,
        }
    }

    /// The least and most minutes a length of time can stand for: a month is 28 to 31 days.
    fn span(&self) -> (i128, i128) {
        let (low, high) = match self.unit {
            "minute" => (1, 1),
            "hour" => (60, 60),
            "day" => (1440, 1440),
            "week" => (10_080, 10_080),
            "month" => (40_320, 44_640),
            "year" => (525_600, 527_040),
            _ => (1, 1),
        };
        let v = i128::from(self.value);
        (v * low, v * high)
    }
}

fn number(said: &str) -> Option<i64> {
    if let Some(at) = WORDS.iter().position(|w| said.eq_ignore_ascii_case(w)) {
        return Some((at as i64 + 1) * PLACES);
    }
    let digits = said.replace(',', "");
    let (whole, part) = digits.split_once('.').unwrap_or((&digits, ""));
    let part: i64 = format!("{part:0<4}").get(..4)?.parse().ok()?;
    whole
        .parse::<i64>()
        .ok()?
        .checked_mul(PLACES)?
        .checked_add(part)
}

fn quantities(text: &str) -> Vec<Quantity> {
    let found = fancy_regex::Regex::new(&format!(
        r"(?i)(?<![\w.,])(?:([£$€₹]|(?:GBP|USD|EUR|INR) ?))?({NUMBER})(?:(%)|[ -](?:calendar )?({UNIT})(?![a-z]))?(?![\w])"
    ))
    .expect("a fixed pattern");
    found
        .captures_iter(text)
        .filter_map(Result::ok)
        .filter_map(|c| {
            let whole = c.get(0)?;
            let value = number(c.get(2)?.as_str())?;
            let unit = c.get(4).map(|u| u.as_str().to_lowercase());
            let unit = c.get(3).map(|_| "percent").or(unit.as_deref());
            let unit = unit.map(|u| u.trim_end_matches('s'));
            let sign = c.get(1).map(|s| s.as_str().trim().to_uppercase());
            let (kind, unit) = match (sign.as_deref(), unit) {
                (Some("£" | "GBP"), None) | (None, Some("pound" | "gbp")) => {
                    (Kind::Money("GBP"), "")
                }
                (Some("$" | "USD"), None) | (None, Some("dollar" | "usd")) => {
                    (Kind::Money("USD"), "")
                }
                (Some("€" | "EUR"), None) | (None, Some("euro" | "eur")) => {
                    (Kind::Money("EUR"), "")
                }
                (Some("₹" | "INR"), None) | (None, Some("rupee" | "inr")) => {
                    (Kind::Money("INR"), "")
                }
                (None, Some("percent" | "per cent")) => (Kind::Percent, ""),
                (None, Some("minute")) => (Kind::Time, "minute"),
                (None, Some("hour")) => (Kind::Time, "hour"),
                (None, Some("day")) => (Kind::Time, "day"),
                (None, Some("week")) => (Kind::Time, "week"),
                (None, Some("month")) => (Kind::Time, "month"),
                (None, Some("year")) => (Kind::Time, "year"),
                _ => return None,
            };
            Some(Quantity {
                value,
                kind,
                unit,
                printed: whole.as_str().to_string(),
                at: whole.start(),
            })
        })
        .collect()
}

fn stem(word: &str) -> String {
    let word = word.to_lowercase();
    for end in ["ing", "ed", "s"] {
        if let Some(root) = word.strip_suffix(end) {
            if root.len() >= 3 && !(end == "s" && word.ends_with("ss")) {
                return root.to_string();
            }
        }
    }
    word
}

/// The words that say which thing is meant. Numbers and one-letter names ("Plan B", "2024") tell things apart and stay.
fn names(text: &str) -> BTreeSet<String> {
    const EMPTY: &str = " the a an and or of to in on at is are be it its this that these those with for from by has have \
will may either both which what who how does do than so total amount cost price charge figure value much many their \
there my our your me we i you one ones two here period time length ";
    text.split(|c: char| !c.is_alphanumeric())
        .enumerate()
        .filter(|(n, w)| {
            w.chars().count() > 2
                || w.chars().any(|c| c.is_ascii_digit())
                // "Plan A": a capital letter that is not opening the phrase
                || (*n > 0 && w.len() == 1 && w.chars().all(char::is_uppercase))
        })
        .map(|(_, w)| w)
        .filter(|w| !EMPTY.contains(&format!(" {} ", w.to_lowercase())) || w.len() == 1)
        .map(stem)
        .collect()
}

/// The period or rate a figure is given for: "monthly" and "a month" are "month"; "per person" is "person".
fn basis(text: &str) -> BTreeSet<String> {
    let every = re!(
        r"(?i)\b(?:(daily|weekly|monthly|quarterly|yearly|annually|annual|hourly|per annum)|(?:per|each|every)\s+(?:calendar\s+|financial\s+)?([a-z]+)|(?:a|an)\s+(hour|day|week|month|quarter|year)\b)"
    );
    every
        .captures_iter(text)
        .filter_map(Result::ok)
        .filter_map(|c| {
            c.get(1)
                .or_else(|| c.get(2))
                .or_else(|| c.get(3))
                .map(|m| m.as_str().to_lowercase())
        })
        .map(|w| match w.as_str() {
            "daily" => "day".into(),
            "weekly" => "week".into(),
            "monthly" => "month".into(),
            "quarterly" => "quarter".into(),
            "yearly" | "annually" | "annual" | "per annum" => "year".into(),
            "hourly" => "hour".into(),
            _ => w,
        })
        .collect()
}

/// A sentence whose figure is denied, past, approximate, a bound or conditional gives no figure to compute with.
fn unsettled(text: &str) -> bool {
    re!(
        r"(?i)\b(?:not|no|never|previously|formerly|was|were|used to|if|unless|only|except|excluding|provided|subject to|up to|at least|at most|about|approximately|around|roughly|between|minimum|maximum|more than|less than|estimated|proposed|draft)\b|n't\b"
    )
    .is_match(text)
    .unwrap_or(true)
}

/// One thing the question names.
#[derive(Clone, Debug)]
struct Side {
    phrase: String,
    /// "three months of rent": how many, and of which period.
    times: i64,
    per: Option<String>,
}

impl Side {
    fn new(phrase: &str) -> Option<Side> {
        let phrase = phrase.trim().trim_end_matches([',', '.', '?']).trim();
        let multiple = fancy_regex::Regex::new(&format!(
            r"(?i)^(?:the )?({NUMBER}) (day|week|month|year)(?:s)?(?:'|’|'s|’s)? (?:of |worth of )?(.+)$"
        ))
        .expect("a fixed pattern");
        let (times, per, rest) = match multiple.captures(phrase).ok().flatten() {
            Some(m) => {
                let n = number(&m[1])?;
                if n % PLACES != 0 || n <= 0 {
                    return None;
                }
                (n / PLACES, Some(m[2].to_lowercase()), m[3].to_string())
            }
            None => (1, None, phrase.to_string()),
        };
        (!names(&rest).is_empty()).then(|| Side {
            phrase: phrase.to_string(),
            times,
            per,
        })
    }

    fn thing(&self) -> String {
        if self.per.is_none() {
            return self.phrase.clone();
        }
        re!(r"(?i)^(?:the )?\S+ \S+ (?:of |worth of )?")
            .replace(&self.phrase, "")
            .into_owned()
    }

    /// The noun the phrase is about: "the deposit on Quay Street" is about the deposit.
    fn head(&self) -> Option<String> {
        let thing = self.thing();
        let core = re!(r"(?i) (?:on|of|for|in|at|from|with|to|under) ")
            .split(&thing)
            .next()
            .and_then(Result::ok)
            .unwrap_or(&thing);
        core.split(|c: char| !c.is_alphanumeric())
            .filter(|w| !names(w).is_empty() || (w.len() == 1 && w.chars().all(char::is_uppercase)))
            .last()
            .map(stem)
    }
}

/// The first place `head` stands in `text` as more than the object of a preposition: in "a surcharge of £5 on the deposit"
/// the figure is not the deposit's.
fn subject_at(text: &str, head: &str) -> Option<usize> {
    let words: Vec<(usize, &str)> = re!(r"[\p{L}\p{N}]+|[£$€₹.,;:()]")
        .find_iter(text)
        .filter_map(Result::ok)
        .map(|m| (m.start(), m.as_str()))
        .collect();
    (0..words.len())
        .find(|&n| {
            if stem(words[n].1) != head {
                return false;
            }
            // back over the determiners and describing words of its own noun phrase
            let before = words[..n].iter().rev().take(5).map(|w| w.1.to_lowercase());
            for word in before {
                if [
                    "on", "to", "of", "for", "from", "against", "towards", "toward",
                ]
                .contains(&word.as_str())
                {
                    return false;
                }
                if [
                    "is", "are", "and", ".", ",", ";", ":", "(", ")", "may", "can", "will",
                ]
                .contains(&word.as_str())
                {
                    break;
                }
            }
            true
        })
        .map(|n| words[n].0)
}

#[derive(Clone, Debug)]
struct Bound<'a> {
    side: Side,
    fact: &'a Fact,
    figure: Quantity,
    basis: BTreeSet<String>,
}

/// The one sentence that gives `side`'s figure of the kind `dim`.
fn bind<'a>(
    side: &Side,
    dim: Dim,
    measure: &BTreeSet<String>,
    narrow: &BTreeSet<String>,
    facts: &'a [Fact],
) -> Option<Bound<'a>> {
    let mut wanted = names(&side.thing());
    let head = side.head()?;
    // what is measured need not be said again: "the lease notice" of a question about notice
    wanted.retain(|w| !measure.contains(w));
    let mut found: Vec<(usize, BTreeSet<String>, Bound<'a>)> = vec![];
    for fact in facts {
        let said = names(&fact.text);
        let about: BTreeSet<String> = said.union(&names(&fact.about)).cloned().collect();
        if fact.excepted || unsettled(&fact.text) || !wanted.is_subset(&about) {
            continue;
        }
        if !measure.iter().all(|w| said.contains(w)) {
            continue;
        }
        let figures: Vec<Quantity> = quantities(&fact.text)
            .into_iter()
            .filter(|q| q.dim() == dim)
            .collect();
        let [figure] = figures.as_slice() else {
            continue;
        };
        // without a measure to tie it, the sentence must be about the thing and not merely mention it. A length of time
        // is named by what is timed, wherever it stands ("45 days of written notice").
        let named = match dim {
            Dim::Time => said.contains(&head),
            _ => subject_at(&fact.text, &head).is_some_and(|at| at < figure.at),
        };
        if measure.is_empty() && !named {
            continue;
        }
        if found.iter().any(|f| f.2.fact.text == fact.text) {
            continue;
        }
        found.push((
            wanted.intersection(&said).count(),
            about,
            Bound {
                side: side.clone(),
                fact,
                figure: figure.clone(),
                basis: basis(&fact.text),
            },
        ));
    }
    let best = found.iter().map(|f| f.0).max()?;
    found.retain(|f| f.0 == best);
    if found.len() > 1 {
        found.retain(|f| !narrow.is_empty() && narrow.is_subset(&f.1));
    }
    match found.as_slice() {
        [only] => Some(only.2.clone()),
        _ => None,
    }
}

#[derive(Debug)]
enum Ask {
    /// "which is cheaper, A or B": up is true when the word asks for the larger figure.
    Pick {
        word: String,
        up: bool,
    },
    /// "is A longer than B"
    Verdict {
        word: String,
        up: bool,
    },
    /// "what is the difference", "how much more is A than B"
    Gap {
        word: Option<(String, bool)>,
    },
    Sum,
    Average,
}

#[derive(Debug)]
struct Question {
    ask: Ask,
    sides: Vec<Side>,
    /// What is compared, when the question names it: "notice" of "the longer notice period".
    measure: BTreeSet<String>,
    /// As worded: "notice period".
    measured: String,
    dims: Vec<Dim>,
}

const UP: &str = "more expensive|most expensive|longer|longest|higher|highest|larger|largest|bigger|biggest|greater|greatest|dearer|dearest|slower|slowest|more|most";
const DOWN: &str = "less expensive|least expensive|cheaper|cheapest|shorter|shortest|lower|lowest|smaller|smallest|faster|fastest|quicker|quickest|less|least";

fn direction(word: &str) -> Option<bool> {
    let word = word.to_lowercase();
    if UP.split('|').any(|w| w == word) {
        Some(true)
    } else {
        DOWN.split('|').any(|w| w == word).then_some(false)
    }
}

fn dims(word: &str, question: &str) -> Vec<Dim> {
    let word = word.to_lowercase();
    let money = word.contains("cheap")
        || word.contains("expensive")
        || word.contains("dear")
        || re!(r"(?i)\b(?:costs?|price[ds]?|pay|fee)\b")
            .is_match(question)
            .unwrap_or(false);
    let time = ["long", "short", "slow", "fast", "quick"]
        .iter()
        .any(|w| word.starts_with(w));
    match (time, money) {
        (true, _) => vec![Dim::Time],
        (_, true) => vec![Dim::Money],
        _ => vec![Dim::Money, Dim::Percent, Dim::Time],
    }
}

fn listed(list: &str) -> Option<Vec<Side>> {
    let list = re!(r"(?i)^\s*(?:between|out of|of|among)\s+").replace(list, "");
    re!(
        r"(?i)\s*(?:,\s*(?:or |and )?(?:(?:is it |do )?)|\s+(?:or|and|plus|versus|vs\.?|compared (?:with|to))\s+)\s*"
    )
    .split(&list)
    .filter_map(Result::ok)
    .filter(|p| !p.trim().is_empty())
    .map(Side::new)
    .collect()
}

/// What the question asks to be computed, and of what. `None` for any other question.
fn parse(question: &str) -> Option<Question> {
    if question.matches('?').count() > 1 {
        return None;
    }
    let text = question.trim().trim_end_matches(['?', '.', '!']).trim();
    let text = re!(
        r"(?i)^(?:(?:and|so|also|ok|okay|please|can you|could you|tell me|work out|calculate)[ ,]+)+"
    )
    .replace(text, "")
    .into_owned();
    // "what is not ..." asks the opposite
    if re!(r"(?i)\b(?:not|no|never|without|except)\b|n't\b")
        .is_match(&text)
        .unwrap_or(true)
    {
        return None;
    }
    let caught = |pattern: &fancy_regex::Regex| pattern.captures(&text).ok().flatten();
    let plain = |ask: Ask, sides: Option<Vec<Side>>, dims: Vec<Dim>| {
        let sides = sides?;
        (sides.len() >= 2).then_some(Question {
            ask,
            sides,
            measure: BTreeSet::new(),
            measured: String::new(),
            dims,
        })
    };
    let every = vec![Dim::Money, Dim::Time, Dim::Percent];

    for pattern in [
        re!(
            r"(?i)^(?:(?:what(?:'s| is)|how much is|give me) )?(?:the )?(?:combined |overall )?(?:total|sum)(?: cost| amount)? of (.+)$"
        ),
        re!(r"(?i)^what (?:do|does) (.+?) (?:add up to|come to|total)(?: together| altogether)?$"),
        re!(
            r"(?i)^how much (?:is|are|do|does) (.+?) (?:(?:add up|come) to(?: together| altogether)?|together|combined|altogether|in total)$"
        ),
        re!(r"(?i)^(?:add(?: up| together)?) (.+?)(?: together)?$"),
        re!(r"(?i)^(?:what(?:'s| is)|how much is) (.+? plus .+)$"),
    ] {
        if let Some(m) = caught(pattern) {
            return plain(Ask::Sum, listed(&m[1]), every);
        }
    }
    if let Some(m) = caught(re!(
        r"(?i)^(?:(?:what(?:'s| is)|give me) )?(?:the )?average (?:of )?(.+)$"
    )) {
        return plain(Ask::Average, listed(&m[1]), every);
    }
    if let Some(m) = caught(re!(
        r"(?i)^(?:(?:what(?:'s| is)|how (?:big|large) is) )?the difference (?:in [a-z ]+? )?between (.+)$"
    )) {
        let out = plain(Ask::Gap { word: None }, listed(&m[1]), every)?;
        return (out.sides.len() == 2).then_some(out);
    }
    if let Some(m) = caught(re!(
        r"(?i)^compare (.+?) (?:with|to|and|against) (.+?),? and (?:explain|tell me|show me|say) (?:what )?the difference$"
    )) {
        let sides = [&m[1], &m[2]].into_iter().map(Side::new).collect();
        return plain(Ask::Gap { word: None }, sides, every);
    }
    let how = fancy_regex::Regex::new(&format!(
        r"(?i)^(?:by )?how (?:much|many [a-z]+) ({UP}|{DOWN}) (?:is|are|does|do) (.+?) (?:(?:cost|last|take) )?than (.+)$"
    ))
    .expect("a fixed pattern");
    if let Some(m) = how.captures(&text).ok().flatten() {
        let word = m[1].to_lowercase();
        let ask = Ask::Gap {
            word: Some((word.clone(), direction(&word)?)),
        };
        return plain(
            ask,
            [&m[2], &m[3]].into_iter().map(Side::new).collect(),
            dims(&word, &text),
        );
    }
    let verdict = fancy_regex::Regex::new(&format!(
        r"(?i)^(?:is|are|does|do) (.+?) (?:(?:cost|last|take) )?({UP}|{DOWN}) than (.+)$"
    ))
    .expect("a fixed pattern");
    if let Some(m) = verdict.captures(&text).ok().flatten() {
        let word = m[2].to_lowercase();
        let (mut left, mut right) = (m[1].trim().to_string(), m[3].trim().to_string());
        let mut measured = String::new();
        // "is the notice for the lease longer than for the cold store contract"
        if let Some((preposition, rest)) = right.split_once(' ') {
            if ["for", "on", "in", "of", "under", "with"]
                .contains(&preposition.to_lowercase().as_str())
            {
                let (before, after) = left.rsplit_once(&format!(" {preposition} "))?;
                measured = re!(r"(?i)^(?:the|a|an) ").replace(before, "").into_owned();
                (left, right) = (after.to_string(), rest.to_string());
            }
        }
        let ask = Ask::Verdict {
            word: word.clone(),
            up: direction(&word)?,
        };
        let mut out = plain(
            ask,
            [left, right].iter().map(|s| Side::new(s)).collect(),
            dims(&word, &text),
        )?;
        out.measure = measure_words(&measured);
        out.measured = measured;
        return Some(out);
    }
    let pick = fancy_regex::Regex::new(&format!(
        r"(?i)^(?:which|what)\b([^,:]*?)\b({UP}|{DOWN})\b([^,:]*?)(?:[,:]| out of | of | between )\s*(.+? (?:or|and|vs\.?|versus) .+)$"
    ))
    .expect("a fixed pattern");
    let bare = fancy_regex::Regex::new(&format!(
        r"(?i)^(?:which|what)\b([^,:]*?)\b({UP}|{DOWN})\b()\s+(.+? (?:or|vs\.?|versus) .+)$"
    ))
    .expect("a fixed pattern");
    let m = pick
        .captures(&text)
        .ok()
        .flatten()
        .or_else(|| bare.captures(&text).ok().flatten())?;
    let word = m[2].to_lowercase();
    let after = m[3].trim();
    let mut out = plain(
        Ask::Pick {
            word: word.clone(),
            up: direction(&word)?,
        },
        listed(&m[4]),
        dims(&word, &text),
    )?;
    out.measured = after.to_string();
    out.measure = measure_words(after);
    Some(out)
}

/// The words of a measure that must stand in each source sentence: "notice" of "notice period".
fn measure_words(said: &str) -> BTreeSet<String> {
    const GENERIC: &str =
        " period time length amount rate fee cost price sum term option one choice thing ";
    said.split_whitespace()
        .filter(|w| !GENERIC.contains(&format!(" {} ", w.to_lowercase())))
        .flat_map(names)
        .collect()
}

fn grouped(value: i64) -> String {
    let (whole, part) = (value / PLACES, (value % PLACES).abs());
    let digits = whole.to_string();
    let mut out = String::new();
    for (i, c) in digits.chars().enumerate() {
        if i > 0 && (digits.len() - i) % 3 == 0 && c != '-' {
            out.push(',');
        }
        out.push(c);
    }
    if part > 0 {
        let part = format!("{part:04}");
        let part = part.trim_end_matches('0');
        let pad = if part.len() == 1 { "0" } else { "" };
        out = format!("{out}.{part}{pad}");
    }
    out
}

/// A computed figure, written the way `like` was printed.
fn worded(value: i64, like: &Quantity) -> String {
    let number = grouped(value);
    let one = value == PLACES;
    match like.kind {
        Kind::Percent => format!("{number}%"),
        Kind::Time => format!("{number} {}{}", like.unit, if one { "" } else { "s" }),
        Kind::Money(code) => {
            let sign = like.printed.chars().next().unwrap_or(' ');
            if "£$€₹".contains(sign) {
                return format!("{sign}{number}");
            }
            let word = like.printed.split_whitespace().last().unwrap_or(code);
            if word.chars().all(|c| c.is_ascii_uppercase()) {
                format!("{number} {code}")
            } else {
                format!("{number} {}", word.to_lowercase())
            }
        }
    }
}

fn capital(text: &str) -> String {
    let mut letters = text.chars();
    letters.next().map_or(String::new(), |first| {
        first.to_uppercase().collect::<String>() + letters.as_str()
    })
}

/// "the deposit" said of the thing bound, so that it reads in a sentence.
fn called(bound: &Bound) -> String {
    let phrase = &bound.side.phrase;
    if re!(r"(?i)^(?:the|a|an|my|our|your|their|this|that)\b|^[A-Z0-9]")
        .is_match(phrase)
        .unwrap_or(false)
        || bound.side.per.is_some()
    {
        phrase.clone()
    } else {
        format!("the {phrase}")
    }
}

/// The conclusion first, then the sentences it was computed from, each with its source.
fn made(used: &[Bound], conclusion: &str) -> Drawn {
    let (mut lines, mut cited, mut labels) = (vec![], vec![], vec![]);
    for bound in used {
        let line = format!("- {} {}", bound.fact.text.trim(), bound.fact.label);
        if !lines.contains(&line) {
            lines.push(line);
        }
        if !cited.contains(&bound.fact.chunk_id) {
            cited.push(bound.fact.chunk_id.clone());
        }
        if !labels.contains(&bound.fact.label) {
            labels.push(bound.fact.label.clone());
        }
    }
    Drawn {
        answer: format!(
            "{conclusion} {}\n\nFrom your files:\n{}",
            labels.join(" "),
            lines.join("\n")
        ),
        cited,
    }
}

/// Two time periods, or two different rates, cannot be set against each other. A one-off figure against a periodic one can,
/// and is said to be one.
fn bases(used: &[Bound]) -> Result<Option<String>, String> {
    let time = ["hour", "day", "week", "month", "quarter", "year"];
    let mut seen: Vec<(&Bound, &BTreeSet<String>)> = vec![];
    let mut none: Vec<&Bound> = vec![];
    for bound in used {
        if bound.basis.is_empty() {
            none.push(bound);
        } else {
            seen.push((bound, &bound.basis));
        }
    }
    let Some((first, basis)) = seen.first() else {
        return Ok(None);
    };
    let per = |b: &Bound| {
        b.basis
            .iter()
            .cloned()
            .collect::<Vec<_>>()
            .join(" and per ")
    };
    if let Some((other, _)) = seen.iter().find(|(_, b)| b != basis) {
        return Err(format!(
            "{} is given per {} and {} per {}",
            called(first),
            per(first),
            called(other),
            per(other)
        ));
    }
    if none.is_empty() {
        return Ok(None);
    }
    if basis.iter().any(|b| !time.contains(&b.as_str())) {
        return Err(format!(
            "{} is a rate per {} and {} is not",
            called(first),
            per(first),
            called(none[0])
        ));
    }
    Ok(Some(format!(
        "Note that {} is per {}; {} is not stated as recurring.",
        called(first),
        per(first),
        called(none[0])
    )))
}

fn refused(used: &[Bound], why: &str) -> Drawn {
    made(
        used,
        &format!("These cannot be compared or combined as they stand: {why}."),
    )
}

/// `None` when the lengths overlap: a month against 30 days.
fn order(a: &Quantity, b: &Quantity) -> Option<Ordering> {
    if a.kind != Kind::Time {
        return Some(a.value.cmp(&b.value));
    }
    let months = |q: &Quantity| match q.unit {
        "month" => Some(i128::from(q.value)),
        "year" => Some(i128::from(q.value) * 12),
        _ => None,
    };
    if let (Some(a), Some(b)) = (months(a), months(b)) {
        return Some(a.cmp(&b));
    }
    let ((al, ah), (bl, bh)) = (a.span(), b.span());
    if al > bh {
        Some(Ordering::Greater)
    } else if ah < bl {
        Some(Ordering::Less)
    } else {
        (al == ah && bl == bh && al == bl).then_some(Ordering::Equal)
    }
}

/// The exact difference of two figures of one kind, when there is one.
fn gap(a: &Quantity, b: &Quantity) -> Option<String> {
    if a.kind != Kind::Time || a.unit == b.unit {
        return Some(worded((a.value - b.value).checked_abs()?, a));
    }
    let months = |q: &Quantity| match q.unit {
        "month" => Some(1),
        "year" => Some(12),
        _ => None,
    };
    if let (Some(x), Some(y)) = (months(a), months(b)) {
        let finer = if x < y { a } else { b };
        return Some(worded((a.value * x - b.value * y).checked_abs()?, finer));
    }
    // a month or year against days has no exact difference
    if months(a).is_some() || months(b).is_some() {
        return None;
    }
    let size = |q: &Quantity| {
        Quantity {
            value: 1,
            ..q.clone()
        }
        .span()
        .0
    };
    let finer = if size(a) <= size(b) { a } else { b };
    let diff = (a.span().0 - b.span().0).abs();
    (diff % size(finer) == 0)
        .then(|| i64::try_from(diff / size(finer)).ok())
        .flatten()
        .map(|n| worded(n, finer))
}

/// The answer to `question` computed from `facts`, or why the figures asked about cannot be set against each other.
pub fn drawn(question: &str, facts: &[Fact]) -> Option<Drawn> {
    let asked = parse(question)?;
    // "on Quay Street" after the last thing named places the others too, when one of them could be either of two
    let narrow = asked.sides.last().map_or_else(BTreeSet::new, |s| {
        let thing = s.thing();
        re!(r"(?i) (?:on|at|in|under|for|from) (.+)$")
            .captures(&thing)
            .ok()
            .flatten()
            .map_or_else(BTreeSet::new, |m| names(&m[1]))
    });
    let mut bound: Vec<Vec<Bound>> = asked
        .dims
        .iter()
        .filter_map(|dim| {
            // "the supplier notice or the cold store notice": the noun they share is what is timed
            let mut measure = asked.measure.clone();
            if *dim == Dim::Time && measure.is_empty() {
                let heads: BTreeSet<Option<String>> = asked.sides.iter().map(Side::head).collect();
                if heads.len() == 1 {
                    measure.extend(heads.into_iter().flatten());
                }
            }
            let used: Vec<Bound> = asked
                .sides
                .iter()
                .map(|s| bind(s, *dim, &measure, &narrow, facts))
                .collect::<Option<_>>()?;
            // a length of time is a length of something: "which is longer, the lease or the contract" names documents,
            // not what is timed in them
            let documents = *dim == Dim::Time
                && measure.is_empty()
                && used.iter().any(|b| {
                    b.side
                        .head()
                        .is_none_or(|h| names(&b.fact.about).contains(&h))
                });
            (!documents).then_some(used)
        })
        .collect();
    // figures of two kinds could both answer: the question does not say which is meant
    if bound.len() != 1 {
        return None;
    }
    let used = bound.pop()?;
    let mut sentences: BTreeSet<&str> = BTreeSet::new();
    if !used.iter().all(|b| sentences.insert(b.fact.text.as_str())) {
        return None;
    }
    let currencies: BTreeSet<&str> = used
        .iter()
        .filter_map(|b| match b.figure.kind {
            Kind::Money(code) => Some(code),
            _ => None,
        })
        .collect();
    if currencies.len() > 1 {
        let list: Vec<String> = used
            .iter()
            .map(|b| format!("{} is {}", called(b), b.figure.printed))
            .collect();
        return Some(refused(
            &used,
            &format!(
                "they are in different currencies ({}) and no exchange rate is stated",
                list.join(", ")
            ),
        ));
    }
    let adding = matches!(asked.ask, Ask::Sum | Ask::Average);
    for b in &used {
        // "three months of rent" needs rent stated per month; "one month of rent" may also be the only rent stated
        if let Some(per) = &b.side.per {
            let stated = b.basis.iter().any(|x| x == per);
            if !adding || (!stated && (b.side.times != 1 || !b.basis.is_empty())) {
                return None;
            }
        }
    }
    let note = match bases(&used) {
        Ok(note) => note,
        Err(why) => return Some(refused(&used, &why)),
    };
    // a multiplied figure is no longer periodic: nothing to note about it
    let note = note.filter(|_| !used.iter().any(|b| b.side.per.is_some()));
    let shown = |b: &Bound| format!("{} ({})", called(b), b.figure.printed);
    let conclusion = match &asked.ask {
        Ask::Sum | Ask::Average => {
            let mut total = 0i64;
            for b in &used {
                total = total.checked_add(b.figure.value.checked_mul(b.side.times)?)?;
            }
            let like = &used[0].figure;
            if used.iter().any(|b| b.figure.unit != like.unit) {
                return None;
            }
            let parts: Vec<String> = used
                .iter()
                .map(|b| {
                    let times = if b.side.times > 1 {
                        format!("{} × ", b.side.times)
                    } else {
                        String::new()
                    };
                    format!("{times}{} for {}", b.figure.printed, called(b))
                })
                .collect();
            if matches!(asked.ask, Ask::Sum) {
                format!(
                    "Together that is {}. That is {}.",
                    worded(total, like),
                    parts.join(" plus ")
                )
            } else {
                let count = i64::try_from(used.len()).ok()?;
                // to two places, and said to be rounded when it is
                let cents = (total + count * 50) / (count * 100) * 100;
                let about = if cents * count == total { "" } else { "about " };
                format!(
                    "The average is {about}{}, from {}.",
                    worded(cents, like),
                    parts.join(", ")
                )
            }
        }
        Ask::Gap { word } => {
            let [a, b] = used.as_slice() else { return None };
            let Some(side) = order(&a.figure, &b.figure) else {
                return Some(refused(&used, &overlap(a, b)));
            };
            if side == Ordering::Equal {
                format!(
                    "There is no difference: {} and {} are the same.",
                    shown(a),
                    shown(b)
                )
            } else {
                let (big, small) = if side == Ordering::Greater {
                    (a, b)
                } else {
                    (b, a)
                };
                let Some(by) = gap(&big.figure, &small.figure) else {
                    return Some(made(
                        &used,
                        &format!(
                            "{} is more than {}, but the exact difference cannot be worked out because months and years vary in length.",
                            capital(&shown(big)),
                            shown(small)
                        ),
                    ));
                };
                let wrong = word
                    .as_ref()
                    .filter(|(_, up)| (side == Ordering::Greater) != *up)
                    .map_or(String::new(), |(word, _)| {
                        format!("{} is not {word} than {}. ", capital(&called(a)), called(b))
                    });
                format!(
                    "{wrong}The difference is {by}: {} is more than {}.",
                    shown(big),
                    shown(small)
                )
            }
        }
        Ask::Verdict { word, up } => {
            let [a, b] = used.as_slice() else { return None };
            let Some(side) = order(&a.figure, &b.figure) else {
                return Some(refused(&used, &overlap(a, b)));
            };
            let yes = side
                == if *up {
                    Ordering::Greater
                } else {
                    Ordering::Less
                };
            let relation = match side {
                Ordering::Equal => "is the same as".to_string(),
                _ if yes => format!("is {word} than"),
                _ => format!("is not {word} than"),
            };
            let of = if asked.measured.is_empty() {
                capital(&called(a))
            } else {
                format!("The {} for {}", asked.measured, called(a))
            };
            format!(
                "{}. {of} ({}) {relation} {} ({}).",
                if yes { "Yes" } else { "No" },
                a.figure.printed,
                if asked.measured.is_empty() {
                    called(b)
                } else {
                    format!("for {}", called(b))
                },
                b.figure.printed
            )
        }
        Ask::Pick { word, up } => {
            let mut ranked: Vec<&Bound> = used.iter().collect();
            for (i, a) in ranked.iter().enumerate() {
                if let Some(b) = ranked[i + 1..]
                    .iter()
                    .find(|b| order(&a.figure, &b.figure).is_none())
                {
                    return Some(refused(&used, &overlap(a, b)));
                }
            }
            ranked.sort_by(|a, b| {
                let side = order(&a.figure, &b.figure).unwrap_or(Ordering::Equal);
                if *up {
                    side.reverse()
                } else {
                    side
                }
            });
            let (first, second) = (ranked[0], ranked[1]);
            if order(&first.figure, &second.figure) == Some(Ordering::Equal) {
                format!("Neither is {word}: {} and {}.", shown(first), shown(second))
            } else {
                let has = if asked.measured.is_empty() {
                    format!("is {word}")
                } else if asked.measured.starts_with(char::is_alphabetic) {
                    format!("has the {word} {}", asked.measured)
                } else {
                    format!("is {word}")
                };
                let rest: Vec<String> = ranked[1..]
                    .iter()
                    .map(|b| format!("{} for {}", b.figure.printed, called(b)))
                    .collect();
                let by = match ranked.as_slice() {
                    [a, b] if a.figure.kind != Kind::Time => gap(&a.figure, &b.figure)
                        .map_or(String::new(), |g| format!(" The difference is {g}.")),
                    _ => String::new(),
                };
                format!(
                    "{} {has}: {}, against {}.{by}",
                    capital(&called(first)),
                    first.figure.printed,
                    rest.join(" and ")
                )
            }
        }
    };
    let conclusion = match note {
        Some(note) => format!("{conclusion} {}", capital(&note)),
        None => conclusion,
    };
    Some(made(&used, &conclusion))
}

fn overlap(a: &Bound, b: &Bound) -> String {
    format!(
        "{} and {} may be longer or shorter than each other, because a month is 28 to 31 days and a year 365 or 366",
        a.figure.printed, b.figure.printed
    )
}

#[cfg(test)]
#[path = "conclusion_tests.rs"]
mod tests;
