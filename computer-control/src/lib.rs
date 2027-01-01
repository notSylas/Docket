//! Permission-controlled computer-use foundation (Stage 6A). Mock-only: no real desktop, no input injection.
//!
//! Flow: a planner proposes an `ActionBatch` bound to a `Snapshot`; `validate` judges the whole batch before anything
//! runs; `execute` re-observes and re-validates each target immediately before each input, verifies the declared
//! post-condition, and stops on the first mismatch. Every uncertain case fails closed.
pub mod atspi_shape;
pub mod contract;
pub mod exec;
#[cfg(target_os = "linux")]
pub mod linux_atspi;
#[cfg(not(target_os = "linux"))]
#[path = "atspi_unavailable.rs"]
pub mod linux_atspi;
pub mod mock;
pub mod validate;

pub use contract::*;
pub use exec::{execute, Backend, BackendError, CancelToken, Outcome, Report, StepLog};
pub use validate::{validate, Context, Verdict};
