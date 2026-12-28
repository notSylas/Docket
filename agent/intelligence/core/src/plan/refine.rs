//! The words that narrow or reshape a selection: rows excluded ("except North"), ranking ("top 3", "second highest"),
//! a share of a total, and figures of several columns added together.

use std::collections::BTreeSet;

use super::text::same;
use super::view::{Kind, View};
use super::Rank;

/// Where each excluded value starts: a value introduced by "except", "excluding", "not in" and the like, and any value
/// joined to it by "and" or "or". The introducing words are claimed.
pub fn exclusions(
    asked: &[String],
    claimed: &mut [bool],
    named: &[(usize, usize)],
) -> BTreeSet<usize> {
    let mut found: BTreeSet<usize> = BTreeSet::new();
    let mut ordered = named.to_vec();
    ordered.sort_unstable();
    let mut previous_end = None;
    for &(at, length) in &ordered {
        let mut before = at;
        while before > 0
            && !claimed[before - 1]
            && matches!(
                asked[before - 1].as_str(),
                "the" | "for" | "in" | "from" | "of" | "any" | "than" | "to"
            )
        {
            before -= 1;
        }
        let word = |back: usize| {
            before
                .checked_sub(back)
                .filter(|&i| !claimed[i])
                .map(|i| asked[i].as_str())
        };
        let marker = match (word(2), word(1)) {
            (
                _,
                Some(
                    "except" | "excluding" | "exclude" | "without" | "not" | "besides" | "minus"
                    | "ignoring" | "omitting",
                ),
            ) => Some(1),
            (Some("leaving"), Some("out")) => Some(2),
            (Some("other"), _) if asked.get(before - 1).is_some_and(|w| w == "than") => Some(2),
            (Some("apart"), _) if asked.get(before - 1).is_some_and(|w| w == "from") => Some(2),
            _ => None,
        };
        // "other than" and "apart from": the second word was stepped over above
        let marker = marker.or_else(|| {
            let lead = before.checked_sub(1).filter(|&i| !claimed[i])?;
            let next = asked.get(before)?.as_str();
            matches!(
                (asked[lead].as_str(), next),
                ("other", "than") | ("apart", "from")
            )
            .then_some(1)
        });
        let joined = previous_end.is_some_and(|end: usize| {
            end <= at
                && asked[end..at]
                    .iter()
                    .all(|w| matches!(w.as_str(), "and" | "or" | "the"))
        });
        if let Some(words) = marker {
            claimed[before - words..before].fill(true);
            found.insert(at);
            previous_end = Some(at + length);
        } else if joined {
            found.insert(at);
            previous_end = Some(at + length);
        }
    }
    found
}

fn number(word: &str) -> Option<usize> {
    const WORDS: [&str; 10] = [
        "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    ];
    WORDS
        .iter()
        .position(|w| *w == word)
        .map(|i| i + 1)
        .or_else(|| (word.len() <= 3).then(|| word.parse().ok()).flatten())
        .filter(|&n| n > 0)
}

fn ordinal(word: &str) -> Option<usize> {
    Some(match word {
        "second" | "2nd" => 2,
        "third" | "3rd" => 3,
        "fourth" | "4th" => 4,
        "fifth" | "5th" => 5,
        _ => return None,
    })
}

fn direction(word: &str) -> Option<bool> {
    match word {
        "highest" | "largest" | "greatest" | "biggest" | "best" | "top" | "most" => Some(true),
        "lowest" | "smallest" | "bottom" | "fewest" | "least" => Some(false),
        _ => None,
    }
}

/// "top 3", "3 lowest", "second highest", "rank by". The words are claimed. `None` for a plain "highest".
pub fn ranking(asked: &[String], claimed: &mut [bool]) -> Result<Option<Rank>, &'static str> {
    let mut found: Option<Rank> = None;
    let mut put = |rank: Rank| match found.replace(rank) {
        Some(_) => Err("two rankings at once are not supported"),
        None => Ok(()),
    };
    let free = |claimed: &[bool], i: usize| i < asked.len() && !claimed[i];
    for i in 0..asked.len() {
        if claimed[i] {
            continue;
        }
        let word = asked[i].as_str();
        let next = asked.get(i + 1).map(String::as_str).unwrap_or("");
        if let Some(n) = ordinal(word) {
            let Some(descending) = free(claimed, i + 1).then(|| direction(next)).flatten() else {
                continue;
            };
            claimed[i..i + 2].fill(true);
            put(Rank {
                from: n,
                to: n,
                descending,
            })?;
        } else if matches!(word, "top" | "bottom") {
            let count = free(claimed, i + 1).then(|| number(next)).flatten();
            claimed[i] = true;
            if count.is_some() {
                claimed[i + 1] = true;
            }
            put(Rank {
                from: 1,
                to: count.unwrap_or(1),
                descending: word == "top",
            })?;
        } else if let Some(n) = number(word) {
            // "3 highest"; "3 or more" and years are not this
            let Some(descending) = free(claimed, i + 1).then(|| direction(next)).flatten() else {
                continue;
            };
            claimed[i..i + 2].fill(true);
            put(Rank {
                from: 1,
                to: n,
                descending,
            })?;
        } else if matches!(word, "rank" | "ranked" | "ranking") {
            claimed[i] = true;
            let ascending = asked
                .iter()
                .any(|w| matches!(w.as_str(), "ascending" | "lowest" | "smallest"));
            for (j, w) in asked.iter().enumerate() {
                if matches!(
                    w.as_str(),
                    "ascending" | "descending" | "lowest" | "highest" | "smallest" | "largest"
                ) {
                    claimed[j] = true;
                }
            }
            put(Rank {
                from: 1,
                to: usize::MAX,
                descending: !ascending,
            })?;
        }
    }
    Ok(found)
}

