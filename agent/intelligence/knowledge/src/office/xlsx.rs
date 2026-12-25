//! A workbook as `xlsx_wrapper.XlsxParser` (openpyxl) reads it.

use std::collections::{HashMap, HashSet};
use std::sync::LazyLock;

use chrono::{Datelike, NaiveDate, Timelike};
use fancy_regex::Regex;

use super::package::{Node, Ns, Package};
use super::text::{float_repr, matches, regex, strip};
use super::{refuse, Options, Parsed, Recipe, Refusal, XLSX_PARSER};

const MAX_SHEETS: usize = 128;
const MAX_CELLS: usize = 200_000;
const MAX_COLUMN: u32 = 1024;
const MAX_MERGES: usize = 5_000;
const MAX_MERGED_AREA: usize = 100_000;
const MAX_CELL_TEXT: usize = 12 << 20;

#[derive(Clone, Debug, PartialEq)]
pub(super) enum Val {
    Text(String),
    Int(i64),
    Float(f64),
    Bool(bool),
    /// A date-formatted number: `datetime.datetime`.
    DateTime(chrono::NaiveDateTime),
    /// A date-formatted number under one day: `datetime.time`.
    Time(chrono::NaiveTime),
}

impl Val {
    /// `str(value)`.
    pub fn str(&self) -> String {
        match self {
            Val::Text(s) => s.clone(),
            Val::Int(i) => i.to_string(),
            Val::Float(f) => float_repr(*f),
            Val::Bool(b) => if *b { "True" } else { "False" }.to_string(),
            Val::DateTime(_) => self.isoformat().replace('T', " "),
            Val::Time(_) => self.isoformat(),
        }
    }

    pub fn isoformat(&self) -> String {
        let fraction = |nanos: u32| {
            if nanos == 0 {
                String::new()
            } else {
                format!(".{:06}", nanos / 1000)
            }
        };
        match self {
            Val::DateTime(d) => format!(
                "{:04}-{:02}-{:02}T{:02}:{:02}:{:02}{}",
                d.year(),
                d.month(),
                d.day(),
                d.hour(),
                d.minute(),
                d.second(),
                fraction(d.nanosecond())
            ),
            Val::Time(t) => format!(
                "{:02}:{:02}:{:02}{}",
                t.hour(),
                t.minute(),
                t.second(),
                fraction(t.nanosecond())
            ),
            other => other.str(),
        }
    }
}

/// `(low column, low row, high column, high row)`, all 1-based.
pub(super) type Range = (u32, u32, u32, u32);

pub(super) struct Cell {
    pub row: u32,
    pub column: u32,
    /// `None` only for the covered cells of a merge.
    pub value: Option<Val>,
    pub formula: Option<String>,
    pub error: Option<String>,
    pub number_format: Option<String>,
    pub percent: bool,
    pub scale: Option<String>,
    pub merged: Option<Range>,
    pub covered: bool,
    pub indent: i64,
}

impl Cell {
    pub fn coordinate(&self) -> String {
        format!("{}{}", letters(self.column), self.row)
    }
}

pub(super) struct Row {
    pub row: u32,
    pub cells: Vec<Cell>,
    pub hidden: bool,
}

pub(super) struct Sheet {
    pub name: String,
    /// Column to heading, from the first row with content.
    pub headers: std::collections::BTreeMap<u32, String>,
    pub header_row: Option<u32>,
    /// Rows with content, the heading row left out.
    pub rows: Vec<Row>,
    pub merged: Vec<Range>,
    pub hidden_columns: Vec<String>,
    pub filtered: bool,
}

pub(super) fn letters(mut column: u32) -> String {
    let mut out = Vec::new();
    while column > 0 {
        out.push(b'A' + ((column - 1) % 26) as u8);
        column = (column - 1) / 26;
    }
    out.reverse();
    String::from_utf8(out).expect("ASCII")
}

pub(super) fn range_text(r: Range) -> String {
    format!("{}{}:{}{}", letters(r.0), r.1, letters(r.2), r.3)
}

/// `"B12"` to `(column, row)`.
fn reference(text: &str) -> Result<(u32, u32), Refusal> {
    let bad = || refuse("unreadable cell reference");
    let split = text.find(|c: char| c.is_ascii_digit()).ok_or_else(bad)?;
    let (name, digits) = text.split_at(split);
    if name.is_empty() || name.len() > 3 || !name.bytes().all(|b| b.is_ascii_uppercase()) {
        return Err(bad());
    }
    let column = name
        .bytes()
        .fold(0, |n, b| n * 26 + u32::from(b - b'A') + 1);
    let row: u32 = digits.parse().map_err(|_| bad())?;
    if row == 0 || row > 1_048_576 {
        return Err(bad());
    }
    Ok((column, row))
}

