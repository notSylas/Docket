//! `GET /v1/config` answered by the service (`DOCKET_QUERY_EXECUTION=rust`): the report of
//! `docket/core/effective_config.py`, built from the environment a worker would have been given. Read-only; secrets are
//! replaced. The names, defaults and texts are Python's (`tables.json`, held current by a Python test); the reading of the
//! values and the conditions of the findings are repeated here. A value the Python settings would refuse is refused here
//! too, naming the variable and never the value.
//!
//! Two differences: the first steps of the execution path say that the service answers, and the findings about the Python
//! environment (`docket/core/portability.py`) are not made, since nothing here looks into one.

#[cfg(test)]
mod tests;

use crate::inference;
use docket_platform::places;
use regex::Regex;
use serde_json::{json, Map, Value};
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::sync::LazyLock;

const TABLES: &str = include_str!("tables.json");
const KERNEL_SETTINGS: &str = include_str!("../../../../config/kernel-settings.json");

pub type Env = BTreeMap<String, String>;

#[derive(serde::Deserialize)]
struct Tables {
    schema: u32,
    precedence: Vec<String>,
    safety_settings: Vec<String>,
    profile_ignored: Vec<String>,
    table_route_flags: Vec<String>,
    kernel_vars: Vec<KernelVar>,
    related_env: Vec<(String, String)>,
    rules: Vec<Rule>,
    settings: Vec<Setting>,
}

#[derive(serde::Deserialize)]
struct KernelVar {
    name: String,
    needs: Vec<String>,
    exact: Option<String>,
    meaning: String,
}

#[derive(serde::Deserialize)]
struct Rule {
    code: String,
    level: String,
    setting: String,
    message: String,
    source: String,
}

#[derive(serde::Deserialize)]
struct Setting {
    name: String,
    kind: String,
    optional: bool,
    default: Value,
    #[serde(default)]
    choices: Vec<String>,
}

static TABLE: LazyLock<Result<Tables, String>> =
    LazyLock::new(|| serde_json::from_str(TABLES).map_err(|e| format!("tables.json: {e}")));

/// The environment the daemon would start its worker with.
pub fn worker_env(data_dir: Option<&Path>) -> Env {
    let mut env: Env = std::env::vars_os()
        .map(|(k, v)| {
            (
                k.to_string_lossy().into_owned(),
                v.to_string_lossy().into_owned(),
            )
        })
        .collect();
    if let Some(dir) = data_dir {
        env.insert("DOCKET_DATA_DIR".into(), dir.to_string_lossy().into_owned());
    }
    if let Some(exe) = std::env::current_exe()
        .ok()
        .filter(|p| p.file_name().is_some_and(|n| n == "docketd"))
    {
        env.insert(
            "DOCKET_RUST_EXECUTION_BIN".into(),
            exe.to_string_lossy().into_owned(),
        );
    }
    env
}

fn get<'a>(env: &'a Env, name: &str) -> &'a str {
    env.get(name).map_or("", String::as_str)
}

fn trimmed<'a>(env: &'a Env, name: &str) -> &'a str {
    get(env, name).trim()
}

// --- the settings ----------------------------------------------------------------------------------------------------

/// Python's `str(Path(raw))`: repeated and trailing separators and `.` parts go.
fn path_text(raw: &str) -> String {
    let parts: PathBuf = Path::new(raw)
        .components()
        .filter(|c| !matches!(c, std::path::Component::CurDir))
        .collect();
    let text = parts.to_string_lossy();
    if text.is_empty() {
        return ".".into();
    }
    match cfg!(windows) {
        true => text.replace('/', "\\"),
        false => text.into_owned(),
    }
}

fn read_value(setting: &Setting, raw: &str) -> Option<Value> {
    match setting.kind.as_str() {
        "bool" => inference::boolean(raw).map(Value::from),
        "int" => {
            let text = raw.trim();
            let whole = text.split_once('.').map_or(text, |(n, zeros)| {
                match zeros.bytes().all(|b| b == b'0') {
                    true => n,
                    false => text,
                }
            });
            whole.parse::<i64>().ok().map(Value::from)
        }
        "float" => raw
            .trim()
            .parse::<f64>()
            .ok()
            .filter(|v| v.is_finite())
            .map(Value::from),
        "path" => Some(path_text(raw).into()),
        "choice" => setting.choices.iter().any(|c| c == raw).then(|| raw.into()),
        "str" => match setting.name.as_str() {
            "gen_model" | "embed_model" => {
                let text = raw.trim();
                let placeholder = ["null", "none", "nil", "undefined", "nan"]
                    .contains(&text.to_lowercase().as_str());
                match text {
                    "" => Some(setting.default.clone()),
                    _ if placeholder || text.chars().any(char::is_whitespace) => None,
                    _ => Some(text.into()),
                }
            }
            "inference_provider" => Some(match raw.trim().to_lowercase() {
                text if text.is_empty() => "ollama".into(),
                text => text.into(),
            }),
            _ => Some(raw.into()),
        },
        _ => None,
    }
}

