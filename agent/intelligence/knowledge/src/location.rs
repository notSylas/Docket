//! The one-line position of a passage, from the unit's stored locator: `format_location` in
//! `knowledge/retrieval/resolver.py`.

use std::sync::LazyLock;

use fancy_regex::Regex;
use serde_json::{Map, Value};

static TABLE_CAPTION: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?i)^\s*(?:Table|Schedule|Exhibit)\s+[A-Za-z0-9]+(?:[-.][A-Za-z0-9]+)*(?![\w-])")
        .expect("pattern")
});

fn printed(value: &Value) -> String {
    match value {
        Value::String(s) => s.clone(),
        Value::Null => "None".into(),
        Value::Bool(true) => "True".into(),
        Value::Bool(false) => "False".into(),
        other => other.to_string(),
    }
}

/// One line, with no characters that could form a citation tag.
fn clean(text: &str) -> String {
    text.replace('[', "(")
        .replace(']', ")")
        .replace('#', "")
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
}

fn field(locator: &Map<String, Value>, key: &str) -> String {
    clean(&locator.get(key).map_or_else(|| "?".to_string(), printed))
}

fn truthy(value: Option<&Value>) -> bool {
    match value {
        None | Some(Value::Null) | Some(Value::Bool(false)) => false,
        Some(Value::String(s)) => !s.is_empty(),
        Some(Value::Number(n)) => n.as_f64() != Some(0.0),
        Some(Value::Array(a)) => !a.is_empty(),
        Some(Value::Object(o)) => !o.is_empty(),
        Some(Value::Bool(true)) => true,
    }
}

fn strings<'a>(locator: &'a Map<String, Value>, key: &str) -> impl Iterator<Item = &'a str> {
    locator
        .get(key)
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
}

/// Said with a citation into a file whose text encoding had to be guessed.
fn uncertain(locator: &Map<String, Value>) -> &'static str {
    if truthy(locator.get("lossy")) {
        " (text encoding uncertain: characters may be wrong)"
    } else {
        ""
    }
}

pub(crate) struct Position<'a> {
    pub file_name: &'a str,
    pub heading: Option<&'a str>,
    pub unit_kind: &'a str,
    pub locator_json: Option<&'a str>,
    pub page_start: Option<i64>,
    pub page_end: Option<i64>,
    pub ordinal: i64,
}

pub(crate) fn describe(position: &Position) -> Option<String> {
    let parsed: Value = position
        .locator_json
        .and_then(|t| serde_json::from_str(t).ok())
        .unwrap_or(Value::Null);
    let empty = Map::new();
    let locator = parsed.as_object().unwrap_or(&empty);
    let file = clean(position.file_name);
    let has = |key: &str| locator.contains_key(key);
    let part = if has("part") && has("of") {
        format!(
            ", part {} of {}",
            printed(&locator["part"]),
            printed(&locator["of"])
        )
    } else {
        String::new()
    };

    if position.unit_kind == "mail_message" {
        let mut text = format!(
            "Location: {file} > Message {}",
            field(locator, "message_index")
        );
        text += &format!(", byte {}", field(locator, "byte_offset"));
        if truthy(locator.get("message_id")) {
            text += &format!(", Message-ID {}", field(locator, "message_id"));
        }
        let chunk = locator
            .get("chunks")
            .and_then(Value::as_array)
            .into_iter()
            .flatten()
            .find(|c| c["ordinal"].as_i64() == Some(position.ordinal));
        let parts = chunk
            .and_then(|c| c["body_parts"].as_array())
            .filter(|p| !p.is_empty());
        match parts {
            None => text += ", headers",
            Some(parts) => {
                for body in parts {
                    let get = |key: &str| clean(&printed(&body[key]));
                    text += &format!(
                        ", MIME part {}, body lines {}-{}",
                        get("mime_part"),
                        get("line_start"),
                        get("line_end")
                    );
                }
            }
        }
        if truthy(locator.get("partial_notice")) {
            text += " (partial mailbox)";
        }
        return Some(text);
    }
    if has("sheet") {
        let mut text = format!("Location: {file} > {}", field(locator, "sheet"));
        if truthy(locator.get("range")) {
            text += &format!(", range {}", field(locator, "range"));
        }
        return Some(text + &part);
    }
    if has("record") {
        // absent on a whole-row passage
        let column = locator.get("column_name").or_else(|| locator.get("column"));
        let column =
            column.map_or_else(String::new, |c| format!(", column {}", clean(&printed(c))));
        return Some(format!(
            "Location: {file} > Record {}{column}{}{part}",
            field(locator, "record"),
            uncertain(locator)
        ));
    }
    if has("line_start") || has("block") {
        let mut text = format!("Location: {file}");
        for heading in strings(locator, "heading_path") {
            text += &format!(" > {}", clean(heading));
        }
        if has("block") {
            text += &format!(", visible block {}", field(locator, "block"));
        } else {
            text += &format!(
                ", lines {}-{}",
                field(locator, "line_start"),
                field(locator, "line_end")
            );
        }
        text += uncertain(locator);
        return Some(text + &part);
    }
    if has("slide") {
        let mut text = format!("Location: {file} > Slide {}", field(locator, "slide"));
        let name = truthy(locator.get("shape_name")).then(|| field(locator, "shape_name"));
        match (position.unit_kind, name) {
            ("notes", _) => text += ", speaker notes",
            ("table_row", name) => {
                text += &name.map_or_else(|| ", table".to_string(), |n| format!(", table \"{n}\""));
                if has("row") {
                    text += &format!(", row {}", field(locator, "row"));
                }
            }
            ("chart_data", name) => {
                text += &name.map_or_else(|| ", chart".to_string(), |n| format!(", chart \"{n}\""));
            }
            (_, Some(name)) => text += &format!(", shape \"{name}\""),
            _ => {}
        }
        return Some(text + &part);
    }

    let pages = match (position.page_start, position.page_end) {
        (None, _) => String::new(),
        (Some(start), end) if end.is_none_or(|e| e == start) => format!("page {start}"),
        (Some(start), Some(end)) => format!("pages {start}-{end}"),
        (Some(start), None) => format!("page {start}"),
    };
    let mut segments: Vec<String> = strings(locator, "heading_path").map(clean).collect();
    if segments.is_empty() {
        if let Some(heading) = position.heading.filter(|h| !h.is_empty()) {
            segments.push(clean(heading));
        }
    }
    segments.retain(|s| !s.is_empty());
    if segments.is_empty() {
        return (!pages.is_empty()).then(|| format!("Location: {pages}"));
    }
    let mut text = format!("Section: {}", segments.join(" > "));
    if let Some(caption) =
        strings(locator, "context").find(|line| TABLE_CAPTION.is_match(line).unwrap_or(false))
    {
        text += &format!("; Table: {}", clean(caption.trim()));
    }
    Some(if pages.is_empty() {
        text
    } else {
        format!("{text} ({pages})")
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_guessed_encoding_is_said_with_the_location() {
        for locator in [
            r#"{"line_start": 1, "line_end": 2, "lossy": true}"#,
            r#"{"record": 3, "column_name": "Name", "lossy": true}"#,
        ] {
            let told = describe(&Position {
                file_name: "a.txt",
                heading: None,
                unit_kind: "text",
                locator_json: Some(locator),
                page_start: None,
                page_end: None,
                ordinal: 0,
            })
            .unwrap();
            assert!(told.contains("encoding uncertain"), "{told}");
        }
    }
}
