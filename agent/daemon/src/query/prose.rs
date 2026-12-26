//! The prose path: fit the retrieved passages into the prompt, generate once, publish or abstain.

use super::context::history_block;
use super::investigate;
use super::publish::citations::ABSTENTION;
use super::publish::completeness::{self, Report};
use super::publish::screen::{self, Screener};
use super::publish::subject::{self, Subject, Verdict};
use super::publish::table_rows::{self, NamedRows};
use super::publish::unverified;
use super::publish::{citations, notes, period, range_clause, reattribution};
use super::publish::{publish_screened, showable, Published};
use super::respond::{Cite, Outcome, Reply, Unverified};
use docket_core::plan::faithful;
use docket_core::query::{
    Boundary, Generation, Knowledge, ModelProvider, Passage, PassageContext, QueryError,
    VersionRecord,
};
use docket_proto::api::Turn;
use std::collections::BTreeSet;
use std::sync::Arc;

const SYSTEM: &str = include_str!("prompts/system.txt");
const HISTORY_NOTE: &str = include_str!("prompts/history_note.txt");
/// Asked once of a draft the passages do not bear out as worded.
const RESTATE: &str = "\n\nYour previous answer could not be verified against the context. Answer again: restate each \
statement using the words of a sentence in the cited chunk, one statement per sentence, each followed by its citation \
tag. Keep every qualifier and answer every part of the question. Add nothing the context does not say.";
/// What says a draft was not borne out, as opposed to the sources themselves leaving something open.
const UNPROVEN: [&str; 4] = [
    "prose_limited",
    "claim_unsupported",
    "figure_withheld",
    "claim_omitted",
];
/// `(window, longest answer)`: `DOCKET_NUM_CTX` and `DOCKET_NUM_PREDICT`, as every model call here uses them.
fn limits() -> (usize, usize) {
    let (ctx, predict) = crate::inference::limits();
    (ctx as usize, predict as usize)
}

/// Room kept for the words of a second request.
const REPAIR_RESERVE: usize = 256;

/// An estimate of tokens that errs high: the daemon has no tokenizer, and overestimating only drops the weakest passage
/// sooner. Letters run several to a token; a digit is often one each, and other scripts about two bytes each.
fn tokens(text: &str) -> usize {
    let sixths: usize = text
        .chars()
        .map(|c| {
            if c.is_ascii_alphabetic() || c.is_ascii_whitespace() {
                2
            } else if c.is_ascii_digit() {
                6
            } else if c.is_ascii() {
                3
            } else {
                3 * c.len_utf8()
            }
        })
        .sum();
    sixths.div_ceil(6)
}

/// The first request followed by the draft and what was wrong with it. The draft is left out when both would not leave
/// room for an answer.
fn repair_prompt(request: &Generation, draft: &str, instruction: &str) -> String {
    let asked = request
        .prompt
        .strip_suffix("\n\nAnswer:")
        .unwrap_or(&request.prompt);
    let with = format!("{asked}\n\nAnswer: {draft}{instruction}\n\nAnswer:");
    if tokens(&request.system) + tokens(&with) <= limits().0 - limits().1 {
        with
    } else {
        format!("{asked}{instruction}\n\nAnswer:")
    }
}

/// The passage as the model sees it. The stored location line already says what it is ("Section: …" or "Location: …",
/// pages included), so it is written as it stands, as the worker does.
fn block(screener: &Screener, passage: &Passage) -> String {
    let location = match passage.section.as_deref().filter(|s| !s.is_empty()) {
        Some(section) => format!("{}\n", screener.screen(section).0.replace('\n', " ")),
        None => passage
            .page
            .map_or_else(String::new, |page| format!("Location: page {page}\n")),
    };
    format!(
        "{}\n{location}{}",
        passage.citation_label,
        screener.screen(&passage.text).0
    )
}

/// What the application adds to the request for the passages it holds.
#[derive(Default)]
pub struct Additions {
    /// Added to the instructions.
    pub system: String,
    /// Added between the context and the question.
    pub context: String,
}

