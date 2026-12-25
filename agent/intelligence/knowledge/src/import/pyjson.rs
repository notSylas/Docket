//! `json.dumps` for the stored JSON texts, keys sorted: `(", ", ": ")`, compact or indented, ASCII or not.

use serde_json::Value;

#[derive(Clone, Copy)]
pub(crate) enum Layout {
    /// The default separators.
    Spaced,
    /// `separators=(",", ":")`.
    Compact,
    /// `indent=2`.
    Indented,
}

pub(crate) fn dumps(value: &Value, layout: Layout, ascii: bool) -> String {
    let mut out = String::new();
    write(&mut out, value, layout, ascii, 0);
    out
}

fn string(out: &mut String, text: &str, ascii: bool) {
    let quoted = Value::String(text.to_string()).to_string();
    if !ascii {
        out.push_str(&quoted);
        return;
    }
    for c in quoted.chars() {
        if c <= '~' {
            out.push(c);
        } else {
            for unit in c.encode_utf16(&mut [0; 2]) {
                out.push_str(&format!("\\u{unit:04x}"));
            }
        }
    }
}

fn gap(out: &mut String, layout: Layout, depth: usize, first: bool) {
    if !first {
        out.push(',');
    }
    match layout {
        Layout::Spaced if !first => out.push(' '),
        Layout::Indented => {
            out.push('\n');
            out.push_str(&"  ".repeat(depth));
        }
        _ => {}
    }
}

fn write(out: &mut String, value: &Value, layout: Layout, ascii: bool, depth: usize) {
    match value {
        Value::Object(map) => {
            let mut entries: Vec<(&String, &Value)> = map.iter().collect();
            entries.sort_by(|a, b| a.0.cmp(b.0));
            out.push('{');
            for (i, (key, item)) in entries.iter().enumerate() {
                gap(out, layout, depth + 1, i == 0);
                string(out, key, ascii);
                out.push(':');
                if !matches!(layout, Layout::Compact) {
                    out.push(' ');
                }
                write(out, item, layout, ascii, depth + 1);
            }
            if matches!(layout, Layout::Indented) && !entries.is_empty() {
                out.push('\n');
                out.push_str(&"  ".repeat(depth));
            }
            out.push('}');
        }
        Value::Array(items) => {
            out.push('[');
            for (i, item) in items.iter().enumerate() {
                gap(out, layout, depth + 1, i == 0);
                write(out, item, layout, ascii, depth + 1);
            }
            if matches!(layout, Layout::Indented) && !items.is_empty() {
                out.push('\n');
                out.push_str(&"  ".repeat(depth));
            }
            out.push(']');
        }
        Value::String(text) => string(out, text, ascii),
        other => out.push_str(&other.to_string()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn matches_python() {
        let value = serde_json::json!({"b": [1, "é"], "a": {}, "c": 1.0});
        assert_eq!(
            dumps(&value, Layout::Spaced, true),
            r#"{"a": {}, "b": [1, "\u00e9"], "c": 1.0}"#
        );
        assert_eq!(
            dumps(&value, Layout::Compact, false),
            r#"{"a":{},"b":[1,"é"],"c":1.0}"#
        );
        assert_eq!(
            dumps(&value, Layout::Indented, true),
            "{\n  \"a\": {},\n  \"b\": [\n    1,\n    \"\\u00e9\"\n  ],\n  \"c\": 1.0\n}"
        );
    }
}
