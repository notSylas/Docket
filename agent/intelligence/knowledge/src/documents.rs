//! Which few documents a question is most likely about, read from each document's file name and opening passages:
//! its kind (file name and title), names and parties, dates, numbers and what it says it replaces. No model is used.
//! The answer only ever adds passages to an ordinary search, so a wrong choice hides nothing.

use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::sync::{Arc, Mutex, OnceLock};

use docket_core::plan::singular;
use docket_core::query::DocumentName;
use rusqlite::Connection;

use crate::storage::{storage, Result};

/// The documents one question may be narrowed to.
pub(crate) const MAX_DOCUMENTS: usize = 6;
const OPENING_PASSAGES: i64 = 6;
const OPENING_CHARS: usize = 4000;
/// Cards kept in memory.
const REMEMBERED: usize = 20_000;
/// A document this close to the best one is as likely.
const NEARLY: f64 = 0.8;

const NAME: f64 = 3.0;
const STATED: f64 = 2.0;
const OTHER: f64 = 1.0;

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

const COMMON: &str = "a about all an and any are as at be been before both but by can compare did do does each for \
from get give had has have how if in into is it its many may me much must my need no not of on one or other our out \
over pay per shall should so tell than that the their them then there these they this those time to two under until \
up us was we were what when where which while who whom whose why will with within would you your according between \
differ difference file document";

/// What one document says about itself.
#[derive(Debug, Default)]
pub(crate) struct Card {
    /// Each word, date or number with how much it identifies the document.
    terms: HashMap<String, f64>,
    /// Words of the file name and the first line.
    title: BTreeSet<String>,
    /// Words of a sentence saying what this document replaces.
    replaces: BTreeSet<String>,
}

fn common() -> &'static BTreeSet<&'static str> {
    static WORDS: OnceLock<BTreeSet<&'static str>> = OnceLock::new();
    WORDS.get_or_init(|| COMMON.split_whitespace().collect())
}

/// Words as written, with digit groups joined ("84,000" is one number).
fn words(text: &str) -> Vec<String> {
    let mut found = vec![];
    let mut word = String::new();
    let mut chars = text.chars().peekable();
    while let Some(c) = chars.next() {
        if c.is_alphanumeric() {
            word.push(c);
        } else if c == ','
            && word.chars().last().is_some_and(|l| l.is_ascii_digit())
            && chars.peek().is_some_and(char::is_ascii_digit)
        {
            continue;
        } else if !word.is_empty() {
            found.push(std::mem::take(&mut word));
        }
    }
    if !word.is_empty() {
        found.push(word);
    }
    found
}

fn term(word: &str) -> Option<String> {
    let lower = word.to_lowercase();
    if lower.chars().count() < 2 || common().contains(lower.as_str()) {
        return None;
    }
    Some(singular(&lower).to_string())
}

/// Dates written with a month's name or as `2024-08-19`, as one term for the day and one for the month.
fn dates(words: &[String]) -> Vec<String> {
    let number = |i: usize| {
        words.get(i).and_then(|w| {
            w.trim_end_matches(|c: char| c.is_alphabetic())
                .parse::<u32>()
                .ok()
        })
    };
    let year = |i: usize| number(i).filter(|y| (1900..2200).contains(y));
    let day = |i: usize| number(i).filter(|d| (1..=31).contains(d));
    let mut found = vec![];
    for (i, word) in words.iter().enumerate() {
        let lower = word.to_lowercase();
        if let Some(month) = MONTHS.iter().position(|m| *m == lower) {
            let month = month + 1;
            // "19 August 2024", "August 19, 2024", "August 2024"
            let (d, y) = match (year(i + 1), year(i + 2)) {
                (Some(y), _) => (i.checked_sub(1).and_then(day), Some(y)),
                (None, Some(y)) => (day(i + 1), Some(y)),
                _ => (None, None),
            };
            if let Some(y) = y {
                found.push(format!("m:{y}-{month:02}"));
                if let Some(d) = d {
                    found.push(format!("d:{y}-{month:02}-{d:02}"));
                }
            }
        } else if let (Some(y), Some(m), Some(d)) = (year(i), number(i + 1), day(i + 2)) {
            if (1..=12).contains(&m) {
                found.push(format!("m:{y}-{m:02}"));
                found.push(format!("d:{y}-{m:02}-{d:02}"));
            }
        }
    }
    found
}