/// The request and the passages it holds, in ranking order; one too long to fit is passed over. `None` when none fits. `additions`
/// is asked about all the passages to leave room for them, then about those that fit.
pub fn prompt(
    screener: &Screener,
    question: &str,
    history: &[Turn],
    passages: &[Passage],
    additions: impl Fn(&[Passage]) -> Additions,
) -> Option<(Generation, Vec<Passage>)> {
    let mut system = SYSTEM.to_string();
    let mut head = String::new();
    if !history.is_empty() {
        system.push_str(HISTORY_NOTE);
        head = format!("Conversation so far:\n{}\n\n", history_block(history));
    }
    screener.prepare(passages.iter().map(|p| p.text.as_str()));
    let all = additions(passages);
    let mut used = tokens(&system)
        + tokens(&head)
        + tokens(question)
        + tokens(&all.system)
        + tokens(&all.context)
        + 16;
    let (mut blocks, mut kept) = (vec![], vec![]);
    for passage in passages {
        let text = block(screener, passage);
        let with = used + tokens(&text) + 1;
        if with > limits().0 - limits().1 - REPAIR_RESERVE {
            continue;
        }
        used = with;
        blocks.push(text);
        kept.push(passage.clone());
    }
    if kept.is_empty() {
        return None;
    }
    let added = additions(&kept);
    system.push_str(&added.system);
    let prompt = format!(
        "{head}Context:\n{}\n\n{}Question: {question}\n\nAnswer:",
        blocks.join("\n\n"),
        added.context
    );
    Some((
        Generation {
            system,
            prompt,
            schema: None,
            max_tokens: limits().1 as u32,
        },
        kept,
    ))
}

/// Passages as they may support a claim or be shown as the application's own words.
fn trusted(screener: &Screener, passages: &[Passage]) -> Vec<Passage> {
    passages
        .iter()
        .map(|p| Passage {
            text: screener.evidence(p).trusted,
            ..p.clone()
        })
        .collect()
}

fn without_thinking(text: &str) -> &str {
    let text = text.trim();
    match text.strip_prefix("<think>") {
        Some(rest) => rest.split_once("</think>").map_or("", |p| p.1).trim(),
        None => text,
    }
}

fn cite(p: &Passage) -> Cite {
    Cite {
        label: p.citation_label.clone(),
        source_display_name: p.source_name.clone(),
        chunk_id: p.chunk_id.clone(),
        text: p.text.clone(),
        source_id: p.source_id.clone(),
        version_id: p.version_id.clone(),
        document_id: p.document_id.clone(),
    }
}

fn reply(published: Published, offered: &[Passage]) -> Reply {
    let citations = published
        .cited
        .iter()
        .filter_map(|id| offered.iter().find(|p| p.chunk_id == *id))
        .map(cite)
        .collect();
    let outcome = if published.clarification {
        Outcome::ClarificationRequired
    } else if published.abstained {
        Outcome::InsufficientEvidence
    } else if published.violations.is_empty() {
        Outcome::Complete
    } else {
        Outcome::Partial
    };
    Reply {
        answer: published.answer,
        abstained: published.abstained,
        outcome,
        citations,
        abstention_reason: published.abstained.then_some("INSUFFICIENT_SUPPORT"),
        violations: published.violations,
        warnings: published.warnings,
        resolved_value: None,
        completeness: None,
        unverified: None,
    }
}

/// One question over retrieved passages.
pub struct Ask<'a> {
    pub model: &'a dyn ModelProvider,
    pub library: &'a dyn Knowledge,
    pub question: &'a str,
    /// A follow-up reworded from the conversation. It is shown to the model and read for the subject only when it
    /// holds no word that was not typed or said before; it is never evidence and never what a draft is judged against.
    pub standalone: Option<&'a str>,
    pub history: &'a [Turn],
    pub passages: &'a [Passage],
    /// Documents that must each be used by the answer: the files named, or the documents selected.
    pub groups: &'a [Vec<String>],
    pub boundary: &'a Boundary,
    /// No file was named or selected, so same-named sheets of different years are all in view.
    pub period_open: bool,
    /// A refused calculation is offered beside the reply (`publish::unverified`).
    pub unverified_calc: bool,
}

