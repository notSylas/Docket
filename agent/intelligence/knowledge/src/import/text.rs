//! Decoding, blocks and chunks of one file (`text_family.py`). Offsets are in characters of the decoded text.

use fancy_regex::Regex;
use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};

use super::office::{self, OfficeSettings};
use super::pyjson::{dumps, Layout};
use super::structure::CsvSheet;
use super::tokens::Counter;
use super::{csv, Unsure};
use crate::office::Recipe;
use crate::pyfmt::is_space;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum Kind {
    Text,
    Markdown,
    Csv,
    Xlsx,
    Pptx,
}

impl Kind {
    /// Read as decoded text rather than as a zipped document.
    pub fn is_text(self) -> bool {
        matches!(self, Self::Text | Self::Markdown | Self::Csv)
    }

    /// From the extension, case ignored.
    pub fn of(name: &str) -> Option<Self> {
        let (stem, suffix) = name.rsplit_once('.')?;
        if stem.is_empty() || stem.ends_with('/') {
            return None;
        }
        match suffix.to_lowercase().as_str() {
            "txt" => Some(Self::Text),
            "md" => Some(Self::Markdown),
            "csv" => Some(Self::Csv),
            "xlsx" => Some(Self::Xlsx),
            "pptx" => Some(Self::Pptx),
            _ => None,
        }
    }
}

/// `TextFamilyParser`.
const PARSER: (&str, &str) = ("offline-text", "1");

pub(crate) struct Decoded {
    pub text: String,
    pub encoding: &'static str,
    pub lossy: bool,
}

/// UTF-8, with or without its mark, else cp1252. The UTF-16 and UTF-32 readings are left to Python.
fn decode(data: &[u8]) -> Result<Decoded, Unsure> {
    let found = |text: String, encoding, lossy| Decoded {
        text,
        encoding,
        lossy,
    };
    if let Some(body) = data.strip_prefix(b"\xef\xbb\xbf") {
        let text = std::str::from_utf8(body).map_err(|_| Unsure("encoding"))?;
        return Ok(found(text.into(), "utf-8-sig", false));
    }
    if data.starts_with(b"\xff\xfe")
        || data.starts_with(b"\xfe\xff")
        || data.starts_with(b"\0\0\xfe\xff")
    {
        return Err(Unsure("encoding"));
    }
    let sample = &data[..data.len().min(4096)];
    if sample.len() >= 4 && sample.contains(&0) {
        return Err(Unsure("encoding"));
    }
    Ok(match std::str::from_utf8(data) {
        Ok(text) => found(text.into(), "utf-8", false),
        Err(_) => found(
            data.iter().map(|b| cp1252(*b)).collect(),
            "cp1252-fallback",
            true,
        ),
    })
}

fn cp1252(byte: u8) -> char {
    const HIGH: [char; 32] = [
        '€', '\u{fffd}', '‚', 'ƒ', '„', '…', '†', '‡', 'ˆ', '‰', 'Š', '‹', 'Œ', '\u{fffd}', 'Ž',
        '\u{fffd}', '\u{fffd}', '‘', '’', '“', '”', '•', '–', '—', '˜', '™', 'š', '›', 'œ',
        '\u{fffd}', 'ž', 'Ÿ',
    ];
    match byte {
        0x80..=0x9f => HIGH[usize::from(byte - 0x80)],
        other => char::from(other),
    }
}

/// `check_file_signature` for a text file: a known binary start, a NUL or one percent control characters in the head.
pub fn is_binary(data: &[u8]) -> Result<bool, Unsure> {
    const MAGIC: &[&[u8]] = &[
        b"%PDF-",
        b"PK\x03\x04",
        b"\x7fELF",
        b"\x89PNG",
        b"\xff\xd8\xff",
    ];
    let head = &data[..data.len().min(65_536)];
    if MAGIC.iter().any(|m| head.starts_with(m)) {
        return Ok(true);
    }
    let text = decode(head)?.text;
    let (mut total, mut controls, mut nul) = (0usize, 0usize, false);
    for c in text.chars() {
        total += 1;
        nul |= c == '\0';
        controls += usize::from(c < ' ' && !matches!(c, '\t' | '\n' | '\x0c' | '\r'));
    }
    Ok(total > 0 && (nul || controls * 100 >= total))
}

