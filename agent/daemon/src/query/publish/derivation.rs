//! A figure the answer states but no passage prints is published only when `docket_core::derive` recomputes it from figures
//! the answer states and a cited passage or the question prints. This reads the text for it (numbers and their units, the
//! operations the question cues, the calculations the answer writes out), as `query/derivation.py` does.

use super::text::{contains, figures, is_match, re, regex, without_pages};
use docket_core::decimal::Decimal;
use docket_core::derive::{derive, DeriveRequest, DeriveResult, Equation, Occurrence, Source};
use fancy_regex::Regex;
use std::collections::BTreeSet;
use std::sync::LazyLock;

const CURRENCIES: &str = " gbp usd eur jpy chf cad aud nzd inr cny sek nok dkk zar ";
const QUANTITIES: &str = " mwh kwh gwh twh kw mw tonnes tonne tons kg km miles hours hour days day nights night months month years year beds bed admissions units people staff passengers vehicles ";

fn occurrences(text: &str) -> Vec<Occurrence> {
    let number = re!(r"(?<![\w.,])(-?)\s?((?:\d[\d,]*)(?:\.\d+)?)(?![\w])");
    let mut out = vec![];
    for found in number.captures_iter(text).filter_map(Result::ok) {
        let (Some(whole), Some(sign), Some(digits)) = (found.get(0), found.get(1), found.get(2))
        else {
            continue;
        };
        let value = format!("{}{}", sign.as_str(), digits.as_str().replace(',', ""));
        let decimals = digits
            .as_str()
            .split('.')
            .nth(1)
            .map_or(0, |f| f.len() as u32);
        let before: String = {
            let mut tail: Vec<char> = text[..whole.start()].chars().rev().take(6).collect();
            tail.reverse();
            tail.into_iter().collect()
        };
        let after: String = text[whole.end()..].chars().take(24).collect();
        let symbol = before
            .strip_suffix(' ')
            .unwrap_or(&before)
            .chars()
            .last()
            .and_then(|c| match c {
                '£' => Some("gbp"),
                '$' => Some("usd"),
                '€' => Some("eur"),
                '¥' => Some("jpy"),
                _ => None,
            });
        let mut currency = symbol.map(str::to_string).or_else(|| {
            re!(r"\b([A-Za-z]{3})\s?$")
                .captures(&before)
                .ok()
                .flatten()
                .map(|c| c[1].to_lowercase())
                .filter(|c| CURRENCIES.contains(&format!(" {c} ")))
        });
        let tail = re!(r"^[\s*_)(]{0,4}(%|percent\b|per\s?cent\b)?[\s*_)(]{0,4}([A-Za-z]{1,9})?[\s*_]{0,2}([A-Za-z]{1,9})?")
            .captures(&after)
            .ok()
            .flatten();
        let percent = tail.as_ref().is_some_and(|t| t.get(1).is_some());
        let words: Vec<String> = tail
            .iter()
            .flat_map(|t| [t.get(2), t.get(3)])
            .flatten()
            .map(|w| w.as_str().to_lowercase())
            .collect();
        let (mut scale, mut quantity) = (None, None);
        for (i, w) in words.iter().enumerate() {
            let power = match w.as_str() {
                "thousand" | "thousands" | "k" => Some(3),
                "million" | "millions" | "m" | "mn" => Some(6),
                "billion" | "billions" | "bn" => Some(9),
                _ => None,
            };
            let code = CURRENCIES.contains(&format!(" {w} "));
            if power.is_some()
                && scale.is_none()
                && (i == 0 || CURRENCIES.contains(&format!(" {} ", words[0])))
            {
                scale = power;
            } else if code && currency.is_none() {
                currency = Some(w.clone());
            } else if QUANTITIES.contains(&format!(" {w} ")) && quantity.is_none() {
                quantity = Some(if w.ends_with("wh") {
                    w.clone()
                } else {
                    w.trim_end_matches('s').to_string()
                });
            }
        }
        let truncated = is_match(
            re!(r"^(?:\s?(?:\.{3}|\u2026)|\.\s?(?:\.{3}|\u2026))"),
            &after,
        );
        out.push(Occurrence {
            value,
            decimals,
            currency,
            scale,
            quantity,
            percent,
            truncated,
        });
    }
    out
}

