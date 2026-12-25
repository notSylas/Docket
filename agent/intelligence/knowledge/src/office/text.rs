//! The Python behaviours chunk text depends on (number and JSON writing, token-bounded splitting) and the unit writer.

use std::sync::LazyLock;

use fancy_regex::Regex;
use serde_json::{Map, Value};
use sha2::{Digest, Sha256};

use super::{refuse, Chunk, Counter, Options, Refusal, Unit};
use crate::pyfmt::is_space;

const MAX_OUTPUT: usize = 24 << 20;
const MAX_UNITS: usize = 100_000;

pub(super) fn sha256_hex(text: &str) -> String {
    Sha256::digest(text.as_bytes())
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}

pub(super) fn regex(pattern: &str) -> Regex {
    Regex::new(pattern).expect("a fixed pattern")
}

pub(super) fn matches(re: &Regex, text: &str) -> Result<bool, Refusal> {
    re.is_match(text)
        .map_err(|_| refuse("text too complex to match"))
}

/// `str.strip()`.
pub(super) fn strip(text: &str) -> &str {
    text.trim_matches(is_space)
}

/// Digits and decimal exponent of a finite, non-zero magnitude in shortest round-trip form.
fn shortest(value: f64) -> (String, i32) {
    let text = format!("{:e}", value.abs());
    let (mantissa, exponent) = text.split_once('e').expect("exponent form");
    (
        mantissa.replace('.', ""),
        exponent.parse().expect("an exponent"),
    )
}

/// `repr(float)`.
pub(super) fn float_repr(value: f64) -> String {
    let sign = if value.is_sign_negative() { "-" } else { "" };
    if value == 0.0 {
        return format!("{sign}0.0");
    }
    let (digits, exp) = shortest(value);
    let n = digits.len() as i32;
    let body = if !(-4..16).contains(&exp) {
        let rest = if n > 1 {
            format!(".{}", &digits[1..])
        } else {
            String::new()
        };
        let es = if exp < 0 { '-' } else { '+' };
        format!("{}{rest}e{es}{:02}", &digits[..1], exp.abs())
    } else if exp < 0 {
        format!("0.{}{digits}", "0".repeat((-exp - 1) as usize))
    } else if exp + 1 >= n {
        format!("{digits}{}.0", "0".repeat((exp + 1 - n) as usize))
    } else {
        format!(
            "{}.{}",
            &digits[..=exp as usize],
            &digits[exp as usize + 1..]
        )
    };
    format!("{sign}{body}")
}

/// `f"{value:g}"`.
pub(super) fn float_g(value: f64) -> String {
    let sign = if value.is_sign_negative() { "-" } else { "" };
    if value == 0.0 {
        return format!("{sign}0");
    }
    let text = format!("{:.5e}", value.abs());
    let (mantissa, exponent) = text.split_once('e').expect("exponent form");
    let exp: i32 = exponent.parse().expect("an exponent");
    let trim = |s: String| {
        if s.contains('.') {
            s.trim_end_matches('0').trim_end_matches('.').to_string()
        } else {
            s
        }
    };
    let body = if !(-4..6).contains(&exp) {
        let es = if exp < 0 { '-' } else { '+' };
        format!("{}e{es}{:02}", trim(mantissa.to_string()), exp.abs())
    } else {
        trim(format!("{:.*}", (5 - exp) as usize, value.abs()))
    };
    format!("{sign}{body}")
}

fn json_string(text: &str, out: &mut String) {
    out.push('"');
    for c in text.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{8}' => out.push_str("\\b"),
            '\u{c}' => out.push_str("\\f"),
            ' '..='~' => out.push(c),
            _ => {
                let mut units = [0u16; 2];
                for unit in c.encode_utf16(&mut units) {
                    out.push_str(&format!("\\u{unit:04x}"));
                }
            }
        }
    }
    out.push('"');
}