struct Block {
    text: String,
    locator: Map<String, Value>,
    heading_path: Vec<String>,
    kind: &'static str,
    /// CSV rows only.
    row: Option<CsvRow>,
}

/// `(column, label, value)` of every non-empty field of one record, in order.
struct CsvRow {
    fields: Vec<(u64, String, String)>,
    lead: &'static str,
    key: String,
}

const CSV_HEADER_LEAD: &str = "Columns: ";
const CSV_LABEL_CHARS: usize = 120;

fn object(value: Value) -> Map<String, Value> {
    match value {
        Value::Object(map) => map,
        _ => Map::new(),
    }
}

/// `str.splitlines(keepends=True)`.
fn split_lines(text: &str) -> impl Iterator<Item = &str> {
    let mut rest = text;
    std::iter::from_fn(move || {
        if rest.is_empty() {
            return None;
        }
        let breaks = |c: char| {
            matches!(
                c,
                '\n' | '\r' | '\x0b' | '\x0c' | '\x1c'
                    ..='\x1e' | '\u{85}' | '\u{2028}' | '\u{2029}'
            )
        };
        let end = match rest.char_indices().find(|(_, c)| breaks(*c)) {
            Some((at, '\r')) if rest[at..].starts_with("\r\n") => at + 2,
            Some((at, c)) => at + c.len_utf8(),
            None => rest.len(),
        };
        let (line, after) = rest.split_at(end);
        rest = after;
        Some(line)
    })
}

fn pattern(text: &str) -> Result<Regex, Unsure> {
    Regex::new(text).map_err(|_| Unsure("pattern"))
}

/// One block per Markdown heading section; a plain text file is one block.
fn line_blocks(text: &str, markdown: bool) -> Result<Vec<Block>, Unsure> {
    let fence_line = pattern(r"\A[\s\x1c-\x1f]{0,3}(`{3,}|~{3,})")?;
    let heading_line =
        pattern(r"\A {0,3}(#{1,6})[\s\x1c-\x1f]+(.+?)[\s\x1c-\x1f]*#*[\s\x1c-\x1f]*\z")?;
    let mut blocks = Vec::new();
    let mut stack: Vec<(usize, String)> = Vec::new();
    let mut current = String::new();
    let (mut start, mut fence, mut count) = (1usize, None::<(char, usize)>, 0usize);
    let flush = |current: &mut String,
                 stack: &[(usize, String)],
                 blocks: &mut Vec<Block>,
                 start: usize,
                 end: usize| {
        if !current.chars().all(is_space) {
            let path: Vec<String> = stack.iter().map(|(_, h)| h.clone()).collect();
            blocks.push(Block {
                text: current.clone(),
                locator: object(
                    json!({"line_start": start, "line_end": end, "heading_path": path}),
                ),
                heading_path: path,
                kind: "text_lines",
                row: None,
            });
        }
        current.clear();
    };
    for (index, line) in split_lines(text).enumerate() {
        let number = index + 1;
        count = number;
        let failed = |_| Unsure("pattern_backtracking");
        let (mut marker, mut heading) = (None, None);
        if markdown {
            marker = fence_line
                .captures(line)
                .map_err(failed)?
                .and_then(|c| c.get(1))
                .and_then(|m| Some((m.as_str().chars().next()?, m.as_str().len())));
            if fence.is_none() {
                heading = heading_line.captures(line).map_err(failed)?;
            }
        }
        if let Some(found) = heading {
            flush(&mut current, &stack, &mut blocks, start, number - 1);
            start = number;
            let level = found.get(1).map_or(0, |m| m.as_str().len());
            while stack.last().is_some_and(|(l, _)| *l >= level) {
                stack.pop();
            }
            let title = found.get(2).map_or("", |m| m.as_str());
            stack.push((level, title.to_string()));
        }
        if current.is_empty() {
            start = number;
        }
        current.push_str(line);
        if let Some((mark, length)) = marker {
            match fence {
                Some((open, open_length)) if mark == open && length >= open_length => fence = None,
                Some(_) => {}
                None => fence = Some((mark, length)),
            }
        }
    }
    flush(&mut current, &stack, &mut blocks, start, count);
    Ok(blocks)
}

