//! Routing through `docket_core::plan`: which figure the question asks for over the stored tables inside its boundary, if
//! any. A model may only choose among the readings the planner enumerated.

use docket_core::plan::{accept, decide, shortlist, Decision, Plan};
use docket_core::query::{Boundary, Knowledge, ModelProvider, QueryError, Table};

pub enum Route {
    /// Not a question about figures in these tables: answer from retrieved passages.
    Prose,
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
    boundary: &Boundary,
) -> Result<Route, QueryError> {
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
    Ok(match decision {
        Decision::NotApplicable => Route::Prose,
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
