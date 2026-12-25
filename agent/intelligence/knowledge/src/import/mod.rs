//! Native import of plain text, Markdown, CSV, Excel and PowerPoint files into the library the Python package writes.
//! Text files are read here (a port of `documents/parsing/text_family.py` with Python's `csv` sniffing), Excel and
//! PowerPoint by `office`; the records and the writing are ports of `documents/structure` and
//! `documents/ingestion/pipeline.py`.
//!
//! Every doubt is an [`Unsure`]: the caller then leaves the whole import to the Python importer.

mod csv;
mod office;
mod pyjson;
mod store;
mod structure;
mod text;
mod tokens;

pub use office::OfficeSettings;
pub use store::{Failed, Indexed, Store, Version, NO_TEXT};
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
