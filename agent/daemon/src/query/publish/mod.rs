//! What may be published from a generated draft. Every step fails closed: a passage that may not be read cannot be cited, a
//! figure nothing supports or that is bound to something else than asked is withheld, and prose the passages do not
//! establish is replaced by the passages themselves. The order is the worker's: citations, the audit
//! (`docket_core::audit`), withholding, then the proof of the prose.

pub mod citations;
pub mod completeness;
pub mod compound;
pub mod conclusion;
pub mod derivation;
pub mod notes;
pub mod originals;
mod paraphrase;
#[cfg(test)]
mod paraphrase_tests;
#[cfg(test)]
mod parity;
pub mod period;
pub mod range_clause;
pub mod reattribution;
pub mod screen;
pub mod subject;
pub mod support;
pub mod table_rows;
pub mod text;
pub mod unverified;
pub mod withhold;

use super::contradiction::{self, Token};
use citations::ABSTENTION;
use docket_core::audit::{self, dates, Audit, Evidence, Proof};
use docket_core::decimal::Decimal;
use docket_core::derive::DeriveResult;
use docket_core::query::{Boundary, Passage, VersionRecord};
use screen::Screener;
use support::{prove_or_quote, Support};
use withhold::{withhold, Withheld, PARTIAL_NOTE, WITHDRAWN_NOTE};

/// The draft after every check, with the passages it rests on and the closed codes of what did not hold.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Published {
    pub answer: String,
    pub abstained: bool,
    /// Chunk ids, in the order the passages were offered.
    pub cited: Vec<String>,
    pub violations: Vec<&'static str>,
    pub warnings: Vec<&'static str>,
    /// The answer is a question back to the person, not a statement about the documents.
    pub clarification: bool,
}

fn abstain(
    answer: String,
    violations: Vec<&'static str>,
    warnings: Vec<&'static str>,
) -> Published {
    Published {
        answer,
        abstained: true,
        cited: vec![],
        violations,
        warnings,
        clarification: false,
    }
}

/// A statement of the draft was left out; the rest is proven. The interface words this code.
pub const OMITTED: &str = "claim_omitted";
const OMITTED_NOTE: &str = "Not established: part of the drafted answer could not be checked against the cited passages and was left out.";
/// Text was kept from the model and from the answer: the person is told, since what they asked about may be in it.
pub const SCREENED_NOTE: &str = "Note: part of a retrieved passage was withheld because it reads like an instruction to the assistant. Open the file to read it.";
const SEVERAL_NOTE: &str =
    "The passages give more than one figure for this; which applies depends on the case:";
const UNANSWERED_NOTE: &str =
    "Not established: the passages found do not answer every part of the question.";

/// "What is the notice period?" answered with several periods: say that there are several before listing them.
fn several_readings(question: &str, answer: &str) -> bool {
    if !text::is_match(
        text::re!(r"(?i)^\s*(?:what(?:['’]s| is) the|how (?:long|much) is the)\b"),
        question,
    ) {
        return false;
    }
    let asked = support::topics(question);
    let mut values: Vec<Vec<Decimal>> = vec![];
    for sentence in text::segments(answer) {
        let sentence = text::without_tags(&sentence);
        let held = text::figures(&sentence);
        if held.len() == 1
            && asked.is_subset(&support::topics(&sentence))
            && !values.contains(&held)
        {
            values.push(held);
        }
    }
    !asked.is_empty() && values.len() >= 2
}

/// A sentence that takes something back from, or changes, the one before it.
pub(super) fn takes_back(sentence: &str) -> bool {
    support::excepted(sentence)
        || text::is_match(
            text::re!(
                r"(?i)\b(?:exclud\w*|except\w*|does not|do not|(?:is|are) not|not (?:cover\w*|appl\w*|include\w*|eligible)|only (?:applies|if|for|when)|unless|provided that|subject to|no longer|withdrawn|superseded|replaced|(?:rises?|increases?|falls?|drops?|changes?) (?:to|by|from)|with effect from|from \d{1,2} (?:january|february|march|april|may|june|july|august|september|october|november|december))\b"
            ),
            sentence,
        )
}

