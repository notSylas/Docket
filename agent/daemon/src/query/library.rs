//! The indexed library, opened for each call: the daemon starts before anything is imported and keeps running while the
//! Python import process writes, so there is no moment at start-up at which to open it once. Until a database exists every
//! call reports that there is no content.

use super::turn;
use docket_core::query::{
    Boundary, Cited, DocumentName, IndexCoverage, Knowledge, Passage, PassageContext, Pending,
    QueryError, ScopeRequest, Table, TableInfo, VersionRecord, Wording,
};
use docket_knowledge::{Library, Options};
use std::path::PathBuf;

/// The retrieval settings of the Python package that the native library honours.
#[derive(Debug, Clone, Default)]
pub struct Settings {
    pub options: Options,
    /// Page-image search is switched on; this engine has none and each reply says so.
    pub visual_index: bool,
}

impl Settings {
    /// `DOCKET_RETRIEVAL_POOL_K`, `DOCKET_EXPLICIT_SOURCE_RESOLUTION`, `DOCKET_PDF_TABLE_CAPTION_CONTEXT`,
    /// `DOCKET_ANN_NPROBES`, `DOCKET_ANN_REFINE_FACTOR` and `DOCKET_VISUAL_INDEX_ENABLED`. A value that cannot be
    /// read is refused, not replaced by the default.
    pub fn from_vars(
        var: impl Fn(&str) -> Option<String>,
        embed_model: &str,
    ) -> Result<Self, String> {
        let flag = |name: &str, default: bool| match var(name) {
            Some(v) => crate::inference::boolean(&v).ok_or(format!("{name} must be true or false")),
            None => Ok(default),
        };
        let number = |name: &str, default: usize| match var(name) {
            Some(v) => v
                .trim()
                .parse()
                .ok()
                .filter(|n| (1..=10_000).contains(n))
                .ok_or(format!("{name} must be a number from 1 to 10000")),
            None => Ok(default),
        };
        let mut options = Options::default();
        options.pool_k = match var("DOCKET_RETRIEVAL_POOL_K") {
            Some(v) if matches!(v.trim().to_lowercase().as_str(), "none" | "null") => None,
            Some(_) => Some(number("DOCKET_RETRIEVAL_POOL_K", 0)?),
            None => options.pool_k,
        };
        options.named_tables = flag("DOCKET_EXPLICIT_SOURCE_RESOLUTION", options.named_tables)?;
        options.table_captions = flag("DOCKET_PDF_TABLE_CAPTION_CONTEXT", options.table_captions)?;
        options.ann_nprobes = number("DOCKET_ANN_NPROBES", options.ann_nprobes)?;
        options.ann_refine_factor = number(
            "DOCKET_ANN_REFINE_FACTOR",
            options.ann_refine_factor as usize,
        )? as u32;
        options.embed_model = Some(embed_model.to_string());
        Ok(Self {
            options,
            visual_index: flag("DOCKET_VISUAL_INDEX_ENABLED", false)?,
        })
    }
}

pub struct OnDemandLibrary {
    data_dir: PathBuf,
    settings: Settings,
}

impl OnDemandLibrary {
    pub fn new(data_dir: PathBuf) -> Self {
        Self::with(data_dir, Settings::default())
    }

    pub fn with(data_dir: PathBuf, settings: Settings) -> Self {
        Self { data_dir, settings }
    }

    /// Opening reads the database and probes its schema, so it is done off the async threads.
    async fn open(&self) -> Result<Library, QueryError> {
        let (data_dir, options) = (self.data_dir.clone(), self.settings.options.clone());
        tokio::task::spawn_blocking(move || Library::open_with(data_dir, options))
            .await
            .map_err(|_| QueryError::Storage("the library could not be opened".into()))?
    }
}

impl Knowledge for OnDemandLibrary {
    fn boundary<'a>(&'a self, scope: &'a ScopeRequest) -> Pending<'a, Boundary> {
        Box::pin(async move { self.open().await?.boundary(scope).await })
    }

