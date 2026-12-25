//! The native reading and chunking of text, Markdown and CSV files against the Python one, over generated files.
//! Skipped without the Python environment (`DOCKET_QA_PYTHON`, or `agent/python/.venv`). A file the native side leaves
//! to Python is allowed; one it reads differently is not.

use std::path::PathBuf;
use std::process::Command;

use docket_knowledge::import::{is_binary, prepare, Counter, Kind, OfficeSettings};

/// A fixed, seeded sequence.
struct Random(u64);

impl Random {
    fn below(&mut self, n: usize) -> usize {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        (self.0 % n as u64) as usize
    }

    fn pick<'a>(&mut self, of: &[&'a str]) -> &'a str {
        of[self.below(of.len())]
    }
}

fn field(r: &mut Random) -> String {
    let plain = r.pick(&[
        "",
        "a",
        "Name",
        "12",
        "-3.5",
        "1,200",
        "$4",
        "(7)",
        "12 %",
        "nan",
        "1+2j",
        " x ",
        "é",
        "two words",
        "2026-01-02",
        "O'Neil",
        "#",
        "a;b",
        "a|b",
        "a:b",
        "x\ty",
        "99",
    ]);
    match r.below(10) {
        0 => format!("\"{plain}\""),
        1 => format!("\"{plain}, \"\"q\"\"\""),
        2 => format!("'{plain}'"),
        3 => format!("\"{plain}\nmore\""),
        _ => plain.to_string(),
    }
}

fn csv(r: &mut Random) -> String {
    let delimiter = r.pick(&[",", ",", ";", "\t", "|", ", "]);
    let (width, height) = (1 + r.below(5), 1 + r.below(30));
    let ending = r.pick(&["\n", "\r\n", "\r"]);
    let mut out = String::new();
    for _ in 0..height {
        let width = if r.below(8) == 0 {
            1 + r.below(6)
        } else {
            width
        };
        let row: Vec<String> = (0..width).map(|_| field(r)).collect();
        out.push_str(&row.join(delimiter));
        out.push_str(ending);
    }
    out
}

fn prose(r: &mut Random, markdown: bool) -> String {
    let mut out = String::new();
    for _ in 0..1 + r.below(120) {
        out.push_str(r.pick(&[
            "word",
            " ",
            " ",
            "  ",
            "\n",
            "\n\n",
            "\r\n",
            "Ünï",
            "東京",
            "12345",
            "'s",
            "...",
            "don't",
            "\x0c",
            "\u{2028}",
            "\u{a0}",
            "e\u{301}",
            "—",
            "😀",
            "supercalifragilistic",
        ]));
        if markdown && r.below(6) == 0 {
            out.push_str(r.pick(&[
                "\n# Top\n",
                "\n## Sub ##\n",
                "\n### Third\n",
                "\n```\n",
                "\n~~~~\n",
                "\n#none\n",
                "\n#\n",
            ]));
        }
    }
    out
}

fn python() -> Option<PathBuf> {
    std::env::var_os("DOCKET_QA_PYTHON")
        .map(PathBuf::from)
        .or_else(|| {
            Some(PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../python/.venv/bin/python"))
        })
        .filter(|p| p.is_file())
}

#[test]
fn files_are_read_and_cut_as_python_reads_them() {
    let Some(python) = python() else {
        eprintln!("skipped: no Python environment");
        return;
    };
    let folder = std::env::temp_dir().join(format!("docket-import-text-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&folder);
    std::fs::create_dir_all(&folder).unwrap();
    let source = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../python/src");
    let mut checked = 0;
    let mut left = 0;
    let mut wrong = Vec::new();
    for (tokenizer, cap) in [("heuristic", 24), ("Qwen/Qwen3-Embedding-0.6B", 16)] {
        let Ok(counter) = Counter::load(tokenizer) else {
            eprintln!("skipped: {tokenizer} is not cached");
            continue;
        };
        let mut r = Random(0x9e37_79b9_7f4a_7c15);
        for i in 0..600 {
            let (extension, text) = match i % 4 {
                0 => ("txt", prose(&mut r, false)),
                1 => ("md", prose(&mut r, true)),
                _ => ("csv", csv(&mut r)),
            };
            std::fs::write(folder.join(format!("{i:04}.{extension}")), text).unwrap();
        }
        let mut command = Command::new(&python);
        command
            .arg(PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/import_text.py"))
            .arg(&folder)
            .arg(cap.to_string())
            .env("PYTHONPATH", &source)
            .env("DOCKET_EMBED_TOKENIZER", tokenizer)
            .env("DOCKET_DATA_DIR", folder.join("no-library"))
            .env("HF_HUB_OFFLINE", "1");
        let output = command.output().unwrap();
        assert!(
            output.status.success(),
            "{}",
            String::from_utf8_lossy(&output.stderr)
        );
        let expected: serde_json::Value = serde_json::from_slice(&output.stdout).unwrap();
        for (name, expected) in expected.as_object().unwrap() {
            let bytes = std::fs::read(folder.join(name)).unwrap();
            let kind = Kind::of(name).unwrap();
            let prepared = match is_binary(&bytes) {
                Ok(false) => prepare(
                    &bytes,
                    name,
                    kind,
                    &counter,
                    OfficeSettings {
                        max_tokens: cap,
                        period_context: true,
                        experimental_headings: false,
                    },
                )
                .ok(),
                _ => None,
            };
            let Some(prepared) = prepared else {
                left += 1;
                continue;
            };
            checked += 1;
            let found: Vec<serde_json::Value> = prepared
                .units()
                .map(|(text, locator, heading)| serde_json::json!([text, locator, heading]))
                .collect();
            if expected != &serde_json::Value::Array(found.clone()) {
                wrong.push(format!(
                    "{tokenizer} {name}: {:?}\n python {expected}\n rust {found:?}",
                    String::from_utf8_lossy(&bytes)
                ));
            }
        }
    }
    let _ = std::fs::remove_dir_all(&folder);
    eprintln!("compared {checked} files, left {left} to Python");
    assert!(
        wrong.is_empty(),
        "{} differ, first:\n{}",
        wrong.len(),
        wrong[0]
    );
    assert!(
        checked == 0 || left < checked / 4,
        "{left} left to Python of {checked}"
    );
}
