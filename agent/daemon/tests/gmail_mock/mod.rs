#![allow(clippy::result_large_err)]
//! A stand-in for Google's sign-in and Gmail endpoints on this machine, with made-up mail in Gmail's response shapes.
//! It says nothing about how the real service behaves.

use axum::extract::{Path, RawQuery, State};
use axum::http::{HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::{Json, Router};
use base64::{engine::general_purpose::URL_SAFE_NO_PAD, Engine};
use serde_json::{json, Value};
use std::sync::{Arc, Mutex};
use std::time::Duration;

#[derive(Default)]
pub struct Google {
    pub address: String,
    pub scope: String,
    /// (thread id, message objects), newest thread first.
    pub threads: Vec<(String, Vec<Value>)>,
    pub challenge: String,
    pub access: String,
    pub issued: u32,
    pub refresh_fails: bool,
    pub revoked: Vec<String>,
    pub revoke_fails: bool,
    /// Every request: "METHOD path?query".
    pub seen: Vec<String>,
    /// The next status codes to give for Gmail calls, with a reason.
    pub faults: Vec<(u16, &'static str)>,
    pub delay: Duration,
    pub malformed: bool,
    pub broken_thread: Option<String>,
}

pub type Shared = Arc<Mutex<Google>>;

pub fn b64(text: &str) -> String {
    URL_SAFE_NO_PAD.encode(text)
}

/// A plain-text message as `format=full` returns it. `day` is a day of December 2026, at midday UTC.
pub fn message(id: &str, thread: &str, from: &str, day: u32, subject: &str, body: &str) -> Value {
    let ms = 1_796_126_400_000u64 + u64::from(day - 1) * 86_400_000;
    json!({"id": id, "threadId": thread, "labelIds": ["INBOX"], "internalDate": ms.to_string(), "payload": {
        "mimeType": "text/plain", "headers": [{"name": "From", "value": from}, {"name": "Subject", "value": subject}, {"name": "To", "value": "me@test.example"}],
        "body": {"size": body.len(), "data": b64(body)}}})
}

fn decode(s: &str) -> String {
    let b = s.as_bytes();
    let (mut out, mut i) = (vec![], 0);
    while i < b.len() {
        if b[i] == b'%' && i + 2 < b.len() {
            out.push(u8::from_str_radix(&s[i + 1..i + 3], 16).unwrap());
            i += 3;
        } else {
            out.push(if b[i] == b'+' { b' ' } else { b[i] });
            i += 1;
        }
    }
    String::from_utf8(out).unwrap()
}

pub fn field(query: &str, key: &str) -> Option<String> {
    query
        .split('&')
        .find_map(|p| p.strip_prefix(key).and_then(|p| p.strip_prefix('=')))
        .map(decode)
}

async fn token(State(g): State<Shared>, body: String) -> Response {
    let mut g = g.lock().unwrap();
    g.seen.push("POST /token".into());
    let ok = match field(&body, "grant_type").as_deref() {
        Some("authorization_code") => {
            let verifier = field(&body, "code_verifier").unwrap_or_default();
            let hashed = URL_SAFE_NO_PAD.encode(ring::digest::digest(
                &ring::digest::SHA256,
                verifier.as_bytes(),
            ));
            field(&body, "code").as_deref() == Some("good-code") && hashed == g.challenge
        }
        Some("refresh_token") => {
            !g.refresh_fails
                && field(&body, "refresh_token").is_some_and(|r| r.starts_with("refresh-"))
        }
        _ => false,
    };
    if !ok {
        return (
            StatusCode::BAD_REQUEST,
            Json(json!({"error": "invalid_grant"})),
        )
            .into_response();
    }
    g.issued += 1;
    g.access = format!("access-{}", g.issued);
    Json(json!({"access_token": g.access, "refresh_token": format!("refresh-{}", g.issued), "expires_in": 3599, "scope": g.scope, "token_type": "Bearer"})).into_response()
}

async fn revoke(State(g): State<Shared>, body: String) -> Response {
    let mut g = g.lock().unwrap();
    g.seen.push("POST /revoke".into());
    g.revoked.push(field(&body, "token").unwrap_or_default());
    if g.revoke_fails {
        return (
            StatusCode::BAD_REQUEST,
            Json(json!({"error": "invalid_token"})),
        )
            .into_response();
    }
    Json(json!({})).into_response()
}

/// The checks every Gmail call goes through: record it, require the current token, apply a queued fault.
async fn gate(g: &Shared, path: &str, query: &str, headers: &HeaderMap) -> Result<(), Response> {
    let (delay, out) = {
        let mut g = g.lock().unwrap();
        g.seen.push(format!("GET {path}?{query}"));
        let bearer = headers
            .get("authorization")
            .and_then(|v| v.to_str().ok())
            .unwrap_or("")
            .to_string();
        let out = if bearer != format!("Bearer {}", g.access) {
            Err(problem(401, "authError"))
        } else if g.faults.is_empty() {
            Ok(())
        } else {
            let (code, reason) = g.faults.remove(0);
            Err(problem(code, reason))
        };
        (g.delay, out)
    };
    tokio::time::sleep(delay).await;
    out
}

fn problem(code: u16, reason: &str) -> Response {
    (
        StatusCode::from_u16(code).unwrap(),
        Json(json!({"error": {"code": code, "errors": [{"reason": reason}]}})),
    )
        .into_response()
}

async fn profile(State(g): State<Shared>, headers: HeaderMap) -> Response {
    if let Err(r) = gate(&g, "/profile", "", &headers).await {
        return r;
    }
    Json(json!({"emailAddress": g.lock().unwrap().address})).into_response()
}

async fn list(State(g): State<Shared>, RawQuery(q): RawQuery, headers: HeaderMap) -> Response {
    let q = q.unwrap_or_default();
    if let Err(r) = gate(&g, "/threads", &q, &headers).await {
        return r;
    }
    let g = g.lock().unwrap();
    if g.malformed {
        return "<html>not json".into_response();
    }
    let words: Vec<String> = field(&q, "q")
        .unwrap_or_default()
        .trim_matches(['{', '}'])
        .split_whitespace()
        .map(str::to_lowercase)
        .collect();
    let all: Vec<&String> = g
        .threads
        .iter()
        .filter(|(_, m)| {
            words.is_empty() || {
                let text: String = m
                    .iter()
                    .map(|m| {
                        let data = URL_SAFE_NO_PAD
                            .decode(m["payload"]["body"]["data"].as_str().unwrap_or(""))
                            .unwrap_or_default();
                        format!(
                            "{} {}",
                            m["payload"]["headers"],
                            String::from_utf8_lossy(&data)
                        )
                        .to_lowercase()
                    })
                    .collect();
                words.iter().any(|w| text.contains(w))
            }
        })
        .map(|(id, _)| id)
        .collect();
    let max: usize = field(&q, "maxResults")
        .and_then(|v| v.parse().ok())
        .unwrap_or(100);
    let from: usize = field(&q, "pageToken")
        .and_then(|v| v.parse().ok())
        .unwrap_or(0);
    let page: Vec<Value> = all
        .iter()
        .skip(from)
        .take(max)
        .map(|id| json!({"id": id}))
        .collect();
    let mut out = json!({"threads": page, "resultSizeEstimate": all.len()});
    if from + max < all.len() {
        out["nextPageToken"] = json!((from + max).to_string());
    }
    Json(out).into_response()
}

async fn thread(
    State(g): State<Shared>,
    Path(id): Path<String>,
    RawQuery(q): RawQuery,
    headers: HeaderMap,
) -> Response {
    if let Err(r) = gate(
        &g,
        &format!("/threads/{id}"),
        &q.unwrap_or_default(),
        &headers,
    )
    .await
    {
        return r;
    }
    let g = g.lock().unwrap();
    if g.broken_thread.as_deref() == Some(&id) {
        return problem(500, "backendError");
    }
    match g.threads.iter().find(|(t, _)| *t == id) {
        Some((_, m)) => Json(json!({"id": id, "messages": m})).into_response(),
        None => problem(404, "notFound"),
    }
}

async fn one(
    State(g): State<Shared>,
    Path(id): Path<String>,
    RawQuery(q): RawQuery,
    headers: HeaderMap,
) -> Response {
    if let Err(r) = gate(
        &g,
        &format!("/messages/{id}"),
        &q.unwrap_or_default(),
        &headers,
    )
    .await
    {
        return r;
    }
    let g = g.lock().unwrap();
    match g
        .threads
        .iter()
        .flat_map(|t| &t.1)
        .find(|m| m["id"] == id.as_str())
    {
        Some(m) => Json(m.clone()).into_response(),
        None => problem(404, "notFound"),
    }
}

/// The address it listens on and its state. Only these routes exist: a write of any kind would be a 404 and be seen.
pub async fn serve() -> (String, Shared) {
    let state: Shared = Arc::new(Mutex::new(Google {
        address: "me@test.example".into(),
        scope: "https://www.googleapis.com/auth/gmail.readonly".into(),
        ..Google::default()
    }));
    let app = Router::new()
        .route("/token", post(token))
        .route("/revoke", post(revoke))
        .route("/gmail/v1/users/me/profile", get(profile))
        .route("/gmail/v1/users/me/threads", get(list))
        .route("/gmail/v1/users/me/threads/{id}", get(thread))
        .route("/gmail/v1/users/me/messages/{id}", get(one))
        .with_state(state.clone());
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let base = format!("http://{}", listener.local_addr().unwrap());
    tokio::spawn(async move { axum::serve(listener, app).await.unwrap() });
    (base, state)
}