/// One block per CSV record: its non-empty fields, each with its column name.
fn csv_blocks(text: &str) -> Result<(Vec<Block>, Option<CsvSheet>), Unsure> {
    // `str.isdigit` and `complex` read other digits too; this port does not.
    if text.chars().any(|c| !c.is_ascii() && c.is_numeric()) || text.contains('\0') {
        return Err(Unsure("csv_characters"));
    }
    let (records, dialect) = csv::rows(text)?;
    if records.is_empty() {
        return Ok((Vec::new(), None));
    }
    let has_header = csv::has_header(text, &records)?;
    let delimiter = dialect.delimiter.to_string();
    let joined_words = |v: &str, limit: usize| -> String {
        let words: Vec<&str> = v.split(is_space).filter(|w| !w.is_empty()).collect();
        words.join(" ").chars().take(limit).collect()
    };
    let mut blocks = Vec::new();
    for (row, record) in records.iter().enumerate() {
        let is_header = has_header && row == 0;
        let key = record
            .iter()
            .find(|v| !v.chars().all(is_space))
            .map_or_else(String::new, |v| joined_words(v, 60));
        let mut fields = Vec::new();
        for (column, value) in record.iter().enumerate() {
            if value.chars().all(is_space) {
                continue;
            }
            let header = records
                .first()
                .filter(|_| has_header)
                .and_then(|h| h.get(column))
                .filter(|h| !h.is_empty());
            let name = header.map_or_else(|| format!("Column {}", column + 1), String::clone);
            let label = if is_header {
                String::new()
            } else {
                format!("{}: ", joined_words(&name, CSV_LABEL_CHARS))
            };
            fields.push((column as u64 + 1, label, value.clone()));
        }
        if fields.is_empty() {
            continue;
        }
        let path = vec![format!("Record {}", row + 1)];
        let lead = if is_header { CSV_HEADER_LEAD } else { "" };
        let body: Vec<String> = fields.iter().map(|(_, l, v)| format!("{l}{v}")).collect();
        blocks.push(Block {
            text: format!("{lead}{}", body.join("; ")),
            locator: object(json!({
                "record": row + 1, "delimiter": delimiter, "has_header": has_header,
                "is_header": is_header, "heading_path": path,
            })),
            heading_path: path,
            kind: "csv_row",
            row: Some(CsvRow { fields, lead, key }),
        });
    }
    let sheet = CsvSheet {
        records,
        has_header,
        delimiter,
        empty: blocks.is_empty(),
    };
    Ok((blocks, Some(sheet)))
}

pub(crate) struct Unit {
    pub heading: Option<String>,
    /// The headings the indexes see before the chunk.
    pub heading_path: Vec<String>,
    /// The `Context:` line they see with them (spreadsheet rows).
    pub context: Vec<String>,
    pub text: String,
    pub content_hash: String,
    pub kind: &'static str,
    pub locator_json: String,
    /// The record and columns a CSV row passage holds.
    pub cells: Option<(u64, Vec<u64>)>,
}

/// How a text file's bytes were decoded, for the object's manifest.
pub(crate) struct DecodedAs {
    pub encoding: &'static str,
    pub lossy: bool,
    pub text_sha256: String,
}

/// The structured record the file also gets.
pub(crate) enum Structure {
    None,
    Csv(CsvSheet),
    /// The body `extract_workbook` returns.
    Workbook(Value),
}

