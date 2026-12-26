//! The native planner against the Python engine on the same files and questions (`fixtures/plan_parity/generate.py`).
//! Every case either agrees on the figure and the cells read, or is one of the listed differences.

use std::collections::BTreeMap;

use docket_core::execute::execute;
use docket_core::plan::{bind, decide, Decision};
use docket_core::query::{Row, Table, TableInfo};
use serde_json::Value;

fn table(name: &str, rows: &[Vec<String>]) -> Table {
    Table {
        info: TableInfo {
            table_id: name.into(),
            version_id: "v1".into(),
            source_id: "src".into(),
            source_name: name.into(),
            name: name.into(),
            columns: rows[0].clone(),
            row_count: rows.len() - 1,
            terms: Default::default(),
        },
        rows: rows[1..]
            .iter()
            .enumerate()
            .map(|(i, cells)| Row {
                row_id: format!("r{i}"),
                chunk_id: Some(format!("c{i}")),
                cell_chunk_ids: vec![],
                cells: cells.clone(),
            })
            .collect(),
        plain_spreadsheet: false,
        file: None,
    }
}

/// `agree`, `both refuse`, or how they differ.
fn compare(python: &Value, table: &Table, question: &str) -> String {
    let answered = python.get("value").is_some();
    let python_refuses = !answered || python["checks"] != "accepted";
    let kind = match decide(question, std::slice::from_ref(table)) {
        Decision::Plan(plan) => match bind(&plan, table, &["v1".to_string()])
            .and_then(|request| execute(&request))
        {
            Ok(result) => {
                if python_refuses {
                    return format!("native answers {:?}, Python refuses", result.value);
                }
                let read: Vec<String> = plan
                    .cells
                    .iter()
                    .map(|c| {
                        let row = table.rows.iter().find(|r| r.row_id == c.row_id).unwrap();
                        row.cells[c.column].clone()
                    })
                    .collect();
                // a Python extremum or count reports no single value, or counts rows: compare what was read
                let theirs: Vec<String> = serde_json::from_value(python["read"].clone()).unwrap();
                let extremum = python["operation"] == "extremum_lookup";
                if extremum {
                    let winner = result.winners[0].split('/').next().unwrap().to_string();
                    let index: u64 = winner[1..].parse().unwrap();
                    return if python["rows"][0] == index {
                        "agree".into()
                    } else {
                        format!(
                            "different row: native {index}, Python {}",
                            python["rows"][0]
                        )
                    };
                }
                let value = result.value.clone();
                if value.as_deref() != python["value"].as_str() && !python["value"].is_null() {
                    return format!("value: native {value:?}, Python {}", python["value"]);
                }
                if python["value"].is_null()
                    && value.as_deref() != theirs.first().map(|s| s.replace(',', "")).as_deref()
                {
                    return format!("lookup: native {value:?}, Python {theirs:?}");
                }
                // the engine lists the extreme rows first; which cells were read is what matters
                let sorted = |mut cells: Vec<String>| {
                    cells.sort();
                    cells
                };
                let (read, theirs) = (sorted(read), sorted(theirs));
                if python["operation"] != "count" && read != theirs {
                    return format!("cells: native {read:?}, Python {theirs:?}");
                }
                if let Some(unit) = python["unit"].as_str() {
                    if unit != result.unit_label {
                        return format!("unit: native {}, Python {unit}", result.unit_label);
                    }
                }
                return "agree".into();
            }
            Err(refusal) => format!("refuses ({:?})", refusal.code),
        },
        Decision::Clarify(_) => "asks".into(),
        Decision::Unsupported(_) => "unsupported".into(),
        Decision::Choose(_) => "leaves it to the model".into(),
        Decision::NotApplicable => "not a table question".into(),
    };
    if python_refuses {
        "both refuse".into()
    } else {
        format!("native {kind}, Python answers {}", python["value"])
    }
}

#[test]
fn agrees_with_python_except_where_listed() {
    let fixtures: Value =
        serde_json::from_str(include_str!("fixtures/plan_parity/cases.json")).unwrap();
    let tables: BTreeMap<String, Vec<Vec<String>>> =
        serde_json::from_value(fixtures["tables"].clone()).unwrap();
    let mut counts = BTreeMap::new();
    let mut differences = Vec::new();
    for case in fixtures["cases"].as_array().unwrap() {
        let file = case["file"].as_str().unwrap();
        let question = case["question"].as_str().unwrap();
        let outcome = compare(&case["python"], &table(file, &tables[file]), question);
        if outcome == "agree" || outcome == "both refuse" {
            *counts.entry(outcome).or_insert(0) += 1;
        } else {
            differences.push(format!("{question} :: {outcome}"));
        }
    }
    println!("{counts:?}, {} differences", differences.len());
    for line in &differences {
        println!("  {line}");
    }
    assert_eq!(differences, KNOWN_DIFFERENCES);
}

const KNOWN_DIFFERENCES: &[&str] = &[
    // Python's plan checks refuse an extremum lookup whose returned column is the row name; 1,410 is March's figure
    "Which month had the highest sales? :: native answers Some(\"1410\"), Python refuses",
    // Python refuses a month range as a list it cannot ground (period binding off); 1,200 + 950 + 1,410 = 3,560
    "What were the total sales from January to March? :: native answers Some(\"3560\"), Python refuses",
    // as the first: the lowest headcount is Harbour's 7
    "Which branch has the lowest headcount? :: native answers Some(\"7\"), Python refuses",
    // Python does not read "July 2025" as the stored "2025-07" without its date flag
    "What was the output for North in July 2025? :: native answers Some(\"200.25\"), Python refuses",
    "What is the total loss in June 2025? :: native answers Some(\"4\"), Python refuses",
    // Python refuses any sum beside the printed Total line; it is left out here, as is March
    "What are the total sales excluding March? :: native answers Some(\"3140\"), Python refuses",
    // Python counts the printed Total line as a month over 1,000; January and March are the two that are
    "Which months had sales over 1000? :: value: native Some(\"2\"), Python \"3\"",
];
