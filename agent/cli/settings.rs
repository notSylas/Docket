//! The committed settings file as shell exports, for the launcher.

use serde_json::Value;

/// Keys the launcher sets itself.
const SKIPPED: [&str; 2] = ["data_dir", "embed_tokenizer"];

fn quoted(value: &str) -> String {
    format!("'{}'", value.replace('\'', "'\\''"))
}

/// The settings as environment variables.
fn variables(settings: &Value) -> Result<Vec<(String, String)>, String> {
    let mut out = Vec::new();
    for (key, value) in settings
        .as_object()
        .ok_or("the settings file is not an object")?
    {
        if value.is_null() || SKIPPED.contains(&key.as_str()) {
            continue;
        }
        // The name is evaluated by the shell unquoted, so only a plain identifier may pass.
        if !key.chars().all(|c| c.is_ascii_alphanumeric() || c == '_') {
            return Err(format!("not a setting name: {key:?}"));
        }
        let value = value
            .as_str()
            .map_or_else(|| value.to_string(), str::to_owned);
        out.push((format!("DOCKET_{}", key.to_ascii_uppercase()), value));
    }
    Ok(out)
}

fn lines(settings: &Value) -> Result<String, String> {
    Ok(variables(settings)?
        .into_iter()
        .map(|(name, value)| format!("export {name}={}\n", quoted(&value)))
        .collect())
}

fn read(file: &str) -> Result<Value, String> {
    let text = std::fs::read_to_string(file).map_err(|e| format!("{file}: {e}"))?;
    serde_json::from_str(&text).map_err(|e| format!("{file}: {e}"))
}

pub fn environment(file: &str) -> Result<Vec<(String, String)>, String> {
    variables(&read(file)?)
}

pub fn exports(file: &str) -> Result<String, String> {
    lines(&read(file)?)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn values_are_quoted_and_a_hostile_name_is_refused() {
        let out =
            lines(&json!({"a": true, "b": "it's $(x)", "c": [1, 2], "data_dir": "/x", "d": null}))
                .unwrap();
        assert_eq!(
            out,
            "export DOCKET_A='true'\nexport DOCKET_B='it'\\''s $(x)'\nexport DOCKET_C='[1,2]'\n"
        );
        assert!(lines(&json!({"a; rm": 1})).is_err());
    }
}
