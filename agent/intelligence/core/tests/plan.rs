//! What the planner does with a question it must not simply answer, and the path from plan to verified figure.

use docket_core::contract::{Operation, RefusalCode};
use docket_core::execute::execute;
use docket_core::plan::{accept, bind, decide, phrase, Decision, Plan};
use docket_core::query::{QueryError, Row, Table, TableInfo};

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
        "Month|Region|Gross Sales (USD)|Net Sales (USD)
         January|North|100|90
         February|North|150|120
         January|South|70|60
         February|South|80|75",
    )
}

fn plan(question: &str, tables: &[Table]) -> Plan {
    match decide(question, tables) {
        Decision::Plan(plan) => plan,
        other => panic!("{question}: {other:?}"),
    }
}

fn value(question: &str, table: &Table) -> String {
    let plan = plan(question, std::slice::from_ref(table));
    let request = bind(&plan, table, &["v1".into()]).unwrap();
    execute(&request).unwrap().value.unwrap()
}

/// No question here may produce a figure.
fn kind(question: &str, tables: &[Table]) -> &'static str {
    match decide(question, tables) {
        Decision::Plan(plan) => panic!("{question}: planned {plan:?}"),
        Decision::Choose(_) => "choose",
        Decision::Clarify(_) => "clarify",
        Decision::Unsupported(_) => "unsupported",
        Decision::NotApplicable => "not applicable",
    }
}

#[test]
fn answers_what_is_unambiguous() {
    let t = sales();
    assert_eq!(
        value("What were the net sales for North in February?", &t),
        "120"
    );
    assert_eq!(value("What is the total gross sales for South?", &t), "150");
    assert_eq!(value("Total net sales in January", &t), "150");
    assert_eq!(
        value(
            "How much did net sales change from January to February in the North?",
            &t
        ),
        "30"
    );
    assert_eq!(
        value(
            "What is the difference between gross sales and net sales for South in January?",
            &t
        ),
        "10"
    );
    assert_eq!(
        value(
            "What was the percentage change in gross sales from January to February for North?",
            &t
        ),
        "50.0"
    );
}

#[test]
fn asks_instead_of_picking() {
    let t = [sales()];
    // two columns match the same word
    assert_eq!(
        kind("What were the sales for North in January?", &t),
        "clarify"
    );
    // two rows match
    assert_eq!(kind("What were the net sales in January?", &t), "clarify");
    // two files could answer
    let mut other = sales();
    other.info.table_id = "copy".into();
    other.info.source_name = "sales-old.csv".into();
    assert_eq!(
        kind("What is the total net sales?", &[sales(), other]),
        "clarify"
    );
}

#[test]
fn never_drops_a_condition() {
    let t = [sales()];
    for question in [
        "What is the total net sales for East?",
        "What is the total net sales in 2025?",
        "What is the total net sales in March?",
        "What is the total net sales for North and East?",
        "What is the total online net sales?",
        "What is the total net sales last month?",
        "What is the median net sales?",
        "What is the average total net sales?",
        "What is the total net sales for the East region?",
    ] {
        assert!(
            matches!(kind(question, &t), "clarify" | "unsupported"),
            "{question}: {}",
            kind(question, &t)
        );
    }
}

#[test]
fn leaves_prose_questions_to_retrieval() {
    let t = [sales()];
    for question in [
        "Why did net sales fall in February?",
        "What does the contract say about termination?",
        "Who manages the North region?",
        "How many days of notice does the contract require for termination?",
    ] {
        assert_eq!(kind(question, &t), "not applicable", "{question}");
    }
}

