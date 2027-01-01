//! Policy and transport against local stand-ins only. A "remote" name is dialled at a loopback server; nothing is
//! looked up and nothing leaves the machine.

#![cfg_attr(not(unix), allow(unused_imports, dead_code))]
use super::*;
use crate::query::model::OllamaProvider;
use docket_core::query::{Generation, ModelProvider};
use std::collections::HashMap;
use std::net::SocketAddr;
use std::sync::Mutex;
use std::time::Duration;
use tokio::io::{AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt};
use tokio_rustls::rustls::pki_types::PrivateKeyDer;
use tokio_rustls::rustls::ServerConfig;
use tokio_rustls::TlsAcceptor;

const NAME: &str = "models.example.test";
const CHAT: &str = r#"{"message":{"content":"hello"}}"#;
const VECTOR: &str = r#"{"embeddings":[[3.0,4.0]]}"#;

fn vars(pairs: &[(&str, &str)]) -> impl Fn(&str) -> Option<String> {
    let map: HashMap<String, String> = pairs
        .iter()
        .map(|(k, v)| (k.to_string(), v.to_string()))
        .collect();
    move |name| map.get(name).cloned()
}

fn endpoint(pairs: &[(&str, &str)]) -> Result<Endpoint, String> {
    Endpoint::from_vars(&vars(pairs))
}

#[test]
fn the_address_follows_the_python_precedence() {
    let at = |pairs: &[(&str, &str)]| {
        let e = endpoint(pairs).unwrap();
        (e.host, e.port, e.prefix, e.tls.is_some(), e.loopback)
    };
    let local = |port| ("127.0.0.1".to_string(), port, String::new(), false, true);
    assert_eq!(at(&[]), local(11434));
    let all = [
        ("DOCKET_INFERENCE_HOST", "127.0.0.1:1"),
        ("OLLAMA_HOST", "127.0.0.1:2"),
        ("DOCKET_KERNEL_MODEL_ADDR", "127.0.0.1:3"),
        ("DOCKET_QUERY_MODEL_ADDR", "127.0.0.1:4"),
    ];
    assert_eq!(at(&all), local(4));
    assert_eq!(at(&all[..3]), local(1));
    assert_eq!(at(&all[1..3]), local(2));
    assert_eq!(at(&all[2..3]), local(3));
    assert_eq!(
        at(&[("OLLAMA_HOST", "localhost")]),
        ("localhost".into(), 11434, String::new(), false, true)
    );
    assert_eq!(at(&[("OLLAMA_HOST", "http://127.0.0.1")]).1, 80);
    assert_eq!(
        at(&[("DOCKET_INFERENCE_HOST", "https://[::1]:8443/ollama/v1/")]),
        ("::1".into(), 8443, "/ollama".into(), true, true)
    );
}

#[test]
fn a_remote_host_needs_its_own_opt_in_and_https() {
    let host = ("DOCKET_INFERENCE_HOST", "http://10.1.2.3:11434");
    let allow = (ALLOW_REMOTE, "true");
    let insecure = (ALLOW_INSECURE_REMOTE, "true");
    for remote in ["10.1.2.3:11434", "https://models.example.test", "0.0.0.0"] {
        assert!(endpoint(&[("OLLAMA_HOST", remote)])
            .unwrap_err()
            .contains(ALLOW_REMOTE));
    }
    assert!(endpoint(&[host, insecure]).is_err());
    assert!(endpoint(&[host, (ALLOW_REMOTE, "false"), insecure]).is_err());
    assert!(endpoint(&[host, (ALLOW_REMOTE, "maybe")]).is_err());
    assert!(endpoint(&[host, allow])
        .unwrap_err()
        .contains(ALLOW_INSECURE_REMOTE));
    let plain = endpoint(&[host, allow, insecure]).unwrap();
    assert!(plain.leaves_machine().unwrap().contains("UNENCRYPTED"));
    let secure = endpoint(&[
        ("DOCKET_INFERENCE_HOST", "https://models.example.test"),
        allow,
    ]);
    assert!(secure.unwrap().leaves_machine().is_some());
    assert!(endpoint(&[]).unwrap().leaves_machine().is_none());
    // A token never crosses the network unencrypted.
    let token = ("DOCKET_INFERENCE_AUTH_ENV", "SOME_TOKEN");
    assert!(endpoint(&[host, allow, insecure, token]).is_err());
    // The loopback override cannot be used to reach another machine, opted in or not.
    assert!(endpoint(&[("DOCKET_QUERY_MODEL_ADDR", "10.1.2.3:1"), allow]).is_err());
    assert!(endpoint(&[("DOCKET_INFERENCE_PROVIDER", "openai_compatible")]).is_err());
}

