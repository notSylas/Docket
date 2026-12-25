//! Prints what `docket_knowledge::office` reads from each file given, one JSON line per file
//! (`scripts/qa/rust/office_equivalence.py`). `--heuristic` counts tokens as Python does without a tokenizer.

use docket_knowledge::office::{parse, Counter, Options, Outcome};
use serde_json::json;

fn main() {
    let mut options = Options::default();
    for path in std::env::args().skip(1) {
        if path == "--heuristic" {
            options.counter = Counter::Heuristic;
            continue;
        }
        let bytes = std::fs::read(&path).expect("a readable file");
        let line = match parse(&path, &bytes, &options) {
            Outcome::SendToPython(reason) => json!({"path": path, "refused": reason.0}),
            Outcome::Parsed(parsed) => json!({
                "path": path,
                "recipe_id": parsed.recipe.id(),
                "units": parsed.units.iter().map(|u| json!({
                    "unit_index": u.unit_index, "heading": u.heading, "text": u.text,
                    "content_hash": u.content_hash, "unit_kind": u.unit_kind, "locator_json": u.locator_json,
                })).collect::<Vec<_>>(),
                "chunks": parsed.chunks.iter().map(|c| json!({
                    "evidence_unit_index": c.evidence_unit_index, "ordinal": c.ordinal, "heading": c.heading,
                    "text": c.text, "content_hash": c.content_hash, "provenance": c.provenance,
                })).collect::<Vec<_>>(),
                "structure": parsed.structure,
            }),
        };
        println!("{line}");
    }
}