/// Memory this process can still use (`available_memory_bytes`).
fn available_memory() -> Option<i64> {
    let number = |text: String| text.trim().parse::<i64>().ok();
    let mut found = Vec::new();
    if let Ok(info) = std::fs::read_to_string("/proc/meminfo") {
        found.extend(
            info.lines()
                .find_map(|l| l.strip_prefix("MemAvailable:"))
                .and_then(|l| l.split_whitespace().next()?.parse::<i64>().ok())
                .map(|kib| kib * 1024),
        );
    }
    let cgroup = Path::new("/sys/fs/cgroup");
    let read = |name: &str| std::fs::read_to_string(cgroup.join(name)).ok();
    let limit = read("memory.max").and_then(number);
    let used = read("memory.current").and_then(number);
    if let (Some(limit), Some(used), Some(stat)) = (limit, used, read("memory.stat")) {
        let inactive = stat
            .lines()
            .find_map(|l| l.strip_prefix("inactive_file "))
            .and_then(|v| v.trim().parse::<i64>().ok())
            .unwrap_or(0);
        found.push(limit - used + inactive);
    }
    found.into_iter().min().map(|free| free.max(0))
}

fn default_parse_workers() -> i64 {
    let cpus = std::thread::available_parallelism().map_or(4, |n| n.get() as i64);
    let by_cpu = (cpus / 4).clamp(1, 4);
    let (reserve, per_worker) = (2_i64 << 30, 9_i64 << 29);
    available_memory().map_or(by_cpu, |free| {
        by_cpu.min((free - reserve).div_euclid(per_worker)).max(1)
    })
}

/// `default_data_dir`: the library the window last opened, else the standard place.
fn default_data_dir(env: &Env) -> String {
    let var = |name: &str| env.get(name).map(std::ffi::OsString::from);
    let named = places::config_dir(&var)
        .and_then(|config| std::fs::read_to_string(config.join("library")).ok())
        .map(|t| PathBuf::from(t.trim()))
        .filter(|p| p.is_absolute() && p.is_dir());
    named
        .or_else(|| places::library_dir(&var))
        .unwrap_or_default()
        .to_string_lossy()
        .into_owned()
}

/// A setting's variable, in any letter case as pydantic reads it.
fn variable<'a>(env: &'a Env, name: &str) -> Option<&'a str> {
    env.get(name)
        .or_else(|| {
            env.iter()
                .find(|(k, _)| k.eq_ignore_ascii_case(name))
                .map(|(_, v)| v)
        })
        .map(String::as_str)
}

fn env_name(setting: &str) -> String {
    format!("DOCKET_{}", setting.to_ascii_uppercase())
}

// --- redaction -------------------------------------------------------------------------------------------------------

static SENSITIVE_NAME: LazyLock<Option<Regex>> = LazyLock::new(|| {
    Regex::new(r"(?i)(KEY|SECRET|TOKEN|PASSWORD|PASSWD|CREDENTIAL|CLIENT|ACCOUNT)").ok()
});
static SECRET_VALUE: LazyLock<Option<Regex>> = LazyLock::new(|| {
    Regex::new(concat!(
        r"(hf_[A-Za-z0-9]{12,}|sk-[A-Za-z0-9]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_\-]{20,}|Bearer\s+\S{12,}|",
        r"-----BEGIN [A-Z ]*PRIVATE KEY|://[^/\s:@]+:[^/\s@]+@)"
    ))
    .ok()
});

/// The value to print: names that carry credentials or accounts, and anything shaped like a secret, are replaced.
/// A pattern that could not be built replaces everything.
fn redact(name: &str, value: Value) -> Value {
    if value.is_null() {
        return value;
    }
    let matches =
        |pattern: &Option<Regex>, text: &str| pattern.as_ref().is_none_or(|p| p.is_match(text));
    let secret =
        matches(&SENSITIVE_NAME, name) || value.as_str().is_some_and(|v| matches(&SECRET_VALUE, v));
    match secret {
        true => "<redacted>".into(),
        false => value,
    }
}

