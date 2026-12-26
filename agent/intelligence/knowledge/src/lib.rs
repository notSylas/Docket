//! Native access to the indexed library: authorization, evidence, tables, retrieval and document removal.
//!
//! The library is the one the Python package writes (`docket.sqlite3`, `lancedb/`, `evidence_store/`). Reading changes
//! nothing; removal writes under the library's one writer lock. Nothing here creates, migrates or rebuilds a library. [`Library`] implements [`docket_core::query::Knowledge`].

mod analysis;
mod citation_read;
mod create;
mod documents;
mod eligibility;
mod evidence;
mod expand;
mod failure_text;
mod fts;
mod fusion;
pub mod import;
mod library;
mod listing;
mod location;
mod names;
pub mod naming;
pub mod office;
mod originals;
mod paths;
mod pdf_check;
mod pdf_helper;
mod pdfium;
mod pyfmt;
mod reading;
mod recovery;
pub mod references;
mod removal;
mod scope;
mod source_list;
mod storage;
mod table_index;
mod tables;
pub mod tokens;
mod unit_notes;
mod vectors;
mod writer_lock;

pub use analysis::{analyze_documents, Analysis};
pub use citation_read::{read_citation, CitationRead};
pub use create::{create_library, library_is_new};
pub use eligibility::document_id;
pub use fts::{embedding_text, match_expression};
pub use fusion::reciprocal_rank_fusion;
pub use library::{Library, Options};
pub use listing::{list_documents, DocumentQuery};
pub use pdf_check::check_pdf_pages;
pub use pdf_helper::{run as pdf_helper_main, use_program as use_pdf_helper};
pub use recovery::{native_read_blocker, recovery_needed};
pub use removal::{finish_removals, remove_document, remove_document_with, Removal, Step};
pub use source_list::list_sources;
pub use vectors::{vector_table_dimension, IndexSpace};
pub use writer_lock::{lock_library, WriterGuard, WRITER_WAIT};
