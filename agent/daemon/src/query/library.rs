//! The indexed library, opened for each call: the daemon starts before anything is imported and keeps running while the
//! Python import process writes, so there is no moment at start-up at which to open it once. Until a database exists every
//! call reports that there is no content.

use docket_core::query::{Boundary, Knowledge, Passage, Pending, ScopeRequest, Table, TableInfo};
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
}