// --- findings --------------------------------------------------------------------------------------------------------

fn finding(level: &str, code: &str, setting: &str, message: String, source: &str) -> Value {
    json!({"level": level, "code": code, "setting": setting, "message": message, "source": source})
}

struct Values<'a>(&'a BTreeMap<&'a str, Value>);

impl Values<'_> {
    fn on(&self, name: &str) -> bool {
        match self.0.get(name) {
            Some(Value::Bool(b)) => *b,
            Some(Value::String(s)) => !s.is_empty(),
            _ => false,
        }
    }

    fn text(&self, name: &str) -> &str {
        self.0.get(name).and_then(Value::as_str).unwrap_or("")
    }

    fn get(&self, name: &str) -> Value {
        self.0.get(name).cloned().unwrap_or(Value::Null)
    }

    fn table_route(&self) -> bool {
        self.on("unified_engine_enabled")
            || self.on("table_query_enabled")
            || self.on("semantic_recovery_enabled")
    }
}

/// Whether a rule of `effective_config.RULES` applies. `None`: a rule this build does not know.
fn applies(code: &str, v: &Values, tables: &Tables) -> Option<bool> {
    Some(match code {
        "coverage_guard_needs_unified" => {
            v.on("coverage_guard_enabled") && !v.on("unified_engine_enabled")
        }
        "table_query_ignored_under_unified" => v.on("unified_engine_enabled"),
        "no_table_route" => !v.table_route() && tables.table_route_flags.iter().any(|f| v.on(f)),
        "answer_temperature_overridden" => v.on("deterministic_generation"),
        "rewrite_off" => v.on("rewrite_model") && !v.on("rewrite_enabled"),
        "compute_off" => v.on("compute_model") && !v.on("compute_stage_enabled"),
        "period_binding_blocks_streaming" => v.on("table_period_binding"),
        "semantic_recovery_reroutes" => {
            v.on("semantic_recovery_enabled") && !v.on("unified_engine_enabled")
        }
        "vision_model_unused" => {
            !v.on("visual_index_enabled") && !v.on("formula_transcription_enabled")
        }
        _ => return None,
    })
}

fn is_loopback_address(host: &str) -> bool {
    let host = host.trim().to_lowercase();
    matches!(host.as_str(), "localhost" | "::1" | "[::1]") || host.starts_with("127.")
}

fn host_of(address: &str) -> String {
    let address = address.trim();
    let rest = match address.split_once("://") {
        Some((scheme, rest)) if scheme.chars().all(|c| c.is_ascii_lowercase()) => rest,
        _ => address,
    };
    let authority = rest.split('/').next().unwrap_or("");
    let authority = authority.rsplit('@').next().unwrap_or("");
    match authority.rsplit_once(':') {
        Some((host, _)) if !authority.ends_with(']') => host.to_string(),
        _ => authority.to_string(),
    }
}

