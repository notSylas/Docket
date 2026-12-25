//! The choice of answer model and reasoning level. The service says what is installed (`GET /v1/models`); the choice is
//! kept in the same `provider.env` as the endpoint and applies when the service next starts. The embedding model is only
//! shown: changing it means indexing every document again.
use crate::endpoint::{rewrite, value, NO_FILE};
use serde_json::{json, Value};
use std::path::Path;

const MODEL: &str = "DOCKET_GEN_MODEL";
const REASONING: &str = "DOCKET_REASONING";
/// An older setting that keeps the conversation planner on its own model; shown so that the person is told.
const PLANNER: &str = "DOCKET_KERNEL_MODEL";
const LEVELS: [&str; 5] = ["auto", "off", "low", "medium", "high"];

/// What the file says. `null` where it says nothing.
pub fn saved(file: &Path) -> Value {
    let text = std::fs::read_to_string(file).unwrap_or_default();
    json!({"model": value(&text, MODEL), "reasoning": value(&text, REASONING), "planner": value(&text, PLANNER)})
}

fn save_to(file: &Path, model: &str, reasoning: &str) -> Result<(), String> {
    let named = (1..=100).contains(&model.len()) && model.chars().all(|c| c.is_ascii_alphanumeric() || "._:/@-".contains(c));
    if !named {
        return Err("That is not a model name.".into());
    }
    if !LEVELS.contains(&reasoning) {
        return Err("That is not a reasoning level.".into());
    }
    rewrite(file, &[MODEL, REASONING], &[(MODEL, model), (REASONING, reasoning)])
}

/// Set by a launcher that starts Kivon again if this file is there once the window has closed.
const RESTART: &str = "DOCKET_RESTART_MARK";

pub fn restart_mark() -> Option<std::path::PathBuf> {
    std::env::var_os(RESTART).filter(|v| !v.is_empty()).map(Into::into)
}

/// Ask the launcher for a restart and close. The service is the launcher's to stop and start, never the window's.
#[tauri::command]
pub fn restart(handle: tauri::AppHandle) -> Result<(), String> {
    let mark = restart_mark().ok_or("Kivon cannot restart itself here: quit it and open it again.")?;
    std::fs::write(mark, "restart\n").map_err(|e| format!("The restart could not be asked for: {e}"))?;
    crate::background::quit(&handle);
    Ok(())
}

#[tauri::command]
pub fn model_save(model: String, reasoning: String) -> Result<Value, String> {
    let file = crate::endpoint::file().ok_or(NO_FILE)?;
    save_to(&file, &model, &reasoning)?;
    Ok(saved(&file))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_choice_replaces_only_its_own_lines_and_bad_values_are_refused() {
        use std::os::unix::fs::PermissionsExt;
        let dir = std::env::temp_dir().join(format!("kivon-model-{}", std::process::id()));
        let file = dir.join("docket/provider.env");
        assert_eq!(saved(&file)["model"], Value::Null);
        std::fs::create_dir_all(file.parent().unwrap()).unwrap();
        let before = "# note\nDOCKET_ALLOW_REMOTE_INFERENCE=true\nDOCKET_GEN_MODEL=old\nOLLAMA_HOST=http://127.0.0.1:1\nDOCKET_EMBED_MODEL=e\nDOCKET_REASONING=low\n";
        std::fs::write(&file, before).unwrap();
        for bad in ["", "a b", "m\nDOCKET_ALLOW_REMOTE_INFERENCE=true", "m=1", "m;x", "\"m\"", &"m".repeat(101)] {
            assert!(save_to(&file, bad, "auto").is_err(), "{bad:?}");
        }
        for bad in ["", "max", "AUTO", "low\nX=1"] {
            assert!(save_to(&file, "m", bad).is_err(), "{bad:?}");
        }
        assert_eq!(std::fs::read_to_string(&file).unwrap(), before);
        save_to(&file, "hf.co/org/Model-1.5:q4_K@v", "high").unwrap();
        assert_eq!(std::fs::read_to_string(&file).unwrap(),
                   "# note\nDOCKET_ALLOW_REMOTE_INFERENCE=true\nOLLAMA_HOST=http://127.0.0.1:1\nDOCKET_EMBED_MODEL=e\nDOCKET_GEN_MODEL=hf.co/org/Model-1.5:q4_K@v\nDOCKET_REASONING=high\n");
        assert_eq!(saved(&file)["reasoning"], "high");
        assert_eq!(std::fs::metadata(&file).unwrap().permissions().mode() & 0o777, 0o600);
        let _ = std::fs::remove_dir_all(&dir);
    }
}
