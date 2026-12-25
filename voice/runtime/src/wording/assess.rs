//! What was heard: conservative, auditable corrections of Indian currency terms, and whether there is material
//! uncertainty. A question is asked only when a second recogniser heard a material item differently, the recogniser was
//! very unsure of a word carrying one, or the text contradicts itself. A number on its own is not a reason. Digits are
//! never edited, so an amount cannot change value here.
use std::collections::BTreeMap;

use serde_json::{json, Value};

use super::number::{words_to_number, Dec, ONES, TENS};
use super::text::{all, capitalize, group, re, rep, sub, words, Regex};

const NUM: &str = r"(?:\d[\d,]*(?:\.\d+)?|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred)";

pub struct Corrected {
    pub original: String,
    pub text: String,
    pub corrections: Vec<Value>,
    pub flags: Vec<Value>,
}

pub fn correct(text: &str) -> anyhow::Result<Corrected> {
    static SAFE: std::sync::LazyLock<Vec<(&str, Regex, &str)>> = std::sync::LazyLock::new(|| {
        let r = |p: String| Regex::new(&p).expect("built-in pattern");
        vec![
            // "12 lack" is not English; "a lack of" and "no lack" are not preceded by a number
            ("lack->lakh", r(format!(r"(?i)\b({NUM})([\s-]+)(?:lack|lac|lak|lakhh)(s?)\b(?!\s+of\b)")), "${1}${2}lakh${3}"),
            // only inside an amount already introduced by "rupees ... and N pays"
            ("pays->paise", r(format!(r"(?i)\b(rupees?\b[^.?!]{{0,40}}?\band\s+{NUM}(?:[\s-]+{NUM})?\s+)(?:pays|pice|paisey)\b")), "${1}paise"),
            ("crores-spelling", r(format!(r"(?i)\b({NUM})([\s-]+)(?:crorre|krore|karor)(s?)\b")), "${1}${2}crore${3}"),
        ]
    });
    static DOUBT: std::sync::LazyLock<Vec<(&str, Regex)>> = std::sync::LazyLock::new(|| {
        let r = |p: String| Regex::new(&p).expect("built-in pattern");
        vec![
            ("'core' after a number may be 'crore' (or CPU cores)", r(format!(r"(?i)\b{NUM}[\s-]+cores?\b"))),
            ("'crow', 'grow' or 'crew' after a number may be 'crore'", r(format!(r"(?i)\b{NUM}[\s-]+(?:crows?|grows?|crews?|crawl)\b"))),
            ("'ruby' or 'rupee' sounds: confirm the currency", r(format!(r"(?i)\b{NUM}[\s-]+(?:rubies|ruby|rupay)\b"))),
            ("'pays' after a number may be 'paise'", r(format!(r"(?i)\b{NUM}\s+pays\b"))),
            ("'lack of' after a number may be 'lakh of'", r(format!(r"(?i)\b{NUM}\s+lack\s+of\b"))),
            ("'fifteen/fifty'-type words are often confused; confirm the figure",
             r(r"(?i)\b(?:thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|thirty|forty|fifty|sixty|seventy|eighty|ninety)\b".to_string())),
        ]
    });
    let (mut out, mut corrections, mut flags) = (text.to_string(), vec![], vec![]);
    for (rule, pattern, with) in SAFE.iter() {
        out = sub(pattern, &out, |c| {
            let mut to = String::new();
            c.expand(with, &mut to);
            corrections.push(json!({"rule": rule, "from": group(c, 0), "to": to}));
            Ok(to)
        })?;
    }
    for (why, pattern) in DOUBT.iter() {
        for span in all(pattern, &out)? {
            flags.push(json!({"why": why, "span": span}));
        }
    }
    Ok(Corrected { original: text.to_string(), text: out, corrections, flags })
}

const SCALES: [&str; 8] = ["hundred", "thousand", "lakh", "lakhs", "million", "crore", "crores", "billion"];

fn is_number_word(t: &str) -> bool {
    ONES.contains(&t) || (!t.is_empty() && TENS.contains(&t)) || SCALES.contains(&t)
}

fn unit_value(w: &str) -> Option<i64> {
    ONES.iter().position(|x| *x == w).map(|i| i as i64)
}

fn say_number(tokens: &[String]) -> Option<Dec> {
    let t: Vec<&str> = tokens.iter().map(|t| match t.as_str() { "lakhs" => "lakh", "crores" => "crore", o => o }).collect();
    // "twenty twenty-five" and "nineteen ninety nine" are years, not sums
    if t.len() >= 2 && !t.iter().any(|x| SCALES.contains(x)) && (t[0] == "nineteen" || t[0] == "twenty") {
        if let Some(rest) = words_to_number(&t[1..].join(" ")) {
            let value = rest.integral().filter(|v| (10..=99).contains(v));
            if let Some(v) = value {
                return Some(Dec::int(if t[0] == "nineteen" { 1900 } else { 2000 } + v));
            }
        }
    }
    words_to_number(&t.join(" "))
}

