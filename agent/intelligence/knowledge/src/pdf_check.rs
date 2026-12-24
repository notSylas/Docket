//! Whether a PDF table is what its pages show: the row integrity and page agreement checks of
//! `intelligence/tables/integrity.py`, ported. Any doubt refuses the whole table.

use std::collections::{BTreeMap, BTreeSet};
use std::path::Path;

use serde_json::Value;

use crate::pdf_helper;
use crate::pdfium::{self, Document, Page};
use crate::tables::text;

/// Most rows the page checks compare with one another.
const MAX_ROWS: usize = 2_000;
const PADDING: f64 = 1.0;
const PAGE_EDGE: f64 = 0.2;
const SIDE_SLACK: f64 = 0.08;
const CLIP_WIDEN: f64 = 4.0;
const STRAY_EDGE: &str = ",.;:'\"`|";

fn list<'a>(value: &'a Value, key: &str) -> &'a [Value] {
    value[key].as_array().map_or(&[], Vec::as_slice)
}

#[derive(Clone, Copy)]
struct BBox {
    l: f64,
    r: f64,
    t: f64,
    b: f64,
    top_left: bool,
}

impl BBox {
    fn read(value: &Value) -> Option<Self> {
        Some(BBox {
            l: value["l"].as_f64()?,
            r: value["r"].as_f64()?,
            t: value["t"].as_f64()?,
            b: value["b"].as_f64()?,
            top_left: value["origin"] == "TOPLEFT",
        })
    }

    /// `(bottom, top)` measured up from the foot of a page of this height.
    fn upward(&self, height: f64) -> (f64, f64) {
        if self.top_left {
            (height - self.b, height - self.t)
        } else {
            (self.b, self.t)
        }
    }
}

fn dash(c: char) -> char {
    match c {
        '\u{2014}' | '\u{2013}' | '\u{2212}' | '\u{2012}' | '\u{2010}' | '\u{2011}' => '-',
        other => other,
    }
}

fn squeezed(value: &str) -> String {
    value
        .chars()
        .filter(|c| !c.is_whitespace() && !matches!(c, '\u{ad}' | '\u{fffe}'))
        .map(dash)
        .collect()
}

fn centred(page: &Page, area: BBox) -> String {
    let (bottom, top) = area.upward(page.height);
    page.glyphs()
        .iter()
        .filter(|g| {
            (area.l - PADDING..=area.r + PADDING).contains(&g.x)
                && (bottom - PADDING..=top + PADDING).contains(&g.y)
        })
        .map(|g| g.ch)
        .collect()
}

/// Whether the page shows `value` in the cell's box, allowing only for stray edge punctuation, a box a character or two
/// short of its text, and dash spelling.
fn cell_agrees(page: &Page, area: BBox, value: &str) -> bool {
    let seen = squeezed(&centred(page, area));
    let target = squeezed(value);
    if seen == target {
        return true;
    }
    let edge = |c: char| STRAY_EDGE.contains(c);
    let stripped = seen.trim_matches(edge);
    if !stripped.is_empty()
        && stripped != seen
        && stripped == target
        && target == target.trim_matches(edge)
    {
        return true;
    }
    let missing = target.chars().count().saturating_sub(seen.chars().count());
    if !seen.is_empty() && (target.starts_with(&seen) || target.ends_with(&seen)) && missing <= 12 {
        let reach = (CLIP_WIDEN + 3.0 * missing as f64).min(6.0 * CLIP_WIDEN);
        let wide = BBox {
            l: area.l - reach,
            r: area.r + reach,
            ..area
        };
        return squeezed(&centred(page, wide)) == target;
    }
    false
}

fn page_of<'a>(document: &'a Document, number: &Value) -> Option<&'a Page> {
    document
        .pages
        .get(number.as_u64()?.checked_sub(1)? as usize)
}

/// The value of a cell and of each of its continuations, with where it was read.
fn pieces(cell: &Value) -> impl Iterator<Item = (String, &Value)> {
    std::iter::once((text(&cell["value"]), &cell["locator"])).chain(
        list(cell, "continuation")
            .iter()
            .map(|c| (text(&c["value"]), &c["locator"])),
    )
}