#[test]
fn a_bad_address_is_refused_without_repeating_it() {
    for bad in [
        "http://user:hunter2@127.0.0.1:11434",
        "user:hunter2@host",
        "ftp://127.0.0.1",
        "http://127.0.0.1:99999",
        "http://127.0.0.1:0",
        "http://127.0.0.1?key=hunter2",
        "http://a b",
        "http://",
        ":11434",
        "http://[::1",
        "::1",
    ] {
        let error =
            endpoint(&[("DOCKET_INFERENCE_HOST", bad), (ALLOW_REMOTE, "true")]).expect_err(bad);
        assert!(!error.contains("hunter2"), "{error}");
    }
}

#[cfg(unix)]
/// A throwaway self-signed certificate for `NAME`: (certificate file, acceptor).
fn certificate(dir: &std::path::Path) -> (String, TlsAcceptor) {
    let (cert, key) = (dir.join("cert.pem"), dir.join("key.pem"));
    let made = std::process::Command::new("openssl")
        .args([
            "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
        ])
        .args(["-subj", "/CN=models.example.test"])
        .args(["-addext", "subjectAltName=DNS:models.example.test"])
        .args(["-addext", "basicConstraints=critical,CA:FALSE"])
        .arg("-keyout")
        .arg(&key)
        .arg("-out")
        .arg(&cert)
        .output()
        .expect("openssl");
    assert!(made.status.success(), "{made:?}");
    let certs = CertificateDer::pem_file_iter(&cert)
        .unwrap()
        .collect::<Result<Vec<_>, _>>()
        .unwrap();
    let config = ServerConfig::builder_with_provider(Arc::new(ring::default_provider()))
        .with_safe_default_protocol_versions()
        .unwrap()
        .with_no_client_auth()
        .with_single_cert(certs, PrivateKeyDer::from_pem_file(&key).unwrap())
        .unwrap();
    (
        cert.to_string_lossy().into_owned(),
        TlsAcceptor::from(Arc::new(config)),
    )
}

#[derive(Clone, Copy)]
enum Answer {
    Ollama,
    Chunked,
    Redirect,
    Huge,
    Never,
}

#[derive(Default)]
struct Seen {
    requests: Mutex<Vec<String>>,
    /// The client closed a connection that was never answered.
    hung_up: tokio::sync::Notify,
}