fn kernel_findings(env: &Env, tables: &Tables) -> Vec<Value> {
    let mut out = Vec::new();
    let set = |n: &str| trimmed(env, n);
    let kernel = set("DOCKET_KERNEL");
    let free = [
        "DOCKET_KERNEL",
        "DOCKET_KERNEL_CLIENT",
        "DOCKET_KERNEL_RESERVE_MIB",
    ];
    let gate = "agent/daemon/src/kernel/mod.rs:116";
    if !kernel.is_empty() && kernel != "on" {
        out.push(finding(
            "warning",
            "kernel_not_exactly_on",
            "DOCKET_KERNEL",
            format!("DOCKET_KERNEL='{kernel}' is not exactly `on`: the kernel is off and every DOCKET_KERNEL_* variable is ignored."),
            gate,
        ));
    }
    if kernel != "on" {
        let stray: Vec<&str> = tables
            .kernel_vars
            .iter()
            .map(|k| k.name.as_str())
            .filter(|n| !free.contains(n) && !set(n).is_empty())
            .collect();
        if !stray.is_empty() && kernel.is_empty() {
            out.push(finding(
                "warning",
                "kernel_vars_without_kernel",
                "DOCKET_KERNEL",
                format!(
                    "Kernel variables are set ({}) but DOCKET_KERNEL is not `on`; they are ignored.",
                    stray.join(", ")
                ),
                gate,
            ));
        }
        return out;
    }
    let read = "agent/daemon/src/kernel/mod.rs:136-160";
    for kv in &tables.kernel_vars {
        let (raw, name) = (set(&kv.name), kv.name.as_str());
        let missing: Vec<&str> = kv
            .needs
            .iter()
            .map(String::as_str)
            .filter(|n| set(n).is_empty())
            .collect();
        match &kv.exact {
            Some(exact) if !raw.is_empty() && raw != exact && name != "DOCKET_KERNEL" => {
                out.push(finding(
                    "warning",
                    "not_exact_word",
                    name,
                    format!("{name}='{raw}' is silently treated as off: only the exact value `{exact}` enables it."),
                    read,
                ));
            }
            _ if !raw.is_empty() && !missing.is_empty() => {
                out.push(finding(
                    "warning",
                    "needs_other_variable",
                    name,
                    format!("{name} has no effect without {}.", missing.join(", ")),
                    read,
                ));
            }
            _ => {}
        }
    }
    let actions = set("DOCKET_KERNEL_ACTIONS") == "on";
    if actions
        && set("DOCKET_KERNEL_APPROVER").is_empty()
        && set("DOCKET_KERNEL_APPROVAL") != "http-test"
    {
        out.push(finding(
            "warning",
            "actions_without_approver",
            "DOCKET_KERNEL_ACTIONS",
            "Actions are on but no approver is configured: no change can be approved.".into(),
            "agent/daemon/src/kernel/mod.rs:140-142",
        ));
    }
    if actions && set("DOCKET_KERNEL_APPROVAL") == "http-test" {
        out.push(finding(
            "warning",
            "approval_test_mode",
            "DOCKET_KERNEL_APPROVAL",
            "SAFETY: http-test approval lets any local process approve actions. Fixtures only."
                .into(),
            "scripts/launch/kernel.sh (KERNEL_APPROVAL_TEST)",
        ));
    }
    let vision = set("DOCKET_KERNEL_VISION");
    let seen = "agent/daemon/src/kernel/mod.rs:149-157";
    if vision == "ocr" && set("DOCKET_KERNEL_OCR").is_empty() {
        out.push(finding(
            "warning",
            "ocr_reader_missing",
            "DOCKET_KERNEL_VISION",
            "vision=ocr needs DOCKET_KERNEL_OCR; without it vision stays off.".into(),
            seen,
        ));
    }
    if !matches!(vision, "" | "ocr" | "image") {
        out.push(finding(
            "warning",
            "vision_value",
            "DOCKET_KERNEL_VISION",
            "DOCKET_KERNEL_VISION must be `ocr` or `image`; anything else leaves vision off."
                .into(),
            seen,
        ));
    }
    for name in ["DOCKET_KERNEL_MODEL_ADDR", "DOCKET_KERNEL_EMBED_ADDR"] {
        if !set(name).is_empty() && !is_loopback_address(&host_of(set(name))) {
            out.push(finding(
                "warning",
                "not_loopback",
                name,
                format!(
                    "{name} must be a loopback address; the daemon refuses to start otherwise."
                ),
                "agent/daemon/src/kernel/mod.rs:121-126",
            ));
        }
    }
    if set("DOCKET_KERNEL_KEY_CMD").is_empty() {
        out.push(finding(
            "info",
            "records_not_sealed",
            "DOCKET_KERNEL_KEY_CMD",
            "Conversations, memory and action records are stored as plain owner-only files (no key command).".into(),
            "agent/daemon/src/kernel/mod.rs:103",
        ));
    }
    out
}

// --- the provider ----------------------------------------------------------------------------------------------------

struct Provider {
    shown: String,
    loopback: bool,
    auth: Value,
    auth_file: String,
    has_auth: bool,
    cleartext: bool,
}

