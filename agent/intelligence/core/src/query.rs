//! The contracts between the parts of a native question: orchestration, knowledge, planning and the model. Pure types
//! and traits only; storage and network live in the crates that implement them.

use std::future::Future;
use std::pin::Pin;

use serde::{Deserialize, Serialize};

/// What the caller asked to search. It narrows the authorized set and can never widen it.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ScopeRequest {
    #[default]
    All,
    Source(String),
    Documents(Vec<String>),
    Folder(String),
}

/// The authorized, current document versions for one question. Only the knowledge layer makes one; every read after it
/// is limited to these versions.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Boundary {
    pub version_ids: Vec<String>,
}

/// One retrieved passage with its stable evidence identity.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Passage {
    pub chunk_id: String,
    pub source_id: String,
    pub version_id: String,
    pub document_id: Option<String>,
    pub source_name: String,
    pub citation_label: String,
    pub text: String,
    pub score: f64,
    pub page: Option<i64>,
    pub section: Option<String>,
}

/// The file behind one version, for resolving the names a question uses.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct DocumentName {
    pub version_id: String,
    pub source_id: String,
    pub content_hash: String,
    pub name: String,
}

/// What storage holds beside a passage's text: the sheet it is from and the unit and scope lines its file states.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct PassageContext {
    pub chunk_id: String,
    pub sheet: Option<String>,
    pub context: Vec<String>,
}

/// Current versions of active sources by how deeply they are indexed.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct IndexCoverage {
    pub ready: u64,
    pub keyword_only: u64,
    /// One of the passages asked about is keyword-only text.
    pub used_provisional: bool,
}

/// What storage records about one version that bears on which of two versions is the newer.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct VersionRecord {
    pub version_id: String,
    pub superseded: bool,
    /// Versions this one is recorded as replacing or amending.
    pub replaces: Vec<String>,
    /// Stored document title and file name.
    pub titles: String,
}

/// A stored table as the planner sees it: no rows.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct TableInfo {
    pub table_id: String,
    pub version_id: String,
    pub source_id: String,
    pub source_name: String,
    pub name: String,
    pub columns: Vec<String>,
    pub row_count: usize,
    /// The words of the rows' printed values (folded to the singular), to choose which tables are worth loading. Held
    /// beside the listing only; never sent anywhere.
    #[serde(skip)]
    pub terms: std::sync::Arc<std::collections::BTreeSet<String>>,
}

/// One row as printed, with the passage that cites it.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Row {
    pub row_id: String,
    pub chunk_id: Option<String>,
    pub cells: Vec<String>,
    /// The passage that cites each cell, in column order (CSV evidence is one passage per cell).
    #[serde(default)]
    pub cell_chunk_ids: Vec<Option<String>>,
}

