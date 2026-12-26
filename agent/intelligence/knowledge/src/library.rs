//! The public entry: an opened data directory. It holds paths only; every call reads the library as it is then.

use std::collections::BTreeSet;
use std::path::{Path, PathBuf};
use std::sync::Arc;

use docket_core::query::{
    Boundary, Cited, DocumentName, IndexCoverage, Knowledge, Passage, PassageContext, Pending,
    QueryError, ScopeRequest, Table, TableInfo, VersionRecord, Wording,
};
use rusqlite::Connection;

use crate::eligibility::{eligible, Eligible};
use crate::storage::{connect, storage, Result};
use crate::{
    documents, evidence, expand, fts, fusion, names, originals, scope, table_index, tables, vectors,
};

/// The Python retrieval settings this layer honours, with the Python defaults.
#[derive(Debug, Clone)]
pub struct Options {
    /// Results each leg is asked for before fusion (`retrieval_pool_k`); `None` asks for the final limit.
    pub pool_k: Option<usize>,
    /// `explicit_source_resolution`: a table named by identifier is brought to the front.
    pub named_tables: bool,
    /// `pdf_table_caption_context`: a retrieved caption brings in its table.
    pub table_captions: bool,
    pub ann_nprobes: usize,
    pub ann_refine_factor: u32,
    /// The model question vectors come from; `None` when the caller does not say. An index built with another model is
    /// not searched with them, even where the sizes agree.
    pub embed_model: Option<String>,
}

impl Default for Options {
    fn default() -> Self {
        Options {
            pool_k: Some(30),
            named_tables: true,
            table_captions: true,
            ann_nprobes: 50,
            ann_refine_factor: 20,
            embed_model: None,
        }
    }
}

#[derive(Debug, Clone)]
pub struct Library {
    data_dir: Arc<PathBuf>,
    options: Options,
}

async fn blocking<T: Send + 'static>(
    work: impl FnOnce() -> Result<T> + Send + 'static,
) -> Result<T> {
    tokio::task::spawn_blocking(work).await.map_err(storage)?
}

/// The boundary intersected with what is servable now: a version revoked since the boundary was made drops out.
fn within<'a>(boundary: &'a Boundary, servable: &BTreeSet<&str>) -> BTreeSet<&'a str> {
    boundary
        .version_ids
        .iter()
        .map(String::as_str)
        .filter(|v| servable.contains(v))
        .collect()
}

/// Whether a passage ends on a word or a comma, so that its sentence goes on in the next one. A table row or a heading
/// line is not prose.
fn stops_mid_sentence(text: &str) -> bool {
    let text = text.trim_end();
    let last_line = text.lines().next_back().unwrap_or_default();
    !last_line.contains(['|', '\t'])
        && last_line.split_whitespace().count() > 3
        && text
            .chars()
            .next_back()
            .is_some_and(|c| c.is_alphanumeric() || matches!(c, ',' | '-' | '('))
}

struct Lexical {
    lists: Vec<Vec<String>>,
    now: Eligible,
    active_sources: Vec<String>,
    all_sources_active: bool,
}

impl Library {
    /// Opens the data directory read-only. A directory with no database holds no content.
    pub fn open(data_dir: impl AsRef<Path>) -> Result<Library> {
        Library::open_with(data_dir, Options::default())
    }

    pub fn open_with(data_dir: impl AsRef<Path>, options: Options) -> Result<Library> {
        let library = Library {
            data_dir: Arc::new(data_dir.as_ref().to_path_buf()),
            options,
        };
        if !library.database().is_file() {
            return Err(QueryError::NoContent);
        }
        let connection = library.connect()?;
        // Refuse an older or foreign schema now instead of in the middle of a question.
        for probe in [
            "SELECT c.id, c.provisional, v.file_path, v.status, s.status, u.unit_kind, u.locator_json \
             FROM chunks c JOIN evidence_versions v ON v.id = c.evidence_version_id \
             JOIN sources s ON s.id = c.source_id JOIN evidence_units u ON u.id = c.evidence_unit_id LIMIT 0",
            "SELECT chunk_id, text FROM fts_chunks LIMIT 0",
            "SELECT old_chunk_id, new_chunk_id FROM chunk_aliases LIMIT 0",
        ] {
            connection.prepare(probe).map_err(storage)?;
        }
        Ok(library)
    }

