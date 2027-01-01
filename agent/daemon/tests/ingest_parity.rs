//! The native ingestion modules against the Python code they stand beside, on temporary directories. Needs a Python
//! with the package's dependencies: `DOCKET_TEST_PYTHON=.../bin/python`; without it the tests say so and pass.
// These drive Unix sockets, shell stand-ins and permission bits.
#![cfg(unix)]

use std::path::{Path, PathBuf};
use std::process::Command;

use docketd::ingest::discover::discover;
use docketd::ingest::recovery::{settle_interrupted, Recovery};
use docketd::ingest::specialist::{extract, SpecialistError};

fn python(data_dir: &Path, args: &[&str]) -> Option<String> {
    let Ok(interpreter) = std::env::var("DOCKET_TEST_PYTHON") else {
        eprintln!("DOCKET_TEST_PYTHON is not set; parity not checked");
        return None;
    };
    let daemon = Path::new(env!("CARGO_MANIFEST_DIR"));
    let out = Command::new(interpreter)
        .arg(daemon.join("tests/fixtures/ingest_parity.py"))
        .args(args)
        .env("PYTHONPATH", daemon.join("../python/src"))
        .env("DOCKET_ISOLATED", "1")
        .env("DOCKET_DATA_DIR", data_dir)
        .output()
        .expect("python starts");
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    Some(String::from_utf8(out.stdout).expect("utf-8"))
}

fn write(root: &Path, name: &str, bytes: &[u8]) {
    let path = root.join(name);
    std::fs::create_dir_all(path.parent().unwrap()).unwrap();
    std::fs::write(path, bytes).unwrap();
}

#[test]
fn discovery_finds_what_python_finds() {
    let dir = tempfile::tempdir().unwrap();
    let root = dir.path().join(".hidden/venv-root");
    for name in [
        "a.txt",
        "B.TXT",
        "notes/b.md",
        "notes/draft-1.md",
        "notes/draft-x.md",
        "notes/keep/c.csv",
        ".git/d.txt",
        "venv3/e.txt",
        "venv3/deep/f.txt",
        "venvironment/g.txt",
        "x.egg-info/h.txt",
        "private/i.txt",
        "sub/private/j.txt",
        "anchored/k.txt",
        "sub/anchored/l.txt",
        "~$lock.docx",
        ".secret.txt",
        "photo.png",
        "archive.zip",
        "code.py",
        "noext",
        "gone.txt",
        "old.xlsm",
    ] {
        write(&root, name, b"words\n");
    }
    write(&root, "fake.pdf", b"not a pdf");
    write(&root, "real.pdf", b"%PDF-1.7\n");
    write(&root, "binary.txt", b"\x00\x01\x02");
    write(
        &root,
        ".docketignore",
        b"# comment\nprivate/\n/anchored\nnotes/draft-[0-9]*\n!negated\n",
    );
    std::os::unix::fs::symlink(root.join("notes"), root.join("linked")).unwrap();
    std::os::unix::fs::symlink(root.join("a.txt"), root.join("alias.txt")).unwrap();
    std::os::unix::fs::symlink(root.join("missing"), root.join("broken.txt")).unwrap();
    let rules = [
        r#"{}"#,
        r#"{"exclude":["*.csv","B.*"],"ignored_files":["gone.txt","notes\\b.md"]}"#,
        r#"{"include":["notes/keep/*"]}"#,
        r#"{"include":["*.md","sub"]}"#,
    ];
    for rules in rules {
        let Some(expected) = python(dir.path(), &["discover", root.to_str().unwrap(), rules])
        else {
            return;
        };
        let found = discover(&root, Some(rules), true).unwrap();
        let relative = |paths: &[PathBuf]| -> Vec<String> {
            paths
                .iter()
                .map(|p| {
                    p.strip_prefix(&root)
                        .unwrap()
                        .to_string_lossy()
                        .into_owned()
                })
                .collect()
        };
        let mut unsupported = relative(&found.unsupported);
        unsupported.sort();
        let ours = serde_json::json!({
            "files": relative(&found.files), "dirs_skipped": found.dirs_skipped,
            "files_skipped": found.files_skipped, "invalid": relative(&found.invalid),
            "invalid_skipped": found.invalid_skipped, "unsupported": unsupported,
            "unsupported_other": found.unsupported_other,
        });
        let theirs: serde_json::Value = serde_json::from_str(&expected).unwrap();
        assert_eq!(ours, theirs, "{rules}");
    }
}

