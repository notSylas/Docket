//! The model and reasoning level for the direct Ollama answerer: the same settings the service reads (the environment, else
//! `<config>/docket/provider.env`, or `DOCKET_CONFIG_FILE`). The file is parsed, never executed.
use serde_json::{json, Value};
use std::path::PathBuf;

/// Used when nothing chooses a model (the one definition of it in this program).
const DEFAULT_MODEL: &str = "qwen3.5:9b-q4_K_M";

fn file(env: &dyn Fn(&str) -> Option<String>) -> Option<PathBuf> {
    if let Some(named) = env("DOCKET_CONFIG_FILE") {
        return Some(named.into());
    }
    if env("DOCKET_ISOLATED").as_deref() == Some("1") {
        return None;
    }
    let base = env("XDG_CONFIG_HOME").map(PathBuf::from).or_else(|| env("HOME").map(|h| PathBuf::from(h).join(".config")))?;
    Some(base.join("docket/provider.env"))
}

/// A variable that is set and not empty wins over the file.
fn setting_from(name: &str, env: &dyn Fn(&str) -> Option<String>) -> Option<String> {
    env(name).or_else(|| {
        let text = std::fs::read_to_string(file(env)?).ok()?;
        let line = text.lines().rev().find_map(|l| l.split_once('=').filter(|(k, _)| *k == name))?;
        Some(line.1.trim().trim_matches('"').to_string()).filter(|v| !v.is_empty())
    })
}

fn setting(name: &str) -> Option<String> {
    setting_from(name, &|n| std::env::var(n).ok().filter(|v| !v.is_empty()))
}

/// `--llm` when given, else the configured answer model.
pub fn model(explicit: Option<&str>) -> String {
    explicit.map(str::to_string).or_else(|| setting("DOCKET_GEN_MODEL")).unwrap_or_else(|| DEFAULT_MODEL.into())
}

pub fn reasoning() -> String {
    setting("DOCKET_REASONING").map_or_else(|| "auto".into(), |v| v.trim().to_lowercase())
}

/// What to send as `think` and the extra reply room, from the server's `/api/show` reply (`None`: it could not be had, and the
/// name stands in for the family). Families that take levels cannot be switched off.
pub fn think(model: &str, show: Option<&Value>, level: &str) -> (Value, u32) {
    let capabilities = show.and_then(|s| s["capabilities"].as_array());
    let levels = match (capabilities, show) {
        (Some(all), _) if !all.iter().any(|c| c == "thinking") => return (json!(false), 0),
        (Some(_), Some(s)) => matches!(s["details"]["family"].as_str(), Some("gptoss" | "gpt-oss")),
        _ => model.rsplit('/').next().is_some_and(|n| n.starts_with("gpt-oss")),
    };
    let asked = match level {
        "low" => Some(("low", 1200)),
        "medium" => Some(("medium", 2400)),
        "high" => Some(("high", 3600)),
        _ => None,
    };
    match (levels, asked) {
        (true, asked) => {
            let (name, room) = asked.unwrap_or(("low", 1200));
            (json!(name), room)
        }
        (false, Some(_)) => (json!(true), 3600),
        (false, None) => (json!(false), 0),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_environment_wins_over_the_file_and_isolation_reads_only_a_named_file() {
        let path = std::env::temp_dir().join(format!("docket-voice-settings-{}", std::process::id()));
        std::fs::write(&path, "# c\nDOCKET_GEN_MODEL=from-file\nDOCKET_REASONING=high\n").unwrap();
        let named = path.display().to_string();
        let env = |n: &str| match n {
            "DOCKET_CONFIG_FILE" => Some(named.clone()),
            "DOCKET_REASONING" => Some("low".into()),
            "DOCKET_ISOLATED" => Some("1".into()),
            _ => None,
        };
        assert_eq!(setting_from("DOCKET_GEN_MODEL", &env).as_deref(), Some("from-file"));
        assert_eq!(setting_from("DOCKET_REASONING", &env).as_deref(), Some("low"));
        assert_eq!(file(&|n| (n == "DOCKET_ISOLATED").then(|| "1".into())), None);
        std::fs::remove_file(path).unwrap();
        assert_eq!(model(Some("asked")), "asked");
    }

    #[test]
    fn reasoning_follows_what_the_model_can_do() {
        let show = |family: &str, caps: &[&str]| json!({"capabilities": caps, "details": {"family": family}});
        let (oss, qwen, plain) = (show("gptoss", &["thinking"]), show("qwen3", &["thinking"]), show("llama", &["completion"]));
        assert_eq!(think("x", Some(&oss), "off"), (json!("low"), 1200));
        assert_eq!(think("x", Some(&oss), "medium"), (json!("medium"), 2400));
        assert_eq!(think("x", Some(&qwen), "auto"), (json!(false), 0));
        assert_eq!(think("x", Some(&qwen), "low"), (json!(true), 3600));
        assert_eq!(think("x", Some(&plain), "high"), (json!(false), 0));
        assert_eq!(think("gpt-oss:20b", None, "auto"), (json!("low"), 1200));
        assert_eq!(think("qwen3:14b", None, "auto"), (json!(false), 0));
    }
}