    fn database(&self) -> PathBuf {
        self.data_dir.join("docket.sqlite3")
    }

    fn connect(&self) -> Result<Connection> {
        connect(&self.database())
    }

    /// The embedding model the vector index was built with. The caller must embed questions with this model.
    pub fn index_space(&self) -> Result<Option<vectors::IndexSpace>> {
        vectors::index_space(&self.data_dir)
    }

    /// The passages for these chunk ids, in order. Any id that is missing or outside the boundary refuses the read.
    pub fn passages(&self, chunk_ids: &[String], boundary: &Boundary) -> Result<Vec<Passage>> {
        let connection = self.connect()?;
        let now = eligible(&connection, &self.data_dir)?;
        let allowed = within(boundary, &now.servable());
        let ids: Vec<&str> = chunk_ids.iter().map(String::as_str).collect();
        evidence::resolve(&connection, &ids, &allowed)
    }

    fn likely(&self, question: &str, boundary: &Boundary) -> Result<Vec<Vec<String>>> {
        let connection = self.connect()?;
        // only servable versions inside the boundary are read, so only those can be named
        let files = names::available(&connection, &self.data_dir, boundary)?;
        documents::likely(&connection, &files, question)
    }

    fn openings_of(&self, boundary: &Boundary) -> Result<Vec<Passage>> {
        let connection = self.connect()?;
        let now = eligible(&connection, &self.data_dir)?;
        let allowed = within(boundary, &now.servable());
        let ids = names::opening_chunks(&connection, &allowed)?;
        let ids: Vec<&str> = ids.iter().map(String::as_str).collect();
        evidence::resolve(&connection, &ids, &allowed)
    }

    fn contexts(&self, chunk_ids: &[String], boundary: &Boundary) -> Result<Vec<PassageContext>> {
        let connection = self.connect()?;
        let now = eligible(&connection, &self.data_dir)?;
        let allowed = within(boundary, &now.servable());
        let mut statement = connection
            .prepare(
                "SELECT c.evidence_version_id, u.locator_json FROM chunks c \
                 JOIN evidence_units u ON u.id = c.evidence_unit_id WHERE c.id = ?1",
            )
            .map_err(storage)?;
        let mut out = vec![];
        for id in chunk_ids {
            let mut rows = statement.query([id]).map_err(storage)?;
            let Some(row) = rows.next().map_err(storage)? else {
                continue;
            };
            let version: String = row.get(0).map_err(storage)?;
            if !allowed.contains(version.as_str()) {
                continue;
            }
            let locator: Option<String> = row.get(1).map_err(storage)?;
            let locator: serde_json::Value = locator
                .and_then(|l| serde_json::from_str(&l).ok())
                .unwrap_or_default();
            out.push(PassageContext {
                chunk_id: id.clone(),
                sheet: locator["sheet"].as_str().map(str::to_string),
                context: locator["context"]
                    .as_array()
                    .into_iter()
                    .flatten()
                    .filter_map(|line| line.as_str().map(str::to_string))
                    .collect(),
            });
        }
        Ok(out)
    }

    fn coverage(&self, cited: &[String]) -> Result<Option<IndexCoverage>> {
        let connection = self.connect()?;
        let count = |status: &str| -> Result<u64> {
            connection
                .query_row(
                    "SELECT COUNT(*) FROM evidence_versions v JOIN sources s ON s.id = v.source_id \
                     WHERE s.status = 'ACTIVE' AND v.status = ?1",
                    [status],
                    |row| row.get::<_, i64>(0),
                )
                .map(|n| n.max(0) as u64)
                .map_err(storage)
        };
        let keyword_only = count("TEXT_READY")?;
        if keyword_only == 0 {
            return Ok(None);
        }
        let mut used_provisional = false;
        let mut statement = connection
            .prepare("SELECT 1 FROM chunks WHERE provisional = 1 AND id = ?1")
            .map_err(storage)?;
        for id in cited {
            used_provisional |= statement.exists([id]).map_err(storage)?;
        }
        Ok(Some(IndexCoverage {
            ready: count("READY")?,
            keyword_only,
            used_provisional,
        }))
    }