static CUES: LazyLock<Vec<(Regex, &'static [&'static str])>> = LazyLock::new(|| {
    vec![
        (
            regex(
                r"(?i)\b(?:differ\w*|rise[ns]?|raise[ds]?|how much (?:more|less|larger|smaller|higher|lower|greater|bigger)|(?:larger|smaller|higher|lower|greater|bigger|more|less) than|gap|change[ds]?|increase[ds]?|decrease[ds]?|unspent|underspend\w*|overspend\w*|net|minus|exceed\w*|fell|rose|grew|growth|decline\w*)\b",
            ),
            &["diff", "pct_change"],
        ),
        (
            regex(
                r"(?i)\b(?:total|combined|sum|altogether|together|aggregate|overall|plus|add(?:ed)?|in all|both|cumulative)\b",
            ),
            &["sum", "product"],
        ),
        (regex(r"(?i)\b(?:percentage points?)\b"), &["diff"]),
        (
            regex(
                r"(?i)\b(?:higher|lower|larger|smaller|greater|bigger|more|less|weaker|stronger)\b",
            ),
            &["diff", "pct_change"],
        ),
        (
            regex(
                r"(?i)\b(?:percent(?!age points?)\w*|%|share|proportion|fraction|rate|margin|ratio|per\s?cent)\b",
            ),
            &["percent", "pct_change", "ratio", "percent_of"],
        ),
        (
            regex(r"(?i)\b(?:per|each|ratio|divided|quotient)\b"),
            &["ratio", "percent"],
        ),
        (
            regex(r"(?i)\b(?:average|mean|typical)\b"),
            &["mean", "ratio"],
        ),
        (
            regex(r"(?i)\b(?:times|product|multipl\w+|cap|capped|at \w+ (?:rate|per))\b"),
            &["product", "sum", "percent_of"],
        ),
    ]
});

/// The operations the question's wording allows; `None` when it cues none.
fn allowed_operations(question: &str) -> Option<Vec<String>> {
    let compares = is_match(&CUES[0].0, question);
    let explicit = is_match(
        re!(
            r"(?i)\b(?:combined|sum|altogether|together|aggregate|plus|add(?:ed)?|in all|cumulative|in total|total of)\b"
        ),
        question,
    );
    let mut out = BTreeSet::new();
    for (i, (pattern, operations)) in CUES.iter().enumerate() {
        // "how much larger was the total of A than B's": "total" names the row, not a sum
        if is_match(pattern, question) && !(compares && i == 1 && !explicit) {
            out.extend(operations.iter().map(|o| o.to_string()));
        }
    }
    (!out.is_empty()).then(|| out.into_iter().collect())
}

fn equations(claims: &str) -> Vec<Equation> {
    re!(r"(-?\d[\d,]*(?:\.\d+)?)[A-Za-z \t]{0,20}([\u00f7/\u00d7*+\-\u2212\u2013])\s*(-?\d[\d,]*(?:\.\d+)?)[^=\n]{0,40}=\s*[^\d\n-]{0,4}(-?\d[\d,]*(?:\.\d+)?)")
        .captures_iter(claims)
        .filter_map(Result::ok)
        .map(|m| Equation {
            a: m[1].replace(',', ""),
            b: m[3].replace(',', ""),
            t: m[4].replace(',', ""),
            class: match &m[2] {
                "\u{f7}" | "/" => "div",
                "\u{d7}" | "*" => "mul",
                "+" => "add",
                _ => "sub",
            }
            .to_string(),
        })
        .collect()
}

fn text_of(values: &[Decimal]) -> Vec<String> {
    values.iter().map(Decimal::to_string).collect()
}

/// A cited passage: its chunk id, version and the text that may support.
pub type Cited<'a> = (&'a str, &'a str, &'a str);

pub struct Figures {
    /// Figures the answer states that nothing prints and nothing recomputes.
    pub unsupported: Vec<Decimal>,
    pub derived: DeriveResult,
}

/// Check every figure of the answer's claim lines. `None` when the check itself could not run (fail closed).
pub fn check(
    claims: &str,
    question: &str,
    cited: &[Cited],
    authorized: &[String],
) -> Option<Figures> {
    let claims = without_pages(claims);
    let stated = figures(&claims);
    let asked = figures(question);
    let mut printed = vec![];
    for (_, _, text) in cited {
        printed.extend(figures(text));
    }
    let (stray, supported): (Vec<Decimal>, Vec<Decimal>) = stated
        .into_iter()
        .partition(|d| !contains(&printed, d) && !contains(&asked, d));
    if stray.is_empty() {
        return Some(Figures {
            unsupported: stray,
            derived: DeriveResult::default(),
        });
    }
    let usable = |d: &&Decimal| contains(&supported, d);
    let request = DeriveRequest {
        sources: cited
            .iter()
            .map(|(id, version, text)| Source {
                id: id.to_string(),
                version_id: version.to_string(),
                figures: figures(text)
                    .iter()
                    .filter(usable)
                    .map(Decimal::to_string)
                    .collect(),
            })
            .collect(),
        authorized_versions: Some(authorized.to_vec()),
        stray: text_of(&stray),
        supported: text_of(&supported),
        asked: text_of(&asked),
        passage_figures: printed
            .iter()
            .filter(usable)
            .map(Decimal::to_string)
            .collect(),
        established: vec![],
        answer: occurrences(&claims),
        question: occurrences(question),
        allowed: allowed_operations(question),
        equations: equations(&claims),
    };
    let derived = derive(&request).ok()?;
    let unsupported = stray
        .into_iter()
        .filter(|d| {
            !derived
                .verified
                .iter()
                .any(|v| Decimal::parse(&v.value).is_ok_and(|x| x == *d))
        })
        .collect();
    Some(Figures {
        unsupported,
        derived,
    })
}