/// One file read and cut; nothing about it has touched the library.
pub struct Prepared {
    pub(crate) units: Vec<Unit>,
    pub(crate) recipe: Recipe,
    pub(crate) decoded: Option<DecodedAs>,
    pub(crate) structure: Structure,
}

impl Prepared {
    pub fn chunks(&self) -> usize {
        self.units.len()
    }

    /// The encoding was guessed: the bytes are not UTF-8 and were read as Windows-1252.
    pub fn guessed_encoding(&self) -> bool {
        self.decoded.as_ref().is_some_and(|d| d.lossy)
    }

    /// `(text, locator JSON, heading)` of each chunk, as stored.
    pub fn units(&self) -> impl Iterator<Item = (&str, &str, Option<&str>)> {
        self.units.iter().map(|u| {
            (
                u.text.as_str(),
                u.locator_json.as_str(),
                u.heading.as_deref(),
            )
        })
    }
}

fn unit(
    text: String,
    heading_path: Vec<String>,
    kind: &'static str,
    mut locator: Map<String, Value>,
    decoded: &Decoded,
    cells: Option<(u64, Vec<u64>)>,
) -> Unit {
    locator.insert("encoding".into(), decoded.encoding.into());
    locator.insert("lossy".into(), decoded.lossy.into());
    locator.insert("decoded_text_version".into(), 1.into());
    Unit {
        heading: heading_path.last().cloned(),
        heading_path,
        context: Vec::new(),
        content_hash: sha256_hex(text.as_bytes()),
        text,
        kind,
        locator_json: dumps(&Value::Object(locator), Layout::Spaced, true),
        cells,
    }
}

pub(crate) fn sha256_hex(bytes: &[u8]) -> String {
    Sha256::digest(bytes)
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}

/// End of the slice from `start` that a binary search finds to fit `cap` tokens (`_longest_fit`).
fn longest_fit(
    start: usize,
    size: usize,
    cap: usize,
    mut count: impl FnMut(usize, usize) -> Result<usize, Unsure>,
) -> Result<usize, Unsure> {
    let mut step = cap.max(1);
    let limit = loop {
        let limit = (start + step).min(size);
        let tokens = count(start, limit)?;
        if limit == size && tokens <= cap {
            return Ok(size);
        }
        if limit == size || tokens > 2 * cap {
            break limit;
        }
        step *= 2;
    };
    let (mut low, mut high) = (start + 1, size);
    while low < high {
        let middle = (low + high).div_ceil(2);
        if middle < limit && count(start, middle)? <= cap {
            low = middle;
        } else {
            high = middle - 1;
        }
    }
    Ok(low)
}

/// One passage of a CSV row; offsets are characters of the block's text.
struct RowPart {
    text: String,
    columns: Vec<u64>,
    start: usize,
    end: usize,
}

