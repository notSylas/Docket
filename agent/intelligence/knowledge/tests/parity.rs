//! Rust against Python over one library on identical inputs. `tests/parity.py` builds the library and the expectations;
//! without `DOCKET_KNOWLEDGE_PARITY` naming that folder this test does nothing.

use std::collections::{BTreeSet, HashMap};
use std::path::{Path, PathBuf};
use std::time::Instant;

use docket_core::query::{Knowledge, Passage, QueryError, ScopeRequest};
use docket_knowledge::{embedding_text, reciprocal_rank_fusion, Library, Options};
use serde_json::Value;

fn request(value: &Value) -> ScopeRequest {
    if value == "all" {
        ScopeRequest::All
    } else if let Some(source) = value["source"].as_str() {
        ScopeRequest::Source(source.into())
    } else if let Some(folder) = value["folder"].as_str() {
        ScopeRequest::Folder(folder.into())
    } else {
        ScopeRequest::Documents(strings(&value["documents"]))
    }
}

fn strings(value: &Value) -> Vec<String> {
    value
        .as_array()
        .unwrap()
        .iter()
        .map(|v| v.as_str().unwrap().into())
        .collect()
}

fn ids(passages: &[Passage]) -> Vec<String> {
    passages.iter().map(|p| p.chunk_id.clone()).collect()
}

/// Every file of the library with its length and modification time.
fn snapshot(folder: &Path, into: &mut BTreeSet<(PathBuf, u64, std::time::SystemTime)>) {
    for entry in std::fs::read_dir(folder).unwrap() {
        let entry = entry.unwrap();
        let meta = entry.metadata().unwrap();
        // SQLite's shared-memory and write-ahead files appear when any reader opens a WAL database.
        let name = entry.file_name().to_string_lossy().into_owned();
        if meta.is_dir() {
            snapshot(&entry.path(), into);
        } else if !name.ends_with("-shm") && !name.ends_with("-wal") {
            into.insert((entry.path(), meta.len(), meta.modified().unwrap()));
        }
    }
}

fn memory() -> String {
    let status = std::fs::read_to_string("/proc/self/status").unwrap_or_default();
    ["VmRSS:", "VmHWM:"]
        .iter()
        .filter_map(|key| status.lines().find(|l| l.starts_with(key)))
        .map(|line| line.split_whitespace().collect::<Vec<_>>().join(" "))
        .collect::<Vec<_>>()
        .join(", ")
}

