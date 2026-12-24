//! The model may put verified observations into plain sentences. It may not add to them: what it writes is shown only if
//! every figure and month is one of theirs, each figure stays with the series it belongs to, no direction is reversed,
//! and it gives no cause, comparison or judgement. Otherwise the computed list stands alone.

use serde_json::{json, Value};

pub const MAX_TOKENS: u32 = 160;
/// Past this the "short version" is only the list again.
const MAX_CHARS: usize = 360;
const MAX_SENTENCES: usize = 3;

const SYSTEM: &str = "You turn verified observations from a user's file into a spoken summary of at most three short, plain sentences and at most 60 words. Choose the few things that matter most; do not go through the list item by item. Use only what is listed. Keep every number, unit, month and name exactly as written, and keep each number with the thing it describes. Do not explain why anything happened. Do not judge, advise, predict or compare one series with another. Do not use the words profit, because, suggests or indicates. No lists, no headings, no preamble.";

pub fn messages(observations: &str) -> Value {
    json!([{"role": "system", "content": SYSTEM}, {"role": "user", "content": observations}])
}

const MONTHS: [&str; 12] = [
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
];
const UP: [&str; 9] = [
    "rose",
    "risen",
    "rise",
    "increased",
    "increase",
    "grew",
    "grown",
    "up",
    "climbed",
];
const DOWN: [&str; 8] = [
    "fell",
    "fallen",
    "fall",
    "decreased",
    "decrease",
    "dropped",
    "declined",
    "down",
];
const BANNED: [&str; 30] = [
    "because",
    "due",
    "caused",
    "causing",
    "driven",
    "thanks",
    "result",
    "leading",
    "led",
    "reflect",
    "reflects",
    "suggest",
    "suggests",
    "indicate",
    "indicates",
    "likely",
    "probably",
    "should",
    "recommend",
    "profit",
    "profitable",
    "strong",
    "weak",
    "healthy",
    "good",
    "bad",
    "faster",
    "slower",
    "outpaced",
    "concern",
];

fn words(text: &str) -> Vec<String> {
    text.to_lowercase()
        .split(|c: char| !c.is_alphabetic())
        .filter(|w| !w.is_empty())
        .map(String::from)
        .collect()
}

/// Figures as written, thousands separators removed.
fn figures(text: &str) -> Vec<String> {
    let chars: Vec<char> = text.chars().collect();
    let mut out = vec![];
    let mut i = 0;
    while i < chars.len() {
        if chars[i].is_ascii_digit() {
            let mut s = String::new();
            while i < chars.len()
                && (chars[i].is_ascii_digit()
                    || (".,".contains(chars[i])
                        && chars.get(i + 1).is_some_and(char::is_ascii_digit)))
            {
                if chars[i] != ',' {
                    s.push(chars[i]);
                }
                i += 1;
            }
            out.push(s);
        } else {
            i += 1;
        }
    }
    out
}

/// The series an observation is about: the words before "rose from" or "fell from".
fn series(line: &str) -> Option<(String, bool)> {
    let (at, up) = line
        .find(" rose from ")
        .map(|i| (i, true))
        .or_else(|| line.find(" fell from ").map(|i| (i, false)))?;
    let name = words(line[..at].trim_start_matches(['-', ' ']))
        .into_iter()
        .next()?;
    Some((name, up))
}