fn page_disagrees(document: &Document, row: &Value) -> Option<String> {
    for cell in list(row, "cells") {
        for (value, place) in pieces(cell) {
            if value.trim().is_empty() {
                continue;
            }
            let found = BBox::read(&place["bbox"]).zip(page_of(document, &place["page"]));
            let Some((area, page)) = found else {
                return Some("a value has no position on the page".into());
            };
            if !cell_agrees(page, area, &value) {
                return Some(format!(
                    "the page does not show {value:?} where the table has it"
                ));
            }
        }
    }
    None
}

fn part_of(row: &Value) -> usize {
    row["locator"]["part"].as_u64().unwrap_or(0) as usize
}

/// A row that is not simply what the parser read from one page.
fn inferred(table: &Value, row: &Value) -> Option<&'static str> {
    if !row["continued"].is_null() && row["continued"] != false {
        return Some("a row was rejoined across a page break");
    }
    let parts = list(table, "parts");
    if parts.is_empty() {
        return None;
    }
    let Some(part) = parts.get(part_of(row)) else {
        return Some("a row names a part of the table that is not recorded");
    };
    let carried = part["header"] == "carried";
    // A DOCX table has no pages to carry headings across; this check is only reached for PDF files.
    if carried {
        return Some("column headings were carried over from an earlier page");
    }
    if part["layout"] == "repaired" {
        let raw_row = row["locator"]["parser_row"].as_u64().unwrap_or(0);
        let mut read: Vec<(u64, String)> = list(part, "parser_cells")
            .iter()
            .filter(|c| c["row"].as_u64() == Some(raw_row))
            .map(|c| (c["column"].as_u64().unwrap_or(0), text(&c["text"])))
            .collect();
        let mut held: Vec<(u64, String)> = list(row, "cells")
            .iter()
            .filter(|c| c.get("merged_from_row").is_none())
            .map(|c| (c["column"].as_u64().unwrap_or(0), text(&c["value"])))
            .collect();
        read.sort();
        held.sort();
        if read != held {
            return Some("cells were rearranged by a table repair");
        }
    }
    None
}

/// Digit runs as `9` and letter runs as `a`.
fn shape(value: &str) -> String {
    let mut out = String::new();
    for c in value.chars() {
        let kind = if c.is_ascii_digit() {
            '9'
        } else if c.is_alphabetic() {
            'a'
        } else {
            c
        };
        if !(matches!(kind, '9' | 'a') && out.ends_with(kind)) {
            out.push(kind);
        }
    }
    out
}

/// A plainly badly read row: a cell holding two values, or a row mostly blank where the others are filled.
fn damaged(rows: &[Vec<String>], index: usize) -> Option<&'static str> {
    let row = &rows[index];
    let peers: Vec<&Vec<String>> = rows.iter().filter(|other| *other != row).collect();
    if peers.len() < 5 {
        return None;
    }
    let share = |part: usize, whole: usize| part * 10 >= whole * 9;
    let mut blank = 0;
    for (column, value) in row.iter().enumerate() {
        let filled: Vec<&String> = peers
            .iter()
            .map(|p| &p[column])
            .filter(|v| !v.is_empty())
            .collect();
        if value.is_empty() {
            blank += usize::from(share(filled.len(), peers.len()));
            continue;
        }
        let words: Vec<&str> = value.split_whitespace().collect();
        if words.len() < 2 || filled.len() < 5 {
            continue;
        }
        let single: Vec<&&String> = filled
            .iter()
            .filter(|v| v.split_whitespace().count() == 1)
            .collect();
        if !share(single.len(), filled.len()) {
            continue;
        }
        let mut shapes: BTreeMap<String, usize> = BTreeMap::new();
        for v in &single {
            *shapes.entry(shape(v)).or_default() += 1;
        }
        let Some((usual, count)) = shapes.into_iter().max_by_key(|s| s.1) else {
            continue;
        };
        let numbered = usual.contains('9');
        let alike = words.iter().filter(|w| shape(w) == usual).count();
        let two = if numbered {
            alike >= 1 || (count == single.len() && alike >= 2)
        } else {
            words
                .iter()
                .all(|w| single.iter().any(|v| v.as_str() == *w))
        };
        if two {
            return Some("one cell holds two values");
        }
    }
    (blank >= 2 && blank * 2 >= row.len()).then_some("most of a row is blank")
}

