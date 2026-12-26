//! Another document words the same statement with a different figure: both are quoted and cited, and the recorded
//! replacement says which is current. Nothing is generated: the added lines are sentences of the passages, matched word
//! for word apart from the figure. Only passages retrieved for this question, inside its boundary, are compared.

use super::publish::screen::{self, Screener};
use super::publish::showable;
use super::publish::text::{self, is_match, re};
use super::respond::{Cite, Outcome, Reply};
use docket_core::audit::CONFLICT;
use docket_core::decimal::Decimal;
use docket_core::query::{Knowledge, Passage, QueryError, VersionRecord};
use std::sync::Arc;

const MIN_WORDS: usize = 4;
const MAX_SENTENCE_CHARS: usize = 300;
const MAX_FOUND: usize = 2;
const GENERAL_NOTE: &str =
    "\nNot established: the sources disagree about a figure given above; it is not confirmed.";

#[derive(Debug, PartialEq)]
pub(crate) enum Token {
    Word(String),
    Figure(Decimal),
}

/// What a number after one of these names: "Room 2" is another room, not another figure.
const NAMING: &str = " room building floor plan tier grade level clause section chapter phase stage zone gate unit site block team group class type option version item number no table figure appendix schedule part step branch depot flat bay route model form band category ";

/// Years, ordinals and identifiers stay words: figures of different years or different rooms are different facts, not a
/// disagreement.
pub(crate) fn tokens(sentence: &str) -> Vec<Token> {
    let plain = text::without_tags(sentence);
    let found = re!(r"\d[\d,]*(?:\.\d+)?|[^\W\d_]+");
    let mut out: Vec<Token> = vec![];
    // the word just before, and where it starts and ends
    let mut before: Option<(&str, usize, usize)> = None;
    for m in found.find_iter(&plain).filter_map(Result::ok) {
        let word = m.as_str();
        let value = word
            .starts_with(|c: char| c.is_ascii_digit())
            .then(|| Decimal::parse(&word.replace(',', "")).ok())
            .flatten();
        let names = || {
            is_match(re!(r"^(?:19|20)\d\d$"), word)
                || is_match(re!(r"^(?:st|nd|rd|th)\b"), &plain[m.end()..])
                || before.is_some_and(|(w, start, end)| {
                    let between = &plain[end..m.start()];
                    let lower = w.to_lowercase();
                    between.is_empty()
                        || (matches!(between.trim(), "" | "-" | "#" | ".")
                            && (NAMING.contains(&format!(" {lower} "))
                                // "Aldgate 2", not a sentence's first word and not a currency code
                                || (!plain[..start].trim().is_empty()
                                    && w.starts_with(char::is_uppercase)
                                    && w.chars().skip(1).any(char::is_lowercase))))
                })
        };
        let was_word = value.is_none();
        match value {
            Some(value) if !names() => out.push(Token::Figure(value)),
            _ => out.push(Token::Word(word.replace(',', "").to_lowercase())),
        }
        before = was_word.then(|| (word, m.start(), m.end()));
    }
    out
}

/// The figures `theirs` puts where `ours` has a figure the answer states, when the two sentences are otherwise the same.
fn differing(ours: &[Token], theirs: &[Token], stated: &[Decimal]) -> Option<Vec<Decimal>> {
    let words = ours.iter().filter(|t| matches!(t, Token::Word(_))).count();
    if words < MIN_WORDS || ours.len() != theirs.len() {
        return None;
    }
    let mut other = vec![];
    for pair in ours.iter().zip(theirs) {
        match pair {
            (a, b) if a == b => {}
            (Token::Figure(a), Token::Figure(b)) if text::contains(stated, a) => {
                other.push(b.clone())
            }
            _ => return None,
        }
    }
    (!other.is_empty()).then_some(other)
}

struct Found {
    /// The cited passage the answer's figure is from, and the one that says otherwise.
    cited: usize,
    other: usize,
    sentence: String,
}

fn find(screener: &Screener, answer: &str, cited: &[String], passages: &[Passage]) -> Vec<Found> {
    let stated = text::figures(&text::without_tags(answer));
    let mut out: Vec<Found> = vec![];
    for (i, ours) in passages.iter().enumerate() {
        if !cited.contains(&ours.chunk_id) {
            continue;
        }
        for sentence in text::segments(&ours.text) {
            let held = tokens(&sentence);
            for (j, theirs) in passages.iter().enumerate() {
                if theirs.version_id == ours.version_id {
                    continue;
                }
                for candidate in text::segments(&theirs.text) {
                    let Some(values) = differing(&held, &tokens(&candidate), &stated) else {
                        continue;
                    };
                    // the answer already gives the other figure from that passage
                    let said = cited.contains(&theirs.chunk_id)
                        && values.iter().all(|v| text::contains(&stated, v));
                    if said
                        || out.len() == MAX_FOUND
                        || out.iter().any(|f| f.sentence == candidate)
                        || candidate.chars().count() > MAX_SENTENCE_CHARS
                        || is_match(&text::CITATION_TAG, &candidate)
                        || !showable(&candidate)
                        // neither side may rest on text that addresses the reader
                        || [(ours, &sentence), (theirs, &candidate)].iter().any(|(p, s)| {
                            let evidence = screener.evidence(p);
                            !evidence.trusted.contains(s.as_str())
                                || evidence.directed.contains(s.as_str())
                        })
                    {
                        continue;
                    }
                    out.push(Found {
                        cited: i,
                        other: j,
                        sentence: candidate,
                    });
                }
            }
        }
    }
    out
}

