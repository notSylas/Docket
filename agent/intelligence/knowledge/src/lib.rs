//! Read-only native access to the indexed library: authorization, evidence, tables and retrieval.
//!
//! The library is the one the Python package writes (`docket.sqlite3`, `lancedb/`, `evidence_store/`). Nothing here
//! creates, migrates, compacts or rebuilds any of it. [`Library`] implements [`docket_core::query::Knowledge`].

mod eligibility;
mod evidence;
mod expand;
mod fts;
mod fusion;
mod library;
mod location;
mod names;
pub mod naming;
mod paths;
pub mod references;
mod scope;
mod storage;
mod tables;
mod vectors;

pub use eligibility::document_id;
pub use fts::{embedding_text, match_expression};
pub use fusion::reciprocal_rank_fusion;
pub use library::{Library, Options};
pub use vectors::IndexSpace;