/// Every row of every table, without the lock notes and timestamps a run adds.
fn rows(data_dir: &Path) -> Vec<String> {
    let db = rusqlite::Connection::open(data_dir.join("docket.sqlite3")).unwrap();
    let tables: Vec<String> = db
        .prepare("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")
        .unwrap()
        .query_map([], |r| r.get(0))
        .unwrap()
        .collect::<Result<_, _>>()
        .unwrap();
    let mut out = Vec::new();
    for table in tables {
        let mut statement = db.prepare(&format!("SELECT * FROM \"{table}\"")).unwrap();
        let width = statement.column_count();
        let mut found = statement.query([]).unwrap();
        while let Some(row) = found.next().unwrap() {
            let values: Vec<rusqlite::types::Value> =
                (0..width).map(|i| row.get(i).unwrap()).collect();
            out.push(format!("{table} {values:?}"));
        }
    }
    out.sort();
    out
}

fn copy(from: &Path, to: &Path) {
    std::fs::create_dir_all(to).unwrap();
    for entry in std::fs::read_dir(from).unwrap() {
        let entry = entry.unwrap();
        let target = to.join(entry.file_name());
        if entry.file_type().unwrap().is_dir() {
            copy(&entry.path(), &target);
        } else {
            std::fs::copy(entry.path(), target).unwrap();
        }
    }
}

#[test]
fn an_interrupted_import_is_settled_as_python_settles_it() {
    let dir = tempfile::tempdir().unwrap();
    let data = dir.path().canonicalize().unwrap().join("data");
    if python(&data, &["library", data.to_str().unwrap()]).is_none() {
        return;
    }
    // Both start from the same bytes, at the same path: stored paths are absolute.
    let before = dir.path().join("before");
    copy(&data, &before);
    python(&data, &["recover", data.to_str().unwrap()]).unwrap();
    let by_python = rows(&data);
    std::fs::remove_dir_all(&data).unwrap();
    copy(&before, &data);
    assert_eq!(docket_knowledge::recovery_needed(&data), Some("stale_copy"));
    assert_eq!(settle_interrupted(&data), Recovery::Settled(2));
    assert_eq!(rows(&data), by_python);
    assert!(!data.join("imports/.import-1-1.tmp").exists());
    assert!(data.join("imports/cut.txt").exists());
    assert_eq!(docket_knowledge::recovery_needed(&data), None);

    // A version that already has rows needs the index: nothing is changed.
    std::fs::remove_dir_all(&data).unwrap();
    copy(&before, &data);
    let db = rusqlite::Connection::open(data.join("docket.sqlite3")).unwrap();
    db.execute(
        "INSERT INTO evidence_units (id, evidence_version_id, unit_index, content_hash, unit_kind) \
         SELECT 'eu_x', id, 0, 'h', 'section' FROM evidence_versions \
         WHERE status = 'PENDING' ORDER BY rowid DESC LIMIT 1",
        [],
    )
    .unwrap();
    drop(db);
    let untouched = rows(&data);
    assert_eq!(
        settle_interrupted(&data),
        Recovery::NeedsPython("partly_indexed")
    );
    assert_eq!(rows(&data), untouched);
}

