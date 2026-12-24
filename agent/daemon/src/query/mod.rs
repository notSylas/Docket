//! Questions answered by the daemon itself: no Python worker is asked anything. `DOCKET_QUERY_EXECUTION` chooses the path;
//! `python` (the default) leaves `query.ask` with the worker.
//!
//! | module | what it does |
//! |---|---|
//! | `request` | the request as `query.ask` accepts it |
//! | `run` | one question's lifecycle: cancellation, deadline, progress |
//! | `context` | history for reference resolution only; the authorized boundary of this turn |
//! | `retrieve` | hybrid search inside the boundary |
//! | `planner` | the seam to the semantic planner: prose, execution, clarification or unsupported |
//! | `prose` | prompt, generation, publication |
//! | `structured` | evidence binding and exact execution of a planned operation |
//! | `publish` | the fail-closed checks on a generated draft |
//! | `respond` | the reply in the worker's `query.ask` shape |
//! | `model` | `ModelProvider` over the daemon's Ollama clients |

pub mod context;
pub mod model;
pub mod planner;
pub mod prose;
pub mod publish;
pub mod request;
pub mod respond;
pub mod retrieve;
pub mod run;
pub mod structured;

#[cfg(test)]
pub(crate) mod fakes;
#[cfg(test)]
mod tests;

use docket_core::query::{Knowledge, ModelProvider};
use std::sync::Arc;

pub const EXECUTION_ENV: &str = "DOCKET_QUERY_EXECUTION";

/// The parts of a native question.
#[derive(Clone)]
pub struct NativeQuery {
    /// `None` until a library is connected: every question then says it is unsupported.
    pub knowledge: Option<Arc<dyn Knowledge>>,
    pub model: Arc<dyn ModelProvider>,
    pub planner: Arc<dyn planner::Planner>,
}

#[derive(Clone)]
pub enum QueryExecution {
    Python,
    Native(Box<NativeQuery>),
    /// A setting this build cannot honour: every question fails with the reason, on neither path.
    Misconfigured(String),
}

impl QueryExecution {
    pub fn from_env() -> Self {
        match std::env::var(EXECUTION_ENV).ok().as_deref().map(str::trim) {
            None | Some("") | Some("python") => Self::Python,
            Some("rust") => match native_from_env() {
                Ok(native) => Self::Native(Box::new(native)),
                Err(reason) => Self::Misconfigured(reason),
            },
            Some(_) => Self::Misconfigured(format!("{EXECUTION_ENV} must be python or rust")),
        }
    }
}

/// The one place the integrator connects the knowledge layer (`docket-knowledge`) and the planner (`docket_core::plan`).
fn native_from_env() -> Result<NativeQuery, String> {
    Ok(NativeQuery {
        knowledge: None,
        model: Arc::new(model::OllamaProvider::from_env()?),
        planner: Arc::new(planner::ProseOnly),
    })
}
