//! Prints what `docket_knowledge::office` reads from each file given, one JSON line per file
//! (`scripts/qa/rust/office_equivalence.py`). Tokens are counted with the cached embedding tokenizer, or as the flags
//! say: `--heuristic` as Python does without one, `--bounded` as when it is absent here. `--count` instead prints the
//! exact token count of every string in a JSON array read from standard input.

use docket_knowledge::office::{parse, Counter, Options, Outcome};
use docket_knowledge::tokens::{EmbeddingTokenizer, DEFAULT_EMBED_TOKENIZER};
use serde_json::json;

fn main() {
    let tokenizer = EmbeddingTokenizer::cached(DEFAULT_EMBED_TOKENIZER);
    let mut options = Options {
        counter: Counter::of(DEFAULT_EMBED_TOKENIZER, tokenizer.as_deref()),
        ..Options::default()
    };
    for path in std::env::args().skip(1) {
        match path.as_str() {
            "--heuristic" => options.counter = Counter::Heuristic,
            "--bounded" => options.counter = Counter::Bounded,
            "--count" => {
                let tokenizer = tokenizer.as_deref().expect("a cached tokenizer");
                let texts: Vec<String> =
                    serde_json::from_reader(std::io::stdin()).expect("a JSON array of strings");
                let counts: Vec<_> = texts.iter().map(|t| tokenizer.count(t)).collect();
                println!("{}", json!(counts));
                return;
            }
            _ => dump(&path, &options),
        }
    }
}

fn dump(path: &str, options: &Options) {
    let bytes = std::fs::read(path).expect("a readable file");
    let line = match parse(path, &bytes, options) {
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
