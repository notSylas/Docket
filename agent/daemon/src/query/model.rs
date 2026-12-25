//! `ModelProvider` over Ollama at the endpoint `crate::inference` accepts: this machine by default, a remote server only
//! when opted in. Generation is counted and repeated by `kernel::Model`, exactly as the daemon's other model calls are.

use crate::inference::{Endpoint, Fault};
use crate::kernel::embed::Embedder;
use crate::kernel::{Model, Retry};
use crate::worker::CancelToken;
use docket_core::query::{Generation, ModelProvider, Pending, QueryError};
use serde_json::json;
use std::collections::VecDeque;
use std::path::PathBuf;
use std::sync::Mutex;
use std::time::Duration;

/// `QUERY_INSTRUCTION` of the Python gateway (`embed_query_instruct`, default off); documents are never wrapped.
const INSTRUCTION: &str = "Given a question, retrieve the passages that answer it";
const EMBED_TIMEOUT: Duration = Duration::from_secs(20);
/// Question vectors kept, in memory only, so that the same text is not sent for embedding twice.
const REMEMBERED: usize = 64;

pub struct OllamaProvider {
    endpoint: Endpoint,
    model: Model,
    embed_model: String,
    instruct: bool,
    /// Newest last.
    vectors: Mutex<VecDeque<(String, Vec<f32>)>>,
}

/// A model id from the settings, refusing placeholders as the Python settings do.
fn model_id(value: Option<String>, default: &str, name: &str) -> Result<String, String> {
    let Some(value) = value else {
        return Ok(default.into());
    };
    let value = value.trim();
    let placeholder = ["null", "none", "nil", "undefined", "nan"];
    if value.chars().any(char::is_whitespace) || placeholder.contains(&&*value.to_lowercase()) {
        return Err(format!("{name} is not a model id"));
    }
    Ok(value.to_string())
}

impl OllamaProvider {
    /// The endpoint settings of `crate::inference`, `DOCKET_GEN_MODEL`, `DOCKET_EMBED_MODEL`,
    /// `DOCKET_INFERENCE_RETRIES`, `DOCKET_INFERENCE_RETRY_BACKOFF_SECONDS`, and the shared generation counter
    /// `ALPHA_GEN_LOG` / `ALPHA_GEN_CAP`. `DOCKET_REWRITE_MODEL` other than the generation model is refused.
    pub fn from_env() -> Result<Self, String> {
        Self::from_vars(|name| std::env::var(name).ok().filter(|v| !v.trim().is_empty()))
    }

    pub fn from_vars(var: impl Fn(&str) -> Option<String>) -> Result<Self, String> {
        let endpoint = Endpoint::from_vars(&var)?;
        if let Some(warning) = endpoint.leaves_machine() {
            tracing::warn!(target: "docketd", "{warning}");
        }
        Self::with_endpoint(endpoint, var)
    }