/// The summary if it says nothing the observations do not.
pub fn accept(summary: &str, observations: &[String]) -> Option<String> {
    let summary = summary.trim().trim_matches('"').trim();
    let all = observations.join("\n");
    // A model that says it cannot answer has not summarised anything; it must not stand above the figures as if it had.
    if !figures(&all).is_empty() && figures(summary).is_empty() {
        return None;
    }
    if summary.is_empty()
        || summary.len() > MAX_CHARS
        || summary
            .split_terminator(['!', '?', ';'])
            .flat_map(|s| s.split(". "))
            .count()
            > MAX_SENTENCES
        || summary.contains('\n')
            && summary
                .lines()
                .any(|l| l.trim_start().starts_with(['-', '*', '#']))
    {
        return None;
    }
    let (said, known) = (words(summary), words(&all));
    // A cause the source itself states ("because of timber prices") may be repeated; none may be added.
    if said.iter().any(|w| {
        BANNED.contains(&w.as_str()) && (w == "profit" || !known.contains(w))
            || (MONTHS.contains(&w.as_str()) && w != "may" && !known.contains(w))
    }) {
        return None;
    }
    let lower = summary.to_lowercase();
    if [
        "more than",
        "less than",
        "higher than",
        "lower than",
        "as much as",
        "compared",
    ]
    .iter()
    .any(|p| lower.contains(p))
    {
        return None;
    }
    let held = figures(&all);
    if figures(summary).iter().any(|f| !held.contains(f)) {
        return None;
    }
    let moves: Vec<(String, bool)> = observations.iter().filter_map(|l| series(l)).collect();
    for sentence in summary
        .split_terminator(['!', '?', ';'])
        .flat_map(|s| s.split(". "))
    {
        let w = words(sentence);
        let named: Vec<&(String, bool)> = moves.iter().filter(|(n, _)| w.contains(n)).collect();
        let mut names: Vec<&String> = named.iter().map(|m| &m.0).collect();
        names.dedup();
        // One series in the sentence: its figures and direction must be that series' own.
        if names.len() == 1 {
            let mine = observations
                .iter()
                .filter(|l| words(l).contains(names[0]))
                .cloned()
                .collect::<Vec<_>>()
                .join(" ");
            if figures(sentence)
                .iter()
                .any(|f| !figures(&mine).contains(f))
            {
                return None;
            }
            let (up, down) = (
                w.iter().any(|x| UP.contains(&x.as_str())),
                w.iter().any(|x| DOWN.contains(&x.as_str())),
            );
            if (up && !down && !named.iter().any(|m| m.1))
                || (down && !up && !named.iter().any(|m| !m.1))
            {
                return None;
            }
        }
    }
    Some(summary.to_string())
}

// ---- the same content in plainer words --------------------------------------------------------------------------------

pub const PLAIN_TOKENS: u32 = 700;

const PLAIN: &str = "Rewrite each numbered line in plain, everyday English. One rewritten line for each, in the same order. Keep every fact: every date, number, name and condition, who must do what, and words such as not, only, if, unless, by, before, after and may. Do not merge lines, add anything or leave anything out. Do not add quotation marks. Do not number the lines.";

pub fn plain_messages(lines: &[String]) -> Value {
    let numbered = lines
        .iter()
        .enumerate()
        .map(|(i, l)| format!("{}. {l}", i + 1))
        .collect::<Vec<_>>()
        .join("\n");
    json!([{"role": "system", "content": PLAIN}, {"role": "user", "content": numbered}])
}

pub fn plain_schema() -> Value {
    json!({"type": "object", "properties": {"lines": {"type": "array", "items": {"type": "string"}}}, "required": ["lines"]})
}

/// What must survive a rewrite, in order: figures, months, weekdays, names, negations, conditions, time bounds, duties and
/// permissions, and the content words both versions share (so that two facts cannot trade places).
fn skeleton(text: &str, shared: &[String]) -> Vec<String> {
    let text = text.replace("n't", " not ").replace("n’t", " not ");
    text.split(|c: char| !c.is_alphanumeric())
        .filter(|w| !w.is_empty())
        .filter_map(|raw| {
            let w = raw.to_lowercase();
            Some(match w.as_str() {
                "not" | "no" | "never" | "without" | "cannot" | "nothing" | "none" => "NOT".into(),
                "if" | "unless" | "provided" => {
                    format!("IF:{}", if w == "unless" { "unless" } else { "if" })
                }
                "except" | "only" | "until" | "after" | "instead" => w,
                "before" | "by" => "BY".into(),
                "must" | "need" | "needs" | "please" | "required" | "should" | "have" => {
                    "MUST".into()
                }
                "may" | "can" | "might" | "could" => "MAY".into(),
                _ if raw.chars().any(|c| c.is_ascii_digit()) => {
                    w.trim_end_matches(|c: char| c.is_alphabetic()).to_string()
                }
                _ if MONTHS.contains(&w.as_str()) || w.ends_with("day") && w.len() > 5 => w,
                _ if shared.contains(&w) => w,
                _ => return None,
            })
        })
        .collect()
}

