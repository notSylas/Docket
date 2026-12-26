//! Everyday phrasings of the same figures (audit A14, A16). What is not understood is asked back in words that help.

use docket_core::execute::execute;
use docket_core::plan::{bind, decide, phrase, Decision};
use docket_core::query::{Row, Table, TableInfo};

fn table(source: &str, csv: &str) -> Table {
    let mut lines = csv
        .trim()
        .lines()
        .map(|l| l.trim().split('|').map(str::to_string).collect::<Vec<_>>());
    let columns = lines.next().unwrap();
    let rows: Vec<Row> = lines
        .enumerate()
        .map(|(i, cells)| Row {
            row_id: format!("{source}-r{i}"),
            chunk_id: Some(format!("{source}-c{i}")),
            cell_chunk_ids: vec![],
            cells,
        })
        .collect();
    Table {
        info: TableInfo {
            table_id: source.into(),
            version_id: "v1".into(),
            source_id: "s".into(),
            source_name: source.into(),
            name: String::new(),
            columns,
            row_count: rows.len(),
            terms: Default::default(),
        },
        rows,
        plain_spreadsheet: false,
        file: None,
    }
}

fn sales() -> Table {
    table(
        "sales.csv",
        "Month|Region|Net Sales (USD)
         January|North|90
         February|North|120
         March|North|10
         January|South|60
         February|South|75
         March|South|5",
    )
}

/// The figure, or why there is none.
fn ask(question: &str) -> Result<String, String> {
    let t = sales();
    match decide(question, std::slice::from_ref(&t)) {
        Decision::Plan(plan) => bind(&plan, &t, &["v1".into()])
            .and_then(|request| execute(&request))
            .map(|r| r.value.unwrap_or_default())
            .map_err(|refusal| refusal.message),
        Decision::Clarify(why) | Decision::Unsupported(why) => Err(why),
        other => Err(format!("{other:?}")),
    }
}

fn gives(question: &str, figure: &str) {
    assert_eq!(ask(question), Ok(figure.to_string()), "{question}");
}

#[test]
fn small_talk_and_common_verbs_carry_no_condition() {
    gives("Sum up net sales", "360");
    gives("Add up the net sales for South", "140");
    gives("Hey, what's the total of net sales", "360");
    gives("Could you give me February net sales for South?", "75");
    gives("South's net sales in February", "75");
    gives(
        "How much came in as net sales in February for the South?",
        "75",
    );
}

#[test]
fn a_quarter_over_monthly_rows_is_added_up_only_when_a_total_is_asked_for() {
    gives("What were total net sales in Q1?", "360");
    gives("Total net sales for South in Q1", "140");
    let why = ask("Net sales for South in Q1").unwrap_err();
    assert!(why.contains("total"), "{why}");
    let why = ask("Total net sales in Q2").unwrap_err();
    assert!(why.contains("Q2"), "{why}");
}

#[test]
fn a_spelled_quarter_is_read_and_a_fiscal_one_is_not() {
    gives("What were total net sales in the first quarter?", "360");
    gives("Total net sales for South in the 1st quarter", "140");
    assert!(ask("Total net sales in the second quarter").is_err());
    let why = ask("Total net sales in the first quarter of the financial year").unwrap_err();
    assert!(why.contains("first") || why.contains("financial"), "{why}");
}

#[test]
fn what_is_not_understood_is_said_usefully() {
    let why = ask("Net sales for South in February 2026").unwrap_err();
    assert!(why.contains("2026") && !why.contains("february"), "{why}");
    let why = ask("Total net sales for Nroth").unwrap_err();
    assert!(why.contains("did you mean \"North\""), "{why}");
    let why = ask("Which month had the highest net sales?").unwrap_err();
    assert!(why.contains("total") && why.contains("single row"), "{why}");
    // a word with nothing close to it gets no guess
    let why = ask("Total net sales for Atlantis").unwrap_err();
    assert!(!why.contains("did you mean"), "{why}");
}

#[test]
fn the_figure_is_said_in_a_sentence_with_the_period_as_written() {
    let t = sales();
    let question = "What are total net sales for South in february?";
    let Decision::Plan(plan) = decide(question, std::slice::from_ref(&t)) else {
        panic!("no plan");
    };
    let result = execute(&bind(&plan, &t, &["v1".into()]).unwrap()).unwrap();
    let first = phrase(&plan, &t, &result).lines[0].text.clone();
    assert!(
        first.starts_with("The total Net Sales (USD) where ") && first.contains("February"),
        "{first}"
    );
    assert!(first.ends_with("is 75 USD (1 row)."), "{first}");
}