/// `_row_parts`: the whole row when it fits the cap, else whole `name: value` fields packed in order. A field that
/// alone exceeds the cap is cut, its name repeated before every piece; no value is dropped.
fn row_parts(
    text: &str,
    row: &CsvRow,
    cap: usize,
    counter: &Counter,
) -> Result<Vec<RowPart>, Unsure> {
    let length = |t: &str| t.chars().count();
    if counter.count(text)? <= cap {
        return Ok(vec![RowPart {
            text: text.to_string(),
            columns: row.fields.iter().map(|f| f.0).collect(),
            start: 0,
            end: length(text),
        }]);
    }
    let mut parts = Vec::new();
    let mut held = RowPart {
        text: String::new(),
        columns: Vec::new(),
        start: 0,
        end: 0,
    };
    let mut at = length(row.lead);
    for (index, (column, label, value)) in row.fields.iter().enumerate() {
        at += if index > 0 { 2 } else { 0 };
        let piece = format!("{label}{value}");
        let size = length(&piece);
        let joined = (!held.columns.is_empty()).then(|| format!("{}; {piece}", held.text));
        match joined {
            Some(joined) if counter.count(&joined)? <= cap => {
                held.text = joined;
                held.columns.push(*column);
                held.end = at + size;
            }
            _ => {
                if !held.columns.is_empty() {
                    parts.push(RowPart {
                        text: std::mem::take(&mut held.text),
                        columns: std::mem::take(&mut held.columns),
                        start: held.start,
                        end: held.end,
                    });
                }
                let lead = if parts.is_empty() { row.lead } else { "" };
                let own = format!("{lead}{piece}");
                if counter.count(&own)? <= cap {
                    held = RowPart {
                        text: own,
                        columns: vec![*column],
                        start: at - length(lead),
                        end: at + size,
                    };
                } else {
                    let head = if counter.count(label)? < cap {
                        label.as_str()
                    } else {
                        ""
                    };
                    cut_field(
                        &mut parts,
                        *column,
                        head,
                        value,
                        at + length(label),
                        cap,
                        counter,
                    )?;
                }
            }
        }
        at += size;
    }
    if !held.columns.is_empty() {
        parts.push(held);
    }
    Ok(parts)
}

fn cut_field(
    parts: &mut Vec<RowPart>,
    column: u64,
    head: &str,
    value: &str,
    offset: usize,
    cap: usize,
    counter: &Counter,
) -> Result<(), Unsure> {
    let chars: Vec<char> = head.chars().chain(value.chars()).collect();
    let skip = head.chars().count();
    let total = chars.len() - skip;
    let slice = |a: usize, b: usize| chars[skip + a..skip + b].iter().collect::<String>();
    let mut done = 0;
    while done < total {
        // `head + value[done:]`, counted from its start.
        let joined = |end: usize| {
            let mut text: String = head.chars().take(end).collect();
            text.extend(&chars[skip + done..skip + done + end.saturating_sub(skip)]);
            text
        };
        let length = skip + total - done;
        let mut size = longest_fit(0, length, cap, |_, b| counter.count(&joined(b)))?;
        if size < length {
            let text: Vec<char> = joined(size).chars().collect();
            if let Some(found) = text[skip.min(size)..]
                .iter()
                .rposition(|c| matches!(c, '\n' | ' '))
            {
                if found > 0 {
                    size = skip + found + 1;
                }
            }
        }
        let take = size.saturating_sub(skip).max(1);
        let cut = slice(done, done + take);
        if !cut.chars().all(is_space) {
            parts.push(RowPart {
                columns: vec![column],
                start: offset + done,
                end: offset + done + take,
                text: format!("{head}{cut}"),
            });
        }
        done += take;
    }
    Ok(())
}

