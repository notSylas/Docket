//! The one stored row a question singles out, for reading that row alone where no calculation over rows may be.

use std::collections::BTreeSet;

use crate::query::Table;

use super::intent::{cues, filler, unsupported};
use super::text::{same, words};

/// `(table, row)` when exactly one row is named: it alone holds some word of the question, and it holds every word of the
/// question that any cell of its table holds. A table whose whole name is said is preferred over the others. `None` also
/// for anything that relates several rows (a total, average, difference, comparison, share, exclusion or ranking).
pub fn one_row(question: &str, tables: &[Table]) -> Option<(usize, usize)> {
    let asked = words(question);
    let found = cues(&asked, &mut vec![false; asked.len()]);
    if found.average
        || found.sum
        || found.difference
        || found.change
        || found.percent
        || found.compare
        || asked.iter().any(|w| unsupported(w).is_some())
    {
        return None;
    }
    let held = |words: &BTreeSet<String>, w: &str| words.iter().any(|x| same(x, w));
    let named: Vec<&str> = asked
        .iter()
        .map(String::as_str)
        .filter(|w| !filler(w))
        .collect();
    let said_whole: Vec<bool> = tables
        .iter()
        .map(|t| {
            let name = words(&t.info.name);
            !name.is_empty() && name.iter().all(|w| asked.iter().any(|a| same(a, w)))
        })
        .collect();
    let any_said = said_whole.contains(&true);
    let mut rows = vec![];
    for (t, table) in tables.iter().enumerate() {
        if any_said && !said_whole[t] {
            continue;
        }
        for (r, row) in table.rows.iter().enumerate() {
            let cells: BTreeSet<String> = row
                .cells
                .iter()
                .filter(|c| c.chars().any(char::is_alphabetic))
                .flat_map(|c| words(c))
                .collect();
            rows.push(((t, r), cells));
        }
    }
    let headed: BTreeSet<String> = tables
        .iter()
        .flat_map(|t| &t.info.columns)
        .flat_map(|c| words(c))
        .collect();
    // counted over every row considered, so that a table of one row does not make all its words distinctive
    let holding = |w: &str| rows.iter().filter(|(_, cells)| held(cells, w)).count();
    let present: Vec<&str> = named
        .iter()
        .copied()
        .filter(|w| !held(&headed, w) && holding(w) > 0)
        .collect();
    let rows: Vec<(usize, usize)> = rows
        .iter()
        .filter(|(_, cells)| {
            present.iter().any(|w| holding(w) == 1 && held(cells, w))
                && present.iter().all(|w| held(cells, w))
        })
        .map(|(at, _)| *at)
        .collect();
    match rows[..] {
        [one] => Some(one),
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::query::{Row, TableInfo};

    fn table(name: &str, rows: &[[&str; 3]]) -> Table {
        Table {
            info: TableInfo {
                table_id: name.into(),
                version_id: "v".into(),
                source_id: "s".into(),
                source_name: "stock.xlsx".into(),
                name: name.into(),
                columns: ["Product", "Packs on hand", "Depot"]
                    .map(String::from)
                    .to_vec(),
                row_count: rows.len(),
                terms: Default::default(),
            },
            rows: rows
                .iter()
                .enumerate()
                .map(|(i, r)| Row {
                    row_id: format!("{name}{i}"),
                    chunk_id: None,
                    cells: r.map(String::from).to_vec(),
                    cell_chunk_ids: vec![],
                })
                .collect(),
            plain_spreadsheet: true,
            file: None,
        }
    }

    fn stock() -> Vec<Table> {
        vec![
            table(
                "North Yard",
                &[
                    ["Saline 1 litre", "33", "Main"],
                    ["Cotton swabs", "12", "Main"],
                ],
            ),
            table("South Yard", &[["Saline 1 litre", "72", "Main"]]),
        ]
    }

    #[test]
    fn a_row_named_alone_is_found_and_the_sheet_named_settles_between_two() {
        let tables = stock();
        for (question, row) in [
            (
                "How many packs of saline are on hand at North Yard?",
                (0, 0),
            ),
            (
                "How many packs of saline are on hand at South Yard?",
                (1, 0),
            ),
            ("How many cotton swabs are there?", (0, 1)),
        ] {
            assert_eq!(one_row(question, &tables), Some(row), "{question}");
        }
    }

    #[test]
    fn anything_over_several_rows_singles_out_none() {
        let tables = stock();
        for question in [
            // two sheets hold such a row and neither is named
            "How many packs of saline are on hand?",
            // shared by the rows
            "How many products are at the Main depot?",
            "How many products are listed?",
            // a calculation or exclusion, even where one row is mentioned
            "What is the total of packs at North Yard apart from cotton swabs in all?",
            "What is the average packs on hand excluding cotton swabs?",
            "How many more packs of saline than cotton swabs are at North Yard?",
            // words of two different rows
            "How many cotton and saline packs are at North Yard?",
        ] {
            assert_eq!(one_row(question, &tables), None, "{question}");
        }
    }
}
