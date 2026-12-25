//! The parts of Python's `csv` module the text importer relies on: the reader's state machine and `Sniffer`, ported
//! from `_csv.c` and `csv.py` (3.12). Anything the port cannot settle is an [`Unsure`].

use fancy_regex::Regex;

use super::Unsure;

const FIELD_LIMIT: usize = 131_072;
/// The characters `csv_rows` lets the sniffer choose from.
const DELIMITERS: &[char] = &[',', ';', '\t', '|'];
const PREFERRED: [char; 5] = [',', '\t', ';', ' ', ':'];
const SAMPLE: usize = 65_536;

#[derive(Debug, Clone, Copy)]
pub(crate) struct Dialect {
    pub delimiter: char,
    quote: char,
    doublequote: bool,
    skip_space: bool,
}

const EXCEL: Dialect = Dialect {
    delimiter: ',',
    quote: '"',
    doublequote: true,
    skip_space: false,
};

/// `_csv`'s "Could not determine delimiter" and reader errors, which Python code catches, as against a case this port
/// leaves to Python.
#[derive(Debug)]
pub(crate) enum CsvError {
    Error,
    Unsure(Unsure),
}

impl From<Unsure> for CsvError {
    fn from(unsure: Unsure) -> Self {
        Self::Unsure(unsure)
    }
}

#[derive(Clone, Copy, PartialEq)]
enum State {
    StartRecord,
    StartField,
    InField,
    InQuoted,
    QuoteInQuoted,
    EatCrnl,
}

/// How a `StringIO` splits its lines: `csv_rows` opens one with `newline=""`, `has_header` with the default, which
/// ends a line at `\n` only (so a bare `\r` inside a line is a reader error there).
#[derive(Debug, Clone, Copy, PartialEq)]
pub(crate) enum Newlines {
    Any,
    LineFeed,
}

fn lines(text: &str, newlines: Newlines) -> impl Iterator<Item = &str> {
    let mut rest = text;
    std::iter::from_fn(move || {
        if rest.is_empty() {
            return None;
        }
        let found = match newlines {
            Newlines::Any => rest.find(['\r', '\n']),
            Newlines::LineFeed => rest.find('\n'),
        };
        let end = match found {
            Some(at) if rest[at..].starts_with("\r\n") => at + 2,
            Some(at) => at + 1,
            None => rest.len(),
        };
        let (line, after) = rest.split_at(end);
        rest = after;
        Some(line)
    })
}

/// At most `limit` records.
pub(crate) fn read(
    text: &str,
    dialect: Dialect,
    strict: bool,
    limit: usize,
    newlines: Newlines,
) -> Result<Vec<Vec<String>>, CsvError> {
    let mut records = Vec::new();
    let mut record: Vec<String> = Vec::new();
    let mut field = String::new();
    let mut length = 0usize;
    let mut state = State::StartRecord;
    let mut lines = lines(text, newlines);
    while records.len() < limit {
        let Some(line) = lines.next() else {
            if !field.is_empty() || state == State::InQuoted {
                if strict {
                    return Err(CsvError::Error);
                }
                record.push(std::mem::take(&mut field));
                records.push(std::mem::take(&mut record));
            }
            break;
        };
        // `None` is the end of the line.
        for c in line.chars().map(Some).chain([None]) {
            let newline = matches!(c, None | Some('\n' | '\r'));
            let after = || match c {
                None => State::StartRecord,
                Some(_) => State::EatCrnl,
            };
            let mut add = None;
            let mut save = false;
            match state {
                State::StartRecord if c.is_none() => {}
                State::StartRecord if newline => state = State::EatCrnl,
                State::StartRecord | State::StartField => {
                    state = State::StartField;
                    if newline {
                        save = true;
                        state = after();
                    } else if c == Some(dialect.quote) {
                        state = State::InQuoted;
                    } else if c == Some(' ') && dialect.skip_space {
                    } else if c == Some(dialect.delimiter) {
                        save = true;
                    } else {
                        add = c;
                        state = State::InField;
                    }
                }
                State::InField => {
                    if newline {
                        save = true;
                        state = after();
                    } else if c == Some(dialect.delimiter) {
                        save = true;
                        state = State::StartField;
                    } else {
                        add = c;
                    }
                }
                State::InQuoted => {
                    if c == Some(dialect.quote) {
                        state = if dialect.doublequote {
                            State::QuoteInQuoted
                        } else {
                            State::InField
                        };
                    } else {
                        add = c;
                    }
                }
                State::QuoteInQuoted => {
                    if c == Some(dialect.quote) {
                        add = c;
                        state = State::InQuoted;
                    } else if c == Some(dialect.delimiter) {
                        save = true;
                        state = State::StartField;
                    } else if newline {
                        save = true;
                        state = after();
                    } else if strict {
                        return Err(CsvError::Error);
                    } else {
                        add = c;
                        state = State::InField;
                    }
                }
                State::EatCrnl => match c {
                    None => state = State::StartRecord,
                    Some('\n' | '\r') => {}
                    Some(_) => return Err(CsvError::Error),
                },
            }
            if let Some(c) = add {
                length += 1;
                if length > FIELD_LIMIT {
                    return Err(Unsure("csv_field_limit").into());
                }
                field.push(c);
            }
            if save {
                record.push(std::mem::take(&mut field));
                length = 0;
            }
        }
        if state == State::StartRecord {
            records.push(std::mem::take(&mut record));
        }
    }
    Ok(records)
}

