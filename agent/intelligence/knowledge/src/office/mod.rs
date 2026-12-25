//! Parsing and chunking of Excel and PowerPoint files as the Python importer does it: the file's bytes in, the units,
//! chunks, locators and table record out. Pure: nothing is read from disk, written or looked up.
//!
//! The reference is `documents/parsing/{xlsx,pptx}_*.py` with `structure_tabular.py`, at the default settings. Anything
//! unsupported or doubtful is [`Outcome::SendToPython`]; a partial reading is never returned. Word files are always
//! sent to Python: it reads them with Docling, whose document model and Markdown export are not reproduced here.

mod package;
mod pptx;
mod text;
mod xlsx;
mod xlsx_chunks;
mod xlsx_layout;

use serde_json::{json, Value};

use crate::tokens::EmbeddingTokenizer;

pub(crate) use text::heuristic;

/// The parser identity the Python importer stamps (the installed library versions its recipes are made from).
pub const XLSX_PARSER: (&str, &str) = ("openpyxl", "3.1.5");
pub const PPTX_PARSER: (&str, &str) = ("python-pptx", "1.0.2");

/// Why a file is left to the Python importer.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Refusal(pub String);

pub(crate) fn refuse(reason: impl Into<String>) -> Refusal {
    Refusal(reason.into())
}

/// How chunk sizes are counted. Python uses the embedding model's tokenizer ([`crate::tokens`]).
#[derive(Clone, Copy)]
pub enum Counter<'a> {
    /// No tokenizer: a unit that certainly fits under the cap is emitted; a longer one refuses the file.
    Bounded,
    /// An over-estimate from the characters, Python's fallback when it has no tokenizer.
    Heuristic,
    /// The embedding tokenizer itself.
    Exact(&'a EmbeddingTokenizer),
}

impl<'a> Counter<'a> {
    /// What the Python setting `embed_tokenizer` gives: `tokenizer` is [`EmbeddingTokenizer::cached`] of that setting.
    /// Without it a unit that might need splitting is left to Python.
    pub fn of(setting: &str, tokenizer: Option<&'a EmbeddingTokenizer>) -> Self {
        match tokenizer {
            _ if setting == "heuristic" => Counter::Heuristic,
            Some(tokenizer) => Counter::Exact(tokenizer),
            None => Counter::Bounded,
        }
    }
}

#[derive(Clone, Copy)]
pub struct Options<'a> {
    pub max_tokens: usize,
    pub counter: Counter<'a>,
    /// `xlsx_period_context_enabled` (default on).
    pub period_context: bool,
    /// `heading_recovery` or `spreadsheet_section_evidence` (both default off): not reproduced, so a workbook is refused.
    pub experimental_headings: bool,
}

impl Default for Options<'_> {
    fn default() -> Self {
        Self {
            max_tokens: 512,
            counter: Counter::Bounded,
            period_context: true,
            experimental_headings: false,
        }
    }
}

/// `EvidenceUnitDraft`; `page_start`, `page_end` and the heading path are always empty for these formats.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Unit {
    pub unit_index: usize,
    pub heading: String,
    pub text: String,
    pub content_hash: String,
    pub unit_kind: &'static str,
    /// Byte for byte Python's `json.dumps(locator, sort_keys=True)`.
    pub locator_json: String,
}

/// `ChunkDraft`; `provenance` is always `extracted`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Chunk {
    pub evidence_unit_index: usize,
    pub ordinal: usize,
    pub heading: String,
    pub text: String,
    pub content_hash: String,
    pub provenance: &'static str,
}

/// The fields of the chunk recipe (`recipes.py`), from which the recipe id is computed.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Recipe {
    pub chunk_size: usize,
    pub overlap: usize,
    pub splitter: String,
    pub parser_name: &'static str,
    pub parser_version: &'static str,
}

impl Recipe {
    /// `compute_recipe_id`.
    pub fn id(&self) -> String {
        let payload = text::json_dumps(&json!({
            "chunk_size": self.chunk_size, "overlap": self.overlap, "splitter": self.splitter,
            "parser_name": self.parser_name, "parser_version": self.parser_version,
        }));
        format!("rcp_{}", &text::sha256_hex(&payload)[..24])
    }
}

#[derive(Debug)]
pub struct Parsed {
    pub recipe: Recipe,
    pub units: Vec<Unit>,
    pub chunks: Vec<Chunk>,
    /// Workbooks only: the body `extract_workbook` returns (`blocks`, `sections`, `tables`), before the ids and passage
    /// links that need the evidence version.
    pub structure: Option<Value>,
}

#[derive(Debug)]
pub enum Outcome {
    Parsed(Parsed),
    SendToPython(Refusal),
}

/// `file_name` is the name the importer sees: it picks the format and, for workbooks, supplies fiscal-year context.
pub fn parse(file_name: &str, bytes: &[u8], options: &Options) -> Outcome {
    let extension = crate::pyfmt::extension(crate::pyfmt::basename(file_name)).to_ascii_lowercase();
    let result = match extension.as_str() {
        "xlsx" => xlsx::parse(file_name, bytes, options),
        "pptx" => pptx::parse(bytes, options),
        "docx" => Err(refuse("Word files are read by Docling in Python")),
        _ => Err(refuse("not an .xlsx or .pptx file")),
    };
    match result {
        Ok(parsed) => Outcome::Parsed(parsed),
        Err(reason) => Outcome::SendToPython(reason),
    }
}
