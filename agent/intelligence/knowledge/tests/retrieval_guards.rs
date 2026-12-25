//! What retrieval does beyond ranking: another embedding model is refused, a sentence cut at a chunk's end is followed,
//! copies wait behind other evidence, and a citation tag finds the version it was printed from.

use docket_core::query::{Boundary, Knowledge, QueryError, ScopeRequest};
use docket_knowledge::{Library, Options};
use rusqlite::Connection;
use std::path::PathBuf;

struct Scratch(PathBuf);

impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

/// One source; `chunks` are `(version, ordinal, text)`.
fn scratch(name: &str, chunks: &[(&str, i64, &str)]) -> Scratch {
    let dir = std::env::temp_dir().join(format!("retrieval-{name}-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let db = Connection::open(dir.join("docket.sqlite3")).unwrap();
    db.execute_batch(
        "CREATE TABLE sources (id TEXT PRIMARY KEY, path TEXT, status TEXT);
         CREATE TABLE evidence_versions (id TEXT PRIMARY KEY, source_id TEXT, file_path TEXT, status TEXT,
             observed_at TEXT, content_hash TEXT);
         CREATE TABLE evidence_units (id TEXT PRIMARY KEY, evidence_version_id TEXT, unit_kind TEXT, heading TEXT,
             locator_json TEXT);
         CREATE TABLE chunks (id TEXT PRIMARY KEY, source_id TEXT, evidence_version_id TEXT, evidence_unit_id TEXT,
             ordinal INTEGER, heading TEXT, text TEXT, page_start INTEGER, page_end INTEGER,
             provisional INTEGER DEFAULT 0);
         CREATE TABLE chunk_aliases (old_chunk_id TEXT PRIMARY KEY, new_chunk_id TEXT);
         CREATE VIRTUAL TABLE fts_chunks USING fts5(chunk_id UNINDEXED, text, evidence_version_id UNINDEXED,
             source_id UNINDEXED, tokenize='porter unicode61');
         INSERT INTO sources VALUES ('s', '/lib', 'ACTIVE');",
    )
    .unwrap();
    for (version, ordinal, text) in chunks {
        let id = format!("chk_{version}_{ordinal}");
        db.execute(
            "INSERT OR IGNORE INTO evidence_versions VALUES (?1, 's', '/lib/' || ?1 || '.txt', 'READY', '2026', ?1)",
            [version],
        )
        .unwrap();
        db.execute(
            "INSERT OR IGNORE INTO evidence_units VALUES (?1, ?1, 'section', NULL, NULL)",
            [version],
        )
        .unwrap();
        db.execute(
            "INSERT INTO chunks (id, source_id, evidence_version_id, evidence_unit_id, ordinal, text) \
             VALUES (?1, 's', ?2, ?2, ?3, ?4)",
            (&id, version, ordinal, text),
        )
        .unwrap();
        db.execute(
            "INSERT INTO fts_chunks VALUES (?1, ?2, ?3, 's')",
            [id.as_str(), text, version],
        )
        .unwrap();
    }
    Scratch(dir)
}

async fn everything(library: &Library) -> Boundary {
    library.boundary(&ScopeRequest::All).await.unwrap()
}

#[tokio::test]
async fn a_question_vector_from_another_model_is_refused_even_at_the_same_size() {
    let data = scratch("model", &[("v1", 0, "the termination notice")]);
    std::fs::write(
        data.0.join("index_manifest.json"),
        r#"{"embed_model": "old-model", "embed_dimension": 2}"#,
    )
    .unwrap();
    let open = |model: &str| {
        let options = Options {
            embed_model: Some(model.into()),
            ..Options::default()
        };
        Library::open_with(&data.0, options).unwrap()
    };
    let other = open("new-model");
    let boundary = everything(&other).await;
    let asked = other.search("termination", Some(&[1.0, 0.0]), &boundary, 5);
    assert!(matches!(asked.await, Err(QueryError::Storage(why)) if why.contains("old-model")));
    // the words can still be searched, and the model that built the index is accepted
    let words = other
        .search("termination", None, &boundary, 5)
        .await
        .unwrap();
    assert_eq!(words.len(), 1);
    let same = open("old-model");
    let asked = same.search("termination", Some(&[1.0, 0.0]), &boundary, 5);
    assert_eq!(asked.await.unwrap().len(), 1);
}

#[tokio::test]
async fn a_sentence_cut_at_the_end_of_a_passage_is_followed_inside_the_boundary() {
    let data = scratch(
        "next",
        &[
            ("v1", 0, "Staff may claim travel costs only when the"),
            ("v1", 1, "journey was approved."),
            ("v2", 0, "A complete sentence ends here."),
            ("v2", 1, "Another one follows."),
        ],
    );
    let library = Library::open(&data.0).unwrap();
    let boundary = everything(&library).await;
    let ids = ["chk_v1_0".to_string(), "chk_v2_0".to_string()];
    let next = library.continuations(&ids, &boundary).await.unwrap();
    assert_eq!(next.len(), 1);
    assert_eq!(next[0].1.chunk_id, "chk_v1_1");
    let outside = Boundary {
        version_ids: vec!["v2".into()],
    };
    assert!(library
        .continuations(&ids, &outside)
        .await
        .unwrap()
        .is_empty());
}

#[tokio::test]
async fn copies_wait_behind_other_evidence_and_are_kept_when_there_is_room() {
    let data = scratch(
        "copies",
        &[
            ("v1", 0, "notice notice notice period"),
            ("v2", 0, "notice notice notice period"),
            (
                "v3",
                0,
                "the notice period is long and described here at length",
            ),
        ],
    );
    let library = Library::open(&data.0).unwrap();
    let boundary = everything(&library).await;
    let versions = |found: Vec<docket_core::query::Passage>| {
        found.into_iter().map(|p| p.version_id).collect::<Vec<_>>()
    };
    let two = library.search("notice", None, &boundary, 2).await.unwrap();
    assert!(versions(two).contains(&"v3".to_string()));
    let all = library.search("notice", None, &boundary, 5).await.unwrap();
    assert_eq!(all.len(), 3);
}

#[tokio::test]
async fn a_citation_tag_finds_the_version_it_was_printed_from() {
    let data = scratch(
        "cited",
        &[("version-one", 0, "text"), ("version-two", 0, "text")],
    );
    let library = Library::open(&data.0).unwrap();
    let asked = [
        "chk_version-one".to_string(),
        "chk_version-".to_string(),
        "chk_%".to_string(),
    ];
    let found = library.cited_versions(&asked).await.unwrap();
    // an ambiguous or unknown prefix names no version
    assert_eq!(found.len(), 1);
    assert_eq!(found[0].version_id, "version-one");
}
