//! The configured models: the one place that names the defaults, what the server says an installed model can do, and
//! how `DOCKET_REASONING` is put into a request. No other code asks what a model is called.

use super::backend::{backend, Description};
use super::{http_status, Endpoint};
use std::collections::HashMap;
use std::sync::{Mutex, PoisonError};
use std::time::Duration;

/// The answer model when `DOCKET_GEN_MODEL` names none: document answers and the conversation planner.
pub const DEFAULT_GEN_MODEL: &str = "qwen3.5:9b-q4_K_M";
/// The search model when `DOCKET_EMBED_MODEL` names none.
pub const DEFAULT_EMBED_MODEL: &str = "qwen3-embedding:0.6b";
pub const REASONING: &str = "DOCKET_REASONING";

fn chosen(var: &impl Fn(&str) -> Option<String>, name: &str) -> Option<String> {
    var(name)
        .map(|v| v.trim().to_string())
        .filter(|v| !v.is_empty())
}

pub fn answer_model(var: &impl Fn(&str) -> Option<String>) -> String {
    chosen(var, "DOCKET_GEN_MODEL").unwrap_or_else(|| DEFAULT_GEN_MODEL.into())
}

pub fn embed_model(var: &impl Fn(&str) -> Option<String>) -> String {
    chosen(var, "DOCKET_EMBED_MODEL").unwrap_or_else(|| DEFAULT_EMBED_MODEL.into())
}

/// The conversation planner's model: the answer model, unless `DOCKET_KERNEL_MODEL` names another.
pub fn planner_model(var: &impl Fn(&str) -> Option<String>) -> String {
    chosen(var, "DOCKET_KERNEL_MODEL").unwrap_or_else(|| answer_model(var))
}

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub enum Setting {
    #[default]
    Auto,
    Off,
    Low,
    Medium,
    High,
}

impl Setting {
    /// Anything unrecognised is `auto`, which asks for the least reasoning the model allows.
    pub fn parse(value: &str) -> Self {
        match value.trim().to_ascii_lowercase().as_str() {
            "off" => Self::Off,
            "low" => Self::Low,
            "medium" => Self::Medium,
            "high" => Self::High,
            _ => Self::Auto,
        }
    }

    pub fn name(self) -> &'static str {
        match self {
            Self::Auto => "auto",
            Self::Off => "off",
            Self::Low => "low",
            Self::Medium => "medium",
            Self::High => "high",
        }
    }

    pub fn from_env() -> Self {
        Self::parse(&std::env::var(REASONING).unwrap_or_default())
    }
}

/// How a model's reasoning is set.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Thinking {
    /// Takes `low|medium|high` and cannot be switched off.
    Levels,
    /// Off or on.
    Switch,
    None,
}

impl Thinking {
    /// `/api/show` says whether a model reasons, not how that is set: this table does, by the family it reports. When
    /// the server could not describe the model, its name is all there is.
    pub fn of(model: &str, described: Option<&Description>) -> Self {
        match described {
            Some(d) if !d.has("thinking") => Self::None,
            Some(d) if matches!(d.family.as_str(), "gptoss" | "gpt-oss") => Self::Levels,
            Some(_) => Self::Switch,
            None if model.starts_with("gpt-oss") => Self::Levels,
            None => Self::Switch,
        }
    }

    /// The choices to offer.
    pub fn choices(self) -> &'static [&'static str] {
        match self {
            Self::Levels => &["low", "medium", "high"],
            Self::Switch => &["off", "high"],
            Self::None => &[],
        }
    }

    /// The `think` value of a request, and the tokens of output room reasoning needs beside the answer.
    pub fn request(self, setting: Setting) -> (serde_json::Value, u32) {
        match (self, setting) {
            (Self::Levels, Setting::Medium) => ("medium".into(), 2400),
            (Self::Levels, Setting::High) => ("high".into(), 3600),
            (Self::Levels, _) => ("low".into(), 1200),
            (Self::Switch, Setting::Low | Setting::Medium | Setting::High) => (true.into(), 3600),
            _ => (false.into(), 0),
        }
    }
}

type Known = HashMap<(String, String), Option<Description>>;
static DESCRIBED: Mutex<Option<Known>> = Mutex::new(None);
const DESCRIBE_TIMEOUT: Duration = Duration::from_secs(5);

