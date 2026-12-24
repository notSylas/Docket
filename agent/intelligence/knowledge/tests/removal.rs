//! Document removal against the Python implementation over one scratch library: what Python still finds afterwards,
//! interrupted removals finished across the two, and the writer lock during a real Python import. Skips without the
//! package's virtual environment (`DOCKET_TEST_PYTHON` names another).

use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant};

use docket_core::query::QueryError;
use docket_knowledge::{
    finish_removals, list_documents, lock_library, native_read_blocker, remove_document,
    remove_document_with, DocumentQuery, Removal, Step,
};
use serde_json::{json, Value};

struct Scratch(PathBuf);

impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

struct Library {
    python: PathBuf,
    root: Scratch,
    data: PathBuf,
    ids: Value,
    source: String,
}

fn repository() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../../..")
}

fn python_command(python: &Path, command: &str, data: &Path, rest: &[&str]) -> Command {
    let root = repository();
    let path = std::env::join_paths([root.join("scripts/alpha"), root.join("agent/python/src")])
        .expect("path");
    let mut built = Command::new(python);
    built
        .arg(Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/removal.py"))
        .arg(command)
        .arg(data)
        .args(rest)
        .env("PYTHONPATH", path);
    built
}

fn last_line(output: &std::process::Output) -> Value {
    assert!(
        output.status.success(),
        "python failed: {}",
        String::from_utf8_lossy(&output.stderr)
    );
    let text = String::from_utf8_lossy(&output.stdout);
    serde_json::from_str(text.lines().last().expect("a reply")).expect("json")
}

impl Library {
    fn build(name: &str) -> Option<Self> {
        let python = std::env::var_os("DOCKET_TEST_PYTHON")
            .map(PathBuf::from)
            .unwrap_or_else(|| repository().join("agent/python/.venv/bin/python"));
        if !python.is_file() {
            eprintln!("skipped: no Python environment at {}", python.display());
            return None;
        }
        let root = std::env::temp_dir().join(format!("dk-removal-{name}-{}", std::process::id()));
        std::fs::create_dir_all(&root).expect("scratch");
        let root = Scratch(root.canonicalize().expect("scratch"));
        let data = root.0.join("data");
        let files = root.0.join("userfiles");
        let built = python_command(&python, "build", &data, &[files.to_str().expect("path")])
            .output()
            .expect("python");
        let built = last_line(&built);
        Some(Self {
            python,
            data,
            root,
            ids: built["ids"].clone(),
            source: built["source"].as_str().expect("source").into(),
        })
    }

    fn id(&self, name: &str) -> String {
        self.ids[name].as_str().expect("document").into()
    }

    fn python(&self, command: &str, rest: &[&str]) -> Value {
        last_line(
            &python_command(&self.python, command, &self.data, rest)
                .output()
                .expect("python"),
        )
    }

    fn listed(&self) -> Vec<String> {
        let reply = list_documents(&self.data, &DocumentQuery::default()).expect("list");
        let mut names: Vec<String> = reply["documents"]
            .as_array()
            .expect("documents")
            .iter()
            .map(|d| d["name"].as_str().expect("name").into())
            .collect();
        names.sort();
        names
    }

    fn assert_gone(&self, seen: &Value) {
        assert_eq!(seen["documents"], json!(["keep.txt", "osprey.txt"]));
        assert_eq!(
            seen["keyword"],
            json!({"zebrafinch": 0, "heron": 1, "osprey": 1})
        );
        assert_eq!(seen["vector_canary"], json!(false));
        assert_eq!(seen["vector_rows"], json!(2));
        assert_eq!(seen["bytes"], json!([]));
        assert_eq!(seen["pending"], json!(0));
    }
}

#[test]
fn a_removed_document_is_gone_for_both_and_the_users_file_stays() {
    let Some(library) = Library::build("plain") else {
        return;
    };
    assert_ne!(library.python("verify", &[])["bytes"], json!([]));
    let done = remove_document(&library.data, &library.id("secret.txt")).expect("remove");
    let Removal::Removed {
        name,
        original_kept,
        version_ids,
        source_id,
    } = done
    else {
        panic!("{done:?}");
    };
    assert_eq!((name.as_str(), original_kept), ("secret.txt", true));
    assert_eq!((version_ids.len(), &source_id), (1, &library.source));
    assert!(library.root.0.join("userfiles/secret.txt").is_file());
    library.assert_gone(&library.python("verify", &[]));
    assert_eq!(library.listed(), ["keep.txt", "osprey.txt"]);
    // A rescan by Python honours the ignore entry Rust wrote.
    library.assert_gone(&library.python("rescan", &[&library.source]));
    assert_eq!(
        remove_document(&library.data, &library.id("secret.txt")).expect("again"),
        Removal::NotFound
    );
    assert_eq!(
        remove_document(&library.data, "doc_../../x").expect("bad id"),
        Removal::NotFound
    );

    // An imported document: Docket's copy goes, the file it was imported from stays.
    let done = remove_document(&library.data, &library.id("osprey.txt")).expect("remove");
    assert!(matches!(
        done,
        Removal::Removed {
            original_kept: false,
            ..
        }
    ));
    assert!(!library.data.join("imports/osprey.txt").exists());
    assert!(library.root.0.join("to-import/osprey.txt").is_file());
    let seen = library.python("verify", &[]);
    assert_eq!(seen["documents"], json!(["keep.txt"]));
    assert_eq!(seen["vector_rows"], json!(1));
}

#[test]
fn a_removal_stopped_after_any_step_is_never_served_and_finishes() {
    for (number, stop) in [
        Step::Journalled,
        Step::Superseded,
        Step::Recorded,
        Step::Unindexed,
        Step::RowsDeleted,
        Step::BytesDeleted,
        Step::Compacted,
    ]
    .into_iter()
    .enumerate()
    {
        let Some(library) = Library::build(&format!("stop{number}")) else {
            return;
        };
        let stopped = remove_document_with(
            &library.data,
            &library.id("secret.txt"),
            Duration::ZERO,
            &mut |step| {
                if step == stop {
                    Err(QueryError::Storage("power cut".into()))
                } else {
                    Ok(())
                }
            },
        );
        assert!(stopped.is_err(), "{stop:?}");
        assert_eq!(
            native_read_blocker(&library.data),
            Some("pending_removal"),
            "{stop:?}"
        );
        // With only the journal written the rows are untouched, as in Python: the blocker above keeps readers out.
        if stop != Step::Journalled {
            assert!(
                !library.listed().contains(&"secret.txt".to_string()),
                "{stop:?}"
            );
        }
        // Both implementations finish what Rust began.
        if number % 2 == 0 {
            assert_eq!(finish_removals(&library.data).expect("finish"), Some(1));
            library.assert_gone(&library.python("verify", &[]));
        } else {
            let seen = library.python("resume", &[]);
            assert_eq!(seen["resumed"], json!(1), "{stop:?}");
            library.assert_gone(&seen);
        }
        assert_eq!(native_read_blocker(&library.data), None, "{stop:?}");
    }
}

#[test]
fn rust_finishes_what_python_began() {
    for step in ["delete_structures", "_compact"] {
        let Some(library) = Library::build(step) else {
            return;
        };
        library.python("interrupt", &[&library.id("secret.txt"), step]);
        assert_eq!(finish_removals(&library.data).expect("finish"), Some(1));
        library.assert_gone(&library.python("verify", &[]));
    }
}

fn wait_for(path: &Path, child: &mut Child) {
    let deadline = Instant::now() + Duration::from_secs(120);
    while !path.exists() {
        assert!(
            child.try_wait().expect("child").is_none(),
            "python ended early"
        );
        assert!(Instant::now() < deadline, "python never started the import");
        std::thread::sleep(Duration::from_millis(20));
    }
}

#[test]
fn no_removal_overlaps_a_python_import_and_no_python_writer_overlaps_rust() {
    let Some(library) = Library::build("lock") else {
        return;
    };
    let root = &library.root.0;
    let (started, release) = (root.join("started"), root.join("release"));
    let incoming = root.join("to-import/late.txt");
    std::fs::write(&incoming, "The kestrel notice is dated 3 May.\n").expect("file");
    let paths: Vec<&str> = [&started, &release, &incoming]
        .iter()
        .map(|p| p.to_str().expect("path"))
        .collect();
    let mut import = python_command(&library.python, "import-slowly", &library.data, &paths)
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .expect("python");
    wait_for(&started, &mut import);

    let target = library.id("secret.txt");
    let tried = remove_document_with(
        &library.data,
        &target,
        Duration::from_millis(300),
        &mut |_| Ok(()),
    )
    .expect("remove");
    assert_eq!(tried, Removal::Busy);
    assert_eq!(
        native_read_blocker(&library.data),
        None,
        "nothing was journalled"
    );
    assert!(library.listed().contains(&"secret.txt".to_string()));

    std::fs::write(&release, "").expect("release");
    let seen = last_line(&import.wait_with_output().expect("import"));
    assert!(seen["documents"]
        .as_array()
        .expect("documents")
        .contains(&json!("late.txt")));

    let held = lock_library(&library.data, "a rust write", Duration::ZERO)
        .expect("lock")
        .expect("free");
    assert_eq!(
        library.python("try-lock", &[]),
        json!({"locked": false, "owner": "a rust write"})
    );
    drop(held);
    assert_eq!(library.python("try-lock", &[]), json!({"locked": true}));
    assert!(matches!(
        remove_document(&library.data, &target).expect("remove"),
        Removal::Removed { .. }
    ));
}