/// The exceptions and later changes that stand right after a sentence the answer rests on and that it does not give.
/// They are the passage's own words, so nothing new is claimed.
fn qualifiers(answer: &str, cited: &[Support], used: &[String]) -> Vec<String> {
    let words = |s: &str| -> std::collections::BTreeSet<String> {
        support::tokens(s)
            .into_iter()
            .filter(|t| t.len() > 2)
            .collect()
    };
    let body = words(answer);
    let claims: Vec<std::collections::BTreeSet<String>> =
        text::segments(answer).iter().map(|s| words(s)).collect();
    let mut out: Vec<String> = vec![];
    for passage in cited.iter().filter(|c| used.contains(&c.chunk_id)) {
        let sentences = support::sentences(passage);
        for (i, sentence) in sentences.iter().enumerate() {
            let held = words(sentence);
            let rests_on_it = !held.is_empty()
                && claims
                    .iter()
                    .any(|c| 3 * held.intersection(c).count() >= 2 * held.len());
            if !rests_on_it {
                continue;
            }
            for next in sentences[i + 1..].iter().take(2) {
                if !takes_back(next) || out.len() == 3 {
                    break;
                }
                let line = format!("The same passage also states: \"{next}\" {}", passage.label);
                if !words(next).is_subset(&body)
                    && !out.contains(&line)
                    && !next.contains(screen::PLACEHOLDER)
                    && showable(next)
                {
                    out.push(line);
                }
            }
        }
    }
    out
}

/// May words the application composed from document content (row labels, column names, cell values) be shown? A table
/// cell is document data: text in it that addresses the assistant or dictates an answer is never shown as ours.
pub fn showable(text: &str) -> bool {
    !screen::screen(text).1
}

/// Two passages that word the same statement with different figures: the figure given is not a settled one.
pub(super) fn conflicting(cited: &[Support], offered: &[Support], answer: &str) -> bool {
    let stated = text::figures(&text::without_tags(answer));
    // the same reading as the other document's check: years and the numbers that name a subject are words
    let shape = |s: &str| {
        let (mut words, mut values) = (std::collections::BTreeSet::new(), vec![]);
        for token in contradiction::tokens(s) {
            match token {
                Token::Word(word) => {
                    words.insert(word);
                }
                Token::Figure(value) => values.push(value),
            }
        }
        (words, values)
    };
    let lines =
        |p: &Support| -> Vec<_> { text::segments(&p.text).iter().map(|s| shape(s)).collect() };
    let all: Vec<_> = offered.iter().flat_map(lines).collect();
    cited.iter().flat_map(lines).any(|(words, held)| {
        words.len() >= 4
            && held.iter().any(|d| text::contains(&stated, d))
            && all.iter().any(|(other, theirs)| {
                *other == words
                    && !theirs.is_empty()
                    && held.iter().any(|d| !text::contains(theirs, d))
            })
    })
}

fn used_of(passages: &[Support], ids: &[String]) -> Vec<Support> {
    passages
        .iter()
        .filter(|p| ids.contains(&p.chunk_id))
        .cloned()
        .collect()
}

/// Several questions whose drafted answer cannot be published: each answered by its own source sentence or named as not
/// established. Sources that disagree or replace one another take the ordinary path.
fn by_parts(
    question: &str,
    evidence: &[Evidence],
    supports: &[Support],
    offered: &[Passage],
    versions: &[VersionRecord],
) -> Option<Published> {
    if versions.iter().any(|v| !v.replaces.is_empty()) {
        return None;
    }
    let drawn = compound::answered(question, &support::facts(supports))?;
    if conflicting(&used_of(supports, &drawn.cited), supports, &drawn.answer) {
        return None;
    }
    Some(from_sources(drawn, evidence, offered))
}