    fn search<'a>(
        &'a self,
        question: &'a str,
        vector: Option<&'a [f32]>,
        boundary: &'a Boundary,
        limit: usize,
    ) -> Pending<'a, Vec<Passage>> {
        Box::pin(async move {
            self.open()
                .await?
                .search(question, vector, boundary, limit)
                .await
        })
    }

    fn search_queries<'a>(
        &'a self,
        wordings: &'a [Wording<'a>],
        boundary: &'a Boundary,
        limit: usize,
    ) -> Pending<'a, Vec<Passage>> {
        Box::pin(async move {
            if self.settings.visual_index {
                turn::note(|n| n.no_visual_search = true);
            }
            self.open()
                .await?
                .search_queries(wordings, boundary, limit)
                .await
        })
    }

    fn cited_versions<'a>(&'a self, prefixes: &'a [String]) -> Pending<'a, Vec<Cited>> {
        Box::pin(async move { self.open().await?.cited_versions(prefixes).await })
    }

    fn amendments<'a>(&'a self, version_ids: &'a [String]) -> Pending<'a, Vec<(String, String)>> {
        Box::pin(async move { self.open().await?.amendments(version_ids).await })
    }

    fn continuations<'a>(
        &'a self,
        chunk_ids: &'a [String],
        boundary: &'a Boundary,
    ) -> Pending<'a, Vec<(String, Passage)>> {
        Box::pin(async move { self.open().await?.continuations(chunk_ids, boundary).await })
    }

    fn tables<'a>(&'a self, boundary: &'a Boundary) -> Pending<'a, Vec<TableInfo>> {
        Box::pin(async move { self.open().await?.tables(boundary).await })
    }

    fn table<'a>(&'a self, table_id: &'a str, boundary: &'a Boundary) -> Pending<'a, Table> {
        Box::pin(async move { self.open().await?.table(table_id, boundary).await })
    }

    fn headings<'a>(
        &'a self,
        table_id: &'a str,
        boundary: &'a Boundary,
    ) -> Pending<'a, Vec<Option<String>>> {
        Box::pin(async move { self.open().await?.headings(table_id, boundary).await })
    }

    fn names<'a>(&'a self, boundary: &'a Boundary) -> Pending<'a, Vec<DocumentName>> {
        Box::pin(async move { self.open().await?.names(boundary).await })
    }

    fn likely_documents<'a>(
        &'a self,
        question: &'a str,
        boundary: &'a Boundary,
    ) -> Pending<'a, Vec<Vec<String>>> {
        Box::pin(async move {
            self.open()
                .await?
                .likely_documents(question, boundary)
                .await
        })
    }

    fn unavailable_names(&self) -> Pending<'_, Vec<String>> {
        Box::pin(async move { self.open().await?.unavailable_names().await })
    }

    fn passage_context<'a>(
        &'a self,
        chunk_ids: &'a [String],
        boundary: &'a Boundary,
    ) -> Pending<'a, Vec<PassageContext>> {
        Box::pin(async move {
            self.open()
                .await?
                .passage_context(chunk_ids, boundary)
                .await
        })
    }

    fn index_coverage<'a>(&'a self, cited: &'a [String]) -> Pending<'a, Option<IndexCoverage>> {
        Box::pin(async move { self.open().await?.index_coverage(cited).await })
    }

    fn version_records<'a>(&'a self, version_ids: &'a [String]) -> Pending<'a, Vec<VersionRecord>> {
        Box::pin(async move { self.open().await?.version_records(version_ids).await })
    }

    fn original_notes<'a>(
        &'a self,
        version_ids: &'a [String],
    ) -> Pending<'a, Vec<(String, String)>> {
        Box::pin(async move { self.open().await?.original_notes(version_ids).await })
    }

    fn openings<'a>(&'a self, boundary: &'a Boundary) -> Pending<'a, Vec<Passage>> {
        Box::pin(async move { self.open().await?.openings(boundary).await })
    }

    fn phrase<'a>(
        &'a self,
        phrase: &'a str,
        boundary: &'a Boundary,
        limit: usize,
    ) -> Pending<'a, Vec<Passage>> {
        Box::pin(async move { self.open().await?.phrase(phrase, boundary, limit).await })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn retrieval_settings_are_honoured_or_refused() {
        let with = |pairs: &'static [(&'static str, &'static str)]| {
            Settings::from_vars(
                |name| pairs.iter().find(|p| p.0 == name).map(|p| p.1.to_string()),
                "embedder",
            )
        };
        let set = with(&[
            ("DOCKET_RETRIEVAL_POOL_K", "8"),
            ("DOCKET_PDF_TABLE_CAPTION_CONTEXT", "false"),
            ("DOCKET_ANN_NPROBES", "7"),
            ("DOCKET_VISUAL_INDEX_ENABLED", "true"),
        ])
        .unwrap();
        assert_eq!(set.options.pool_k, Some(8));
        assert!(!set.options.table_captions && set.options.named_tables && set.visual_index);
        assert_eq!(set.options.ann_nprobes, 7);
        assert_eq!(set.options.embed_model.as_deref(), Some("embedder"));
        assert_eq!(with(&[]).unwrap().options.pool_k, Some(30));
        assert!(with(&[("DOCKET_ANN_NPROBES", "many")]).is_err());
    }
}