/// One printed cell: column, columns spanned, left, right, low, high (heights measured upwards).
type Box6 = (u64, u64, f64, f64, f64, f64);

fn boxes(row: &Value, place: &BTreeMap<u64, u64>) -> Vec<Box6> {
    list(row, "cells")
        .iter()
        .filter_map(|cell| {
            let area = BBox::read(&cell["locator"]["bbox"])?;
            if text(&cell["value"]).trim().is_empty() || cell.get("merged_from_row").is_some() {
                return None;
            }
            let (a, b) = if area.top_left {
                (-area.b, -area.t)
            } else {
                (area.b, area.t)
            };
            let column = cell["column"].as_u64()?;
            Some((
                place.get(&column).copied().unwrap_or(column),
                cell["column_span"].as_u64().unwrap_or(1),
                area.l,
                area.r,
                a.min(b),
                a.max(b),
            ))
        })
        .collect()
}

fn median(mut values: Vec<f64>) -> f64 {
    values.sort_by(f64::total_cmp);
    let n = values.len();
    match n {
        0 => 0.0,
        n if n % 2 == 1 => values[n / 2],
        n => (values[n / 2 - 1] + values[n / 2]) / 2.0,
    }
}

/// A value printed somewhere other than under its own column and on its own line.
fn misplaced(table: &Value) -> Option<&'static str> {
    let place: BTreeMap<u64, u64> = list(table, "columns")
        .iter()
        .enumerate()
        .map(|(i, c)| (i as u64, c["block_origin"].as_u64().unwrap_or(i as u64)))
        .collect();
    let rows = list(table, "rows");
    let all: Vec<Vec<Box6>> = rows.iter().map(|r| boxes(r, &place)).collect();
    let mut extents: BTreeMap<u64, (f64, f64)> = BTreeMap::new();
    for &column in place.values() {
        let spans: Vec<&Box6> = all
            .iter()
            .flatten()
            .filter(|b| b.0 == column && b.1 == 1)
            .collect();
        if !spans.is_empty() {
            let left = median(spans.iter().map(|s| s.2).collect());
            let right = median(spans.iter().map(|s| s.3).collect());
            extents.insert(column, (left, right));
        }
    }
    let lines: Vec<f64> = all
        .iter()
        .map(|b| median(b.iter().map(|b| (b.4 + b.5) / 2.0).collect()))
        .collect();
    for (at, mine) in all.iter().enumerate() {
        for &(column, span, left, right, _, _) in mine {
            let own = column..column + span;
            let under = |c: &u64| extents.get(c).is_some_and(|e| left < e.1 && right > e.0);
            if extents.contains_key(&column) && !own.clone().any(|c| under(&c)) {
                return Some("a value is not printed under its column");
            }
            if extents
                .iter()
                .any(|(c, e)| !own.contains(c) && left < e.1 && e.0 < right)
            {
                return Some("a value reaches into another column");
            }
        }
        for (other, theirs) in all.iter().enumerate() {
            if other == at || theirs.is_empty() || part_of(&rows[other]) != part_of(&rows[at]) {
                continue;
            }
            if mine
                .iter()
                .any(|b| b.4 < lines[other] && lines[other] < b.5)
            {
                return Some("a value covers more than one line of the table");
            }
        }
    }
    None
}

fn tokens(value: &str) -> impl Iterator<Item = String> + '_ {
    value
        .split_whitespace()
        .map(|t| t.chars().map(dash).collect())
}

fn count(into: &mut BTreeMap<String, i64>, value: &str) {
    for token in tokens(value) {
        *into.entry(token).or_default() += 1;
    }
}

fn characters(tokens: &BTreeMap<String, i64>) -> BTreeMap<char, i64> {
    let mut out = BTreeMap::new();
    for (token, n) in tokens {
        for c in token.chars() {
            *out.entry(c).or_default() += n;
        }
    }
    out
}