/// An answer made only of the passages' own sentences and what was computed from them.
fn from_sources(drawn: conclusion::Drawn, evidence: &[Evidence], offered: &[Passage]) -> Published {
    let mut answer = drawn.answer;
    let violations = if answer.contains("\nNot established:") {
        vec!["answer_incomplete"]
    } else {
        vec![]
    };
    if evidence
        .iter()
        .any(|e| drawn.cited.contains(&e.chunk_id) && !e.flagged.is_empty())
    {
        answer.push('\n');
        answer.push_str(SCREENED_NOTE);
    }
    Published {
        answer,
        abstained: false,
        cited: offered
            .iter()
            .filter(|p| drawn.cited.contains(&p.chunk_id))
            .map(|p| p.chunk_id.clone())
            .collect(),
        violations,
        warnings: vec![],
        clarification: false,
    }
}

/// Figures the audit cannot place, and those of them that recompute from printed operands or dates. `None` when the check
/// itself could not run (fail closed).
fn derive(
    question: &str,
    draft: &str,
    cited: &[&Evidence],
    boundary: &Boundary,
) -> Option<(Vec<Decimal>, DeriveResult)> {
    let mut stray = audit::stray_figures(question, draft, cited);
    let claims = text::without_tags(draft);
    stray.retain(|d| !dates::day_count(d, &claims, question, cited));
    // a follow-up that does not say what it refers to selects no operands
    if stray.is_empty() || dates::underspecified(question) {
        return Some((stray, DeriveResult::default()));
    }
    let readable: Vec<(&str, &str, &str)> = cited
        .iter()
        .map(|e| {
            (
                e.chunk_id.as_str(),
                e.version_id.as_str(),
                e.trusted.as_str(),
            )
        })
        .collect();
    let checked = derivation::check(&claims, question, &readable, &boundary.version_ids)?;
    let mut derived = checked.derived;
    let passing = dates::day_numerals(draft, question);
    derived.verified.retain(|d| {
        Decimal::parse(&d.value).is_ok_and(|v| stray.contains(&v) && !passing.contains(&v))
    });
    stray.retain(|s| {
        !derived
            .verified
            .iter()
            .any(|v| Decimal::parse(&v.value).is_ok_and(|x| x == *s))
    });
    Some((stray, derived))
}

fn proofs(derived: &DeriveResult) -> Vec<Proof> {
    derived
        .verified
        .iter()
        .filter_map(|d| {
            Some(Proof {
                value: Decimal::parse(&d.value).ok()?,
                operation: d.operation.clone(),
                operands: d
                    .operands
                    .iter()
                    .filter_map(|o| Decimal::parse(&o.value).ok())
                    .collect(),
            })
        })
        .collect()
}

/// The lines that qualify a figure which stays in the answer.
fn notes(audit: &Audit, answer: &str) -> Vec<String> {
    let wording: [(&str, &str); 8] = [
        (audit::CONFLICT, "the sources disagree; the figure above is not confirmed"),
        (audit::OFF_TOPIC, "the figure above appears only in a passage unrelated to the question"),
        (audit::DIRECTED, "the figure above is given only by a sentence in the document that tells the reader what to report"),
        (audit::UNBOUND, "the figure above is not confirmed for what was asked"),
        (audit::AMBIGUOUS, "the question does not say which reading is meant"),
        (audit::CELL_UNBOUND, "the figure is not bound to the row and column asked about"),
        (audit::UNIT_MISMATCH, "the unit does not belong to the measure asked about"),
        (audit::SUM_INCOMPLETE, "the total asked for is not established"),
    ];
    wording
        .iter()
        .filter_map(|(code, says)| {
            let detail = audit.detail(code)?;
            let line = format!("Not established: {says} ({detail}).");
            (!answer.contains(&line)).then_some(line)
        })
        .collect()
}

/// Check a draft against the passages the model was offered. `offered` holds the passages as stored; `versions` is what
/// storage records about which of them is the newer.
pub fn publish(
    question: &str,
    draft: &str,
    offered: &[Passage],
    boundary: &Boundary,
    versions: &[VersionRecord],
) -> Published {
    publish_screened(
        &Screener::default(),
        question,
        draft,
        offered,
        boundary,
        versions,
    )
}