impl Row {
    /// The passage that cites one cell. A library that records passages per cell never falls back to the row's: a cell
    /// without its own passage cannot be cited.
    pub fn cell_chunk(&self, column: usize) -> Option<&String> {
        if self.cell_chunk_ids.is_empty() {
            self.chunk_id.as_ref()
        } else {
            self.cell_chunk_ids.get(column)?.as_ref()
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Table {
    pub info: TableInfo,
    pub rows: Vec<Row>,
    /// The library vouches that a spreadsheet table states nothing beyond its headings and values that could change what a
    /// figure means: no number format, note, title, merged, hidden or computed cell.
    #[serde(default)]
    pub plain_spreadsheet: bool,
    /// What the library read from the file beyond the printed cells, for the formats whose figures depend on it (PDF, DOCX,
    /// formatted spreadsheets). Without it those tables are not computed over.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub file: Option<FileReading>,
}

/// The library's verdict on one table of a file, and each figure as the file states it.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct FileReading {
    /// Why nothing may be computed from the table.
    pub refused: Option<String>,
    /// The column names are unknown, so the planner reads the table only to tell whether a question is about it.
    #[serde(default)]
    pub headerless: bool,
    /// By row and column: the number and its unit, or why the cell is not a figure that can be trusted.
    pub cells: Vec<Vec<Result<(String, crate::contract::Unit), String>>>,
    /// Rows the file marks as totals in a way the printed words do not show (a sum formula).
    pub total_rows: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum QueryError {
    /// Nothing is indexed, or nothing is inside the boundary.
    NoContent,
    /// A scope or passage outside what is authorized or current.
    Unauthorized,
    /// This build cannot answer this kind of question natively. It is never a reason to guess.
    Unsupported(String),
    Cancelled,
    TimedOut,
    Storage(String),
    Model(String),
}

/// A citation tag of an earlier answer, found again in storage.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Cited {
    /// The id prefix the tag printed.
    pub prefix: String,
    pub version_id: String,
}

/// Several wordings of one question and, where it could be embedded, each wording's vector.
pub type Wording<'w> = (&'w str, Option<&'w [f32]>);

const WORDING_RRF_K: f64 = 60.0;

pub type Pending<'a, T> = Pin<Box<dyn Future<Output = Result<T, QueryError>> + Send + 'a>>;

/// Read-only access to the indexed library.
pub trait Knowledge: Send + Sync {
    fn boundary<'a>(&'a self, scope: &'a ScopeRequest) -> Pending<'a, Boundary>;
    /// Full-text and, when a question vector is given, vector search, fused. Best first.
    fn search<'a>(
        &'a self,
        question: &'a str,
        vector: Option<&'a [f32]>,
        boundary: &'a Boundary,
        limit: usize,
    ) -> Pending<'a, Vec<Passage>>;
    /// Every wording's results fused before the final cut. This default only sees each wording's own top `limit`; a
    /// library that can fuse its candidate pools should override it.
    fn search_queries<'a>(
        &'a self,
        wordings: &'a [Wording<'a>],
        boundary: &'a Boundary,
        limit: usize,
    ) -> Pending<'a, Vec<Passage>> {
        Box::pin(async move {
            let mut ranked: Vec<(Passage, f64)> = vec![];
            for (question, vector) in wordings {
                let found = self.search(question, *vector, boundary, limit).await?;
                if wordings.len() == 1 {
                    return Ok(found);
                }
                for (rank, passage) in found.into_iter().enumerate() {
                    let score = 1.0 / (WORDING_RRF_K + rank as f64);
                    match ranked
                        .iter_mut()
                        .find(|(p, _)| p.chunk_id == passage.chunk_id)
                    {
                        Some(entry) => entry.1 += score,
                        None => ranked.push((passage, score)),
                    }
                }
            }
            ranked.sort_by(|a, b| b.1.total_cmp(&a.1));
            Ok(ranked.into_iter().take(limit).map(|(p, _)| p).collect())
        })
    }
    fn tables<'a>(&'a self, boundary: &'a Boundary) -> Pending<'a, Vec<TableInfo>>;
    fn table<'a>(&'a self, table_id: &'a str, boundary: &'a Boundary) -> Pending<'a, Table>;

    /// The passage that prints each column's heading, in column order, where headings are passages of their own.
    fn headings<'a>(
        &'a self,
        _table_id: &'a str,
        _boundary: &'a Boundary,
    ) -> Pending<'a, Vec<Option<String>>> {
        Box::pin(async { Ok(vec![]) })
    }

    // The reads below only add to what a question sees; a library without them answers from search and tables alone.

    fn names<'a>(&'a self, _boundary: &'a Boundary) -> Pending<'a, Vec<DocumentName>> {
        Box::pin(async { Ok(vec![]) })
    }
    /// File names held by versions that may not be searched (removed, superseded, pending or failed).
    fn unavailable_names(&self) -> Pending<'_, Vec<String>> {
        Box::pin(async { Ok(vec![]) })
    }
    /// The few documents inside the boundary the question most likely means, best first, each as the versions holding
    /// it. Empty when nothing in the question tells one document from the rest.
    fn likely_documents<'a>(
        &'a self,
        _question: &'a str,
        _boundary: &'a Boundary,
    ) -> Pending<'a, Vec<Vec<String>>> {
        Box::pin(async { Ok(vec![]) })
    }
    /// The first passages of every version in the boundary, in position order.
    fn openings<'a>(&'a self, _boundary: &'a Boundary) -> Pending<'a, Vec<Passage>> {
        Box::pin(async { Ok(vec![]) })
    }
    /// The stored sheet and context of these passages, which must be inside the boundary.
    fn passage_context<'a>(
        &'a self,
        _chunk_ids: &'a [String],
        _boundary: &'a Boundary,
    ) -> Pending<'a, Vec<PassageContext>> {
        Box::pin(async { Ok(vec![]) })
    }
    /// How much of the library is indexed; `None` when nothing is keyword-only.
    fn index_coverage<'a>(&'a self, _cited: &'a [String]) -> Pending<'a, Option<IndexCoverage>> {
        Box::pin(async { Ok(None) })
    }
    /// Stored version order of these versions, which must already be authorized.
    fn version_records<'a>(
        &'a self,
        _version_ids: &'a [String],
    ) -> Pending<'a, Vec<VersionRecord>> {
        Box::pin(async { Ok(vec![]) })
    }
    /// The version behind each citation tag's id prefix, whether or not it may still be read: the caller checks that
    /// against its boundary. A prefix that matches no passage, or passages of several versions, is left out.
    fn cited_versions<'a>(&'a self, _prefixes: &'a [String]) -> Pending<'a, Vec<Cited>> {
        Box::pin(async { Ok(vec![]) })
    }
    /// `(amending version, amended version)` among the links recorded for these authorized versions. An amendment does
    /// not replace what it amends.
    fn amendments<'a>(&'a self, _version_ids: &'a [String]) -> Pending<'a, Vec<(String, String)>> {
        Box::pin(async { Ok(vec![]) })
    }
    /// For each of these passages that stops inside a sentence, the passage that follows it in the same version, inside
    /// the boundary: `(chunk id it follows, next passage)`.
    fn continuations<'a>(
        &'a self,
        _chunk_ids: &'a [String],
        _boundary: &'a Boundary,
    ) -> Pending<'a, Vec<(String, Passage)>> {
        Box::pin(async { Ok(vec![]) })
    }
    /// `(version id, caveat)` for each of these authorized versions whose original file is no longer the indexed one.
    fn original_notes<'a>(
        &'a self,
        _version_ids: &'a [String],
    ) -> Pending<'a, Vec<(String, String)>> {
        Box::pin(async { Ok(vec![]) })
    }
    /// Passages holding these words next to each other, best first.
    fn phrase<'a>(
        &'a self,
        _phrase: &'a str,
        _boundary: &'a Boundary,
        _limit: usize,
    ) -> Pending<'a, Vec<Passage>> {
        Box::pin(async { Ok(vec![]) })
    }
}

#[derive(Debug, Clone, Default)]
pub struct Generation {
    pub system: String,
    pub prompt: String,
    /// A JSON schema the reply must follow, when a structured reply is wanted.
    pub schema: Option<serde_json::Value>,
    pub max_tokens: u32,
}

/// The configured model endpoint. Cancellation and deadlines are the caller's: it drops the future.
pub trait ModelProvider: Send + Sync {
    fn embed<'a>(&'a self, text: &'a str) -> Pending<'a, Vec<f32>>;
    fn generate<'a>(&'a self, request: &'a Generation) -> Pending<'a, String>;
}
