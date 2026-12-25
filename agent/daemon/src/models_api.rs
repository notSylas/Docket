//! `GET /v1/models`: the model server the service uses, what is configured, and what is installed there. Lists and
//! describes only; nothing is loaded or generated, and no token or credential is ever part of the reply.

use crate::inference::backend::{backend, Listed};
use crate::inference::models::{self, Setting, Thinking};
use crate::inference::{http_status, Endpoint, Fault};
use futures_util::{stream, StreamExt};
use serde::Serialize;
use std::time::Duration;

const LIST_TIMEOUT: Duration = Duration::from_secs(5);

#[derive(Debug, Serialize)]
pub struct Models {
    provider: &'static str,
    endpoint: String,
    remote: bool,
    reachable: bool,
    error: Option<String>,
    current: Current,
    models: Vec<Model>,
}

#[derive(Debug, Serialize)]
struct Current {
    model: String,
    embed_model: String,
    reasoning: &'static str,
}

#[derive(Debug, Serialize)]
struct Model {
    name: String,
    size_bytes: u64,
    family: String,
    parameters: String,
    quantization: String,
    context_length: Option<u64>,
    capabilities: Vec<String>,
    reasoning_levels: &'static [&'static str],
    can_answer: bool,
}

async fn installed(server: &Endpoint) -> Result<Vec<Listed>, String> {
    let reply = tokio::time::timeout(LIST_TIMEOUT, server.get(backend().list_path(), 4 << 20))
        .await
        .map_err(|_| "The model server did not answer in time.".to_string())?
        .map_err(|fault: Fault| sentence(fault.reason()))?;
    let unreadable = || "The model server did not send a list of models.".to_string();
    if http_status(&reply) != Some(200) {
        return Err(unreadable());
    }
    crate::kernel::body_of(&reply)
        .and_then(|body| serde_json::from_slice(&body).ok())
        .and_then(|body| backend().parse_list(&body))
        .ok_or_else(unreadable)
}

fn sentence(reason: &str) -> String {
    let mut chars = reason.chars();
    let first = chars.next().map(|c| c.to_ascii_uppercase());
    first.into_iter().chain(chars).chain(['.']).collect()
}

/// The reply, from the settings `var` yields (set and not blank).
pub async fn report(var: impl Fn(&str) -> Option<String>) -> Models {
    let mut out = Models {
        provider: backend().kind(),
        endpoint: String::new(),
        remote: false,
        reachable: false,
        error: None,
        current: Current {
            model: models::answer_model(&var),
            embed_model: models::embed_model(&var),
            reasoning: Setting::parse(&var(models::REASONING).unwrap_or_default()).name(),
        },
        models: Vec::new(),
    };
    let server = match Endpoint::from_vars(&var) {
        Ok(server) => server,
        // The policy's own sentence, which repeats no token and no address with credentials.
        Err(refused) => {
            out.error = Some(refused);
            return out;
        }
    };
    out.endpoint = server.label();
    out.remote = !server.is_loopback();
    let listed = match installed(&server).await {
        Ok(listed) => listed,
        Err(e) => {
            out.error = Some(e);
            return out;
        }
    };
    out.reachable = true;
    // Keep the server's ordering and list every installed model, with bounded concurrent metadata requests.
    out.models = stream::iter(listed)
        .map(|Listed { name, size_bytes }| {
            let server = &server;
            async move {
                let described = models::describe(server, &name).await;
                let reasoning_levels = described
                    .as_ref()
                    .map_or(&[][..], |d| Thinking::of(&name, Some(d)).choices());
                let d = described.unwrap_or_default();
                Model {
                    can_answer: d.capabilities.is_empty() || d.has("completion"),
                    name,
                    size_bytes,
                    family: d.family,
                    parameters: d.parameters,
                    quantization: d.quantization,
                    context_length: d.context_length,
                    capabilities: d.capabilities,
                    reasoning_levels,
                }
            }
        })
        .buffered(8)
        .collect()
        .await;
    out
}

