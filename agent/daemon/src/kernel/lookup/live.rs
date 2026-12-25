//! One live question, answered in the service (port of voice/kivon/lookup.py). Only the question leaves the machine (search
//! engines, or coordinates to MET Norway), never documents or mail. Weather needs no model; other questions go search,
//! fetch, then claims checked against quoted page text.

use super::super::gate::Gate;
use super::super::model::{Model, ModelError, Retry};
use super::net::Net;
use super::places::Index;
use super::weather;
use super::web::{self, refuse, Sources};
use crate::worker::CancelToken;
use regex::Regex;
use serde_json::Value;
use std::path::PathBuf;
use std::process::Stdio;
use std::sync::{Arc, LazyLock};
use std::time::Duration;

#[derive(Debug, Clone)]
pub struct Config {
    pub net: Net,
    /// The local search service; only a loopback address is ever asked.
    pub searxng: String,
    /// Starts the search service when it does not answer (`voice/kivon/searxng.sh`).
    pub start: Option<PathBuf>,
    /// The folder with `cities15000.txt` and `IN.txt`.
    pub geonames: Option<PathBuf>,
    pub obscura: Option<PathBuf>,
    /// The one generation slot, taken around each model call only, so that fetching pages holds up nothing else.
    pub gate: Option<Arc<Gate>>,
}

fn var(name: &str) -> Option<String> {
    std::env::var(name).ok().filter(|v| !v.trim().is_empty())
}

impl Config {
    /// `None` unless the launcher named a search service (`DOCKET_LOOKUP_SEARXNG`): without it this is not installed.
    pub fn from_env(records: &std::path::Path) -> Option<Self> {
        let audit = var("DOCKET_LOOKUP_AUDIT")
            .map(PathBuf::from)
            .unwrap_or_else(|| records.join("outbound.jsonl"));
        Some(Self {
            net: Net::new(audit),
            searxng: var("DOCKET_LOOKUP_SEARXNG")?,
            start: var("DOCKET_LOOKUP_SEARXNG_START").map(PathBuf::from),
            geonames: var("DOCKET_LOOKUP_GEONAMES").map(PathBuf::from),
            obscura: var("DOCKET_KERNEL_PAGEREAD_OBSCURA").map(PathBuf::from),
            gate: None,
        })
    }

    pub fn gated(mut self, gate: Arc<Gate>) -> Self {
        self.gate = Some(gate);
        self
    }
}

/// From voice/kivon/privacy.py: what looks like an address, a long number, a key or a path is not sent to a search engine.
static SECRET: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(
        r"[\w.+-]+@[\w-]+\.\w+|\d[\d\s,-]{7,}\d|[A-Za-z0-9+/_-]{24,}|(?:^|\s)/(?:home|etc|var)/",
    )
    .expect("fixed")
});

fn failed(why: &str) -> Value {
    refuse(&format!("I couldn't look that up: {why}."), "LOOKUP_FAILED")
}

async fn start(script: &PathBuf) -> bool {
    let run = tokio::process::Command::new("bash")
        .arg(script)
        .arg("start")
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .kill_on_drop(true)
        .status();
    tokio::time::timeout(Duration::from_secs(60), run)
        .await
        .is_ok_and(|s| s.is_ok_and(|s| s.success()))
}

async fn searched(c: &Config, query: &str, model: &Model, cancel: &CancelToken) -> Value {
    if SECRET.is_match(query) {
        return refuse("I didn't send that to a search engine: it contains something that looks like an identifier, address or secret.", "PRIVATE");
    }
    let from = Sources {
        net: &c.net,
        searxng: &c.searxng,
        obscura: c.obscura.as_ref(),
    };
    let mut got = web::research(&from, query, model, cancel).await;
    if let (true, Some(script)) = (got.is_err(), &c.start) {
        if !start(script).await {
            return refuse("Web search is not available: the local search service (SearXNG, in Docker) could not be started.", "NO_SEARCH");
        }
        for _ in 0..20 {
            tokio::time::sleep(Duration::from_secs(1)).await;
            got = web::research(&from, query, model, cancel).await;
            if got.is_ok() {
                break;
            }
        }
    }
    match got {
        Ok(Ok(v)) => v,
        Ok(Err(ModelError::Budget)) => failed("the model call limit is reached"),
        Ok(Err(_)) => failed("the local model did not answer"),
        Err(web::Unavailable) => refuse(
            "Web search is not available: the search service or its search engines did not answer.",
            "NO_SEARCH",
        ),
    }
}

pub async fn answer(c: &Config, question: &str, model: &Model, cancel: &CancelToken) -> Value {
    let question: String = question.trim().chars().take(500).collect();
    if super::direct_weather(&question) {
        let Some(dir) = c.geonames.clone() else {
            return failed("the list of places for weather is not installed");
        };
        let asked = question.clone();
        let place =
            tokio::task::spawn_blocking(move || Index::load(&dir).map(|i| i.resolve(&asked))).await;
        match place {
            Ok(Ok(Some(place))) => {
                return weather::run(&c.net, &place, weather::When::of(&question))
                    .await
                    .unwrap_or_else(|| failed("the weather service did not answer"));
            }
            // No place named: ask, rather than search for the words.
            Ok(Ok(None)) if !question.to_lowercase().contains(" in ") => {
                return refuse(super::WHERE, "NEEDS_PLACE");
            }
            Ok(Ok(None)) => {}
            _ => return failed("the list of places for weather could not be read"),
        }
    }
    let mut model = model.clone();
    model.retry = Retry::NONE;
    model.timeout = Duration::from_secs(120);
    match &c.gate {
        Some(gate) => {
            web::SLOT
                .scope(gate.clone(), searched(c, &question, &model, cancel))
                .await
        }
        None => searched(c, &question, &model, cancel).await,
    }
}
