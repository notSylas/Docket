//! The daemon's own import against a library the Python pipeline made. Skipped without the Python environment
//! (`DOCKET_TEST_PYTHON`, or `agent/python/.venv`). No model: the embeddings are made here.

use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::atomic::AtomicBool;
use std::time::Duration;

use docketd::ingest::locks;
use docketd::ingest::native::{self, Outcome, Settings};
use serde_json::Value;

struct Library {
    _dir: tempfile::TempDir,
    data: PathBuf,
    files: PathBuf,
}

impl Library {
    fn new() -> Option<Self> {
        let repository = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
        let python = std::env::var_os("DOCKET_TEST_PYTHON")
            .map(PathBuf::from)
            .unwrap_or_else(|| repository.join("agent/python/.venv/bin/python"));
        if !python.is_file() {
            eprintln!("skipped: no Python environment at {}", python.display());
            return None;
        }
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path().canonicalize().unwrap();
        let (data, files) = (root.join("data"), root.join("files"));
        std::fs::create_dir(&files).unwrap();
        std::fs::write(
            files.join("seed.txt"),
            "The heron handbook grants 18 days.\n",
        )
        .unwrap();
        let path = std::env::join_paths([
            repository.join("scripts/alpha"),
            repository.join("agent/python/src"),
        ])
        .unwrap();
        let built = Command::new(python)
            .arg(Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/native_import.py"))
            .arg(&data)
            .arg(files.join("seed.txt"))
            .env("PYTHONPATH", path)
            .output()
            .unwrap();
        assert!(
            built.status.success(),
            "{}",
            String::from_utf8_lossy(&built.stderr)
        );
        Some(Self {
            _dir: dir,
            data,
            files,
        })
    }

    /// The `done` event of one file imported by the daemon; `during` runs while its passages are embedded.
    fn import(&self, name: &str, max_tokens: &str, during: &mut dyn FnMut(&Path)) -> Value {
        let settings = Settings::from_vars(
            &self.data,
            [
                ("DOCKET_EMBED_TOKENIZER".into(), "heuristic".into()),
                ("DOCKET_CHUNK_MAX_TOKENS".into(), max_tokens.into()),
            ],
        )
        .unwrap();
        let mut done = Value::Null;
        let mut embed = |texts: &[String]| {
            if texts != ["probe"] {
                during(&self.data);
            }
            Ok(vec![vec![0.125; 64]; texts.len()])
        };
        let outcome = native::run(
            &settings,
            &[self.files.join(name).to_string_lossy().into_owned()],
            &mut embed,
            &mut |event| {
                if event["phase"] == "done" {
                    done = event;
                }
            },
            &AtomicBool::new(false),
        );
        assert_eq!(outcome, Outcome::Done);
        done
    }

    fn write(&self, name: &str, text: &str) {
        std::fs::write(self.files.join(name), text).unwrap();
    }

    fn count(&self, sql: &str) -> i64 {
        rusqlite::Connection::open(self.data.join("docket.sqlite3"))
            .unwrap()
            .query_row(sql, [], |r| r.get(0))
            .unwrap()
    }
}

#[test]
fn a_changed_chunking_rebuilds_and_an_unchanged_one_does_not() {
    let Some(library) = Library::new() else {
        return;
    };
    let nothing = &mut |_: &Path| {};
    // Read by Python with the same settings: nothing to do.
    assert_eq!(
        library.import("seed.txt", "512", nothing)["status"],
        "unchanged"
    );
    assert_eq!(
        library.import("seed.txt", "4", nothing)["status"],
        "ingested"
    );
    assert_eq!(
        library.import("seed.txt", "4", nothing)["status"],
        "unchanged"
    );
}

#[test]
fn a_file_with_nothing_to_search_is_not_reported_as_imported() {
    let Some(library) = Library::new() else {
        return;
    };
    library.write("blank.txt", "   \n\n\t\n");
    let done = library.import("blank.txt", "512", &mut |_| {});
    assert_eq!(done["status"], "failed");
    assert_eq!(done["message"], "No searchable text was found in this file");
}

#[test]
fn others_can_write_to_the_library_while_passages_are_embedded() {
    let Some(library) = Library::new() else {
        return;
    };
    library.write("a.txt", "The osprey memo moves the review.\n");
    let mut free = false;
    let done = library.import("a.txt", "512", &mut |data| {
        free = locks::writer_lock(data, "removing a document", Duration::ZERO).is_ok();
    });
    assert!(free, "the writer lock was held across the model request");
    assert_eq!(done["status"], "ingested");

    // What another writer retired meanwhile is not brought back.
    library.write("b.txt", "The plover memo.\n");
    let done = library.import("b.txt", "512", &mut |data| {
        rusqlite::Connection::open(data.join("docket.sqlite3"))
            .unwrap()
            .execute(
                "UPDATE evidence_versions SET status = 'SUPERSEDED' WHERE file_path LIKE '%/b.txt'",
                [],
            )
            .unwrap();
    });
    assert_eq!(done["status"], "failed");
    assert_eq!(
        library.count("SELECT COUNT(*) FROM chunks c JOIN evidence_versions v ON v.id = c.evidence_version_id WHERE v.file_path LIKE '%/b.txt'"),
        0
    );
}
