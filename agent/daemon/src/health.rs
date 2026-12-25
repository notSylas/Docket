//! Worker health cache and its background refresh.
//!
//! `GET /v1/status` never calls the worker: it reads this cache. Nothing here
//! starts or keeps an on-demand worker. A background
//! task asks the worker for `health` only while no question is running and the
//! worker is up, with a short call timeout. A question is never refused or
//! cancelled for a refresh (the refresh does not take the ask permit); the only
//! interaction is that a question arriving during a refresh queues behind that
//! one call on the supervisor channel for at most its (short) duration:
//! the health timeout (default 2 s). That bound is the whole cost to a
//! question, because the health call uses a SOFT timeout: missing it does not
//! kill or replace the worker (see `CallOpts::soft`), it only marks the
//! worker-derived sections stale with `refresh_error_code = health_timeout`.
//! `responsiveness` becomes `unresponsive` only through the existing ping
//! hang detection (no successful exchange within the stale window).
//!
//! Freshness: every section carries the producer's `checked_at_ms`; the daemon
//! computes `age_ms` and `stale` when the response is built. A section is
//! stale when it is older than the threshold, when its worker process is gone
//! or has been replaced, or when the producer gave no timestamp. Cached data is
//! never erased on a worker failure and never shown as current.
//!
//! The `worker_process` section is computed by the daemon itself from the
//! supervisor's own bookkeeping, so it stays fresh while the worker is busy or
//! down.

use crate::config::Config;
use crate::inference::{http_status, Endpoint, Fault};
use crate::worker::{CallError, CallOpts, WorkerHandle, WorkerMeta};
use docket_proto::api::{WorkerInfo, WorkerState};
use docket_proto::status::{
    ModelState, ModelsData, Responsiveness, Section, SectionState, StatusHealth, Tri, WorkerHealth,
    WorkerProcess,
};
use serde_json::Value;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use tokio::sync::{watch, Semaphore};
use tracing::{debug, warn};

pub const FEATURE: &str = "health.v1";

pub fn now_ms() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_millis() as u64)
        .unwrap_or(0)
}

#[derive(Default)]
struct Inner {
    health: Option<WorkerHealth>,
    /// Worker generation that produced `health`.
    generation: u64,
    skipped_busy: u64,
    error_code: Option<&'static str>,
    /// The service's own look at the model server, for when no worker says.
    models: Option<Section<ModelsData>>,
}

#[derive(Clone, Default)]
pub struct HealthCache(Arc<Mutex<Inner>>);

impl HealthCache {
    fn lock(&self) -> std::sync::MutexGuard<'_, Inner> {
        self.0.lock().unwrap_or_else(|p| p.into_inner())
    }

    fn store(&self, health: WorkerHealth, generation: u64) {
        let mut g = self.lock();
        g.health = Some(health);
        g.generation = generation;
        g.error_code = None;
    }

    fn fail(&self, code: &'static str) {
        self.lock().error_code = Some(code);
    }

    fn skipped(&self) {
        self.lock().skipped_busy += 1;
    }

    fn models_checked(&self, models: Section<ModelsData>) {
        self.lock().models = Some(models);
    }

    /// Whether there is model health to report although no worker reports any.
    pub fn has_models(&self) -> bool {
        self.lock().models.is_some()
    }

    fn generation(&self) -> Option<u64> {
        let g = self.lock();
        g.health.as_ref().map(|_| g.generation)
    }

    /// Build the `health` of a status response at `now`.
    pub fn view(
        &self,
        cfg: &Config,
        info: &WorkerInfo,
        meta: &WorkerMeta,
        busy: bool,
        now: u64,
    ) -> StatusHealth {
        let stale_after = cfg.health_stale.as_millis() as u64;
        let g = self.lock();
        let producer_gone =
            info.state != WorkerState::Up || info.standby || g.generation != meta.generation;
        let mut sections = g.health.clone().unwrap_or_default();
        // A failed refresh (e.g. `health_timeout`) means what we hold is not
        // current, whatever its timestamp says.
        let producer_gone = producer_gone || g.error_code.is_some();
        fn mark<T>(s: &mut Option<Section<T>>, now: u64, stale_after: u64, gone: bool) {
            if let Some(s) = s {
                let age = s.checked_at_ms.map(|t| now.saturating_sub(t));
                s.age_ms = age;
                s.stale = Some(gone || age.is_none_or(|a| a > stale_after));
            }
        }
        mark(&mut sections.process, now, stale_after, producer_gone);
        mark(&mut sections.database, now, stale_after, producer_gone);
        mark(&mut sections.models, now, stale_after, producer_gone);
        mark(&mut sections.indexing, now, stale_after, producer_gone);
        // Without a current word from a worker, the service's own.
        if sections
            .models
            .as_ref()
            .is_none_or(|m| m.stale == Some(true))
        {
            if let Some(mut own) = g.models.clone() {
                let age = own.checked_at_ms.map(|t| now.saturating_sub(t));
                own.age_ms = age;
                own.stale = Some(age.is_none_or(|a| a > stale_after));
                sections.models = Some(own);
            }
        }
        let last_ok_age = meta.last_ok_ms.map(|t| now.saturating_sub(t));
        let responsiveness = match info.state {
            WorkerState::Down => Responsiveness::Unresponsive,
            WorkerState::Starting => Responsiveness::Unknown,
            WorkerState::Up if busy && !info.standby => Responsiveness::Busy,
            // Not running, on demand: nothing to hear from, and nothing wrong.
            WorkerState::Up if info.standby => Responsiveness::Responsive,
            WorkerState::Up => match last_ok_age {
                Some(a) if a <= stale_after => Responsiveness::Responsive,
                Some(_) => Responsiveness::Unresponsive,
                None => Responsiveness::Unknown,
            },
        };
        StatusHealth {
            v: 1,
            worker_process: WorkerProcess {
                state: info.state,
                restarts: info.restarts,
                crashes: meta.crashes,
                since_ms: now.saturating_sub(meta.since_ms),
                last_error_code: meta.last_error_code.map(String::from),
                responsiveness,
                last_ok_age_ms: last_ok_age,
                checked_at_ms: now,
            },
            refresh_interval_ms: cfg.health_interval.as_millis() as u64,
            stale_after_ms: stale_after,
            refresh_skipped_busy: g.skipped_busy,
            refresh_error_code: g.error_code.map(String::from),
            sections,
        }
    }
}