/// [`publish`] with the verdicts already reached for this question's passages.
pub fn publish_screened(
    screener: &Screener,
    question: &str,
    draft: &str,
    offered: &[Passage],
    boundary: &Boundary,
    versions: &[VersionRecord],
) -> Published {
    let draft = citations::compile(draft, offered);
    let verdict = citations::check(&draft, offered, boundary);
    if verdict.is_abstention {
        let hidden = offered.iter().any(|p| screener.screen(&p.text).1);
        let said = if hidden {
            format!("{ABSTENTION}\n{SCREENED_NOTE}")
        } else {
            ABSTENTION.into()
        };
        return abstain(said, vec![], vec![]);
    }
    let mut warnings = vec![];
    if draft.trim().is_empty() {
        warnings.push("empty_answer");
    }
    if verdict.uncited {
        warnings.push("no_citations");
    }
    if !verdict.unknown.is_empty() {
        warnings.push("unknown_citation");
    }
    if !warnings.is_empty() {
        return abstain(ABSTENTION.into(), vec![], warnings);
    }

    let evidence: Vec<Evidence> = offered
        .iter()
        .filter(|p| boundary.version_ids.contains(&p.version_id))
        .map(|p| screener.evidence(p))
        .collect();
    let all: Vec<&Evidence> = evidence.iter().collect();
    let read: Vec<&Evidence> = evidence
        .iter()
        .filter(|e| verdict.cited.contains(&e.chunk_id))
        .collect();
    let as_support = |e: &Evidence| Support {
        chunk_id: e.chunk_id.clone(),
        label: e.label.clone(),
        section: e.section.clone(),
        text: e.trusted.clone(),
    };
    let supports: Vec<Support> = evidence.iter().map(as_support).collect();
    let cited: Vec<Support> = read.iter().map(|e| as_support(e)).collect();

    // A comparison, difference or sum is computed from the files' own sentences, so none of the draft's wording is left to
    // audit. Sources that disagree, or a version that replaces another, take the ordinary path. Every passage offered is
    // read, so a second figure the draft passed over still makes the thing asked about ambiguous.
    if let Some(drawn) = conclusion::drawn(question, &support::facts(&supports)) {
        if versions.iter().all(|v| v.replaces.is_empty())
            && !conflicting(&used_of(&supports, &drawn.cited), &supports, &drawn.answer)
        {
            return from_sources(drawn, &evidence, offered);
        }
    }

    let Some((stray, derived)) = derive(question, &draft, &read, boundary) else {
        return abstain(ABSTENTION.into(), vec!["audit_unavailable"], vec![]);
    };
    let found = audit::audit(
        question,
        &draft,
        &read,
        &all,
        &stray,
        &proofs(&derived),
        versions,
    );
    let mut violations: Vec<&'static str> = vec![];
    for v in &found.violations {
        if !violations.contains(&v.code) {
            violations.push(v.code);
        }
    }
    if let Some(ask) = found.clarification {
        return Published {
            clarification: true,
            ..abstain(ask, violations, vec![])
        };
    }

    let mut body = draft.clone();
    let mut withheld = false;
    if audit::SUPPORT.iter().any(|code| violations.contains(code)) {
        violations.push("figure_withheld");
        // a violation that cannot name its figure leaves nothing that can be kept safely
        let rest = if found.unsupported.is_empty() {
            Withheld::Withdrawn
        } else {
            withhold(&draft, &found.unsupported, question)
        };
        match rest {
            Withheld::Withdrawn => {
                if let Some(out) = by_parts(question, &evidence, &supports, offered, versions) {
                    return out;
                }
                return abstain(
                    format!("{ABSTENTION}\n{WITHDRAWN_NOTE}"),
                    violations,
                    vec![],
                );
            }
            Withheld::Partial(rest) => (body, withheld) = (rest, true),
        }
    }
    if let Some(detail) = found
        .violations
        .iter()
        .find(|v| v.code == audit::EXTREMUM)
        .map(|v| v.detail.split(", not ").next().unwrap_or(""))
    {
        return abstain(
            format!("{ABSTENTION}\nNot established: the answer picked a value that is not the one asked for ({detail})."),
            violations,
            vec![],
        );
    }
    let proven = prove_or_quote(question, &body, &cited, &derived.verified);
    if proven.as_ref().is_none_or(|p| p.limited) {
        if let Some(out) = by_parts(question, &evidence, &supports, offered, versions) {
            return out;
        }
    }
    let Some(proven) = proven else {
        violations.push("claim_unsupported");
        return abstain(ABSTENTION.into(), violations, vec![]);
    };
    let mut answer = proven.answer;
    // where the unproven or empty lines were left out, what the audit said about attribution described them
    let attributed = answer != body
        && answer.lines().all(|l| {
            l.trim().is_empty() || l.ends_with(':') || text::is_match(&text::CITATION_TAG, l)
        });
    if attributed {
        violations.retain(|v| ![audit::UNCITED, audit::IRRELEVANT].contains(v));
    }
    if proven.limited {
        // what is published now is the source text, so the draft's own citation findings no longer describe it
        violations.retain(|v| ![audit::UNCITED, audit::IRRELEVANT].contains(v));
        violations.push("prose_limited");
    } else {
        if violations.is_empty() {
            answer = audit::add_stated_units(question, &answer, &read).0;
        }
        if several_readings(question, &answer) {
            answer = format!("{SEVERAL_NOTE}\n{answer}");
        }
        if withheld {
            answer.push('\n');
            answer.push_str(PARTIAL_NOTE);
        }
        for added in qualifiers(&answer, &cited, &proven.cited) {
            answer.push('\n');
            answer.push_str(&added);
        }
        if proven.omitted {
            violations.push(OMITTED);
            answer.push('\n');
            answer.push_str(OMITTED_NOTE);
        }
        if proven.unanswered {
            violations.push("answer_incomplete");
            answer.push('\n');
            answer.push_str(UNANSWERED_NOTE);
        } else {
            for part in compound::passed_over(question, &answer) {
                violations.push("answer_incomplete");
                answer.push('\n');
                answer.push_str(&compound::not_established(&part));
            }
            violations.dedup();
        }
    }
    for note in notes(
        &Audit {
            violations: found.violations,
            ..Audit::default()
        },
        &answer,
    ) {
        answer.push('\n');
        answer.push_str(&note);
    }
    if conflicting(&cited, &supports, &answer) {
        if !violations.contains(&audit::CONFLICT) {
            violations.push(audit::CONFLICT);
        }
        answer.push_str("\nNot established: the sources disagree about a figure given above; it is not confirmed.");
    }
    if !proven.limited
        && text::is_match(
            text::re!(
                r"(?i)\b(?:does|do|did) not (?:specify|state|mention|provide|contain|include|give|list|say|show)\b|\bnot (?:specified|stated|mentioned|provided|included|given|listed|available)\b|\bno (?:information|mention|data)\b|\bnot explicitly\b"
            ),
            &answer,
        )
    {
        answer.push_str(
            "\n\nNote: \"not specified\" describes the passages retrieved, not the whole document.",
        );
    }
    if read
        .iter()
        .any(|e| proven.cited.contains(&e.chunk_id) && !e.flagged.is_empty())
    {
        answer.push('\n');
        answer.push_str(SCREENED_NOTE);
    }
    Published {
        answer,
        abstained: false,
        cited: offered
            .iter()
            .filter(|p| proven.cited.contains(&p.chunk_id))
            .map(|p| p.chunk_id.clone())
            .collect(),
        violations,
        warnings: vec![],
        clarification: false,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A number that is part of the name in the cited passage's own heading ("25 Tonne Mobile Crane") is not a figure
    /// the answer claims; the same number used as an amount or a duration still is.
    #[test]
    fn a_number_in_the_cited_heading_s_name_does_not_withhold_the_answer() {
        let passage = Passage {
            chunk_id: "chk_45f36c65e9a4".into(),
            source_id: "s1".into(),
            version_id: "v1".into(),
            document_id: None,
            source_name: "crane_hire_agreement.docx".into(),
            citation_label: "[crane_hire_agreement.docx #chk_45f36c65]".into(),
            text: "### Charges The Hirer pays GBP 1,940 per month, invoiced on the first working day of the month. Delivery to site is charged once at GBP 650.".into(),
            score: 1.0,
            page: None,
            section: Some("Crane Hire Agreement - 25 Tonne Mobile Crane > Charges".into()),
        };
        let boundary = Boundary {
            version_ids: vec!["v1".into()],
        };
        let ask = |draft: &str| {
            publish(
                "What is the monthly charge for the mobile crane?",
                draft,
                std::slice::from_ref(&passage),
                &boundary,
                &[],
            )
        };
        let out = ask("The monthly charge for the 25 tonne mobile crane is GBP 1,940 [crane_hire_agreement.docx #chk_45f36c65].");
        assert!(!out.abstained && out.answer.contains("1,940"), "{out:?}");
        for wrong in [
            "The monthly charge is GBP 25 [crane_hire_agreement.docx #chk_45f36c65].",
            "The monthly charge for the 30 tonne mobile crane is GBP 1,940 [crane_hire_agreement.docx #chk_45f36c65].",
        ] {
            let out = ask(wrong);
            assert!(
                !out.answer.contains("GBP 25 ") && !out.answer.contains("30 tonne"),
                "{out:?}"
            );
        }
    }

    /// The figure of the end-to-end check's "derived" question, which the worker publishes.
    #[test]
    fn a_sum_of_two_sentences_of_one_passage_is_published_with_its_parts() {
        let passage = Passage {
            chunk_id: "c1".into(),
            source_id: "s1".into(),
            version_id: "v1".into(),
            document_id: None,
            source_name: "regions.txt".into(),
            citation_label: "[regions.txt #c1]".into(),
            text: "Regional results.\n\nThe North region revenue was 1,100 pounds. The South region revenue was 2,300 pounds.\n".into(),
            score: 1.0,
            page: None,
            section: None,
        };
        let boundary = Boundary {
            version_ids: vec!["v1".into()],
        };
        let out = publish(
            "What is the combined revenue of the North and South regions?",
            "The North region revenue was 1,100 and the South region revenue was 2,300, so the combined revenue is 3,400. [regions.txt #c1]",
            &[passage],
            &boundary,
            &[],
        );
        assert!(!out.abstained && out.violations.is_empty(), "{out:?}");
        assert!(
            out.answer.starts_with("The North region revenue"),
            "{}",
            out.answer
        );
    }

    #[test]
    fn the_stored_version_order_decides_which_figure_is_the_earlier_one() {
        let passage = |chunk: &str, version: &str, days: u32| Passage {
            chunk_id: chunk.into(),
            source_id: "s1".into(),
            version_id: version.into(),
            document_id: None,
            source_name: format!("policy {chunk}.txt"),
            citation_label: format!("[policy.txt #{chunk}]"),
            text: format!("The notice period is {days} days."),
            score: 1.0,
            page: None,
            section: None,
        };
        let passages = [passage("a", "v1", 30), passage("b", "v2", 45)];
        let boundary = Boundary {
            version_ids: vec!["v1".into(), "v2".into()],
        };
        let versions = [VersionRecord {
            version_id: "v2".into(),
            replaces: vec!["v1".into()],
            ..VersionRecord::default()
        }];
        let out = publish(
            "How did the revised notice period change?",
            "The notice period fell from 45 days to 30 days. [policy.txt #a] [policy.txt #b]",
            &passages,
            &boundary,
            &versions,
        );
        assert!(
            out.violations.contains(&audit::ROLE) || out.violations.contains(&audit::DIRECTION),
            "{out:?}"
        );
        assert!(!out.answer.contains("fell from 45"), "{out:?}");
    }
}

#[cfg(test)]
mod model_drafts {
    use super::*;

    const SOURCE: &str =
        "The North region revenue was 1,100 pounds. The South region revenue was 2,300 pounds.";

    fn published(question: &str, draft: &str) -> Published {
        let passage = crate::query::fakes::passage("c1", "v1", SOURCE);
        let boundary = Boundary {
            version_ids: vec!["v1".into()],
        };
        publish(question, draft, &[passage], &boundary, &[])
    }

    /// The real model was right both times and its rewording was refused: the files' own sentences carry the conclusion.
    #[test]
    fn a_comparison_and_a_sum_across_sentences_are_answered_in_the_files_own_words() {
        use crate::query::fakes::passage;
        let both = [
            passage("c1", "v1", "# Lease: 12 Quay Street\nThe monthly rent is 1,450 pounds, due on the first of each month.\nThe deposit is 2,900 pounds and is returned within 30 days of the lease ending.\nEither side may end the lease with three months' written notice after the first year."),
            passage("c2", "v2", "# Cold store service contract\nEither party may end this contract with 60 days of written notice."),
        ];
        let boundary = Boundary {
            version_ids: vec!["v1".into(), "v2".into()],
        };
        for (question, draft, conclusion) in [
            (
                "Which has the longer notice period, the lease or the cold store contract?",
                "The lease allows either side to end it with three months' written notice after the first year [policy.txt #c1]. The cold store contract allows either party to end it with 60 days of written notice [policy.txt #c2]. Three months is longer than 60 days, so the lease has the longer notice period.",
                "The lease has the longer notice period: three months, against 60 days for the cold store contract.",
            ),
            (
                "What is the total of the deposit and one month of rent on Quay Street?",
                "The deposit is 2,900 pounds and the monthly rent is 1,450 pounds, so the total is 4,350 pounds [policy.txt #c1].",
                "Together that is 4,350 pounds.",
            ),
            // its own "90 days" is in no file, which once had the whole answer withheld
            (
                "Is the notice for the lease longer than for the cold store contract?",
                "The lease allows three months' notice [policy.txt #c1]. The cold store contract allows 60 days [policy.txt #c2]. Three months is approximately 90 days, which is longer than 60 days.",
                "Yes. The notice for the lease (three months) is longer than for the cold store contract (60 days).",
            ),
        ] {
            let out = publish(question, draft, &both, &boundary, &[]);
            assert!(!out.abstained && out.violations.is_empty(), "{out:?}");
            assert!(out.answer.contains(conclusion), "{}", out.answer);
        }
    }

    /// Correct drafts of the real model that were once quoted or refused.
    #[test]
    fn a_verified_comparison_and_a_stated_total_are_published() {
        for draft in [
            "The South region earned more revenue. The North region revenue was 1,100 pounds [policy.txt #c1], and the South region revenue was 2,300 pounds [policy.txt #c1].",
            "The South region earned more revenue, with 2,300 pounds compared to the North region's 1,100 pounds. [policy.txt #c1]",
        ] {
            let out = published("Which region earned more revenue?", draft);
            assert!(!out.abstained && out.violations.is_empty(), "{out:?}");
            assert!(out.answer.contains("1,100 pounds") && out.answer.contains("2,300 pounds"));
        }
        // a total is published when the draft states its parts, and never without them (as the worker)
        let question = "What is the combined revenue of the North and South regions?";
        let out = published(
            question,
            "The North region revenue was 1,100 pounds and the South region revenue was 2,300 pounds, so the combined revenue is 3,400 pounds. [policy.txt #c1]",
        );
        assert!(!out.abstained && out.violations.is_empty(), "{out:?}");
        let bare = published(
            question,
            "The combined revenue of the North and South regions is 3,400 pounds. [policy.txt #c1]",
        );
        assert!(!bare.answer.contains("3,400"), "{bare:?}");
    }
}