    pub(crate) fn with_endpoint(
        endpoint: Endpoint,
        var: impl Fn(&str) -> Option<String>,
    ) -> Result<Self, String> {
        let gen_cap = match var("ALPHA_GEN_CAP") {
            Some(v) => Some(
                v.trim()
                    .parse()
                    .map_err(|_| "ALPHA_GEN_CAP must be a number")?,
            ),
            None => None,
        };
        let repeats: u32 = match var("DOCKET_INFERENCE_RETRIES") {
            Some(v) => v
                .trim()
                .parse()
                .map_err(|_| "DOCKET_INFERENCE_RETRIES must be a number")?,
            None => 2,
        };
        let pause = match var("DOCKET_INFERENCE_RETRY_BACKOFF_SECONDS") {
            Some(v) => v
                .trim()
                .parse()
                .ok()
                .and_then(|s| Duration::try_from_secs_f64(s).ok())
                .ok_or("DOCKET_INFERENCE_RETRY_BACKOFF_SECONDS must be a number of seconds")?,
            None => Duration::from_millis(500),
        };
        let gen_model = model_id(var("DOCKET_GEN_MODEL"), "qwen3:14b", "DOCKET_GEN_MODEL")?;
        // Every native generation, the follow-up rewrite included, goes to the one generation model.
        if var("DOCKET_REWRITE_MODEL").is_some_and(|m| m.trim() != gen_model) {
            return Err(
                "DOCKET_REWRITE_MODEL: native questions use DOCKET_GEN_MODEL for every generation"
                    .into(),
            );
        }
        if var("DOCKET_REWRITE_ENABLED").is_some_and(|v| crate::inference::boolean(&v).is_none()) {
            return Err("DOCKET_REWRITE_ENABLED must be true or false".into());
        }
        Ok(Self {
            endpoint,
            model: Model {
                // Unused: requests go through `endpoint`.
                addr: ([127, 0, 0, 1], 0).into(),
                name: gen_model,
                gen_log: var("ALPHA_GEN_LOG").map(PathBuf::from),
                gen_cap,
                timeout: Duration::from_secs(240),
                retry: Retry {
                    repeats: repeats.min(4),
                    first_pause: pause,
                },
                temperature: 0.0,
                seed: 7,
            },
            embed_model: model_id(
                var("DOCKET_EMBED_MODEL"),
                "qwen3-embedding:0.6b",
                "DOCKET_EMBED_MODEL",
            )?,
            instruct: var("DOCKET_EMBED_QUERY_INSTRUCT")
                .is_some_and(|v| matches!(v.as_str(), "1" | "true" | "yes" | "on")),
            vectors: Mutex::new(VecDeque::new()),
        })
    }

    fn remembered(&self) -> std::sync::MutexGuard<'_, VecDeque<(String, Vec<f32>)>> {
        self.vectors.lock().unwrap_or_else(|p| p.into_inner())
    }

    async fn request_vector(&self, text: &str) -> Result<Vec<f32>, QueryError> {
        let body = json!({"model": self.embed_model, "input": [text], "keep_alive": "10m"});
        let body = body.to_string();
        let call = self.endpoint.post("/api/embed", &body, 8 << 20);
        let raw = tokio::time::timeout(EMBED_TIMEOUT, call)
            .await
            .map_err(|_| QueryError::Model("the embedding model did not answer in time".into()))?
            .map_err(|fault| QueryError::Model(fault.reason().into()))?;
        Embedder::vectors(&raw, 1)
            .and_then(|mut v| v.pop())
            .ok_or_else(|| QueryError::Model("the embedding model did not answer".into()))
    }
}

impl ModelProvider for OllamaProvider {
    fn embed<'a>(&'a self, text: &'a str) -> Pending<'a, Vec<f32>> {
        Box::pin(async move {
            let text = if self.instruct {
                format!("Instruct: {INSTRUCTION}\nQuery: {text}")
            } else {
                text.to_string()
            };
            let known = self
                .remembered()
                .iter()
                .find(|(t, _)| *t == text)
                .map(|(_, v)| v.clone());
            if let Some(vector) = known {
                return Ok(vector);
            }
            let vector = self.request_vector(&text).await?;
            let mut kept = self.remembered();
            if kept.len() >= REMEMBERED {
                kept.pop_front();
            }
            kept.push_back((text, vector.clone()));
            Ok(vector)
        })
    }

    fn generate<'a>(&'a self, request: &'a Generation) -> Pending<'a, String> {
        Box::pin(async move {
            let messages = json!([
                {"role": "system", "content": request.system},
                {"role": "user", "content": request.prompt},
            ]);
            let fault: Mutex<Option<Fault>> = Mutex::new(None);
            // The caller cancels by dropping this future, which closes the connection.
            let reply = self
                .model
                .chat_over(
                    messages,
                    request.schema.clone(),
                    request.max_tokens,
                    &CancelToken::new(),
                    |body| {
                        let fault = &fault;
                        async move {
                            self.endpoint
                                .post("/api/chat", &body, 4 << 20)
                                .await
                                .map_err(|f| {
                                    *fault.lock().unwrap_or_else(|p| p.into_inner()) = Some(f);
                                    f.transient()
                                })
                        }
                    },
                )
                .await;
            reply.map_err(|e| {
                let fault = fault.into_inner().unwrap_or_else(|p| p.into_inner());
                QueryError::Model(match fault {
                    Some(f) => format!("{e:?}: {}", f.reason()),
                    None => format!("{e:?}"),
                })
            })
        })
    }
}
