//! `ModelProvider` over Ollama at the endpoint `crate::inference` accepts: this machine by default, a remote server only
//! when opted in. Generation is counted and repeated by `kernel::Model`, exactly as the daemon's other model calls are.

use super::turn;
use crate::inference::backend::backend;
use crate::inference::models::{DEFAULT_EMBED_MODEL, DEFAULT_GEN_MODEL};
use crate::inference::{Endpoint, Fault};
use crate::kernel::embed::Embedder;
use crate::kernel::{Model, Retry};
use crate::worker::CancelToken;
use docket_core::query::{Generation, ModelProvider, Pending, QueryError};
use serde_json::json;
use std::collections::VecDeque;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;
use std::time::{Duration, Instant};

/// `QUERY_INSTRUCTION` of the Python gateway (`embed_query_instruct`, default off); documents are never wrapped.
const INSTRUCTION: &str = "Given a question, retrieve the passages that answer it";
const EMBED_TIMEOUT: Duration = Duration::from_secs(20);
/// The first embedding, and the first after the model has been let go, includes loading it.
const EMBED_LOAD_TIMEOUT: Duration = Duration::from_secs(120);
/// How long the server is asked to keep the embedding model (`keep_alive` below).
const EMBED_KEPT: Duration = Duration::from_secs(600);
/// Replies this short are choices and rewrites, not answers.
const SHORT_REPLY_TOKENS: u32 = 128;
/// Question vectors kept, in memory only, so that the same text is not sent for embedding twice.
const REMEMBERED: usize = 64;

pub struct OllamaProvider {
    endpoint: Endpoint,
    model: Model,
    embed_model: String,
    instruct: bool,
    embedded_at: Mutex<Option<Instant>>,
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
        let gen_model = model_id(
            var("DOCKET_GEN_MODEL"),
            DEFAULT_GEN_MODEL,
            "DOCKET_GEN_MODEL",
        )?;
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
            model: Model {
                // What the model can do is asked of the same server.
                via: Some(endpoint.clone()),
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
                DEFAULT_EMBED_MODEL,
                "DOCKET_EMBED_MODEL",
            )?,
            endpoint,
            instruct: var("DOCKET_EMBED_QUERY_INSTRUCT")
                .is_some_and(|v| matches!(v.as_str(), "1" | "true" | "yes" | "on")),
            embedded_at: Mutex::new(None),
            vectors: Mutex::new(VecDeque::new()),
        })
    }

    pub fn embed_model(&self) -> &str {
        &self.embed_model
    }

    fn embed_timeout(&self) -> Duration {
        let warm = self
            .embedded_at
            .lock()
            .unwrap_or_else(|p| p.into_inner())
            .is_some_and(|at| at.elapsed() < EMBED_KEPT);
        if warm {
            EMBED_TIMEOUT
        } else {
            EMBED_LOAD_TIMEOUT
        }
    }

    fn remembered(&self) -> std::sync::MutexGuard<'_, VecDeque<(String, Vec<f32>)>> {
        self.vectors.lock().unwrap_or_else(|p| p.into_inner())
    }

    async fn request_vector(&self, text: &str) -> Result<Vec<f32>, QueryError> {
        let body = json!({"model": self.embed_model, "input": [text], "keep_alive": crate::inference::embed_keep_alive()});
        let body = body.to_string();
        let call = self.endpoint.post("/api/embed", &body, 8 << 20);
        let raw = tokio::time::timeout(self.embed_timeout(), call)
            .await
            .map_err(|_| QueryError::Model("the embedding model did not answer in time".into()))?
            .map_err(|fault| QueryError::Model(fault.reason().into()))?;
        let vector = Embedder::vectors(&raw, 1)
            .and_then(|mut v| v.pop())
            .ok_or_else(|| QueryError::Model("the embedding model did not answer".into()))?;
        *self.embedded_at.lock().unwrap_or_else(|p| p.into_inner()) = Some(Instant::now());
        Ok(vector)
    }
}

/// Whether the server stopped the reply at its token limit. The field is matched unescaped, which text inside the
/// reply cannot produce.
fn stopped_at_limit(raw: &[u8]) -> bool {
    let needle = br#""done_reason":"length""#;
    raw.windows(needle.len()).any(|w| w == needle)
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
            let cut = AtomicBool::new(false);
            let started = Instant::now();
            // What the server counted: the words read and written.
            let counted = Mutex::new((None, None));
            // The caller cancels by dropping this future, which closes the connection.
            let reply = self
                .model
                .chat_over_full(
                    messages,
                    request.schema.clone(),
                    request.max_tokens,
                    &CancelToken::new(),
                    |body| {
                        let (fault, cut) = (&fault, &cut);
                        async move {
                            self.endpoint
                                .post(backend().chat_path(), &body, 4 << 20)
                                .await
                                .inspect(|raw| cut.store(stopped_at_limit(raw), Ordering::Relaxed))
                                .map_err(|f| {
                                    *fault.lock().unwrap_or_else(|p| p.into_inner()) = Some(f);
                                    f.transient()
                                })
                        }
                    },
                )
                .await;
            let reply = reply.map(|r| {
                *counted.lock().unwrap_or_else(|p| p.into_inner()) =
                    (r.prompt_tokens, r.output_tokens);
                r.text
            });
            let (prompt_tokens, output_tokens) =
                counted.into_inner().unwrap_or_else(|p| p.into_inner());
            let cut = cut.into_inner();
            if request.schema.is_none() && request.max_tokens > SHORT_REPLY_TOKENS {
                turn::note(|n| n.truncated = cut);
            }
            turn::trace("generation", || {
                json!({"system": request.system, "prompt": request.prompt, "reply": reply.as_ref().ok(),
                    "cut_at_limit": cut,
                    "prompt_tokens": prompt_tokens, "output_tokens": output_tokens, "seconds": started.elapsed().as_secs_f64()})
            });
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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn an_embedding_that_has_to_load_the_model_is_given_longer() {
        let provider = OllamaProvider::from_vars(|_| None).unwrap();
        assert_eq!(provider.embed_timeout(), EMBED_LOAD_TIMEOUT);
        *provider.embedded_at.lock().unwrap() = Some(Instant::now());
        assert_eq!(provider.embed_timeout(), EMBED_TIMEOUT);
    }

    #[test]
    fn a_reply_cut_at_its_limit_is_told_from_a_finished_one() {
        assert!(stopped_at_limit(
            br#"{"message":{"content":"a"},"done":true,"done_reason":"length"}"#
        ));
        assert!(!stopped_at_limit(
            br#"{"message":{"content":"\"done_reason\":\"length\""},"done_reason":"stop"}"#
        ));
    }
}