/// Whether another offered passage words one of the answer's figures otherwise.
pub(crate) fn disputed(
    screener: &Screener,
    answer: &str,
    cited: &[String],
    passages: &[Passage],
) -> bool {
    !find(screener, answer, cited, passages).is_empty()
}

fn replaces(records: &[VersionRecord], newer: &str, older: &str) -> bool {
    records
        .iter()
        .any(|r| r.version_id == newer && r.replaces.iter().any(|v| v == older))
}

fn cite(passage: &Passage) -> Cite {
    Cite {
        label: passage.citation_label.clone(),
        source_display_name: passage.source_name.clone(),
        chunk_id: passage.chunk_id.clone(),
        text: passage.text.clone(),
        source_id: passage.source_id.clone(),
        version_id: passage.version_id.clone(),
        document_id: passage.document_id.clone(),
    }
}

/// `passages` are the ones the answer was written from.
pub async fn review(
    knowledge: &dyn Knowledge,
    mut reply: Reply,
    passages: &[Passage],
) -> Result<Reply, QueryError> {
    if reply.abstained || reply.outcome == Outcome::ClarificationRequired {
        return Ok(reply);
    }
    let cited: Vec<String> = reply.citations.iter().map(|c| c.chunk_id.clone()).collect();
    let screener = Arc::new(Screener::default());
    let (answer, held) = (reply.answer.clone(), passages.to_vec());
    let found = screen::off_thread(&screener, move |s| find(s, &answer, &cited, &held)).await?;
    if found.is_empty() {
        return Ok(reply);
    }
    let mut versions: Vec<String> = found
        .iter()
        .flat_map(|f| [f.cited, f.other])
        .map(|i| passages[i].version_id.clone())
        .collect();
    versions.sort();
    versions.dedup();
    let records = knowledge.version_records(&versions).await?;
    for one in found {
        let (ours, theirs) = (&passages[one.cited], &passages[one.other]);
        let quoted = format!("\"{}\" {}", one.sentence, theirs.citation_label);
        if replaces(&records, &theirs.version_id, &ours.version_id) {
            // the current document goes first
            reply.answer = format!(
                "A newer document, which replaces {}, states: {quoted}\nThe answer below is from the replaced one.\n\n{}",
                ours.source_name, reply.answer
            );
        } else if replaces(&records, &ours.version_id, &theirs.version_id) {
            reply.answer = format!(
                "{}\nAn older document that {} replaces states otherwise: {quoted}",
                reply.answer, ours.source_name
            );
        } else {
            reply.answer = format!(
                "{}\nAnother document states otherwise, and which one applies is not recorded: {quoted}",
                reply.answer
            );
        }
        if !reply
            .citations
            .iter()
            .any(|c| c.chunk_id == theirs.chunk_id)
        {
            reply.citations.push(cite(theirs));
        }
    }
    // the quotation above says what this general line only announced
    if reply
        .answer
        .contains("Not established: the sources disagree; ")
    {
        reply.answer = reply.answer.replace(GENERAL_NOTE, "");
    }
    if !reply.violations.contains(&CONFLICT) {
        reply.violations.push(CONFLICT);
    }
    reply.outcome = Outcome::Partial;
    Ok(reply)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_the_figure_may_differ() {
        let stated = [Decimal::parse("5").unwrap()];
        let ours = tokens("The late fee is 5 GBP per day.");
        let same = |other: &str| differing(&ours, &tokens(other), &stated);
        assert!(same("The late fee is 7 GBP per day.").is_some());
        assert!(same("The late fee is 5 GBP per day.").is_none());
        assert!(same("The lost fee is 7 GBP per day.").is_none());
        assert!(same("The late fee is 7 EUR per day.").is_none());
        let year = tokens("The late fee in 2024 is 5 GBP.");
        assert!(differing(&year, &tokens("The late fee in 2025 is 7 GBP."), &stated).is_none());
        // a figure the answer does not state (a clause number) may not be what differs
        let clause = tokens("Under clause 3 the fee is 5.");
        assert!(differing(&clause, &tokens("Under clause 4 the fee is 5."), &stated).is_none());
        // A09: a number that names the subject is not a figure the two disagree on
        let stated = [Decimal::parse("1").unwrap(), Decimal::parse("10").unwrap()];
        let room = tokens("Room 1 holds 10 people.");
        assert!(differing(&room, &tokens("Room 2 holds 12 people."), &stated).is_none());
        assert!(differing(&room, &tokens("Room 1 holds 12 people."), &stated).is_some());
    }
}
