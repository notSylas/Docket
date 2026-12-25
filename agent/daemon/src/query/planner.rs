//! Routing through `docket_core::plan`: which figure the question asks for over the stored tables inside its boundary, if
//! any. A model may only choose among the readings the planner enumerated.

use super::context::Focus;
use super::retrieve;
use docket_core::plan::{accept, decide, headerless_scope, shortlist, text_need, Decision, Plan};
use docket_core::query::{Knowledge, ModelProvider, Passage, QueryError, Table};

pub enum Route {
    /// Not a question about figures in these tables: answer from retrieved passages.
    Prose,
    /// The tables leave part of the question unexplained and retrieved text states it: answer from these passages only,
    /// so that no table cell reaches the model.
    Text(Vec<Passage>),
    Table(Box<(Plan, Table)>),
    /// The question has several readings; the text asks which.
    Clarify(String),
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

/// `standalone` is a follow-up reworded by the model from history. It never chooses the figure: when it reads differently
/// from the question the person wrote, they are asked to say what they mean.
pub async fn route(
    knowledge: &dyn Knowledge,
    model: &dyn ModelProvider,
    question: &str,
    standalone: Option<&str>,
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
    // a question the tables cannot fully read may be one the text answers
    if matches!(decision, Decision::Clarify(_) | Decision::Choose(_)) {
        if let Some(need) = text_need(question, &tables) {
            let found = retrieve::search(knowledge, model, question, standalone, focus).await?;
            if let Some(passages) = found.and_then(|found| need.met_by(&found)) {
                return Ok(Route::Text(passages));
            }
        }
    }
    if let Some(reworded) = standalone {
        if !agree(&decision, &decide(reworded, &tables)) {
            decision = Decision::Clarify(
                "name the column, the rows and the period you mean in the question itself".into(),
            );
        }
    }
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
        Decision::Clarify(text) => Route::Clarify(text),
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
