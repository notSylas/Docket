//! What one turn learns about its own shortfalls, so that the reply can say them, and an opt-in diagnostic trace.
//!
//! The trace holds document text and model drafts. It is off unless `DOCKET_QUERY_TRACE_DIR` names a folder, is written
//! there only (readable by this user alone), is bounded, and is dropped when the turn ends in an authorization failure.

use serde_json::{json, Value};
use std::cell::RefCell;
use std::future::Future;
use std::path::Path;

pub const TRACE_DIR_ENV: &str = "DOCKET_QUERY_TRACE_DIR";
const MAX_EVENTS: usize = 64;
const MAX_TEXT: usize = 8000;
const MAX_TRACES: usize = 50;

#[derive(Default)]
pub struct Notes {
    /// The question could not be embedded, so only its words were searched.
    pub keyword_only: bool,
    /// The last answer-sized reply stopped at its length limit.
    pub truncated: bool,
    /// A follow-up could not be reworded, so it was searched as written.
    pub rewrite_failed: bool,
    /// Page-image search is switched on and this engine has none.
    pub no_visual_search: bool,
    /// The wording a table figure was read from, when the person's own words gave none.
    pub read_as: Option<String>,
    /// Files of the passages the answer was drafted from.
    pub closest: Vec<String>,
    trace: Option<Vec<Value>>,
}

tokio::task_local! {
    static NOTES: RefCell<Notes>;
}

pub async fn scoped<T>(turn: impl Future<Output = T>) -> T {
    let trace = std::env::var_os(TRACE_DIR_ENV)
        .filter(|v| !v.is_empty())
        .map(|_| Vec::new());
    let notes = Notes {
        trace,
        ..Notes::default()
    };
    NOTES.scope(RefCell::new(notes), turn).await
}

/// Nothing is kept outside a turn.
pub fn note(set: impl FnOnce(&mut Notes)) {
    let _ = NOTES.try_with(|n| set(&mut n.borrow_mut()));
}

pub fn read<R: Default>(get: impl FnOnce(&Notes) -> R) -> R {
    NOTES.try_with(|n| get(&n.borrow())).unwrap_or_default()
}

fn bounded(value: Value) -> Value {
    match value {
        Value::String(s) if s.chars().count() > MAX_TEXT => {
            json!(s.chars().take(MAX_TEXT).collect::<String>())
        }
        Value::Array(a) => a.into_iter().take(MAX_EVENTS).map(bounded).collect(),
        Value::Object(o) => Value::Object(o.into_iter().map(|(k, v)| (k, bounded(v))).collect()),
        other => other,
    }
}

/// `detail` is only built when a trace was asked for.
pub fn trace(event: &str, detail: impl FnOnce() -> Value) {
    note(|n| {
        if let Some(events) = n.trace.as_mut().filter(|e| e.len() < MAX_EVENTS) {
            events.push(json!({"event": event, "detail": bounded(detail())}));
        }
    });
}

/// The events of this turn, once.
pub fn take_trace() -> Option<Vec<Value>> {
    NOTES
        .try_with(|n| n.borrow_mut().trace.take())
        .ok()
        .flatten()
        .filter(|e| !e.is_empty())
}

/// One file per turn, the oldest removed beyond `MAX_TRACES`. A trace that cannot be written is only logged.
pub fn write(folder: &Path, events: Vec<Value>) {
    use docket_platform::fsx::Private;
    use std::io::Write;
    let stamp = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0, |d| d.as_nanos());
    let path = folder.join(format!("query-{stamp:025}-{}.json", std::process::id()));
    let written = std::fs::create_dir_all(folder).and_then(|()| {
        let mut file = std::fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .private_mode(0o600)
            .open(&path)?;
        file.write_all(json!({"events": events}).to_string().as_bytes())
    });
    if let Err(error) = written {
        tracing::warn!(target: "docketd", "the query trace was not written: {}", error.kind());
        return;
    }
    let mut old: Vec<_> = std::fs::read_dir(folder)
        .into_iter()
        .flatten()
        .flatten()
        .map(|e| e.path())
        .filter(|p| {
            p.file_name()
                .and_then(|n| n.to_str())
                .is_some_and(|n| n.starts_with("query-") && n.ends_with(".json"))
        })
        .collect();
    old.sort();
    let extra = old.len().saturating_sub(MAX_TRACES);
    for path in old.into_iter().take(extra) {
        let _ = std::fs::remove_file(path);
    }
}

#[cfg(test)]
mod tests {
    #![cfg_attr(not(unix), allow(unused_imports, dead_code))]
    use super::*;

    #[cfg(unix)]
    #[test]
    fn traces_are_private_and_bounded() {
        use std::os::unix::fs::PermissionsExt;
        let folder = std::env::temp_dir().join(format!("query-trace-{}", std::process::id()));
        for _ in 0..MAX_TRACES + 3 {
            write(&folder, vec![json!({"event": "x"})]);
        }
        let files: Vec<_> = std::fs::read_dir(&folder).unwrap().flatten().collect();
        assert_eq!(files.len(), MAX_TRACES);
        let mode = files[0].metadata().unwrap().permissions().mode();
        assert_eq!(mode & 0o077, 0);
        std::fs::remove_dir_all(&folder).unwrap();
    }
}
