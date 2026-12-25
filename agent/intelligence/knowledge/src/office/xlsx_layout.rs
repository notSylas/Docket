//! How a sheet reads as one table (`structure_tabular.py` at its default settings) and the record made from it.

use std::collections::{BTreeMap, HashMap, HashSet};
use std::sync::LazyLock;

use fancy_regex::Regex;
use serde_json::{json, Map, Value};

use super::text::{float_repr, regex, strip};
use super::xlsx::{letters, range_text, Cell, Row, Sheet, Val};
use super::{refuse, Refusal};
use crate::pyfmt::one_line;

const MAX_BAND_ROWS: usize = 3;
const MAX_SKIPPED: usize = 3;
const NUMBER_CHECK_ROWS: usize = 8;
const MAX_PATH_BYTES: usize = 4 << 20;

fn blank(cell: &Cell) -> bool {
    match &cell.value {
        None => true,
        Some(Val::Text(t)) => strip(t).is_empty(),
        Some(_) => false,
    }
}

fn filled(row: &Row) -> Vec<&Cell> {
    row.cells
        .iter()
        .filter(|c| !c.covered && !blank(c))
        .collect()
}

fn plain(cell: &Cell) -> bool {
    cell.formula.is_none() && cell.error.is_none()
}

fn text_only(cells: &[&Cell]) -> bool {
    cells
        .iter()
        .all(|c| matches!(c.value, Some(Val::Text(_))) && plain(c))
}

fn has_number(cells: &[&Cell]) -> bool {
    cells.iter().any(|c| {
        matches!(
            c.value,
            Some(Val::Int(_) | Val::Float(_) | Val::DateTime(_))
        )
    })
}

fn year_row(cells: &[&Cell]) -> bool {
    let mut seen = HashSet::new();
    cells.len() >= 2
        && cells
            .iter()
            .all(|c| matches!(c.value, Some(Val::Int(1000..=2999))) && plain(c))
        && cells
            .iter()
            .all(|c| seen.insert(c.value.as_ref().map(Val::str)))
}

pub(super) struct Band {
    pub paths: Vec<Vec<String>>,
    provenance: Vec<Value>,
    rows: Vec<u32>,
    preamble: Vec<Value>,
    first_data: usize,
}

