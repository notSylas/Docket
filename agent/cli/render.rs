//! Turning the service's replies into terminal text.

use std::fmt::Write;

use serde_json::Value;

fn text(v: &Value) -> String {
    match v {
        Value::String(s) => s.clone(),
        Value::Null => "none".into(),
        other => other.to_string(),
    }
}

fn count(v: &Value) -> usize {
    v.as_object()
        .map_or_else(|| items(v).count(), serde_json::Map::len)
}

fn items(v: &Value) -> impl Iterator<Item = &Value> {
    v.as_array().into_iter().flatten()
}

/// A kernel turn: the answer, how it was reached, and what it rests on.
pub fn reply(reply: &Value) -> String {
    let mut out = String::new();
    if let Some(e) = reply.get("error") {
        let _ = writeln!(out, "error: {}", text(e));
        return out;
    }
    let turn = &reply["turn"];
    let status = text(&turn["status"]);
    match turn["answer"].as_str().filter(|a| !a.is_empty()) {
        Some(answer) => _ = writeln!(out, "{answer}"),
        None => _ = writeln!(out, "({status})"),
    }
    let source = match turn["grounding"].as_str() {
        Some("model") => "worded by the model, not checked against your documents",
        Some("documents") => "from your documents",
        Some("computed") => "calculated",
        Some("library") => "from the library",
        Some("email") => "from your mail",
        _ => "no result",
    };
    let _ = writeln!(
        out,
        "  [{status} | {} | tool {} | {source} | {:.1}s, {} planner/reply calls]",
        text(&turn["path"]),
        turn["action"]["tool"].as_str().unwrap_or("-"),
        reply["elapsed_ms"].as_f64().unwrap_or(0.0) / 1000.0,
        reply["model_calls"].as_u64().unwrap_or(0),
    );
    for c in items(&turn["citations"]) {
        let _ = writeln!(out, "  source: {}", text(&c["source_display_name"]));
    }
    for note in items(&turn["notes"]) {
        let _ = writeln!(out, "  note: {}", text(note));
    }
    out
}

