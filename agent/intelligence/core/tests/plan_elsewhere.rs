//! When a question the tables cannot account for is answered from text instead, and when it must still be asked about.

use docket_core::plan::text_need;
use docket_core::query::{Passage, Row, Table, TableInfo};

fn table(source: &str, csv: &str) -> Table {
    let mut lines = csv
        .lines()
        .map(|l| l.split('|').map(str::to_string).collect::<Vec<_>>());
    let columns = lines.next().unwrap();
    let rows: Vec<Row> = lines
        .enumerate()
        .map(|(i, cells)| Row {
            row_id: format!("r{i}"),
            chunk_id: Some(format!("c{i}")),
            cell_chunk_ids: vec![],
            cells,
        })
        .collect();
    Table {
        info: TableInfo {
            table_id: source.into(),
            version_id: "v-table".into(),
            source_id: "s".into(),
            source_name: source.into(),
            name: "Table 1".into(),
            columns,
            row_count: rows.len(),
            terms: Default::default(),
        },
        rows,
        plain_spreadsheet: false,
        file: None,
    }
}

fn passage(source: &str, version: &str, text: &str) -> Passage {
    Passage {
        chunk_id: format!("{source}-{}", text.len()),
        source_id: "s".into(),
        version_id: version.into(),
        document_id: None,
        source_name: source.into(),
        citation_label: format!("[{source}]"),
        text: text.into(),
        score: 1.0,
        page: None,
        section: None,
    }
}

const ORDERS: &str = "Company|Units|Revenue\nAcme|120|1200.50\nBeta|80|640.00";
const TEXT: &str =
    "Regional results. The North region revenue was 1,100. The South region revenue was 2,300.";

fn answered_by_text(question: &str, passages: &[Passage]) -> bool {
    text_need(question, &[table("orders.csv", ORDERS)])
        .and_then(|need| need.met_by(passages))
        .is_some()
}

#[test]
fn a_heading_match_alone_does_not_keep_a_question_from_the_text_that_states_it() {
    let text = [passage("regions.txt", "v-text", TEXT)];
    assert!(answered_by_text(
        "What is the combined revenue of the North and South regions?",
        &text
    ));
}

#[test]
fn two_documents_may_each_state_part_of_the_subject() {
    let text = [
        passage("atlas.txt", "v-a", "Atlas revenue was 40."),
        passage("borealis.txt", "v-b", "Borealis revenue was 55."),
    ];
    assert!(answered_by_text(
        "What is the combined revenue of Atlas and Borealis?",
        &text
    ));
}

#[test]
fn a_question_about_the_table_stays_with_the_table() {
    let text = [passage(
        "notes.txt",
        "v-text",
        "Zeta revenue was 500 units in the orders.",
    )];
    for question in [
        // a row of the table, the file, the column that names rows, or the word "table"
        "What is the total revenue of Acme and Zeta?",
        "What is the revenue of Zeta in orders?",
        "What is the revenue of the company Zeta?",
        "What is the revenue of Zeta in the table?",
    ] {
        assert!(!answered_by_text(question, &text), "{question}");
    }
}

#[test]
fn text_that_does_not_state_what_is_missing_changes_nothing() {
    let question = "What is the combined revenue of the North and South regions?";
    for passages in [
        vec![],
        vec![passage(
            "regions.txt",
            "v-text",
            "The North region revenue was 1,100.",
        )],
        // the names without a figure, or without the measure asked about
        vec![passage(
            "regions.txt",
            "v-text",
            "North and South region revenue is reviewed yearly.",
        )],
        vec![passage(
            "regions.txt",
            "v-text",
            "North and South regions opened 2 stores.",
        )],
        // another spreadsheet's cells, and the engaged table's own text
        vec![passage("other.csv", "v-other", TEXT)],
        vec![passage("orders.txt", "v-table", TEXT)],
    ] {
        assert!(!answered_by_text(question, &passages), "{passages:?}");
    }
}

#[test]
fn a_period_the_table_cannot_fix_is_something_the_text_must_state() {
    let text = [passage(
        "history.txt",
        "v-text",
        "Acme Holdings revenue in 2019 was 75.",
    )];
    let tables = [table("sales.csv", "Product|Revenue\nKettle|10\nToaster|20")];
    let need = text_need("What was the revenue in 2019?", &tables);
    assert!(need.and_then(|n| n.met_by(&text)).is_some());
    let need = text_need("What was the revenue in 2021?", &tables);
    assert!(need.and_then(|n| n.met_by(&text)).is_none());
}