/// [`report`] from this process, whose settings hold what `provider.env` said when it started.
pub async fn from_env() -> Models {
    report(|name| std::env::var(name).ok().filter(|v| !v.trim().is_empty())).await
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::{json, Value};
    use tokio::io::{AsyncReadExt, AsyncWriteExt};

    /// A stand-in server: two installed models, one of which only embeds.
    async fn server() -> std::net::SocketAddr {
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        tokio::spawn(async move {
            while let Ok((mut c, _)) = listener.accept().await {
                let mut raw = Vec::new();
                let mut buf = [0u8; 8192];
                loop {
                    let n = c.read(&mut buf).await.unwrap_or(0);
                    raw.extend_from_slice(&buf[..n]);
                    let whole = String::from_utf8_lossy(&raw)
                        .split_once("\r\n\r\n")
                        .is_some_and(|(head, body)| {
                            let length = head
                                .to_ascii_lowercase()
                                .lines()
                                .find_map(|line| {
                                    line.strip_prefix("content-length:").map(str::trim)
                                })
                                .and_then(|v| v.parse::<usize>().ok())
                                .unwrap_or(0);
                            body.len() >= length
                        });
                    if n == 0 || whole {
                        break;
                    }
                }
                let asked = String::from_utf8_lossy(&raw).into_owned();
                let body = if asked.starts_with("GET /api/tags ") {
                    json!({"models": [{"name": "a:1", "size": 7}, {"name": "e:1", "size": 3}]})
                } else if asked.contains("a:1") {
                    json!({"capabilities": ["completion", "thinking"],
                           "details": {"family": "gptoss", "parameter_size": "20B", "quantization_level": "Q4"},
                           "model_info": {"gptoss.context_length": 131072}})
                } else {
                    json!({"capabilities": ["embedding"], "details": {"family": "bert"}})
                }
                .to_string();
                let reply = format!(
                    "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                    body.len()
                );
                let _ = c.write_all(reply.as_bytes()).await;
            }
        });
        addr
    }

    #[tokio::test]
    async fn refused_configuration_never_echoes_credentials() {
        let got = report(|name| {
            (name == "OLLAMA_HOST")
                .then(|| "https://user:secret@models.example.test/private?token=hidden".into())
        })
        .await;
        let encoded = serde_json::to_string(&got).unwrap();
        for secret in ["user", "secret", "private", "hidden"] {
            assert!(!encoded.contains(secret), "{encoded}");
        }
        assert!(!got.reachable && got.models.is_empty());
    }

    #[tokio::test]
    async fn installed_models_are_listed_with_what_they_can_do() {
        let host = server().await.to_string();
        let got = report(|name| match name {
            "DOCKET_INFERENCE_HOST" => Some(host.clone()),
            "DOCKET_GEN_MODEL" => Some("a:1".into()),
            "DOCKET_REASONING" => Some("HIGH".into()),
            _ => None,
        })
        .await;
        let got = serde_json::to_value(got).unwrap();
        assert_eq!(got["endpoint"], host);
        assert_eq!(
            (&got["remote"], &got["reachable"]),
            (&json!(false), &json!(true))
        );
        assert_eq!(got["error"], Value::Null);
        assert_eq!(got["current"]["model"], "a:1");
        assert_eq!(got["current"]["reasoning"], "high");
        assert_eq!(
            got["models"][0],
            json!({"name": "a:1", "size_bytes": 7, "family": "gptoss", "parameters": "20B", "quantization": "Q4",
                   "context_length": 131072, "capabilities": ["completion", "thinking"],
                   "reasoning_levels": ["low", "medium", "high"], "can_answer": true})
        );
        assert_eq!(got["models"][1]["can_answer"], false);
        assert_eq!(got["models"][1]["reasoning_levels"], json!([]));
    }

    #[tokio::test]
    async fn an_unreachable_or_refused_server_is_said_plainly() {
        let free = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let host = free.local_addr().unwrap().to_string();
        drop(free);
        for host in [host.as_str(), "10.0.0.9:11434"] {
            let got = report(|name| (name == "OLLAMA_HOST").then(|| host.to_string())).await;
            assert!(!got.reachable && got.models.is_empty());
            assert!(got.error.is_some());
        }
    }
}