fn regex(pattern: &str) -> Result<Regex, CsvError> {
    Regex::new(pattern).map_err(|_| Unsure("csv_pattern").into())
}

/// `max(counts, key=counts.get)`: the first key with the highest count.
fn tally(counts: &mut Vec<(String, usize)>, key: &str) {
    match counts.iter_mut().find(|(k, _)| k == key) {
        Some(entry) => entry.1 += 1,
        None => counts.push((key.to_string(), 1)),
    }
}

fn most(counts: &[(String, usize)]) -> Option<&(String, usize)> {
    counts
        .iter()
        .reduce(|best, next| if next.1 > best.1 { next } else { best })
}

/// `(quote, doublequote, delimiter, skipinitialspace)`; `None` for no quoted text.
type Quoted = Option<(char, bool, Option<char>, bool)>;

fn quote_and_delimiter(data: &str, allowed: Option<&[char]>) -> Result<Quoted, CsvError> {
    if !data.contains(['"', '\'']) {
        return Ok(None);
    }
    const D: &str = r#"(?P<delim>[^\p{L}\p{N}_\n"'])(?P<space> ?)"#;
    const Q: &str = r#"(?P<quote>["']).*?(?P=quote)"#;
    let patterns = [
        format!("(?sm){D}{Q}(?P=delim)"),
        format!("(?sm)(?:^|\\n){Q}{D}"),
        format!("(?sm){D}{Q}(?:$|\\n)"),
        format!("(?sm)(?:^|\\n){Q}(?:$|\\n)"),
    ];
    let (mut quotes, mut delims, mut spaces) = (Vec::new(), Vec::new(), 0usize);
    for pattern in &patterns {
        let compiled = regex(pattern)?;
        let mut found = false;
        for captures in compiled.captures_iter(data) {
            let captures = captures.map_err(|_| Unsure("csv_backtracking"))?;
            found = true;
            if let Some(quote) = captures.name("quote") {
                tally(&mut quotes, quote.as_str());
            }
            let Some(delim) = captures.name("delim") else {
                continue;
            };
            let delim = delim.as_str();
            if allowed.is_none_or(|a| delim.chars().all(|c| a.contains(&c))) {
                tally(&mut delims, delim);
            }
            if captures
                .name("space")
                .is_some_and(|s| !s.as_str().is_empty())
            {
                spaces += 1;
            }
        }
        if found {
            break;
        }
    }
    let Some(quote) = most(&quotes).and_then(|q| q.0.chars().next()) else {
        return Ok(None);
    };
    let (delimiter, skip) = match most(&delims) {
        Some((delim, count)) => (
            delim.chars().next().filter(|c| *c != '\n'),
            *count == spaces,
        ),
        None => (None, false),
    };
    let escape = |c: char| format!("\\x{{{:x}}}", u32::from(c));
    let q = escape(quote);
    let d = delimiter.map(escape).unwrap_or_default();
    let group = if d.is_empty() {
        "(?:)".to_string()
    } else {
        d.clone()
    };
    let doubled = regex(&format!(
        r"(?m)(({group})|^)[^\p{{L}}\p{{N}}_]*{q}[^{d}\n]*{q}[^{d}\n]*{q}[^\p{{L}}\p{{N}}_]*(({group})|$)"
    ))?;
    let doublequote = doubled
        .is_match(data)
        .map_err(|_| Unsure("csv_backtracking"))?;
    Ok(Some((quote, doublequote, delimiter, skip)))
}