#[tokio::test]
async fn the_specialist_answers_the_native_caller() {
    let Ok(interpreter) = std::env::var("DOCKET_TEST_PYTHON") else {
        eprintln!("DOCKET_TEST_PYTHON is not set; the boundary was not checked");
        return;
    };
    let dir = tempfile::tempdir().unwrap();
    write(dir.path(), "t.csv", b"item,cost\nrent,120\n");
    write(dir.path(), "x.pdf", b"not a pdf");
    let source = Path::new(env!("CARGO_MANIFEST_DIR")).join("../python/src");
    let command = [
        "/usr/bin/env".to_string(),
        format!("PYTHONPATH={}", source.display()),
        format!("DOCKET_DATA_DIR={}", dir.path().join("data").display()),
        interpreter,
        "-m".to_string(),
        "docket.documents.specialist".to_string(),
    ];
    let limit = std::time::Duration::from_secs(120);
    let extraction = extract(&command, &dir.path().join("t.csv"), limit)
        .await
        .unwrap();
    assert_eq!(extraction.family, "text");
    assert!(extraction.chunks.iter().any(|c| c.text.contains("120")));
    assert!(extraction.manifest.contains_key("decoded_text"));
    assert_eq!(
        extract(&command, &dir.path().join("x.pdf"), limit)
            .await
            .unwrap_err(),
        SpecialistError::Refused("invalid_file".into())
    );
    // Extraction never opens a library.
    assert!(!dir.path().join("data").exists());
}

/// CSV rows are cut into the same passages, with the same locators and recipe, by both importers.
#[tokio::test]
async fn csv_rows_are_chunked_as_python_chunks_them() {
    use docket_knowledge::import::{content_hash, prepare, Counter, Kind, OfficeSettings};

    let Ok(interpreter) = std::env::var("DOCKET_TEST_PYTHON") else {
        eprintln!("DOCKET_TEST_PYTHON is not set; parity not checked");
        return;
    };
    let dir = tempfile::tempdir().unwrap();
    let source = Path::new(env!("CARGO_MANIFEST_DIR")).join("../python/src");
    let wide_head: Vec<String> = (0..60).map(|i| format!("field number {i}")).collect();
    let mut wide: Vec<String> = (0..60).map(|i| format!("value{i}")).collect();
    wide[7] = "a long remark ".repeat(40);
    wide[9] = "x".repeat(300);
    wide[11] = String::new();
    let files = [
        "region,quarter,sales\nNorth,Q3,203100\n,Q4,\n".to_string(),
        "name;note\nAda;\"two\nlines; and a semicolon\"\n".to_string(),
        "0012,0034\n0056,0078,0090\n".to_string(),
        format!("{}\n{}\n", wide_head.join(","), wide.join(",")),
    ];
    for cap in [512usize, 40] {
        for (n, text) in files.iter().enumerate() {
            let name = format!("f{n}.csv");
            write(dir.path(), &name, text.as_bytes());
            let command = [
                "/usr/bin/env".to_string(),
                format!("PYTHONPATH={}", source.display()),
                format!("DOCKET_DATA_DIR={}", dir.path().join("data").display()),
                "DOCKET_EMBED_TOKENIZER=heuristic".to_string(),
                format!("DOCKET_CHUNK_MAX_TOKENS={cap}"),
                interpreter.clone(),
                "-m".to_string(),
                "docket.documents.specialist".to_string(),
            ];
            let limit = std::time::Duration::from_secs(120);
            let theirs = extract(&command, &dir.path().join(&name), limit)
                .await
                .unwrap();
            let settings = OfficeSettings {
                max_tokens: cap,
                period_context: true,
                experimental_headings: false,
            };
            let ours = prepare(
                text.as_bytes(),
                &name,
                Kind::Csv,
                &Counter::Heuristic,
                settings,
            )
            .unwrap();
            let ours: Vec<_> = ours
                .units()
                .map(|(text, locator, heading)| {
                    let locator: serde_json::Value = serde_json::from_str(locator).unwrap();
                    (
                        text.to_string(),
                        locator,
                        heading.map(str::to_string),
                        content_hash(text.as_bytes()),
                    )
                })
                .collect();
            let theirs: Vec<_> = theirs
                .units
                .into_iter()
                .map(|u| {
                    let locator: serde_json::Value =
                        serde_json::from_str(u.locator_json.as_deref().unwrap()).unwrap();
                    (u.text, locator, u.heading, u.content_hash)
                })
                .collect();
            assert_eq!(ours, theirs, "file {n}, cap {cap}");
        }
    }
}
