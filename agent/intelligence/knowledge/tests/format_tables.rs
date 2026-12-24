//! PDF, DOCX and formatted spreadsheet tables, imported by the Python import process so the stored structure is real,
//! then computed natively and compared with the Python table engine. Scratch folders only. Needs a Python with the
//! package's dependencies: `DOCKET_TEST_PYTHON=.../bin/python`; without it the test says so and passes.

use std::path::{Path, PathBuf};
use std::process::Command;

use docket_core::execute::execute;
use docket_core::plan::{bind, decide, phrase, Decision};
use docket_core::query::{Boundary, Knowledge, ScopeRequest, Table};
use docket_knowledge::{use_pdf_helper, Library};
use serde_json::{json, Value};

fn python(interpreter: &str, args: &[&str]) -> String {
    let here = Path::new(env!("CARGO_MANIFEST_DIR"));
    let root = here.join("../../..");
    let out = Command::new(interpreter)
        .arg(here.join("tests/fixtures/format_tables.py"))
        .args(args)
        .env(
            "PYTHONPATH",
            format!(
                "{}:{}",
                root.join("scripts/alpha").display(),
                root.join("agent/python/src").display()
            ),
        )
        .output()
        .expect("python starts");
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    String::from_utf8(out.stdout).expect("utf-8")
}

/// What one question comes to: the value or per-group values with the unit, or why nothing is computed.
fn ask(question: &str, tables: &[Table], boundary: &Boundary) -> (String, Vec<String>) {
    let plan = match decide(question, tables) {
        Decision::Plan(plan) => plan,
        other => return (format!("no plan: {other:?}"), vec![]),
    };
    let table = tables
        .iter()
        .find(|t| t.info.table_id == plan.table_id)
        .expect("planned table");
    let result = match bind(&plan, table, &boundary.version_ids).and_then(|r| execute(&r)) {
        Ok(result) => result,
        Err(refusal) => return (format!("refused: {}", refusal.message), vec![]),
    };
    let lines = phrase(&plan, table, &result)
        .lines
        .iter()
        .map(|l| l.text.clone())
        .collect();
    let value = result.value.clone().unwrap_or_else(|| {
        result
            .groups
            .iter()
            .map(|g| format!("{}={}", g.group, g.value))
            .collect::<Vec<_>>()
            .join(",")
    });
    (format!("{value} {}", result.unit_label), lines)
}

#[tokio::test]
async fn formats_compute_natively_as_the_python_engine_does() {
    let Ok(interpreter) = std::env::var("DOCKET_TEST_PYTHON") else {
        eprintln!("DOCKET_TEST_PYTHON is not set; formats not checked");
        return;
    };
    // the PDF library of that interpreter's environment
    if std::env::var_os("DOCKET_PDFIUM_LIB").is_none() {
        std::env::set_var("DOCKET_WORKER_CMD", &interpreter);
    }
    use_pdf_helper(env!("CARGO_BIN_EXE_docket-pdf-helper").into());
    let scratch = std::env::temp_dir().join(format!("docket-formats-{}", std::process::id()));
    std::fs::create_dir_all(&scratch).expect("scratch");
    let at = scratch.to_str().expect("utf-8 path").to_string();
    python(&interpreter, &["build", &at]);

    let library = Library::open(scratch.join("data")).expect("library");
    let boundary = library
        .boundary(&ScopeRequest::All)
        .await
        .expect("boundary");
    let mut tables: Vec<Table> = vec![];
    for info in library.tables(&boundary).await.expect("tables") {
        tables.push(
            library
                .table(&info.table_id, &boundary)
                .await
                .expect("table"),
        );
    }
    let named = |file: &str| -> Vec<Table> {
        tables
            .iter()
            .filter(|t| t.info.source_name == file)
            .cloned()
            .collect()
    };

    let cases: Vec<Value> =
        serde_json::from_str(include_str!("fixtures/format_cases.json")).expect("cases");
    let mut failures = vec![];
    let mut compared: Vec<(Value, String)> = vec![];
    for case in &cases {
        let file = case["file"].as_str().expect("file");
        let question = case["question"].as_str().expect("question");
        let (found, lines) = ask(question, &named(file), &boundary);
        let wanted = case["native"].as_str().expect("native");
        let said = case["lines"].as_str().unwrap_or_default();
        if !found.starts_with(wanted) || !lines.join("\n").contains(said) {
            failures.push(format!(
                "{file}: {question}\n  wanted {wanted}\n  found  {found}\n  {lines:?}"
            ));
        }
        if !case["python"].is_null() {
            compared.push((case.clone(), found));
        }
    }

    let plans = scratch.join("plans.json");
    let wanted: Vec<Value> = compared
        .iter()
        .map(|(c, _)| json!({"file": c["file"], "plan": c["python"]}))
        .collect();
    std::fs::write(&plans, Value::Array(wanted).to_string()).expect("plans");
    let out = python(
        &interpreter,
        &["python", &at, plans.to_str().expect("utf-8 path")],
    );
    let engine: Vec<Value> =
        serde_json::from_str(out.lines().last().expect("output")).expect("json");
    for ((case, native), python) in compared.iter().zip(&engine) {
        println!(
            "{} | {} | native {native} | python value={} groups={} unit={} refused={}",
            case["file"],
            case["question"],
            python["value"],
            python["groups"],
            python["unit"],
            python["refused"]
        );
        let value = python["value"].as_str().map(str::to_string);
        let agrees = match value {
            Some(value) => native.starts_with(&format!("{value} ")),
            None => false,
        };
        if case["agree"] == true && !agrees {
            failures.push(format!(
                "differs from Python: {case}\n  native {native}\n  python {python}"
            ));
        }
    }
    // a record that says another figure than its page prints is not computed over
    let clinics = &named("clinics.pdf")[0].info;
    let record = scratch.join(format!(
        "data/evidence_store/structure/v1/{}.json",
        clinics.version_id
    ));
    let stored = std::fs::read_to_string(&record).expect("record");
    assert!(stored.contains("\"96\""));
    std::fs::write(&record, stored.replace("\"96\"", "\"99\"")).expect("tamper");
    let read = library
        .table(&clinics.table_id, &boundary)
        .await
        .expect("table");
    let refused = read.file.and_then(|f| f.refused).unwrap_or_default();
    assert!(refused.contains("does not show"), "{refused:?}");

    let kept: PathBuf = scratch.clone();
    assert!(
        failures.is_empty(),
        "{}\nscratch: {}",
        failures.join("\n"),
        kept.display()
    );
    std::fs::remove_dir_all(&scratch).expect("cleanup");
}