/// `provider.resolve(enforce=False)`: the refusal, or where the configured server is.
fn resolve(v: &Values, env: &Env) -> Result<Provider, String> {
    let sent = "; no request was sent.";
    let kind = v.text("inference_provider").trim().to_lowercase();
    if !matches!(kind.as_str(), "" | "ollama" | "openai_compatible") {
        return Err(format!(
            "inference_provider '{kind}' is not one of ollama, openai_compatible{sent}"
        ));
    }
    let raw = [
        v.text("inference_host").trim(),
        trimmed(env, "OLLAMA_HOST"),
        "http://127.0.0.1:11434",
    ]
    .into_iter()
    .find(|h| !h.is_empty())
    .unwrap_or_default();
    if raw.contains('@') {
        return Err("The inference host must not contain a user name or password; use inference_auth_env or inference_auth_file for a token. No request was sent.".into());
    }
    let (host, hostname) = inference::normalized(raw).map_err(|e| format!("{e}{sent}"))?;
    let auth_env = v.text("inference_auth_env").trim();
    let auth_file = v.text("inference_auth_file").trim();
    if !auth_env.is_empty() && !auth_file.is_empty() {
        return Err(format!(
            "Set only one of inference_auth_env and inference_auth_file{sent}"
        ));
    }
    let loopback = inference::is_loopback_host(&hostname);
    let source = match (auth_env, auth_file) {
        ("", "") => Value::Null,
        ("", file) => format!("file:{file}").into(),
        (name, _) => format!("env:{name}").into(),
    };
    let has_auth = !source.is_null();
    let cleartext = has_auth && !loopback && host.starts_with("http://");
    Ok(Provider {
        shown: host,
        loopback,
        auth: json!({"configured": has_auth, "source": source, "cleartext_to_remote": cleartext}),
        auth_file: auth_file.to_string(),
        has_auth,
        cleartext,
    })
}

/// Whether the token file is readable by group or others.
fn loose(path: &str, env: &Env) -> bool {
    // Without permission bits (Windows) the folder's access list protects the file.
    let path = match path.strip_prefix("~/") {
        Some(rest) => {
            Path::new(get(env, if cfg!(windows) { "USERPROFILE" } else { "HOME" })).join(rest)
        }
        None => PathBuf::from(path),
    };
    !path.as_os_str().is_empty()
        && cfg!(unix)
        && std::fs::metadata(path).is_ok_and(|m| docket_platform::fsx::unix_mode(&m) & 0o077 != 0)
}

// --- the report ------------------------------------------------------------------------------------------------------

fn execution_path(v: &Values, env: &Env, kernel_on: bool) -> Value {
    let mut steps: Vec<String> = Vec::new();
    let by_service = "answered by this service (DOCKET_QUERY_EXECUTION=rust); no Python worker";
    if kernel_on {
        let reader = if trimmed(env, "DOCKET_KERNEL_COGNITION") == "on" {
            "a semantic resolver reads each request"
        } else if trimmed(env, "DOCKET_KERNEL_INTERPRET") == "on" {
            "the model reads each request into a typed proposal"
        } else {
            "rule-based reading (no interpreting model)"
        };
        steps.push(format!("Window or voice -> /v1/kernel/turns: {reader}; a document question becomes the tool documents.ask"));
        steps.push(format!("documents.ask -> {by_service}"));
    } else {
        steps.push(format!(
            "Window -> /v1/ask (task, optional SSE stream) -> {by_service}"
        ));
    }
    let mut add = |s: &str| steps.push(s.to_string());
    if v.on("rewrite_enabled") {
        add("With history: one model call rewrites the question into a standalone search query");
    }
    if v.on("unified_engine_enabled") {
        add("Unified engine picks one route per question without a model call: ordinary retrieval, identity-first, clause evidence, table operations, or multi-document comparison");
    } else if v.on("table_query_enabled") {
        add("Table path is tried first for questions about tables; otherwise ordinary retrieval");
    } else {
        add("Ordinary retrieval only (no table route unless semantic_recovery_enabled reroutes an analytical follow-up)");
    }
    if v.table_route() {
        add("Table questions: the model proposes one typed operation, code validates it against the stored table, code executes it");
    }
    let thinking = if native_answers(env) {
        "no"
    } else if v.on("adaptive_thinking_enabled") {
        "adaptive"
    } else if v.on("answer_think") {
        "on"
    } else {
        "no"
    };
    steps.push(format!(
        "Answer: retrieval -> generation with {thinking} thinking -> citation validation"
    ));
    json!({"entry": if kernel_on { "kernel" } else { "daemon-ask" }, "steps": steps})
}

/// The service answers document questions itself; it does not read these settings, and uses fixed values instead.
const IGNORED_BY_NATIVE: &[&str] = &[
    "answer_temperature",
    "deterministic_generation",
    "generation_seed",
    "answer_think",
    "adaptive_thinking_enabled",
    "answer_token_reserve",
    "rewrite_temperature",
    "rewrite_think",
    "rewrite_num_predict",
];