fn written(v: Dec) -> String {
    v.integral().map_or_else(|| v.show().trim_end_matches('0').to_string(), |i| i.to_string())
}

/// One spelling for the ways recognisers write the same thing.
pub fn canonical(text: &str) -> anyhow::Result<String> {
    let s = text.to_lowercase().replace('\u{2019}', "'");
    let s = rep(re!(r"(?<=\d),(?=\d)"), &s, "")?;
    // A sign is part of the figure: "-5", "negative five" and "minus 5" are one thing, and not the same thing as "5".
    let s = rep(re!(r"(?<![\w.])[-\u{2212}](?=[₹$]?\d)"), &s, "minus ")?;
    let s = rep(re!(r"\bnegative\b"), &s, "minus")?;
    let s = rep(re!(r"\bf\.?\s?y\.?(?=\W|\d)"), &s, "fy ")?;
    let s = rep(re!(r"\b(?:financial|fiscal) year\b"), &s, "fy ")?;
    let s = sub(re!(r"\bq\s?\.?\s?(one|two|three|four)\b"), &s, |c| Ok(format!("q{}", unit_value(group(c, 1)).unwrap_or(0))))?;
    let s = rep(re!(r"\bq[\s.-]+([1-4])\b"), &s, "q${1}")?;
    let s = sub(re!(r"\b(first|second|third|fourth|1st|2nd|3rd|4th) quarter\b"), &s, |c| {
        let q = match group(c, 1) { "first" | "1st" => 1, "second" | "2nd" => 2, "third" | "3rd" => 3, _ => 4 };
        Ok(format!("q{q}"))
    })?;
    let s = sub(re!(r"\bquarter ([1-4]|one|two|three|four)\b"), &s, |c| {
        let q = group(c, 1);
        Ok(format!("q{}", unit_value(q).map_or_else(|| q.to_string(), |v| v.to_string())))
    })?;
    let s = rep(re!(r"\bper cent\b"), &s, "percent")?;
    // "5 lakh" and "five lakh" are the same amount
    let amount = re!(r"\b(\d+(?:\.\d+)?)\s+(hundred|thousand|lakh|lakhs|million|crore|crores|billion)\b");
    let s = sub(amount, &s, |c| {
        let multiplier: i128 = match group(c, 2) {
            "hundred" => 100, "thousand" => 1_000, "lakh" | "lakhs" => 100_000, "million" => 1_000_000, "crore" | "crores" => 10_000_000, _ => 1_000_000_000,
        };
        // Exact: a value too long to hold is left as written rather than rounded.
        let scaled = Dec::parse(group(c, 1)).and_then(|n| Ok((n.integral().is_none_or(|w| w < multiplier), n.times(multiplier)?)));
        Ok(match scaled {
            Ok((true, v)) => {
                let shown = v.show();
                let shown = if shown.contains('.') { shown.trim_end_matches('0').trim_end_matches('.') } else { &shown };
                format!("{shown} {}", group(c, 2))
            }
            _ => group(c, 0).to_string(),
        })
    })?;

    let (mut out, mut run): (Vec<String>, Vec<String>) = (vec![], vec![]);
    fn flush(out: &mut Vec<String>, run: &mut Vec<String>) {
        // "twenty twenty-five twenty-six" is a year and then another number
        while run.len() >= 2 && (run[0] == "nineteen" || run[0] == "twenty") && !run.iter().any(|t| SCALES.contains(&t.as_str())) {
            let year = [3, 2].into_iter().filter(|&k| run.len() >= k)
                .find(|&k| say_number(&run[..k]).and_then(Dec::integral).is_some_and(|v| v > 1900));
            let Some(k) = year else { break };
            out.push(say_number(&run[..k]).map(written).unwrap_or_default());
            run.drain(..k);
        }
        if !run.is_empty() {
            let value = if run.iter().all(|t| SCALES.contains(&t.as_str())) { None } else { say_number(run) };
            match value {
                None => out.append(run),
                Some(v) => {
                    out.push(written(v));
                    if let Some(last) = run.last().filter(|t| SCALES.contains(&t.as_str()) && *t != "hundred") {
                        out.push(last.clone());
                    }
                }
            }
            run.clear();
        }
    }
    for token in all(re!(r"q[1-4]|\d+(?:\.\d+)?|[a-z]+(?:'[a-z]+)?|[%₹$]"), &s)? {
        let joins = (token == "and" && run.last().is_some_and(|t| SCALES.contains(&t.as_str()))) || (token == "point" && !run.is_empty());
        if is_number_word(token) || joins {
            run.push(token.to_string());
        } else {
            flush(&mut out, &mut run);
            out.push(token.to_string());
        }
    }
    flush(&mut out, &mut run);
    Ok(out.join(" "))
}

