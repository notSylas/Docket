//! What is said for an answer, as opposed to what is shown: the finding first, in the words a person would use.
//! Nothing is generated or computed. Every figure spoken must already be in the answer and sit among the same words; a
//! warned, incomplete or qualified answer is never shortened; a refusal says what the user can do.
use std::collections::{HashMap, HashSet};

use super::clean::{distinct_phrases, source_phrase};
use super::number::ONES;
use super::text::{all, found, group, re, rep, split, Regex};

const BULLET: &str = r"^\s*(?:[-*•]|\d{1,2}[.)])\s+(.+?)\s*$";
const SHORT_LONG: usize = 70;
const MORE: &str = "There's more detail on your screen.";
const FULL_LIST: &str = "The full list is on your screen.";

fn numbers(text: &str) -> anyhow::Result<HashSet<String>> {
    Ok(all(re!(r"\d[\d,]*(?:\.\d+)?"), text)?.iter().map(|n| n.replace(',', "").trim_end_matches('.').to_string()).collect())
}

fn sentences(text: &str) -> anyhow::Result<Vec<String>> {
    let flat = rep(re!(r"\s+"), text, " ")?;
    Ok(split(re!(r#"(?<=[.!?])\s+(?=[A-Z0-9"'(])"#), flat.trim())?.into_iter().map(str::trim).filter(|s| !s.is_empty()).map(String::from).collect())
}

fn listing(lines: &[&str]) -> anyhow::Result<Vec<String>> {
    let mut items = vec![];
    for l in lines {
        if let Some(c) = re!(BULLET).captures(l)? {
            items.push(group(&c, 1).to_string());
        }
    }
    Ok(items)
}

fn decline(text: &str) -> anyhow::Result<Option<Vec<String>>> {
    if found(re!(r"(?i)^\s*I don'?t know based on the available evidence\.?\s*$"), text)? {
        return Ok(Some(vec!["I couldn't find that in your documents.".into()]));
    }
    if found(re!(r"(?i)could not be completed|could not be turned into|did not match the question or the table|operation proposed"), text)? {
        let source = match re!(r"(?i)\bin ([\w.\- ]+\.(?:xlsx|xls|csv|pdf|docx))").captures(text)? {
            Some(c) => format!(" from {}", source_phrase(group(&c, 1))?),
            None => String::new(),
        };
        return Ok(Some(vec![format!("I couldn't work that out reliably{source}, so I won't give a figure."),
                            "Try naming the exact items or periods you mean.".into()]));
    }
    Ok(None)
}

fn inventory(text: &str) -> anyhow::Result<Option<Vec<String>>> {
    let head = re!(r"(?i)^\s*(?:there (?:is|are)|you have)\s+(\d+|no)\s+(?:indexed\s+)?documents?\b[^\n]*\n?");
    let Some(c) = head.captures(text)? else { return Ok(None) };
    let rest = &text[c.get(0).map_or(0, |m| m.end())..];
    let names = listing(&rest.split('\n').collect::<Vec<_>>())?;
    if group(&c, 1).to_lowercase() == "no" || names.is_empty() {
        return Ok(None);
    }
    let phrases = distinct_phrases(&names)?;
    let n = phrases.len();
    if n <= 6 {
        let count = if n <= 12 { ONES[n].to_string() } else { n.to_string() };
        let body = match phrases.split_last() {
            Some((last, rest)) if n > 2 => format!("{}, and {last}", rest.join(", ")),
            _ => phrases.join(" and "),
        };
        return Ok(Some(vec![format!("You have {count} document{}: {body}.", if n != 1 { "s" } else { "" })]));
    }
    Ok(Some(vec![format!("You have {n} documents. The first few are {}.", phrases[..3].join(", ")), FULL_LIST.into()]))
}

fn bullets(text: &str) -> anyhow::Result<Option<Vec<String>>> {
    let lines: Vec<&str> = text.split('\n').collect();
    let items = listing(&lines)?;
    if items.len() < 2 {
        return Ok(None);
    }
    let mut intro = vec![];
    for l in &lines {
        if !l.trim().is_empty() && !found(re!(BULLET), l)? {
            intro.push(l.trim().to_string());
        }
    }
    // Computation output ("- Revenue where Month is March: 10450") is rendered by the difference composer in the runtime.
    for i in &items {
        if found(re!(r"\bwhere\b.*:\s*-?[\d,]+"), i)? || found(re!(r"^(?:Difference|Total|Sum|Average)\b"), i)? {
            return Ok(None);
        }
    }
    // A second passage beside the list is usually its qualification. Reading one of them would drop the other.
    if intro.len() > 1 {
        return Ok(None);
    }
    if items.len() > 6 {
        let lead = intro.first().cloned().unwrap_or_else(|| "There are several items.".into());
        if sentences(&lead)?.len() > 1 {
            return Ok(None);
        }
        let first = lead;
        return Ok(Some(vec![first, FULL_LIST.into()]));
    }
    if items.iter().any(|i| i.split_whitespace().count() > 14) {
        return Ok(None);
    }
    let mut out: Vec<String> = intro.into_iter().take(1).collect();
    for (item, ordinal) in items.iter().zip(["First", "Second", "Third", "Fourth", "Fifth", "Sixth"]) {
        let bare = item.trim_end_matches('.');
        let said = if found(re!(r"^[A-Z0-9]{2,}"), item)? {
            bare.to_string()
        } else {
            let mut chars = bare.trim().chars();
            let first = chars.next().ok_or_else(|| anyhow::anyhow!("an empty list item"))?;
            first.to_lowercase().chain(chars).collect()
        };
        out.push(format!("{ordinal}, {said}."));
    }
    Ok(Some(out))
}

fn long_prose(text: &str) -> anyhow::Result<Option<Vec<String>>> {
    if text.trim().contains('\n') || text.split_whitespace().count() <= SHORT_LONG {
        return Ok(None);
    }
    let all_sentences = sentences(text)?;
    if all_sentences.len() < 4 {
        return Ok(None);
    }
    let (head, tail) = all_sentences.split_at(2);
    let qualifier = re!(concat!(r"(?i)\b(?:unless|except|however|but|only if|provided|subject to|although|though|not|never|no longer|exception|",
                               r"may|might|approximately|about|estimated|at least|at most|up to)\b"));
    for s in tail {
        if found(qualifier, s)? {
            return Ok(None); // something that could change the meaning is further down: read it all
        }
    }
    if !numbers(&tail.join(" "))?.is_subset(&numbers(&head.join(" "))?) {
        return Ok(None); // figures further down are part of the answer
    }
    let mut out = head.to_vec();
    out.push(MORE.into());
    Ok(Some(out))
}

pub fn compose(answer: &str, abstained: bool, warned: bool) -> anyhow::Result<Option<Vec<String>>> {
    if warned {
        return Ok(None);
    }
    let text = rep(re!(r"\s*\[[^\]\n]*#chk_[0-9a-f]+\]"), answer, "")?.trim().to_string();
    if text.is_empty() {
        return Ok(None);
    }
    // A calculation shows its working on screen; aloud, only the result is said.
    if let Some(c) = re!(r"^[\d\s().+*/,-]+=\s*(.+?)$").captures(&text)? {
        return Ok(Some(vec![format!("That comes to {}.", group(&c, 1).trim_end_matches('.'))]));
    }
    if abstained {
        return decline(&text);
    }
    let out = match inventory(&text)? {
        Some(o) => Some(o),
        None => match bullets(&text)? { Some(o) => Some(o), None => long_prose(&text)? },
    };
    let Some(out) = out else { return Ok(None) };
    let checked = out.iter().filter(|x| *x != MORE && *x != FULL_LIST).cloned().collect::<Vec<_>>().join(" ");
    if !numbers(&out.join(" "))?.is_subset(&numbers(&text)?) {
        return Ok(None); // never a figure the engine did not give
    }
    if !faithful(&checked, &text)? {
        return Ok(None); // nor a figure bound to other words, a flipped direction or a lost negation
    }
    Ok(Some(out))
}

fn direction(w: &str) -> Option<i8> {
    Some(match w {
        "higher" | "more" | "greater" | "larger" | "up" | "increase" | "increased" | "rose" | "grew" => 1,
        "lower" | "less" | "fewer" | "smaller" | "down" | "decrease" | "decreased" | "fell" | "dropped" => -1,
        "before" | "earlier" => -2,
        "after" | "later" => 2,
        _ => return None,
    })
}

const FILLER: [&str; 25] = ["the", "a", "an", "of", "in", "on", "at", "to", "for", "and", "or", "is", "are", "was", "were", "be", "by",
    "with", "from", "that", "this", "it", "its", "as", "than"];

/// For each figure, the content words within `width` words on either side, in its own sentence.
fn near(text: &str, width: usize) -> anyhow::Result<HashMap<String, HashSet<String>>> {
    let mut out: HashMap<String, HashSet<String>> = HashMap::new();
    let is_figure = |w: &str| w.starts_with(|c: char| c.is_numeric());
    for sentence in sentences(text)? {
        let lower = sentence.to_lowercase();
        let words = all(re!(r"[A-Za-z]+|\d[\d,]*(?:\.\d+)?"), &lower)?;
        for (i, w) in words.iter().enumerate() {
            if is_figure(w) {
                let around = &words[i.saturating_sub(width)..words.len().min(i + width + 1)];
                let content = around.iter().filter(|x| !is_figure(x) && !FILLER.contains(x) && !["then", "there", "their"].contains(x));
                out.entry(w.replace(',', "").trim_end_matches('.').to_string()).or_default().extend(content.map(|x| x.to_string()));
            }
        }
    }
    Ok(out)
}

/// A shorter wording may not change what a figure refers to, which way a comparison runs or whether something is negated.
pub fn faithful(spoken: &str, original: &str) -> anyhow::Result<bool> {
    let (sl, ol) = (spoken.to_lowercase(), original.to_lowercase());
    let (spoken_words, original_words) = (all(re!(r"[a-z']+"), &sl)?, all(re!(r"[a-z']+"), &ol)?);
    let original_directions: HashSet<i8> = original_words.iter().filter_map(|w| direction(w)).collect();
    if spoken_words.iter().filter_map(|w| direction(w)).any(|d| !original_directions.contains(&d)) {
        return Ok(false);
    }
    let negation = re!(r"(?i)\b(?:not|no|never|none|neither|nor|cannot|can't|won't|isn't|aren't|wasn't|weren't|doesn't|don't|without|unless|except)\b");
    // Neither added nor lost: a shortening that drops "except" says something else.
    if all(negation, spoken)?.len() != all(negation, original)?.len() {
        return Ok(false);
    }
    let original_near = near(original, 4)?;
    let known: HashSet<&str> = original_words.iter().copied().collect();
    for (figure, around) in near(spoken, 3)? {
        if let Some(before) = original_near.get(&figure) {
            if around.iter().any(|w| known.contains(w.as_str()) && !before.contains(w)) {
                return Ok(false); // the figure now sits among other words than it did in the answer
            }
        }
    }
    // entities in front of a comparison keep their order: "A ... higher than B" may not become "B ... higher than A"
    let comparison = r"\W+(?:\w+\W+){0,6}?(?:higher|lower|more|less|greater|smaller) than\W+";
    for c in re!(format!(r"([A-Z][\w']*){comparison}([A-Z][\w']*)", comparison = r"\W+(?:\w+\W+){0,6}?(?:higher|lower|more|less|greater|smaller) than\W+")).captures_iter(spoken) {
        let c = c?;
        let (a, b) = (fancy_regex::escape(group(&c, 1)), fancy_regex::escape(group(&c, 2)));
        if found(&Regex::new(&format!("{b}{comparison}{a}"))?, original)? {
            return Ok(false);
        }
    }
    Ok(true)
}