pub fn prepare(
    data: &[u8],
    file_name: &str,
    kind: Kind,
    counter: &Counter,
    settings: OfficeSettings,
) -> Result<Prepared, Unsure> {
    let cap = settings.max_tokens;
    if cap == 0 {
        return Err(Unsure("chunk_max_tokens"));
    }
    if !kind.is_text() {
        return office::prepare(data, file_name, counter, settings);
    }
    let decoded = decode(data)?;
    let (blocks, sheet) = match kind {
        Kind::Csv => csv_blocks(&decoded.text)?,
        _ => (line_blocks(&decoded.text, kind == Kind::Markdown)?, None),
    };
    let mut units = Vec::new();
    for block in blocks {
        if let Some(row) = &block.row {
            let parts = row_parts(&block.text, row, cap, counter)?;
            let total = parts.len();
            for (number, part) in parts.into_iter().enumerate() {
                let mut locator = block.locator.clone();
                let mut path = block.heading_path.clone();
                // A later passage of a long row still says which row it is.
                if number > 0 && !row.key.is_empty() {
                    let record = locator.get("record").and_then(Value::as_u64).unwrap_or(0);
                    path = vec![format!("Record {record}: {}", row.key)];
                    locator.insert("heading_path".into(), json!(path));
                }
                if total > 1 {
                    locator.insert("part".into(), (number + 1).into());
                    locator.insert("of".into(), total.into());
                }
                locator.insert("columns".into(), json!(part.columns));
                locator.insert("char_start".into(), part.start.into());
                locator.insert("char_end".into(), part.end.into());
                let cells = locator
                    .get("record")
                    .and_then(Value::as_u64)
                    .map(|record| (record, part.columns));
                units.push(unit(part.text, path, block.kind, locator, &decoded, cells));
            }
            continue;
        }
        // Byte offset of every character, and of the end.
        let at: Vec<usize> = block
            .text
            .char_indices()
            .map(|(i, _)| i)
            .chain([block.text.len()])
            .collect();
        let size = at.len() - 1;
        let chars: Vec<char> = block.text.chars().collect();
        let (mut start, mut lines_before) = (0usize, 0usize);
        while start < size {
            let mut end = longest_fit(start, size, cap, |a, b| {
                counter.count(&block.text[at[a]..at[b]])
            })?;
            if end < size {
                // Prefer a line or word boundary, kept in this slice.
                if let Some(found) = chars[start..end]
                    .iter()
                    .rposition(|c| matches!(c, '\n' | ' '))
                {
                    if found > 0 {
                        end = start + found + 1;
                    }
                }
            }
            let text = &block.text[at[start]..at[end]];
            if !text.chars().all(is_space) {
                let mut locator = block.locator.clone();
                locator.insert("char_start".into(), start.into());
                locator.insert("char_end".into(), end.into());
                if let Some(line) = locator.get("line_start").and_then(Value::as_u64) {
                    let line = line + lines_before as u64;
                    let inside = text.trim_end_matches(['\r', '\n']).matches('\n').count();
                    locator.insert("line_start".into(), line.into());
                    locator.insert("line_end".into(), (line + inside as u64).into());
                }
                units.push(unit(
                    text.to_string(),
                    block.heading_path.clone(),
                    block.kind,
                    locator,
                    &decoded,
                    None,
                ));
            }
            lines_before += text.matches('\n').count();
            start = end;
        }
    }
    Ok(Prepared {
        units,
        recipe: Recipe {
            chunk_size: 0,
            overlap: 0,
            // CSV rows are marked on their own, so that other text files stay current (`recipes.CSV_ROWS`).
            splitter: format!(
                "text_exact_v1:max_tokens={cap}:decoded_v=1{}",
                if kind == Kind::Csv { ":csv_rows=1" } else { "" }
            ),
            parser_name: PARSER.0,
            parser_version: PARSER.1,
        },
        decoded: Some(DecodedAs {
            encoding: decoded.encoding,
            lossy: decoded.lossy,
            text_sha256: sha256_hex(decoded.text.as_bytes()),
        }),
        structure: sheet.map_or(Structure::None, Structure::Csv),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn settings(max_tokens: usize) -> OfficeSettings {
        OfficeSettings {
            max_tokens,
            period_context: true,
            experimental_headings: false,
        }
    }

    #[test]
    fn markdown_sections_keep_their_heading_trail_and_fences() {
        let text = "intro\n# A\none\n```\n# not a heading\n```\n## B ##\ntwo\n";
        let counter = Counter::Heuristic;
        let prepared = prepare(
            text.as_bytes(),
            "a.md",
            Kind::Markdown,
            &counter,
            settings(512),
        )
        .unwrap();
        let headings: Vec<_> = prepared.units.iter().map(|u| u.heading.clone()).collect();
        assert_eq!(headings, [None, Some("A".into()), Some("B".into())]);
        assert!(prepared.units[1].text.contains("# not a heading"));
        assert_eq!(prepared.units[2].heading_path, ["A", "B"]);
    }

    #[test]
    fn a_csv_row_is_one_passage_with_its_column_names() {
        let text = "Company,Units\nAcme,120\nBeta,\n";
        let prepared = prepare(
            text.as_bytes(),
            "a.csv",
            Kind::Csv,
            &Counter::Heuristic,
            settings(512),
        )
        .unwrap();
        let texts: Vec<&str> = prepared.units.iter().map(|u| u.text.as_str()).collect();
        assert_eq!(
            texts,
            [
                "Columns: Company; Units",
                "Company: Acme; Units: 120",
                "Company: Beta"
            ]
        );
        assert_eq!(prepared.units[1].cells, Some((2, vec![1, 2])));
        assert!(prepared.recipe.splitter.ends_with(":csv_rows=1"));
    }

    #[test]
    fn a_wide_or_long_row_is_split_within_the_cap_without_losing_a_value() {
        let long = "word ".repeat(60);
        let head: Vec<String> = (0..30).map(|i| format!("field{i}")).collect();
        let mut cells: Vec<String> = (0..30).map(|i| format!("value{i}")).collect();
        cells[7] = long.clone();
        let text = format!("{}\n{}\n", head.join(","), cells.join(","));
        let counter = Counter::Heuristic;
        let prepared =
            prepare(text.as_bytes(), "w.csv", Kind::Csv, &counter, settings(30)).unwrap();
        assert!(prepared
            .units
            .iter()
            .all(|u| counter.count(&u.text).unwrap() <= 30));
        let row: Vec<&Unit> = prepared
            .units
            .iter()
            .filter(|u| u.cells.as_ref().is_some_and(|c| c.0 == 2))
            .collect();
        let held: std::collections::BTreeSet<u64> = row
            .iter()
            .flat_map(|u| u.cells.as_ref().map(|c| c.1.clone()).unwrap_or_default())
            .collect();
        assert_eq!(held.len(), 30);
        let words: usize = row.iter().map(|u| u.text.matches("word").count()).sum();
        assert_eq!(words, 60);
        assert!(row[1].heading_path[0].ends_with(": value0"));
    }

    #[test]
    fn digits_and_other_scripts_cost_more_than_english() {
        let count = |t: &str| Counter::Heuristic.count(t).unwrap();
        assert_eq!(count("abc def ghi"), 4);
        assert_eq!(count("123456"), 3);
        assert_eq!(count("東京"), 3);
    }

    #[test]
    fn a_long_heading_trail_keeps_the_file_name_and_the_nearest_heading() {
        let text = format!("# {}\n## Near\nbody\n", "x".repeat(600));
        let prepared = prepare(
            text.as_bytes(),
            "a.md",
            Kind::Markdown,
            &Counter::Heuristic,
            settings(512),
        )
        .unwrap();
        let indexed = crate::import::index_texts("a.md", &prepared).pop().unwrap();
        let prefix = indexed.split('\n').next().unwrap();
        assert!(
            prefix.starts_with("a.md > ") && prefix.ends_with("> Near"),
            "{prefix}"
        );
        assert_eq!(prefix.chars().count(), 305);
    }

    #[test]
    fn long_text_is_cut_at_words() {
        let text = "word ".repeat(100);
        let counter = Counter::Heuristic;
        let prepared =
            prepare(text.as_bytes(), "a.txt", Kind::Text, &counter, settings(20)).unwrap();
        assert!(prepared.units.iter().all(|u| u.text.ends_with(' ')));
        let joined: String = prepared.units.iter().map(|u| u.text.as_str()).collect();
        assert_eq!(joined, text);
    }

    #[test]
    fn binary_and_unported_encodings_are_left_alone() {
        assert_eq!(is_binary(b"\x01\x02\x03"), Ok(true));
        assert_eq!(is_binary(b"caf\xe9\n"), Ok(false));
        assert_eq!(is_binary(b"\xff\xfeh\0"), Err(Unsure("encoding")));
        assert_eq!(Kind::of("A.CSV"), Some(Kind::Csv));
        assert_eq!(Kind::of(".md"), None);
    }
}