/// What a draft is judged against, owned so that the checks run off the async threads.
struct Case {
    question: String,
    offered: Vec<Passage>,
    groups: Vec<Vec<String>>,
    boundary: Boundary,
    versions: Vec<VersionRecord>,
    /// What the question names that an answer must be about.
    subjects: Vec<Subject>,
}

impl Case {
    /// The draft with the application's own changes, each of which is then checked like the rest of it: a figure cited
    /// to the passage that prints it, and a clause quoted where the draft says the passages do not specify it.
    fn prepared(&self, offered: &[Passage], draft: &str) -> (String, Option<String>) {
        let draft = citations::compile(without_thinking(draft), &self.offered);
        let verdict = citations::check(&draft, &self.offered, &self.boundary);
        if verdict.is_abstention || verdict.cited.is_empty() {
            return (draft, None);
        }
        let repaired = range_clause::covering(&self.question, offered)
            .and_then(|clause| range_clause::repair(&clause, &draft));
        match repaired {
            Some((quote, why)) => (quote, Some(why)),
            None => (
                reattribution::reattribute(&draft, &verdict.cited, offered, &self.question),
                None,
            ),
        }
    }

    /// The draft after every check, and how completely it uses the required documents. A quoted or abstaining answer is
    /// not a synthesis to measure.
    fn judge(&self, screener: &Screener, draft: &str) -> (Published, Option<Report>) {
        let trusted = trusted(screener, &self.offered);
        let (draft, why) = self.prepared(&trusted, draft);
        let mut published = publish_screened(
            screener,
            &self.question,
            &draft,
            &self.offered,
            &self.boundary,
            &self.versions,
        );
        if published.abstained || published.violations.contains(&"prose_limited") {
            return (published, None);
        }
        let report = completeness::check(&self.question, &published.answer, &trusted, &self.groups);
        if let Some(why) = why {
            published.answer = format!("{}\n{why}", published.answer);
        }
        (published, report)
    }

    /// The numbers and citations of an answer about named table rows are those of the rows. Read from the draft, so that
    /// a stray one is repaired or replaced by the row even when the other checks would only quote the passages.
    fn strays(&self, rows: &NamedRows, draft: &str) -> Option<Vec<String>> {
        let draft = citations::compile(without_thinking(draft), &self.offered);
        let verdict = citations::check(&draft, &self.offered, &self.boundary);
        if rows.is_empty() || verdict.is_abstention {
            return None;
        }
        let strays = rows.stray_values(&self.question, &draft, &self.offered);
        let cited: Vec<&str> = self
            .offered
            .iter()
            .filter(|p| verdict.cited.contains(&p.chunk_id))
            .map(|p| p.citation_label.as_str())
            .collect();
        (!strays.is_empty() || !rows.cites_the_row(&cited, &self.offered)).then_some(strays)
    }

    /// An answer written by the application from table rows, citing the passages that hold them.
    fn answer_from_rows(&self, rows: &NamedRows, answer: String) -> Reply {
        let labels = rows.labels();
        let cited = self
            .offered
            .iter()
            .filter(|p| labels.contains(p.citation_label.as_str()))
            .map(|p| p.chunk_id.clone())
            .collect();
        let published = Published {
            answer,
            cited,
            ..Published::default()
        };
        let mut reply = reply(published, &self.offered);
        reply.outcome = Outcome::Partial;
        reply
    }

    /// Whether what would be published is about the subject asked.
    fn subject(&self, answer: &str, cited: &[String]) -> Verdict {
        let cited: Vec<&Passage> = self
            .offered
            .iter()
            .filter(|p| cited.contains(&p.chunk_id))
            .collect();
        subject::check(&self.subjects, answer, &cited, &self.offered)
    }