async fn serve_one<S: AsyncRead + AsyncWrite + Unpin>(mut c: S, answer: Answer, seen: Arc<Seen>) {
    let mut raw = Vec::new();
    let mut piece = [0u8; 4096];
    loop {
        let Ok(n) = c.read(&mut piece).await else {
            return;
        };
        if n == 0 {
            return;
        }
        raw.extend_from_slice(&piece[..n]);
        let text = String::from_utf8_lossy(&raw);
        if let Some((head, body)) = text.split_once("\r\n\r\n") {
            let length = head
                .lines()
                .find_map(|l| l.strip_prefix("Content-Length: "))
                .and_then(|v| v.parse::<usize>().ok())
                .unwrap_or(0);
            if body.len() >= length {
                break;
            }
        }
    }
    let request = String::from_utf8_lossy(&raw).into_owned();
    // Capability probes do not consume a generation or alter the scripted transport reply.
    if request.contains("/api/show ") {
        let _ = c
            .write_all(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n")
            .await;
        return;
    }
    let json = if request.contains("/api/embed") {
        VECTOR
    } else {
        CHAT
    };
    seen.requests.lock().unwrap().push(request);
    let reply = match answer {
        Answer::Ollama => format!(
            "HTTP/1.1 200 OK\r\nContent-Length: {}\r\n\r\n{json}",
            json.len()
        ),
        Answer::Chunked => format!(
            "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n{:x}\r\n{json}\r\n0\r\n\r\n",
            json.len()
        ),
        Answer::Redirect => {
            "HTTP/1.1 307 X\r\nLocation: http://127.0.0.1:9/api/chat\r\nContent-Length: 0\r\n\r\n"
                .into()
        }
        Answer::Huge => format!("HTTP/1.1 200 OK\r\n\r\n{}", "x".repeat(9 << 20)),
        Answer::Never => {
            while matches!(c.read(&mut piece).await, Ok(n) if n > 0) {}
            seen.hung_up.notify_one();
            return;
        }
    };
    let _ = c.write_all(reply.as_bytes()).await;
    let _ = c.flush().await;
    // Held open: the client must stop at the declared end by itself.
    let _ = c.read(&mut piece).await;
}

async fn server(tls: Option<TlsAcceptor>, answer: Answer) -> (SocketAddr, Arc<Seen>) {
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    let seen = Arc::new(Seen::default());
    let kept = seen.clone();
    tokio::spawn(async move {
        while let Ok((c, _)) = listener.accept().await {
            let (tls, seen) = (tls.clone(), kept.clone());
            tokio::spawn(async move {
                match tls {
                    Some(tls) => {
                        if let Ok(c) = tls.accept(c).await {
                            serve_one(c, answer, seen).await;
                        }
                    }
                    None => serve_one(c, answer, seen).await,
                }
            });
        }
    });
    (addr, seen)
}

fn provider(endpoint: Endpoint, log: &std::path::Path, cap: &str) -> OllamaProvider {
    let log = log.to_string_lossy().into_owned();
    OllamaProvider::with_endpoint(
        endpoint,
        vars(&[
            ("ALPHA_GEN_LOG", &log),
            ("ALPHA_GEN_CAP", cap),
            ("DOCKET_INFERENCE_RETRY_BACKOFF_SECONDS", "0.001"),
        ]),
    )
    .unwrap()
}

fn ask() -> Generation {
    Generation {
        system: "s".into(),
        prompt: "p".into(),
        schema: None,
        max_tokens: 8,
    }
}

fn lines(log: &std::path::Path) -> usize {
    std::fs::read_to_string(log).map_or(0, |t| t.lines().count())
}

#[cfg(unix)]
#[tokio::test]
async fn a_remote_server_is_reached_over_verified_tls_with_its_token() {
    let dir = tempfile::tempdir().unwrap();
    let (cert, acceptor) = certificate(dir.path());
    let (addr, seen) = server(Some(acceptor), Answer::Ollama).await;
    let token = dir.path().join("token");
    std::fs::write(&token, "s3cret\n").unwrap();
    let url = format!("https://{NAME}/proxy");
    let mut e = endpoint(&[
        ("DOCKET_INFERENCE_HOST", &url),
        ("DOCKET_INFERENCE_AUTH_FILE", token.to_str().unwrap()),
        (ALLOW_REMOTE, "true"),
        ("SSL_CERT_FILE", &cert),
    ])
    .unwrap();
    e.dial = Some(addr);
    let log = dir.path().join("g.jsonl");
    let p = provider(e, &log, "1");
    assert_eq!(p.generate(&ask()).await.unwrap(), "hello");
    assert_eq!(p.embed("q").await.unwrap(), [0.6, 0.8]);
    // The cap is used up: counted before sending, so nothing more leaves.
    assert!(format!("{:?}", p.generate(&ask()).await.unwrap_err()).contains("Budget"));
    let requests = seen.requests.lock().unwrap().clone();
    assert_eq!((requests.len(), lines(&log)), (2, 1));
    assert!(requests[0].starts_with("POST /proxy/api/chat HTTP/1.1\r\n"));
    for r in &requests {
        assert!(r.contains("Host: models.example.test:443\r\n"), "{r}");
        assert!(r.contains("Authorization: Bearer s3cret\r\n"));
    }
}

#[cfg(unix)]
#[tokio::test]
async fn an_unverified_certificate_gets_nothing_and_is_not_retried() {
    let dir = tempfile::tempdir().unwrap();
    let (cert, acceptor) = certificate(dir.path());
    let (addr, seen) = server(Some(acceptor), Answer::Ollama).await;
    // Untrusted issuer, then a trusted certificate for another name.
    for (name, roots) in [(NAME, None), ("other.example.test", Some(cert.as_str()))] {
        let url = format!("https://{name}");
        let mut pairs = vec![
            ("DOCKET_INFERENCE_HOST", url.as_str()),
            (ALLOW_REMOTE, "true"),
        ];
        pairs.extend(roots.map(|r| ("SSL_CERT_FILE", r)));
        let mut e = endpoint(&pairs).unwrap();
        e.dial = Some(addr);
        let log = dir.path().join(format!("{name}.jsonl"));
        let p = provider(e, &log, "10");
        let error = format!("{:?}", p.generate(&ask()).await.unwrap_err());
        assert!(error.contains("certificate"), "{error}");
        assert!(p.embed("q").await.is_err());
        assert_eq!(lines(&log), 1);
    }
    assert!(seen.requests.lock().unwrap().is_empty());
}

#[tokio::test]
async fn opted_in_plain_http_works_without_a_token() {
    let dir = tempfile::tempdir().unwrap();
    let (addr, seen) = server(None, Answer::Chunked).await;
    let mut e = endpoint(&[
        ("OLLAMA_HOST", NAME),
        (ALLOW_REMOTE, "true"),
        (ALLOW_INSECURE_REMOTE, "true"),
    ])
    .unwrap();
    e.dial = Some(addr);
    let p = provider(e, &dir.path().join("g.jsonl"), "5");
    assert_eq!(p.generate(&ask()).await.unwrap(), "hello");
    assert!(!seen.requests.lock().unwrap()[0].contains("Authorization"));
}

async fn local(answer: Answer) -> (OllamaProvider, Arc<Seen>, tempfile::TempDir) {
    let dir = tempfile::tempdir().unwrap();
    let (addr, seen) = server(None, answer).await;
    let url = format!("http://localhost:{}", addr.port());
    let e = endpoint(&[("OLLAMA_HOST", &url)]).unwrap();
    let p = provider(e, &dir.path().join("g.jsonl"), "10");
    (p, seen, dir)
}

#[tokio::test]
async fn a_redirect_is_not_followed_and_a_huge_reply_is_cut_off() {
    for answer in [Answer::Redirect, Answer::Huge] {
        let (p, seen, dir) = local(answer).await;
        assert!(p.generate(&ask()).await.is_err());
        assert_eq!(seen.requests.lock().unwrap().len(), 1);
        assert_eq!(lines(&dir.path().join("g.jsonl")), 1);
        assert!(p.embed("q").await.is_err());
    }
}

#[tokio::test]
async fn dropping_the_call_closes_the_connection() {
    let (p, seen, _dir) = local(Answer::Never).await;
    let request = ask();
    let call = tokio::time::timeout(Duration::from_millis(200), p.generate(&request)).await;
    assert!(call.is_err());
    tokio::time::timeout(Duration::from_secs(2), seen.hung_up.notified())
        .await
        .expect("the server should see the connection close");
}

#[tokio::test]
async fn the_same_text_is_embedded_once() {
    let (p, seen, _dir) = local(Answer::Ollama).await;
    for text in ["a", "a", "b", "a"] {
        assert_eq!(p.embed(text).await.unwrap(), [0.6, 0.8]);
    }
    assert_eq!(seen.requests.lock().unwrap().len(), 2);
}