/// Words printed inside the table's area that no cell or heading holds: a row or value was not read.
fn region_leftover(document: &Document, table: &Value) -> Option<String> {
    for (number, part) in list(table, "parts").iter().enumerate() {
        let mut printed = BTreeMap::new();
        for place in list(part, "locators") {
            let Some(mut area) = BBox::read(&place["bbox"]) else {
                continue;
            };
            let Some(page) = page_of(document, &place["page"]) else {
                return Some("part of the table is on a page that cannot be read".into());
            };
            for cell in list(table, "rows")
                .iter()
                .filter(|r| part_of(r) == number)
                .flat_map(|r| list(r, "cells"))
                .filter(|c| c["locator"]["page"] == place["page"])
            {
                // the table's box can be tighter than its text: widen it to the cells of this page
                let Some(other) = BBox::read(&cell["locator"]["bbox"]) else {
                    continue;
                };
                if other.top_left != area.top_left {
                    continue;
                }
                area.l = area.l.min(other.l);
                area.r = area.r.max(other.r);
                if area.top_left {
                    area.t = area.t.min(other.t);
                    area.b = area.b.max(other.b);
                } else {
                    area.t = area.t.max(other.t);
                    area.b = area.b.min(other.b);
                }
            }
            let (bottom, top) = area.upward(page.height);
            count(
                &mut printed,
                &document.bounded(
                    page,
                    area.l - PADDING,
                    bottom - PADDING,
                    area.r + PADDING,
                    top + PADDING,
                ),
            );
        }
        if printed.is_empty() {
            return Some("part of the table has no readable text on its page".into());
        }
        let mut held = BTreeMap::new();
        for row in list(table, "rows") {
            for cell in list(row, "cells") {
                if part_of(row) == number {
                    count(&mut held, &text(&cell["value"]));
                }
                for piece in list(cell, "continuation") {
                    if piece["locator"]["page"] == part["locators"][0]["page"] {
                        count(&mut held, &text(&piece["value"]));
                    }
                }
            }
        }
        if part["header"] == "printed" {
            for column in list(table, "columns") {
                for name in list(column, "header_path") {
                    count(&mut held, &text(name));
                }
            }
        }
        let extra: Vec<&String> = printed
            .iter()
            .filter(|(token, n)| **n > held.get(*token).copied().unwrap_or(0))
            .map(|(token, _)| token)
            .collect();
        if !extra.is_empty() {
            // the text layer can fuse the narrow cells of a row into one token
            let held = characters(&held);
            let all_held = characters(&printed)
                .into_iter()
                .all(|(c, n)| held.get(&c).copied().unwrap_or(0) >= n);
            if !all_held {
                let sample: Vec<&str> = extra.iter().take(4).map(|s| s.as_str()).collect();
                return Some(format!(
                    "the page shows text in the table that was not read ({:?})",
                    sample.join(" ")
                ));
            }
        }
    }
    None
}

struct Placed {
    page: u64,
    left: f64,
    right: f64,
    head: f64,
    foot: f64,
}

fn placed(document: &Document, part: &Value) -> Option<Placed> {
    let place = part["locators"].get(0)?;
    let area = BBox::read(&place["bbox"])?;
    let page = page_of(document, &place["page"])?;
    let (bottom, top) = area.upward(page.height);
    Some(Placed {
        page: place["page"].as_u64()?,
        left: area.l / page.width,
        right: area.r / page.width,
        head: (page.height - top) / page.height,
        foot: bottom / page.height,
    })
}

fn said(block: &Value) -> String {
    text(&block["text"])
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
        .to_lowercase()
}