fn content(text: &str) -> Vec<String> {
    const PLAIN_WORDS: [&str; 22] = [
        "this", "that", "with", "from", "have", "will", "your", "they", "their", "them", "there",
        "then", "than", "into", "also", "please", "need", "must", "before", "because", "would",
        "what",
    ];
    words(text)
        .into_iter()
        .filter(|w| {
            w.len() > 3 && !PLAIN_WORDS.contains(&w.as_str()) && !MONTHS.contains(&w.as_str())
        })
        .collect()
}

/// The rewritten line, if it still says what the line said. A wrong rejection costs nothing: the original is shown.
pub fn accept_line(original: &str, plain: &str) -> Option<String> {
    let plain: String = plain
        .trim()
        .trim_start_matches(['-', ' '])
        .chars()
        .filter(|c| !"\"“”".contains(*c))
        .collect();
    if plain.is_empty() || plain.len() > original.len() * 3 / 2 + 40 {
        return None;
    }
    let (a, b) = (content(original), content(&plain));
    let shared: Vec<String> = a.iter().filter(|w| b.contains(w)).cloned().collect();
    // At least half of what the line was about is still there, and most of the new line's words come from it.
    if shared.len() * 2 < a.len() || b.iter().filter(|w| !a.contains(w)).count() * 2 > b.len() {
        return None;
    }
    let (was, now) = (skeleton(original, &shared), skeleton(&plain, &shared));
    (was == now).then_some(plain)
}

#[cfg(test)]
mod plain_tests {
    use super::*;

    #[test]
    fn a_plainer_line_keeps_the_facts_and_their_associations() {
        let line = "Lee, please approve the set drawings by 22 December and send the deposit by 29 December.";
        assert!(accept_line(line, "Lee, please approve the set drawings by 22 December, and send the deposit by 29 December.").is_some());
        for bad in ["Lee, please send the deposit by 22 December and approve the set drawings by 29 December.",
                    "Lee, please approve the set drawings by 22 December.",
                    "Lee, you do not need to approve the set drawings by 22 December or send the deposit by 29 December.",
                    "Lee, please approve the set drawings after 22 December and send the deposit by 29 December.",
                    "Lee, you may approve the set drawings by 22 December and send the deposit by 29 December.",
                    "Lee, please approve the set drawings by 22 December and send the deposit by 29 December if you can."] {
            assert_eq!(accept_line(line, bad), None, "{bad}");
        }
        assert_eq!(
            accept_line(
                "The budget is 2,900 pounds instead of 2,400 pounds.",
                "The budget is 2,400 pounds instead of 2,900 pounds."
            ),
            None
        );
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn an_abstention_is_not_a_summary_of_figures() {
        let seen = vec!["Revenue rose from 9200 in January to 11200 in April.".to_string()];
        let none = "I don't have enough information in the provided documents to answer that.";
        assert_eq!(accept(none, &seen), None);
        assert!(accept("Revenue rose from 9200 to 11200.", &seen).is_some());
    }

    #[test]
    fn a_summary_may_reword_but_not_add_swap_reverse_or_explain() {
        let seen: Vec<String> = [
            "- Sales rose from 100 in May to 150 in July (+50, 50%).",
            "- Costs fell from 80 in May to 60 in July (-20, -25%).",
            "- Sales less Costs was 20 in May and 90 in July.",
        ]
        .map(String::from)
        .to_vec();
        assert!(accept(
            "Between May and July, sales rose from 100 to 150. Costs fell from 80 to 60.",
            &seen
        )
        .is_some());
        for bad in [
            "Sales rose to 160 in July.",
            "Sales fell from 100 to 150.",
            "Costs rose from 80 in May.",
            "Sales rose from 80 to 60.",
            "Sales rose because costs fell.",
            "Sales rose more than costs.",
            "Sales rose strongly, which is good.",
            "Sales rose to 150 in August.",
            "Profit was 90 in July.",
            "- Sales rose\n- Costs fell",
            "Sales rose. Costs fell. Sales were 150. Costs were 60.",
        ] {
            assert_eq!(accept(bad, &seen), None, "{bad}");
        }
    }
}
