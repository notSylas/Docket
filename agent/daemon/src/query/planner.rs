//! Routing through `docket_core::plan`: which figure the question asks for over the stored tables inside its boundary, if
//! any. A model may only choose among the readings the planner enumerated.

use super::context::{history_block, Focus};
use super::retrieve;
use super::turn;
use docket_core::plan::{
    accept, decide, faithful, headerless_scope, shortlist, text_need, Decision, Plan,
};
use docket_core::query::{Knowledge, ModelProvider, Passage, QueryError, Table};
use docket_proto::api::Turn;

const SUGGESTED_COLUMNS: usize = 8;

pub enum Route {
    /// Not a question about figures in these tables: answer from retrieved passages.
    Prose,
    /// The tables leave part of the question unexplained and retrieved text states it: answer from these passages only,
    /// so that no table cell reaches the model.
    Text(Vec<Passage>),
    Table(Box<(Plan, Table)>),
    /// The question has several readings; the text asks which. When `text_may_answer`, the tables could not be matched to
    /// it, and it may not be a table question at all.
    Clarify {
        text: String,
        text_may_answer: bool,
    },
    /// A calculation this build cannot do. It is never answered from prose instead.
    Unsupported(String),
}

/// The same reading of the tables, whatever question text produced it.
fn agree(a: &Decision, b: &Decision) -> bool {
    match (a, b) {
        (Decision::Choose(a), Decision::Choose(b)) => a.candidates == b.candidates,
        _ => a == b,
    }
}

/// What the question is asked back with: the reason as a sentence, and what the tables offer.
fn ask_back(why: &str, tables: &[Table]) -> String {
    let mut chars = why.chars();
    let why = chars.next().map_or_else(String::new, |first| {
        first.to_uppercase().collect::<String>() + chars.as_str()
    });
    let mut columns: Vec<&str> = vec![];
    for column in tables.iter().flat_map(|t| &t.info.columns) {
        if columns.len() < SUGGESTED_COLUMNS
            && !column.is_empty()
            && !columns.contains(&column.as_str())
        {
            columns.push(column);
        }
    }
    let end = if why.ends_with(['?', '.']) { "" } else { "." };
    let offered = if columns.is_empty() {
        String::new()
    } else {
        format!(" The columns are: {}.", columns.join(", "))
    };
    format!("{why}{end} Name the column, rows and period as the file prints them.{offered}")
}

/// Retrieved text that states what the tables leave unexplained, if the question is not about a table.
async fn from_text(
    knowledge: &dyn Knowledge,
    model: &dyn ModelProvider,
    question: &str,
    standalone: Option<&str>,
    focus: &Focus,
    tables: &[Table],
    decision: &Decision,
) -> Result<Option<Vec<Passage>>, QueryError> {
    // a question the tables cannot fully read may be one the text answers
    if !matches!(decision, Decision::Clarify(_) | Decision::Choose(_)) {
        return Ok(None);
    }
    let Some(need) = text_need(question, tables) else {
        return Ok(None);
    };
    let found = retrieve::search(knowledge, model, question, standalone, focus).await?;
    Ok(found.and_then(|found| {
        need.met_by(&found).or_else(|| {
            // only a question the tables would ask back about: never a reading they offer, never a refusal
            matches!(decision, Decision::Clarify(_))
                .then(|| need.subject_met_by(&found))
                .flatten()
        })
    }))
}

