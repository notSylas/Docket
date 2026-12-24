//! The indexed library, opened for each call: the daemon starts before anything is imported and keeps running while the
//! Python import process writes, so there is no moment at start-up at which to open it once. Until a database exists every
//! call reports that there is no content.

use docket_core::query::{
    Boundary, DocumentName, IndexCoverage, Knowledge, Passage, PassageContext, Pending,
    ScopeRequest, Table, TableInfo, VersionRecord,
};
use docket_knowledge::Library;
use std::path::PathBuf;

pub struct OnDemandLibrary {
    data_dir: PathBuf,
}

impl OnDemandLibrary {
    pub fn new(data_dir: PathBuf) -> Self {
        Self { data_dir }
    }
}

impl Knowledge for OnDemandLibrary {
    fn boundary<'a>(&'a self, scope: &'a ScopeRequest) -> Pending<'a, Boundary> {
        Box::pin(async move { Library::open(&self.data_dir)?.boundary(scope).await })
    }

    fn search<'a>(
        &'a self,
        question: &'a str,
        vector: Option<&'a [f32]>,
        boundary: &'a Boundary,
        limit: usize,
    ) -> Pending<'a, Vec<Passage>> {
        Box::pin(async move {
            Library::open(&self.data_dir)?
                .search(question, vector, boundary, limit)
                .await
        })
    }

    fn tables<'a>(&'a self, boundary: &'a Boundary) -> Pending<'a, Vec<TableInfo>> {
        Box::pin(async move { Library::open(&self.data_dir)?.tables(boundary).await })
    }

    fn table<'a>(&'a self, table_id: &'a str, boundary: &'a Boundary) -> Pending<'a, Table> {
        Box::pin(async move {
            Library::open(&self.data_dir)?
                .table(table_id, boundary)
                .await
        })
    }

    fn headings<'a>(
        &'a self,
        table_id: &'a str,
        boundary: &'a Boundary,
    ) -> Pending<'a, Vec<Option<String>>> {
        Box::pin(async move {
            Library::open(&self.data_dir)?
                .headings(table_id, boundary)
                .await
        })
    }

    fn names<'a>(&'a self, boundary: &'a Boundary) -> Pending<'a, Vec<DocumentName>> {
        Box::pin(async move { Library::open(&self.data_dir)?.names(boundary).await })
    }

    fn unavailable_names(&self) -> Pending<'_, Vec<String>> {
        Box::pin(async move { Library::open(&self.data_dir)?.unavailable_names().await })
    }

    fn passage_context<'a>(
        &'a self,
        chunk_ids: &'a [String],
        boundary: &'a Boundary,
    ) -> Pending<'a, Vec<PassageContext>> {
        Box::pin(async move {
            Library::open(&self.data_dir)?
                .passage_context(chunk_ids, boundary)
                .await
        })
    }

    fn index_coverage<'a>(&'a self, cited: &'a [String]) -> Pending<'a, Option<IndexCoverage>> {
        Box::pin(async move { Library::open(&self.data_dir)?.index_coverage(cited).await })
    }

    fn version_records<'a>(&'a self, version_ids: &'a [String]) -> Pending<'a, Vec<VersionRecord>> {
        Box::pin(async move {
            Library::open(&self.data_dir)?
                .version_records(version_ids)
                .await
        })
    }

    fn original_notes<'a>(
        &'a self,
        version_ids: &'a [String],
    ) -> Pending<'a, Vec<(String, String)>> {
        Box::pin(async move {
            Library::open(&self.data_dir)?
                .original_notes(version_ids)
                .await
        })
    }

    fn openings<'a>(&'a self, boundary: &'a Boundary) -> Pending<'a, Vec<Passage>> {
        Box::pin(async move { Library::open(&self.data_dir)?.openings(boundary).await })
    }

    fn phrase<'a>(
        &'a self,
        phrase: &'a str,
        boundary: &'a Boundary,
        limit: usize,
    ) -> Pending<'a, Vec<Passage>> {
        Box::pin(async move {
            Library::open(&self.data_dir)?
                .phrase(phrase, boundary, limit)
                .await
        })
    }
}