fn card(name: &str, opening: &str) -> Card {
    let mut card = Card::default();
    let stem = name.rsplit_once('.').map_or(name, |p| p.0);
    let first_line = opening.lines().find(|l| !l.trim().is_empty()).unwrap_or("");
    let title: String = first_line.chars().take(120).collect();
    let add = |terms: &mut HashMap<String, f64>, value: String, weight: f64| {
        let held = terms.entry(value).or_insert(weight);
        *held = held.max(weight);
    };
    for text in [stem, title.as_str()] {
        for value in words(text).iter().filter_map(|w| term(w)) {
            card.title.insert(value.clone());
            add(&mut card.terms, value, NAME);
        }
    }
    let body = words(opening);
    for word in &body {
        let stated = word
            .chars()
            .next()
            .is_some_and(|c| c.is_uppercase() || c.is_ascii_digit());
        if let Some(value) = term(word) {
            add(&mut card.terms, value, if stated { STATED } else { OTHER });
        }
    }
    for date in dates(&body) {
        add(&mut card.terms, date, STATED);
    }
    for sentence in opening.split(['.', '\n']) {
        let lower = sentence.to_lowercase();
        if let Some(at) = ["replaces ", "supersedes "]
            .iter()
            .find_map(|cue| lower.find(cue))
        {
            card.replaces
                .extend(words(&lower[at..]).iter().skip(1).filter_map(|w| term(w)));
        }
    }
    card
}

type Cards = Mutex<HashMap<String, Arc<Card>>>;

/// Each version's card. A version's content never changes, so a card is read once.
fn cards(connection: &Connection, files: &[DocumentName]) -> Result<Vec<Arc<Card>>> {
    static CARDS: OnceLock<Cards> = OnceLock::new();
    let held = CARDS.get_or_init(Default::default);
    let key = |f: &DocumentName| format!("{}\n{}", f.version_id, f.name);
    let missing: Vec<&DocumentName> = {
        let held = held.lock().map_err(storage)?;
        files
            .iter()
            .filter(|f| !held.contains_key(&key(f)))
            .collect()
    };
    let mut openings: HashMap<String, String> = HashMap::new();
    if !missing.is_empty() {
        let wanted: Vec<&str> = missing.iter().map(|f| f.version_id.as_str()).collect();
        let wanted = serde_json::to_string(&wanted).map_err(storage)?;
        let mut statement = connection
            .prepare(
                "SELECT evidence_version_id, text FROM chunks WHERE evidence_version_id IN \
                 (SELECT value FROM json_each(?1)) AND ordinal < ?2 ORDER BY evidence_version_id, ordinal",
            )
            .map_err(storage)?;
        let rows = statement
            .query_map((wanted, OPENING_PASSAGES), |r| {
                Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?))
            })
            .map_err(storage)?;
        for row in rows {
            let (version, text) = row.map_err(storage)?;
            let opening = openings.entry(version).or_default();
            if opening.len() < OPENING_CHARS {
                opening.push_str(&text);
                opening.push('\n');
            }
        }
    }
    let new: HashMap<String, Arc<Card>> = missing
        .iter()
        .map(|f| {
            let opening = openings.get(&f.version_id).map_or("", String::as_str);
            (key(f), Arc::new(card(&f.name, opening)))
        })
        .collect();
    let mut held = held.lock().map_err(storage)?;
    if held.len() + new.len() > REMEMBERED {
        held.clear();
    }
    let out = files
        .iter()
        .map(|f| {
            let key = key(f);
            held.get(&key)
                .or_else(|| new.get(&key))
                .cloned()
                .unwrap_or_default()
        })
        .collect();
    held.extend(new);
    Ok(out)
}

/// The question's words, numbers and dates.
fn asked(question: &str) -> BTreeSet<String> {
    let written = words(question);
    written
        .iter()
        .filter_map(|w| term(w))
        .chain(dates(&written))
        .collect()
}

/// The documents most likely meant, best first, each as the versions holding that content. Empty when nothing in the
/// question tells one document from the rest.
pub(crate) fn likely(
    connection: &Connection,
    files: &[DocumentName],
    question: &str,
) -> Result<Vec<Vec<String>>> {
    // copies of one content are one document
    let mut copies: BTreeMap<&str, Vec<&DocumentName>> = BTreeMap::new();
    for file in files {
        copies.entry(&file.content_hash).or_default().push(file);
    }
    let documents: Vec<Vec<&DocumentName>> = copies.into_values().collect();
    let first: Vec<DocumentName> = documents.iter().map(|d| d[0].clone()).collect();
    let cards = cards(connection, &first)?;
    Ok(choose(&cards, &asked(question))
        .into_iter()
        .map(|i| documents[i].iter().map(|f| f.version_id.clone()).collect())
        .collect())
}

