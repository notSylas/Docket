//! Read-only native access to the indexed library: authorization, evidence, tables and retrieval.
//!
//! The library is the one the Python package writes (`docket.sqlite3`, `lancedb/`, `evidence_store/`). Nothing here
//! creates, migrates, compacts or rebuilds any of it. [`Library`] implements [`docket_core::query::Knowledge`].

mod analysis;
mod citation_read;
mod eligibility;
mod evidence;
mod expand;
mod failure_text;
mod fts;
mod fusion;
mod library;
mod listing;
mod location;
mod names;
pub mod naming;
mod originals;
mod paths;
mod pyfmt;
mod recovery;
pub mod references;
mod scope;
mod source_list;
mod storage;
mod tables;
mod vectors;

pub use analysis::{analyze_documents, Analysis};
pub use citation_read::{read_citation, CitationRead};
pub use eligibility::document_id;
pub use fts::{embedding_text, match_expression};
pub use fusion::reciprocal_rank_fusion;
pub use library::{Library, Options};
pub use listing::{list_documents, DocumentQuery};
pub use recovery::{native_read_blocker, recovery_needed};
pub use source_list::list_sources;
pub use vectors::IndexSpace;
