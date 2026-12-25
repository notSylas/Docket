//! What may never be read: revoked, removed, superseded or unfinished content. Runs over a hand-written library with
//! only the columns the reader uses; `parity.py` covers a library written by the real ingestion.

use std::path::PathBuf;

use docket_core::query::{Boundary, Knowledge, QueryError, ScopeRequest};
use docket_knowledge::{document_id, Library};
use rusqlite::Connection;

struct Scratch(PathBuf);

impl Scratch {
    fn new(name: &str) -> Scratch {
        let folder =
            std::env::temp_dir().join(format!("dk-knowledge-test-{}-{name}", std::process::id()));
        let _ = std::fs::remove_dir_all(&folder);
        std::fs::create_dir_all(&folder).unwrap();
        Scratch(folder)
    }
}

impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

const VERSIONS: &[(&str, &str, &str)] = &[
    ("ev_ready", "src_a", "READY"),
    ("ev_text", "src_a", "TEXT_READY"),
    ("ev_pending", "src_a", "PENDING"),
    ("ev_failed", "src_a", "FAILED"),
    ("ev_old", "src_a", "SUPERSEDED"),
    ("ev_revoked", "src_revoked", "READY"),
    ("ev_tomb", "src_tomb", "READY"),
];

fn library(name: &str) -> (Scratch, Library) {
    let scratch = Scratch::new(name);
    let db = Connection::open(scratch.0.join("docket.sqlite3")).unwrap();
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
         INSERT INTO sources VALUES ('src_a', '/lib/a', 'ACTIVE'), ('src_revoked', '/lib/r', 'REVOKED'),
             ('src_tomb', '/lib/t', 'TOMBSTONED');",
    )
    .unwrap();
    for (version, source, status) in VERSIONS {
        let path = format!("/lib/{source}/{version}.txt");
        db.execute(
            "INSERT INTO evidence_versions VALUES (?1, ?2, ?3, ?4, '2026-01-01 00:00:00.000000', ?1)",
            [version, source, path.as_str(), status],
        )
        .unwrap();
        let (unit, chunk) = (format!("eu_{version}"), format!("chk_{version}"));
        db.execute(
            "INSERT INTO evidence_units VALUES (?1, ?2, 'section', NULL, NULL)",
            [&unit, *version],
        )
        .unwrap();
        db.execute(
            "INSERT INTO chunks (id, source_id, evidence_version_id, evidence_unit_id, ordinal, text) \
             VALUES (?1, ?2, ?3, ?4, 0, 'the termination notice')",
            [&chunk, *source, *version, &unit],
        )
        .unwrap();
        db.execute(
            "INSERT INTO fts_chunks VALUES (?1, 'the termination notice', ?2, ?3)",
            [&chunk, *version, *source],
        )
        .unwrap();
    }
    let library = Library::open(&scratch.0).unwrap();
    (scratch, library)
}

async fn found(library: &Library, boundary: &Boundary) -> Vec<String> {
    let mut ids: Vec<String> = library
        .search("termination notice", None, boundary, 20)
        .await
        .unwrap()
        .into_iter()
        .map(|p| p.version_id)
        .collect();
    ids.sort();
    ids
}

fn everything_claimed() -> Boundary {
    Boundary {
        version_ids: VERSIONS.iter().map(|v| v.0.to_string()).collect(),
    }
}

#[tokio::test]
async fn only_current_content_of_active_sources_is_served() {
    let (_scratch, library) = library("states");
    let boundary = library.boundary(&ScopeRequest::All).await.unwrap();
    assert_eq!(boundary.version_ids, ["ev_ready", "ev_text"]);
    // A boundary that claims more than is eligible gains nothing.
    assert_eq!(
        found(&library, &everything_claimed()).await,
        ["ev_ready", "ev_text"]
    );
    for (version, ..) in &VERSIONS[2..] {
        let read = library.passages(&[format!("chk_{version}")], &everything_claimed());
        assert_eq!(read, Err(QueryError::Unauthorized), "{version}");
    }
    let outside = Boundary {
        version_ids: vec!["ev_text".into()],
    };
    assert_eq!(
        library.passages(&["chk_ev_ready".into()], &outside),
        Err(QueryError::Unauthorized)
    );
    assert_eq!(
        found(&library, &Boundary::default()).await,
        Vec::<String>::new()
    );
}

#[tokio::test]
async fn scopes_narrow_and_refuse() {
    let (_scratch, library) = library("scopes");
    let refused = |scope: ScopeRequest| {
        let library = library.clone();
        async move { library.boundary(&scope).await.unwrap_err() }
    };
    assert_eq!(
        refused(ScopeRequest::Source("src_revoked".into())).await,
        QueryError::Unauthorized
    );
    assert_eq!(
        refused(ScopeRequest::Source("nothing".into())).await,
        QueryError::Unauthorized
    );
    assert_eq!(
        refused(ScopeRequest::Folder("/lib/src_revoked".into())).await,
        QueryError::NoContent
    );
    assert_eq!(
        refused(ScopeRequest::Folder(String::new())).await,
        QueryError::NoContent
    );
    let ready = document_id("src_a", "/lib/src_a/ev_ready.txt");
    let pending = document_id("src_a", "/lib/src_a/ev_pending.txt");
    let one = library
        .boundary(&ScopeRequest::Documents(vec![ready.clone(), ready.clone()]))
        .await
        .unwrap();
    assert_eq!(one.version_ids, ["ev_ready"]);
    // One unavailable document refuses the whole selection.
    assert_eq!(
        refused(ScopeRequest::Documents(vec![ready, pending])).await,
        QueryError::Unauthorized
    );
    assert_eq!(
        refused(ScopeRequest::Documents(Vec::new())).await,
        QueryError::Unauthorized
    );
}

