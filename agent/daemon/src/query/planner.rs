//! The seam to the semantic planner. A planner only says what to do; `structured` re-reads every table it names inside the
//! boundary, checks each operand against its cell and runs the arithmetic in `docket_core`.

use docket_core::contract::ExecutionRequest;
use docket_core::query::{Boundary, Knowledge, ModelProvider, Pending, TableInfo};

pub struct PlanInput<'a> {
    pub question: &'a str,
    /// The follow-up reworded as a standalone query, when history gave one. Never evidence.
    pub standalone: Option<&'a str>,
    pub follow_up: bool,
    /// The stored tables inside the boundary, without rows.
    pub tables: &'a [TableInfo],
    pub boundary: &'a Boundary,
    pub knowledge: &'a dyn Knowledge,
    pub model: &'a dyn ModelProvider,
}

pub struct PlannedExecution {
    /// `constraints.authorized_versions` is replaced by the boundary's. Each operand's evidence names its `table_id` and
    /// `row_id` (and `column_id`, the column name, when known).
    pub request: ExecutionRequest,
    pub table_ids: Vec<String>,
}

pub enum Plan {
    /// Answer from retrieved passages.
    Prose,
    Execute(Box<PlannedExecution>),
    /// The question has several readings; the text asks which.
    Clarify(String),
    Unsupported(String),
}

pub trait Planner: Send + Sync {
    fn plan<'a>(&'a self, input: PlanInput<'a>) -> Pending<'a, Plan>;
}

/// Until a planner is connected: prose only, and a calculation over stored tables says it is unsupported.
pub struct ProseOnly;

impl Planner for ProseOnly {
    fn plan<'a>(&'a self, input: PlanInput<'a>) -> Pending<'a, Plan> {
        let calculation = super::publish::text::is_match(
            super::publish::text::re!(
                r"(?i)\b(?:total|sum|average|mean|highest|lowest|largest|smallest|maximum|minimum|how many|count|difference|percent\w*|ratio)\b"
            ),
            input.question,
        );
        let plan = if calculation && !input.tables.is_empty() {
            Plan::Unsupported(
                "calculations over tables need the native planner, which is not connected".into(),
            )
        } else {
            Plan::Prose
        };
        Box::pin(async move { Ok(plan) })
    }
}