fn error_code(e: &CallError) -> &'static str {
    match e {
        CallError::Timeout => "health_timeout",
        CallError::Crashed => "worker_crashed",
        CallError::Unavailable(_) => "worker_unavailable",
        CallError::Rpc(_) => "worker_error",
        CallError::Cancelled { .. } => "cancelled",
    }
}

/// Where the service asks about models itself: only when it answers questions itself.
struct Probe {
    endpoint: Endpoint,
    answer: String,
    embed: String,
}

impl Probe {
    fn from_vars(var: impl Fn(&str) -> Option<String>) -> Option<Self> {
        let set = |name: &str| var(name).filter(|v| !v.trim().is_empty());
        if set(crate::query::EXECUTION_ENV)?.trim() != "rust" {
            return None;
        }
        let model = |name: &str, default: &str| {
            set(name).map_or_else(|| default.to_string(), |v| v.trim().to_string())
        };
        Some(Self {
            endpoint: Endpoint::from_vars(&set).ok()?,
            answer: model("DOCKET_GEN_MODEL", "qwen3:14b"),
            embed: model("DOCKET_EMBED_MODEL", "qwen3-embedding:0.6b"),
        })
    }

    /// Lists the installed models; nothing is loaded or generated.
    async fn check(&self, timeout: Duration) -> Section<ModelsData> {
        let reply = tokio::time::timeout(timeout, self.endpoint.get("/api/tags", 4 << 20)).await;
        let installed: Result<Vec<String>, &str> = match reply {
            Err(_) => Err("timeout"),
            Ok(Err(Fault::Dropped)) => Err("unreachable"),
            Ok(Err(_)) => Err("refused"),
            Ok(Ok(raw)) => match http_status(&raw) {
                Some(200) => model_names(&raw).ok_or("bad_reply"),
                Some(429 | 503) => Err("overloaded"),
                _ => Err("bad_reply"),
            },
        };
        let state = |name: &str| {
            let has = installed.as_ref().ok().map(|list| {
                list.iter()
                    .any(|m| m == name || m.strip_suffix(":latest") == Some(name))
            });
            let tri = |b: bool| if b { Tri::Yes } else { Tri::No };
            ModelState {
                name: name.to_string(),
                installed: has.map_or(Tri::default(), tri),
                reachable: tri(has.is_some()),
                ..Default::default()
            }
        };
        let (answer, embed) = (state(&self.answer), state(&self.embed));
        let (state, code) = match &installed {
            Err(code) => (SectionState::Unavailable, *code),
            Ok(_) if answer.installed == Tri::Yes && embed.installed == Tri::Yes => {
                (SectionState::Ok, "ok")
            }
            Ok(_) => (SectionState::Degraded, "missing_model"),
        };
        Section {
            state,
            code: code.into(),
            checked_at_ms: Some(now_ms()),
            age_ms: None,
            stale: None,
            data: ModelsData {
                ollama: if installed.is_ok() { Tri::Yes } else { Tri::No },
                answer,
                embed,
            },
        }
    }
}

