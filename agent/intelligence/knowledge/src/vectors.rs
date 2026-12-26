//! The vector leg over the LanceDB table Python writes (a Lance dataset), with the same prefilter, over-fetch and exact eligibility check
//! as `knowledge/retrieval/hybrid.py`. The table is opened per question and only read.

use std::collections::{BTreeSet, HashMap};
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
use std::sync::{LazyLock, Mutex, PoisonError};

use arrow_array::{Array, Float32Array, RecordBatch, StringArray};
use docket_core::query::QueryError;
use futures_util::TryStreamExt;
use lance::Dataset;

use crate::storage::{storage, Result};

const OVERFETCH: usize = 3;
const WIDEN: usize = 4;
const MAX_ROUNDS: usize = 3;
const MAX_SOURCES_IN_FILTER: usize = 256;

/// The embedding model the index was built with, from `index_manifest.json`.
#[derive(Debug, Clone, PartialEq, Eq, serde::Deserialize)]
pub struct IndexSpace {
    pub embed_model: String,
    pub embed_dimension: usize,
}

pub(crate) fn index_space(data_dir: &Path) -> Result<Option<IndexSpace>> {
    match std::fs::read_to_string(data_dir.join("index_manifest.json")) {
        Ok(text) => serde_json::from_str(&text)
            .map(Some)
            .map_err(|_| storage("the index manifest is unreadable")),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(storage(format!("index manifest: {e}"))),
    }
}

/// The vector length of one table Python wrote (`chunks`, `pages`); only read. Used to check a library snapshot.
pub async fn vector_table_dimension(data_dir: &Path, table: &str) -> Result<u64> {
    let directory = data_dir.join("lancedb").join(format!("{table}.lance"));
    let uri = directory
        .to_str()
        .ok_or_else(|| storage("the data folder path is not UTF-8"))?;
    let dataset = Dataset::open(uri).await.map_err(storage)?;
    match dataset.schema().field("vector").map(|f| f.data_type()) {
        Some(arrow_schema::DataType::FixedSizeList(_, size)) => Ok(size as u64),
        _ => Err(storage("the table has no fixed-size vector column")),
    }
}

/// Open datasets by folder, with the folder's inode so that a rebuilt table is opened afresh.
static DATASETS: LazyLock<Mutex<HashMap<PathBuf, (u64, Dataset)>>> = LazyLock::new(Mutex::default);
const DATASETS_KEPT: usize = 4;

/// The dataset as of its latest committed version. A handle already open keeps its metadata and index caches.
async fn latest(directory: &Path, uri: &str) -> Result<Dataset> {
    let inode = std::fs::metadata(directory).map_err(storage)?.ino();
    let kept = || DATASETS.lock().unwrap_or_else(PoisonError::into_inner);
    let held = kept()
        .get(directory)
        .filter(|(then, _)| *then == inode)
        .map(|(_, d)| d.clone());
    let refreshed = match held {
        Some(mut dataset) => dataset.checkout_latest().await.ok().map(|()| dataset),
        None => None,
    };
    let dataset = match refreshed {
        Some(dataset) => dataset,
        None => Dataset::open(uri).await.map_err(storage)?,
    };
    let mut all = kept();
    if all.len() >= DATASETS_KEPT && !all.contains_key(directory) {
        all.clear();
    }
    all.insert(directory.to_path_buf(), (inode, dataset.clone()));
    Ok(dataset)
}

/// `None` when nothing has been embedded yet.
pub(crate) async fn open(data_dir: &Path) -> Result<Option<Dataset>> {
    let directory = data_dir.join("lancedb").join("chunks.lance");
    if !directory.is_dir() {
        return Ok(None);
    }
    let uri = directory
        .to_str()
        .ok_or_else(|| storage("the data folder path is not UTF-8"))?;
    let dataset = latest(&directory, uri).await?;
    if dataset.schema().field("evidence_version_id").is_none() {
        // Python upgrades such a table when it next opens it; a read-only layer must not.
        return Err(QueryError::Unsupported(
            "the vector index predates version filtering".into(),
        ));
    }
    Ok(Some(dataset))
}

fn quoted_list<'a>(values: impl IntoIterator<Item = &'a str>) -> String {
    values
        .into_iter()
        .map(|v| format!("'{}'", v.replace('\'', "''")))
        .collect::<Vec<_>>()
        .join(", ")
}

#[derive(Clone, Copy)]
pub(crate) struct Search<'a> {
    pub dataset: &'a Dataset,
    pub vector: &'a [f32],
    pub limit: usize,
    pub nprobes: usize,
    pub refine_factor: u32,
    pub active_sources: &'a [String],
    pub all_sources_active: bool,
    /// Versions the question is narrowed to; `None` for no narrowing.
    pub scope: Option<&'a BTreeSet<&'a str>>,
    /// Versions that may be served at all (READY, active source).
    pub ready: &'a BTreeSet<&'a str>,
}