/// `standalone` is a follow-up reworded by the model from history. Where the person's own words give a figure, it may
/// not change it. Where they give none ("and the South?"), its reading is used only if it is [`faithful`] to what was
/// typed and said before, and the reply says how the question was read.
pub async fn route(
    knowledge: &dyn Knowledge,
    model: &dyn ModelProvider,
    question: &str,
    standalone: Option<&str>,
    history: &[Turn],
    follows: bool,
    focus: &Focus,
) -> Result<Route, QueryError> {
    let boundary = &focus.boundary;
    let infos = knowledge.tables(boundary).await?;
    let mut wanted = shortlist(question, &infos);
    for info in standalone.iter().flat_map(|s| shortlist(s, &infos)) {
        if !wanted.iter().any(|w| w.table_id == info.table_id) {
            wanted.push(info);
        }
    }
    let mut tables = vec![];
    for info in wanted {
        let table = knowledge.table(&info.table_id, boundary).await?;
        if !boundary.version_ids.contains(&table.info.version_id) {
            return Err(QueryError::Unauthorized);
        }
        tables.push(table);
    }
    let mut decision = decide(question, &tables);
    if let Some(passages) = from_text(
        knowledge, model, question, standalone, focus, &tables, &decision,
    )
    .await?
    {
        return Ok(Route::Text(passages));
    }
    // a follow-up that cannot be read for certain is asked back: searching its fragment would guess what was meant
    let mut text_may_answer = true;
    // Words that only continue an earlier question are never computed or chosen from on their own.
    let reads = |d: &Decision| matches!(d, Decision::Plan(_) | Decision::Choose(_));
    let second = standalone.map(|reworded| (reworded, decide(reworded, &tables)));
    if follows && second.as_ref().is_none_or(|(_, s)| !agree(&decision, s)) {
        match second {
            Some((reworded, second))
                if reads(&second) && faithful(question, reworded, &history_block(history)) =>
            {
                turn::note(|n| n.read_as = Some(reworded.to_string()));
                decision = second;
            }
            _ if reads(&decision) => {
                text_may_answer = false;
                decision = Decision::Clarify(
                    "this follows an earlier question and I could not tell how; ask it in full"
                        .into(),
                );
            }
            _ => {}
        }
    } else if let Some(reworded) = standalone {
        let second = decide(reworded, &tables);
        if !agree(&decision, &second) {
            decision = match (decision, second) {
                (first @ Decision::Plan(_), second) if !matches!(second, Decision::Plan(_)) => {
                    first
                }
                (first, second @ Decision::Plan(_))
                    if !matches!(first, Decision::Plan(_))
                        && faithful(question, reworded, &history_block(history)) =>
                {
                    turn::note(|n| n.read_as = Some(reworded.to_string()));
                    second
                }
                // a calculation is never answered from prose
                (Decision::NotApplicable, second @ Decision::Unsupported(_)) => second,
                (first, second) => {
                    if matches!(first, Decision::NotApplicable) {
                        let text =
                            from_text(knowledge, model, reworded, None, focus, &tables, &second)
                                .await?;
                        if let Some(passages) = text {
                            return Ok(Route::Text(passages));
                        }
                    }
                    text_may_answer = false;
                    Decision::Clarify("this follow-up can be read in more than one way".into())
                }
            };
        }
    }
    turn::trace("plan", || serde_json::json!(format!("{decision:?}")));
    if let Decision::Choose(selection) = decision {
        let reply = model.generate(&selection.request()).await?;
        decision = accept(&selection, &reply)?;
    }
    if let Decision::Plan(plan) = &mut decision {
        let headings = knowledge.headings(&plan.table_id, boundary).await?;
        let read: std::collections::BTreeSet<usize> = plan.cells.iter().map(|c| c.column).collect();
        plan.heading_chunk_ids = read
            .into_iter()
            .filter_map(|c| Some((c, headings.get(c)?.clone()?)))
            .collect();
    }
    Ok(match decision {
        Decision::NotApplicable => headerless_scope(question, &tables, &boundary.version_ids)
            .map_or(Route::Prose, Route::Unsupported),
        Decision::Clarify(text) => Route::Clarify {
            text: ask_back(&text, &tables),
            text_may_answer,
        },
        Decision::Unsupported(text) => Route::Unsupported(text),
        Decision::Choose(_) => Route::Unsupported("no single reading could be chosen".into()),
        Decision::Plan(plan) => match tables
            .into_iter()
            .find(|t| t.info.table_id == plan.table_id)
        {
            Some(table) => Route::Table(Box::new((plan, table))),
            None => Route::Unsupported("the planned table is not available".into()),
        },
    })
}