/// The effective-configuration report of `/v1/config`.
pub fn config(report: &Value, all: bool) -> String {
    let mut out: Vec<String> = vec![
        "Docket effective configuration".into(),
        String::new(),
        "Precedence".into(),
    ];
    out.extend(items(&report["precedence"]).map(|p| format!("  {}", text(p))));
    let profile = &report["profile"];
    out.push(String::new());
    let matches: Vec<String> = items(&profile["matches"]).map(text).collect();
    out.push(if matches.is_empty() {
        format!(
            "Profile: matches none exactly; closest {} ({} differences)",
            text(&profile["closest"]["name"]),
            count(&profile["closest"]["differences"])
        )
    } else {
        format!("Profile: {}", matches.join(", "))
    });
    out.push(String::new());
    out.push(format!(
        "Active execution path ({})",
        text(&report["execution_path"]["entry"])
    ));
    out.extend(items(&report["execution_path"]["steps"]).map(|s| format!("  - {}", text(s))));
    out.push(String::new());
    out.push("Models".into());
    for (name, value) in report["models"].as_object().into_iter().flatten() {
        if !value.is_null() && value != "" {
            out.push(format!("  {name:20} {}", text(value)));
        }
    }
    let provider = &report["provider"];
    let worker = &provider["document_worker"];
    let loopback = worker["loopback"].as_bool() == Some(true);
    out.push(format!(
        "  provider             document worker: {} at {}{}",
        text(&worker["kind"]),
        text(&worker["address"]),
        if loopback { "" } else { "  (NOT THIS MACHINE)" }
    ));
    if worker["auth"]["configured"].as_bool() == Some(true) {
        out.push(format!(
            "                       bearer token from {} (value never shown)",
            text(&worker["auth"]["source"])
        ));
    }
    if let Some(refused) = worker["refused"].as_str().filter(|r| !r.is_empty()) {
        out.push(format!("                       REFUSED: {refused}"));
    } else if !loopback {
        let state = if worker["remote_allowed"].as_bool() == Some(true) {
            "ENABLED: documents and queries leave this machine"
        } else {
            "REFUSED until DOCKET_ALLOW_REMOTE_INFERENCE=true"
        };
        out.push(format!(
            "                       !! REMOTE INFERENCE {state}"
        ));
    }
    if !provider["kernel"].is_null() {
        out.push(format!(
            "                       kernel planner: {}",
            text(&provider["kernel"]["address"])
        ));
    }
    out.push(String::new());
    out.push(format!(
        "Settings {}",
        if all {
            "(all)"
        } else {
            "that differ from the code default or come from the environment"
        }
    ));
    for f in items(&report["settings"]) {
        let changed = f["changed"].as_bool() == Some(true);
        if !(all || changed || f["source"] != "default") {
            continue;
        }
        let was = if changed {
            format!("; was {}", text(&f["default"]))
        } else {
            String::new()
        };
        let safety = if f["safety"].as_bool() == Some(true) {
            " *safety"
        } else {
            ""
        };
        out.push(format!(
            "  {:36} {:24} [{}{was}]{safety}",
            text(&f["name"]),
            text(&f["value"]),
            text(&f["source"])
        ));
    }
    out.push(String::new());
    out.push("Kernel variables".into());
    for k in items(&report["kernel"]) {
        if all || !k["value"].is_null() {
            let value = if k["value"].is_null() {
                String::new()
            } else {
                text(&k["value"])
            };
            out.push(format!(
                "  {:34} {:8} {value}",
                text(&k["name"]),
                text(&k["state"])
            ));
        }
    }
    out.push(String::new());
    out.push("Safety".into());
    let safety = &report["safety"];
    for group in [&safety["settings"], &safety["kernel"]] {
        for (name, value) in group.as_object().into_iter().flatten() {
            out.push(format!("  {name:36} {}", text(value)));
        }
    }
    out.push(format!(
        "  records sealed: {}   model leaves machine: {}",
        text(&safety["records_sealed"]),
        text(&safety["model_leaves_machine"])
    ));
    out.push(String::new());
    out.push(format!(
        "Generation ledger: {}   cap: {}",
        text(&report["ledger"]["log"]),
        text(&report["ledger"]["cap"])
    ));
    out.push(String::new());
    let diagnostics = &report["diagnostics"];
    out.push(format!("Findings ({})", items(diagnostics).count()));
    for x in items(diagnostics) {
        out.push(format!(
            "  {:8} {}: {}  [{}]",
            text(&x["level"]).to_uppercase(),
            text(&x["code"]),
            text(&x["message"]),
            text(&x["source"])
        ));
    }
    out.join("\n")
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn a_turn_says_what_it_rests_on_and_an_unverified_wording_says_so() {
        let shown = reply(&json!({"elapsed_ms": 1500, "model_calls": 2, "turn": {
            "answer": "30 days", "status": "answered", "path": "documents", "grounding": "model",
            "action": {"tool": "documents.ask"}, "citations": [{"source_display_name": "a.pdf"}], "notes": ["one note"]}}));
        assert!(shown.starts_with("30 days\n"), "{shown}");
        assert!(
            shown.contains("not checked against your documents | 1.5s, 2 planner/reply calls]"),
            "{shown}"
        );
        assert!(
            shown.contains("  source: a.pdf\n  note: one note\n"),
            "{shown}"
        );
        assert_eq!(reply(&json!({"error": "busy"})), "error: busy\n");
    }

    #[test]
    fn a_remote_model_server_is_never_shown_quietly() {
        let report = json!({"provider": {"document_worker": {"kind": "ollama", "address": "http://10.0.0.1", "loopback": false}},
                            "settings": [{"name": "a", "value": 1, "source": "default", "changed": false}]});
        let shown = config(&report, false);
        assert!(
            shown.contains("(NOT THIS MACHINE)") && shown.contains("!! REMOTE INFERENCE REFUSED"),
            "{shown}"
        );
        assert!(
            !shown.contains("  a  "),
            "unchanged defaults are hidden without --all: {shown}"
        );
        assert!(config(&report, true).contains("  a  "));
    }
}