/// The names in a `/api/tags` reply. The body may be chunked, so the JSON is found by its braces.
fn model_names(raw: &[u8]) -> Option<Vec<String>> {
    let from = raw.iter().position(|b| *b == b'{')?;
    let to = raw.iter().rposition(|b| *b == b'}')?;
    let body: Value = serde_json::from_slice(raw.get(from..=to)?).ok()?;
    Some(
        body["models"]
            .as_array()?
            .iter()
            .filter_map(|m| m["name"].as_str().map(str::to_string))
            .collect(),
    )
}

/// Refresh the cache until `shutdown`. Does nothing for a worker that does not
/// advertise `health.v1` (an old worker is never sent a `health` call).
pub async fn refresh_loop(
    cfg: Config,
    worker: WorkerHandle,
    ask_slot: Arc<Semaphore>,
    cache: HealthCache,
    mut shutdown: watch::Receiver<bool>,
) {
    if cfg.health_interval.is_zero() {
        return;
    }
    let poll = cfg.health_interval.min(Duration::from_millis(250));
    let mut last_attempt: Option<Instant> = None;
    let probe = Probe::from_vars(|name| std::env::var(name).ok());
    let mut probed: Option<Instant> = None;
    let mut tick = tokio::time::interval(poll);
    tick.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Delay);
    loop {
        tokio::select! {
            _ = shutdown.changed() => return,
            _ = tick.tick() => {}
        }
        if let Some(probe) = &probe {
            if probed.is_none_or(|t| t.elapsed() >= cfg.health_interval) {
                probed = Some(Instant::now());
                cache.models_checked(probe.check(cfg.health_timeout).await);
            }
        }
        let meta = worker.meta();
        let info = worker.info();
        if !meta.features.iter().any(|f| f == FEATURE)
            || info.state != WorkerState::Up
            || info.standby
        {
            continue;
        }
        let due = last_attempt.is_none_or(|t| t.elapsed() >= cfg.health_interval)
            || cache.generation() != Some(meta.generation);
        if !due {
            continue;
        }
        if ask_slot.available_permits() == 0 {
            cache.skipped();
            // Check again soon: refresh resumes right after the question ends.
            continue;
        }
        last_attempt = Some(Instant::now());
        match worker
            .call(
                "health",
                Value::Null,
                CallOpts {
                    from_write: true,
                    ..CallOpts::soft(cfg.health_timeout)
                },
            )
            .await
        {
            Ok(v) => match serde_json::from_value::<WorkerHealth>(v) {
                Ok(mut h) => {
                    h.sanitize();
                    // Drop a result that raced a worker replacement.
                    if worker.meta().generation == meta.generation {
                        cache.store(h, meta.generation);
                    }
                }
                Err(_) => cache.fail("bad_worker_response"),
            },
            // Stopped for idleness while the poll was queued: not a failure.
            Err(_) if worker.info().standby => {}
            Err(e) => {
                debug!(target: "docketd::health", code = error_code(&e), "health refresh failed");
                if matches!(e, CallError::Timeout | CallError::Crashed) {
                    warn!(target: "docketd::health", code = error_code(&e), "worker missed its health call");
                }
                cache.fail(error_code(&e));
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use tokio::io::{AsyncReadExt, AsyncWriteExt};

    #[tokio::test]
    async fn the_service_reports_model_health_without_a_worker() {
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap().to_string();
        tokio::spawn(async move {
            while let Ok((mut stream, _)) = listener.accept().await {
                let mut request = [0; 1024];
                let n = stream.read(&mut request).await.unwrap_or(0);
                assert!(request[..n].starts_with(b"GET /api/tags "));
                let body = r#"{"models":[{"name":"qwen3:14b"}]}"#;
                let reply = format!(
                    "HTTP/1.1 200 OK\r\nContent-Length: {}\r\n\r\n{body}",
                    body.len()
                );
                let _ = stream.write_all(reply.as_bytes()).await;
            }
        });
        let vars = |name: &str| match name {
            "DOCKET_QUERY_EXECUTION" => Some("rust".to_string()),
            "DOCKET_QUERY_MODEL_ADDR" => Some(addr.clone()),
            _ => None,
        };
        let got = Probe::from_vars(vars)
            .unwrap()
            .check(Duration::from_secs(2))
            .await;
        assert_eq!(
            (got.state, got.code.as_str()),
            (SectionState::Degraded, "missing_model")
        );
        assert_eq!(got.data.answer.installed, Tri::Yes);
        assert_eq!(got.data.embed.installed, Tri::No);
        assert!(Probe::from_vars(|_| None).is_none());
    }
}