#[test]
fn a_model_only_picks_among_listed_plans() {
    let t = sales();
    let Decision::Choose(selection) =
        decide("How much did we earn in total?", std::slice::from_ref(&t))
    else {
        panic!("expected a choice");
    };
    let request = selection.request();
    assert_eq!(selection.candidates.len(), 2);
    assert_eq!(
        request.schema.unwrap()["properties"]["choice"]["enum"],
        serde_json::json!(["c1", "c2", "none"])
    );
    assert!(request.prompt.contains("Net Sales (USD)") && !request.prompt.contains("120"));
    let Ok(Decision::Plan(chosen)) = accept(&selection, r#" {"choice":"c2"} "#) else {
        panic!("c2 is offered");
    };
    assert_eq!(chosen, selection.candidates[1].plan);
    assert!(matches!(
        accept(&selection, r#"{"choice":"none"}"#),
        Ok(Decision::Unsupported(_))
    ));
    for reply in [
        r#"{"choice":"c3"}"#,
        r#"{"choice":"c1","value":"5"}"#,
        r#"{"operation":"sum","column":"Net Sales (USD)"}"#,
        "c1",
        "```json\n{\"choice\":\"c1\"}\n```",
    ] {
        assert!(
            matches!(accept(&selection, reply), Err(QueryError::Model(_))),
            "{reply}"
        );
    }
}

#[test]
fn binding_fails_closed() {
    let t = sales();
    let chosen = plan("What is the total net sales?", std::slice::from_ref(&t));
    let code =
        |table: &Table, authorized: &[String]| bind(&chosen, table, authorized).unwrap_err().code;
    assert_eq!(code(&t, &[]), RefusalCode::Unauthorized);
    let mut uncited = t.clone();
    uncited.rows[0].chunk_id = None;
    assert_eq!(
        code(&uncited, &["v1".into()]),
        RefusalCode::IncompleteCoverage
    );
    let mut partial = t.clone();
    partial.rows.pop();
    assert_eq!(
        code(&partial, &["v1".into()]),
        RefusalCode::IncompleteCoverage
    );
    let mut blank = t.clone();
    blank.rows[1].cells[3] = String::new();
    assert_eq!(code(&blank, &["v1".into()]), RefusalCode::MissingValues);
    let mut other = t.clone();
    other.info.version_id = "v2".into();
    assert_eq!(code(&other, &["v1".into()]), RefusalCode::InvalidPlan);
}

#[test]
fn only_files_whose_units_it_can_see() {
    let mut t = sales();
    t.info.source_name = "sales.xlsx".into();
    assert_eq!(kind("What is the total net sales?", &[t]), "unsupported");
}

#[test]
fn units_and_number_forms_are_not_guessed() {
    let mixed = table("p.csv", "Item|Price\nA|$5\nB|€6");
    let chosen = plan("What is the total price?", std::slice::from_ref(&mixed));
    let request = bind(&chosen, &mixed, &["v1".into()]).unwrap();
    assert_eq!(
        execute(&request).unwrap_err().code,
        RefusalCode::IncompatibleUnits
    );
    let comma = table("q.csv", "Item|Price\nA|1,25\nB|1,250");
    let chosen = plan("What is the total price?", std::slice::from_ref(&comma));
    assert_eq!(
        bind(&chosen, &comma, &["v1".into()]).unwrap_err().code,
        RefusalCode::MissingValues
    );
}

#[test]
fn phrases_the_verified_figure_with_its_passages() {
    let t = table(
        "s.csv",
        "Month|Sales (USD)\nJanuary|1,200\nFebruary|950\nTotal|2,150",
    );
    let chosen = plan("What is the total sales?", std::slice::from_ref(&t));
    assert_eq!(chosen.operation, Operation::Sum);
    let result = execute(&bind(&chosen, &t, &["v1".into()]).unwrap()).unwrap();
    let said = phrase(&chosen, &t, &result);
    assert_eq!(said.chunk_ids, ["s.csv-c0", "s.csv-c1"]);
    assert_eq!(
        said.lines[0].text,
        "The total Sales (USD) is 2,150 USD (2 rows)."
    );
    assert!(said.lines[1]
        .text
        .contains("printed total (Total) was left out"));
}

#[test]
fn does_not_take_a_near_miss_for_the_column() {
    let returns = table("r.csv", "Month|Sales Returns\nJanuary|5\nFebruary|6");
    assert_eq!(kind("What is the total sales?", &[returns]), "choose");
    let t = [sales()];
    for question in [
        "How many regions are there?",
        "How many months had net sales?",
        "Which region had the highest net sales?",
        "What is the total net sales from North to South?",
    ] {
        assert_eq!(kind(question, &t), "unsupported", "{question}");
    }
    let named = plan("Which month had the highest net sales for North?", &t);
    let result = execute(&bind(&named, &t[0], &["v1".into()]).unwrap()).unwrap();
    assert!(phrase(&named, &t[0], &result).lines[0]
        .text
        .starts_with("February, North has the highest Net Sales (USD)"));
}

#[test]
fn a_figure_cites_the_cell_it_was_read_from() {
    let mut row = Row {
        row_id: "r0".into(),
        chunk_id: Some("row".into()),
        cell_chunk_ids: vec![Some("name".into()), None],
        cells: vec!["Acme".into(), "5".into()],
    };
    assert_eq!(row.cell_chunk(0).map(String::as_str), Some("name"));
    assert_eq!(row.cell_chunk(1), None, "never the row's passage instead");
    row.cell_chunk_ids.clear();
    assert_eq!(row.cell_chunk(1).map(String::as_str), Some("row"));
}

fn said(question: &str, table: &Table) -> (Vec<String>, Vec<String>) {
    let chosen = plan(question, std::slice::from_ref(table));
    let result = execute(&bind(&chosen, table, &["v1".into()]).unwrap()).unwrap();
    let phrased = phrase(&chosen, table, &result);
    let lines = phrased.lines.into_iter().map(|l| l.text).collect();
    (lines, phrased.chunk_ids)
}

fn menu() -> Table {
    table(
        "Harbor-Menu-Prices.csv",
        "Item|Price (USD)|Daily Units
         Sourdough loaf|7.50|40
         Rye loaf|8.25|22
         Cinnamon roll|4.00|65
         Almond croissant|5.25|30",
    )
}

#[test]
fn a_file_named_in_full_is_not_a_second_column() {
    let t = menu();
    assert_eq!(
        value("What is the total Daily Units in Harbor Menu Prices?", &t),
        "157"
    );
    assert_eq!(value("Total Price in Harbor Menu Prices", &t), "25.00");
}

#[test]
fn a_threshold_keeps_only_the_rows_that_meet_it() {
    let t = menu();
    let (lines, chunks) = said("Which items have daily units over 30?", &t);
    assert_eq!(lines[0], "2 rows where Daily Units is over 30:");
    assert_eq!(lines[2], "- Cinnamon roll: Daily Units 65");
    assert_eq!(chunks.len(), 2);
    assert_eq!(
        value("How many items have daily units of at least 30?", &t),
        "3"
    );
    assert_eq!(
        value(
            "What is the total daily units for items with price under 8?",
            &t
        ),
        "135"
    );
    let t = [t];
    for question in [
        "Which items have daily units over 100?",
        "Which items sell more than 30?",
        "What is the total daily units over 30 thousand?",
    ] {
        assert!(
            matches!(
                kind(question, &t),
                "clarify" | "unsupported" | "not applicable"
            ),
            "{question}: {}",
            kind(question, &t)
        );
    }
}

#[test]
fn groups_rows_and_picks_a_group() {
    let t = sales();
    let (lines, _) = said("What are the total net sales by region?", &t);
    assert_eq!(lines[0], "By Region, total Net Sales (USD):");
    assert_eq!(lines[1], "- North: 210 USD");
    assert_eq!(lines[2], "- South: 135 USD");
    let (lines, chunks) = said("Which region had the highest total net sales?", &t);
    assert_eq!(
        lines[0],
        "North has the highest total Net Sales (USD) by Region: 210 USD"
    );
    assert_eq!(chunks.len(), 4);
    let (lines, _) = said("What is the average net sales per region?", &t);
    assert_eq!(lines[2], "- South: 67.5 USD");
    let t = [t];
    for question in [
        "What is the highest net sales by region?",
        "What is the change in net sales by region?",
    ] {
        assert!(
            matches!(kind(question, &t), "clarify" | "unsupported"),
            "{question}: {}",
            kind(question, &t)
        );
    }
}

#[test]
fn exclusion_share_and_two_conditions_over_the_sales_table() {
    let t = sales();
    assert_eq!(
        value("What is the total net sales excluding North?", &t),
        "135"
    );
    let share = lines("What share of net sales is North?", &t);
    assert!(share.contains("60.87% (rounded)"), "{share}");
    let filtered = lines("What are the total net sales over 100 by region?", &t);
    assert!(
        filtered.contains("North: 120 USD") && !filtered.contains("South:"),
        "{filtered}"
    );
}

fn shops() -> Table {
    table(
        "shops.csv",
        "Shop|Region|Units|Revenue (USD)|Cost (USD)
         Alder|North|120|1200|700
         Birch|North|80|640|410
         Cedar|South|45|310|150
         Dogwood|South|200|2100|1300
         Elm|West|120|990|500",
    )
}

fn lines(question: &str, table: &Table) -> String {
    let plan = plan(question, std::slice::from_ref(table));
    let request = bind(&plan, table, &["v1".into()]).unwrap();
    let result = execute(&request).unwrap();
    let phrased = phrase(&plan, table, &result);
    let said: Vec<String> = phrased.lines.into_iter().map(|l| l.text).collect();
    said.join("\n")
}

#[test]
fn conditions_that_narrow_the_rows_are_applied_and_stated() {
    let t = shops();
    let total = "What is the total revenue";
    assert_eq!(value(&format!("{total} except North?"), &t), "3400");
    assert_eq!(
        value(&format!("{total} excluding Alder and Birch?"), &t),
        "3400"
    );
    assert_eq!(value(&format!("{total} other than South?"), &t), "2830");
    let between = format!("{total} for shops with units over 50 and under 150?");
    assert_eq!(value(&between, &t), "2830");
    let said = lines(&between, &t);
    assert!(
        said.contains("Units is over 50 and Units is under 150"),
        "{said}"
    );
    assert_eq!(
        kind(&format!("{total} with units over 100 or under 50?"), &[t]),
        "unsupported"
    );
}

#[test]
fn ranking_lists_positions_and_every_tie() {
    let t = shops();
    let top = lines("Which are the top 3 shops by revenue?", &t);
    assert!(
        top.contains("1. Dogwood") && top.contains("3. Elm") && !top.contains("Birch"),
        "{top}"
    );
    let second = lines("Which shop has the second highest units?", &t);
    assert!(
        second.contains("2. Alder") && second.contains("2. Elm") && !second.contains("Dogwood"),
        "{second}"
    );
    // rows sharing a name are only ranked as totals or averages when the question says which
    assert_eq!(
        kind(
            "Which are the top 2 regions by revenue?",
            std::slice::from_ref(&t)
        ),
        "clarify"
    );
    let regions = lines("Which are the top 2 regions by total revenue?", &t);
    assert!(
        regions.contains("1. South: 2,410 USD") && regions.contains("2. North: 1,840 USD"),
        "{regions}"
    );
}

#[test]
fn shares_and_added_columns_are_computed_only_when_the_words_say_so() {
    let t = shops();
    let share = lines("What percentage of total revenue is North?", &t);
    assert!(share.contains("35.11% (rounded)"), "{share}");
    let own = lines("What is cost as a percentage of revenue for Cedar?", &t);
    assert!(own.contains("48.39%"), "{own}");
    assert_eq!(value("What is revenue plus cost for Alder?", &t), "1900");
    assert_eq!(
        kind("What is the total revenue and cost for Alder?", &[t]),
        "clarify"
    );
}

#[test]
fn reads_indian_grouping_abbreviated_scales_and_an_overall_row() {
    let t = table(
        "lakh.csv",
        "Region|Sales (INR)\nNorth|1,23,456\nSouth|2,00,000",
    );
    assert_eq!(value("what is the total sales", &t), "323456");
    // A figure in billions and one in millions are not the same unit.
    let t = table(
        "mixed.csv",
        "Region|Revenue ($bn)|Cost (USD mn)\nNorth|3|200",
    );
    let abstains = !matches!(
        decide("revenue minus cost for North", std::slice::from_ref(&t)),
        Decision::Plan(_)
    ) || {
        let plan = plan("revenue minus cost for North", std::slice::from_ref(&t));
        bind(&plan, &t, &["v1".into()]).map_or(true, |request| execute(&request).is_err())
    };
    assert!(abstains);
    let t = table(
        "count.csv",
        "Region|Sales (USD)\nNorth|10\nSouth|20\nEast|30\nOverall|60",
    );
    assert_eq!(value("how many regions are there", &t), "3");
    assert_eq!(value("what is the total sales", &t), "60");
}

#[test]
fn a_light_verb_before_a_superlative_is_read_only_beside_a_column_named_in_full() {
    let t = table("orders.csv", "Company|Units\nAcme|300\nBeta|120\nCanto|45");
    plan(
        "Which company sold the fewest Units?",
        std::slice::from_ref(&t),
    );
    plan(
        "Which company handled the most Units?",
        std::slice::from_ref(&t),
    );
    // the column says something else was counted
    let returns = table("returns.csv", "Company|Units Returned\nAcme|3\nBeta|1");
    kind("Which company sold the fewest Units?", &[returns]);
    // a verb that may name a different figure is not skipped
    kind("Which company returned the fewest Units?", &[t]);
}

#[test]
fn a_unit_column_that_names_business_units_names_the_rows() {
    let t = table(
        "finance.csv",
        "Unit|Revenue ($bn)|Cost (USD mn)\nAtlas|3|200\nBoreal|2|150",
    );
    assert_eq!(value("What is the Revenue for Atlas?", &t), "3");
    // units of measure stay units, whatever else the table holds
    let stock = table("stock.csv", "Unit|Price\nkg|3\nlitres|2");
    kind("What is the Price for kg?", &[stock]);
}

/// A comma-separated file without a header record, as the library hands it over.
fn headerless() -> Table {
    let mut t = table(
        "stock.csv",
        "Column 1|Column 2|Column 3
         lantern|12|40
         hawser|7|55",
    );
    t.info.version_id = "v2".into();
    t.info.table_id = "stock".into();
    t.file = Some(docket_core::query::FileReading {
        refused: Some("the table has no header that can be read reliably".into()),
        headerless: true,
        ..Default::default()
    });
    t
}

#[test]
fn a_headerless_file_does_not_block_questions_about_anything_else() {
    let both = [sales(), headerless()];
    assert_eq!(
        plan("What were the net sales for North in February?", &both).table_id,
        "sales.csv"
    );
    for question in [
        "Who is the lighthouse keeper?",
        "How much is the harbour fee?",
        "Why was the lantern moved?",
    ] {
        assert_eq!(kind(question, &both), "not applicable", "{question}");
        assert_eq!(
            kind(question, &[headerless()]),
            "not applicable",
            "{question}"
        );
    }
}

#[test]
fn a_question_about_a_headerless_file_is_still_refused() {
    for question in [
        "What is the total in stock.csv?",
        "What is listed in the stock.csv file?",
        "How many lantern are there?",
        "What is the sum of column 2?",
    ] {
        for tables in [vec![headerless()], vec![sales(), headerless()]] {
            assert_eq!(kind(question, &tables), "unsupported", "{question}");
        }
    }
    // asked of that file alone, with nothing in the question to name it
    let only = ["v2".to_string()];
    let more = ["v1".to_string(), "v2".to_string()];
    let ask = |versions: &[String]| {
        docket_core::plan::headerless_scope("What is the total?", &[headerless()], versions)
    };
    assert!(ask(&only).is_some());
    assert!(ask(&more).is_none());
    assert!(ask(&[]).is_none());
}

fn invoice() -> Table {
    table(
        "invoice_AB-1.csv",
        "Goods|Quantity|Price GBP|Line GBP
         Lifting strop 6 m|4|132.00|528.00
         Wire rope 10 mm metre|60|3.40|204.00
         Thimble pack|5|11.00|55.00",
    )
}

#[test]
fn part_of_a_row_name_never_offers_a_figure_over_every_row() {
    let t = invoice();
    let decision = decide(
        "How many lifting strops were billed on invoice AB-1?",
        std::slice::from_ref(&t),
    );
    let Decision::Choose(selection) = decision else {
        panic!("expected a choice, got {decision:?}");
    };
    assert!(
        selection
            .candidates
            .iter()
            .all(|c| c.plan.cells.len() == 1 && c.plan.cells[0].row_id == t.rows[0].row_id),
        "{:?}",
        selection.candidates
    );
    let quantity = &selection.candidates[0].plan;
    let request = bind(quantity, &t, &["v1".into()]).unwrap();
    assert_eq!(execute(&request).unwrap().value.unwrap(), "4");
    // words of two rows, or one two rows share, are asked back rather than added over everything
    let t = [table(
        "invoice_AB-2.csv",
        "Goods|Quantity
         Lifting strop 6 m|4
         Lifting strop 8 m|2
         Thimble pack|5",
    )];
    for question in [
        "How many lifting strops were billed on invoice AB-2?",
        "How many thimble strops were billed on invoice AB-2?",
    ] {
        assert_eq!(kind(question, &t), "clarify", "{question}");
    }
}

#[test]
fn one_word_of_a_row_name_does_not_pick_the_row_while_other_words_are_unread() {
    let costs = [table(
        "costs.csv",
        "Item|Quantity|Value GBP|Cost GBP
         Order handling|1|40|30
         Site clearance|2|900|700
         Thimble pack|5|55|40",
    )];
    for question in [
        "What is the total order value?",
        "What is the total site cost?",
        "What is the total besides thimbles?",
        "What is the total minus thimbles?",
        "What is the total ignoring thimbles?",
        "What is the total omitting thimbles?",
        "What is the total leaving out thimbles?",
        "What is the total quantity besides thimbles?",
    ] {
        let decision = decide(question, &costs);
        assert!(
            matches!(
                decision,
                Decision::Clarify(_) | Decision::Unsupported(_) | Decision::NotApplicable
            ),
            "{question}: {decision:?}"
        );
    }
    // a whole row name after an exclusion word still leaves that row out
    for word in ["besides", "minus", "ignoring", "omitting", "leaving out"] {
        let question = format!("What is the total quantity {word} thimble pack?");
        assert_eq!(value(&question, &costs[0]), "3", "{question}");
    }
}