#[tokio::test]
async fn a_revocation_after_the_boundary_was_made_applies() {
    let (scratch, library) = library("revoked-later");
    let boundary = library.boundary(&ScopeRequest::All).await.unwrap();
    let db = Connection::open(scratch.0.join("docket.sqlite3")).unwrap();
    db.execute(
        "UPDATE sources SET status = 'REVOKED' WHERE id = 'src_a'",
        [],
    )
    .unwrap();
    assert_eq!(found(&library, &boundary).await, Vec::<String>::new());
    assert_eq!(
        library.boundary(&ScopeRequest::All).await,
        Err(QueryError::NoContent)
    );
}

#[tokio::test]
async fn a_document_still_being_removed_is_not_served() {
    let (scratch, library) = library("removal");
    let boundary = library.boundary(&ScopeRequest::All).await.unwrap();
    let journals = scratch.0.join("removals");
    std::fs::create_dir(&journals).unwrap();
    std::fs::write(
        journals.join("doc_0.json"),
        r#"{"source_id": "src_a", "path": "/lib/src_a/./ev_ready.txt", "managed": false, "version_ids": []}"#,
    )
    .unwrap();
    assert_eq!(found(&library, &boundary).await, ["ev_text"]);
    assert_eq!(
        library.passages(&["chk_ev_ready".into()], &boundary),
        Err(QueryError::Unauthorized)
    );
    std::fs::write(journals.join("doc_1.json"), "{").unwrap();
    assert!(matches!(
        library.boundary(&ScopeRequest::All).await,
        Err(QueryError::Storage(_))
    ));
}

#[tokio::test]
async fn a_table_whose_passages_were_rechunked_is_unsupported() {
    let (scratch, library) = library("tables");
    let folder = scratch.0.join("evidence_store/structure/v1");
    std::fs::create_dir_all(&folder).unwrap();
    let record = |passage: &str| {
        format!(
            r#"{{"schema": "docket.structure", "kind": "csv",
                "identity": {{"content_hash": "ev_ready", "source_id": "src_a", "file_name": "a.csv"}},
                "tables": [{{"id": "st_1", "header_basis": "first_record",
                    "columns": [{{"id": "c0", "index": 0, "name": "Item"}}, {{"id": "c1", "index": 1, "name": "Cost"}}],
                    "rows": [{{"id": "r0", "passages": ["{passage}"],
                        "cells": [{{"column_id": "c0", "value": "Rent"}}, {{"column_id": "c1", "value": "900"}}]}}]}}]}}"#
        )
    };
    std::fs::write(folder.join("ev_ready.json"), record("chk_ev_ready")).unwrap();
    let boundary = library.boundary(&ScopeRequest::All).await.unwrap();
    // headings are read from the one record that holds the table, and only inside the boundary
    assert!(library.headings("st_1", &boundary).await.is_ok());
    assert_eq!(
        library.headings("st_other", &boundary).await,
        Err(QueryError::Unauthorized)
    );
    let table = library.table("st_1", &boundary).await.unwrap();
    assert_eq!(table.rows[0].cells, ["Rent", "900"]);
    assert_eq!(table.info.row_count, 1);
    // A cell with no passage of its own column is cited by nothing.
    assert_eq!(table.rows[0].cell_chunk_ids, [None, None]);
    std::fs::write(folder.join("ev_ready.json"), record("chk_gone")).unwrap();
    assert!(matches!(
        library.table("st_1", &boundary).await,
        Err(QueryError::Unsupported(_))
    ));
    assert_eq!(
        library.table("st_other", &boundary).await,
        Err(QueryError::Unauthorized)
    );
}

#[test]
fn a_folder_without_a_database_holds_nothing_and_is_left_alone() {
    let scratch = Scratch::new("empty");
    assert!(matches!(
        Library::open(&scratch.0),
        Err(QueryError::NoContent)
    ));
    assert_eq!(std::fs::read_dir(&scratch.0).unwrap().count(), 0);
}

#[tokio::test]
async fn passage_context_stays_inside_the_boundary_and_coverage_counts_current_versions() {
    let (scratch, library) = library("context");
    let db = Connection::open(scratch.0.join("docket.sqlite3")).unwrap();
    db.execute_batch(
        "UPDATE evidence_units SET locator_json = '{\"sheet\": \"Revenue\", \"context\": [\"FY2025-26\"]}';
         UPDATE chunks SET provisional = 1 WHERE id = 'chk_ev_text';",
    )
    .unwrap();
    let boundary = library.boundary(&ScopeRequest::All).await.unwrap();
    let ids = ["chk_ev_ready", "chk_ev_revoked"].map(String::from);
    let held = library.passage_context(&ids, &boundary).await.unwrap();
    assert_eq!(held.len(), 1, "{held:?}");
    assert_eq!(held[0].sheet.as_deref(), Some("Revenue"));
    assert_eq!(held[0].context, ["FY2025-26"]);
    let cited = ["chk_ev_text".to_string()];
    let coverage = library.index_coverage(&cited).await.unwrap().unwrap();
    assert_eq!(
        (
            coverage.ready,
            coverage.keyword_only,
            coverage.used_provisional
        ),
        (1, 1, true)
    );
}