    fn with_phrase(&self, phrase: &str, boundary: &Boundary, limit: usize) -> Result<Vec<Passage>> {
        let connection = self.connect()?;
        let now = eligible(&connection, &self.data_dir)?;
        let allowed = within(boundary, &now.servable());
        let ids = fts::phrase(&connection, phrase, limit, Some(&allowed))?;
        let ids: Vec<&str> = ids.iter().map(String::as_str).collect();
        evidence::resolve(&connection, &ids, &allowed)
    }

    /// The whole stored structure of one version (units, row context and notes that [`Table`] does not carry).
    pub fn structure(
        &self,
        version_id: &str,
        boundary: &Boundary,
    ) -> Result<Option<serde_json::Value>> {
        let connection = self.connect()?;
        let now = eligible(&connection, &self.data_dir)?;
        if !within(boundary, &now.servable()).contains(version_id) {
            return Err(QueryError::Unauthorized);
        }
        tables::record(&connection, &self.data_dir, version_id)
    }

    fn lexical(&self, queries: &[String], boundary: &Boundary, leg: usize) -> Result<Lexical> {
        let connection = self.connect()?;
        let now = eligible(&connection, &self.data_dir)?;
        let servable = now.servable();
        let allowed = within(boundary, &servable);
        // As in Python, a question over everything is not narrowed.
        let scope = (allowed != servable || now.filtered).then_some(&allowed);
        let lists = queries
            .iter()
            .map(|q| fts::search(&connection, q, leg, scope))
            .collect::<Result<Vec<_>>>()?;
        let mut statement = connection
            .prepare("SELECT id, status FROM sources")
            .map_err(storage)?;
        let sources: Vec<(String, String)> = statement
            .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))
            .map_err(storage)?
            .collect::<std::result::Result<_, _>>()
            .map_err(storage)?;
        let total = sources.len();
        let active_sources: Vec<String> = sources
            .into_iter()
            .filter(|s| s.1 == "ACTIVE")
            .map(|s| s.0)
            .collect();
        let all_sources_active = active_sources.len() == total;
        Ok(Lexical {
            lists,
            now,
            active_sources,
            all_sources_active,
        })
    }

    fn finish(
        &self,
        question: &str,
        boundary: &Boundary,
        lists: &[Vec<String>],
        limit: usize,
    ) -> Result<Vec<Passage>> {
        let connection = self.connect()?;
        let now = eligible(&connection, &self.data_dir)?;
        let allowed = within(boundary, &now.servable());
        let ready = within(boundary, &now.ready());
        let mut ranked = fusion::reciprocal_rank_fusion(lists);
        // what the cut leaves out, to take the place of repeated passages
        let spare = ranked.split_off(limit.min(ranked.len()));
        if self.options.named_tables {
            ranked = expand::explicit_tables(&connection, ranked, question, limit, &ready)?;
        }
        if self.options.table_captions {
            ranked = expand::table_captions(&connection, ranked, question, limit, &ready)?;
        }
        let wanted = ranked.len();
        let mut passages: Vec<Passage> = Vec::with_capacity(wanted);
        // The same words under the same heading again wait behind everything else, so that copies of one passage do
        // not crowd out other evidence. They are still returned when there is room for them.
        let mut said = BTreeSet::new();
        let mut repeats = vec![];
        for (position, (id, score)) in ranked.into_iter().chain(spare).enumerate() {
            if position >= limit && passages.len() >= wanted {
                break;
            }
            match evidence::resolve(&connection, &[&id], &allowed) {
                Ok(found) => {
                    for passage in found.into_iter().map(|p| Passage { score, ..p }) {
                        let words = passage.text.split_whitespace().collect::<Vec<_>>();
                        if said.insert((passage.section.clone(), words.join(" "))) {
                            passages.push(passage);
                        } else {
                            repeats.push(passage);
                        }
                    }
                }
                // Removed or revoked between ranking and reading.
                Err(QueryError::Unauthorized) => {}
                Err(other) => return Err(other),
            }
        }
        passages.extend(
            repeats
                .into_iter()
                .take(wanted.saturating_sub(passages.len())),
        );
        Ok(passages)
    }

    fn cited(&self, prefixes: &[String]) -> Result<Vec<Cited>> {
        let connection = self.connect()?;
        // a range over the primary key, not LIKE, so that it uses the index and takes the prefix literally
        let mut statement = connection
            .prepare(
                "SELECT DISTINCT evidence_version_id FROM chunks WHERE id >= ?1 AND id < ?1 || char(1114111) LIMIT 2",
            )
            .map_err(storage)?;
        let mut out = vec![];
        for prefix in prefixes.iter().filter(|p| p.len() >= 8) {
            let versions: Vec<String> = statement
                .query_map([prefix], |r| r.get(0))
                .map_err(storage)?
                .collect::<std::result::Result<_, _>>()
                .map_err(storage)?;
            if let [version_id] = &versions[..] {
                out.push(Cited {
                    prefix: prefix.clone(),
                    version_id: version_id.clone(),
                });
            }
        }
        Ok(out)
    }

    /// The next passage of each passage that stops inside a sentence.
    fn following(
        &self,
        chunk_ids: &[String],
        boundary: &Boundary,
    ) -> Result<Vec<(String, Passage)>> {
        let connection = self.connect()?;
        let now = eligible(&connection, &self.data_dir)?;
        let allowed = within(boundary, &now.servable());
        let mut statement = connection
            .prepare(
                "SELECT n.id, c.text FROM chunks c JOIN chunks n ON n.evidence_version_id = c.evidence_version_id \
                 AND n.ordinal = c.ordinal + 1 WHERE c.id = ?1 LIMIT 1",
            )
            .map_err(storage)?;
        let mut out = vec![];
        for id in chunk_ids {
            let mut rows = statement.query([id]).map_err(storage)?;
            let Some(row) = rows.next().map_err(storage)? else {
                continue;
            };
            let next: String = row.get(0).map_err(storage)?;
            let text: String = row.get(1).map_err(storage)?;
            if !stops_mid_sentence(&text) {
                continue;
            }
            match evidence::resolve(&connection, &[&next], &allowed) {
                Ok(found) => out.extend(found.into_iter().map(|p| (id.clone(), p))),
                Err(QueryError::Unauthorized) => {}
                Err(other) => return Err(other),
            }
        }
        Ok(out)
    }

    /// [`Knowledge::search`] over several wordings of one question (a follow-up and its standalone rewrite): every
    /// wording runs both legs and all lists enter one fusion. The first wording is the question itself.
    pub async fn search_queries(
        &self,
        queries: &[(&str, Option<&[f32]>)],
        boundary: &Boundary,
        limit: usize,
    ) -> Result<Vec<Passage>> {
        let Some((question, _)) = queries.first() else {
            return Ok(Vec::new());
        };
        if limit == 0 || boundary.version_ids.is_empty() {
            return Ok(Vec::new());
        }
        let mut wordings: Vec<(String, Option<Vec<f32>>)> = Vec::new();
        for (text, vector) in queries {
            let repeated = wordings.iter().any(|w| w.0.trim() == text.trim());
            if wordings.is_empty() || (!text.trim().is_empty() && !repeated) {
                wordings.push((text.to_string(), vector.map(<[f32]>::to_vec)));
            }
        }
        if let Some(space) = self.index_space()? {
            let embedded = wordings.iter().any(|w| w.1.is_some());
            if let Some(asked) = &self.options.embed_model {
                if embedded && *asked != space.embed_model {
                    return Err(storage(format!(
                        "the index was built with embedding model {} but {asked} is configured; re-index the library \
                         or restore the model",
                        space.embed_model
                    )));
                }
            }
            if wordings.iter().any(|w| {
                w.1.as_ref()
                    .is_some_and(|v| v.len() != space.embed_dimension)
            }) {
                return Err(storage(format!(
                    "the index holds {}-dimensional vectors of {}; the question vector has another size",
                    space.embed_dimension, space.embed_model
                )));
            }
        }
        let leg = self.options.pool_k.unwrap_or(limit);
        let (library, texts, bound) = (
            self.clone(),
            wordings.iter().map(|w| w.0.clone()).collect::<Vec<_>>(),
            boundary.clone(),
        );
        let lexical = blocking(move || library.lexical(&texts, &bound, leg)).await?;

        let table = if wordings.iter().any(|w| w.1.is_some()) {
            vectors::open(&self.data_dir).await?
        } else {
            None
        };
        let servable = lexical.now.servable();
        let ready = lexical.now.ready();
        let allowed = within(boundary, &servable);
        let narrowed = (allowed != servable || lexical.now.filtered).then_some(&allowed);
        // the wordings' vector searches only read, so they run side by side
        let searches = wordings.iter().map(|(_, vector)| {
            let search =
                vector
                    .as_ref()
                    .zip(table.as_ref())
                    .map(|(vector, table)| vectors::Search {
                        dataset: table,
                        vector,
                        limit: leg,
                        nprobes: self.options.ann_nprobes,
                        refine_factor: self.options.ann_refine_factor,
                        active_sources: &lexical.active_sources,
                        all_sources_active: lexical.all_sources_active,
                        scope: narrowed,
                        ready: &ready,
                    });
            async move {
                match search {
                    Some(search) => search.run_current(&self.data_dir).await.map(Some),
                    None => Ok(None),
                }
            }
        });
        let found = futures_util::future::try_join_all(searches).await?;
        let mut lists = Vec::new();
        for (words, nearest) in lexical.lists.iter().zip(found) {
            lists.push(words.clone());
            lists.extend(nearest);
        }
        let (library, question, bound) = (self.clone(), question.to_string(), boundary.clone());
        blocking(move || library.finish(&question, &bound, &lists, limit)).await
    }

    fn list_tables(&self, boundary: &Boundary) -> Result<Vec<TableInfo>> {
        let connection = self.connect()?;
        let now = eligible(&connection, &self.data_dir)?;
        let versions: Vec<&str> = within(boundary, &now.servable()).into_iter().collect();
        let mut found = Vec::new();
        for listed in table_index::listed_all(&connection, &self.data_dir, &versions)? {
            found.extend(listed.iter().cloned());
        }
        Ok(found)
    }

    fn read_table(&self, table_id: &str, boundary: &Boundary) -> Result<Table> {
        let connection = self.connect()?;
        let now = eligible(&connection, &self.data_dir)?;
        for version in within(boundary, &now.servable()) {
            let listed = table_index::listed(&connection, &self.data_dir, version)?;
            if !listed.iter().any(|t| t.table_id == table_id) {
                continue;
            }
            if let Some(record) = tables::record(&connection, &self.data_dir, version)? {
                if let Some(table) =
                    tables::table(&connection, &self.data_dir, &record, version, table_id)?
                {
                    return Ok(table);
                }
            }
        }
        // Not among the documents that may be searched, whether or not it exists elsewhere.
        Err(QueryError::Unauthorized)
    }

    fn read_headings(&self, table_id: &str, boundary: &Boundary) -> Result<Vec<Option<String>>> {
        let connection = self.connect()?;
        let now = eligible(&connection, &self.data_dir)?;
        // only the record that holds the table is parsed
        for version in within(boundary, &now.servable()) {
            let listed = table_index::listed(&connection, &self.data_dir, version)?;
            if !listed.iter().any(|t| t.table_id == table_id) {
                continue;
            }
            if let Some(record) = tables::record(&connection, &self.data_dir, version)? {
                return tables::headings(&connection, &record, version, table_id);
            }
        }
        Err(QueryError::Unauthorized)
    }
}