fn flag(value: Option<&str>) -> bool {
    !matches!(value, None | Some("false" | "f" | "0"))
}

struct Style {
    format: String,
    date: bool,
    /// A format whose meaning is not reproduced; refused only if a number carries it.
    doubt: Option<&'static str>,
    indent: i64,
}

fn builtin(id: u32) -> Option<&'static str> {
    Some(match id {
        0 => "General",
        1 => "0",
        2 => "0.00",
        3 => "#,##0",
        4 => "#,##0.00",
        5 => "\"$\"#,##0_);(\"$\"#,##0)",
        6 => "\"$\"#,##0_);[Red](\"$\"#,##0)",
        7 => "\"$\"#,##0.00_);(\"$\"#,##0.00)",
        8 => "\"$\"#,##0.00_);[Red](\"$\"#,##0.00)",
        9 => "0%",
        10 => "0.00%",
        11 => "0.00E+00",
        12 => "# ?/?",
        13 => "# ??/??",
        14 => "mm-dd-yy",
        15 => "d-mmm-yy",
        16 => "d-mmm",
        17 => "mmm-yy",
        18 => "h:mm AM/PM",
        19 => "h:mm:ss AM/PM",
        20 => "h:mm",
        21 => "h:mm:ss",
        22 => "m/d/yy h:mm",
        37 => "#,##0_);(#,##0)",
        38 => "#,##0_);[Red](#,##0)",
        39 => "#,##0.00_);(#,##0.00)",
        40 => "#,##0.00_);[Red](#,##0.00)",
        41 => r#"_(* #,##0_);_(* \(#,##0\);_(* "-"_);_(@_)"#,
        42 => r#"_("$"* #,##0_);_("$"* \(#,##0\);_("$"* "-"_);_(@_)"#,
        43 => r#"_(* #,##0.00_);_(* \(#,##0.00\);_(* "-"??_);_(@_)"#,
        44 => r#"_("$"* #,##0.00_)_("$"* \(#,##0.00\)_("$"* "-"??_)_(@_)"#,
        45 => "mm:ss",
        46 => "[h]:mm:ss",
        47 => "mmss.0",
        48 => "##0.0E+0",
        49 => "@",
        _ => return None,
    })
}

/// The section of the format that displays `value`, without quoted text, escapes, padding and bracketed codes
/// (`xlsx_wrapper._active_section`).
fn active_section(format: &str, value: Option<&Val>) -> Result<String, Refusal> {
    static LITERALS: LazyLock<Regex> = LazyLock::new(|| regex(r#""[^"]*"|\\.|[_*].|\[[^\]]*\]"#));
    let stripped = LITERALS.replace_all(format, "");
    let sections: Vec<&str> = stripped.split(';').collect();
    let sign = match value {
        Some(Val::Int(i)) => Some(i.cmp(&0)),
        Some(Val::Float(f)) => f.partial_cmp(&0.0),
        _ => None,
    };
    let at = match sign {
        Some(std::cmp::Ordering::Less) if sections.len() > 1 => 1,
        Some(std::cmp::Ordering::Equal) if sections.len() > 2 => 2,
        _ => 0,
    };
    Ok(sections[at].to_string())
}

/// `xlsx_wrapper._scaling_hint`.
fn scaling(format: &str, value: Option<&Val>) -> Result<Option<String>, Refusal> {
    static SCALES: LazyLock<Regex> = LazyLock::new(|| regex(r"[0#?](,+)(?![0#?,])"));
    if ["[<", "[>", "[="].iter().any(|c| format.contains(c)) {
        return Ok(Some("conditional display format (not interpreted)".into()));
    }
    let section = active_section(format, value)?;
    let found = SCALES
        .captures(&section)
        .map_err(|_| refuse("number format too complex to read"))?;
    Ok(found
        .and_then(|c| c.get(1))
        .map(|m| match m.as_str().len() {
            1 => "thousands".to_string(),
            2 => "millions".to_string(),
            n => format!("scaled_by_1000_pow_{n}"),
        }))
}

/// `xlsx_wrapper._is_data_row`: a first row with a formula, or a number that is not a calendar year or a column
/// numbering, holds data and names no columns.
fn is_data_row<'a>(values: impl Iterator<Item = (bool, Option<&'a Val>)>) -> bool {
    let mut numbers = Vec::new();
    for (formula, value) in values {
        if formula {
            return true;
        }
        let number = match value {
            Some(Val::Int(i)) => *i as f64,
            Some(Val::Float(f)) => *f,
            _ => continue,
        };
        if !(number.fract() == 0.0 && (1900.0..=2100.0).contains(&number)) {
            numbers.push(number);
        }
    }
    let counting = numbers.len() > 1 && numbers.windows(2).all(|w| w[1] - w[0] == 1.0);
    !numbers.is_empty() && !counting
}