/// `_contiguous_band`: headings read from the cells of a sheet whose first row is only a title.
fn header_band(sheet: &Sheet) -> Result<Option<Band>, Refusal> {
    let distinct: HashSet<&String> = sheet.headers.values().collect();
    if distinct.len() != 1 {
        return Ok(None);
    }
    let rows = &sheet.rows;
    let year_headings = |i: usize| {
        if i == 0 || i + 1 >= rows.len() || !year_row(&filled(&rows[i])) {
            return false;
        }
        let (above, below) = (&rows[i - 1], &rows[i + 1]);
        above.row + 1 == rows[i].row
            && filled(above).len() >= 2
            && text_only(&filled(above))
            && below.row == rows[i].row + 1
            && !year_row(&filled(below))
    };
    let Some(data_at) = (0..rows.len()).find(|&i| {
        let cells = filled(&rows[i]);
        cells.len() >= 2 && has_number(&cells) && !year_headings(i)
    }) else {
        return Ok(None);
    };
    // Walk up from the first row of numbers past section and caption lines, then take the all-text rows.
    let mut i = data_at as isize - 1;
    let mut skipped = 0;
    while i >= 0 {
        let cells = filled(&rows[i as usize]);
        if cells.len() > 1 || !text_only(&cells) {
            break;
        }
        i -= 1;
        skipped += 1;
    }
    if i < 0 || skipped > MAX_SKIPPED {
        return Ok(None);
    }
    let heading = |cells: &[&Cell]| text_only(cells) || year_row(cells);
    let last = i as usize;
    let mut first = last;
    while first >= 1 && rows[first - 1].row + 1 == rows[first].row {
        let above = filled(&rows[first - 1]);
        if above.is_empty() || !heading(&above) {
            break;
        }
        first -= 1;
    }
    // A title or caption line directly above the headings is not one of them.
    while first <= last && filled(&rows[first]).len() <= 1 {
        first += 1;
    }
    let run: Vec<usize> = (first..=last).collect();
    if run.is_empty()
        || run.len() > MAX_BAND_ROWS
        || run.iter().any(|&k| !heading(&filled(&rows[k])))
    {
        return Ok(None);
    }
    if filled(&rows[run[0]]).len() < 2 {
        return Ok(None);
    }
    let preamble = &rows[..run[0]];
    if preamble.iter().any(|r| !text_only(&filled(r))) {
        return Ok(None);
    }
    let by_column: Vec<(u32, BTreeMap<u32, &Cell>)> = run
        .iter()
        .map(|&k| {
            (
                rows[k].row,
                filled(&rows[k])
                    .into_iter()
                    .map(|c| (c.column, c))
                    .collect(),
            )
        })
        .collect();
    let spans: Vec<_> = sheet
        .merged
        .iter()
        .filter(|r| by_column.iter().any(|b| b.0 == r.1))
        .collect();
    let width = rows
        .iter()
        .flat_map(|r| &r.cells)
        .map(|c| c.column)
        .max()
        .unwrap_or(0);
    let mut paths = Vec::new();
    let mut provenance = Vec::new();
    let mut bytes = 0;
    for column in 1..=width {
        let (mut path, mut cells, mut raws) = (Vec::<String>::new(), Vec::new(), Vec::new());
        for (number, row) in &by_column {
            let own = row.get(&column).copied().or_else(|| {
                let span = spans
                    .iter()
                    .find(|s| s.0 <= column && column <= s.2 && s.1 <= *number && *number <= s.3)?;
                by_column
                    .iter()
                    .find(|b| b.0 == span.1)?
                    .1
                    .get(&span.0)
                    .copied()
            });
            let Some((own, value)) = own.and_then(|c| c.value.as_ref().map(|v| (c, v))) else {
                continue;
            };
            let label = one_line(&value.str());
            if path.last() != Some(&label) {
                bytes += label.len();
                if bytes > MAX_PATH_BYTES {
                    return Err(refuse("headings over the length limit"));
                }
                path.push(label);
                cells.push(own.coordinate());
                raws.push(value.str());
            }
        }
        let basis = if path.len() > 1 {
            "inferred"
        } else if raws == path {
            "extracted"
        } else {
            "normalized"
        };
        paths.push(path);
        provenance.push(json!({"basis": basis, "cells": cells}));
    }
    let named: Vec<String> = paths
        .iter()
        .filter(|p| !p.is_empty())
        .map(|p| p.join(" / "))
        .collect();
    if named.iter().collect::<HashSet<_>>().len() != named.len() {
        return Ok(None);
    }
    for row in rows
        .iter()
        .skip(run[run.len() - 1] + 1)
        .take(NUMBER_CHECK_ROWS)
    {
        let cells = filled(row);
        if cells.len() >= 2
            && cells
                .iter()
                .any(|c| paths[c.column as usize - 1].is_empty())
        {
            return Ok(None);
        }
    }
    let preamble = preamble
        .iter()
        .map(|r| {
            let cells: Map<String, Value> = filled(r)
                .iter()
                .filter_map(|c| Some((c.coordinate(), one_line(&c.value.as_ref()?.str()).into())))
                .collect();
            json!({"row": r.row, "cells": cells})
        })
        .collect();
    Ok(Some(Band {
        paths,
        provenance,
        rows: run.iter().map(|&k| rows[k].row).collect(),
        preamble,
        first_data: run[run.len() - 1] + 1,
    }))
}

pub(super) struct Layout {
    pub band: Option<Band>,
    /// Indexes into the sheet's rows that belong to the table.
    table: std::ops::Range<usize>,
    pub table_rows: HashSet<u32>,
    notes: Vec<Value>,
    sections: HashMap<u32, String>,
    /// Row to (section path above it, the section row).
    pub paths: HashMap<u32, (Vec<String>, u32)>,
}