fn unit_word(w: &str) -> Option<&'static str> {
    Some(match w {
        "percent" | "percentage" | "%" => "%", "rupees" | "rupee" | "rs" | "inr" | "₹" => "INR", "dollars" | "dollar" | "$" | "usd" => "USD",
        "paise" => "paise", "kg" | "kilograms" => "kg", "kilometres" | "kilometers" | "km" => "km", "days" | "day" => "day",
        "hours" => "hour", _ => return None,
    })
}

const MONTHS: [&str; 12] = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"];

/// The things that would change the answer if misheard, with how often each was said.
pub fn items(text: &str, vocabulary: &[String]) -> anyhow::Result<BTreeMap<String, usize>> {
    let mut got: BTreeMap<String, usize> = BTreeMap::new();
    let mut add = |k: String| *got.entry(k).or_default() += 1;
    // financial years: "fy 2025 26", "fy 2025 to 2026", "fy 25 26" all mean the year that starts in 2025
    let c = sub(re!(r"\bfy (\d{4}|\d{2})(?: (?:to )?(\d{4}|\d{2})\b)?"), &canonical(text)?, |m| {
        let full = |y: &str| -> anyhow::Result<i64> { Ok(if y.len() == 4 { y.parse()? } else { 2000 + y.parse::<i64>()? }) };
        let a = full(group(m, 1))?;
        match m.get(2).map(|x| x.as_str()) {
            Some(second) => {
                let b: i64 = if second.len() == 4 { second.parse()? } else { a / 100 * 100 + second.parse::<i64>()? };
                add(if b == a + 1 { format!("FY{a}") } else { format!("inconsistent years {a} and {b}") });
            }
            None => add(format!("FY{a}")),
        }
        Ok(" ".to_string())
    })?;
    for q in all(re!(r"\bq[1-4]\b"), &c)? {
        add(q.to_uppercase());
    }
    let c = rep(re!(r"\bq[1-4]\b"), &c, " ")?;
    for n in all(re!(r"(?:\bminus [₹$]?\s?)?\d+(?:\.\d+)?"), &c)? {
        add(figure(n));
    }
    let said_words: Vec<&str> = c.split_whitespace().collect();
    for (i, w) in said_words.iter().enumerate() {
        let after_preposition = i > 0 && ["in", "of", "for", "since", "until", "till", "by"].contains(&said_words[i - 1]);
        if MONTHS.contains(w) && (*w != "may" || after_preposition) {
            add(capitalize(w));
        }
        if let Some(u) = unit_word(w) {
            add(u.to_string());
        }
    }
    for _ in all(re!(r"\b(?:not|no|never|none|nothing|neither|nor|without|except|excluding|cannot|\w+n't)\b"), &text.to_lowercase().replace('\u{2019}', "'"))? {
        add("not".into());
    }
    let said = format!(" {} ", canonical(text)?);
    let mut named = std::collections::BTreeSet::new();
    for name in vocabulary {
        // Any distinguishing word of a document's name, not only its first two ("Harbor Sales" and "Harbor Costs").
        let stem = name.rsplit_once('.').map_or(name.as_str(), |x| x.0).to_lowercase();
        let words = all(re!(r"[a-z]+|\d+"), &stem)?;
        // The leading pair is counted below; every other distinguishing word is counted here, once however many files have it.
        let paired = if words.len() >= 2 && words[..2].iter().all(|w| w.chars().all(char::is_alphabetic) && *w != "q" && *w != "fy") { 2 } else { 0 };
        for w in &words[paired..] {
            if w.len() >= 4 && w.chars().all(char::is_alphabetic) && !GENERIC.contains(w) && said.contains(&format!(" {w} ")) {
                named.insert(format!("name {w}"));
            }
        }
        // a document is named by its leading words: "board memo", "ops review"
        let stem = name.rsplit_once('.').map_or(name.as_str(), |x| x.0).to_lowercase();
        let lead: Vec<&str> = all(re!(r"[a-z]+|\d+"), &stem)?.into_iter()
            .take_while(|w| !(w.chars().all(char::is_numeric) || *w == "q" || *w == "fy")).collect();
        if lead.len() >= 2 {
            let two = lead[..2].join(" ");
            if said.contains(&format!(" {two} ")) {
                add(two);
            }
        }
    }
    for n in named {
        add(n);
    }
    Ok(got)
}

