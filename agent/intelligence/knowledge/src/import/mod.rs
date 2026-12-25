//! Native import of plain text, Markdown and CSV files into the library the Python package writes. The parsing is a
//! port of `documents/parsing/text_family.py` (with `tokens.py`, Python's `csv` sniffing and the CSV structure record)
//! and the writing one of `documents/ingestion/pipeline.py`.
//!
//! Every doubt is an [`Unsure`]: the caller then leaves the whole import to the Python importer.

mod csv;
mod pyjson;
mod store;
mod structure;
mod text;
mod tokens;

pub use store::{Failed, Indexed, Store, Version};
pub use text::{is_binary, prepare, Kind, Prepared};
pub use tokens::Counter;

/// Why the Python importer has to do the work. The reason is a fixed code, never document content.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Unsure(pub &'static str);

/// The text to embed for each chunk of a file stored as `file_name`.
pub fn index_texts(file_name: &str, prepared: &Prepared) -> Vec<String> {
    store::index_texts(file_name, prepared)
}

/// The content hash a file's version is recorded under.
pub fn content_hash(bytes: &[u8]) -> String {
    text::sha256_hex(bytes)
}