/// `json.dumps(value, sort_keys=True)` for the values a locator or recipe holds (no floats).
pub(super) fn json_dumps(value: &Value) -> String {
    fn write(value: &Value, out: &mut String) {
        match value {
            Value::String(s) => json_string(s, out),
            Value::Array(items) => {
                out.push('[');
                for (i, item) in items.iter().enumerate() {
                    if i > 0 {
                        out.push_str(", ");
                    }
                    write(item, out);
                }
                out.push(']');
            }
            Value::Object(map) => {
                let mut keys: Vec<&String> = map.keys().collect();
                keys.sort();
                out.push('{');
                for (i, key) in keys.iter().enumerate() {
                    if i > 0 {
                        out.push_str(", ");
                    }
                    json_string(key, out);
                    out.push_str(": ");
                    write(&map[*key], out);
                }
                out.push('}');
            }
            other => out.push_str(&other.to_string()),
        }
    }
    let mut out = String::new();
    write(value, &mut out);
    out
}

impl Options<'_> {
    fn count(&self, text: &str) -> usize {
        match &self.counter {
            // A byte-level tokenizer never makes more tokens than bytes; twice that for text its normalizer may expand.
            Counter::Bounded => bound(text),
            Counter::Heuristic => heuristic(text),
            Counter::Exact(tokenizer) => tokenizer.count(text).unwrap_or(usize::MAX),
        }
    }

    /// Whether `text` is within the cap: certainly, or as the counter measures it.
    pub(super) fn fits(&self, text: &str) -> bool {
        // The bound settles most units without encoding them.
        let certain = matches!(self.counter, Counter::Exact(_)) && bound(text) <= self.max_tokens;
        certain || self.count(text) <= self.max_tokens
    }
}

/// `HeuristicTokenCounter`: ASCII letters and white space at three characters a token, everything else (digits,
/// symbols, other scripts) by its UTF-8 bytes at two a token.
pub(crate) fn heuristic(text: &str) -> usize {
    let plain = text
        .bytes()
        .filter(|b| b.is_ascii_alphabetic() || matches!(b, b' ' | b'\t' | b'\r' | b'\n'))
        .count();
    (2 * plain + 3 * (text.len() - plain)).div_ceil(6)
}

fn bound(text: &str) -> usize {
    text.chars()
        .map(|c| if c.is_ascii() { 1 } else { 2 * c.len_utf8() })
        .sum()
}

fn joined(prefix: &str, body: &str) -> String {
    if prefix.is_empty() {
        body.to_string()
    } else {
        format!("{prefix}\n{body}")
    }
}

/// `tokens.pack_parts`. `work` bounds the characters counted, since each step counts the whole group again.
pub(super) fn pack_parts(
    parts: &[&str],
    sep: &str,
    options: &Options,
    prefix: &str,
    work: &mut usize,
) -> Result<Vec<Vec<String>>, Refusal> {
    let mut groups: Vec<Vec<String>> = Vec::new();
    let mut current: Vec<String> = Vec::new();
    for part in parts {
        current.push(part.to_string());
        if current.len() > 1 {
            let candidate = joined(prefix, &current.join(sep));
            *work = work
                .checked_sub(candidate.len())
                .ok_or_else(|| refuse("a unit too long to split here"))?;
            if !options.fits(&candidate) {
                let last = current.pop().expect("just pushed");
                groups.push(std::mem::replace(&mut current, vec![last]));
            }
        }
    }
    if !current.is_empty() {
        groups.push(current);
    }
    Ok(groups)
}

fn halve(text: &str, options: &Options, prefix: &str, out: &mut Vec<String>) {
    let length = text.chars().count();
    if length < 2 || options.fits(&joined(prefix, text)) {
        out.push(text.to_string());
        return;
    }
    let mid = text
        .char_indices()
        .nth(length / 2)
        .map_or(text.len(), |c| c.0);
    halve(&text[..mid], options, prefix, out);
    halve(&text[mid..], options, prefix, out);
}