/// `values.derive_value`: the number or date a text can only mean.
pub(super) fn derive_value(text: &str) -> Result<Option<Value>, Refusal> {
    static DATE: LazyLock<Regex> = LazyLock::new(|| regex(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"));
    static NUMBER: LazyLock<Regex> = LazyLock::new(|| {
        regex(concat!(
            r"^(?P<open>\()?\s*(?P<sign>[-+−])?\s*(?P<currency>[$£€¥₹])?\s*(?P<sign2>[-−])?\s*",
            r"(?P<number>(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)\s*(?P<percent>%)?\s*(?P<close>\))?$"
        ))
    });
    let value = strip(text);
    let hard = || refuse("text too complex to read as a number");
    if DATE.is_match(value).map_err(|_| hard())? {
        let ok = chrono::NaiveDate::parse_from_str(value, "%Y-%m-%d").is_ok()
            && !value.starts_with("0000");
        return Ok(ok.then(|| json!({"type": "date", "date": value})));
    }
    let Some(found) = NUMBER.captures(value).map_err(|_| hard())? else {
        return Ok(None);
    };
    if found.name("open").is_some() != found.name("close").is_some() {
        return Ok(None);
    }
    let number = &found["number"];
    if !number
        .chars()
        .all(|c| c.is_ascii_digit() || c == ',' || c == '.')
    {
        return Err(refuse("a number written in non-Latin digits"));
    }
    if number.len() > 1 && number.starts_with('0') && number.as_bytes()[1].is_ascii_digit() {
        return Ok(None);
    }
    let signs: Vec<&str> = ["sign", "sign2"]
        .iter()
        .filter_map(|g| found.name(g))
        .map(|m| m.as_str())
        .collect();
    if signs.len() > 1 || (found.name("open").is_some() && !signs.is_empty()) {
        return Ok(None);
    }
    let negative = found.name("open").is_some() || signs.first().is_some_and(|s| *s != "+");
    let plain = number.replace(',', "");
    if plain.len() > 28 {
        return Err(refuse("a number with more digits than Python keeps"));
    }
    let amount = decimal(&plain);
    let zero = !plain.bytes().any(|b| (b'1'..=b'9').contains(&b));
    let mut out = Map::new();
    out.insert("type".into(), "number".into());
    let sign = if negative && !zero { "-" } else { "" };
    out.insert("number".into(), format!("{sign}{amount}").into());
    if let Some(currency) = found.name("currency") {
        out.insert("currency".into(), currency.as_str().into());
    }
    if found.name("percent").is_some() {
        out.insert("percent".into(), true.into());
    }
    Ok(Some(Value::Object(out)))
}

/// Coefficient digits (no leading zeros) and exponent of an unsigned decimal literal, with an optional `e` part.
fn parts(text: &str) -> (String, i64) {
    let (mantissa, exp) = match text.split_once('e') {
        Some((m, e)) => (m, e.parse::<i64>().unwrap_or(0)),
        None => (text, 0),
    };
    let (whole, fraction) = mantissa.split_once('.').unwrap_or((mantissa, ""));
    let digits = format!("{whole}{fraction}");
    let digits = digits.trim_start_matches('0');
    let digits = if digits.is_empty() { "0" } else { digits };
    (digits.to_string(), exp - fraction.len() as i64)
}

/// `str(Decimal(text))` for an unsigned literal.
fn decimal(text: &str) -> String {
    let (digits, exp) = parts(text);
    let adjusted = exp + digits.len() as i64 - 1;
    if exp <= 0 && adjusted >= -6 {
        let point = digits.len() as i64 + exp;
        return if exp == 0 {
            digits
        } else if point > 0 {
            format!(
                "{}.{}",
                &digits[..point as usize],
                &digits[point as usize..]
            )
        } else {
            format!("0.{}{digits}", "0".repeat((-point) as usize))
        };
    }
    let rest = if digits.len() > 1 {
        format!(".{}", &digits[1..])
    } else {
        String::new()
    };
    format!("{}{rest}E{adjusted:+}", &digits[..1])
}

/// `format((Decimal(text) * 100).normalize(), "f")` for an unsigned literal.
fn percent(text: &str) -> String {
    let (mut digits, mut exp) = parts(text);
    exp += 2;
    if digits == "0" {
        return digits;
    }
    while digits.ends_with('0') {
        digits.pop();
        exp += 1;
    }
    let point = digits.len() as i64 + exp;
    if exp >= 0 {
        format!("{digits}{}", "0".repeat(exp as usize))
    } else if point > 0 {
        format!(
            "{}.{}",
            &digits[..point as usize],
            &digits[point as usize..]
        )
    } else {
        format!("0.{}{digits}", "0".repeat((-point) as usize))
    }
}

/// `_section_label`: one text cell merged across the whole table.
fn section_label(row: &Row, width: u32) -> Result<Option<(String, i64)>, Refusal> {
    let cells = filled(row);
    let [cell] = cells[..] else { return Ok(None) };
    let Some(Val::Text(text)) = &cell.value else {
        return Ok(None);
    };
    let Some(range) = cell.merged else {
        return Ok(None);
    };
    if cell.column != 1 || !plain(cell) || range.0 != 1 || range.2 < width || range.1 != range.3 {
        return Ok(None);
    }
    let text = one_line(text);
    Ok((!text.is_empty() && derive_value(&text)?.is_none()).then_some((text, cell.indent)))
}

pub(super) fn layout(sheet: &Sheet) -> Result<Layout, Refusal> {
    let band = header_band(sheet)?;
    let start = band.as_ref().map_or(0, |b| b.first_data);
    let mut end = sheet.rows.len();
    let mut notes = Vec::new();
    // Footnote and source lines are set apart only below a heading band.
    while band.is_some() && end > start {
        let cells = filled(&sheet.rows[end - 1]);
        if cells.len() > 1 || !text_only(&cells) {
            break;
        }
        if let Some(value) = cells.first().and_then(|c| c.value.as_ref()) {
            notes.push(json!({"row": sheet.rows[end - 1].row, "text": one_line(&value.str())}));
        }
        end -= 1;
    }
    notes.reverse();
    let rows = &sheet.rows[start..end];
    let width = rows
        .iter()
        .flat_map(|r| &r.cells)
        .map(|c| c.column)
        .chain(sheet.headers.keys().copied())
        .max()
        .unwrap_or(0);
    let mut sections = HashMap::new();
    let mut paths = HashMap::new();
    let mut stack: Vec<(i64, String, u32)> = Vec::new();
    let mut bytes = 0;
    for (position, row) in rows.iter().enumerate() {
        let label = if Some(row.row) == sheet.header_row {
            None
        } else {
            section_label(row, width)?
        };
        let above = |stack: &[(i64, String, u32)], bytes: &mut usize| -> Result<_, Refusal> {
            let path: Vec<String> = stack.iter().map(|s| s.1.clone()).collect();
            *bytes += path.iter().map(String::len).sum::<usize>();
            if *bytes > MAX_PATH_BYTES || path.len() > 32 {
                return Err(refuse("section labels over the limit"));
            }
            Ok((path, stack[stack.len() - 1].2))
        };
        if let (Some((label, indent)), Some(following)) = (label, rows.get(position + 1)) {
            if filled(following).len() >= 2 {
                while stack.last().is_some_and(|s| s.0 >= indent) {
                    stack.pop();
                }
                if !stack.is_empty() {
                    paths.insert(row.row, above(&stack, &mut bytes)?);
                }
                stack.push((indent, label.clone(), row.row));
                sections.insert(row.row, label);
                continue;
            }
        }
        if !stack.is_empty() {
            paths.insert(row.row, above(&stack, &mut bytes)?);
        }
    }
    Ok(Layout {
        band,
        table: start..end,
        table_rows: rows.iter().map(|r| r.row).collect(),
        notes,
        sections,
        paths,
    })
}

fn typed(cell: &Cell) -> (Value, &'static str) {
    if let Some(error) = &cell.error {
        return (error.clone().into(), "error");
    }
    match &cell.value {
        None => (Value::Null, "empty"),
        Some(Val::Bool(b)) => ((*b).into(), "boolean"),
        Some(Val::Int(i)) => ((*i).into(), "number"),
        Some(Val::Float(f)) => (json!(f), "number"),
        Some(v @ (Val::DateTime(_) | Val::Time(_))) => (v.isoformat().into(), "date"),
        Some(Val::Text(t)) => (t.clone().into(), "text"),
    }
}

fn cell_record(cell: &Cell) -> Result<Value, Refusal> {
    let (value, value_type) = typed(cell);
    let mut derived = None;
    if value_type == "number" {
        let repr = match &cell.value {
            Some(Val::Float(f)) => float_repr(*f),
            Some(v) => v.str(),
            None => String::new(),
        };
        let (sign, magnitude) = match repr.strip_prefix('-') {
            Some(rest) => ("-", rest),
            None => ("", repr.as_str()),
        };
        derived = Some(if cell.percent {
            json!({"type": "number", "number": format!("{sign}{}", percent(magnitude)), "percent": true})
        } else {
            json!({"type": "number", "number": format!("{sign}{}", decimal(magnitude))})
        });
    } else if value_type == "text" {
        if let Some(Val::Text(t)) = &cell.value {
            derived = derive_value(t)?;
        }
    }
    let mut record = Map::new();
    record.insert("column".into(), (cell.column - 1).into());
    record.insert("value".into(), value);
    record.insert("value_type".into(), value_type.into());
    record.insert("locator".into(), json!({"cell": cell.coordinate()}));
    if let Some(formula) = &cell.formula {
        record.insert("formula".into(), formula.clone().into());
    }
    if let Some(format) = cell
        .number_format
        .as_ref()
        .filter(|f| !f.is_empty() && *f != "General")
    {
        record.insert("number_format".into(), format.clone().into());
    }
    if let Some(scale) = &cell.scale {
        record.insert("display_scale".into(), scale.clone().into());
    }
    if let Some(range) = cell.merged {
        record.insert("merged_range".into(), range_text(range).into());
    }
    if cell.covered {
        record.insert("merged_into_anchor".into(), true.into());
    }
    if let Some(derived) = derived {
        record.insert("derived".into(), derived);
    }
    Ok(Value::Object(record))
}

/// `extract_workbook`.
pub(super) fn record(sheets: &[Sheet], layouts: &[Option<Layout>]) -> Result<Value, Refusal> {
    let mut tables = Vec::new();
    for (sheet, layout) in sheets.iter().zip(layouts) {
        let Some(layout) = layout else { continue };
        let rows = &sheet.rows[layout.table.clone()];
        let width = rows
            .iter()
            .flat_map(|r| &r.cells)
            .map(|c| c.column)
            .chain(sheet.headers.keys().copied())
            .max()
            .unwrap_or(0);
        let mut columns = Vec::new();
        for column in 1..=width {
            let letter = letters(column);
            let at = column as usize - 1;
            let (path, provenance) = match &layout.band {
                Some(band) => (
                    band.paths.get(at).cloned().unwrap_or_default(),
                    band.provenance.get(at),
                ),
                None => (
                    sheet.headers.get(&column).into_iter().cloned().collect(),
                    None,
                ),
            };
            let header = path.join(" / ");
            let name = if header.is_empty() {
                format!("Column {letter}")
            } else {
                header
            };
            let mut record =
                json!({"index": at, "letter": letter, "name": name, "header_path": path});
            if let Some(provenance) = provenance.filter(|_| !path.is_empty()) {
                record["header_provenance"] = provenance.clone();
            }
            columns.push(record);
        }
        let mut entries = Vec::new();
        for row in rows {
            let cells = row
                .cells
                .iter()
                .map(cell_record)
                .collect::<Result<Vec<_>, _>>()?;
            let (Some(first), Some(last)) = (row.cells.first(), row.cells.last()) else {
                continue;
            };
            let range = format!(
                "{}{}:{}{}",
                letters(first.column),
                row.row,
                letters(last.column),
                row.row
            );
            let mut locator = json!({"sheet": sheet.name, "row": row.row, "range": range});
            if row.hidden {
                locator["hidden"] = true.into();
            }
            let mut entry = json!({"locator": locator, "cells": cells});
            if layout.sections.contains_key(&row.row) {
                entry["role"] = "section".into();
            }
            if let Some((path, source)) = layout.paths.get(&row.row) {
                entry["context"] =
                    json!({"path": path, "basis": "section_label_row", "source_row": source});
            }
            entries.push(entry);
        }
        let mut table = json!({
            "sheet": sheet.name, "columns": columns, "rows": entries,
            "header_basis": "first_non_empty_row", "header_row": sheet.header_row,
            "merged_ranges": sheet.merged.iter().map(|r| range_text(*r)).collect::<Vec<_>>(),
            "hidden_columns": sheet.hidden_columns, "filtered": sheet.filtered,
        });
        if let Some(band) = &layout.band {
            table["header_basis"] = "sheet_header_band".into();
            table["header_rows"] = json!(band.rows);
            table["title_rows"] = json!([sheet.header_row]);
            table["preamble"] = json!(band.preamble);
            table["notes_below"] = json!(layout.notes);
        }
        tables.push(table);
    }
    Ok(json!({"blocks": [], "sections": [], "tables": tables}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn decimals_read_as_python_writes_them() {
        assert_eq!(decimal("1e-05"), "0.00001");
        assert_eq!(decimal("1e-07"), "1E-7");
        assert_eq!(decimal("1.5e+16"), "1.5E+16");
        assert_eq!(decimal("1234.50"), "1234.50");
        assert_eq!(decimal(".5"), "0.5");
        assert_eq!(percent("0.2"), "20");
        assert_eq!(percent("0.12345"), "12.345");
        assert_eq!(percent("0.0"), "0");
    }
}
