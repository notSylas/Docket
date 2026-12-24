//! Stored failure sentences turned into what may be shown: a plain sentence for a document (`failure.py`, `importer.py`)
//! and a closed code for a source's counts (`skips.py`, `status.py`).

use std::sync::LazyLock;

use fancy_regex::Regex;

use crate::pyfmt::{chars, is_space};

const FALLBACK: &str = "Could not be read";
const MAX_REASON: usize = 140;

fn pattern(source: &str) -> Regex {
    Regex::new(source).expect("pattern")
}

static PARSE_PREFIX: LazyLock<Regex> =
    LazyLock::new(|| pattern(r"(?s)^\s*failed to parse .+? for source \S+?:\s*"));
static SPACES: LazyLock<Regex> = LazyLock::new(|| pattern(r"\s+"));
static PASSWORD: LazyLock<Regex> =
    LazyLock::new(|| pattern(r"(?i)password|encrypt|decrypt|protected"));
static CORRUPT: LazyLock<Regex> = LazyLock::new(|| {
    pattern(concat!(
        r"(?i)corrupt|damaged|bad ?zip|not a zip|not a valid|invalid|malformed|truncated|",
        r"unexpected end|end of file|\beof\b|cannot (?:be )?(?:read|opened|open|parsed)|",
        r"could not (?:be )?(?:read|opened|parse)|unreadable|failed to (?:read|open)|xref|",
        r"badly formed|no /root"
    ))
});
static EMPTY: LazyLock<Regex> =
    LazyLock::new(|| pattern(r"(?i)\bempty\b|no (?:text|content|pages)|zero[- ]byte|0 bytes"));
static ABSOLUTE_PATH: LazyLock<Regex> =
    LazyLock::new(|| pattern(r#"(?:[A-Za-z]:)?(?:[\\/][^\s\\/:'"]+)+[\\/]([^\s\\/:'"]+)"#));
static INTERNAL_ID: LazyLock<Regex> = LazyLock::new(|| {
    pattern(r"(?i)\b(?:ev|eu|ch|chunk|rcp|src|auth|ws|doc|job|rec)_[A-Za-z0-9_]+")
});
static DOUBLE_SPACE: LazyLock<Regex> = LazyLock::new(|| pattern(r"\s{2,}"));

fn found(regex: &Regex, text: &str) -> bool {
    regex.is_match(text).unwrap_or(false)
}

/// One short line of the stored error.
fn condense(error: &str) -> String {
    let text = PARSE_PREFIX.replace(error, "");
    let first = text
        .split([
            '\n', '\r', '\u{b}', '\u{c}', '\u{1c}', '\u{1d}', '\u{1e}', '\u{85}', '\u{2028}',
            '\u{2029}',
        ])
        .map(|l| l.trim_matches(is_space))
        .find(|l| !l.is_empty())
        .unwrap_or("");
    let first = SPACES.replace_all(first, " ").into_owned();
    if first.is_empty() {
        return "unknown error".into();
    }
    if first.chars().count() > MAX_REASON {
        return format!(
            "{}…",
            chars(&first, MAX_REASON - 1).trim_end_matches(is_space)
        );
    }
    first
}

fn old_format(suffix: &str) -> Option<(&'static str, &'static str)> {
    match suffix {
        ".doc" => Some(("Word", ".docx")),
        ".xls" => Some(("Excel", ".xlsx")),
        ".xlsm" => Some(("Excel (macro-enabled)", ".xlsx")),
        ".ppt" => Some(("PowerPoint", ".pptx")),
        _ => None,
    }
}

fn plain(reason: &str, name: &str) -> String {
    let suffix = name
        .rfind('.')
        .map_or_else(String::new, |d| name[d..].to_lowercase());
    let text = reason.trim_matches(is_space);
    let low = text.to_lowercase();
    if let Some((family, modern)) = old_format(&suffix) {
        if text.is_empty() || low.contains("unsupported") || low.contains("format") {
            return format!(
                "An old {family} format ({suffix}) that Docket cannot read. Save a copy as {modern} and it will be \
                 picked up."
            );
        }
    }
    let said = if text.is_empty() {
        "Docket could not read this file. Retry it, or ignore it if you do not need it."
    } else if found(&PASSWORD, &low) {
        "Password-protected. Remove the password and save a copy, or ignore this file."
    } else if low.contains("unsupported file format") || low.contains("legacy") {
        "A file format Docket cannot read yet. Save a copy as .docx, .xlsx or .pptx."
    } else if found(&EMPTY, &low) {
        "The file is empty, so there is nothing to read."
    } else if found(&CORRUPT, &low) {
        "The file looks damaged or unreadable. Open it, save a fresh copy, then retry."
    } else {
        text
    };
    said.to_string()
}

/// The sentence a failed document shows: no traceback, no path, no internal id.
pub(crate) fn document_error(reason: &str, name: &str) -> String {
    if reason.contains("Traceback (most recent call last)") || reason.contains("File \"") {
        return FALLBACK.into();
    }
    let said = plain(&condense(reason), name);
    let said = ABSOLUTE_PATH.replace_all(&said, "$1");
    let said = INTERNAL_ID
        .replace_all(said.trim_matches(is_space), "")
        .into_owned();
    let said = DOUBLE_SPACE.replace_all(&said, " ");
    let said = said.trim_matches([' ', ':', ';', ',', '-']);
    if said.is_empty() {
        FALLBACK.into()
    } else {
        chars(said, 300)
    }
}

const SKIP_SENTENCES: [(&str, &str); 10] = [
    ("Unsupported file type", "unsupported_type"),
    ("Other file types Docket does not read", "unsupported_other"),
    (
        "LibreOffice is not available to convert this old Office format",
        "converter_missing",
    ),
    (
        "Conversion of this old Office format failed",
        "conversion_failed",
    ),
    (
        "Conversion of this old Office format timed out",
        "conversion_timeout",
    ),
    ("File too large", "too_large"),
    ("Password-protected", "password_protected"),
    ("Contents do not match the file extension", "invalid_file"),
    (
        "In an ignored folder or matched by an ignore rule",
        "ignored",
    ),
    ("Could not be read", "read_failed"),
];

fn code_for_sentence(text: &str) -> Option<&'static str> {
    SKIP_SENTENCES
        .iter()
        .find(|(s, _)| *s == text)
        .map(|(_, code)| *code)
}

pub(crate) fn skip_code(text: &str) -> &'static str {
    code_for_sentence(text).unwrap_or("unknown_reason")
}