fn split_level(
    text: &str,
    level: usize,
    options: &Options,
    prefix: &str,
    work: &mut usize,
    out: &mut Vec<String>,
) -> Result<(), Refusal> {
    static SENTENCE: LazyLock<Regex> = LazyLock::new(|| regex(r"(?<=[.!?])[\s\x1c-\x1f]+"));
    let (sep, parts): (&str, Vec<&str>) = match level {
        0 => ("\n", text.split('\n').collect()),
        1 => {
            let mut parts = Vec::new();
            let mut from = 0;
            for found in SENTENCE.find_iter(text) {
                let found = found.map_err(|_| refuse("text too complex to split"))?;
                parts.push(&text[from..found.start()]);
                from = found.end();
            }
            parts.push(&text[from..]);
            (" ", parts)
        }
        2 => (" ", text.split(is_space).collect()),
        _ => {
            halve(text, options, prefix, out);
            return Ok(());
        }
    };
    let parts: Vec<&str> = parts.into_iter().filter(|p| !strip(p).is_empty()).collect();
    for group in pack_parts(&parts, sep, options, prefix, work)? {
        let body = group.join(sep);
        if group.len() == 1 && !options.fits(&joined(prefix, &body)) {
            split_level(&body, level + 1, options, prefix, work, out)?;
        } else {
            out.push(body);
        }
    }
    Ok(())
}

pub(super) const SPLIT_WORK: usize = 8 << 20;

/// `tokens.split_to_fit`.
pub(super) fn split_to_fit(
    text: &str,
    options: &Options,
    prefix: &str,
) -> Result<Vec<String>, Refusal> {
    if options.fits(&joined(prefix, text)) {
        return Ok(vec![text.to_string()]);
    }
    // A label line that alone takes over half the cap still leaves half the cap for each body.
    let cap = options.max_tokens;
    let taken = if prefix.is_empty() {
        0
    } else {
        options.count(prefix)
    };
    let widened;
    let options = if taken > cap / 2 {
        widened = Options {
            max_tokens: taken + (cap / 2).max(1),
            ..*options
        };
        &widened
    } else {
        options
    };
    let mut out = Vec::new();
    let mut work = SPLIT_WORK;
    split_level(text, 0, options, prefix, &mut work, &mut out)?;
    Ok(out)
}

/// The units and chunks of one file, one chunk per unit.
#[derive(Default)]
pub(super) struct Writer {
    pub units: Vec<Unit>,
    pub chunks: Vec<Chunk>,
    bytes: usize,
}

impl Writer {
    pub fn emit(
        &mut self,
        heading: &str,
        kind: &'static str,
        locator: &Map<String, Value>,
        parts: Vec<String>,
    ) -> Result<(), Refusal> {
        let total = parts.len();
        for (index, text) in parts.into_iter().enumerate() {
            let mut locator = locator.clone();
            if total > 1 {
                locator.insert("part".into(), (index + 1).into());
                locator.insert("of".into(), total.into());
            }
            let locator_json = json_dumps(&Value::Object(locator));
            self.bytes += 2 * text.len() + locator_json.len() + 2 * heading.len();
            if self.bytes > 2 * MAX_OUTPUT || self.units.len() >= MAX_UNITS {
                return Err(refuse("more text or units than the limit"));
            }
            let index = self.units.len();
            let content_hash = sha256_hex(&text);
            self.units.push(Unit {
                unit_index: index,
                heading: heading.to_string(),
                text: text.clone(),
                content_hash: content_hash.clone(),
                unit_kind: kind,
                locator_json,
            });
            self.chunks.push(Chunk {
                evidence_unit_index: index,
                ordinal: index,
                heading: heading.to_string(),
                text,
                content_hash,
                provenance: "extracted",
            });
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn numbers_read_as_python_writes_them() {
        for (value, repr, g) in [
            (0.1, "0.1", "0.1"),
            (100.0, "100.0", "100"),
            (-2.5e-7, "-2.5e-07", "-2.5e-07"),
            (1e16, "1e+16", "1e+16"),
            (1234567.0, "1234567.0", "1.23457e+06"),
            (0.00012345, "0.00012345", "0.00012345"),
            (-0.0, "-0.0", "-0"),
        ] {
            assert_eq!(float_repr(value), repr);
            assert_eq!(float_g(value), g);
        }
    }

    #[test]
    fn json_is_ascii_sorted_and_spaced() {
        let value = serde_json::json!({"b": [1, true], "a": "é\u{1f600}\u{7f}\n"});
        assert_eq!(
            json_dumps(&value),
            r#"{"a": "\u00e9\ud83d\ude00\u007f\n", "b": [1, true]}"#
        );
    }
}