fn styles(package: &mut Package) -> Result<Vec<Style>, Refusal> {
    static STRIP: LazyLock<Regex> =
        LazyLock::new(|| regex(r#"".*?"|\[(?!hh?\]|mm?\]|ss?\])[^\]]*\]"#));
    static DATE: LazyLock<Regex> = LazyLock::new(|| regex(r"(?<![_\\])[dmhysDMHYS]"));
    static DELTA: LazyLock<Regex> = LazyLock::new(|| {
        regex(r"(?i)\[hh?\](:mm(:ss(\.0*)?)?)?|\[mm?\](:ss(\.0*)?)?|\[ss?\](\.0*)?")
    });
    if !package.has("xl/styles.xml") {
        return Ok(Vec::new());
    }
    let root = package.xml("xl/styles.xml")?;
    let mut custom = HashMap::new();
    if let Some(list) = root.child(Ns::Sheet, "numFmts") {
        for node in list.children(Ns::Sheet, "numFmt") {
            let id: Option<u32> = node.attr("numFmtId").and_then(|v| v.parse().ok());
            let (Some(id), Some(code)) = (id, node.attr("formatCode")) else {
                return Err(refuse("unreadable number format"));
            };
            if code.len() > 512 {
                return Err(refuse("number format over the length limit"));
            }
            custom.insert(id, code.to_string());
        }
    }
    let mut out = Vec::new();
    let Some(list) = root.child(Ns::Sheet, "cellXfs") else {
        return Ok(out);
    };
    for xf in list.children(Ns::Sheet, "xf") {
        let id: u32 = xf
            .attr("numFmtId")
            .unwrap_or("0")
            .parse()
            .map_err(|_| refuse("unreadable style"))?;
        let found = custom.get(&id).map(String::as_str).or_else(|| builtin(id));
        // Ids 23-36 and 50-163 are locale date and number formats the file does not spell out.
        let mut doubt =
            (found.is_none() && id < 164).then_some("a locale-specific built-in number format");
        if found.is_none() && id >= 164 {
            return Err(refuse("a style names a number format that is not defined"));
        }
        let format = found.unwrap_or("General").to_string();
        let first = format.split(';').next().unwrap_or("");
        let plain = STRIP.replace_all(first, "");
        if matches(&DELTA, first)? {
            doubt = Some("an elapsed-time format");
        }
        let indent = xf
            .child(Ns::Sheet, "alignment")
            .and_then(|a| a.attr("indent"))
            .map_or(Ok(0), str::parse)
            .map_err(|_| refuse("unreadable alignment"))?;
        out.push(Style {
            date: matches(&DATE, &plain)?,
            format,
            doubt,
            indent,
        });
    }
    Ok(out)
}

/// `Text.content`: the plain text and the rich runs, phonetic hints left out.
fn rich_text(node: &Node) -> String {
    let mut out = String::new();
    for kid in &node.kids {
        if kid.is(Ns::Sheet, "t") {
            out.push_str(&kid.text);
        } else if kid.is(Ns::Sheet, "r") {
            if let Some(t) = kid.child(Ns::Sheet, "t") {
                out.push_str(&t.text);
            }
        }
    }
    out
}

/// openpyxl's `Translator` for the cells that share one formula: move the relative references.
fn translate(formula: &str, rows: i64, columns: i64) -> Result<String, Refusal> {
    static CELL: LazyLock<Regex> =
        LazyLock::new(|| regex(r"^(\$?)([A-Za-z]{1,3})(\$?)([1-9][0-9]{0,6})$"));
    static ROWS: LazyLock<Regex> =
        LazyLock::new(|| regex(r"^(\$?[1-9][0-9]{0,6}):(\$?[1-9][0-9]{0,6})$"));
    static COLUMNS: LazyLock<Regex> =
        LazyLock::new(|| regex(r"^(\$?[A-Za-z]{1,3}):(\$?[A-Za-z]{1,3})$"));
    let cannot = || refuse("a shared formula that cannot be moved safely");
    let row = |text: &str| -> Result<String, Refusal> {
        if text.starts_with('$') {
            return Ok(text.to_string());
        }
        let n = text.parse::<i64>().map_err(|_| cannot())? + rows;
        if n <= 0 {
            return Err(cannot());
        }
        Ok(n.to_string())
    };
    let column = |text: &str| -> Result<String, Refusal> {
        if text.starts_with('$') {
            return Ok(text.to_string());
        }
        let n = text.bytes().fold(0i64, |n, b| {
            n * 26 + i64::from(b.to_ascii_uppercase() - b'A') + 1
        }) + columns;
        if !(1..=18_278).contains(&n) {
            return Err(cannot());
        }
        Ok(letters(n as u32))
    };
    let operand = |token: &str| -> Result<String, Refusal> {
        let split = token.rfind('!').map_or(0, |at| at + 1);
        let (sheet, range) = token.split_at(split);
        if let Some(c) = ROWS.captures(range).map_err(|_| cannot())? {
            return Ok(format!("{sheet}{}:{}", row(&c[1])?, row(&c[2])?));
        }
        if let Some(c) = COLUMNS.captures(range).map_err(|_| cannot())? {
            return Ok(format!("{sheet}{}:{}", column(&c[1])?, column(&c[2])?));
        }
        let mut pieces = Vec::new();
        for piece in range.split(':') {
            pieces.push(match CELL.captures(piece).map_err(|_| cannot())? {
                Some(c) => format!(
                    "{}{}{}{}",
                    &c[1],
                    if c[1].is_empty() {
                        column(&c[2])?
                    } else {
                        c[2].to_string()
                    },
                    &c[3],
                    if c[3].is_empty() {
                        row(&c[4])?
                    } else {
                        c[4].to_string()
                    },
                ),
                None => piece.to_string(),
            });
        }
        Ok(format!("{sheet}{}", pieces.join(":")))
    };
    if formula.contains(['[', '{']) || formula.len() > 8192 {
        return Err(cannot());
    }
    let mut out = String::new();
    let mut token = String::new();
    let mut chars = formula.chars().peekable();
    while let Some(c) = chars.next() {
        if c == '"' {
            out.push_str(&operand(&token)?);
            token.clear();
            out.push(c);
            for c in chars.by_ref() {
                out.push(c);
                if c == '"' {
                    break;
                }
            }
        } else if c == '\'' {
            token.push(c);
            for c in chars.by_ref() {
                token.push(c);
                if c == '\'' {
                    break;
                }
            }
        } else if c.is_alphanumeric() || "_.$:!#?\\".contains(c) {
            token.push(c);
        } else {
            // A name directly before "(" is a function, not a reference.
            if c == '(' {
                out.push_str(&token);
            } else {
                out.push_str(&operand(&token)?);
            }
            token.clear();
            out.push(c);
        }
    }
    out.push_str(&operand(&token)?);
    Ok(out)
}

struct Book {
    styles: Vec<Style>,
    shared: Vec<String>,
    date1904: bool,
    cells: usize,
    text: usize,
}

struct Raw {
    value: Option<Val>,
    formula: Option<String>,
    style: usize,
}

impl Book {
    fn date(&self, serial: f64) -> Result<Val, Refusal> {
        let out_of_range = || refuse("a date outside the supported range");
        if !(0.0..2_958_466.0).contains(&serial) {
            return Err(out_of_range());
        }
        let mut day = serial.floor() as i64;
        let millis = (serial.fract() * 86_400_000.0).round_ties_even() as i64;
        if serial < 1.0 && millis < 86_400_000 {
            let time = chrono::NaiveTime::from_num_seconds_from_midnight_opt(
                (millis / 1000) as u32,
                (millis % 1000) as u32 * 1_000_000,
            );
            return time.map(Val::Time).ok_or_else(out_of_range);
        }
        let epoch = if self.date1904 {
            NaiveDate::from_ymd_opt(1904, 1, 1)
        } else {
            if serial > 0.0 && serial < 60.0 {
                day += 1;
            }
            NaiveDate::from_ymd_opt(1899, 12, 30)
        };
        epoch
            .and_then(|d| d.and_hms_opt(0, 0, 0))
            .and_then(|d| d.checked_add_signed(chrono::TimeDelta::days(day)))
            .and_then(|d| d.checked_add_signed(chrono::TimeDelta::milliseconds(millis)))
            .filter(|d| d.year() <= 9999)
            .map(Val::DateTime)
            .ok_or_else(out_of_range)
    }

    fn value(&self, cell: &Node, style: usize) -> Result<Option<Val>, Refusal> {
        let bad = || refuse("unreadable cell value");
        let kind = cell.attr("t").unwrap_or("n");
        if kind == "inlineStr" {
            return Ok(cell.child(Ns::Sheet, "is").map(|s| Val::Text(rich_text(s))));
        }
        let Some(raw) = cell
            .child(Ns::Sheet, "v")
            .map(|v| v.text.as_str())
            .filter(|t| !t.is_empty())
        else {
            return Ok(None);
        };
        Ok(Some(match kind {
            "n" => {
                let number = raw.trim_matches([' ', '\t', '\n']);
                let value = if number.contains(['.', 'E', 'e']) {
                    let f: f64 = number.parse().map_err(|_| bad())?;
                    if !f.is_finite() {
                        return Err(bad());
                    }
                    Val::Float(f)
                } else {
                    Val::Int(number.parse().map_err(|_| bad())?)
                };
                match self.styles.get(style) {
                    None if style == 0 => value,
                    None => return Err(bad()),
                    Some(s) => {
                        if let Some(why) = s.doubt {
                            return Err(refuse(format!("a number under {why}")));
                        }
                        match (s.date, value) {
                            (true, Val::Int(i)) => self.date(i as f64)?,
                            (true, Val::Float(f)) => self.date(f)?,
                            (_, value) => value,
                        }
                    }
                }
            }
            "s" => {
                let index: usize = raw.parse().map_err(|_| bad())?;
                Val::Text(self.shared.get(index).ok_or_else(bad)?.clone())
            }
            "b" => Val::Bool(raw.parse::<i64>().map_err(|_| bad())? != 0),
            "str" | "e" => Val::Text(raw.to_string()),
            _ => return Err(refuse("a cell type that is not supported")),
        }))
    }

    fn sheet(&mut self, root: &Node, name: &str) -> Result<Sheet, Refusal> {
        if !root.is(Ns::Sheet, "worksheet") {
            return Err(refuse("a sheet that is not a worksheet"));
        }
        let mut merged: Vec<Range> = Vec::new();
        let mut covered: HashMap<(u32, u32), Range> = HashMap::new();
        let mut area = 0;
        if let Some(list) = root.child(Ns::Sheet, "mergeCells") {
            for node in list.children(Ns::Sheet, "mergeCell") {
                let (low, high) = node
                    .attr("ref")
                    .and_then(|r| r.split_once(':'))
                    .ok_or_else(|| refuse("unreadable merged range"))?;
                let (low, high) = (reference(low)?, reference(high)?);
                if low.0 > high.0 || low.1 > high.1 || high.0 > MAX_COLUMN {
                    return Err(refuse("a merged range that is reversed or too wide"));
                }
                area += (high.0 - low.0 + 1) as usize * (high.1 - low.1 + 1) as usize;
                if area > MAX_MERGED_AREA || merged.len() >= MAX_MERGES {
                    return Err(refuse("merged ranges over the limit"));
                }
                let range = (low.0, low.1, high.0, high.1);
                for row in low.1..=high.1 {
                    for column in low.0..=high.0 {
                        if covered.insert((row, column), range).is_some() {
                            return Err(refuse("overlapping merged ranges"));
                        }
                    }
                }
                merged.push(range);
            }
        }

        let mut cells: std::collections::BTreeMap<(u32, u32), Raw> = Default::default();
        let mut hidden_rows = HashSet::new();
        let mut shared: HashMap<&str, (&str, (u32, u32))> = HashMap::new();
        let data = root.child(Ns::Sheet, "sheetData");
        let mut row_counter = 0u32;
        let mut seen: HashSet<(u32, u32)> = HashSet::new();
        for row in data.into_iter().flat_map(|d| d.children(Ns::Sheet, "row")) {
            row_counter = match row.attr("r") {
                Some(r) => r.parse().map_err(|_| refuse("unreadable row number"))?,
                None => row_counter + 1,
            };
            if row_counter == 0 || row_counter > 1_048_576 {
                return Err(refuse("a row number outside the sheet"));
            }
            if flag(row.attr("hidden")) {
                hidden_rows.insert(row_counter);
            }
            let mut column_counter = 0;
            for cell in &row.kids {
                if !cell.is(Ns::Sheet, "c") {
                    return Err(refuse("unexpected element in a row"));
                }
                let (column, at_row) = match cell.attr("r") {
                    Some(r) => reference(r)?,
                    None => (column_counter + 1, row_counter),
                };
                column_counter = column;
                if column > MAX_COLUMN {
                    return Err(refuse("more columns than the limit"));
                }
                self.cells += 1;
                if self.cells > MAX_CELLS || !seen.insert((at_row, column)) {
                    return Err(refuse("too many cells, or one cell twice"));
                }
                let style: usize = cell
                    .attr("s")
                    .map_or(Ok(0), str::parse)
                    .map_err(|_| refuse("unreadable style"))?;
                let value = self.value(cell, style)?;
                let mut formula = None;
                if let Some(f) = cell.child(Ns::Sheet, "f") {
                    let text = match f.attr("t") {
                        None | Some("normal") => format!("={}", f.text),
                        Some("shared") => {
                            let index = f
                                .attr("si")
                                .ok_or_else(|| refuse("unreadable shared formula"))?;
                            match shared.get(index) {
                                Some((master, origin)) => translate(
                                    master,
                                    i64::from(at_row) - i64::from(origin.1),
                                    i64::from(column) - i64::from(origin.0),
                                )?,
                                None => {
                                    shared.insert(index, (f.text.as_str(), (column, at_row)));
                                    format!("={}", f.text)
                                }
                            }
                        }
                        Some(_) => return Err(refuse("an array or data-table formula")),
                    };
                    // A shared master is stored without its "=".
                    let text = if text.starts_with('=') {
                        text
                    } else {
                        format!("={text}")
                    };
                    if text == "=" {
                        return Err(refuse("a formula without its text"));
                    }
                    if value.is_none() {
                        return Err(refuse("a formula without a cached value"));
                    }
                    formula = Some(text);
                }
                if value.is_none() && formula.is_none() {
                    continue;
                }
                if let Some(range) = covered.get(&(at_row, column)) {
                    if (range.0, range.1) != (column, at_row) {
                        return Err(refuse("a value hidden under a merged cell"));
                    }
                }
                if let Some(Val::Text(t)) = &value {
                    self.text += t.len();
                }
                self.text += formula.as_ref().map_or(0, String::len);
                if self.text > MAX_CELL_TEXT {
                    return Err(refuse("more cell text than the limit"));
                }
                cells.insert(
                    (at_row, column),
                    Raw {
                        value,
                        formula,
                        style,
                    },
                );
            }
        }
        // openpyxl gives an empty cell that carries a link the link as its value.
        if let Some(list) = root.child(Ns::Sheet, "hyperlinks") {
            for link in list.children(Ns::Sheet, "hyperlink") {
                let target = link.attr("ref").ok_or_else(|| refuse("unreadable link"))?;
                let at = reference(target.split(':').next().unwrap_or(""))?;
                if target.contains(':') || !cells.contains_key(&(at.1, at.0)) {
                    return Err(refuse("a link on an empty cell or a range"));
                }
            }
        }

        let max_column = cells
            .keys()
            .map(|k| k.1)
            .chain(merged.iter().map(|r| r.2))
            .max()
            .unwrap_or(0);
        let mut filled: Vec<u32> = cells
            .iter()
            .filter(|c| c.1.value.is_some())
            .map(|c| c.0 .0)
            .collect();
        filled.dedup();
        let header_row = filled.first().copied();
        // A headerless sheet is the Python reader's.
        if header_row.is_some_and(|header| {
            is_data_row(
                cells
                    .range((header, 0)..=(header, u32::MAX))
                    .map(|c| (c.1.formula.is_some(), c.1.value.as_ref())),
            )
        }) {
            return Err(refuse("a sheet without a heading row"));
        }

        let mut headers = std::collections::BTreeMap::new();
        if let Some(header) = header_row {
            for column in 1..=max_column {
                let from = match covered.get(&(header, column)) {
                    Some(range) if (range.0, range.1) != (column, header) => {
                        // Only an anchor in this row is carried across.
                        if range.1 != header {
                            continue;
                        }
                        range.0
                    }
                    _ => column,
                };
                let value = cells.get(&(header, from)).and_then(|c| c.value.as_ref());
                if let Some(label) = value
                    .map(|v| strip(&v.str()).to_string())
                    .filter(|l| !l.is_empty())
                {
                    self.text += label.len();
                    if self.text > MAX_CELL_TEXT {
                        return Err(refuse("more heading text than the limit"));
                    }
                    headers.insert(column, label);
                }
            }
        }

        let mut merges_by_row: HashMap<u32, Vec<Range>> = HashMap::new();
        for range in &merged {
            for row in range.1..=range.3 {
                merges_by_row.entry(row).or_default().push(*range);
            }
        }
        let mut rows = Vec::new();
        for &number in filled.iter().skip(1) {
            let mut columns: Vec<u32> = cells
                .range((number, 0)..=(number, u32::MAX))
                .map(|c| c.0 .1)
                .collect();
            for range in merges_by_row.get(&number).into_iter().flatten() {
                columns.extend((range.0..=range.2).filter(|&c| (c, number) != (range.0, range.1)));
            }
            columns.sort_unstable();
            columns.dedup();
            let mut out = Vec::new();
            for column in columns {
                let range = covered.get(&(number, column)).copied();
                if range.is_some_and(|r| (r.0, r.1) != (column, number)) {
                    self.cells += 1;
                    if self.cells > MAX_CELLS {
                        return Err(refuse("too many cells"));
                    }
                    out.push(Cell {
                        row: number,
                        column,
                        value: None,
                        formula: None,
                        error: None,
                        number_format: None,
                        percent: false,
                        scale: None,
                        merged: range,
                        covered: true,
                        indent: 0,
                    });
                    continue;
                }
                let Some(raw) = cells.remove(&(number, column)) else {
                    continue;
                };
                let style = self.styles.get(raw.style);
                if style.is_none() && raw.style != 0 {
                    return Err(refuse("unreadable style"));
                }
                let format = style.map_or("General", |s| s.format.as_str());
                let error = match &raw.value {
                    Some(Val::Text(t)) if ERRORS.contains(&t.as_str()) => Some(t.clone()),
                    _ => None,
                };
                // Python attaches the hint whatever the value is.
                let scale = scaling(format, raw.value.as_ref())?;
                let percent = active_section(format, raw.value.as_ref())?.contains('%');
                out.push(Cell {
                    row: number,
                    column,
                    value: raw.value,
                    formula: raw.formula,
                    error,
                    number_format: Some(format.to_string()),
                    percent,
                    scale,
                    merged: range,
                    covered: false,
                    indent: style.map_or(0, |s| s.indent),
                });
            }
            if !out.is_empty() {
                rows.push(Row {
                    row: number,
                    cells: out,
                    hidden: hidden_rows.contains(&number),
                });
            }
        }

        // How hidden columns and ungathered graphics are said is the Python reader's.
        if root.children(Ns::Sheet, "cols").any(|list| {
            list.children(Ns::Sheet, "col")
                .any(|column| flag(column.attr("hidden")))
        }) {
            return Err(refuse("hidden columns"));
        }
        if root.child(Ns::Sheet, "drawing").is_some() {
            return Err(refuse("a sheet with charts or images"));
        }
        merged.sort_by_key(|r| range_text(*r));
        Ok(Sheet {
            name: name.to_string(),
            headers,
            header_row,
            rows,
            merged,
            hidden_columns: Vec::new(),
            filtered: root
                .child(Ns::Sheet, "autoFilter")
                .and_then(|f| f.attr("ref"))
                .is_some_and(|r| !r.is_empty()),
        })
    }
}

const ERRORS: [&str; 10] = [
    "#DIV/0!",
    "#N/A",
    "#NAME?",
    "#NULL!",
    "#NUM!",
    "#REF!",
    "#VALUE!",
    "#SPILL!",
    "#CALC!",
    "#GETTING_DATA",
];

fn read(bytes: &[u8]) -> Result<Vec<Sheet>, Refusal> {
    let mut package = Package::open(bytes)?;
    let types = package.xml("[Content_Types].xml")?;
    let part_of = |wanted: &str| {
        types
            .children(Ns::Package, "Override")
            .find(|o| o.attr("ContentType") == Some(wanted))
            .and_then(|o| o.attr("PartName"))
            .map(|p| p.trim_start_matches('/').to_string())
    };
    let workbook_path =
        part_of("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml")
            .ok_or_else(|| refuse("no plain .xlsx workbook part"))?;
    let shared_path =
        part_of("application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml");
    let workbook = package.xml(&workbook_path)?;
    if !workbook.is(Ns::Sheet, "workbook") {
        return Err(refuse("a workbook in another namespace (strict OOXML)"));
    }
    let mut shared = Vec::new();
    if let Some(path) = shared_path {
        for si in package.xml(&path)?.children(Ns::Sheet, "si") {
            shared.push(rich_text(si).replace("x005F_", ""));
        }
    }
    let mut book = Book {
        styles: styles(&mut package)?,
        shared,
        date1904: flag(
            workbook
                .child(Ns::Sheet, "workbookPr")
                .and_then(|p| p.attr("date1904")),
        ),
        cells: 0,
        text: 0,
    };
    let rels = package.rels(&workbook_path)?;
    let list = workbook
        .child(Ns::Sheet, "sheets")
        .ok_or_else(|| refuse("a workbook without sheets"))?;
    let mut sheets = Vec::new();
    let mut names = HashSet::new();
    for node in list.children(Ns::Sheet, "sheet") {
        let name = node
            .attr("name")
            .filter(|n| !n.is_empty() && !n.contains(['\\', '/', '*', '?', ':', '[', ']']));
        let name = name.ok_or_else(|| refuse("unreadable sheet name"))?;
        if !names.insert(name.to_lowercase()) || sheets.len() >= MAX_SHEETS {
            return Err(refuse("two sheets with one name, or too many sheets"));
        }
        if node.attr("state").is_some_and(|s| s != "visible") {
            return Err(refuse("a hidden sheet"));
        }
        let id = node.attr_ns(Ns::Relationships, "id");
        let path = rels
            .iter()
            .find(|r| Some(r.id.as_str()) == id && r.kind == "worksheet")
            .and_then(|r| r.target.as_deref())
            .ok_or_else(|| refuse("a sheet without a worksheet part"))?;
        let root = package.xml(path)?;
        sheets.push(book.sheet(&root, name)?);
    }
    Ok(sheets)
}

/// The file name without its extension (`Path.stem`).
fn stem(file_name: &str) -> &str {
    let name = crate::pyfmt::basename(file_name);
    match name.rfind('.') {
        Some(dot) if dot > 0 && dot + 1 < name.len() => &name[..dot],
        _ => name,
    }
}

pub(super) fn parse(file_name: &str, bytes: &[u8], options: &Options) -> Result<Parsed, Refusal> {
    if options.experimental_headings {
        return Err(refuse("experimental heading settings are on"));
    }
    let sheets = read(bytes)?;
    let layouts: Vec<_> = sheets
        .iter()
        .map(|s| {
            s.header_row
                .map(|_| super::xlsx_layout::layout(s))
                .transpose()
        })
        .collect::<Result<_, _>>()?;
    let written = super::xlsx_chunks::chunk(stem(file_name), &sheets, &layouts, options)?;
    let structure = super::xlsx_layout::record(&sheets, &layouts)?;
    Ok(Parsed {
        recipe: Recipe {
            chunk_size: 0,
            overlap: 0,
            splitter: format!(
                "xlsx_row_tokcap2:max_tokens={}:period_context={}:context_v=3",
                options.max_tokens,
                u8::from(options.period_context)
            ),
            parser_name: XLSX_PARSER.0,
            parser_version: XLSX_PARSER.1,
        },
        units: written.units,
        chunks: written.chunks,
        structure: Some(structure),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn shared_formulas_move_like_openpyxl() {
        assert_eq!(
            translate(
                "=SUM(B2:C2)*$D$1+'My Sheet'!A2&\"A1\"+LOG10(E$4)+1:1+F:F",
                2,
                1
            )
            .unwrap(),
            "=SUM(C4:D4)*$D$1+'My Sheet'!B4&\"A1\"+LOG10(F$4)+3:3+G:G"
        );
        assert!(translate("=Table1[Col]", 1, 0).is_err());
        assert!(translate("=A1", -1, 0).is_err());
    }

    #[test]
    fn scales_and_percentages_follow_the_section_shown() {
        let read = |format: &str, value: i64| {
            let value = Val::Int(value);
            (
                scaling(format, Some(&value)).ok().unwrap(),
                active_section(format, Some(&value))
                    .ok()
                    .unwrap()
                    .contains('%'),
            )
        };
        let thousands = Some("thousands".to_string());
        assert_eq!(read("#,##0,", 1), (thousands.clone(), false));
        assert_eq!(read("#,##0, \"K\"", 1), (thousands.clone(), false));
        assert_eq!(read("0;#,##0,,", -1), (Some("millions".into()), false));
        assert_eq!(read("0.0\" %\"", 1), (None, false));
        assert_eq!(read("0\\%", 1), (None, false));
        assert_eq!(read("0.0%", 1), (None, true));
        assert_eq!(
            read("[<1000]0;0,", 1).0.unwrap(),
            "conditional display format (not interpreted)"
        );
    }

    #[test]
    fn a_first_row_of_figures_is_not_a_heading() {
        let row = |values: &[Val]| is_data_row(values.iter().map(|v| (false, Some(v))));
        assert!(row(&[Val::Text("Total".into()), Val::Int(40)]));
        assert!(!row(&[
            Val::Text("Item".into()),
            Val::Int(2024),
            Val::Int(2025)
        ]));
        assert!(!row(&[Val::Int(1), Val::Int(2), Val::Int(3)]));
        assert!(is_data_row([(true, None)].into_iter()));
    }
}