/// `(delimiter, skipinitialspace)` from how evenly each ASCII character is spread over the lines.
fn guess_delimiter(data: &str, allowed: Option<&[char]>) -> Option<(char, bool)> {
    let data: Vec<&str> = data.split('\n').filter(|l| !l.is_empty()).collect();
    let chunk = data.len().min(10);
    // Per ASCII character: (frequency, lines with it), in the order first met.
    let mut frequencies: Vec<Vec<(usize, usize)>> = vec![Vec::new(); 127];
    let mut modes: Vec<Option<(usize, i64)>> = vec![None; 127];
    let mut delims: Vec<(char, (usize, i64))> = Vec::new();
    let (mut start, mut end, mut iteration) = (0, chunk, 0);
    let space_follows = |d: char| {
        let first = data.first().copied().unwrap_or("");
        first.matches(d).count() == first.matches(&format!("{d} ")).count()
    };
    while start < data.len() {
        iteration += 1;
        for line in &data[start..end.min(data.len())] {
            let mut counts = [0usize; 127];
            for byte in line.bytes().filter(|b| *b < 127) {
                counts[usize::from(byte)] += 1;
            }
            for (table, count) in frequencies.iter_mut().zip(counts) {
                match table.iter_mut().find(|(f, _)| *f == count) {
                    Some(entry) => entry.1 += 1,
                    None => table.push((count, 1)),
                }
            }
        }
        for (c, items) in frequencies.iter().enumerate() {
            if items.len() == 1 && items[0].0 == 0 {
                continue;
            }
            let Some(mut best) = items.first().copied() else {
                continue;
            };
            for item in items {
                if item.1 > best.1 {
                    best = *item;
                }
            }
            let others: usize = items.iter().map(|i| i.1).sum::<usize>() - best.1;
            modes[c] = Some((best.0, best.1 as i64 - others as i64));
        }
        let total = (chunk * iteration).min(data.len()) as f64;
        let mut consistency = 1.0f64;
        while delims.is_empty() && consistency >= 0.9 {
            for (c, mode) in modes.iter().enumerate() {
                let c = char::from(c as u8);
                let Some(mode) = *mode else { continue };
                if mode.0 > 0
                    && mode.1 > 0
                    && mode.1 as f64 / total >= consistency
                    && allowed.is_none_or(|a| a.contains(&c))
                {
                    delims.push((c, mode));
                }
            }
            consistency -= 0.01;
        }
        if let [(only, _)] = delims[..] {
            return Some((only, space_follows(only)));
        }
        start = end;
        end += chunk;
    }
    if delims.len() > 1 {
        if let Some(d) = PREFERRED
            .into_iter()
            .find(|d| delims.iter().any(|(c, _)| c == d))
        {
            return Some((d, space_follows(d)));
        }
    }
    let delim = delims.iter().max_by_key(|(c, mode)| (*mode, *c))?.0;
    Some((delim, space_follows(delim)))
}

fn sniff(data: &str, allowed: Option<&[char]>) -> Result<Dialect, CsvError> {
    let (mut quote, mut doublequote, mut delimiter, mut skip) = ('"', false, None, false);
    if let Some(found) = quote_and_delimiter(data, allowed)? {
        (quote, doublequote, delimiter, skip) = found;
    }
    if delimiter.is_none() {
        match guess_delimiter(data, allowed) {
            Some((d, s)) => (delimiter, skip) = (Some(d), s),
            None => return Err(CsvError::Error),
        }
    }
    let delimiter = delimiter.ok_or(CsvError::Error)?;
    if matches!(delimiter, '\r' | '\n') || delimiter == quote {
        return Err(Unsure("csv_dialect").into());
    }
    Ok(Dialect {
        delimiter,
        quote,
        doublequote,
        skip_space: skip,
    })
}