/// Two alike tables are not one table split by a page break when the document prints text of its own between them.
fn separately_titled(record: &Value, table: &Value, other: &Value) -> bool {
    let blocks = list(record, "blocks");
    let at = |table: &Value| {
        let refs: BTreeSet<&str> = list(table, "parts")
            .iter()
            .filter_map(|p| p["source_ref"].as_str())
            .collect();
        let found: Vec<usize> = blocks
            .iter()
            .enumerate()
            .filter(|(_, b)| b["source_ref"].as_str().is_some_and(|r| refs.contains(r)))
            .map(|(i, _)| i)
            .collect();
        Some((*found.first()?, *found.last()?))
    };
    let (Some(a), Some(b)) = (at(table), at(other)) else {
        return false;
    };
    let (first, second) = if a.0 < b.0 { (a, b) } else { (b, a) };
    let between: Vec<String> = blocks
        .get(first.1 + 1..second.0)
        .unwrap_or_default()
        .iter()
        .filter(|b| {
            matches!(
                b["kind"].as_str(),
                Some("heading" | "paragraph" | "list_item" | "caption" | "text")
            )
        })
        .map(said)
        .collect();
    if between.iter().any(|t| t.contains("continued")) {
        return false;
    }
    between.iter().any(|t| {
        let pages: BTreeSet<u64> = blocks
            .iter()
            .filter(|b| said(b) == *t)
            .filter_map(|b| b["locators"][0]["page"].as_u64())
            .collect();
        !t.is_empty() && pages.len() < 3
    })
}

/// The table may carry on beyond what was read as this table.
fn continuation_risk(document: &Document, record: &Value, table: &Value) -> Option<String> {
    let own: Option<Vec<Placed>> = list(table, "parts")
        .iter()
        .map(|p| placed(document, p))
        .collect();
    let own = own.unwrap_or_default();
    let (Some(first), Some(last)) = (own.first(), own.last()) else {
        return Some("the table has no position on its page".into());
    };
    let same_sides = |a: &Placed, b: &Placed| {
        (a.left - b.left).abs() < SIDE_SLACK && (a.right - b.right).abs() < SIDE_SLACK
    };
    for other in list(record, "tables") {
        if other["id"] == table["id"] {
            continue;
        }
        for near in list(other, "parts")
            .iter()
            .filter_map(|p| placed(document, p))
        {
            let after =
                near.page == last.page + 1 && last.foot < PAGE_EDGE && near.head < PAGE_EDGE;
            let before =
                near.page + 1 == first.page && first.head < PAGE_EDGE && near.foot < PAGE_EDGE;
            if ((after && same_sides(last, &near)) || (before && same_sides(first, &near)))
                && !separately_titled(record, table, other)
            {
                return Some(format!(
                    "a table on page {} may be the rest of it",
                    near.page
                ));
            }
        }
    }
    if last.foot < PAGE_EDGE && (last.page as usize) < document.pages.len() {
        let following = list(record, "blocks").iter().find(|b| {
            b["kind"] != "furniture" && b["locators"][0]["page"].as_u64() == Some(last.page + 1)
        });
        if following.is_some_and(|b| b["kind"] != "heading" && b["kind"] != "table") {
            return Some(format!(
                "it reaches the foot of page {} and the next page starts with unread-as-table text",
                last.page
            ));
        }
    }
    None
}

/// Why a PDF table may not be computed over; `None` when every row was read soundly and agrees with its page.
pub(crate) fn problem(record: &Value, table: &Value, original: &[u8]) -> Option<String> {
    let rows = list(table, "rows");
    if rows.len() > MAX_ROWS {
        return Some("the PDF table is too large to check".into());
    }
    if let Some(why) = rows.iter().find_map(|r| inferred(table, r)) {
        return Some(why.into());
    }
    // columns added for a changed heading block stand for the column they repeat
    let columns = list(table, "columns");
    let place: Vec<u64> = columns
        .iter()
        .enumerate()
        .map(|(i, c)| c["block_origin"].as_u64().unwrap_or(i as u64))
        .collect();
    let width = place.iter().collect::<BTreeSet<_>>().len();
    let read: Vec<Vec<String>> = rows
        .iter()
        .map(|row| {
            let mut cells = vec![String::new(); width];
            for cell in list(row, "cells") {
                let column = cell["column"]
                    .as_u64()
                    .and_then(|c| place.get(c as usize))
                    .and_then(|&c| cells.get_mut(c as usize));
                if let Some(slot) = column {
                    *slot = text(cell.get("joined_value").unwrap_or(&cell["value"]))
                        .trim()
                        .to_string();
                }
            }
            cells
        })
        .collect();
    if let Some(why) = (0..read.len()).find_map(|i| damaged(&read, i)) {
        return Some(format!("it was read badly: {why}"));
    }
    if let Some(why) = misplaced(table) {
        return Some(why.into());
    }
    pdf_helper::problem(record, table, original)
}

