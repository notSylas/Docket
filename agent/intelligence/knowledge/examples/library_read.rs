//! The library screens' reads and document analysis over stdin/stdout, for the parity checks against the Python worker
//! (`scripts/qa/rust/library_parity.py`, `analysis_parity.py`). One `{"method", "params"}` per line in, one result per line out.

use std::io::BufRead;
use std::path::PathBuf;

use docket_knowledge::{Analysis, CitationRead, DocumentQuery};
use serde_json::{json, Value};

fn text(value: &Value) -> Option<String> {
    value.as_str().map(String::from)
}

fn list(value: &Value) -> Option<Vec<String>> {
    value
        .as_array()
        .map(|a| a.iter().filter_map(text).collect())
}

fn main() {
    let data_dir = PathBuf::from(
        std::env::args_os()
            .nth(1)
            .expect("usage: library_read DATA_DIR"),
    );
    for line in std::io::stdin().lock().lines() {
        let request: Value = serde_json::from_str(&line.expect("stdin")).expect("json");
        let params = &request["params"];
        let number = |name: &str| params[name].as_u64();
        let result = match request["method"].as_str() {
            Some("documents.list") => docket_knowledge::list_documents(
                &data_dir,
                &DocumentQuery {
                    source_id: text(&params["source_id"]),
                    limit: number("limit").map(|n| n as usize),
                    offset: number("offset").unwrap_or(0) as usize,
                    query: text(&params["query"]),
                    ids: list(&params["ids"]),
                },
            ),
            Some("sources.list") => docket_knowledge::list_sources(&data_dir),
            Some("evidence.get") => docket_knowledge::read_citation(
                &data_dir,
                &CitationRead {
                    chunk_id: text(&params["chunk_id"]).expect("chunk_id"),
                    allowed_version_ids: list(&params["allowed_version_ids"]).expect("versions"),
                    before: number("before").unwrap_or(1) as u8,
                    after: number("after").unwrap_or(1) as u8,
                    answer_excerpt: text(&params["answer_excerpt"]),
                },
            ),
            Some("documents.analyze") => docket_knowledge::analyze_documents(
                &data_dir,
                &match params["mode"].as_str() {
                    Some("coverage") => Analysis::Coverage {
                        query: text(&params["query"]).expect("query"),
                        ids: list(&params["ids"]),
                    },
                    _ => Analysis::Observations {
                        ids: list(&params["ids"]),
                    },
                },
            ),
            Some("recovery_needed") => Ok(json!(docket_knowledge::recovery_needed(&data_dir))),
            _ => panic!("unknown method"),
        };
        println!(
            "{}",
            result.unwrap_or_else(|e| json!({"error": format!("{e:?}")}))
        );
    }
}