fn choose(cards: &[Arc<Card>], question: &BTreeSet<String>) -> Vec<usize> {
    // a library this small is searched whole anyway
    if cards.len() < 2 {
        return vec![];
    }
    let rare = (cards.len() / 50).max(3);
    let weighed: Vec<(&String, f64, bool)> = question
        .iter()
        .filter_map(|t| {
            let holding = cards.iter().filter(|c| c.terms.contains_key(t)).count();
            (holding > 0).then(|| {
                let idf = ((cards.len() as f64 + 1.0) / (holding as f64 + 0.5)).ln();
                (t, idf, holding <= rare)
            })
        })
        .collect();
    // words only a few documents hold: a document holding none of them is not singled out by the question
    let mut anchors: Vec<(&String, f64)> =
        weighed.iter().filter(|w| w.2).map(|w| (w.0, w.1)).collect();
    anchors.sort_by(|a, b| b.1.total_cmp(&a.1));
    let mut scored: Vec<(f64, usize)> = cards
        .iter()
        .enumerate()
        .filter(|(_, c)| anchors.iter().any(|a| c.terms.contains_key(a.0)))
        .map(|(i, c)| {
            let score = weighed
                .iter()
                .filter_map(|(t, idf, _)| c.terms.get(*t).map(|w| w * idf))
                .sum();
            (score, i)
        })
        .collect();
    scored.sort_by(|a, b| b.0.total_cmp(&a.0).then(a.1.cmp(&b.1)));
    let Some(&(best, _)) = scored.first() else {
        return vec![];
    };
    let mut chosen: Vec<usize> = scored
        .iter()
        .take_while(|s| s.0 >= best * NEARLY)
        .map(|s| s.1)
        .collect();
    // more equally likely documents than are searched: none of them is picked for being listed first
    if chosen.len() > MAX_DOCUMENTS {
        chosen.clear();
    }
    // every other thing the question names gets its best document, so that a comparison keeps each side
    for (anchor, _) in &anchors {
        if chosen.len() >= MAX_DOCUMENTS {
            break;
        }
        if chosen.iter().any(|i| cards[*i].terms.contains_key(*anchor)) {
            continue;
        }
        if let Some(found) = scored
            .iter()
            .find(|s| cards[s.1].terms.contains_key(*anchor))
        {
            chosen.push(found.1);
        }
    }
    // a document saying it replaces a chosen one goes with it
    for i in chosen.clone() {
        for (j, other) in cards.iter().enumerate() {
            if chosen.len() < MAX_DOCUMENTS
                && !chosen.contains(&j)
                && other.replaces.intersection(&cards[i].title).count() >= 2
            {
                chosen.push(j);
            }
        }
    }
    chosen
}

#[cfg(test)]
mod tests {
    use super::*;

    fn library(files: &[(&str, &str)]) -> Vec<Arc<Card>> {
        files
            .iter()
            .map(|(name, opening)| Arc::new(card(name, opening)))
            .collect()
    }

    #[test]
    fn each_thing_a_comparison_names_gets_its_document_among_look_alikes() {
        let mut files = vec![
            (
                "lease_marlow.docx",
                "Lease of 14 Marlow Street. The annual rent is GBP 84,000.",
            ),
            (
                "lease_tanner.docx",
                "Lease of Unit 6 Tanner Yard, dated 19 August 2024.",
            ),
        ];
        let filler: Vec<String> = (0..40).map(|n| format!("lease_{n}.docx")).collect();
        files.extend(
            filler
                .iter()
                .map(|n| (n.as_str(), "Commercial lease. The annual rent is payable.")),
        );
        let cards = library(&files);
        let chosen = choose(
            &cards,
            &asked("Compare the rent for Marlow Street and Tanner Yard"),
        );
        assert!(chosen.contains(&0) && chosen.contains(&1), "{chosen:?}");
        assert!(choose(&cards, &asked("What is the lease dated August 2024?")).contains(&1));
        assert!(choose(&cards, &asked("What is the rent of 84000?")).contains(&0));
        // nothing tells one lease from another
        assert!(choose(&cards, &asked("When does the lease rent fall due?")).is_empty());
    }

    #[test]
    fn a_replacement_goes_with_the_document_it_replaces() {
        let cards = library(&[
            ("fee_schedule_orchid.txt", "Orchid fee schedule"),
            (
                "notice.txt",
                "Notice. This replaces the Orchid fee schedule.",
            ),
            ("other.txt", "Minutes of a meeting"),
        ]);
        let chosen = choose(&cards, &asked("orchid fees"));
        assert!(chosen.contains(&0) && chosen.contains(&1));
    }
}