struct Hit {
    chunk_id: String,
    version_id: Option<String>,
}

impl Search<'_> {
    /// [`Search::run`], once more on the latest version when the one opened could no longer be read: an import may
    /// have compacted the table and dropped the files of an old version while it was being searched.
    pub async fn run_current(&self, data_dir: &Path) -> Result<Vec<String>> {
        match self.run().await {
            Err(QueryError::Storage(_)) => match open(data_dir).await? {
                Some(dataset) => {
                    Search {
                        dataset: &dataset,
                        ..*self
                    }
                    .run()
                    .await
                }
                None => Ok(Vec::new()),
            },
            other => other,
        }
    }

    /// Chunk ids by distance, nearest first; every one belongs to a servable version inside the scope.
    pub async fn run(&self) -> Result<Vec<String>> {
        if self.active_sources.is_empty() || self.scope.is_some_and(BTreeSet::is_empty) {
            return Ok(Vec::new());
        }
        let mut filters = Vec::new();
        if !self.all_sources_active && self.active_sources.len() <= MAX_SOURCES_IN_FILTER {
            filters.push(format!(
                "source_id IN ({})",
                quoted_list(self.active_sources.iter().map(String::as_str))
            ));
        }
        if let Some(scope) = self.scope {
            filters.push(format!(
                "evidence_version_id IN ({})",
                quoted_list(scope.iter().copied())
            ));
        }
        let filter = (!filters.is_empty()).then(|| filters.join(" AND "));
        let mut fetch = self.limit.max(1) * OVERFETCH;
        for _ in 0..MAX_ROUNDS {
            let hits = self.nearest(filter.as_deref(), fetch, true).await?;
            // an approximate index can return fewer than it was asked for while eligible rows remain
            let underfilled = hits.len() < fetch;
            let good: Vec<String> = self.permitted(hits);
            if good.len() >= self.limit {
                return Ok(good.into_iter().take(self.limit).collect());
            }
            if underfilled {
                break;
            }
            fetch *= WIDEN;
        }
        // Exact fallback: every servable version in the prefilter.
        let versions: Vec<&str> = self
            .ready
            .iter()
            .copied()
            .filter(|v| self.scope.is_none_or(|s| s.contains(v)))
            .collect();
        if versions.is_empty() {
            return Ok(Vec::new());
        }
        let filter = format!("evidence_version_id IN ({})", quoted_list(versions));
        let hits = self.nearest(Some(&filter), self.limit, false).await?;
        Ok(self.permitted(hits))
    }

    fn permitted(&self, hits: Vec<Hit>) -> Vec<String> {
        hits.into_iter()
            .filter(|h| {
                h.version_id.as_deref().is_some_and(|v| {
                    self.ready.contains(v) && self.scope.is_none_or(|s| s.contains(v))
                })
            })
            .map(|h| h.chunk_id)
            .collect()
    }

    async fn nearest(&self, filter: Option<&str>, limit: usize, tuned: bool) -> Result<Vec<Hit>> {
        let question = Float32Array::from(self.vector.to_vec());
        let mut scan = self.dataset.scan();
        scan.nearest("vector", &question, limit).map_err(storage)?;
        if tuned {
            scan.nprobes(self.nprobes).refine(self.refine_factor);
        } else {
            // the fallback compares every permitted row; the approximate index is not consulted
            scan.use_index(false);
        }
        if let Some(filter) = filter {
            scan.filter(filter).map_err(storage)?;
            scan.prefilter(true);
        }
        scan.project(&["chunk_id", "evidence_version_id", "_distance"])
            .map_err(storage)?;
        let batches: Vec<RecordBatch> = scan
            .try_into_stream()
            .await
            .map_err(storage)?
            .try_collect()
            .await
            .map_err(storage)?;
        let mut hits = Vec::new();
        for batch in &batches {
            let column = |name: &str| {
                batch
                    .column_by_name(name)
                    .and_then(|c| c.as_any().downcast_ref::<StringArray>())
                    .ok_or_else(|| storage(format!("the vector table's {name} column is not text")))
            };
            let (ids, versions) = (column("chunk_id")?, column("evidence_version_id")?);
            hits.extend((0..batch.num_rows()).map(|row| Hit {
                chunk_id: ids.value(row).to_string(),
                version_id: (!versions.is_null(row)).then(|| versions.value(row).to_string()),
            }));
        }
        Ok(hits)
    }
}