fn classify_text(text: &str) -> &'static str {
    if let Some(code) = code_for_sentence(text) {
        return code;
    }
    let low = text.to_lowercase();
    if low.contains("libreoffice") {
        if low.contains("timed out") {
            "conversion_timeout"
        } else {
            "conversion_failed"
        }
    } else if low.contains("too large") {
        "too_large"
    } else if found(&PASSWORD, &low) {
        "password_protected"
    } else if low.contains("unsupported file format") || low.contains("docket cannot read") {
        "unsupported_type"
    } else {
        "read_failed"
    }
}

pub(crate) fn failure_code(text: &str) -> &'static str {
    let low = text.to_lowercase();
    let has = |words: &[&str]| words.iter().any(|w| low.contains(w));
    let base = classify_text(text);
    if base != "read_failed" && base != "ignored" && base != "unsupported_other" {
        return base;
    }
    if has(&["timed out", "timeout"]) {
        "timeout"
    } else if has(&["memory"]) {
        "out_of_memory"
    } else if has(&["permission", "access is denied"]) {
        "permission_denied"
    } else if has(&["no such file", "not found", "missing"]) {
        "file_missing"
    } else if has(&["empty", "zero-byte", "0 bytes"]) {
        "empty_file"
    } else if has(&[
        "corrupt",
        "damaged",
        "malformed",
        "truncated",
        "unreadable",
        "not a valid",
        "invalid",
    ]) {
        "corrupt_file"
    } else if base == "read_failed" && !low.is_empty() {
        "read_failed"
    } else {
        "other"
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_shown_error_has_no_path_traceback_or_internal_id() {
        assert_eq!(
            document_error("Traceback (most recent call last):\n...", "a.txt"),
            FALLBACK
        );
        assert_eq!(
            document_error("no space at /home/someone/x/y.txt for ev_123abc", "y.txt"),
            "no space at y.txt for"
        );
        assert_eq!(failure_code("Password-protected"), "password_protected");
        assert_eq!(failure_code("worker ran out of memory"), "out_of_memory");
    }
}