    /// The request to answer from the passages about the subject asked, when the draft did not and some were offered.
    fn off_subject(&self, published: &Published) -> Option<String> {
        if published.abstained {
            return None;
        }
        let Verdict::Different { asked, .. } = self.subject(&published.answer, &published.cited)
        else {
            return None;
        };
        let held = self
            .subjects
            .iter()
            .filter(|s| s.asked() == asked)
            .any(|s| self.offered.iter().any(|p| subject::names_it(s, p)));
        held.then(|| {
            format!(
                "\n\nThe question is about {asked}. Answer again using only the chunks about {asked}; a chunk about \
anything else is about a different subject."
            )
        })
    }

    /// An answer about another subject is replaced by saying that none was found for the one asked.
    fn held_to_subject(&self, mut reply: Reply) -> Reply {
        if reply.abstained {
            return reply;
        }
        let cited: Vec<String> = reply.citations.iter().map(|c| c.chunk_id.clone()).collect();
        match self.subject(&reply.answer, &cited) {
            Verdict::About => reply,
            Verdict::Unmentioned(asked) => {
                reply.answer.push_str(&subject::unmentioned_note(&asked));
                reply.outcome = Outcome::Partial;
                reply
            }
            Verdict::Different { asked, found } => Reply::abstain(
                subject::nothing_found(&asked, found.as_deref()),
                Outcome::InsufficientEvidence,
            )
            .because("NO_EVIDENCE"),
        }
    }

    /// The first of the drafts that may be shown as an unverified calculation.
    fn unverified(
        &self,
        screener: &Screener,
        drafts: &[(String, Published)],
    ) -> Option<Unverified> {
        let held = unverified::Held {
            question: &self.question,
            offered: &self.offered,
            boundary: &self.boundary,
            versions: &self.versions,
            subjects: &self.subjects,
        };
        drafts.iter().find_map(|(draft, published)| {
            let shown =
                unverified::offer(screener, &held, without_thinking(draft), published).ok()?;
            Some(Unverified {
                answer: shown.answer,
                citations: self
                    .offered
                    .iter()
                    .filter(|p| shown.cited.contains(&p.chunk_id))
                    .map(cite)
                    .collect(),
            })
        })
    }

    /// What the answer states that its citations do not bear out, after the answer.
    fn annotated(&self, mut reply: Reply) -> Reply {
        if !reply.abstained && !reply.violations.contains(&"prose_limited") {
            let cited: Vec<Passage> = self
                .offered
                .iter()
                .filter(|p| reply.citations.iter().any(|c| c.chunk_id == p.chunk_id))
                .cloned()
                .collect();
            let note = notes::source_note(&self.question, &reply.answer, &cited);
            reply.answer.push_str(&note);
        }
        reply
    }
}

/// The subjects an answer must be about. A follow-up that names none keeps those of the question before it, when the
/// reading of it names them too ("and the opening hours?" after a question about branch 17).
fn subjects(question: &str, read_as: Option<&str>, history: &[Turn]) -> Vec<Subject> {
    let own = subject::asked(question, history);
    let (true, Some(read_as), Some(last)) = (own.is_empty(), read_as, history.last()) else {
        return own;
    };
    let before = subject::asked(&last.question, &[]);
    let mut carried = subject::asked(read_as, &[]);
    carried.retain(|s| before.contains(s));
    carried
}

/// What a second draft has to be for it to replace the first.
enum Wanted {
    OnTheRow,
    OnSubject,
    Verified,
    LessOmitted,
}

/// `checking` is called once the draft exists and before it is examined.
pub async fn answer(ask: Ask<'_>, checking: impl FnOnce() + Send) -> Result<Reply, QueryError> {
    answer_timed(ask, checking, |_| {}).await
}