fn native_answers(env: &Env) -> bool {
    trimmed(env, "DOCKET_QUERY_EXECUTION") == "rust"
}

/// What a natively answered question is generated with (`query/prose.rs`, `query/context.rs`, `query/model.rs`).
fn native_values(env: &Env) -> Value {
    let (num_ctx, num_predict) = crate::inference::limits_from(|name| env.get(name).cloned());
    json!({"num_ctx": num_ctx, "answer_num_predict": num_predict, "rewrite_num_predict": 128, "temperature": 0.0, "seed": 7,
           "think": false})
}

/// The report for one environment. `Err` names a variable the Python settings would refuse.
pub fn report(env: &Env) -> Result<Value, String> {
    let tables = TABLE.as_ref().map_err(Clone::clone)?;
    let mut values: BTreeMap<&str, Value> = BTreeMap::new();
    let mut defaults: BTreeMap<&str, Value> = BTreeMap::new();
    let mut fields = Vec::new();
    for setting in &tables.settings {
        let name = setting.name.as_str();
        let default = match name {
            "data_dir" => default_data_dir(env).into(),
            "parse_workers" => default_parse_workers().into(),
            "gen_model" => inference::models::DEFAULT_GEN_MODEL.into(),
            "embed_model" => inference::models::DEFAULT_EMBED_MODEL.into(),
            _ => setting.default.clone(),
        };
        let var = env_name(name);
        let value = match variable(env, &var) {
            None => default.clone(),
            Some(raw) => match read_value(setting, raw) {
                Some(value) => value,
                // An unset-looking value of an optional number is not a number either.
                None => return Err(format!("{var} has a value the settings do not accept")),
            },
        };
        // Optional text keeps an empty string, as pydantic does; nothing else may be empty by accident.
        debug_assert!(setting.optional || !value.is_null());
        let source = match get(env, &var) {
            "" => "default",
            _ => "environment",
        };
        fields.push(json!({
            "name": name, "env": var, "value": redact(name, value.clone()), "default": redact(name, default.clone()),
            "source": source, "changed": default != value, "flag": setting.kind == "bool" && !setting.optional,
            "safety": tables.safety_settings.iter().any(|s| s == name),
        }));
        values.insert(name, value);
        defaults.insert(name, default);
    }
    let v = Values(&values);

    let kernel_on = trimmed(env, "DOCKET_KERNEL") == "on";
    let mut kvars = Vec::new();
    for kv in &tables.kernel_vars {
        let raw = trimmed(env, &kv.name);
        let set = !raw.is_empty();
        let needs_ok = kv.needs.iter().all(|n| !trimmed(env, n).is_empty());
        let always = [
            "DOCKET_KERNEL",
            "DOCKET_KERNEL_CLIENT",
            "DOCKET_KERNEL_RESERVE_MIB",
        ];
        let state = match &kv.exact {
            _ if !set => "unset".to_string(),
            Some(exact) if raw == exact => "on".to_string(),
            Some(exact) => format!("off (value is not exactly `{exact}`)"),
            None => "set".to_string(),
        };
        kvars.push(json!({
            "name": kv.name,
            "value": if set { redact(&kv.name, raw.into()) } else { Value::Null },
            "state": state,
            "read": set && (always.contains(&kv.name.as_str()) || kernel_on) && needs_ok,
            "meaning": kv.meaning,
        }));
    }
    let related: Vec<Value> = tables
        .related_env
        .iter()
        .map(|(name, meaning)| {
            let value = match get(env, name) {
                "" => Value::Null,
                raw => redact(name, raw.into()),
            };
            json!({"name": name, "value": value, "meaning": meaning})
        })
        .collect();

    let mut diagnostics = Vec::new();
    for rule in &tables.rules {
        if applies(&rule.code, &v, tables).ok_or("an unknown configuration rule")? {
            diagnostics.push(finding(
                &rule.level,
                &rule.code,
                &rule.setting,
                rule.message.clone(),
                &rule.source,
            ));
        }
    }
    diagnostics.extend(kernel_findings(env, tables));

    // Where the planner goes, by the rule the kernel itself follows.
    let planner_at = crate::kernel::planner_server(&|name: &str| {
        Some(get(env, name).to_string()).filter(|v| !v.trim().is_empty())
    });
    let (kernel_addr, kernel_local) = match &planner_at {
        Ok((_, Some(server))) => (server.label(), server.is_loopback()),
        Ok((addr, None)) => (addr.to_string(), true),
        // Refused at start; shown as it was written.
        Err(_) => (get(env, "DOCKET_KERNEL_MODEL_ADDR").to_string(), true),
    };
    let ollama_host = [
        v.text("inference_host"),
        get(env, "OLLAMA_HOST"),
        "127.0.0.1:11434",
    ]
    .into_iter()
    .find(|h| !h.is_empty())
    .unwrap_or_default();
    let (provider, refused) = match resolve(&v, env) {
        Ok(p) => (Some(p), None),
        Err(e) => (None, Some(e)),
    };
    let shown = provider.as_ref().map_or(ollama_host, |p| p.shown.as_str());
    let local = provider.as_ref().map_or_else(
        || is_loopback_address(&host_of(ollama_host)),
        |p| p.loopback,
    );
    let allow_remote = v.on("allow_remote_inference");
    let resolver = "docket/inference/providers/provider.py resolve()";
    if let Some(refused) = &refused {
        diagnostics.push(finding(
            "warning",
            "inference_provider_invalid",
            "inference_provider",
            refused.clone(),
            resolver,
        ));
    } else if !local && !allow_remote {
        diagnostics.push(finding(
            "warning",
            "model_server_not_loopback",
            "OLLAMA_HOST",
            format!(
                "The model server {} is not this machine. Docket REFUSES to send anything there (every generation and embedding fails) unless DOCKET_ALLOW_REMOTE_INFERENCE=true.",
                host_of(shown)
            ),
            resolver,
        ));
    } else if !local {
        let clear = if provider.as_ref().is_some_and(|p| p.cleartext) {
            " with a bearer token in clear text (http)."
        } else {
            "."
        };
        diagnostics.push(finding(
            "warning",
            "remote_inference_enabled",
            "allow_remote_inference",
            format!(
                "REMOTE INFERENCE IS ENABLED: documents, retrieved passages and questions leave this machine and are sent to {}{clear}",
                host_of(shown)
            ),
            resolver,
        ));
    }
    let source = "docket/inference/providers/provider.py";
    if let Some(p) = &provider {
        if loose(&p.auth_file, env) {
            diagnostics.push(finding(
                "warning",
                "inference_token_file_permissions",
                "inference_auth_file",
                "The inference token file is readable by group or others.".into(),
                source,
            ));
        }
        if v.text("inference_provider") == "openai_compatible" && !p.has_auth && !local {
            diagnostics.push(finding(
                "info",
                "remote_provider_without_auth",
                "inference_auth_env",
                "A remote provider is configured without a token.".into(),
                source,
            ));
        }
    }

    let or_gen = |name: &str| match v.on(name) {
        true => v.get(name),
        false => v.get("gen_model"),
    };
    let planner = match trimmed(env, "DOCKET_KERNEL_MODEL") {
        "" => v.text("gen_model"),
        model => model,
    };
    let embed = trimmed(env, "DOCKET_KERNEL_EMBED");
    let when = |on: bool, value: Value| if on { value } else { Value::Null };
    let models = json!({
        "answer": v.get("gen_model"),
        "embedding": v.get("embed_model"),
        "query_rewrite": when(v.on("rewrite_enabled"), or_gen("rewrite_model")),
        "table_plan": or_gen("table_query_model"),
        "compute": when(v.on("compute_stage_enabled"), or_gen("compute_model")),
        "vision": when(v.on("visual_index_enabled") || v.on("formula_transcription_enabled"), v.get("vision_model")),
        "kernel_planner": when(kernel_on, planner.into()),
        "kernel_embedding": when(kernel_on && !embed.is_empty(), embed.into()),
    });
    if kernel_on && planner != v.text("gen_model") {
        diagnostics.push(finding(
            "info",
            "two_generation_models",
            "DOCKET_KERNEL_MODEL",
            format!(
                "The kernel planner uses {planner} and the document worker uses {}.",
                v.text("gen_model")
            ),
            "agent/daemon/src/kernel/mod.rs:136",
        ));
    }
    let provider_report = json!({
        "document_worker": {
            "kind": v.get("inference_provider"), "address": redact("OLLAMA_HOST", shown.into()), "loopback": local,
            "remote_allowed": allow_remote, "refused": refused,
            "auth": provider.as_ref().map(|p| p.auth.clone()),
        },
        "kernel": when(kernel_on, json!({"kind": "ollama-compatible", "address": kernel_addr, "loopback": kernel_local})),
        "leaves_machine": !local || (kernel_on && !kernel_local),
    });

    let overrides: Map<String, Value> =
        serde_json::from_str(KERNEL_SETTINGS).map_err(|e| format!("kernel-settings.json: {e}"))?;
    let mut matches: Vec<&str> = Vec::new();
    // The profile with the fewest differences, and those differences.
    let mut closest: Option<(&str, Map<String, Value>)> = None;
    for (profile, overrides) in [("default", None), ("kernel-alpha", Some(&overrides))] {
        let mut differences = Map::new();
        for setting in &tables.settings {
            let name = setting.name.as_str();
            if tables.profile_ignored.iter().any(|i| i == name) {
                continue;
            }
            let (Some(current), Some(default)) = (values.get(name), defaults.get(name)) else {
                continue;
            };
            let expected = overrides.and_then(|o| o.get(name)).unwrap_or(default);
            let same = match (current.as_f64(), expected.as_f64()) {
                (Some(a), Some(b)) => a == b,
                _ => current == expected,
            };
            if !same {
                differences.insert(
                    name.to_string(),
                    json!({"effective": redact(name, current.clone()), "profile": redact(name, expected.clone())}),
                );
            }
        }
        if differences.is_empty() {
            matches.push(profile);
        }
        if closest
            .as_ref()
            .is_none_or(|(_, best)| differences.len() < best.len())
        {
            closest = Some((profile, differences));
        }
    }

    let log = get(env, "ALPHA_GEN_LOG");
    let cap = get(env, "ALPHA_GEN_CAP");
    let ledger = json!({
        "log": if log.is_empty() { "(none named: the default ledger research/ledgers/docket-generations.jsonl)" } else { log },
        "cap": when(!cap.is_empty(), cap.into()),
        "historical_ledger": "research/inference-ledger.jsonl (kept, never written by new runs)",
        "implementation": "docketd",
        "canonical_implementation": true,
    });
    if !cap.is_empty() && log.is_empty() {
        diagnostics.push(finding(
            "info",
            "cap_without_log",
            "ALPHA_GEN_CAP",
            "A cap is set but no ledger is named; calls are counted in the default ledger, which also holds earlier runs.".into(),
            "scripts/alpha/ledger.py reserve()",
        ));
    }

    let safety_kernel: Map<String, Value> = kvars
        .iter()
        .filter_map(|k| {
            let name = k["name"].as_str()?;
            let shown = [
                "DOCKET_KERNEL",
                "DOCKET_KERNEL_ACTIONS",
                "DOCKET_KERNEL_APPROVER",
                "DOCKET_KERNEL_APPROVAL",
                "DOCKET_KERNEL_KEY_CMD",
                "DOCKET_KERNEL_WEB",
                "DOCKET_KERNEL_WORKSPACE",
            ]
            .contains(&name);
            let value = match &k["value"] {
                Value::Null => k["state"].clone(),
                value => value.clone(),
            };
            shown.then(|| (name.to_string(), value))
        })
        .collect();
    let safety_settings: Map<String, Value> = fields
        .iter()
        .filter(|f| f["safety"] == true)
        .filter_map(|f| Some((f["name"].as_str()?.to_string(), f["value"].clone())))
        .collect();
    let safety = json!({
        "settings": safety_settings,
        "kernel": safety_kernel,
        "records_sealed": when(kernel_on, (!trimmed(env, "DOCKET_KERNEL_KEY_CMD").is_empty()).into()),
        "model_leaves_machine": !local,
    });
    let closest =
        closest.map(|(name, differences)| json!({"name": name, "differences": differences}));
    let mut report = json!({
        "schema": tables.schema, "precedence": tables.precedence,
        "profile": {"matches": matches, "closest": closest},
        "execution_path": execution_path(&v, env, kernel_on), "models": models, "provider": provider_report,
        "settings": fields, "kernel": kvars, "related": related, "safety": safety, "ledger": ledger,
        "diagnostics": diagnostics,
    });
    if native_answers(env) {
        // Said on each such setting too, so that a value shown is not taken for a value in use.
        for field in report["settings"].as_array_mut().into_iter().flatten() {
            if field["name"]
                .as_str()
                .is_some_and(|n| IGNORED_BY_NATIVE.contains(&n))
            {
                field["applies"] = false.into();
            }
        }
        report["native_answers"] =
            json!({"values": native_values(env), "ignored_settings": IGNORED_BY_NATIVE});
    }
    Ok(report)
}
