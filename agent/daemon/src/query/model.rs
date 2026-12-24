//! `ModelProvider` over the daemon's own Ollama clients (`kernel::Model` for generation, counted before it is sent, and
//! `kernel::embed::Embedder`). The endpoint is loopback only, as the daemon's model calls are.

use crate::kernel::embed::Embedder;
use crate::kernel::{Model, Retry};
use crate::worker::CancelToken;
use docket_core::query::{Generation, ModelProvider, Pending, QueryError};
use serde_json::json;
use std::net::SocketAddr;
use std::path::PathBuf;
use std::time::Duration;

/// As `embed_query_instruct` in the Python settings (default off): documents are never wrapped.
const INSTRUCTION: &str = "Given a question, retrieve relevant passages that answer the question";

pub struct OllamaProvider {
    model: Model,
    embedder: Embedder,
    instruct: bool,
}

impl OllamaProvider {
    /// `DOCKET_QUERY_MODEL_ADDR` (else `DOCKET_KERNEL_MODEL_ADDR`, else Ollama's port), `DOCKET_GEN_MODEL`,
    /// `DOCKET_EMBED_MODEL`, and the shared generation counter `ALPHA_GEN_LOG` / `ALPHA_GEN_CAP`.
    pub fn from_env() -> Result<Self, String> {
        Self::from_vars(|name| std::env::var(name).ok().filter(|v| !v.trim().is_empty()))
    }

    pub fn from_vars(var: impl Fn(&str) -> Option<String>) -> Result<Self, String> {
        let addr: SocketAddr = var("DOCKET_QUERY_MODEL_ADDR")
            .or_else(|| var("DOCKET_KERNEL_MODEL_ADDR"))
            .unwrap_or_else(|| "127.0.0.1:11434".into())
            .parse()
            .map_err(|_| "DOCKET_QUERY_MODEL_ADDR must be an ip:port")?;
        if !addr.ip().is_loopback() {
            return Err("DOCKET_QUERY_MODEL_ADDR must be a loopback address".into());
        }
        let gen_cap = match var("ALPHA_GEN_CAP") {
            Some(v) => Some(v.parse().map_err(|_| "ALPHA_GEN_CAP must be a number")?),
            None => None,
        };
        Ok(Self {
            model: Model {
                addr,
                name: var("DOCKET_GEN_MODEL").unwrap_or_else(|| "qwen3:14b".into()),
                gen_log: var("ALPHA_GEN_LOG").map(PathBuf::from),
                gen_cap,
                timeout: Duration::from_secs(240),
                retry: Retry::default(),
            },
            embedder: Embedder {
                addr,
                name: var("DOCKET_EMBED_MODEL").unwrap_or_else(|| "qwen3-embedding:0.6b".into()),
            },
            instruct: var("DOCKET_EMBED_QUERY_INSTRUCT")
                .is_some_and(|v| matches!(v.as_str(), "1" | "true" | "yes" | "on")),
        })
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
            self.embedder
                .embed(&[text])
                .await
                .and_then(|mut v| v.pop())
                .ok_or_else(|| QueryError::Model("the embedding model did not answer".into()))
        })
    }

    fn generate<'a>(&'a self, request: &'a Generation) -> Pending<'a, String> {
        Box::pin(async move {
            let messages = json!([
                {"role": "system", "content": request.system},
                {"role": "user", "content": request.prompt},
            ]);
            // The caller cancels by dropping this future, which closes the connection.
            self.model
                .chat(
                    messages,
                    request.schema.clone(),
                    request.max_tokens,
                    &CancelToken::new(),
                )
                .await
                .map_err(|e| QueryError::Model(format!("{e:?}")))
        })
    }
}
