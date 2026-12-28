//! Questions answered by the daemon itself: no Python worker is asked anything. `DOCKET_QUERY_EXECUTION` chooses the path;
//! `python` (the default) leaves `query.ask` with the worker.
//!
//! | module | what it does |
//! |---|---|
//! | `request` | the request as `query.ask` accepts it |
//! | `run` | one question's lifecycle: cancellation, deadline, progress |
//! | `context` | history for reference resolution only; the authorized boundary of this turn |
//! | `intent` | whether the wording asks for a lookup or an investigation, without a model call |
//! | `investigate` | bounded further searches for a comparison, "why" or "list all" question |
//! | `discussed` | "that policy", "the newer one": the document an earlier turn was about, readable now |
//! | `contradiction` | another document words the same statement with another figure: both quoted and cited |
//! | `referent` | an answer whose subject names several rows of its cited table asks which |
//! | `library` | the indexed library (`docket-knowledge`), opened per call |
//! | `retrieve` | hybrid search inside the boundary |
//! | `planner` | routing through `docket_core::plan`: prose, a table figure, clarification or unsupported |
//! | `prose` | prompt, generation, publication |
//! | `structured` | exact execution of a planned operation and its citations |
//! | `turn` | what one turn learns about its own shortfalls; the opt-in diagnostic trace |
//! | `publish` | the fail-closed checks on a generated draft |
//! | `respond` | the reply in the worker's `query.ask` shape |
//! | `model` | `ModelProvider` over the daemon's Ollama clients |

pub mod context;
pub mod contradiction;
pub mod discussed;
pub mod documents;
pub mod intent;
pub mod investigate;
pub mod library;
pub mod model;
pub mod planner;
pub mod prose;
pub mod publish;
pub mod referent;
pub mod request;
pub mod respond;
pub mod retrieve;
pub mod run;
pub mod stated_total;
mod structured;
pub mod turn;

#[cfg(test)]
mod context_parity;
#[cfg(test)]
pub(crate) mod fakes;
#[cfg(test)]
mod flow_tests;
#[cfg(test)]
mod focus_tests;
#[cfg(test)]
mod shortfall_tests;
#[cfg(test)]
mod tests;

use docket_core::query::{Knowledge, ModelProvider};
use std::sync::Arc;

pub const EXECUTION_ENV: &str = "DOCKET_QUERY_EXECUTION";

/// The library is searched before the route is settled. On unless set to `off`.
pub const SEARCH_FIRST_ENV: &str = "DOCKET_SEARCH_FIRST";

pub fn search_first() -> bool {
    std::env::var(SEARCH_FIRST_ENV).map_or(true, |v| v != "off")
}

/// The documents the question most likely means are searched on their own too. Off unless set to `on`.
pub const DOCUMENT_FIRST_ENV: &str = "DOCKET_DOCUMENT_FIRST";

pub fn document_first() -> bool {
    std::env::var(DOCUMENT_FIRST_ENV).is_ok_and(|v| v == "on")
}

pub use publish::unverified::{enabled as unverified_calc, ENV as UNVERIFIED_CALC_ENV};

/// The parts of a native question.
#[derive(Clone)]
pub struct NativeQuery {
    /// `None` until a library is connected: every question then says it is unsupported.
    pub knowledge: Option<Arc<dyn Knowledge>>,
    pub model: Arc<dyn ModelProvider>,
    /// See [`SEARCH_FIRST_ENV`].
    pub search_first: bool,
    /// See [`DOCUMENT_FIRST_ENV`].
    pub document_first: bool,
    /// See [`UNVERIFIED_CALC_ENV`].
    pub unverified_calc: bool,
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

/// The library is only ever the one named by `DOCKET_DATA_DIR`: the native path has no default location of its own.
fn native_from_env() -> Result<NativeQuery, String> {
    let data_dir = std::env::var_os("DOCKET_DATA_DIR")
        .filter(|v| !v.is_empty())
        .ok_or("DOCKET_DATA_DIR must name the library for native questions")?;
    let model = model::OllamaProvider::from_env()?;
    let settings = library::Settings::from_vars(
        |name| std::env::var(name).ok().filter(|v| !v.trim().is_empty()),
        model.embed_model(),
    )?;
    Ok(NativeQuery {
        knowledge: Some(Arc::new(library::OnDemandLibrary::with(
            data_dir.into(),
            settings,
        ))),
        model: Arc::new(model),
        search_first: search_first(),
        document_first: document_first(),
        unverified_calc: unverified_calc(),
    })
}