fn sample(text: &str) -> &str {
    text.char_indices()
        .nth(SAMPLE)
        .map_or(text, |(at, _)| &text[..at])
}

/// Every record and the dialect they were read with (`csv_rows`).
pub(crate) fn rows(text: &str) -> Result<(Vec<Vec<String>>, Dialect), Unsure> {
    let unsure = |error| match error {
        CsvError::Unsure(unsure) => unsure,
        CsvError::Error => Unsure("csv_malformed"),
    };
    let dialect = match sniff(sample(text), Some(DELIMITERS)) {
        Ok(dialect) => dialect,
        Err(CsvError::Error) => EXCEL,
        Err(other) => return Err(unsure(other)),
    };
    let records = read(text, dialect, true, usize::MAX, Newlines::Any).map_err(unsure)?;
    Ok((records, dialect))
}

/// Whether `complex(value)` would succeed.
struct Complex(Regex);

impl Complex {
    fn new() -> Result<Self, CsvError> {
        const S: &str = r"[\s\x1c-\x1f]*";
        const DIGITS: &str = r"[0-9](?:_?[0-9])*";
        let number = format!(
            r"(?:(?:{DIGITS}(?:\.(?:{DIGITS})?)?|\.{DIGITS})(?:e[+-]?{DIGITS})?|inf(?:inity)?|nan)"
        );
        let body = format!(r"(?:[+-]?{number}j?|[+-]?{number}[+-](?:{number})?j|[+-]?j)");
        regex(&format!(r"(?i)\A{S}(?:\({S}{body}{S}\)|{body}){S}\z")).map(Self)
    }

    fn accepts(&self, value: &str) -> Result<bool, CsvError> {
        self.0
            .is_match(value)
            .map_err(|_| Unsure("csv_backtracking").into())
    }
}

/// `Sniffer().has_header`.
fn sniffed_header(sample: &str) -> Result<bool, CsvError> {
    let dialect = sniff(sample, None)?;
    // The header and at most 22 more, as the Python loop reads.
    let records = read(sample, dialect, false, 23, Newlines::LineFeed)?;
    let Some((header, rest)) = records.split_first() else {
        return Err(CsvError::Error);
    };
    let complex = Complex::new()?;
    #[derive(Clone, Copy, PartialEq)]
    enum Kind {
        Unknown,
        Number,
        Length(usize),
        Dropped,
    }
    let mut kinds = vec![Kind::Unknown; header.len()];
    for row in rest.iter().take(21) {
        if row.len() != header.len() {
            continue;
        }
        for (kind, value) in kinds.iter_mut().zip(row) {
            if *kind == Kind::Dropped {
                continue;
            }
            let found = if complex.accepts(value)? {
                Kind::Number
            } else {
                Kind::Length(value.chars().count())
            };
            if found != *kind {
                *kind = if *kind == Kind::Unknown {
                    found
                } else {
                    Kind::Dropped
                };
            }
        }
    }
    let mut vote = 0i64;
    for (kind, name) in kinds.iter().zip(header) {
        let looks_like_one = match kind {
            Kind::Dropped => continue,
            Kind::Length(n) => name.chars().count() != *n,
            Kind::Number => !complex.accepts(name)?,
            // `None(header)` raises `TypeError`.
            Kind::Unknown => true,
        };
        vote += if looks_like_one { 1 } else { -1 };
    }
    Ok(vote > 0)
}

/// Whether the first record names the columns (`_csv_blocks`).
pub(crate) fn has_header(text: &str, records: &[Vec<String>]) -> Result<bool, Unsure> {
    let found = match sniffed_header(sample(text)) {
        Ok(found) => found,
        Err(CsvError::Error) => false,
        Err(CsvError::Unsure(unsure)) => return Err(unsure),
    };
    if found || records.len() <= 1 {
        return Ok(found);
    }
    let figures = Regex::new(r"\A[+\-\d., ]+\z").map_err(|_| Unsure("csv_pattern"))?;
    for value in records.first().into_iter().flatten() {
        if value.chars().all(crate::pyfmt::is_space)
            || figures
                .is_match(value)
                .map_err(|_| Unsure("csv_backtracking"))?
        {
            return Ok(false);
        }
    }
    Ok(true)
}