/// The page checks alone, in the isolated helper. Public so the isolation can be tested with hostile files.
#[doc(hidden)]
pub fn check_pdf_pages(record: &Value, table: &Value, original: &[u8]) -> Option<String> {
    pdf_helper::problem(record, table, original)
}

/// What only the pages can say. Parses the untrusted file, so it is called by the helper process alone.
pub(crate) fn against_pages(
    library: &Path,
    record: &Value,
    table: &Value,
    limit: Option<usize>,
    original: Vec<u8>,
) -> Option<String> {
    pdfium::with(library, original, |document| {
        if limit.is_some_and(|n| document.pages.len() > n) {
            return Some("only the first pages of this PDF were read".to_string());
        }
        continuation_risk(document, record, table)
            .map(|why| format!("the table may not be complete: {why}"))
            .or_else(|| {
                list(table, "rows")
                    .iter()
                    .find_map(|r| page_disagrees(document, r))
            })
            .or_else(|| {
                region_leftover(document, table)
                    .map(|why| format!("the table may not be complete: {why}"))
            })
    })
    .unwrap_or_else(|| Some("the PDF cannot be opened to check the table against it".into()))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn row(cells: &[(&str, f64, f64)], y: f64) -> Value {
        let cells: Vec<Value> = cells
            .iter()
            .enumerate()
            .map(|(i, (v, l, r))| {
                json!({"column": i, "value": v,
                    "locator": {"bbox": {"l": l, "r": r, "b": y, "t": y + 10.0, "origin": "BOTTOMLEFT"}}})
            })
            .collect();
        json!({"locator": {"part": 0}, "cells": cells})
    }

    fn grid() -> Value {
        let rows: Vec<Value> = (0..6)
            .map(|n| {
                let cells = [
                    ("P-1", 10.0, 50.0),
                    ("valve", 100.0, 150.0),
                    ("7", 200.0, 210.0),
                ];
                row(&cells, 500.0 - 20.0 * f64::from(n))
            })
            .collect();
        json!({"columns": [{}, {}, {}], "rows": rows})
    }

    #[test]
    fn a_value_filed_under_another_column_or_over_two_lines_is_noticed() {
        assert_eq!(misplaced(&grid()), None);
        let mut moved = grid();
        moved["rows"][2]["cells"][0]["locator"]["bbox"]["l"] = json!(100.0);
        moved["rows"][2]["cells"][0]["locator"]["bbox"]["r"] = json!(150.0);
        assert!(misplaced(&moved).unwrap().contains("column"));
        let mut tall = grid();
        tall["rows"][2]["cells"][1]["locator"]["bbox"]["t"] = json!(490.0);
        assert!(misplaced(&tall).unwrap().contains("line"));
    }

    #[test]
    fn carried_headings_repairs_and_rejoined_rows_are_not_what_the_page_shows() {
        let repaired = json!({"parts": [{"layout": "repaired",
            "parser_cells": [{"row": 1, "column": 0, "text": "a b"}]}]});
        let row = json!({"locator": {"part": 0, "parser_row": 1}, "cells": [{"column": 0, "value": "a"}]});
        assert!(inferred(&repaired, &row).unwrap().contains("repair"));
        assert!(inferred(&json!({"parts": [{"header": "carried"}]}), &row).is_some());
        assert!(inferred(&json!({}), &json!({"continued": true})).is_some());
    }

    #[test]
    fn a_cell_holding_two_values_is_damage() {
        let mut rows: Vec<Vec<String>> = (0..6)
            .map(|n| vec![format!("A{n}"), format!("{n}0")])
            .collect();
        assert_eq!(damaged(&rows, 0), None);
        rows[0][1] = "10 20".into();
        assert_eq!(damaged(&rows, 0), Some("one cell holds two values"));
    }
}