/// The column whose values a ranking orders: the one the question names, else the one that names rows.
pub fn ranked_column(view: &View, asked: &[String]) -> Option<usize> {
    let named: Vec<usize> = (0..view.columns.len())
        .filter(|&c| {
            let column = &view.columns[c];
            matches!(column.kind, Kind::Label | Kind::Period)
                && column.name.iter().any(|w| asked.iter().any(|a| same(a, w)))
        })
        .collect();
    match named[..] {
        [one] => Some(one),
        [] => view.label,
        _ => None,
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Share {
    /// "X as a percentage of Y": one figure of a row over another.
    OfColumn,
    /// "what share of the total was North": some rows over all of them.
    OfTotal,
}

/// The words that ask for a percentage. They are claimed only when a share is asked; "percentage change" is left to the
/// change reading.
pub fn share(asked: &[String], claimed: &mut [bool]) -> Option<Share> {
    let at = (0..asked.len()).find(|&i| {
        !claimed[i]
            && matches!(
                asked[i].as_str(),
                "percent" | "percentage" | "share" | "proportion" | "fraction"
            )
    })?;
    let changing = asked.iter().any(|w| {
        matches!(
            w.as_str(),
            "change"
                | "changed"
                | "increase"
                | "increased"
                | "decrease"
                | "decreased"
                | "grow"
                | "grew"
                | "growth"
                | "rise"
                | "rose"
                | "fall"
                | "fell"
                | "drop"
                | "dropped"
        )
    });
    if changing {
        return None;
    }
    claimed[at] = true;
    let as_a = at >= 2 && asked[at - 1] == "a" && asked[at - 2] == "as";
    if as_a {
        claimed[at - 2..at].fill(true);
    }
    Some(if as_a {
        Share::OfColumn
    } else {
        Share::OfTotal
    })
}

/// Whether the words ask for the figures of the named columns to be added into one. `spans` are where each column is
/// named. A bare "total X and Y" could equally ask for two totals, so it is not enough.
pub fn adds_columns(asked: &[String], spans: &[(usize, usize)]) -> bool {
    let (Some(first), Some(last)) = (
        spans.iter().map(|s| s.0).min(),
        spans.iter().map(|s| s.1).max(),
    ) else {
        return false;
    };
    let between = &asked[first..last];
    let plus = between.iter().any(|w| w == "plus");
    let lead = asked[..first]
        .windows(2)
        .any(|w| matches!(w[0].as_str(), "sum" | "total") && w[1] == "of");
    let combined = asked.iter().any(|w| {
        matches!(
            w.as_str(),
            "combined" | "together" | "altogether" | "across"
        )
    });
    plus || lead || combined
}