const GENERIC: [&str; 24] = ["final", "copy", "draft", "report", "document", "spreadsheet", "file", "notes", "summary", "plan", "data",
    "list", "sheet", "pdf", "docx", "xlsx", "with", "from", "this", "that", "what", "have", "year", "month"];

fn figure(n: &str) -> String {
    let negative = n.starts_with("minus");
    let digits: String = n.chars().filter(|c| c.is_ascii_digit() || *c == '.').collect();
    let digits = if digits.contains('.') { digits.trim_end_matches('0').trim_end_matches('.') } else { &digits };
    format!("{}{digits}", if negative { "-" } else { "" })
}

/// The material words in the order they were said. "From March to April" and "from April to March" count the same and
/// mean the opposite.
pub fn sequence(text: &str) -> anyhow::Result<Vec<String>> {
    let c = canonical(text)?;
    Ok(all(re!(r"(?:\bminus [₹$]?\s?)?\d+(?:\.\d+)?|\b(?:q[1-4]|january|february|march|april|june|july|august|september|october|november|december|more|less|higher|lower|greater|smaller|before|after|from|to|than|minus)\b"), &c)?
        .into_iter().map(|t| if t.ends_with(|ch: char| ch.is_ascii_digit()) && !t.starts_with('q') { figure(t) } else { t.to_string() }).collect())
}

/// Words that look like the name of a person or place: capitalised away from the start of a sentence.
pub fn names(text: &str) -> anyhow::Result<Vec<String>> {
    Ok(all(re!(r"(?<=[\p{L}\p{N},;:] )\p{Lu}\p{Ll}{2,}"), text)?.into_iter()
        .map(str::to_lowercase).filter(|w| !MONTHS.contains(&w.as_str())).collect())
}

pub struct Assessment {
    pub risks: Vec<String>,
    /// Material items only in the text, and only in the alternative.
    pub heard: Vec<String>,
    pub other: Vec<String>,
}

/// Below this a recogniser's word probability counts as very unsure (a development threshold, not a calibrated one).
const LOW_CONFIDENCE: f64 = 0.35;

fn missing(from: &BTreeMap<String, usize>, in_other: &BTreeMap<String, usize>) -> Vec<String> {
    from.iter().flat_map(|(k, n)| std::iter::repeat_n(k.clone(), n.saturating_sub(in_other.get(k).copied().unwrap_or(0)))).collect()
}

pub fn assess(text: &str, alternative: Option<&str>, heard_words: &[(String, f64)], vocabulary: &[String]) -> anyhow::Result<Assessment> {
    let a = items(text, vocabulary)?;
    let (mut risks, mut mine, mut theirs) = (vec![], vec![], vec![]);
    risks.extend(a.keys().find(|k| k.starts_with("inconsistent")).cloned());
    if let Some(alternative) = alternative.filter(|x| !x.trim().is_empty()) {
        let b = items(alternative, vocabulary)?;
        mine = missing(&a, &b);
        theirs = missing(&b, &a);
        // A name one reading has and the other does not contain at all, in any capitalisation.
        let plain = |t: &str| t.to_lowercase().split(|c: char| !c.is_alphanumeric()).map(str::to_string).collect::<Vec<_>>();
        let (spoken, other) = (plain(text), plain(alternative));
        mine.extend(names(text)?.into_iter().filter(|n| !other.contains(n)));
        theirs.extend(names(alternative)?.into_iter().filter(|n| !spoken.contains(n)));
        if mine.is_empty() && theirs.is_empty() {
            let (x, y) = (sequence(text)?, sequence(alternative)?);
            // Only when the same material things were said: a difference in their number is found above.
            let sorted = |v: &[String]| { let mut v = v.to_vec(); v.sort(); v };
            if x != y && sorted(&x) == sorted(&y) {
                (mine, theirs) = (x, y);
            }
        }
        if !mine.is_empty() || !theirs.is_empty() {
            risks.push("two recognizers disagree".to_string());
        }
    }
    for (w, p) in heard_words {
        let named = names(text)?.iter().any(|n| w.to_lowercase().trim_matches(|c: char| !c.is_alphanumeric()) == n);
        if *p < LOW_CONFIDENCE && (named || !items(w, &[])?.is_empty()) {
            risks.push(format!("unsure of '{}'", words(w)));
            break;
        }
    }
    Ok(Assessment { risks, heard: mine, other: theirs })
}
