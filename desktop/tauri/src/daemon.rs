//! The only way out of this process: fixed routes on the daemon's Unix socket. Every identifier that becomes part of a
//! request line is checked first, so nothing from the web view can add a header, a path or a second request.
use docket_proto::client::{self, HttpResponse};
use serde_json::{json, Value};
use std::io::{BufRead, BufReader};
use std::path::Path;
use std::time::Duration;

pub const SHORT: Duration = Duration::from_secs(20);
/// Longer than any turn the daemon allows.
const TURN: Duration = Duration::from_secs(600);
const MAX_TEXT: usize = 8000;

pub fn id(value: &str) -> Result<&str, String> {
    let ok = !value.is_empty() && value.len() <= 128 && value.chars().all(|c| c.is_ascii_alphanumeric() || matches!(c, '-' | '_' | '.' | ':')) && !value.contains("..");
    if ok { Ok(value) } else { Err("not a valid identifier".into()) }
}

fn send(socket: &Path, method: &str, path: &str, body: Option<&Value>, limit: Duration) -> Result<HttpResponse, String> {
    let text = body.map(Value::to_string);
    let headers: &[(&str, &str)] = if text.is_some() { &[("Content-Type", "application/json")] } else { &[] };
    client::request(socket, method, path, headers, text.as_deref().map(str::as_bytes), Some(limit)).map_err(|_| "Could not reach the assistant.".to_string())
}

/// One request, one JSON answer. A refusal is returned as the daemon's own sentence.
pub fn call(socket: &Path, method: &str, path: &str, body: Option<&Value>) -> Result<Value, String> {
    call_within(socket, method, path, body, SHORT)
}

/// The same for a request the daemon may take longer over.
pub fn call_within(socket: &Path, method: &str, path: &str, body: Option<&Value>, limit: Duration) -> Result<Value, String> {
    let response = send(socket, method, path, body, limit)?;
    let status = response.status;
    let text = response.text().map_err(|_| "The assistant's answer was cut off.".to_string())?;
    let value: Value = serde_json::from_str(&text).unwrap_or(Value::Null);
    if !(200..300).contains(&status) {
        return Err(value["error"]["message"].as_str().map(String::from).unwrap_or_else(|| format!("The assistant refused the request ({status}).")));
    }
    if value.is_null() {
        return Err("The assistant sent an unexpected answer.".into());
    }
    Ok(value)
}

/// `source` is `mail` when Gmail is named in the message box, and otherwise absent.
pub fn turn_body(text: &str, conversation: Option<&str>, request: &str, documents: &[String], source: Option<&str>) -> Result<Value, String> {
    let text = text.trim();
    if text.is_empty() || text.len() > MAX_TEXT {
        return Err("The request is empty or too long.".into());
    }
    if documents.len() > 50 {
        return Err("Too many documents chosen.".into());
    }
    let documents = documents.iter().map(|d| id(d)).collect::<Result<Vec<_>, _>>()?;
    let mut body = json!({"utterance": text, "request_id": id(request)?, "documents": documents, "stream": true, "drafts": true, "channel": "webview"});
    if let Some(c) = conversation {
        body["conversation_id"] = json!(id(c)?);
    }
    match source {
        None => {}
        Some("mail") => body["source"] = json!("mail"),
        Some(_) => return Err("Not a known source.".into()),
    }
    Ok(body)
}

/// Run one turn, handing each server-sent event to `each` as it arrives. Ends with a `result` or `error` event.
pub fn turn(socket: &Path, body: &Value, mut each: impl FnMut(Value)) -> Result<(), String> {
    let response = send(socket, "POST", "/v1/kernel/turns", Some(body), TURN)?;
    if response.status != 200 {
        let text = response.text().unwrap_or_default();
        let value: Value = serde_json::from_str(&text).unwrap_or(Value::Null);
        return Err(value["error"]["message"].as_str().unwrap_or("The request was refused.").to_string());
    }
    let mut ended = false;
    for line in BufReader::new(response.body).lines() {
        let line = line.map_err(|_| "The connection to the assistant was lost.".to_string())?;
        let Some(data) = line.strip_prefix("data:") else { continue };
        let Ok(value) = serde_json::from_str::<Value>(data.trim_start()) else { continue };
        ended = matches!(value["event"].as_str(), Some("result" | "error"));
        each(value);
        if ended {
            break;
        }
    }
    if ended { Ok(()) } else { Err("The assistant stopped before answering.".into()) }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn identifiers_cannot_carry_paths_or_header_injection() {
        for good in ["c-1", "act_9f.2", "r:1"] {
            assert!(id(good).is_ok(), "{good}");
        }
        for bad in ["", "a/b", "a?x=1", "..", "a..b", "a b", "a\r\nHost: x", "a%2f", "a#", &"x".repeat(129)] {
            assert!(id(bad).is_err(), "{bad:?}");
        }
    }

    #[test]
    fn a_turn_body_holds_only_the_named_fields() {
        let body = turn_body("  hello ", Some("c1"), "r1", &[], None).unwrap();
        let mut keys: Vec<&String> = body.as_object().unwrap().keys().collect();
        keys.sort();
        assert_eq!(keys, ["channel", "conversation_id", "documents", "drafts", "request_id", "stream", "utterance"]);
        assert_eq!(body["utterance"], "hello");
        // The daemon takes no agreement from this channel, and the page has no say in it.
        assert_eq!(body["channel"], "webview");
        assert_eq!(turn_body("x", None, "r", &[], Some("mail")).unwrap()["source"], "mail");
        assert!(turn_body("x", None, "r", &[], Some("web")).is_err());
        assert!(turn_body("", None, "r", &[], None).is_err());
        assert!(turn_body("x", Some("../c"), "r", &[], None).is_err());
        assert!(turn_body(&"x".repeat(MAX_TEXT + 1), None, "r", &[], None).is_err());
    }
}
