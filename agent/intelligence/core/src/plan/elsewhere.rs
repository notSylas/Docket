//! Whether a question the tables cannot account for is one the text of another document can: decided from what the table
//! leaves unexplained and what retrieval actually found, never from a heading match alone.

use std::collections::BTreeSet;

use crate::query::{Passage, Table};

use super::candidates::account;
use super::text::{same, words};

/// What a passage outside the tables has to state before the question is taken to be about the text.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TextNeed {
    /// Words of the question no table accounts for.
    unaccounted: Vec<String>,
    /// Words a column heading matched; a passage that only mentions the rest is not about the same figure.
    measures: Vec<String>,
    numeric: bool,
    /// Versions whose own table is engaged: their text never stands in for that table.
    engaged: BTreeSet<String>,
}

const TABULAR: [&str; 5] = [".csv", ".tsv", ".xlsx", ".xlsm", ".xls"];

/// `None` when the question is about a table (it names a row, a period of one, the column that names rows, or the file) or
/// leaves nothing unexplained: the table's own answer, clarification or refusal then stands.
pub fn text_need(question: &str, tables: &[Table]) -> Option<TextNeed> {
    let asked = words(question);
    let mut claimed = BTreeSet::new();
    let mut measures = BTreeSet::new();
    let mut engaged = BTreeSet::new();
    let mut numeric = false;
    // a table with unnamed columns explains nothing; whether a question is about one is settled by `decide`
    for table in tables
        .iter()
        .filter(|t| !t.file.as_ref().is_some_and(|f| f.headerless))
    {
        let found = account(&asked, table);
        if found.about_table {
            return None;
        }
        numeric |= found.numeric;
        if !found.measures.is_empty() {
            engaged.insert(table.info.version_id.clone());
        }
        measures.extend(found.measures);
        claimed.extend(found.claimed);
    }
    let unaccounted: Vec<String> = (0..asked.len())
        .filter(|i| !claimed.contains(i))
        .filter(|&i| !super::intent::filler(&asked[i]))
        .map(|i| asked[i].clone())
        .collect();
    (!unaccounted.is_empty() && unaccounted.len() + measures.len() >= 2).then(|| TextNeed {
        unaccounted,
        measures: measures.into_iter().map(|i| asked[i].clone()).collect(),
        numeric,
        engaged,
    })
}

/// Whether a rewording of a follow-up is a faithful one: it holds every word of substance the person typed, and every
/// such word it adds was said earlier in the conversation. So it can neither drop a condition nor bring in another
/// measure, period or name.
pub fn faithful(question: &str, reworded: &str, earlier: &str) -> bool {
    let substance = |text: &str| -> Vec<String> {
        words(text)
            .into_iter()
            .filter(|w| !super::intent::filler(w))
            .filter(|w| {
                !matches!(
                    w.as_str(),
                    "about" | "also" | "then" | "now" | "so" | "but" | "too"
                )
            })
            .collect()
    };
    let (typed, new, before) = (substance(question), substance(reworded), substance(earlier));
    let holds = |held: &[String], w: &String| held.iter().any(|h| same(h, w));
    typed.iter().all(|w| holds(&new, w))
        && new.iter().all(|w| holds(&typed, w) || holds(&before, w))
}

impl TextNeed {
    /// For a question the tables could only ask back about: one passage of text states every word they left unexplained,
    /// two or more of them. The measure need not be repeated there ("gym membership cost" against "Gym membership is 30
    /// a month").
    pub fn subject_met_by(&self, passages: &[Passage]) -> Option<Vec<Passage>> {
        if self.unaccounted.len() < 2 {
            return None;
        }
        let text: Vec<&Passage> = passages.iter().filter(|p| self.is_text(p)).collect();
        let states = |p: &&Passage| {
            let held = words(&format!("{} {}", p.source_name, p.text));
            (!self.numeric || p.text.bytes().any(|b| b.is_ascii_digit()))
                && self
                    .unaccounted
                    .iter()
                    .all(|w| held.iter().any(|h| same(h, w)))
        };
        text.iter()
            .any(states)
            .then(|| text.into_iter().cloned().collect())
    }

    /// Not a table file, and not a document whose own table the question is about.
    fn is_text(&self, passage: &Passage) -> bool {
        let name = passage.source_name.to_lowercase();
        !TABULAR.iter().any(|s| name.ends_with(s)) && !self.engaged.contains(&passage.version_id)
    }

    /// The retrieved passages of text documents, when together they state every word the tables left unexplained, each
    /// contributing one also naming the measure. `None` when the text does not hold what was asked.
    pub fn met_by(&self, passages: &[Passage]) -> Option<Vec<Passage>> {
        let text: Vec<&Passage> = passages.iter().filter(|p| self.is_text(p)).collect();
        let mut stated = BTreeSet::new();
        for passage in &text {
            let held = words(&format!("{} {}", passage.source_name, passage.text));
            let holds = |w: &String| held.iter().any(|h| same(h, w));
            let figure = !self.numeric || passage.text.bytes().any(|b| b.is_ascii_digit());
            if figure && self.measures.iter().all(holds) {
                stated.extend((0..self.unaccounted.len()).filter(|&i| holds(&self.unaccounted[i])));
            }
        }
        (stated.len() == self.unaccounted.len()).then(|| text.into_iter().cloned().collect())
    }
}
