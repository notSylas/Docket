//! What differs between kinds of model server: how a chat request is written, how its reply is read, and how installed
//! models are listed and described. The transport, endpoint policy, generation counter, cap, retries and cancellation
//! are the same for all of them and are not here. A further kind of server implements [`Backend`], is returned by
//! [`backend`] and is accepted by [`super::Endpoint::from_vars`]; callers do not change. Embeddings are not yet part of
//! this and speak Ollama's `/api/embed`.

use crate::kernel::Reply;
use serde_json::{json, Value};

/// One chat call, in no server's words.
pub struct ChatRequest<'a> {
    pub model: &'a str,
    /// `[{"role", "content"}]`.
    pub messages: Value,
    /// A JSON schema the reply must follow.
    pub schema: Option<Value>,
    /// See [`super::models::Thinking::request`].
    pub think: Value,
    pub keep_alive: String,
    pub temperature: f64,
    pub seed: u64,
    pub num_ctx: u32,
    pub num_predict: u32,
}

/// An installed model.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Listed {
    pub name: String,
    pub size_bytes: u64,
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Description {
    pub family: String,
    pub parameters: String,
    pub quantization: String,
    pub context_length: Option<u64>,
    /// `completion`, `tools`, `thinking`, `vision`, `embedding`.
    pub capabilities: Vec<String>,
}

impl Description {
    pub fn has(&self, capability: &str) -> bool {
        self.capabilities.iter().any(|c| c == capability)
    }
}

pub trait Backend: Send + Sync {
    fn kind(&self) -> &'static str;
    fn chat_path(&self) -> &'static str;
    fn chat_body(&self, request: ChatRequest<'_>) -> Value;
    /// Ask for the reply of `body` piece by piece.
    fn stream(&self, body: &mut Value);
    /// The reply in the body of a successful chat call. `None`: it is not one.
    fn parse_reply(&self, body: &Value) -> Option<Reply>;
    /// The text one line of a streamed reply adds, and whether it is the last line.
    fn parse_piece<'a>(&self, line: &'a Value) -> (Option<&'a str>, bool);
    /// The whole body a streamed reply amounts to, for [`Backend::parse_reply`].
    fn joined(&self, text: String, last: &Value) -> Value;
    /// The `GET` path that lists installed models.
    fn list_path(&self) -> &'static str;
    fn parse_list(&self, body: &Value) -> Option<Vec<Listed>>;
    /// The path and body of the `POST` that describes one model.
    fn describe_request(&self, model: &str) -> (&'static str, String);
    fn parse_description(&self, body: &Value) -> Option<Description>;
}

/// The backend in use. Ollama is the only one the native path speaks.
pub fn backend() -> &'static dyn Backend {
    &Ollama
}

pub struct Ollama;

impl Backend for Ollama {
    fn kind(&self) -> &'static str {
        "ollama"
    }

    fn chat_path(&self) -> &'static str {
        "/api/chat"
    }

    fn chat_body(&self, r: ChatRequest<'_>) -> Value {
        let mut body = json!({"model": r.model, "messages": r.messages, "stream": false, "think": r.think, "keep_alive": r.keep_alive,
                              "options": {"temperature": r.temperature, "seed": r.seed, "num_ctx": r.num_ctx, "num_predict": r.num_predict}});
        if let Some(schema) = r.schema {
            body["format"] = schema;
        }
        body
    }

    fn stream(&self, body: &mut Value) {
        body["stream"] = json!(true);
    }

    fn parse_reply(&self, body: &Value) -> Option<Reply> {
        Some(Reply {
            text: body["message"]["content"].as_str()?.trim().to_string(),
            truncated: body["done_reason"] == "length",
            prompt_tokens: body["prompt_eval_count"].as_u64(),
            output_tokens: body["eval_count"].as_u64(),
        })
    }

    fn parse_piece<'a>(&self, line: &'a Value) -> (Option<&'a str>, bool) {
        (line["message"]["content"].as_str(), line["done"] == true)
    }

    fn joined(&self, text: String, last: &Value) -> Value {
        let mut body = json!({"message": {"content": text}});
        for k in ["done_reason", "prompt_eval_count", "eval_count"] {
            body[k] = last[k].clone();
        }
        body
    }

    fn list_path(&self) -> &'static str {
        "/api/tags"
    }

    fn parse_list(&self, body: &Value) -> Option<Vec<Listed>> {
        Some(
            body["models"]
                .as_array()?
                .iter()
                .filter_map(|m| {
                    Some(Listed {
                        name: m["name"].as_str().or_else(|| m["model"].as_str())?.into(),
                        size_bytes: m["size"].as_u64().unwrap_or(0),
                    })
                })
                .collect(),
        )
    }

    fn describe_request(&self, model: &str) -> (&'static str, String) {
        ("/api/show", json!({ "model": model }).to_string())
    }

    fn parse_description(&self, body: &Value) -> Option<Description> {
        // A server too old to report capabilities has not described the model.
        let capabilities = body["capabilities"].as_array()?;
        let text = |v: &Value| v.as_str().unwrap_or("").to_string();
        Some(Description {
            family: text(&body["details"]["family"]),
            parameters: text(&body["details"]["parameter_size"]),
            quantization: text(&body["details"]["quantization_level"]),
            context_length: body["model_info"].as_object().and_then(|info| {
                info.iter()
                    .find(|(k, _)| k.ends_with(".context_length"))
                    .and_then(|(_, v)| v.as_u64())
            }),
            capabilities: capabilities
                .iter()
                .filter_map(|c| c.as_str().map(String::from))
                .collect(),
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ollama_decodes_installed_models_and_server_capabilities() {
        let listed = backend()
            .parse_list(&json!({"models": [{"name": "renamed", "size": 42}]}))
            .unwrap();
        assert_eq!(
            listed,
            vec![Listed {
                name: "renamed".into(),
                size_bytes: 42
            }]
        );
        let d = backend().parse_description(&json!({
            "capabilities": ["completion", "thinking", "vision"],
            "details": {"family": "gptoss", "parameter_size": "20B", "quantization_level": "Q4_K_M"},
            "model_info": {"gptoss.context_length": 131072}
        })).unwrap();
        assert_eq!(d.family, "gptoss");
        assert_eq!(d.parameters, "20B");
        assert_eq!(d.quantization, "Q4_K_M");
        assert_eq!(d.context_length, Some(131072));
        assert!(d.has("thinking") && d.has("vision"));
        assert!(backend()
            .parse_description(&json!({"details": {"family": "gptoss"}}))
            .is_none());
    }
}