#[tokio::test]
async fn matches_python() {
    let Ok(base) = std::env::var("DOCKET_KNOWLEDGE_PARITY") else {
        return;
    };
    let base = PathBuf::from(base);
    let data = base.join("data");
    let expected: Value =
        serde_json::from_slice(&std::fs::read(base.join("expected.json")).unwrap()).unwrap();
    let mut before = BTreeSet::new();
    snapshot(&data, &mut before);
    println!("memory before opening: {}", memory());

    let library = Library::open(&data).expect("open");
    // The keyword and vector legs alone, compared over the whole candidate pool.
    let plain = Options {
        named_tables: false,
        table_captions: false,
        ..Options::default()
    };
    let legs = Library::open_with(&data, plain).unwrap();
    let mut failures: Vec<String> = Vec::new();

    for refused in expected["refused"].as_array().unwrap() {
        let answer = library.boundary(&request(refused)).await;
        if !matches!(
            answer,
            Err(QueryError::NoContent | QueryError::Unauthorized)
        ) {
            failures.push(format!("scope {refused} was not refused: {answer:?}"));
        }
    }

    let mut boundaries = HashMap::new();
    for scope in expected["scopes"].as_array().unwrap() {
        let boundary = library
            .boundary(&request(&scope["request"]))
            .await
            .expect("boundary");
        let mut got = boundary.version_ids.clone();
        got.sort();
        if got != strings(&scope["version_ids"]) {
            failures.push(format!("boundary {}: {got:?}", scope["label"]));
        }
        boundaries.insert(scope["label"].as_str().unwrap().to_string(), boundary);
    }

    let (mut searches, mut same_order, mut same_fields, mut words_same, mut legs_same) =
        (0, 0, 0, 0, 0);
    let mut milliseconds = Vec::new();
    for case in expected["searches"].as_array().unwrap() {
        let question = case["question"].as_str().unwrap();
        let limit = case["limit"].as_u64().unwrap() as usize;
        let boundary = &boundaries[case["scope"].as_str().unwrap()];
        let vector: Vec<f32> = case["vector"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v.as_f64().unwrap() as f32)
            .collect();
        let name = format!("{} / {question:?} / {limit}", case["scope"]);
        searches += 1;
        if embedding_text(question) != case["embedding_text"].as_str().unwrap() {
            failures.push(format!(
                "{name}: embedding text {:?}",
                embedding_text(question)
            ));
        }

        // Keyword leg alone: with no vector, fusion of one list keeps its order.
        let words = ids(&legs
            .search(question, None, boundary, 30)
            .await
            .expect("keyword"));
        let python_words = strings(&case["fts"]);
        if words == python_words {
            words_same += 1;
        } else {
            failures.push(format!(
                "{name}: keyword\n  python {python_words:?}\n  rust   {words:?}"
            ));
        }
        // Both legs over the whole pool, against fusion of Python's two lists.
        let both = ids(&legs
            .search(question, Some(&vector), boundary, 30)
            .await
            .expect("both"));
        let fused: Vec<String> =
            reciprocal_rank_fusion(&[python_words, strings(&case["vector_ids"])])
                .into_iter()
                .take(30)
                .map(|p| p.0)
                .collect();
        if both == fused {
            legs_same += 1;
        } else {
            failures.push(format!(
                "{name}: fused legs\n  python {fused:?}\n  rust   {both:?}"
            ));
        }

        let started = Instant::now();
        let got = library
            .search(question, Some(&vector), boundary, limit)
            .await
            .expect("search");
        milliseconds.push(started.elapsed().as_secs_f64() * 1000.0);
        let want = case["passages"].as_array().unwrap();
        let want_ids: Vec<String> = want
            .iter()
            .map(|p| p["chunk_id"].as_str().unwrap().into())
            .collect();
        if ids(&got) != want_ids {
            failures.push(format!(
                "{name}: order\n  python {want_ids:?}\n  rust   {:?}",
                ids(&got)
            ));
            continue;
        }
        same_order += 1;
        let differing: Vec<String> = got
            .iter()
            .zip(want)
            .flat_map(|(g, w)| {
                let checks = [
                    (
                        "score",
                        (g.score - w["score"].as_f64().unwrap()).abs() < 1e-12,
                    ),
                    ("source_id", w["source_id"] == g.source_id.as_str()),
                    ("version_id", w["version_id"] == g.version_id.as_str()),
                    (
                        "document_id",
                        w["document_id"].as_str() == g.document_id.as_deref(),
                    ),
                    ("source_name", w["source_name"] == g.source_name.as_str()),
                    (
                        "citation_label",
                        w["citation_label"] == g.citation_label.as_str(),
                    ),
                    ("text", w["text"] == g.text.as_str()),
                    ("section", w["section"].as_str() == g.section.as_deref()),
                ];
                checks
                    .into_iter()
                    .filter(|c| !c.1)
                    .map(|c| format!("{} of {} ({:?})", c.0, g.chunk_id, g.section))
            })
            .collect();
        if differing.is_empty() {
            same_fields += 1;
        } else {
            failures.push(format!("{name}: {differing:?}"));
        }
    }

    let (mut tables, mut tables_same, mut unsupported, mut cells) = (0, 0, 0, 0);
    for want in expected["tables"].as_array().unwrap() {
        let boundary = &boundaries[want["scope"].as_str().unwrap()];
        let id = want["table_id"].as_str().unwrap();
        tables += 1;
        let listed = library.tables(boundary).await.expect("tables");
        let Some(info) = listed.iter().find(|t| t.table_id == id) else {
            failures.push(format!("table {id} is not listed"));
            continue;
        };
        match library.table(id, boundary).await {
            Err(QueryError::Unsupported(_)) if want["readable"] == false => unsupported += 1,
            // unnamed columns: handed over marked unreadable
            Ok(table)
                if want["readable"] == false
                    && table.file.as_ref().is_some_and(|f| f.headerless) =>
            {
                unsupported += 1
            }
            Ok(table) if want["readable"] == true => {
                cells += table.rows.iter().map(|r| r.cells.len()).sum::<usize>();
                let rows: Vec<Value> = table
                    .rows
                    .iter()
                    .map(|r| {
                        serde_json::json!({"row_id": r.row_id, "chunk_id": r.chunk_id, "cells": r.cells,
                                           "cell_chunk_ids": r.cell_chunk_ids})
                    })
                    .collect();
                if Value::from(rows.clone()) == want["rows"]
                    && info.columns == strings(&want["columns"])
                    && info.row_count == rows.len()
                    && want["source_name"] == info.source_name.as_str()
                    && want["version_id"] == info.version_id.as_str()
                {
                    tables_same += 1;
                } else {
                    let first = want["rows"]
                        .as_array()
                        .unwrap()
                        .iter()
                        .zip(&rows)
                        .find(|(w, r)| w != r);
                    failures.push(format!(
                        "table {id} ({}) differs: {first:?}",
                        info.source_name
                    ));
                }
            }
            other => failures.push(format!("table {id}: unexpected {other:?}")),
        }
    }
    // A table outside the boundary is refused, whether or not it exists.
    if let Some(table) = expected["tables"]
        .as_array()
        .unwrap()
        .iter()
        .find(|t| t["source_name"] != "indicators.md")
    {
        let answer = library
            .table(
                table["table_id"].as_str().unwrap(),
                &boundaries["indicators"],
            )
            .await;
        if answer != Err(QueryError::Unauthorized) {
            failures.push(format!(
                "a table outside the boundary was not refused: {answer:?}"
            ));
        }
    }

    let mut after = BTreeSet::new();
    snapshot(&data, &mut after);
    if before != after {
        let changed: Vec<_> = before.symmetric_difference(&after).map(|f| &f.0).collect();
        failures.push(format!("the library changed: {changed:?}"));
    }

    milliseconds.sort_by(f64::total_cmp);
    println!(
        "boundaries {}; searches {searches}: keyword pool identical {words_same}, fused pool identical {legs_same}, \
         final order identical {same_order}, every passage field identical {same_fields}",
        boundaries.len()
    );
    println!("tables {tables}: identical {tables_same} ({cells} cells), refused as unsupported {unsupported}");
    println!(
        "search milliseconds: median {:.1}, max {:.1}",
        milliseconds[milliseconds.len() / 2],
        milliseconds[milliseconds.len() - 1]
    );
    println!("memory at end: {}", memory());
    let total = failures.len();
    failures.truncate(10);
    assert!(total == 0, "{total} differences:\n{}", failures.join("\n"));
}