/// [`answer`], also telling when a second generation starts (`true`) and ends, so that its time is not counted as
/// checking.
pub async fn answer_timed(
    ask: Ask<'_>,
    checking: impl FnOnce() + Send,
    mut regenerating: impl FnMut(bool) + Send,
) -> Result<Reply, QueryError> {
    if ask.passages.is_empty() {
        return Ok(Reply::abstain(ABSTENTION, Outcome::InsufficientEvidence).because("NO_EVIDENCE"));
    }
    let screener = Arc::new(Screener::default());
    let read_as: Option<String> = ask
        .standalone
        .filter(|s| faithful(ask.question, s, &history_block(ask.history)) && showable(s))
        .map(str::to_string);
    let stored: Vec<PassageContext> = if ask.period_open && !period::states_a_period(ask.question) {
        let ids: Vec<String> = ask.passages.iter().map(|p| p.chunk_id.clone()).collect();
        ask.library.passage_context(&ids, ask.boundary).await?
    } else {
        vec![]
    };
    let built = {
        let (question, history) = (ask.question.to_string(), ask.history.to_vec());
        let passages = ask.passages.to_vec();
        let several = ask.groups.len() >= 2;
        let read_as = read_as.clone();
        screen::off_thread(&screener, move |s| {
            let built = prompt(s, &question, &history, &passages, |shown| {
                let trusted = trusted(s, shown);
                let mut added = Additions::default();
                added.system.extend(period::note(s, shown, &stored));
                if let Some(clause) = range_clause::covering(&question, &trusted) {
                    added.system.push_str(&range_clause::model_note(&clause));
                }
                added.context = table_rows::named_rows(&question, &trusted).note();
                if several {
                    added.context.push_str(notes::MULTI_DOCUMENT);
                }
                let files: BTreeSet<&str> = shown.iter().map(|p| p.version_id.as_str()).collect();
                if files.len() >= 2 && investigate::relates(&question) {
                    added.context.push_str(notes::SEVERAL_FACTS);
                }
                if let Some(read_as) = &read_as {
                    added.context.push_str(&format!(
                        "Read with the conversation, the question asks: {read_as}\n\n"
                    ));
                }
                added
            });
            built.map(|(request, kept)| {
                let trusted = trusted(s, &kept);
                let rows = table_rows::named_rows(&question, &trusted);
                (request, kept, rows)
            })
        })
        .await?
    };
    let Some((mut request, kept, rows)) = built else {
        return Ok(Reply::abstain(ABSTENTION, Outcome::InsufficientEvidence)
            .because("CONTEXT_BUDGET_EXCEEDED"));
    };
    let offered = kept;
    let mut readable: Vec<String> = offered
        .iter()
        .map(|p| p.version_id.clone())
        .filter(|v| ask.boundary.version_ids.contains(v))
        .collect();
    readable.sort();
    readable.dedup();
    let case = Arc::new(Case {
        versions: ask.library.version_records(&readable).await?,
        question: ask.question.to_string(),
        offered,
        groups: ask.groups.to_vec(),
        boundary: ask.boundary.clone(),
        subjects: subjects(ask.question, read_as.as_deref(), ask.history),
    });
    // a named row that was read badly gives no value, whatever a model would say about it
    if rows.has_damaged() {
        return Ok(case.held_to_subject(case.answer_from_rows(&rows, rows.unreadable_answer())));
    }
    let draft = ask.model.generate(&request).await?;
    checking();
    // a draft cut at its length limit is not shown unverified
    let cut = super::turn::read(|n| n.truncated);
    let judge = |draft: String| {
        let case = Arc::clone(&case);
        screen::off_thread(&screener, move |s| case.judge(s, &draft))
    };
    let strayed = case.strays(&rows, &draft);
    let first = draft.clone();
    let (mut published, mut report) = judge(draft).await?;
    let mut drafts: Vec<(String, Published)> = vec![];
    if ask.unverified_calc && strayed.is_none() && !cut {
        drafts.push((first.clone(), published.clone()));
    }
    // One further generation at most, for the first of: a number taken from another row, an answer about another
    // subject, a draft not borne out as worded, an omitted document.
    let (instruction, wanted) = if let Some(strays) = &strayed {
        (Some(rows.repair_instruction(strays)), Wanted::OnTheRow)
    } else if let Some(instruction) = case.off_subject(&published) {
        (Some(instruction), Wanted::OnSubject)
    } else if published.violations.iter().any(|v| UNPROVEN.contains(v)) {
        (Some(RESTATE.to_string()), Wanted::Verified)
    } else {
        let incomplete = report
            .as_ref()
            .filter(|r| r.status == completeness::INCOMPLETE);
        (
            incomplete.map(Report::repair_instruction),
            Wanted::LessOmitted,
        )
    };
    let mut repaired = false;
    if let Some(instruction) = instruction {
        request.prompt = repair_prompt(&request, without_thinking(&first), &instruction);
        regenerating(true);
        let generated = ask.model.generate(&request).await;
        regenerating(false);
        let again = match generated {
            Ok(again) if case.strays(&rows, &again).is_none() => {
                let judged = judge(again.clone()).await?;
                if ask.unverified_calc && strayed.is_none() && !super::turn::read(|n| n.truncated) {
                    drafts.push((again, judged.0.clone()));
                }
                Some(judged)
            }
            Ok(_) => None,
            Err(stop @ (QueryError::Cancelled | QueryError::TimedOut)) => return Err(stop),
            Err(_) => None,
        };
        // the repair is kept only if the same checks find it better
        if let Some((candidate, second)) = again {
            let better = match wanted {
                Wanted::OnTheRow => !candidate.abstained,
                Wanted::OnSubject => !candidate.abstained && case.off_subject(&candidate).is_none(),
                Wanted::Verified => !candidate.abstained && candidate.violations.is_empty(),
                Wanted::LessOmitted => {
                    candidate.violations.is_empty()
                        && second
                            .as_ref()
                            .zip(report.as_ref())
                            .is_some_and(|(second, first)| second.weight() < first.weight())
                }
            };
            if better {
                (published, report) = (candidate, second);
                repaired = true;
            }
        }
    }
    if strayed.is_some() && !repaired {
        return Ok(case.held_to_subject(case.answer_from_rows(&rows, rows.quoted_answer())));
    }
    let mut reply = reply(published, &case.offered);
    if let Some(report) = report {
        if report.status != completeness::VERIFIED {
            reply.outcome = Outcome::Partial;
        }
        reply.completeness = Some(report.metadata());
    }
    let mut reply = case.annotated(case.held_to_subject(reply));
    // only in place of an answer the checks held back
    if !drafts.is_empty()
        && (reply.abstained
            || reply
                .violations
                .iter()
                .any(|v| UNPROVEN.contains(v) || *v == "answer_incomplete"))
    {
        let case = Arc::clone(&case);
        reply.unverified =
            screen::off_thread(&screener, move |s| case.unverified(s, &drafts)).await?;
    }
    Ok(reply)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::query::fakes::passage;

    /// A28, PERF-016: one passage too long to fit does not keep out the ones after it.
    #[test]
    fn an_oversized_passage_is_passed_over() {
        let long = passage("big", "v1", &"word ".repeat(20_000));
        let short = passage("c1", "v1", "The fee is 5 GBP.");
        let built = prompt(&Screener::default(), "Fee?", &[], &[long, short], |_| {
            Additions::default()
        });
        let (request, kept) = built.unwrap();
        assert_eq!(kept.len(), 1);
        assert_eq!(kept[0].chunk_id, "c1");
        assert!(request.prompt.contains("The fee is 5 GBP."));
        // A26: the second request holds the draft it is about, and ends where an answer is expected
        let again = repair_prompt(&request, "The fee is 9 GBP.", "\n\nTry again.");
        assert!(
            again.ends_with("Answer: The fee is 9 GBP.\n\nTry again.\n\nAnswer:"),
            "{again}"
        );
    }

    /// PERF-013, EVAL-56: figures and other scripts are not counted three to a token.
    #[test]
    fn dense_text_is_not_underestimated() {
        assert_eq!(tokens("abc def"), 3);
        assert_eq!(tokens(&"1".repeat(300)), 300);
        assert!(tokens(&"社".repeat(100)) >= 100);
        assert!(tokens(&"क".repeat(100)) >= 100);
    }
}
