use super::*;

fn env(pairs: &[(&str, &str)]) -> Env {
    pairs
        .iter()
        .map(|(k, v)| (k.to_string(), v.to_string()))
        .collect()
}

fn setting<'a>(report: &'a Value, name: &str) -> &'a Value {
    report["settings"]
        .as_array()
        .and_then(|a| a.iter().find(|f| f["name"] == name))
        .unwrap_or(&Value::Null)
}

#[test]
fn every_rule_has_a_condition_and_every_kind_is_read() {
    let tables = TABLE.as_ref().unwrap();
    let nothing = BTreeMap::new();
    for rule in &tables.rules {
        assert!(
            applies(&rule.code, &Values(&nothing), tables).is_some(),
            "{}",
            rule.code
        );
    }
    let kinds = ["bool", "int", "float", "str", "path", "choice"];
    assert!(tables
        .settings
        .iter()
        .all(|s| kinds.contains(&s.kind.as_str())));
}

#[test]
fn values_are_read_as_the_python_settings_read_them() {
    let report = report(&env(&[
        ("DOCKET_GEN_MODEL", " m:1 "),
        ("DOCKET_UNIFIED_ENGINE_ENABLED", "off"),
        ("DOCKET_DATA_DIR", "/tmp/x//y/"),
        ("DOCKET_PARSE_WORKERS", "2"),
    ]))
    .unwrap();
    assert_eq!(setting(&report, "gen_model")["value"], "m:1");
    assert_eq!(setting(&report, "gen_model")["source"], "environment");
    assert_eq!(setting(&report, "unified_engine_enabled")["value"], false);
    // Written with the system's own separator, as Python's `str(Path)` does.
    let plain = "/tmp/x/y".replace('/', std::path::MAIN_SEPARATOR_STR);
    assert_eq!(setting(&report, "data_dir")["value"], plain);
    assert_eq!(setting(&report, "parse_workers")["value"], 2);
    for bad in [
        ("DOCKET_PARSE_WORKERS", "many"),
        ("DOCKET_GEN_MODEL", "null"),
        ("DOCKET_RUST_EXECUTION", "Rust"),
        ("DOCKET_FEEDBACK_ENABLED", ""),
    ] {
        let refused = super::report(&env(&[bad])).unwrap_err();
        assert!(refused.starts_with(bad.0), "{refused}");
    }
}

#[test]
fn a_remote_server_and_secrets_are_shown_safely() {
    let report = report(&env(&[
        ("OLLAMA_HOST", "http://10.0.0.1:11434"),
        ("DOCKET_GMAIL_CLIENT", "/home/x/client.json"),
    ]))
    .unwrap();
    assert_eq!(report["provider"]["leaves_machine"], true);
    let codes: Vec<&str> = report["diagnostics"]
        .as_array()
        .unwrap()
        .iter()
        .filter_map(|d| d["code"].as_str())
        .collect();
    assert!(codes.contains(&"model_server_not_loopback"), "{codes:?}");
    assert!(!report.to_string().contains("client.json"));
}

#[test]
fn settings_that_native_answers_ignore_are_marked_and_their_real_values_shown() {
    let set = [("DOCKET_NUM_CTX", "32768"), ("DOCKET_ANSWER_THINK", "on")];
    let python = report(&env(&set)).unwrap();
    assert!(python["native_answers"].is_null());
    assert!(setting(&python, "num_ctx")["applies"].is_null());
    let mut native = set.to_vec();
    native.push(("DOCKET_QUERY_EXECUTION", "rust"));
    let native = report(&env(&native)).unwrap();
    assert_eq!(native["native_answers"]["values"]["num_ctx"], 32768);
    assert_eq!(
        native["native_answers"]["values"]["answer_num_predict"],
        1024
    );
    assert_ne!(setting(&native, "num_ctx")["applies"], false);
    assert!(native["execution_path"]
        .to_string()
        .contains("with no thinking"));
    for name in IGNORED_BY_NATIVE {
        assert_eq!(setting(&native, name)["applies"], false, "{name}");
    }
    // The values reported are the ones the query code holds.
    assert!(include_str!("../query/context.rs").contains("const REWRITE_TOKENS: u32 = 128;"));
}