impl Knowledge for Library {
    fn headings<'a>(
        &'a self,
        table_id: &'a str,
        boundary: &'a Boundary,
    ) -> Pending<'a, Vec<Option<String>>> {
        let (library, boundary, id) = (self.clone(), boundary.clone(), table_id.to_string());
        Box::pin(blocking(move || library.read_headings(&id, &boundary)))
    }

    fn search_queries<'a>(
        &'a self,
        wordings: &'a [Wording<'a>],
        boundary: &'a Boundary,
        limit: usize,
    ) -> Pending<'a, Vec<Passage>> {
        Box::pin(Library::search_queries(self, wordings, boundary, limit))
    }

    fn cited_versions<'a>(&'a self, prefixes: &'a [String]) -> Pending<'a, Vec<Cited>> {
        let (library, prefixes) = (self.clone(), prefixes.to_vec());
        Box::pin(blocking(move || library.cited(&prefixes)))
    }

    fn amendments<'a>(&'a self, version_ids: &'a [String]) -> Pending<'a, Vec<(String, String)>> {
        let (library, ids) = (self.clone(), version_ids.to_vec());
        Box::pin(blocking(move || {
            originals::amendments(&library.connect()?, &ids)
        }))
    }

    fn continuations<'a>(
        &'a self,
        chunk_ids: &'a [String],
        boundary: &'a Boundary,
    ) -> Pending<'a, Vec<(String, Passage)>> {
        let (library, boundary, ids) = (self.clone(), boundary.clone(), chunk_ids.to_vec());
        Box::pin(blocking(move || library.following(&ids, &boundary)))
    }

    fn boundary<'a>(&'a self, scope: &'a ScopeRequest) -> Pending<'a, Boundary> {
        let (library, scope) = (self.clone(), scope.clone());
        Box::pin(blocking(move || {
            scope::resolve(&library.connect()?, &library.data_dir, &scope)
        }))
    }

    fn search<'a>(
        &'a self,
        question: &'a str,
        vector: Option<&'a [f32]>,
        boundary: &'a Boundary,
        limit: usize,
    ) -> Pending<'a, Vec<Passage>> {
        Box::pin(async move {
            self.search_queries(&[(question, vector)], boundary, limit)
                .await
        })
    }

    fn tables<'a>(&'a self, boundary: &'a Boundary) -> Pending<'a, Vec<TableInfo>> {
        let (library, boundary) = (self.clone(), boundary.clone());
        Box::pin(blocking(move || library.list_tables(&boundary)))
    }

    fn table<'a>(&'a self, table_id: &'a str, boundary: &'a Boundary) -> Pending<'a, Table> {
        let (library, boundary, id) = (self.clone(), boundary.clone(), table_id.to_string());
        Box::pin(blocking(move || library.read_table(&id, &boundary)))
    }

    fn names<'a>(&'a self, boundary: &'a Boundary) -> Pending<'a, Vec<DocumentName>> {
        let (library, boundary) = (self.clone(), boundary.clone());
        Box::pin(blocking(move || {
            let connection = library.connect()?;
            names::available(&connection, &library.data_dir, &boundary)
        }))
    }

    fn unavailable_names(&self) -> Pending<'_, Vec<String>> {
        let library = self.clone();
        Box::pin(blocking(move || names::unavailable(&library.connect()?)))
    }

    fn passage_context<'a>(
        &'a self,
        chunk_ids: &'a [String],
        boundary: &'a Boundary,
    ) -> Pending<'a, Vec<PassageContext>> {
        let (library, boundary, ids) = (self.clone(), boundary.clone(), chunk_ids.to_vec());
        Box::pin(blocking(move || library.contexts(&ids, &boundary)))
    }

    fn index_coverage<'a>(&'a self, cited: &'a [String]) -> Pending<'a, Option<IndexCoverage>> {
        let (library, ids) = (self.clone(), cited.to_vec());
        Box::pin(blocking(move || library.coverage(&ids)))
    }

    fn version_records<'a>(&'a self, version_ids: &'a [String]) -> Pending<'a, Vec<VersionRecord>> {
        let (library, ids) = (self.clone(), version_ids.to_vec());
        Box::pin(blocking(move || {
            originals::versions(&library.connect()?, &ids)
        }))
    }

    fn original_notes<'a>(
        &'a self,
        version_ids: &'a [String],
    ) -> Pending<'a, Vec<(String, String)>> {
        let (library, ids) = (self.clone(), version_ids.to_vec());
        Box::pin(blocking(move || {
            originals::notes(&library.connect()?, &library.data_dir, &ids)
        }))
    }

    fn likely_documents<'a>(
        &'a self,
        question: &'a str,
        boundary: &'a Boundary,
    ) -> Pending<'a, Vec<Vec<String>>> {
        let (library, boundary, question) = (self.clone(), boundary.clone(), question.to_string());
        Box::pin(blocking(move || library.likely(&question, &boundary)))
    }

    fn openings<'a>(&'a self, boundary: &'a Boundary) -> Pending<'a, Vec<Passage>> {
        let (library, boundary) = (self.clone(), boundary.clone());
        Box::pin(blocking(move || library.openings_of(&boundary)))
    }

    fn phrase<'a>(
        &'a self,
        phrase: &'a str,
        boundary: &'a Boundary,
        limit: usize,
    ) -> Pending<'a, Vec<Passage>> {
        let (library, boundary, phrase) = (self.clone(), boundary.clone(), phrase.to_string());
        Box::pin(blocking(move || {
            library.with_phrase(&phrase, &boundary, limit)
        }))
    }
}