/// What the server says about an installed model, asked once per server and model. Not a generation: it is neither
/// counted nor repeated. `None` when the server does not say; a server that could not be reached is asked again.
pub async fn describe(server: &Endpoint, model: &str) -> Option<Description> {
    let key = (server.description_key(), model.to_string());
    let known = DESCRIBED
        .lock()
        .unwrap_or_else(PoisonError::into_inner)
        .get_or_insert_default()
        .get(&key)
        .cloned();
    if let Some(known) = known {
        return known;
    }
    let (path, body) = backend().describe_request(model);
    let asked = server.post_quiet(path, &body, 4 << 20);
    let raw = tokio::time::timeout(DESCRIBE_TIMEOUT, asked)
        .await
        .ok()?
        .ok()?;
    let status = http_status(&raw)?;
    if status >= 500 || matches!(status, 408 | 429) {
        return None;
    }
    let described = crate::kernel::body_of(&raw)
        .and_then(|body| serde_json::from_slice(&body).ok())
        .and_then(|body| backend().parse_description(&body));
    DESCRIBED
        .lock()
        .unwrap_or_else(PoisonError::into_inner)
        .get_or_insert_default()
        .insert(key, described.clone());
    described
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn described(family: &str, capabilities: &[&str]) -> Description {
        Description {
            family: family.into(),
            capabilities: capabilities.iter().map(|c| c.to_string()).collect(),
            ..Default::default()
        }
    }

    #[test]
    fn reasoning_follows_what_the_server_says_and_falls_back_on_the_name() {
        let levels = described("gpt-oss", &["completion", "thinking"]);
        let switch = described("qwen3", &["completion", "thinking"]);
        let plain = described("llama", &["completion"]);
        assert_eq!(Thinking::of("renamed", Some(&levels)), Thinking::Levels);
        assert_eq!(Thinking::of("gpt-oss:20b", Some(&switch)), Thinking::Switch);
        assert_eq!(Thinking::of("gpt-oss:20b", Some(&plain)), Thinking::None);
        assert_eq!(Thinking::of("gpt-oss:20b", None), Thinking::Levels);
        assert_eq!(Thinking::of("qwen3:14b", None), Thinking::Switch);
    }

    #[test]
    fn each_setting_is_put_into_the_request_with_its_room() {
        use Setting::*;
        let all = [Auto, Off, Low, Medium, High];
        let asked = |t: Thinking| all.map(|s| t.request(s));
        assert_eq!(
            asked(Thinking::Levels),
            [
                (json!("low"), 1200),
                (json!("low"), 1200),
                (json!("low"), 1200),
                (json!("medium"), 2400),
                (json!("high"), 3600)
            ]
        );
        let off = (json!(false), 0);
        let on = (json!(true), 3600);
        assert_eq!(
            asked(Thinking::Switch),
            [off.clone(), off.clone(), on.clone(), on.clone(), on]
        );
        assert!(asked(Thinking::None).iter().all(|got| *got == off));
    }

    #[test]
    fn the_planner_uses_the_answer_model_unless_it_is_overridden() {
        let with = |pairs: &'static [(&str, &str)]| {
            planner_model(&|name: &str| {
                pairs
                    .iter()
                    .find(|(n, _)| *n == name)
                    .map(|(_, v)| v.to_string())
            })
        };
        assert_eq!(with(&[]), DEFAULT_GEN_MODEL);
        assert_eq!(with(&[("DOCKET_GEN_MODEL", " a:1 ")]), "a:1");
        assert_eq!(
            with(&[("DOCKET_GEN_MODEL", "a:1"), ("DOCKET_KERNEL_MODEL", "b:2")]),
            "b:2"
        );
    }

    /// The Python settings report their own defaults; this keeps the two from drifting apart.
    #[test]
    fn the_reported_defaults_are_the_same_ones() {
        let tables: serde_json::Value =
            serde_json::from_str(include_str!("../effective_config/tables.json")).unwrap();
        let default = |name: &str| {
            tables["settings"]
                .as_array()
                .unwrap()
                .iter()
                .find(|s| s["name"] == name)
                .unwrap()["default"]
                .clone()
        };
        assert_eq!(default("gen_model"), DEFAULT_GEN_MODEL);
        assert_eq!(default("embed_model"), DEFAULT_EMBED_MODEL);
    }
}
