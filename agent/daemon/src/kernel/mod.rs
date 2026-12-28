//! The read-only agent kernel (experimental, off unless `DOCKET_KERNEL=on`).
//!
//! One path for every request: authoritative turn -> context from recorded actions -> typed proposal -> validation,
//! provenance and policy -> the tool -> a result whose status comes from the runtime. The model proposes; only this module
//! dispatches tools or changes state. No lock is held across a model call, a tool or a response.

mod about;
mod actions;
mod adapter;
mod alias;
mod approval;
mod approver;
mod apps;
mod browser;
mod capabilities;
mod clarify;
pub mod clock;
mod cognition;
mod compare;
mod compose;
pub mod computer;
mod computer_chat;
mod continuity;
mod draft;
pub mod embed;
pub mod envelope;
pub mod execute;
pub(crate) use execute::claims_action;
pub(crate) use semantics::asks_to_compute as semantics_asks_to_compute;

mod followup;
mod fsafe;
pub(crate) mod gate;
pub mod gmail;
mod hub;
mod interpret;
mod lookup;
mod mail;
mod memory;
mod memory_turn;
mod model;
pub mod pageread;
mod plan;
mod provenance;
mod provider;
mod referent;
mod registry;
mod schedule;
mod schedule_turn;
mod semantics;
mod sessions;
mod store;
mod style;
mod supervisor;
mod taskchat;
mod tools;
mod vault;
pub mod visual;
pub mod web;
mod webread;
mod work;
mod workflows;
pub mod workspace;
mod workspace_turn;

use crate::inference::Endpoint;
use crate::library_reads::{NativeReads, ReadError, ReadState};
use crate::tasks::{Pull, Tasks};
use crate::worker::{CallError, CallOpts, CancelToken, WorkerHandle};
use axum::extract::{Path, RawQuery, State};
use axum::http::{HeaderMap, StatusCode};
use axum::response::sse::{Event as SseEvent, KeepAlive, Sse};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use axum::{Json, Router};
use docket_proto::api::{AskRequest, AskResult, Scope, Unverified};
use docket_proto::documents::{DocumentStatus, DocumentsResponse};
use docket_proto::task::{CancelSource, TaskEventBody};
use docket_proto::turn::{AnswerOutcome, UNVERIFIED_GROUNDING};
use model::ModelError;
pub(crate) use model::{body_of, Reply};
pub use model::{Model, Retry};
use provenance::{Arg, Origin, Value as Figure};
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, HashMap};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex, MutexGuard, PoisonError};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
pub use store::{Action, Conversation, Evidence, Status, Turn};

const MAX_UTTERANCE_CHARS: usize = 8_000;
/// Recorded actions offered to the planner.
const CONTEXT_ACTIONS: usize = 8;
const CONTEXT_CHARS: usize = 300;
/// General conversation offered back, so a reply can continue it.
const CHAT_TURNS: usize = 4;
const CHAT_CHARS: usize = 900;
/// How many checked answers one recall quotes.
const RECALL: usize = 4;
/// Saved items one turn embeds before answering; the rest are left to a background pass.
const FOREGROUND_EMBEDDINGS: usize = 32;

#[derive(Debug, Clone)]
pub struct KernelConfig {
    pub dir: PathBuf,
    pub model: Model,
    /// A simulated mailbox file. Without it and without `gmail` no mail tool exists.
    pub mailbox: Option<PathBuf>,
    /// Gmail, read only. Present only when a client file was configured; nothing connects until the user asks.
    pub gmail: Option<gmail::GmailConfig>,
    /// Let the model word verified observations. The figures are always shown as computed.
    pub interpret: bool,
    /// One semantic resolver instead of the planner and the wording rules in front of it.
    pub cognition: bool,
    /// Look in the library before settling on a route that does not read it (on unless `DOCKET_SEARCH_FIRST=off`).
    pub search_first: bool,
    /// A headless browser program for the isolated view of that mailbox.
    pub browser: Option<PathBuf>,
    /// The controlled browser over the synthetic portal. Absent unless a launcher is configured.
    pub web: Option<web::WebConfig>,
    /// Optional read-only page reader (Obscura in a sandbox) inside the browser capability. Off unless configured.
    pub pageread: Option<pageread::PageReadConfig>,
    /// Computer control (`computer.act`) over one selected window. Off unless a backend is named; needs `actions`.
    pub computer: Option<computer::ComputerConfig>,
    /// State-changing actions against the test applications. Off unless asked for.
    pub actions: Option<execute::ActionConfig>,
    /// A synthetic scratch workspace and its test applications. Off unless a folder is named.
    pub workspace: Option<workspace::WorkspaceConfig>,
    /// Prints the 256-bit key the records are sealed with. `None`: they are stored as plain owner-only files.
    pub key_cmd: Option<String>,
    /// Meaning-based memory candidates. `None`: memory is found by its words alone.
    pub embed: Option<embed::Embedder>,
    /// The window that may confirm saved memory and schedules when actions are off (with actions on it is theirs).
    pub consent_window: Option<PathBuf>,
}

/// Where the conversation planner's model is asked, as `(address, server)`; `server` is set when a plain connection to
/// the address is not enough. The planner sees conversation, memory and mail text, so it stays on this machine unless
/// `DOCKET_ALLOW_REMOTE_PLANNER` and the endpoint policy's own opt-ins all say otherwise. `DOCKET_KERNEL_MODEL_ADDR`
/// (loopback only) comes first; else a configured server on this machine is followed.
pub(crate) fn planner_server(
    var: &impl Fn(&str) -> Option<String>,
) -> Result<(std::net::SocketAddr, Option<Endpoint>), String> {
    let local = std::net::SocketAddr::from(([127, 0, 0, 1], 11434));
    if let Some(addr) = var("DOCKET_KERNEL_MODEL_ADDR") {
        let addr: std::net::SocketAddr = addr
            .parse()
            .map_err(|_| "DOCKET_KERNEL_MODEL_ADDR must be an ip:port")?;
        if !addr.ip().is_loopback() {
            return Err("DOCKET_KERNEL_MODEL_ADDR must be a loopback address".into());
        }
        return Ok((addr, None));
    }
    let remote_allowed = match var("DOCKET_ALLOW_REMOTE_PLANNER") {
        Some(value) => crate::inference::boolean(&value)
            .ok_or("DOCKET_ALLOW_REMOTE_PLANNER must be true or false")?,
        None => false,
    };
    // `DOCKET_QUERY_MODEL_ADDR` is for document questions only.
    let configured =
        Endpoint::from_vars(&|name: &str| var(name).filter(|_| name != "DOCKET_QUERY_MODEL_ADDR"));
    Ok(match configured {
        Ok(server) => match server.plain_loopback() {
            Some(addr) => (addr, None),
            None if server.is_loopback() || remote_allowed => (local, Some(server)),
            None => (local, None),
        },
        // A server the policy refuses is not used; the planner stays here.
        Err(_) => (local, None),
    })
}

impl KernelConfig {
    /// `None` unless `DOCKET_KERNEL=on`. `DOCKET_KERNEL_DIR` (else `$DOCKET_DATA_DIR/kernel`), the server of
    /// [`planner_server`], `DOCKET_KERNEL_MODEL` (else `DOCKET_GEN_MODEL`), and the shared generation counter `ALPHA_GEN_LOG` / `ALPHA_GEN_CAP`.
    pub fn from_env() -> Result<Option<Self>, String> {
        let var = |n: &str| std::env::var(n).ok().filter(|v| !v.trim().is_empty());
        if var("DOCKET_KERNEL").as_deref() != Some("on") {
            return Ok(None);
        }
        let dir = var("DOCKET_KERNEL_DIR")
            .map(PathBuf::from)
            .or_else(|| var("DOCKET_DATA_DIR").map(|d| PathBuf::from(d).join("kernel")))
            .ok_or("DOCKET_KERNEL=on needs DOCKET_KERNEL_DIR or DOCKET_DATA_DIR")?;
        let (addr, via) = planner_server(&var)?;
        if let Some(warning) = via.as_ref().and_then(Endpoint::leaves_machine) {
            tracing::warn!(target: "docketd", "conversation planner: {warning}");
        }
        let gen_cap = match var("ALPHA_GEN_CAP") {
            Some(v) => Some(
                v.trim()
                    .parse()
                    .map_err(|_| "ALPHA_GEN_CAP must be a number")?,
            ),
            None => None,
        };
        // A file that cannot be used leaves Gmail off and says why; it does not stop the service.
        let gmail =
            var("DOCKET_GMAIL_CLIENT").map(|path| {
                match gmail::GmailConfig::from_client_file(std::path::Path::new(&path)) {
                    Ok(mut cfg) => {
                        cfg.expected_account = var("DOCKET_GMAIL_ACCOUNT");
                        cfg.keyring_cmd = var("DOCKET_GMAIL_KEYRING_CMD");
                        #[cfg(feature = "ui-test")]
                        if var("DOCKET_ISOLATED").as_deref() == Some("1") {
                            if let Some(base) = var("DOCKET_GMAIL_TEST_BASE") {
                                cfg.stand_in(&base);
                            }
                        }
                        cfg
                    }
                    Err(why) => {
                        tracing::warn!(target: "docketd", "Gmail is off: {why}");
                        gmail::GmailConfig::broken(why)
                    }
                }
            });
        let actions = (var("DOCKET_KERNEL_ACTIONS").as_deref() == Some("on")).then(|| {
            execute::ActionConfig {
                ttl_ms: var("DOCKET_KERNEL_APPROVAL_TTL_S")
                    .and_then(|v| v.trim().parse::<u64>().ok())
                    .map_or(approval::TTL_MS, |s| s.clamp(5, 900) * 1000),
                approver: var("DOCKET_KERNEL_APPROVER").map(PathBuf::from),
                // The bypass is for tests, so it needs the isolation that keeps a test away from anything real.
                http_approval: var("DOCKET_KERNEL_APPROVAL").as_deref() == Some("http-test")
                    && var("DOCKET_ISOLATED").as_deref() == Some("1"),
                timeout: var("DOCKET_KERNEL_ACTION_TIMEOUT_MS")
                    .and_then(|v| v.trim().parse::<u64>().ok())
                    .map(Duration::from_millis),
            }
        });
        let workspace = var("DOCKET_KERNEL_WORKSPACE").map(|root| workspace::WorkspaceConfig {
            root: PathBuf::from(root),
            apps: var("DOCKET_KERNEL_TESTAPPS").map(PathBuf::from),
        });
        let embed = match var("DOCKET_KERNEL_EMBED") {
            Some(name) => {
                let addr: std::net::SocketAddr = var("DOCKET_KERNEL_EMBED_ADDR")
                    .as_deref()
                    .unwrap_or("127.0.0.1:11434")
                    .parse()
                    .map_err(|_| "DOCKET_KERNEL_EMBED_ADDR must be an ip:port")?;
                if !addr.ip().is_loopback() {
                    return Err("DOCKET_KERNEL_EMBED_ADDR must be a loopback address".into());
                }
                Some(embed::Embedder { addr, name })
            }
            None => None,
        };
        Ok(Some(Self {
            pageread: pageread::PageReadConfig::from_env(),
            computer: computer::ComputerConfig::from_env()?,
            consent_window: var("DOCKET_KERNEL_CONSENT_WINDOW").map(PathBuf::from),
            key_cmd: var("DOCKET_KERNEL_KEY_CMD"),
            embed,
            workspace,
            actions,
            gmail,
            interpret: var("DOCKET_KERNEL_INTERPRET").as_deref() == Some("on"),
            cognition: var("DOCKET_KERNEL_COGNITION").as_deref() == Some("on"),
            search_first: crate::query::search_first(),
            dir,
            model: Model {
                addr,
                via,
                name: crate::inference::models::planner_model(&var),
                gen_log: var("ALPHA_GEN_LOG").map(PathBuf::from),
                gen_cap,
                timeout: Duration::from_secs(120),
                retry: Retry {
                    repeats: var("DOCKET_KERNEL_MODEL_RETRIES")
                        .and_then(|v| v.parse().ok())
                        .unwrap_or(2)
                        .min(4),
                    ..Retry::default()
                },
                temperature: 0.0,
                seed: 7,
            },
            mailbox: var("DOCKET_KERNEL_MAILBOX").map(PathBuf::from),
            browser: var("DOCKET_KERNEL_BROWSER").map(PathBuf::from),
            web: var("DOCKET_KERNEL_WEB").map(|launcher| web::WebConfig {
                launcher: PathBuf::from(launcher),
                site: var("DOCKET_KERNEL_WEB_SITE").unwrap_or_else(|| "studio".into()),
                headed: var("DOCKET_KERNEL_WEB_HEADED").as_deref() == Some("1"),
                shots: var("DOCKET_KERNEL_WEB_SHOTS").as_deref() == Some("1"),
                vision: match var("DOCKET_KERNEL_VISION").as_deref() {
                    Some("image") => Some(visual::VisionConfig {
                        mode: visual::Mode::Image,
                        ocr: var("DOCKET_KERNEL_OCR").map(PathBuf::from),
                        desk: var("DOCKET_KERNEL_DESK").map(PathBuf::from),
                    }),
                    // Reading text off the picture needs the reader; without it there is nothing to read with.
                    Some("ocr") => var("DOCKET_KERNEL_OCR").map(|o| visual::VisionConfig {
                        mode: visual::Mode::Ocr,
                        ocr: Some(PathBuf::from(o)),
                        desk: var("DOCKET_KERNEL_DESK").map(PathBuf::from),
                    }),
                    _ => None,
                },
            }),
        }))
    }
}

/// A turn that is still being worked on.
struct Active {
    /// The words of the request.
    said: String,
    turn: String,
    request: String,
    /// Fires on an explicit cancel.
    stop: CancelToken,
    /// Fires on cancel and on supersession: a model call for an answer nobody will see is not worth finishing.
    model: CancelToken,
    superseded: AtomicBool,
    task: Mutex<Option<String>>,
}

pub struct Kernel {
    model: Model,
    mail: hub::MailHub,
    interpret: bool,
    cognition: bool,
    search_first: bool,
    browser: Option<PathBuf>,
    web: Option<Arc<web::Web>>,
    pageread: Option<pageread::PageReadConfig>,
    computer: Option<Arc<computer::Computer>>,
    /// The test application on the isolated display, and whether it, not the browser, is what was last opened.
    desk: Option<Arc<web::Web>>,
    desk_front: std::sync::atomic::AtomicBool,
    pub(super) sessions: sessions::Sessions,
    memory: memory::Memory,
    embed: Option<embed::Embedder>,
    dir: PathBuf,
    vault_on: bool,
    /// Changes to memory that have been shown and not yet agreed. They do not outlive the service.
    pending_memory: Mutex<HashMap<String, Vec<memory_turn::Pending>>>,
    vault: vault::Vault,
    clock: clock::Clock,
    schedule: schedule::Schedule,
    /// One pass of due jobs at a time.
    scheduling: AtomicBool,
    actions: Option<Arc<execute::Actions>>,
    workspace: Option<Arc<workspace::Workspace>>,
    approver: Option<Arc<approver::Approver>>,
    view_dir: PathBuf,
    store: store::Store,
    tasks: Tasks,
    worker: WorkerHandle,
    /// Set when this daemon reads the library itself: listing and citation checks then start no worker.
    library: Option<NativeReads>,
    call_timeout: Duration,
    ask_timeout: Duration,
    active: Mutex<HashMap<String, Vec<Arc<Active>>>>,
    /// Document names last listed, for when the engine is too busy to list them again.
    titles: Mutex<Vec<(String, String, String)>>,
    /// What each running turn's follow-up may still lean on, resolved from the conversation store when the turn began.
    /// Per running turn: what the follow-up bound and dropped, and the evidence earlier turns held before it was checked.
    followups: Mutex<HashMap<String, (docket_proto::turn::FollowUp, Vec<store::Evidence>)>>,
    boot: u64,
    counter: AtomicU64,
    work: work::Tasks,
    /// Tasks being worked on now, with what cancels each.
    running: Mutex<HashMap<String, Arc<Active>>>,
    wake: Arc<tokio::sync::Notify>,
    gate: Arc<gate::Gate>,
    /// The browser's current page was opened by a task, so it is not "this page" to the conversation.
    page_by_task: AtomicBool,
    myself: std::sync::OnceLock<std::sync::Weak<Kernel>>,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TurnRequest {
    pub utterance: String,
    pub conversation_id: Option<String>,
    pub session_id: Option<String>,
    /// Proof for a session other than `local`, as issued once by this service.
    pub session_key: Option<String>,
    pub request_id: Option<String>,
    pub channel: Option<String>,
    /// Restrictions chosen in the client. The model can never widen them.
    pub source_id: Option<String>,
    #[serde(default)]
    pub documents: Vec<String>,
    /// For a spoken request: what the recogniser delivered.
    pub heard: Option<Heard>,
    /// `"mail"`: handle this turn only as reading or searching mail. It narrows what is done and permits nothing more.
    pub source: Option<String>,
    /// Ask for the lifecycle as server-sent events, ending with the result.
    #[serde(default)]
    pub stream: bool,
    /// With `stream`: also send `draft` events, the reply as it is written, for a client that will replace it with the
    /// result. Off unless asked for.
    #[serde(default)]
    pub drafts: bool,
}

#[derive(Debug, Clone, Deserialize, serde::Serialize)]
#[serde(deny_unknown_fields)]
pub struct Heard {
    pub raw: String,
    /// The least certain word, 0 to 1, when the recogniser gives it.
    #[serde(default)]
    pub confidence: Option<f64>,
    /// A second recogniser's reading, when one was taken.
    #[serde(default)]
    pub second: Option<String>,
}

type Progress = tokio::sync::mpsc::UnboundedSender<Value>;

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CancelRequest {
    pub scope: CancelScope,
    pub conversation_id: Option<String>,
    pub request_id: Option<String>,
    pub turn_id: Option<String>,
}

#[derive(Debug, Clone, Copy, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum CancelScope {
    /// Stop speaking: the client's job; recorded only.
    Speech,
    /// Drop the answer being prepared; work already dispatched finishes.
    Response,
    /// Stop the named turn's work.
    Task,
    All,
}

fn lock<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(PoisonError::into_inner)
}

fn clip(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}

const PLANNER_TITLES: usize = 30;

/// The user asks for something made up, or for a different one of what they just had.
fn wants_variety(said: &str) -> bool {
    let low = said.to_lowercase();
    let words: Vec<&str> = low.split(|c: char| !c.is_alphanumeric()).collect();
    ["joke", "jokes", "poem", "story", "riddle"]
        .iter()
        .any(|w| words.contains(w))
        || low.contains("another one")
        || low.contains("tell me another")
        || low.contains("a different one")
}
const UNSURE: &str = "the recogniser was unsure of a very short utterance";

fn confirmed_hearing(said: &str, context: &Context) -> Option<String> {
    let yes = |t: &str| {
        matches!(
            t.to_lowercase()
                .trim_matches(|c: char| !c.is_alphanumeric()),
            "yes"
                | "yeah"
                | "yep"
                | "yes please"
                | "yes i did"
                | "i did"
                | "that's right"
                | "correct"
        )
    };
    let asked = context.pending()?;
    (yes(said)
        && asked.notes.iter().any(|n| n == UNSURE)
        && !yes(&asked.original)
        && execute::intent(&asked.normalized) != Some(execute::Intent::ApprovalWords))
    .then(|| asked.original.clone())
}

/// At most `n` names, those sharing the most words with the request first, the rest in the order they came.
fn likeliest(mut names: Vec<String>, said: &str, n: usize) -> Vec<String> {
    if names.len() > n {
        let words = |t: &str| -> std::collections::HashSet<String> {
            t.to_lowercase()
                .split(|c: char| !c.is_alphanumeric())
                .filter(|w| w.len() > 2)
                .map(String::from)
                .collect()
        };
        let asked = words(said);
        names
            .sort_by_cached_key(|name| std::cmp::Reverse(words(name).intersection(&asked).count()));
        names.truncate(n);
    }
    names
}

/// What the current turn may draw on: only published answers whose sources are still there.
struct Context {
    turns: Vec<Turn>,
    /// Which earlier evidence versions this turn may lean on and which were dropped (stale, replaced or out of the client's scope).
    followup: docket_proto::turn::FollowUp,
    /// (turn id, what the user themselves asked) for answers that lapsed, were replaced or are outside the client's selection.
    /// Only the user's own words: neither their answers nor their evidence. They keep "and April?" meaningful after "use the
    /// revised report instead" without carrying any stale figure.
    lapsed: Vec<(String, String)>,
    /// Published, complete turns that a scope switch replaced, after every authorization filter that applies to `turns`. They are
    /// never context for a question; only a change between the version the user left and the one they chose reads them.
    replaced: Vec<Turn>,
}

impl Context {
    fn actions(&self) -> impl Iterator<Item = (&Turn, &Action)> {
        self.turns
            .iter()
            .filter(|t| matches!(t.status, Status::Answered | Status::Abstained))
            .filter_map(|t| t.action.as_ref().map(|a| (t, a)))
    }

    /// (action id, everything said and returned), oldest first, for tracing model-written text.
    fn texts(&self) -> Vec<(String, String)> {
        let mut out: Vec<(String, String)> = self.lapsed.clone();
        out.extend(self.turns.iter().map(|t| {
            let id = t
                .action
                .as_ref()
                .map_or_else(|| t.id.clone(), |a| a.id.clone());
            let args = t
                .action
                .as_ref()
                .map(|a| {
                    a.args
                        .values()
                        .map(|v| v.value.as_str())
                        .collect::<Vec<_>>()
                        .join(" ")
                })
                .unwrap_or_default();
            (id, format!("{} {args} {}", t.original, t.answer))
        }));
        if let Some(p) = self.pending() {
            out.push((p.id.clone(), p.original.clone()));
        }
        out
    }

    /// The latest turn in which the user named this document, or whose answer cited it. A library listing names every
    /// document and so refers to none of them.
    fn referenced(&self, name: &str) -> Option<String> {
        self.turns
            .iter()
            .rev()
            .find(|t| {
                provenance::names_document(&t.original, name)
                    || t.action
                        .as_ref()
                        .is_some_and(|a| a.evidence.iter().any(|e| e.name == name))
            })
            .map(|t| {
                t.action
                    .as_ref()
                    .map_or_else(|| t.id.clone(), |a| a.id.clone())
            })
    }

    fn pending(&self) -> Option<&Turn> {
        self.turns
            .last()
            .filter(|t| t.status == Status::NeedsClarification)
    }

    /// The newest typed question that has not been answered, withdrawn, replaced or left to expire.
    fn open_choice(&self) -> Option<(String, clarify::Clarification)> {
        let at = self.turns.iter().rposition(|t| t.clarification.is_some())?;
        let asked = &self.turns[at];
        let c = asked.clarification.clone()?;
        let settled = self.turns[at + 1..].iter().any(|t| {
            t.settles.as_deref() == Some(asked.id.as_str())
                || t.action
                    .as_ref()
                    .is_some_and(|a| a.tool.starts_with(&format!("{}.", c.capability)))
        });
        (!settled && c.expires_ms >= store::now_ms()).then(|| (asked.id.clone(), c))
    }

    fn state(&self) -> Value {
        let mut actions: Vec<Value> = self.actions().map(|(t, a)| json!({
            "id": a.id, "tool": a.tool,
            "arguments": a.args.iter().map(|(k, v)| (k.clone(), json!(v.value))).collect::<serde_json::Map<_, _>>(),
            "result": if a.brief.is_empty() { clip(&t.answer, CONTEXT_CHARS) } else { clip(&a.brief, CONTEXT_CHARS) },
        })).collect();
        if actions.len() > CONTEXT_ACTIONS {
            actions.drain(..actions.len() - CONTEXT_ACTIONS);
        }
        let chat: Vec<&Turn> = self
            .turns
            .iter()
            .filter(|t| t.grounding == "model")
            .collect();
        let chat: Vec<Value> = chat[chat.len().saturating_sub(CHAT_TURNS)..].iter()
            .map(|t| json!({"user": clip(&t.original, CONTEXT_CHARS), "you": clip(&t.answer, CHAT_CHARS)})).collect();
        let mut state = json!({"recent_actions_oldest_first": actions, "recent_conversation_oldest_first": chat,
                               "last_reply": self.turns.last().map(|t| match t.action.as_ref().filter(|a| !a.brief.is_empty()) {
                                   Some(a) => clip(&a.brief, CONTEXT_CHARS),
                                   None => clip(&t.answer, CONTEXT_CHARS),
                               }).unwrap_or_default()});
        if let Some(p) = self.pending() {
            state["you_asked_and_await_an_answer"] = json!({"question": clip(&p.answer, CONTEXT_CHARS), "about_request": clip(&p.original, CONTEXT_CHARS)});
        }
        state
    }

    /// Published answers that rest on documents or on a calculation, oldest first.
    fn checked(&self) -> Vec<(&Turn, &Action)> {
        self.turns
            .iter()
            .filter(|t| {
                t.status == Status::Answered
                    && matches!(
                        t.grounding.as_str(),
                        "documents" | "computed" | "email" | "web"
                    )
            })
            .filter_map(|t| t.action.as_ref().map(|a| (t, a)))
            .collect()
    }
}

const UNVERIFIED_NOTE: &str = "(an unverified AI calculation was shown; ask again to see it)";

/// A turn as later turns may read it.
fn unread(mut t: Turn) -> Turn {
    if t.grounding == UNVERIFIED_GROUNDING {
        t.answer = UNVERIFIED_NOTE.into();
        t.citations.clear();
        if let Some(a) = &mut t.action {
            a.values.clear();
            a.evidence.clear();
        }
    }
    t
}

const RECALL_LEAD: &str = "From the checked results in this conversation:\n";

fn strip_recall_lead(answer: &str) -> &str {
    answer.strip_prefix(RECALL_LEAD).unwrap_or(answer)
}

/// What a recorded action was about: the words that asked for it and its arguments.
/// The number a word stands for: the 2 of "half of that", the 3 of "a third of it".
fn implied(said: &str, number: &str) -> bool {
    let words: &[&str] = match number {
        "2" => &["half", "halve", "halved", "double", "doubled", "twice"],
        "3" => &["third", "thirds", "triple", "thrice"],
        "4" => &["quarter", "quarters", "quadruple"],
        _ => return false,
    };
    said.to_lowercase()
        .split(|c: char| !c.is_alphanumeric())
        .any(|w| words.contains(&w))
}

/// The last few document questions and answers of this conversation, oldest first and clipped.
fn earlier_answers(context: &Context) -> Vec<docket_proto::api::Turn> {
    let mut found: Vec<_> = context
        .turns
        .iter()
        .rev()
        .filter(|t| !t.unpublished && !t.answer.is_empty())
        .filter(|t| matches!(t.grounding.as_str(), "documents" | "computed"))
        .take(3)
        .map(|t| docket_proto::api::Turn {
            question: t.original.chars().take(500).collect(),
            answer: t.answer.chars().take(1_000).collect(),
        })
        .collect();
    found.reverse();
    found
}

fn about_text(t: &Turn, a: &Action) -> String {
    format!(
        "{} {}",
        t.original,
        a.args
            .values()
            .map(|v| v.value.as_str())
            .collect::<Vec<_>>()
            .join(" ")
    )
}

/// A percentage rounded to two places for reading; the recorded value stays exact.
fn percent(exact: &str) -> String {
    match exact.parse::<f64>() {
        Ok(v) => {
            let short = format!("{v:.2}");
            let short = short
                .trim_end_matches('0')
                .trim_end_matches('.')
                .to_string();
            if short.parse::<f64>().is_ok_and(|s| (s - v).abs() < 1e-9) {
                format!("{short}%")
            } else {
                format!("about {short}%")
            }
        }
        Err(_) => format!("{exact}%"),
    }
}

/// Bare arithmetic in digits and a few spoken operators, or nothing.
fn plain_arithmetic(text: &str) -> Option<String> {
    let mut t = text.to_lowercase();
    for lead in ["what is ", "what's ", "calculate ", "work out "] {
        if let Some(rest) = t.strip_prefix(lead) {
            t = rest.to_string();
        }
    }
    for (word, op) in [
        ("multiplied by", "*"),
        ("divided by", "/"),
        ("plus", "+"),
        ("minus", "-"),
        ("times", "*"),
    ] {
        t = t.replace(word, op);
    }
    let t = t
        .trim()
        .trim_end_matches(['?', '.', '='])
        .trim()
        .to_string();
    let digits = t.bytes().any(|b| b.is_ascii_digit());
    let operator = t.trim_start_matches('-').contains(['+', '-', '*', '/']);
    (digits
        && operator
        && t.chars()
            .all(|c| c.is_ascii_digit() || " +-*/().,".contains(c)))
    .then_some(t)
}

fn plain_inventory(text: &str) -> bool {
    let t = text
        .to_lowercase()
        .replace(" currently", "")
        .replace(" in my library", "");
    matches!(
        t.trim_end_matches(['?', '.', '!']).trim(),
        "list my documents"
            | "list documents"
            | "show my documents"
            | "show me my documents"
            | "what documents do i have"
            | "which documents do i have"
    )
}

const NOT_KEPT: &str = "[not kept: looked like a secret]";

/// "Remember that my password is …": a request to keep something that must not be kept.
fn asks_to_keep_a_secret(said: &str) -> bool {
    let low = said.to_lowercase();
    let low = ["please ", "can you ", "could you ", "hey ", "kivon "]
        .iter()
        .fold(low.trim(), |t, p| t.strip_prefix(p).unwrap_or(t));
    let keeps = [
        "remember",
        "save",
        "note ",
        "keep in mind",
        "make a note",
        "store",
        "memorise",
        "memorize",
        "for future reference",
    ]
    .iter()
    .any(|p| low.starts_with(p))
        || [" remember that", " remember my", " save it", " save this"]
            .iter()
            .any(|p| low.contains(p));
    keeps && memory::secret(said)
}

/// Whether a new request means the running ones are no longer wanted.
fn replaces_running(req: &TurnRequest) -> bool {
    if req.channel.as_deref() == Some("voice") {
        return true;
    }
    let low = req.utterance.trim().to_lowercase();
    let first: String = low
        .chars()
        .take_while(|c| c.is_alphabetic() || *c == '\'')
        .collect();
    matches!(
        first.as_str(),
        "actually" | "no" | "wait" | "sorry" | "stop" | "cancel" | "instead" | "scratch"
    ) || [
        "i meant",
        "i mean",
        "never mind",
        "nevermind",
        "forget it",
        "forget that",
        "not that",
    ]
    .iter()
    .any(|p| low.starts_with(p))
}

fn said_stop(text: &str) -> bool {
    matches!(
        text.to_lowercase().trim_end_matches(['.', '!']).trim(),
        "stop" | "stop speaking" | "stop talking"
    )
}

fn plain_stop(text: &str) -> bool {
    matches!(
        text.to_lowercase().trim_end_matches(['.', '!']).trim(),
        "stop"
            | "stop speaking"
            | "stop talking"
            | "cancel"
            | "cancel that"
            | "never mind"
            | "nevermind"
    )
}

impl Kernel {
    /// Permission for one operation now: the workspace's grant for its own tools, the action grants for the rest.
    fn may(&self, tool: &str, account: &str, resource: &str, session: &str) -> bool {
        if tools::computer_tool(tool) {
            // Only the one window the person selected, and only while it stays selected. `local` is the only session.
            return session == "local"
                && self
                    .computer
                    .as_ref()
                    .is_some_and(|c| c.allows(account, resource));
        }
        if tools::workspace_tool(tool) {
            let operation = if tool.starts_with("workspace.") {
                "write"
            } else {
                "read"
            };
            return self
                .workspace
                .as_ref()
                .is_some_and(|w| w.allowed(operation, account, session));
        }
        self.actions
            .as_ref()
            .is_some_and(|a| a.journal.allowed(tool, account, resource))
    }

    pub fn new(
        cfg: KernelConfig,
        tasks: Tasks,
        worker: WorkerHandle,
        call_timeout: Duration,
        ask_timeout: Duration,
        library: Option<NativeReads>,
    ) -> std::io::Result<Arc<Self>> {
        let web = cfg.web.clone().map(|w| {
            Arc::new(web::Web::new(
                w,
                cfg.dir.join("web"),
                cfg.actions.is_some().then(|| cfg.dir.join("portal-state")),
            ))
        });
        let desk = cfg
            .web
            .as_ref()
            .and_then(|w| Some((w, w.vision.as_ref()?.desk.clone()?)))
            .map(|(w, launcher)| {
                Arc::new(web::Web::new(
                    web::WebConfig {
                        launcher,
                        headed: false,
                        shots: false,
                        ..w.clone()
                    },
                    cfg.dir.join("desk"),
                    None,
                ))
            });
        // Before anything is read: with a key command the records are sealed, without one sealed records are refused.
        let vault = vault::Vault::open(&cfg.dir, cfg.key_cmd.as_deref())?;
        let actions = match &cfg.actions {
            Some(a) => Some(Arc::new(execute::Actions::open(
                a,
                &cfg.dir,
                cfg.mailbox.as_deref(),
                cfg.web.is_some(),
                vault.clone(),
            )?)),
            None => None,
        };
        let boot = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_nanos() as u64)
            .unwrap_or(0);
        let view_dir = cfg.dir.join("view");
        let workspace = match &cfg.workspace {
            Some(w) => Some(Arc::new(workspace::Workspace::open(w, &cfg.dir)?)),
            None => None,
        };
        let work = work::Tasks::open(cfg.dir.join("work"), vault.clone())?;
        let store = store::Store::open(cfg.dir.clone(), vault.clone())?;
        let sessions = sessions::Sessions::open(&cfg.dir)?;
        let memory = memory::Memory::open(cfg.dir.join("memory"), vault.clone())?;
        let schedule = schedule::Schedule::open(cfg.dir.join("schedule"), vault.clone())?;
        let approver = cfg
            .actions
            .as_ref()
            .and_then(|a| a.approver.clone())
            .or_else(|| cfg.consent_window.clone())
            .map(|c| Arc::new(approver::Approver::new(c)));
        // Nothing read through a sign-in outlives the service, even where the sign-in itself is kept in the keyring.
        store.erase_account(None);
        let kernel = Arc::new(Self {
            work,
            running: Mutex::new(HashMap::new()),
            wake: Arc::new(tokio::sync::Notify::new()),
            gate: tasks.gate.clone(),
            page_by_task: AtomicBool::new(false),
            myself: std::sync::OnceLock::new(),
            model: cfg.model,
            mail: hub::MailHub::new(cfg.mailbox, cfg.gmail, &cfg.dir),
            interpret: cfg.interpret,
            cognition: cfg.cognition,
            search_first: cfg.search_first,
            browser: cfg.browser,
            web,
            pageread: cfg.pageread,
            computer: cfg
                .computer
                .filter(|_| cfg.actions.is_some())
                .map(|c| Arc::new(computer::Computer::new(c))),
            desk,
            desk_front: Default::default(),
            sessions,
            memory,
            embed: cfg.embed,
            dir: cfg.dir.clone(),
            vault_on: vault.on(),
            pending_memory: Mutex::new(Self::load_pending(&cfg.dir, &vault)),
            vault: vault.clone(),
            clock: clock::Clock::new(&cfg.dir),
            schedule,
            scheduling: AtomicBool::new(false),
            actions,
            workspace,
            approver,
            view_dir,
            store,
            tasks,
            worker,
            library,
            call_timeout,
            ask_timeout,
            active: Mutex::new(HashMap::new()),
            titles: Mutex::new(vec![]),
            followups: Mutex::new(HashMap::new()),
            boot,
            counter: AtomicU64::new(1),
        });
        let _ = kernel.myself.set(Arc::downgrade(&kernel));
        kernel.supervise();
        Ok(kernel)
    }

    fn test_approval(&self) -> bool {
        self.actions.as_ref().is_some_and(|a| a.test_approval())
    }

    fn id(&self, kind: &str) -> String {
        format!(
            "{kind}-{:x}-{}",
            self.boot,
            self.counter.fetch_add(1, Ordering::Relaxed)
        )
    }

    /// Do what the owner agreed to. Forgetting also erases every reply that quoted what is gone.
    fn apply_memory(
        &self,
        session: &str,
        change: memory_turn::Change,
    ) -> Result<(Vec<String>, String), &'static str> {
        use memory_turn::Change;
        match change {
            Change::Save(mut r) => {
                let now = self.clock.now();
                (r.created_ms, r.observed_ms) = (now, now);
                let replaced = r.supersedes.is_some();
                let saved = self.memory.save(*r)?;
                self.store.journal("memory_saved", json!({"id": saved.id}));
                Ok((
                    vec![saved.id.clone()],
                    format!(
                        "{} \u{201c}{}\u{201d}.",
                        if replaced {
                            "Updated. I now remember"
                        } else {
                            "Saved:"
                        },
                        saved.statement()
                    ),
                ))
            }
            Change::Schedule(mut job) => {
                job.created_ms = self.clock.now();
                // A newer reminder about the same thing replaces the older one.
                for old in self.schedule.jobs(Some(session)).iter().filter(|j| {
                    j.open()
                        && j.kind == job.kind
                        && j.memory_id.is_some()
                        && j.memory_id == job.memory_id
                }) {
                    self.schedule
                        .update(session, &old.id, |j| j.state = schedule::State::Cancelled);
                }
                self.schedule.add(&job)?;
                self.store.journal("job_scheduled", json!({"id": job.id}));
                self.wake.notify_one();
                Ok((vec![], format!("Scheduled. {}.", job.say())))
            }
            Change::Forget(ids) => {
                // What they said, taken before they go, so that derived text quoting them can be found.
                let held = self.memory.all(session);
                let gone = self.memory.forget(session, &ids);
                let said: Vec<String> = held
                    .iter()
                    .filter(|r| gone.contains(&r.id))
                    .map(|r| r.statement())
                    .collect();
                self.schedule.forget(session, &gone, &said);
                self.store.erase_memories(&gone, &said);
                lock(&self.pending_memory)
                    .entry(session.to_string())
                    .or_default()
                    .retain(|p| !gone.contains(&p.id));
                self.save_pending();
                self.store
                    .journal("memory_forgotten", json!({"count": gone.len()}));
                if gone.is_empty() {
                    return Err("there was nothing left to forget");
                }
                Ok((
                    gone.clone(),
                    format!(
                        "Forgotten: {} saved {}.",
                        gone.len(),
                        if gone.len() == 1 { "entry" } else { "entries" }
                    ),
                ))
            }
            Change::Mark(id, to) => {
                if !self.memory.mark(session, &id, to) {
                    return Err("that memory is not there any more");
                }
                Ok((vec![id], "Marked. I won't treat it as current.".into()))
            }
        }
    }

    /// The daemon removed documents: nothing answered from them may be shown or used again.
    pub fn revoke(&self, version_ids: &[String]) {
        let n = self.store.revoke_versions(version_ids);
        // What was saved out of those documents goes with them.
        self.memory.withdraw_versions(version_ids);
        self.revoke_tasks(version_ids);
        self.store.journal("revoked", json!({"answers": n}));
    }

    // ---- turns ------------------------------------------------------------------------------------------------------
    pub async fn turn(self: Arc<Self>, req: TurnRequest) -> Result<Value, &'static str> {
        self.turn_with(req, None).await
    }

    async fn turn_with(
        self: Arc<Self>,
        mut req: TurnRequest,
        progress: Option<Progress>,
    ) -> Result<Value, &'static str> {
        let started = Instant::now();
        if req.utterance.trim().is_empty() || req.utterance.chars().count() > MAX_UTTERANCE_CHARS {
            return Err("a message holds 1 to 8000 characters; import longer text as a document and ask about it");
        }
        if req.source.as_deref().is_some_and(|s| s != "mail") {
            return Err("source may only be \"mail\"");
        }
        let session = req.session_id.clone().unwrap_or_else(|| "local".into());
        let request = req.request_id.clone().unwrap_or_else(|| self.id("r"));
        if ![&session, &request].into_iter().all(|s| store::valid_id(s)) {
            return Err("ids may hold letters, digits, - and _");
        }
        if !self.sessions.admits(&session, req.session_key.as_deref()) {
            return Err("that session needs its own key");
        }
        // A client that names no conversation continues the session's current one.
        let mut conv = req
            .conversation_id
            .clone()
            .or_else(|| self.store.current(&session))
            .unwrap_or_else(|| self.id("c"));
        // A client that only ever continues "the current one" is moved on to a new conversation when that one is full.
        let mut rolled_over = false;
        if req.conversation_id.is_none()
            && self
                .store
                .load(&conv)
                .is_some_and(|c| c.turns.len() >= store::MAX_TURNS)
        {
            conv = self.id("c");
            rolled_over = true;
        }
        if !store::valid_id(&conv) {
            return Err("ids may hold letters, digits, - and _");
        }
        if self.store.damaged(&conv) {
            return Err("that conversation's record is damaged; start a new one");
        }
        match self.store.load(&conv) {
            Some(c) if c.session != session => {
                return Err("that conversation belongs to another session")
            }
            Some(c) => {
                if let Some(t) = c.turns.iter().find(|t| t.request_id == request) {
                    let mut t = t.clone();
                    if t.path == plan::PLAN {
                        plan::compose(&mut t, &c.turns);
                    }
                    return Ok(
                        json!({"conversation_id": conv, "turn": t, "duplicate": true, "answer_status": t.outcome}),
                    );
                }
                if c.turns.len() >= store::MAX_TURNS {
                    return Err("that conversation is full; start a new one");
                }
            }
            None if self.store.count() >= store::MAX_CONVERSATIONS => {
                return Err("too many stored conversations; delete some first")
            }
            None => {}
        }

        let active = Arc::new(Active {
            said: req.utterance.clone(),
            turn: self.id("tr"),
            request: request.clone(),
            stop: CancelToken::new(),
            model: CancelToken::new(),
            superseded: AtomicBool::new(false),
            task: Mutex::new(None),
        });
        {
            let mut map = lock(&self.active);
            let live = map.entry(conv.clone()).or_default();
            // A second question does not throw the first one's answer away. Only a correction, a re-ask or (in speech,
            // where talking over an answer means it is not wanted) any new request replaces what is running.
            for older in live.iter() {
                if replaces_running(&req) || older.said == req.utterance {
                    self.supersede(older);
                }
            }
            live.push(active.clone());
        }
        let mut turn = Turn::new(
            active.turn.clone(),
            request,
            &req.utterance,
            req.channel.as_deref().unwrap_or("typed"),
        );
        turn.heard = req
            .heard
            .as_ref()
            .and_then(|h| serde_json::to_value(h).ok());
        // A secret somebody asked to have kept is refused before it is written anywhere.
        let secret = asks_to_keep_a_secret(&turn.original);
        if secret {
            turn.original = NOT_KEPT.into();
            turn.normalized = NOT_KEPT.into();
            turn.heard = None;
            req.utterance = NOT_KEPT.into();
            req.heard = None;
        }
        // A spoken request names no documents. It is held to the ones ticked in the window, which only narrows what is read.
        let spoken = turn.channel == "voice";
        let mut inherited = false;
        let saved = self.store.update(&conv, &session, |c| {
            if !spoken {
                c.scope = req.documents.clone();
            } else if req.documents.is_empty() && req.source_id.is_none() && !c.scope.is_empty() {
                req.documents = c.scope.clone();
                inherited = true;
            }
            c.turns.push(turn.clone())
        });
        if saved.is_ok() && (rolled_over || self.store.current(&session).is_none()) {
            let _ = self.store.set_current(&session, &conv);
        }
        self.store.journal(
            "turn_accepted",
            json!({"conversation": conv, "turn": turn.id, "channel": turn.channel}),
        );
        let mut run = Run {
            k: &self,
            active: &active,
            conv: conv.clone(),
            session: session.clone(),
            events: vec!["turn_accepted".into()],
            calls: 0,
            progress,
            drafts: req.stream && req.drafts,
            draft: None,
            cut_off: false,
            background: false,
            chosen: None,
            reading: Default::default(),
            near: vec![],
            authz: Authz::of(&req),
            in_plan: false,
            unavailable: false,
            steps: vec![],
        };
        let disconnects = self.mail.disconnects();
        run.send(
            "turn_accepted",
            json!({"conversation_id": conv, "turn_id": turn.id}),
        );
        if inherited {
            turn.notes
                .push("only the documents ticked in the window were searched".into());
        }
        if saved.is_ok() && secret {
            run.end(&mut turn, Status::Denied, "That looks like a password, key or token. I don't store those, and I haven't kept the message either.");
        } else if saved.is_ok() {
            run.turn(&req, &mut turn).await;
            if run.cut_off && turn.grounding == "model" && turn.status == Status::Answered {
                turn.answer.push_str("\n\n(This reply reached its length limit and stops early. Ask me to continue for the rest.)");
                turn.notes
                    .push("the reply was cut off at its length limit".into());
            }
            run.memory_against_live(&mut turn);
        } else {
            run.end(
                &mut turn,
                Status::Failed,
                "I couldn't record the request, so I did nothing.",
            );
        }

        let events = std::mem::take(&mut run.events);
        let calls = run.calls;
        let steps = std::mem::take(&mut run.steps);
        {
            let mut map = lock(&self.active);
            if let Some(live) = map.get_mut(&conv) {
                live.retain(|a| a.turn != active.turn);
                if live.is_empty() {
                    map.remove(&conv);
                }
            }
        }
        if !self.close_turn(&active, &conv, &session, &mut turn, disconnects) {
            return Err("the result could not be recorded");
        }
        if turn.path == plan::PLAN {
            if turn.unpublished {
                self.withdraw_steps(&conv, &session, &turn.id);
            }
            if let Some(c) = self.store.load(&conv) {
                plan::compose(&mut turn, &c.turns);
            }
        }
        // The envelope records this turn by reference (ids, the authoritative store, the scope the client chose).
        let mut envelope =
            docket_proto::turn::TurnEnvelope::new(turn.id.clone(), req.utterance.clone());
        envelope.session_id = Some(session.clone());
        envelope.context = Some(docket_proto::turn::ConversationRef {
            store: "kernel".into(),
            conversation_id: conv.clone(),
        });
        // What the turn actually read: the client's own selection, else the one version the turn was bound to (named in the
        // question, chosen in a follow-up, or kept from an earlier choice). Nothing is claimed for a turn that read the whole library.
        envelope.scope = docket_proto::turn::EvidenceScope {
            source_id: req.source_id.clone(),
            document_ids: if req.documents.is_empty() {
                turn.thread
                    .as_ref()
                    .and_then(|t| t.pin.as_ref())
                    .map(|(id, _)| vec![id.clone()])
                    .unwrap_or_default()
            } else {
                req.documents.clone()
            },
        };
        envelope.cancel_id = Some(turn.request_id.clone());
        envelope.generations.calls_used = calls;
        envelope.capability = turn.action.as_ref().map(|a| a.tool.clone());
        envelope.tool_results = turn
            .action
            .iter()
            .chain(&steps)
            .map(|a| docket_proto::turn::ToolResult {
                tool: a.tool.clone(),
                status: format!("{:?}", a.status).to_lowercase(),
                action_id: Some(a.id.clone()),
            })
            .collect();
        envelope.state = docket_proto::turn::ExecutionState::Finished;
        envelope.outcome = turn
            .outcome
            .as_deref()
            .and_then(docket_proto::turn::AnswerOutcome::parse);
        let (mut followup, held) = lock(&self.followups).remove(&turn.id).unwrap_or_default();
        envelope::note_replacements(
            &mut followup,
            &held,
            turn.action
                .as_ref()
                .map(|a| a.evidence.as_slice())
                .unwrap_or_default(),
        );
        // What stays out of scope is recorded by the action that leaned on it, never by the name or version of a document the client did not select.
        envelope::redact_out_of_scope(&mut followup);
        if let Some(stored) = self.store.load(&conv) {
            followup.superseded = envelope::superseded_by(&stored.turns, &turn.id);
        }
        envelope.followup = Some(followup);
        self.store.journal("turn_finished", json!({"conversation": conv, "turn": turn.id, "status": turn.status, "model_calls": calls, "outcome": envelope.outcome}));
        let notices = if turn.grounding == "tasks" {
            vec![]
        } else {
            self.notices(&conv)
        };
        Ok(
            json!({"notices": notices, "conversation_id": conv, "turn": turn, "events": events, "model_calls": calls, "elapsed_ms": started.elapsed().as_millis() as u64, "answer_status": envelope.outcome, "envelope": envelope}),
        )
    }

    /// Close one turn: what a stop or a newer request did to it, what is left waiting, and its record. False when it
    /// could not be written.
    fn close_turn(
        &self,
        active: &Active,
        conv: &str,
        session: &str,
        turn: &mut Turn,
        disconnects: u64,
    ) -> bool {
        if active.superseded.load(Ordering::SeqCst) {
            turn.status = Status::Superseded;
            turn.answer.clear();
            turn.citations.clear();
            turn.drop_answer_details();
            turn.unpublished = true;
        }
        // An explicit cancel is what the user asked for, whether or not a newer request also replaced this one.
        if active.stop.is_cancelled() {
            turn.status = Status::Cancelled;
            turn.answer = "That was cancelled, so there is no answer.".into();
            turn.citations.clear();
            turn.drop_answer_details();
            turn.unpublished = true;
        }
        if turn.status == Status::Superseded || turn.status == Status::Cancelled {
            if let Some(a) = &mut turn.action {
                a.status = turn.status;
            }
        }
        // A proposal nobody was shown is not left waiting for approval.
        if let (Some(a), true) = (
            &self.actions,
            matches!(turn.status, Status::Superseded | Status::Cancelled),
        ) {
            for r in a
                .journal
                .list(Some(conv))
                .into_iter()
                .filter(|r| r.turn == turn.id)
            {
                a.cancel(&r.id);
            }
        }
        let waiting = self.awaits_yes(session, turn);
        turn.asked_yes |= waiting && turn.status == Status::NeedsClarification;
        self.store
            .amend(conv, |c| {
                // Looked at under the store's lock: a disconnect either shows here or erases this turn after it is written.
                if self.mail.disconnects() != disconnects
                    && turn
                        .source_account
                        .as_deref()
                        .is_some_and(|a| a.contains('@'))
                {
                    store::erase(turn);
                    turn.notes.clear();
                    turn.status = Status::Failed;
                    turn.answer = "The mail account was disconnected, so I haven't used it.".into();
                }
                // The closed outcome is recorded with the turn, so a reloaded conversation shows the same status.
                if turn.path != plan::PLAN {
                    turn.outcome = envelope::final_outcome(turn).map(|o| o.as_str().to_string());
                }
                // A change that only waits for the owner's yes has not failed to be answered: it carries no outcome.
                if turn.status == Status::NeedsClarification && waiting {
                    turn.outcome = None;
                }
                // The status is never more favourable than the outcome: an answer the engine called insufficient, unsupported or
                // a clarification is not stored as an answered turn.
                turn.status = envelope::reconcile(turn.status, turn.outcome.as_deref());
                if let Some(a) = &mut turn.action {
                    a.status = envelope::reconcile(a.status, turn.outcome.as_deref());
                }
                if let Some(t) = c.turns.iter_mut().find(|t| t.id == turn.id) {
                    *t = turn.clone();
                }
            })
            .is_ok()
    }

    /// Nobody was shown what the steps of a stopped or replaced message found: none of it is kept or left waiting.
    fn withdraw_steps(&self, conv: &str, session: &str, parent: &str) {
        let of = |t: &Turn| t.step.as_ref().is_some_and(|l| l.parent == parent);
        let Some(c) = self.store.load(conv) else {
            return;
        };
        let mine: Vec<&Turn> = c.turns.iter().filter(|t| of(t)).collect();
        if let Some(a) = &self.actions {
            for r in a.journal.list(Some(conv)) {
                if mine.iter().any(|t| t.id == r.turn) {
                    a.cancel(&r.id);
                }
            }
        }
        if let Some(held) = lock(&self.pending_memory).get_mut(session) {
            held.retain(|p| !mine.iter().any(|t| t.memories.contains(&p.id)));
        }
        self.save_pending();
        let _ = self.store.amend(conv, |c| {
            for t in c.turns.iter_mut().filter(|t| of(t)) {
                t.unpublished = true;
                t.citations.clear();
                t.drop_answer_details();
                t.answer.clear();
            }
        });
    }

    /// The newer request replaces this one: its answer is never published, and its execution is cancelled, running or
    /// queued, so that the replacement does not wait behind work nobody wants.
    fn supersede(&self, a: &Active) {
        a.superseded.store(true, Ordering::SeqCst);
        a.model.cancel(CancelSource::User);
        self.cancel_task(a);
    }

    fn stop(&self, a: &Active) {
        a.stop.cancel(CancelSource::User);
        a.model.cancel(CancelSource::User);
        self.cancel_task(a);
    }

    fn cancel_task(&self, a: &Active) {
        if let Some(task) = lock(&a.task).clone() {
            self.tasks
                .registry
                .request_cancel(&task, CancelSource::User);
            self.store
                .journal("cancel_requested", json!({"turn": a.turn, "task": task}));
        }
    }

    pub fn cancel(&self, req: &CancelRequest) -> usize {
        let map = lock(&self.active);
        let chosen: Vec<Arc<Active>> = map
            .iter()
            .filter(|(c, _)| req.conversation_id.as_ref().is_none_or(|want| want == *c))
            .flat_map(|(_, v)| v.iter())
            .filter(|a| {
                req.scope == CancelScope::All
                    || req.request_id.as_ref().is_some_and(|r| *r == a.request)
                    || req.turn_id.as_ref().is_some_and(|t| *t == a.turn)
                    || (req.request_id.is_none()
                        && req.turn_id.is_none()
                        && req.conversation_id.is_some())
            })
            .cloned()
            .collect();
        drop(map);
        for a in &chosen {
            match req.scope {
                CancelScope::Speech => {}
                CancelScope::Response => self.supersede(a),
                CancelScope::Task | CancelScope::All => self.stop(a),
            }
            self.store.journal(
                "cancel",
                json!({"turn": a.turn, "scope": format!("{:?}", req.scope).to_lowercase()}),
            );
        }
        // Stopping work also stops a change that has not reached its commit point. A proposal waits for its own answer.
        if let (Some(actions), true) = (
            &self.actions,
            matches!(req.scope, CancelScope::Task | CancelScope::All),
        ) {
            for r in actions
                .journal
                .list(req.conversation_id.as_deref())
                .into_iter()
                .filter(|r| matches!(r.state, actions::State::Executing))
            {
                actions.cancel(&r.id);
            }
        }
        chosen.len()
    }

    /// Say once, in the conversation that asked, that a task stopped or needs something. No result is included.
    fn notices(&self, conv: &str) -> Vec<String> {
        let mut out = vec![];
        for t in self
            .work
            .all()
            .into_iter()
            .filter(|t| t.origin == conv && !t.announced)
        {
            let what = match t.state {
                work::State::Completed => "has finished",
                work::State::Failed => "could not finish",
                work::State::WaitingApproval => "is waiting for your approval",
                work::State::WaitingClarification => "has a question for you",
                work::State::Interrupted => "was interrupted",
                work::State::OutcomeUnknown => "ended with an unknown outcome",
                _ => continue,
            };
            out.push(format!("Task {} {what}.", t.number));
            self.work.update(&t.id, |t| t.announced = true);
        }
        out
    }

    pub(super) fn arc_self(&self) -> Option<Arc<Kernel>> {
        self.myself.get().and_then(std::sync::Weak::upgrade)
    }

    // ---- context ----------------------------------------------------------------------------------------------------
    /// Whether the cited evidence is still authorised and unchanged, asked of the worker that owns it.
    async fn still_valid(&self, e: &Evidence) -> Option<bool> {
        if e.version_id.starts_with("mail:") {
            return self.mail.unchanged(e).await;
        }
        let native = match &self.library {
            Some(library) => match library.state().await {
                ReadState::Ready => Some(library),
                // It cannot be checked until the removal is finished.
                ReadState::Held => return None,
                ReadState::Worker => None,
            },
            None => None,
        };
        if native.is_none()
            && !self
                .worker
                .meta()
                .features
                .iter()
                .any(|f| f == "evidence.v1")
        {
            return None;
        }
        if e.version_id.starts_with("web:") {
            return Some(true);
        }
        let params = json!({"chunk_id": e.chunk_id, "allowed_version_ids": [e.version_id], "before": 0, "after": 0});
        let limit = self.call_timeout.min(Duration::from_secs(3));
        let out = match native {
            Some(library) => library.evidence(&params, limit).await.ok()?,
            None => self
                .worker
                .call("evidence.get", params, CallOpts::soft(limit))
                .await
                .ok()?,
        };
        Some(out["outcome"] == "ok")
    }

    /// The conversation as it may be used now. Answers whose sources are gone are erased; answers that cannot be checked
    /// right now are left out of this turn.
    async fn context(&self, conv: &str, session: &str, before: Option<&str>) -> Context {
        self.context_scoped(conv, session, before, None).await
    }

    /// As `context`; `allowed` is the set of stable document IDs the client's own selection permits. Evidence from any other
    /// document is not carried into the turn (it is neither revoked nor shown), and says so in the follow-up record.
    async fn context_scoped(
        &self,
        conv: &str,
        session: &str,
        before: Option<&str>,
        allowed: Option<&std::collections::HashSet<String>>,
    ) -> Context {
        let Some(c) = self.store.load(conv) else {
            return Context {
                turns: vec![],
                followup: Default::default(),
                lapsed: vec![],
                replaced: vec![],
            };
        };
        let mut seen: HashMap<String, Option<bool>> = HashMap::new();
        let mut gone = vec![];
        let mut unsure = vec![];
        let with_evidence: Vec<&Action> = c
            .turns
            .iter()
            .filter_map(|t| t.action.as_ref())
            .filter(|a| !a.evidence.is_empty())
            .collect();
        for a in with_evidence.iter().rev().take(CONTEXT_ACTIONS) {
            for e in &a.evidence {
                let v = match seen.get(&e.version_id) {
                    Some(v) => *v,
                    None => {
                        // The worker may be restarting after a cancellation. Wait briefly rather than drop the context.
                        let mut v = self.still_valid(e).await;
                        for _ in 0..10 {
                            if v.is_some() {
                                break;
                            }
                            tokio::time::sleep(Duration::from_millis(300)).await;
                            v = self.still_valid(e).await;
                        }
                        seen.insert(e.version_id.clone(), v);
                        v
                    }
                };
                match v {
                    Some(false) => gone.push(a.id.clone()),
                    None => unsure.push(a.id.clone()),
                    Some(true) => {}
                }
            }
        }
        // The one version-binding resolver, over the one conversation store, before anything is revoked: what is still
        // valid and permitted is in scope; everything else a follow-up might lean on is recorded as dropped.
        let mut scope = envelope::ScopeVersions::new();
        for e in c
            .turns
            .iter()
            .filter_map(|t| t.action.as_ref())
            .flat_map(|a| a.evidence.iter())
        {
            let permitted = allowed.is_none_or(|names| {
                e.version_id.starts_with("mail:")
                    || e.version_id.starts_with("web:")
                    || names.contains(&e.document_id)
            });
            if !permitted || seen.get(&e.version_id) != Some(&Some(true)) {
                continue;
            }
            // Two valid versions of one name: the first keeps the name, later ones are kept under the version.
            let key = if e.document_id.is_empty() {
                e.version_id.clone()
            } else {
                e.document_id.clone()
            };
            scope.insert(key, e.version_id.clone());
        }
        let mut followup = envelope::resolve_followup(&c.turns, &scope);
        followup.bound.retain(|b| !unsure.contains(&b.action_id));
        let barred: Vec<String> = followup
            .dropped
            .iter()
            .map(|d| d.action_id.clone())
            .collect();
        let c = if gone.is_empty() {
            c
        } else {
            self.store
                .update(conv, session, |c| {
                    store::revoke_in(c, gone.clone());
                    c.clone()
                })
                .unwrap_or(c)
        };
        let lapsed = c
            .turns
            .iter()
            .take_while(|t| Some(t.id.as_str()) != before)
            .filter(|t| {
                !t.unpublished
                    && t.path != plan::PLAN
                    && !t.original.is_empty()
                    && matches!(t.status, Status::Answered | Status::Abstained)
                    && (t.revoked
                        || t.action
                            .as_ref()
                            .is_some_and(|a| barred.contains(&a.id) || gone.contains(&a.id)))
            })
            .map(|t| (t.id.clone(), t.original.clone()))
            .collect();
        // An unverified calculation is for the person to read, never for a later turn or a model: what follows sees that
        // one was shown, and none of its words, figures or sources.
        let unverified: Vec<String> = c
            .turns
            .iter()
            .filter(|t| t.grounding == UNVERIFIED_GROUNDING)
            .filter_map(|t| t.action.as_ref().map(|a| a.id.clone()))
            .collect();
        followup
            .bound
            .retain(|b| !unverified.contains(&b.action_id));
        let turns: Vec<Turn> = c
            .turns
            .into_iter()
            .map(unread)
            .take_while(|t| Some(t.id.as_str()) != before)
            .filter(|t| !t.unpublished && !t.revoked && t.status != Status::Running)
            .filter(|t| t.path != plan::PLAN)
            .filter(|t| {
                t.action.as_ref().is_none_or(|a| {
                    !unsure.contains(&a.id) && !a.derived_from.iter().any(|d| unsure.contains(d))
                })
            })
            .filter(|t| t.action.as_ref().is_none_or(|a| !barred.contains(&a.id)))
            // Nothing an earlier turn said about a document outside the client's selection reaches the planner.
            .filter(|t| {
                t.action.as_ref().is_none_or(|a| {
                    a.evidence.iter().all(|e| {
                        allowed.is_none_or(|names| {
                            e.version_id.starts_with("mail:")
                                || e.version_id.starts_with("web:")
                                || names.contains(&e.document_id)
                        })
                    })
                })
            })
            .collect();
        // A scope switch replaced these: the figures of the version the user left are never carried forward as context.
        let (turns, replaced): (Vec<Turn>, Vec<Turn>) = turns.into_iter().partition(|t| {
            t.thread
                .as_ref()
                .is_none_or(|th| th.superseded_by.is_none())
        });
        Context {
            turns: self.with_earlier(turns, session),
            followup,
            lapsed,
            replaced,
        }
    }

    /// Document names for the planner. It never holds a turn up: a busy engine means the last list is used.
    /// The cache holds identities with their source so that the client's selection is applied on every read.
    async fn titles(&self, authz: &Authz, said: &str) -> Vec<String> {
        // The wait is bounded here: a call queued behind a long question has not started its own timeout yet.
        let limit = 500;
        let call = self.list_call(limit, CallOpts::soft(self.call_timeout));
        let got = tokio::time::timeout(Duration::from_millis(300), call).await;
        if let Some(d) = got
            .ok()
            .and_then(Result::ok)
            .and_then(|v| serde_json::from_value::<DocumentsResponse>(v).ok())
        {
            *lock(&self.titles) = d
                .documents
                .into_iter()
                .filter(|d| d.status == DocumentStatus::Ready)
                .map(|d| (d.document_id, d.source_id, d.name))
                .collect();
        }
        let names: Vec<String> = lock(&self.titles)
            .iter()
            .filter(|(id, src, _)| {
                (authz.documents.is_empty() || authz.documents.contains(id))
                    && authz.source.as_ref().is_none_or(|s| s == src)
            })
            .map(|t| t.2.clone())
            .collect();
        if authz.selected() {
            return names;
        }
        likeliest(names, said, PLANNER_TITLES)
    }

    /// `documents.list`, from the daemon's own reader in native mode, else from the worker.
    async fn list_call(&self, limit: u64, opts: CallOpts) -> Result<Value, CallError> {
        let params = json!({ "limit": limit });
        let native = match &self.library {
            Some(library) if library.state().await != ReadState::Worker => Some(library),
            _ => None,
        };
        match native {
            Some(library) => library
                .documents(&params, opts.timeout)
                .await
                .map_err(ReadError::into_call_error),
            None => self.worker.call("documents.list", params, opts).await,
        }
    }

    /// The documents that can be asked about now, as the worker lists them.
    async fn library(&self) -> Result<Vec<docket_proto::documents::DocumentInfo>, ()> {
        let mut got = self
            .list_call(500, CallOpts::timeout(self.call_timeout))
            .await;
        for _ in 0..10 {
            if got.is_ok() {
                break;
            }
            tokio::time::sleep(Duration::from_millis(300)).await;
            got = self
                .list_call(500, CallOpts::timeout(self.call_timeout))
                .await;
        }
        let v = got.map_err(|_| ())?;
        let d: DocumentsResponse = serde_json::from_value(v).map_err(|_| ())?;
        Ok(d.documents
            .into_iter()
            .filter(|d| d.status == DocumentStatus::Ready)
            .collect())
    }
}

/// How a question put to the document engine ended.
struct Ran {
    result: Option<AskResult>,
    /// The task's own error: (code, message).
    error: Option<(String, String)>,
    cancelled: bool,
    exit: Option<Value>,
}

#[allow(clippy::large_enum_variant)]
enum Asked {
    /// Cancelled while waiting for the generation slot.
    NoSlot,
    Busy,
    Lost,
    Ran(Ran),
}

/// The working state of one turn.
struct Run<'a> {
    k: &'a Kernel,
    active: &'a Active,
    conv: String,
    session: String,
    events: Vec<String>,
    calls: u32,
    progress: Option<Progress>,
    /// The waiting client asked for drafts; `draft` is set while a reply that may be shown early is being written.
    drafts: bool,
    draft: Option<Arc<draft::Draft>>,
    /// The last generation of this turn stopped at its length limit.
    cut_off: bool,
    /// A task's step, which gives way to requests a person is waiting on.
    background: bool,
    /// The one argument a clarification supplied: what was missing, and the candidate chosen.
    chosen: Option<(String, String)>,
    /// What is being carried out, kept so that a question about it can resume it.
    reading: cognition::Reading,
    /// Saved records close in meaning to this request, for when its words find none.
    near: Vec<memory::Record>,
    /// The client's own selection: bounds every library listing, name and candidate this turn may use.
    authz: Authz,
    /// A step of a plan (or of a task) is not planned again.
    in_plan: bool,
    /// The request was refused because a part it needs is not switched on.
    unavailable: bool,
    /// The actions the steps of this turn's plan ran.
    steps: Vec<Action>,
}

/// The documents a turn is authorized to see. Empty means the whole library, still limited to what the worker lists as ready.
#[derive(Default, Clone)]
pub(super) struct Authz {
    documents: Vec<String>,
    source: Option<String>,
}

impl Authz {
    fn of(req: &TurnRequest) -> Self {
        Authz {
            documents: req.documents.clone(),
            source: req.source_id.clone(),
        }
    }

    pub(super) fn selected(&self) -> bool {
        !self.documents.is_empty() || self.source.is_some()
    }

    fn permits(&self, d: &docket_proto::documents::DocumentInfo) -> bool {
        (self.documents.is_empty() || self.documents.contains(&d.document_id))
            && self.source.as_ref().is_none_or(|s| *s == d.source_id)
    }
}

impl Run<'_> {
    /// The documents this turn is authorized to use. Authorization is applied here, before any name leaves this function.
    pub(super) async fn library(&self) -> Result<Vec<docket_proto::documents::DocumentInfo>, ()> {
        Ok(self
            .k
            .library()
            .await?
            .into_iter()
            .filter(|d| self.authz.permits(d))
            .collect())
    }

    /// The worker's opt-in trace, bounded and scoped to this turn's authorization before it reaches the turn: any string naming a
    /// document outside the client's selection is replaced, and with the library unreadable no trace is kept (the check cannot be made).
    pub(super) async fn guard_trace(&self, r: &mut AskResult) {
        if r.diagnostic_trace.is_none() {
            return;
        }
        match self.k.library().await {
            Ok(all) => {
                let withheld: Vec<String> = all
                    .into_iter()
                    .filter(|d| !self.authz.permits(d))
                    .flat_map(|d| [d.name, d.document_id])
                    .collect();
                r.guard_trace(true, &withheld);
            }
            Err(()) => r.diagnostic_trace = None,
        }
    }

    pub(super) async fn inventory(&self) -> Result<Vec<(String, String)>, ()> {
        Ok(self
            .library()
            .await?
            .into_iter()
            .map(|d| (d.document_id, d.name))
            .collect())
    }

    /// Document names for the planner, authorized only.
    pub(super) async fn titles(&self, said: &str) -> Vec<String> {
        self.k.titles(&self.authz, said).await
    }
}

impl Run<'_> {
    pub(super) fn style(&self, turn: &Turn) -> style::Style {
        let held = self.k.memory.preferences(&self.session, self.k.clock.now());
        style::of(held.iter().map(|r| r.value.as_str()), &turn.original)
    }

    /// Embed what this session has saved and not yet embedded, then the question.
    pub(super) async fn look_near(&mut self, words: &str) {
        let Some(e) = self.k.embed.as_ref() else {
            return;
        };
        let now = self.k.clock.now();
        if !self.k.memory.enabled(&self.session) || self.k.memory.all(&self.session).is_empty() {
            return;
        }
        // A turn embeds only a few itself. After a restart there may be hundreds, and nobody should wait for them all.
        let mut missing = self.k.memory.unembedded(&self.session, now);
        let rest = missing.split_off(missing.len().min(FOREGROUND_EMBEDDINGS));
        if !missing.is_empty() {
            let texts: Vec<String> = missing.iter().map(|b| b.1.clone()).collect();
            let call = self
                .k
                .gate
                .run(self.background, &self.active.model, e.embed(&texts));
            let Some(Some(vectors)) = call.await else {
                return;
            };
            self.k
                .memory
                .put_vectors(missing.into_iter().map(|b| b.0).zip(vectors).collect());
        }
        if !rest.is_empty() && !self.k.memory.filling.swap(true, Ordering::SeqCst) {
            match self.arc() {
                Some(k) => {
                    tokio::spawn(async move {
                        if let Some(e) = k.embed.as_ref() {
                            for batch in rest.chunks(FOREGROUND_EMBEDDINGS) {
                                let texts: Vec<String> =
                                    batch.iter().map(|b| b.1.clone()).collect();
                                // Behind anyone's turn: nobody is waiting for these.
                                let never = CancelToken::new();
                                let call = k.gate.run(true, &never, e.embed(&texts));
                                let Some(Some(vectors)) = call.await else {
                                    break;
                                };
                                k.memory.put_vectors(
                                    batch.iter().map(|b| b.0.clone()).zip(vectors).collect(),
                                );
                            }
                        }
                        k.memory.filling.store(false, Ordering::SeqCst);
                    });
                }
                None => self.k.memory.filling.store(false, Ordering::SeqCst),
            }
        }
        let call = self
            .k
            .gate
            .run(self.background, &self.active.model, e.question(words));
        if let Some(Some(q)) = call.await {
            self.near = self.k.memory.near(&self.session, words, &q, now);
        }
    }

    /// Records about these words: by the words themselves first, and only when those find nothing, by meaning. The
    /// flag says which, so a match by meaning is never presented as certain.
    pub(super) fn recalled(&self, words: &str) -> (Vec<memory::Record>, bool) {
        let found = self
            .k
            .memory
            .recall(&self.session, words, self.k.clock.now());
        let (mut found, meant) = if found.is_empty() {
            (self.near.clone(), true)
        } else {
            (found, false)
        };
        // Something saved out of a document cannot be shown to be inside a selection, so a selection leaves it out.
        if self.authz.selected() {
            found.retain(|r| r.source.version.is_none());
        }
        (found, meant)
    }

    /// A lifecycle event for the waiting client. Only what has actually happened is sent.
    fn send(&self, what: &str, mut fields: Value) {
        if let (Some(tx), Some(map)) = (&self.progress, fields.as_object_mut()) {
            map.insert("event".into(), json!(what));
            let _ = tx.send(fields);
        }
    }

    fn event(&mut self, turn: &Turn, what: &str, extra: Value) {
        self.send(what, extra.clone());
        self.events.push(what.into());
        let mut fields = json!({"conversation": self.conv, "turn": turn.id});
        if let (Some(to), Some(from)) = (fields.as_object_mut(), extra.as_object()) {
            to.extend(from.clone());
        }
        self.k.store.journal(what, fields);
    }

    /// A status decided by the runtime, with a sentence written here.
    fn end(&mut self, turn: &mut Turn, status: Status, text: &str) {
        turn.status = status;
        turn.answer = text.into();
    }

    fn stopped(&self) -> bool {
        self.active.stop.is_cancelled() || self.active.superseded.load(Ordering::SeqCst)
    }

    async fn model(
        &mut self,
        mut messages: Value,
        schema: Option<Value>,
        max_tokens: u32,
        turn: &mut Turn,
    ) -> Option<String> {
        // `calls` counts requests that were sent to the model. A turn cancelled while it waited for the slot sent
        // none, and a request the budget refused was never made; the generation ledger remains the authority.
        let mut sent = false;
        if let Some(system) = messages[0]["content"]
            .as_str()
            .filter(|_| messages[0]["role"] == "system")
        {
            let now = clock::now_line(self.k.clock.now());
            messages[0]["content"] = json!(format!("{system}\n{now}"));
        }
        let got = match self.generation().await {
            Some(_one) => {
                sent = true;
                let cancel = &self.active.model;
                let mut model = self.k.model.clone();
                if wants_variety(&turn.original) {
                    // The same request for a joke or a story should not come back word for word.
                    (model.temperature, model.seed) = (0.7, store::now_ms() % 1_000_000);
                }
                match self.draft.clone() {
                    Some(draft) => {
                        // A constrained answer is JSON and only its chat text is a reply; otherwise all of it is.
                        let json = schema.is_some();
                        let seen = move |raw: &str| {
                            if !json {
                                draft.offer(raw);
                            } else if draft::partial_field(raw, "goal")
                                .is_some_and(|g| g.0 == "chat")
                            {
                                if let Some((text, _)) = draft::partial_field(raw, "text") {
                                    draft.offer(&text);
                                }
                            }
                        };
                        model
                            .chat_live(messages, schema, max_tokens, cancel, &seen)
                            .await
                    }
                    None => model.chat_full(messages, schema, max_tokens, cancel).await,
                }
            }
            None if self.active.model.is_cancelled() => Err(ModelError::Cancelled),
            None => Err(ModelError::Busy),
        };
        if sent && !matches!(got, Err(ModelError::Budget)) {
            self.calls += 1;
        }
        match got {
            Ok(reply) => {
                self.cut_off = reply.truncated;
                Some(reply.text)
            }
            Err(e) => {
                let (status, text) = match e {
                    ModelError::Budget => (Status::BudgetExhausted, "The local model's generation allowance is used up, so I haven't done anything."),
                    ModelError::Cancelled => (Status::Cancelled, "That was cancelled, so there is no answer."),
                    ModelError::Timeout => (Status::Failed, "The local model did not answer in time, so I did nothing."),
                    ModelError::Failed => (Status::Failed, "The local model is not available, so I did nothing. Check that Ollama is running and the model is installed, then ask again."),
                    ModelError::Busy => (Status::Failed, "I'm busy with other requests and couldn't get to this one in time, so I did nothing. Please ask again."),
                    ModelError::TooLong => (Status::Failed, "That is too much text for me to read in one go, so I did nothing. Try a shorter message, or import it as a document and ask about it."),
                };
                self.end(turn, status, text);
                None
            }
        }
    }

    /// The one generation slot, waited for. `None` when cancelled while waiting.
    async fn generation(&self) -> Option<gate::Permit> {
        self.k
            .gate
            .acquire(self.background, &self.active.model)
            .await
    }

    fn arc(&self) -> Option<Arc<Kernel>> {
        self.k.arc_self()
    }

    /// Ask which of several verified candidates is meant, keeping what was asked for so that the answer fills only that.
    fn ask_choice(
        &mut self,
        turn: &mut Turn,
        capability: &str,
        missing: &str,
        question: &str,
        candidates: Vec<clarify::Choice>,
    ) {
        if !self.reading.goal.is_empty() {
            turn.clarification = Some(clarify::Clarification {
                original: turn.original.clone(),
                reading: self.reading.clone(),
                capability: capability.into(),
                missing: missing.into(),
                candidates,
                expires_ms: store::now_ms() + clarify::TTL_MS,
            });
        }
        self.end(turn, Status::NeedsClarification, question);
    }

    async fn turn(&mut self, req: &TurnRequest, turn: &mut Turn) {
        let said = turn.normalized.clone();
        // "Stop speaking" is often recognised as "stopped speaking". As a whole spoken utterance it means the same.
        let said = match said.to_lowercase().trim_end_matches(['.', '!']).trim() {
            "stopped speaking" | "stopped talking" if turn.channel == "voice" => {
                "stop speaking".to_string()
            }
            _ => said,
        };
        if plain_stop(&said) {
            let others: Vec<Arc<Active>> = lock(&self.k.active)
                .get(&self.conv)
                .into_iter()
                .flatten()
                .filter(|a| a.turn != turn.id)
                .cloned()
                .collect();
            others.iter().for_each(|a| self.k.stop(a));
            let mut said = "Stopped.".to_string();
            if let Some((id, _)) = self
                .k
                .context(&self.conv, &self.session, Some(&turn.id))
                .await
                .open_choice()
            {
                turn.settles = Some(id);
            }
            if let Some(actions) = self.k.actions.clone() {
                // "Stop" ends what is running; "cancel that" also withdraws what is waiting for approval.
                let withdraw = !said_stop(&said);
                for r in actions.journal.list(Some(&self.conv)) {
                    if r.state == actions::State::Executing
                        || (withdraw && r.state == actions::State::AwaitingApproval)
                    {
                        if let Some(after) = actions.cancel(&r.id) {
                            said.push(' ');
                            said.push_str(&after.report());
                        }
                    }
                }
            }
            return self.end(turn, Status::Answered, &said);
        }
        self.send("resolving", json!({}));
        // A client's own selection of documents bounds what earlier evidence may be carried into this turn.
        let allowed = if !self.authz.selected() {
            None
        } else {
            Some(
                self.inventory()
                    .await
                    .map(|d| d.into_iter().map(|(id, _)| id).collect())
                    .unwrap_or_default(),
            )
        };
        // Read before the check below removes evidence that is no longer valid: a replacement is matched by document identity.
        let held: Vec<store::Evidence> = self
            .k
            .store
            .load(&self.conv)
            .map(|c| c.turns)
            .unwrap_or_default()
            .into_iter()
            .filter_map(|t| t.action)
            .flat_map(|a| a.evidence)
            .collect();
        let context = self
            .k
            .context_scoped(&self.conv, &self.session, Some(&turn.id), allowed.as_ref())
            .await;
        lock(&self.k.followups).insert(turn.id.clone(), (context.followup.clone(), held));
        // "Yes" to "did you mean that?" runs what was heard. Words that could agree to a change are never replayed.
        if let Some(meant) = confirmed_hearing(&said, &context) {
            let mut again = req.clone();
            (again.utterance, again.heard) = (meant.clone(), None);
            let spoken = std::mem::replace(&mut turn.original, meant.clone());
            let normalized = std::mem::replace(
                &mut turn.normalized,
                meant.split_whitespace().collect::<Vec<_>>().join(" "),
            );
            turn.relation = "clarification_answer".into();
            Box::pin(self.turn(&again, turn)).await;
            turn.original = spoken;
            turn.normalized = normalized;
            return;
        }
        if let Some(h) = &req.heard {
            if semantics::doubtful(
                &said,
                h.confidence,
                h.second.as_deref(),
                !context.turns.is_empty(),
            ) {
                turn.notes.push(UNSURE.into());
                let heard = said.trim_end_matches(['.', '!', '?', ',']);
                return self.end(turn, Status::NeedsClarification, &format!("I think I heard \u{201c}{heard}\u{201d}. Did you mean that, or something else?"));
            }
        }
        if req.source.as_deref() == Some("mail") {
            return self.mail_only(req, turn, &context).await;
        }
        if let Some(answer) = self.k.capability_answer(&said, &self.session) {
            return self.end(turn, Status::Answered, &answer);
        }
        // Several requests in one message become a plan, unless the message answers a question of ours.
        if !self.in_plan
            && context.open_choice().is_none_or(|(_, c)| {
                clarify::read(&c, &turn.original) == clarify::Reply::NotAnAnswer
            })
        {
            if let Some(parts) = plan::split(&turn.original) {
                return Box::pin(self.run_plan(req, turn, parts)).await;
            }
        }
        if self.which_of_the_answers(turn, &context) {
            return;
        }
        if semantics::repeat_request(&said) {
            return self.repeat(turn, &context).await;
        }
        if plain_inventory(&said) {
            return self.list(turn).await;
        }
        if let Some(expression) = plain_arithmetic(&said) {
            return self.calculate(turn, &context, &expression);
        }
        // The clock is the machine's: no model is asked what time it is.
        if let Some(answer) = clock::answer(&said, self.k.clock.now()) {
            return self.end(turn, Status::Answered, &answer);
        }

        // A bare greeting or thanks is answered at once. After a question of ours it may be the reply to it.
        if let Some(answer) = semantics::small_talk(&said) {
            if context.open_choice().is_none()
                && context.pending().is_none()
                && !self
                    .actions_here()
                    .iter()
                    .any(|r| r.state == actions::State::AwaitingApproval)
            {
                turn.grounding = "model".into();
                return self.end(turn, Status::Answered, answer);
            }
        }

        if self.task_command(turn).await {
            return;
        }
        if self.schedule_turn(turn) {
            return;
        }
        if self.memory_turn(turn, &context).await {
            return;
        }
        if self.view_turn(req, turn, &context).await {
            return;
        }
        if self.computer_turn(turn).await {
            return;
        }
        if self.page_turn(req, turn, &context).await {
            return;
        }

        // A follow-up that is settled by what the conversation already resolved (the difference of two figures, a switch to
        // another version of the same report) is read by code, from the structured record of the earlier turns.
        if self.followup_turn(req, turn, &context).await {
            return;
        }
        let mut earlier: Vec<String> = context
            .turns
            .iter()
            .rev()
            .take_while(|t| t.grounding == "web")
            .map(|t| t.original.clone())
            .collect();
        earlier.reverse();
        let asked_where = context
            .turns
            .last()
            .is_some_and(|t| t.answer == lookup::WHERE);
        if self.lookup_turn(turn, &earlier, asked_where).await {
            return;
        }
        // One resolver reads every other request. The paths below it are the previous configuration, kept for rollback.
        if self.k.cognition {
            return Box::pin(self.cognition_turn(req, turn, &context)).await;
        }

        // Requests about changes first: they propose, describe or refuse, and never dispatch.
        if self.action_turn(turn, &context).await {
            return;
        }
        // Plain browser requests next: "send the feedback form" is the test portal, not a message to anybody.
        if self.web_turn(req, turn, &context).await {
            return;
        }
        // With actions on, sending or marking can at least be proposed; deleting, forwarding and the rest do not exist.
        let proposable = self.k.actions.is_some()
            && ["send", "mark"].iter().any(|v| {
                said.to_lowercase()
                    .split_whitespace()
                    .take(3)
                    .any(|w| w == *v)
            });
        if semantics::external_write(&said) && !proposable {
            turn.notes
                .push("a change outside the assistant was asked for; no tool can make one".into());
            let why = if self.k.actions.is_some() {
                "I have no operation that does that, so nothing has been sent, changed or deleted."
            } else {
                "I can only read in this version, so nothing has been sent, changed or deleted."
            };
            return self.end(turn, Status::Denied, why);
        }
        if let Some(objective) = semantics::analytic_objective(&said) {
            return self.observe(turn, &context, objective, None).await;
        }

        turn.path = "model".into();
        let mail = self.k.mail.configured();
        let web = self.k.web.is_some();
        let writes = self.k.actions.is_some();
        let listed: Vec<Value> = tools::REGISTRY.iter().filter(|t| tools::enabled(t.id, mail, web, writes)).map(|t| json!({"name": t.id, "arguments": t.input.iter().map(|(n, r)| format!("{n}{}", if *r { "" } else { " (optional)" })).collect::<Vec<_>>()})).collect();
        let mut state = context.state();
        state["library_documents"] = json!(self.titles(&turn.original).await);
        if writes {
            state["changes"] = json!("mail.send, mail.save_draft, portal.update and portal.submit_form only prepare a change that the user approves on screen. Use one only when the user asks for that change. Never say a change was made.");
        }
        // The page is offered to the planner only while the conversation is in the browser.
        if context
            .turns
            .iter()
            .rev()
            .find_map(|t| t.action.as_ref())
            .is_some_and(|a| a.tool.starts_with("browser."))
        {
            if let Some(o) = self.k.web.as_ref().and_then(|w| w.last(&self.session)) {
                state["browser_page_untrusted"] = json!({"title": provenance::untrusted(&o.title, 120), "links": o.elements.iter().filter(|e| e.context != "navigation").map(|e| provenance::untrusted(&e.name, 80)).take(20).collect::<Vec<_>>()});
            }
        }
        let facts = self.k.self_facts();
        let system = adapter::system_prompt(
            &Value::Array(listed),
            &state,
            mail,
            web,
            turn.channel == "voice",
        );
        let messages = adapter::messages(format!("{system}\n{facts}"), &turn.original);
        let Some(text) = self
            .model(
                messages,
                Some(tools::proposal_schema(mail, web, writes)),
                adapter::MAX_TOKENS,
                turn,
            )
            .await
        else {
            return;
        };
        let proposal = adapter::parse(&text);
        turn.proposal = Some(proposal.recorded.clone());
        turn.relation = proposal.relation.clone();
        let action = proposal.action.clone();
        let known = tools::spec(&action).is_some_and(|t| tools::enabled(t.id, mail, web, writes))
            || matches!(action.as_str(), "reply" | "ask_user" | "recall");
        self.event(
            turn,
            "proposal",
            json!({"tool": if known { action.as_str() } else { "unknown" }}),
        );
        if self.stopped() {
            return;
        }
        let uses = proposal.uses.clone();
        if action.starts_with("documents.") && self.web_instead(turn, &context).await {
            return;
        }
        // A follow-up about the sender of the email in hand is answered from the thread, not from the library.
        let unasked = action == "mail.compare"
            && ![
                "compar",
                "differ",
                "match",
                "against",
                "agree",
                "contradict",
                "versus",
            ]
            .iter()
            .any(|w| turn.original.to_lowercase().contains(w));
        let lower = turn.original.to_lowercase();
        let of_thread = lower.contains("thread")
            && [
                "outstanding",
                "already done",
                "have i done",
                "still to do",
                "left to do",
            ]
            .iter()
            .any(|w| lower.contains(w));
        if mail
            && (semantics::about_mail(&turn.original) || of_thread)
            && (action == "documents.ask" || unasked)
            && self.named_in(&turn.original).await.is_none()
        {
            turn.notes
                .push("a question about the email was answered from its thread".into());
            let said = turn.original.to_lowercase();
            let show = [
                ("chang", "changes"),
                ("expect", "expectation"),
                ("deadline", "deadlines"),
                ("previous", "history"),
                ("earlier", "history"),
            ]
            .iter()
            .find(|(w, _)| said.contains(w))
            .map_or("latest", |(_, show)| show);
            let args = capabilities::MailArgs::from(&BTreeMap::from([(
                "show".to_string(),
                show.to_string(),
            )]));
            return self.mail_tool(req, turn, &context, "mail.read", args).await;
        }
        // A bare "when is the deadline?" straight after one thread is about that thread, wherever the model sent it.
        if mail
            && action != "mail.read"
            && semantics::bare_deadline(&turn.original)
            && capabilities::one_thread_in_hand(&context)
        {
            turn.notes
                .push("the deadline asked about is the one in the email in hand".into());
            let args = capabilities::MailArgs::from(&BTreeMap::from([(
                "show".to_string(),
                "deadlines".to_string(),
            )]));
            return self.mail_tool(req, turn, &context, "mail.read", args).await;
        }
        // Overviews are recognised from the user's words before the model is asked; an overview proposed for a
        // question after one fact would answer something else.
        if action == "documents.observe" && semantics::asks_for_a_fact(&turn.original) {
            turn.notes
                .push("a specific question was looked up instead of summarising a file".into());
            let mut args = BTreeMap::from([("question".to_string(), turn.normalized.clone())]);
            if let Some(name) = self.named_in(&turn.original).await {
                args.insert("document".into(), name);
            }
            return self.ask(req, turn, &context, args).await;
        }
        // What the model may not answer by itself: a request about mail, or one the library holds evidence about.
        // Naming a result that does not exist is the same as naming none.
        let pointed = context.checked().iter().any(|(_, a)| a.id == uses);
        if matches!(action.as_str(), "reply" | "ask_user")
            && !pointed
            && !semantics::general_question(&turn.original)
        {
            if mail
                && action == "reply"
                && semantics::about_mail(&turn.original)
                && semantics::definite(&turn.original)
            {
                turn.notes.push("a question about your mail was looked up instead of answered from general knowledge".into());
                let args = capabilities::MailArgs::from(&BTreeMap::new());
                return self
                    .mail_tool(req, turn, &context, "mail.search", args)
                    .await;
            }
            let named = self.named_in(&turn.original).await;
            if named.is_some() || self.library_covers(&turn.original).await {
                turn.notes.push("your documents hold something on this, so they were read instead of answering from general knowledge".into());
                let mut args = BTreeMap::from([("question".to_string(), turn.normalized.clone())]);
                if let Some(name) = named {
                    args.insert("document".into(), name);
                }
                return self.ask(req, turn, &context, args).await;
            }
        }
        if !known {
            return self.refuse(turn, "unknown tool");
        }
        // "Explain something else instead, briefly" is a new request, not a shorter version of the last answer.
        if semantics::asks_simpler(&turn.original)
            && !turn.original.to_lowercase().contains(" instead")
            && matches!(action.as_str(), "reply" | "recall")
        {
            let last = context.turns.last().map(|t| t.id.clone());
            let previous = context
                .checked()
                .last()
                .filter(|(t, _)| Some(&t.id) == last.as_ref())
                .map(|(_, a)| a.id.clone());
            if let Some(id) = previous {
                return self.recall(turn, &context, &id).await;
            }
        }
        match action.as_str() {
            "reply" => self.reply(turn, &context, &proposal.text, &uses).await,
            "recall" => self.recall(turn, &context, &uses).await,
            "ask_user" => match proposal.arguments["question"]
                .as_str()
                .filter(|q| !q.trim().is_empty())
            {
                Some(q) => self.end(
                    turn,
                    Status::NeedsClarification,
                    &clip(q.trim(), CONTEXT_CHARS),
                ),
                None => self.refuse(turn, "a question with no text"),
            },
            "calculator"
                if proposal.arguments["expression"]
                    .as_str()
                    .is_none_or(|e| e.trim().is_empty()) =>
            {
                // Chosen with nothing to calculate: refused here, before any tool is dispatched, and says why.
                self.calculate(turn, &context, "")
            }
            tool => {
                let args = match tools::validate(tool, &proposal.arguments) {
                    Ok(a) => a,
                    Err(why) => return self.refuse(turn, &why),
                };
                let spec = tools::spec(tool).map(|s| s.effect);
                if self.k.actions.is_some()
                    && spec.is_some_and(|e| !tools::permitted(e) && e != tools::Effect::Unknown)
                {
                    return self.action_tool(turn, &context, tool, &args).await;
                }
                if !spec.is_some_and(tools::permitted) {
                    turn.notes
                        .push("that kind of action is not available".into());
                    return self.end(
                        turn,
                        Status::Denied,
                        "I can only read in this version, so I haven't done that.",
                    );
                }
                match tool {
                    "documents.ask" => self.ask(req, turn, &context, args).await,
                    "documents.list" => self.list(turn).await,
                    "documents.observe" => {
                        self.observe(
                            turn,
                            &context,
                            &args["objective"],
                            args.get("document").map(String::as_str),
                        )
                        .await
                    }
                    "calculator" => self.calculate(turn, &context, &args["expression"]),
                    browser if browser.starts_with("browser.") => {
                        self.web_tool(req, turn, &context, browser, &args).await
                    }
                    mail => {
                        self.mail_tool(
                            req,
                            turn,
                            &context,
                            mail,
                            capabilities::MailArgs::from(&args),
                        )
                        .await;
                        self.redraft(turn, &context);
                    }
                }
            }
        }
    }

    /// The one library document whose whole name (two words or more) the request says.
    async fn named_in(&self, said: &str) -> Option<String> {
        let docs = self.inventory().await.ok()?;
        let mut named = docs.into_iter().filter(|(_, n)| {
            provenance::name_words(n).len() > 1 && provenance::names_document(said, n)
        });
        match (named.next(), named.next()) {
            (Some((_, name)), None) => Some(name),
            _ => None,
        }
    }

    fn refuse(&mut self, turn: &mut Turn, why: &str) {
        turn.notes.push(why.into());
        self.event(turn, "proposal_refused", json!({}));
        self.end(turn, Status::Failed, "I couldn't work out a valid step for that, so I did nothing. Could you say it another way?");
    }

    /// What a reply the model words for this turn is checked against.
    fn gate(&self, turn: &Turn, context: &Context) -> draft::Gate {
        // What the user asked to have remembered is theirs too, so its figures are not new ones.
        let kept: Vec<String> = turn
            .memories
            .iter()
            .filter_map(|id| self.k.memory.get(&self.session, id))
            .map(|m| m.statement())
            .collect();
        draft::Gate {
            asked: turn.original.clone(),
            mine: context
                .turns
                .iter()
                .map(|t| t.original.as_str())
                .chain([turn.original.as_str()])
                .chain(kept.iter().map(String::as_str))
                .collect::<Vec<_>>()
                .join(" "),
            verified: context
                .actions()
                .flat_map(|(_, a)| a.values.clone())
                .collect(),
            checked: context
                .checked()
                .iter()
                .map(|(t, a)| {
                    let answer = (!a.evidence.is_empty()).then(|| t.answer.clone());
                    (a.id.clone(), a.values.clone(), answer)
                })
                .collect(),
            nothing_waiting: self.nothing_waiting(),
        }
    }

    /// Publish the model's reply only if it carries no document fact. A reply about a checked result is replaced by that
    /// result, quoted as recorded and re-validated, because model wording of a verified fact is not itself verified.
    async fn reply(&mut self, turn: &mut Turn, context: &Context, text: &str, uses: &str) {
        if text.is_empty() {
            return self.refuse(turn, "a reply with no text");
        }
        let checked = context.checked();
        let leaning = semantics::leans(&turn.original, context.pending().is_some());
        // The model may point at a result; that counts only if the request leans on the conversation or shares its subject.
        let about = checked
            .iter()
            .find(|(_, a)| a.id == uses)
            .filter(|(t, a)| leaning || semantics::related(&turn.original, &about_text(t, a)));
        if let Some((_, a)) = about {
            let id = a.id.clone();
            return self.recall(turn, context, &id).await;
        }
        // A reply worded with an account's mail in the context goes when that account does.
        turn.source_account = context
            .turns
            .iter()
            .rev()
            .find_map(|t| t.source_account.clone());
        match self.gate(turn, context).objection(text) {
            Some(draft::Objection::Restates(id)) => {
                turn.notes.push(
                    "the reply restated a checked result, so the checked result itself is given"
                        .into(),
                );
                return self.recall(turn, context, &id).await;
            }
            Some(draft::Objection::Amount) => {
                turn.notes
                    .push("the reply stated an amount that was never checked".into());
                return self.end(
                    turn,
                    Status::NeedsClarification,
                    "That involves amounts I haven't checked. Should I look them up in your documents?",
                );
            }
            Some(draft::Objection::Change) => {
                turn.notes
                    .push("a reply claiming a change was replaced by the record".into());
                let said = self.honest();
                return self.end(turn, Status::Answered, &said);
            }
            Some(draft::Objection::Source) => {
                turn.notes.push("a reply presenting itself as read from a record was withheld, as nothing was read for it".into());
                return self.end(turn, Status::NeedsClarification, "I haven't read that for this question, so I won't say what it contains. Ask me to open or look at it.");
            }
            None => {}
        }
        if semantics::claims_about_documents(text)
            && semantics::asks_to_be_told(&turn.original)
            && !semantics::asks_about_assistant(&turn.original)
        {
            turn.notes.push(
                "a reply saying what your documents hold, without a search, was withheld".into(),
            );
            return self.end(turn, Status::NeedsClarification, "I haven't searched your documents for this, so I won't say what they hold. Ask me to look it up in them.");
        }
        turn.grounding = "model".into();
        let text = semantics::without_closer(text);
        // Asking the model for the user's units is not enough; general-knowledge wording is put into them here.
        match self.style(turn).units {
            Some(units) => self.end(turn, Status::Answered, &style::in_units(&text, units)),
            None => self.end(turn, Status::Answered, &text),
        }
    }

    /// Give checked results again, exactly as recorded. `context` has already dropped anything whose source is gone.
    async fn recall(&mut self, turn: &mut Turn, context: &Context, uses: &str) {
        let checked = context.checked();
        let chosen: Vec<&(&Turn, &Action)> = match checked.iter().find(|(_, a)| a.id == uses) {
            Some(one) => vec![one],
            None if uses == "all" => checked
                .iter()
                .skip(checked.len().saturating_sub(RECALL))
                .collect(),
            None => checked.last().into_iter().collect(),
        };
        if chosen.is_empty() {
            return self.end(turn, Status::NeedsClarification, "I don't have a checked result in this conversation to go back to. What would you like me to look up?");
        }
        let ids: Vec<String> = chosen.iter().map(|(_, a)| a.id.clone()).collect();
        turn.refers_to = ids.clone();
        let args = BTreeMap::from([(
            "results".to_string(),
            Arg::new(ids.join(" "), Origin::Config),
        )]);
        if !self.dispatch(turn, "recall", args) {
            return;
        }
        let mut body = chosen
            .iter()
            .map(|(t, _)| strip_recall_lead(&t.answer))
            .collect::<Vec<_>>()
            .join("\n\n");
        // "More simply" keeps every line and rewrites those that survive the check; "shorter" is a summary and says so.
        let mut lead = RECALL_LEAD;
        if semantics::asks_summary(&turn.original) {
            let lines: Vec<String> = body
                .lines()
                .filter(|l| !l.trim().is_empty())
                .map(String::from)
                .collect();
            if let Some(short) = self.worded(turn, &lines).await {
                (body, lead) = (short, "A short summary by the model. It leaves things out; the full answer is above.\n");
            }
        } else if semantics::asks_simpler(&turn.original) {
            (body, lead) = self.plainer(turn, &body).await;
        }
        if let Some(a) = &mut turn.action {
            a.values = chosen.iter().flat_map(|(_, x)| x.values.clone()).collect();
            a.evidence = chosen
                .iter()
                .flat_map(|(_, x)| x.evidence.clone())
                .collect();
            a.derived_from = ids;
        }
        turn.citations = chosen
            .iter()
            .flat_map(|(t, _)| t.citations.clone())
            .collect();
        turn.grounding = chosen
            .last()
            .map(|(t, _)| t.grounding.clone())
            .unwrap_or_default();
        if chosen.iter().any(|(t, _)| t.grounding == "documents") {
            turn.grounding = "documents".into();
        }
        let entities: Vec<String> = chosen
            .iter()
            .rev()
            .flat_map(|(_, x)| x.entities.clone())
            .collect();
        turn.source_account = chosen.iter().find_map(|(t, _)| t.source_account.clone());
        let held: Vec<String> = turn
            .action
            .as_ref()
            .map(|a| a.evidence.iter().map(|e| e.chunk_id.clone()).collect())
            .unwrap_or_default();
        let newer = self.k.mail.newer(&entities, &held).await;
        if let Some(a) = &mut turn.action {
            a.brief = chosen
                .iter()
                .map(|(_, x)| x.brief.as_str())
                .filter(|b| !b.is_empty())
                .collect::<Vec<_>>()
                .join("; ");
            a.entities = entities;
        }
        let stale = if newer {
            "\nThere are newer messages in that thread since this was answered."
        } else {
            ""
        };
        self.finish(turn, Status::Answered, &format!("{lead}{body}{stale}"));
    }

    /// The last published answer again, without asking any model.
    async fn repeat(&mut self, turn: &mut Turn, context: &Context) {
        let Some(last) = context.turns.last() else {
            return self.end(
                turn,
                Status::NeedsClarification,
                "I haven't said anything in this conversation yet.",
            );
        };
        // After a message with several requests, all of its answers are given again, not only the last one.
        if let Some(parent) = last.step.as_ref().map(|l| l.parent.clone()) {
            let stored = self.k.store.load(&self.conv);
            let shown: Vec<Turn> = stored.as_ref().map_or_else(Vec::new, |c| {
                c.turns
                    .iter()
                    .filter(|t| context.turns.iter().any(|x| x.id == t.id))
                    .cloned()
                    .collect()
            });
            if let Some(mut whole) =
                stored.and_then(|c| c.turns.into_iter().find(|t| t.id == parent))
            {
                plan::compose(&mut whole, &shown);
                if !whole.answer.is_empty() {
                    turn.source_account = shown.iter().find_map(|t| t.source_account.clone());
                    turn.citations = whole.citations;
                    return self.end(turn, Status::Answered, &whole.answer);
                }
            }
        }
        if matches!(
            last.grounding.as_str(),
            "documents" | "computed" | "email" | "web"
        ) && last.action.is_some()
        {
            let id = last
                .action
                .as_ref()
                .map(|a| a.id.clone())
                .unwrap_or_default();
            return self.recall(turn, context, &id).await;
        }
        turn.source_account = last.source_account.clone();
        turn.grounding = last.grounding.clone();
        let again = self.said(last);
        self.end(turn, Status::Answered, &again);
    }

    /// Record the intent to run a tool before running it. False when nothing more may be dispatched.
    fn dispatch(&mut self, turn: &mut Turn, tool: &str, args: BTreeMap<String, Arg>) -> bool {
        if self.stopped() {
            return false;
        }
        if tool.starts_with("browser.") {
            self.k.page_by_task.store(self.background, Ordering::SeqCst);
        }
        let version = tools::spec(tool).map_or(0, |s| s.version);
        turn.action = Some(Action {
            id: self.k.id("a"),
            tool: tool.into(),
            version,
            args,
            status: Status::Running,
            task_id: None,
            values: vec![],
            evidence: vec![],
            derived_from: vec![],
            cancellation: None,
            entities: vec![],
            brief: String::new(),
        });
        let record = turn.clone();
        if self
            .k
            .store
            .amend(&self.conv, |c| {
                if let Some(t) = c.turns.iter_mut().find(|t| t.id == record.id) {
                    *t = record.clone();
                }
            })
            .is_err()
        {
            self.end(
                turn,
                Status::Failed,
                "I couldn't record the action, so I did not run it.",
            );
            return false;
        }
        self.event(turn, "action_started", json!({"tool": tool}));
        true
    }

    fn finish(&mut self, turn: &mut Turn, status: Status, text: &str) {
        if let Some(a) = &mut turn.action {
            a.status = status;
            let tool = a.tool.clone();
            self.event(
                turn,
                "action_finished",
                json!({"tool": tool, "status": status}),
            );
        }
        self.end(turn, status, text);
    }

    async fn list(&mut self, turn: &mut Turn) {
        if !self.dispatch(turn, "documents.list", BTreeMap::new()) {
            return;
        }
        let Ok(docs) = self.inventory().await else {
            return self.finish(
                turn,
                Status::Failed,
                "I couldn't read the library just now.",
            );
        };
        let mut names: Vec<String> = docs.into_iter().map(|d| d.1).collect();
        names.sort();
        let text = match names.len() {
            0 => "There are no documents in the library yet.".to_string(),
            n => format!(
                "There {} {n} document{}.\n{}",
                if n == 1 { "is" } else { "are" },
                if n == 1 { "" } else { "s" },
                names
                    .iter()
                    .map(|d| format!("- {d}"))
                    .collect::<Vec<_>>()
                    .join("\n")
            ),
        };
        if let Some(a) = &mut turn.action {
            a.values = vec![Figure {
                number: names.len().to_string(),
                unit: None,
            }];
        }
        turn.grounding = "library".into();
        self.finish(turn, Status::Answered, &text);
    }

    fn calculate(&mut self, turn: &mut Turn, context: &Context, expression: &str) {
        // An expression that is empty or is not arithmetic is refused before any figure is traced, and says which it is.
        if expression.trim().is_empty() {
            turn.notes
                .push("the calculator was chosen with no expression".into());
            turn.outcome = Some("clarification_required".into());
            return self.end(turn, Status::NeedsClarification, "I don't know which calculation you mean, so I haven't run one. Which figures should I use?");
        }
        if let Err(why) = tools::evaluate(expression) {
            turn.notes
                .push("the calculator was chosen with an expression that is not arithmetic".into());
            turn.outcome = Some("unsupported_operation".into());
            return self.end(
                turn,
                Status::Abstained,
                &format!("I can't run that as a calculation: {why}."),
            );
        }
        let request = provenance::figures(&turn.original);
        let operands = provenance::figures(expression);
        let mut parts = vec![];
        let mut derived = vec![];
        let mut currencies = vec![];
        let mut unknown = vec![];
        let compact: String = expression
            .chars()
            .filter(|c| !c.is_whitespace() && *c != ',')
            .collect();
        for v in &operands {
            let found = context
                .actions()
                .collect::<Vec<_>>()
                .into_iter()
                .rev()
                .find_map(|(_, a)| {
                    a.values
                        .iter()
                        .find(|x| x.number == v.number)
                        .map(|x| (a.id.clone(), x.unit.clone()))
                });
            let origin = if request.iter().any(|x| x.number == v.number) {
                Origin::UserRequest
            } else if let Some((id, unit)) = found {
                derived.push(id.clone());
                currencies.extend(unit.filter(|u| u != "percent"));
                Origin::ToolResult { action: id }
            } else if let Some(t) = context.turns.iter().rev().find(|t| {
                provenance::figures(&t.original)
                    .iter()
                    .any(|x| x.number == v.number)
            }) {
                Origin::ContextReference {
                    action: t
                        .action
                        .as_ref()
                        .map_or_else(|| t.id.clone(), |a| a.id.clone()),
                }
            } else if implied(&turn.original, &v.number)
                || v.number == "100"
                || (v.number == (operands.len() - 1).to_string()
                    && compact.ends_with(&format!("/{}", v.number)))
            {
                Origin::Config
            } else {
                unknown.push(v.number.clone());
                Origin::Unresolved
            };
            parts.push((v.number.clone(), origin));
        }
        currencies.sort();
        currencies.dedup();
        if !unknown.is_empty() {
            turn.notes.push("figures with no source".into());
            return self.end(turn, Status::NeedsClarification, &format!(
                "I don't have {} from anything you've said or any document answer, so I haven't calculated with it. Which figures do you mean?", unknown.join(" and ")));
        }
        // Figures from earlier turns are only for a request that leans on them or is about the same thing.
        if !semantics::leans(&turn.original, context.pending().is_some())
            && !semantics::asks_to_compute(&turn.original)
            && !derived.is_empty()
            && !context.actions().any(|(t, a)| {
                derived.contains(&a.id) && semantics::related(&turn.original, &about_text(t, a))
            })
        {
            turn.notes
                .push("an unrelated calculation on earlier figures was not run".into());
            return self.end(turn, Status::NeedsClarification, "I'm not sure that asks for a calculation on the earlier figures. What would you like to know?");
        }
        if currencies.len() > 1 {
            return self.end(
                turn,
                Status::NeedsClarification,
                &format!(
                    "Those figures are in different currencies ({}), so I haven't combined them.",
                    currencies.join(" and ")
                ),
            );
        }
        let origin = if parts.iter().all(|(_, o)| *o == Origin::UserRequest) {
            Origin::UserRequest
        } else {
            Origin::ModelProposed
        };
        turn.refers_to = derived.clone();
        let args = BTreeMap::from([(
            "expression".to_string(),
            Arg {
                value: expression.to_string(),
                origin,
                parts,
            },
        )]);
        if !self.dispatch(turn, "calculator", args) {
            return;
        }
        match tools::evaluate(expression) {
            Ok(v) => {
                let unit = currencies
                    .first()
                    .filter(|_| !compact.contains(['*', '/']))
                    .cloned();
                let ratio = compact.ends_with("*100") && compact.contains('/');
                let shown = if ratio {
                    percent(&v.show())
                } else {
                    format!(
                        "{}{}",
                        v.show(),
                        unit.as_deref().map(|u| format!(" {u}")).unwrap_or_default()
                    )
                };
                let text = format!("{expression} = {shown}");
                if let Some(a) = &mut turn.action {
                    a.values = vec![Figure {
                        number: v.show(),
                        unit,
                    }];
                    a.derived_from = derived;
                }
                turn.grounding = "computed".into();
                self.finish(turn, Status::Answered, &text);
            }
            Err(why) => {
                turn.outcome = Some("unsupported_operation".into());
                self.finish(
                    turn,
                    Status::Abstained,
                    &format!("I couldn't calculate that: {why}."),
                )
            }
        }
    }

    /// One question to the document engine under the one generation slot. The generations it used are read from the shared
    /// counter (the worker writes there), so the turn's count is the real one, not an estimate.
    async fn worker_ask(&mut self, turn: &mut Turn, ask: AskRequest) -> Asked {
        let Some(_one) = self.generation().await else {
            return Asked::NoSlot;
        };
        let before = self.k.model.used();
        let got = self.worker_round(turn, ask).await;
        self.calls += self.k.model.used().saturating_sub(before) as u32;
        got
    }

    async fn worker_round(&mut self, turn: &mut Turn, ask: AskRequest) -> Asked {
        let deadline = tools::spec("documents.ask")
            .map(|s| Duration::from_secs(s.timeout_s).min(self.k.ask_timeout));
        let Ok((task, _)) = self
            .k
            .tasks
            .submit(ask, deadline.map(|d| d.as_millis() as u64), true)
        else {
            return Asked::Busy;
        };
        *lock(&self.active.task) = Some(task.0.clone());
        if let Some(a) = &mut turn.action {
            a.task_id = Some(task.0.clone());
        }
        // A cancel that arrived while the task was being created.
        if self.active.stop.is_cancelled() {
            self.k
                .tasks
                .registry
                .request_cancel(&task.0, CancelSource::User);
        }
        let Some(mut sub) = self.k.tasks.registry.subscribe(&task.0, 0) else {
            return Asked::Lost;
        };
        let mut ran = Ran {
            result: None,
            error: None,
            cancelled: false,
            exit: None,
        };
        loop {
            match sub.next().await {
                Pull::Event(ev) => match ev.body {
                    TaskEventBody::Result { result: r } => ran.result = Some(*r),
                    TaskEventBody::Error { code, message } => ran.error = Some((code, message)),
                    TaskEventBody::State {
                        state: docket_proto::task::TaskState::Cancelled,
                    } => ran.cancelled = true,
                    TaskEventBody::WorkerTerminated { how } => {
                        ran.exit = serde_json::to_value(how).ok()
                    }
                    TaskEventBody::Phase { phase } => self.send("phase", json!({"phase": phase})),
                    _ => {}
                },
                Pull::Gap => sub.resync(),
                Pull::End => break,
            }
        }
        Asked::Ran(ran)
    }

    /// An unverified calculation as a turn: its own outcome and grounding, so that nothing later reads it as checked.
    /// No figure of it is recorded and no thread is noted; the evidence is kept only so that the answer is withdrawn when
    /// a source is.
    fn unverified(&self, turn: &mut Turn, shown: Unverified, r: &AskResult) -> String {
        if let Some(a) = &mut turn.action {
            a.values = vec![];
            a.evidence = shown
                .citations
                .iter()
                .filter_map(|c| {
                    c.evidence_version_id.as_ref().map(|v| Evidence {
                        chunk_id: c
                            .resolved_chunk_id
                            .clone()
                            .unwrap_or_else(|| c.chunk_id.clone()),
                        version_id: v.clone(),
                        document_id: r.document_of(&c.chunk_id),
                        name: c.source_display_name.clone(),
                    })
                })
                .collect();
        }
        turn.drop_answer_details();
        turn.citations = shown.citations;
        turn.outcome = Some(AnswerOutcome::Unverified.as_str().into());
        turn.grounding = UNVERIFIED_GROUNDING.into();
        shown.answer
    }

    /// The words of a stored turn, where the context holds only a note that an unverified calculation was shown.
    fn said(&self, t: &Turn) -> String {
        if t.grounding != UNVERIFIED_GROUNDING {
            return t.answer.clone();
        }
        self.k
            .store
            .load(&self.conv)
            .and_then(|c| c.turns.into_iter().find(|s| s.id == t.id))
            .map_or_else(|| t.answer.clone(), |s| s.answer)
    }

    async fn ask(
        &mut self,
        req: &TurnRequest,
        turn: &mut Turn,
        context: &Context,
        args: BTreeMap<String, String>,
    ) {
        let mut question = args["question"].clone();
        // A pronoun or elliptical referent that the planner left open is resolved from the thread's structured facts, or asked
        // about; it is never forwarded to the engine as if it were a standalone question.
        let mut resolved: Option<String> = None;
        if referent::open_referent(&turn.original).is_some()
            && referent::open_referent(&question).is_some()
        {
            match referent::resolve(
                &turn.normalized,
                &context.turns,
                !req.documents.is_empty() || req.source_id.is_some(),
            ) {
                referent::Resolution::Resolved {
                    question: q,
                    action,
                } => {
                    turn.notes.push("what the question refers to was read from the earlier question in this conversation".into());
                    turn.refers_to = vec![action.clone()];
                    question = q;
                    resolved = Some(action);
                }
                referent::Resolution::Ask(say) => {
                    turn.notes.push("the question refers to something that could not be told, so nothing was asked of the documents".into());
                    turn.outcome = Some("clarification_required".into());
                    return self.end(turn, Status::NeedsClarification, &say);
                }
                referent::Resolution::Untouched => {}
            }
        }
        // "That quarter" / "that year": the period the thread resolved, by code. One candidate is substituted; several, or none,
        // are asked about. The engine is never given a period word to read for itself (it would compute for every period).
        if let Some(kind) = compare::deictic_period(&turn.original) {
            let facts: Vec<(&Turn, &store::Fact)> = context
                .turns
                .iter()
                .flat_map(|t| {
                    t.thread
                        .iter()
                        .filter(|x| x.kind != "difference")
                        .flat_map(move |x| x.facts.iter().map(move |f| (t, f)))
                })
                .filter(|(t, f)| followup::usable(t, f))
                .collect();
            let questions: Vec<String> = facts.iter().map(|(_, f)| f.question.clone()).collect();
            match compare::period_of(&questions, kind) {
                compare::Period::One(period) => {
                    let action = facts
                        .iter()
                        .rev()
                        .find(|(_, f)| {
                            compare::period_of(std::slice::from_ref(&f.question), kind)
                                != compare::Period::None
                        })
                        .and_then(|(t, _)| t.action.as_ref().map(|a| a.id.clone()));
                    turn.notes.push(format!("\"that {kind}\" was read from the earlier question in this conversation: {period}"));
                    question = compare::substitute(&question, kind, &period);
                    if let Some(a) = action {
                        turn.refers_to = vec![a.clone()];
                        resolved = Some(a);
                    }
                }
                other => {
                    let say = match other {
                        compare::Period::Several(list) => format!("More than one {kind} has come up in this conversation ({}). Which {kind} do you mean?", list.join(", ")),
                        _ => format!("I can't tell which {kind} you mean: no earlier answer in this conversation resolved one. Which {kind}?"),
                    };
                    turn.notes.push(format!(
                        "\"that {kind}\" could not be told, so nothing was asked of the documents"
                    ));
                    turn.outcome = Some("clarification_required".into());
                    return self.end(turn, Status::NeedsClarification, &say);
                }
            }
        }
        let asked_before = context
            .pending()
            .map(|p| p.original.clone())
            .unwrap_or_default();
        let user = format!("{} {asked_before}", turn.original);
        let earlier = context.texts();
        let parts = provenance::trace(&question, &user, &earlier);
        let invented: Vec<String> = parts
            .iter()
            .filter(|(_, o)| *o == Origin::Unresolved)
            .map(|(a, _)| a.clone())
            .collect();
        // A self-contained request means what it says: nothing from earlier turns may change its subject or period.
        let imported = parts
            .iter()
            .any(|(_, o)| matches!(o, Origin::ContextReference { .. }));
        let displaced = !semantics::leans(&turn.original, context.pending().is_some())
            && (imported || !semantics::keeps_subject(&turn.original, &question));
        let origin = if let Some(action) = resolved.clone() {
            Origin::ContextReference { action }
        } else if !invented.is_empty() || displaced {
            turn.notes.push(if displaced {
                "your question stood on its own, so earlier context was not added to it".into()
            } else {
                format!(
                    "the rewritten question added {}, which nobody said; your own words were used",
                    invented.join(", ")
                )
            });
            question = turn.normalized.clone();
            Origin::UserRequest
        } else if question == turn.normalized {
            Origin::UserRequest
        } else {
            turn.refers_to = parts
                .iter()
                .filter_map(|(_, o)| match o {
                    Origin::ContextReference { action } => Some(action.clone()),
                    _ => None,
                })
                .collect();
            turn.refers_to.dedup();
            Origin::ModelProposed
        };
        let parts = if invented.is_empty() && !displaced && resolved.is_none() {
            parts
        } else {
            vec![]
        };
        let mut recorded = BTreeMap::from([(
            "question".to_string(),
            Arg {
                value: question.clone(),
                origin,
                parts,
            },
        )]);

        // Scope: the client's choice stands. Otherwise a document is narrowed to only when its name is real and traced.
        let mut scope = Scope {
            source_id: req.source_id.clone(),
            folder: None,
            documents: (!req.documents.is_empty()).then(|| req.documents.clone()),
        };
        let mut pinned: Option<(String, String)> = None;
        if scope.source_id.is_some() || scope.documents.is_some() {
            recorded.insert(
                "scope".into(),
                Arg::new("selected in the client", Origin::Config),
            );
        } else if let Some(named) = args.get("document") {
            let Ok(docs) = self.inventory().await else {
                return self.end(
                    turn,
                    Status::Failed,
                    "I couldn't read the library just now, so I haven't run that.",
                );
            };
            let wanted = provenance::name_words(named);
            let same: Vec<&(String, String)> = docs
                .iter()
                .filter(|(_, n)| {
                    n.eq_ignore_ascii_case(named) || provenance::name_words(n) == wanted
                })
                .collect();
            let similar = docs
                .iter()
                .any(|(_, n)| provenance::name_words(n).iter().any(|w| wanted.contains(w)));
            match same.first().filter(|_| same.len() == 1) {
                Some((id, name)) => {
                    let origin = if provenance::names_document(&user, name) {
                        Some(Origin::UserRequest)
                    } else {
                        // Just picked up: the file cited then is in hand, though nothing here has quoted it yet.
                        let resumed = || {
                            let file = self.k.resumed_file(&context.turns, &self.session)?;
                            (file == *name).then(|| context.turns.last().map(|t| t.id.clone()))?
                        };
                        context
                            .referenced(name)
                            .or_else(resumed)
                            .map(|action| Origin::ContextReference { action })
                    };
                    match origin {
                        Some(o) => {
                            scope.documents = Some(vec![id.clone()]);
                            pinned = Some((id.clone(), name.clone()));
                            recorded.insert("document".into(), Arg::new(name.clone(), o));
                        }
                        None => turn.notes.push(
                            "a document nobody named was not used to narrow the search".into(),
                        ),
                    }
                }
                // Nothing like it in the library, and the user asked for it by that name: say so rather than answer from elsewhere.
                None if !similar && provenance::names_document(&user, named) => {
                    return self.end(
                        turn,
                        Status::NeedsClarification,
                        &format!("I don't have a document called {named}. Which one do you mean?"),
                    );
                }
                None => turn.notes.push(format!(
                    "no single document is called {named}, so the whole library was searched"
                )),
            }
        } else if let Some((id, name, action)) =
            self.bound_version(context, &turn.original, &question).await
        {
            // The user chose a version earlier in this conversation ("use the revised report"): it stays the one read.
            scope.documents = Some(vec![id.clone()]);
            recorded.insert(
                "document".into(),
                Arg::new(name.clone(), Origin::ContextReference { action }),
            );
            turn.notes
                .push(format!("the version you chose earlier, {name}, was used"));
            pinned = Some((id, name));
        }
        if pinned.is_none()
            && scope.source_id.is_none()
            && scope.documents.is_none()
            && self
                .remembered_version_question(req, turn, context, &question)
                .await
        {
            return;
        }
        if !self.dispatch(turn, "documents.ask", recorded) {
            return;
        }
        let scope = (scope.source_id.is_some() || scope.documents.is_some()).then_some(scope);
        // A short follow-up ("and for the South?") only means something beside what came before it, so the earlier
        // questions and answers go with it, as fields of their own. A question that stands alone takes none.
        let history = if semantics::leans(&turn.original, context.pending().is_some()) {
            earlier_answers(context)
        } else {
            vec![]
        };
        let ask = AskRequest {
            question: question.clone(),
            scope,
            stream: false,
            history,
        };
        let ran =
            match self.worker_ask(turn, ask).await {
                Asked::NoSlot => {
                    return self.finish(
                        turn,
                        Status::Cancelled,
                        "That was cancelled, so there is no answer.",
                    )
                }
                Asked::Busy => return self.finish(
                    turn,
                    Status::Busy,
                    "The document engine is busy with other questions, so I haven't run this one.",
                ),
                Asked::Lost => {
                    return self.finish(
                        turn,
                        Status::Failed,
                        "The question was lost before it was answered.",
                    )
                }
                Asked::Ran(r) => r,
            };
        let Ran {
            result,
            error,
            cancelled,
            exit: worker_exit,
        } = ran;
        // A turn that was stopped publishes nothing and tries no other route, whatever the worker said last.
        if self.stopped() {
            if let Some(a) = &mut turn.action {
                a.cancellation = Some(json!({"worker": worker_exit, "inference": "unverified"}));
            }
            turn.outcome = Some("cancelled".into());
            return self.finish(
                turn,
                Status::Cancelled,
                "That was cancelled, so there is no answer.",
            );
        }
        let result = match result {
            Some(mut r) => {
                r.enforce_verification();
                self.guard_trace(&mut r).await;
                Some(r)
            }
            None => None,
        };
        match result {
            Some(mut r) => {
                let offered = r.unverified.take();
                // Only the person's own question shows an unverified calculation: a step of a plan or a task feeds what
                // comes after it, and keeps the checked reply.
                if let Some(u) =
                    offered.filter(|_| !self.in_plan && !self.background && turn.step.is_none())
                {
                    turn.diagnostic_trace = r.diagnostic_trace.clone();
                    let answer = self.unverified(turn, *u, &r);
                    return self.finish(turn, Status::Answered, &answer);
                }
                turn.outcome = r.answer_outcome.clone();
                turn.diagnostic_trace = r.diagnostic_trace.clone();
                self.note_thread(req, turn, &question, &r, pinned).await;
                let no_fallback = r
                    .answer_outcome
                    .as_deref()
                    .and_then(docket_proto::turn::AnswerOutcome::parse)
                    .is_some_and(|o| !o.allows_fallback());
                // One vocabulary: an engine that asks which table or version is meant has asked a question, whatever else it says.
                let asks = r
                    .answer_outcome
                    .as_deref()
                    .and_then(docket_proto::turn::AnswerOutcome::parse)
                    == Some(docket_proto::turn::AnswerOutcome::ClarificationRequired);
                // An answer the engine itself calls insufficient or unsupported is not an answered turn, whatever text came with it.
                let kept = !r.abstained
                    && r.answer_outcome
                        .as_deref()
                        .and_then(docket_proto::turn::AnswerOutcome::parse)
                        .is_none_or(|o| o.is_answered());
                let status = if asks {
                    Status::NeedsClarification
                } else if !kept {
                    Status::Abstained
                } else {
                    Status::Answered
                };
                if let Some(a) = &mut turn.action {
                    if kept && !r.citations.is_empty() {
                        a.values = if followup::quoted(&r) {
                            vec![]
                        } else {
                            provenance::figures(&r.answer)
                        };
                        a.evidence = r
                            .citations
                            .iter()
                            .filter_map(|c| {
                                c.evidence_version_id.as_ref().map(|v| Evidence {
                                    chunk_id: c
                                        .resolved_chunk_id
                                        .clone()
                                        .unwrap_or_else(|| c.chunk_id.clone()),
                                    version_id: v.clone(),
                                    document_id: r.document_of(&c.chunk_id),
                                    name: c.source_display_name.clone(),
                                })
                            })
                            .collect();
                    }
                }
                let mut answer = r.answer.clone();
                let mut status = status;
                turn.citations = r.citations;
                turn.abstention_reason = r.abstention_reason;
                turn.warning_codes = r.warning_codes;
                turn.citation_violations = r.citation_violations;
                turn.completeness = r.completeness;
                turn.grounding = "documents".into();
                // The table engine states a typed figure only for an answer it computed itself and checked.
                turn.from_rows = status == Status::Answered && r.resolved_value.is_some();
                let found = turn.citations.clone();
                if let Some((text, sources, evidence)) = if no_fallback {
                    None
                } else {
                    self.cross_check(turn, context, &answer, r.abstained, &found)
                        .await
                } {
                    (answer, status) = (text, Status::Answered);
                    // The reply is now the comparison, not the engine's answer these described.
                    turn.drop_answer_details();
                    turn.citations.extend(sources);
                    if let Some(a) = &mut turn.action {
                        a.status = status;
                        a.evidence.extend(evidence);
                        a.values = provenance::figures(&answer);
                    }
                }
                self.finish(turn, status, &answer);
            }
            None if cancelled => {
                turn.outcome = Some("cancelled".into());
                if let Some(a) = &mut turn.action {
                    a.cancellation =
                        Some(json!({"worker": worker_exit, "inference": "unverified"}));
                }
                self.finish(
                    turn,
                    Status::Cancelled,
                    "That was cancelled, so there is no answer.",
                )
            }
            None => {
                // Only the engine being unreachable, crashed or timing out is an infrastructure failure. An empty library or
                // a request the engine rejects is a plain answer about the evidence or the operation.
                let (code, why) =
                    error.unwrap_or_else(|| (String::new(), "it did not answer".into()));
                let (status, outcome) = match code.as_str() {
                    "no_content" => (Status::Abstained, "insufficient_evidence"),
                    "bad_request" => (Status::Abstained, "unsupported_operation"),
                    _ => (Status::Failed, "infrastructure_failure"),
                };
                turn.outcome = Some(outcome.into());
                self.finish(
                    turn,
                    status,
                    &format!("I couldn't get an answer from your documents: {why}."),
                );
            }
        }
    }
}

// ---- HTTP -------------------------------------------------------------------------------------------------------------
fn error(status: StatusCode, message: &str) -> Response {
    (
        status,
        Json(json!({"error": {"code": "kernel", "message": message}})),
    )
        .into_response()
}

/// Cancels a turn whose client went away before it finished.
struct CancelOnDrop(Arc<Kernel>, Option<String>);

impl Drop for CancelOnDrop {
    fn drop(&mut self) {
        if let Some(request_id) = self.1.take() {
            self.0.cancel(&CancelRequest {
                scope: CancelScope::Task,
                conversation_id: None,
                request_id: Some(request_id),
                turn_id: None,
            });
        }
    }
}

async fn post_turn(State(k): State<Arc<Kernel>>, Json(mut req): Json<TurnRequest>) -> Response {
    let request = req.request_id.get_or_insert_with(|| k.id("r")).clone();
    let mut guard = CancelOnDrop(k.clone(), Some(request));
    if req.stream {
        // The turn runs on its own; the stream relays what it reports. Dropping the stream cancels it.
        let (tx, rx) = tokio::sync::mpsc::unbounded_channel();
        let done = tokio::spawn({
            let (k, tx) = (k.clone(), tx.clone());
            async move {
                let out = match k.turn_with(req, Some(tx.clone())).await {
                    Ok(mut v) => {
                        v["event"] = json!("result");
                        v
                    }
                    Err(m) => json!({"event": "error", "error": {"message": m}}),
                };
                let _ = tx.send(out);
            }
        });
        drop((tx, done));
        let stream = futures_util::stream::unfold((rx, guard), |(mut rx, mut guard)| async move {
            let v: Value = rx.recv().await?;
            let name = v["event"].as_str().unwrap_or("event").to_string();
            if name == "result" || name == "error" {
                guard.1 = None;
            }
            Some((
                Ok::<_, std::convert::Infallible>(
                    SseEvent::default().event(name).data(v.to_string()),
                ),
                (rx, guard),
            ))
        });
        return Sse::new(stream)
            .keep_alive(KeepAlive::default())
            .into_response();
    }
    let done = tokio::spawn(k.turn(req)).await;
    guard.1 = None;
    match done {
        Ok(Ok(v)) => Json(v).into_response(),
        Ok(Err(m)) => error(StatusCode::BAD_REQUEST, m),
        Err(_) => error(StatusCode::INTERNAL_SERVER_ERROR, "the turn failed"),
    }
}

/// The session's conversations, newest first, with which one is current and what they take on disk.
fn overview(k: &Kernel, session: &str) -> Value {
    json!({"conversations": k.store.list(session, None), "current": k.store.current(session), "stored_bytes": k.store.bytes()})
}

/// `?session_id=…`, "local" when absent.
fn session_of(q: Option<String>) -> Option<String> {
    let s = q
        .as_deref()
        .and_then(|q| q.split('&').find_map(|p| p.strip_prefix("session_id=")))
        .unwrap_or("local")
        .to_string();
    store::valid_id(&s).then_some(s)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct NewSession {
    session_id: String,
}

/// Claim a session name other than `local`. Its key is returned once.
async fn new_session(State(k): State<Arc<Kernel>>, Json(req): Json<NewSession>) -> Response {
    match k.sessions.issue(&req.session_id) {
        Ok(key) => (
            StatusCode::CREATED,
            Json(json!({"session_id": req.session_id, "session_key": key})),
        )
            .into_response(),
        Err(why) => error(StatusCode::CONFLICT, why),
    }
}

async fn list_conversations(
    State(k): State<Arc<Kernel>>,
    RawQuery(q): RawQuery,
    headers: HeaderMap,
) -> Response {
    // `?q=words`: only the conversations that hold them, by name or by what was said.
    let about = q.as_deref().and_then(|q| {
        q.split('&')
            .find_map(|p| p.strip_prefix("q="))
            .map(unescaped)
    });
    let session = match k.caller(q, &headers) {
        Ok(s) => s,
        Err(r) => return r,
    };
    let mut v = overview(&k, &session);
    if let Some(about) = about.filter(|a| !a.trim().is_empty()) {
        v["conversations"] = json!(k.store.list(&session, Some(about.trim())));
    }
    Json(v).into_response()
}

/// A query value with its `%XX` and `+` escapes undone.
fn unescaped(value: &str) -> String {
    let b = value.as_bytes();
    let (mut out, mut i) = (Vec::with_capacity(b.len()), 0);
    while i < b.len() {
        let hex = (b[i] == b'%')
            .then(|| value.get(i + 1..i + 3))
            .flatten()
            .and_then(|h| u8::from_str_radix(h, 16).ok());
        match hex {
            Some(byte) => (out.push(byte), i += 3),
            None => (out.push(if b[i] == b'+' { b' ' } else { b[i] }), i += 1),
        };
    }
    String::from_utf8_lossy(&out).into_owned()
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Rename {
    title: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Ticked {
    documents: Vec<String>,
}

/// Change one of the caller's own conversations.
fn amend_own(
    k: &Kernel,
    id: &str,
    q: Option<String>,
    headers: &HeaderMap,
    f: impl FnOnce(&mut store::Conversation),
) -> Response {
    let session = match k.caller(q, headers) {
        Ok(s) => s,
        Err(r) => return r,
    };
    if !store::valid_id(id) || k.store.load(id).is_none_or(|c| c.session != session) {
        return error(StatusCode::NOT_FOUND, "no such conversation");
    }
    match k.store.amend(id, f) {
        Ok(true) => Json(overview(k, &session)).into_response(),
        _ => error(
            StatusCode::INTERNAL_SERVER_ERROR,
            "the conversation could not be changed",
        ),
    }
}

/// An empty title goes back to how the conversation began.
async fn rename_conversation(
    State(k): State<Arc<Kernel>>,
    Path(id): Path<String>,
    RawQuery(q): RawQuery,
    headers: HeaderMap,
    Json(req): Json<Rename>,
) -> Response {
    let title = clip(req.title.trim(), 80);
    amend_own(&k, &id, q, &headers, |c| {
        c.title = Some(title).filter(|t| !t.is_empty())
    })
}

/// What is ticked in the window now, so that it holds before anything is typed.
async fn scope_conversation(
    State(k): State<Arc<Kernel>>,
    Path(id): Path<String>,
    RawQuery(q): RawQuery,
    headers: HeaderMap,
    Json(req): Json<Ticked>,
) -> Response {
    if req.documents.len() > 500 || req.documents.iter().any(|d| d.len() > 256) {
        return error(StatusCode::BAD_REQUEST, "too many documents");
    }
    amend_own(&k, &id, q, &headers, |c| c.scope = req.documents)
}

/// A new, empty conversation, made current.
async fn new_conversation(
    State(k): State<Arc<Kernel>>,
    RawQuery(q): RawQuery,
    headers: HeaderMap,
) -> Response {
    let session = match k.caller(q, &headers) {
        Ok(s) => s,
        Err(r) => return r,
    };
    // An unused empty one is taken again rather than piling up.
    let id = match k
        .store
        .list(&session, None)
        .into_iter()
        .find(|c| c.turns == 0 && !c.damaged)
    {
        Some(c) => c.id,
        None if k.store.count() >= store::MAX_CONVERSATIONS => {
            return error(
                StatusCode::CONFLICT,
                "too many stored conversations; delete some first",
            )
        }
        None => k.id("c"),
    };
    if k.store
        .update(&id, &session, |_| ())
        .and_then(|_| k.store.set_current(&session, &id))
        .is_err()
    {
        return error(
            StatusCode::INTERNAL_SERVER_ERROR,
            "the conversation could not be created",
        );
    }
    let mut v = overview(&k, &session);
    v["current"] = json!(id);
    Json(v).into_response()
}

async fn select_conversation(
    State(k): State<Arc<Kernel>>,
    Path(id): Path<String>,
    RawQuery(q): RawQuery,
    headers: HeaderMap,
) -> Response {
    let session = match k.caller(q, &headers) {
        Ok(s) => s,
        Err(r) => return r,
    };
    if !store::valid_id(&id) || k.store.load(&id).is_none_or(|c| c.session != session) {
        return error(StatusCode::NOT_FOUND, "no such conversation");
    }
    if k.store.set_current(&session, &id).is_err() {
        return error(
            StatusCode::INTERNAL_SERVER_ERROR,
            "the conversation could not be selected",
        );
    }
    Json(overview(&k, &session)).into_response()
}

async fn post_cancel(State(k): State<Arc<Kernel>>, Json(req): Json<CancelRequest>) -> Response {
    Json(json!({"matched": k.cancel(&req)})).into_response()
}

async fn get_conversation(
    State(k): State<Arc<Kernel>>,
    Path(id): Path<String>,
    RawQuery(q): RawQuery,
    headers: HeaderMap,
) -> Response {
    let session = match k.caller(q, &headers) {
        Ok(s) => s,
        Err(r) => return r,
    };
    if !store::valid_id(&id) {
        return error(StatusCode::BAD_REQUEST, "not a conversation id");
    }
    if k.store.damaged(&id) {
        return error(
            StatusCode::CONFLICT,
            "that conversation's record is damaged",
        );
    }
    let Some(c) = k.store.load(&id).filter(|c| c.session == session) else {
        return error(StatusCode::NOT_FOUND, "no such conversation");
    };
    // Re-check sources first, so a removed one is never shown again; what cannot be checked now is withheld.
    let shown = k.context(&id, &c.session, None).await;
    let c_session = c.session.clone();
    let mut now = k.store.load(&id).unwrap_or(c);
    for t in &mut now.turns {
        let checked = shown.turns.iter().any(|s| s.id == t.id);
        if !checked && t.action.as_ref().is_some_and(|a| !a.evidence.is_empty()) {
            t.answer = "This answer is not shown: its source could not be confirmed.".into();
            t.citations.clear();
            t.drop_answer_details();
        }
    }
    // A message with several requests is shown once, with its steps' answers as they stand now.
    let steps = now.turns.clone();
    for t in now.turns.iter_mut().filter(|t| t.path == plan::PLAN) {
        plan::compose(t, &steps);
    }
    // A change that was asked about and has since been agreed to, refused or has lapsed asks nothing any more.
    for t in now.turns.iter_mut().filter(|t| t.asked_yes) {
        t.settled = !k.still_asked(&c_session, t);
    }
    now.turns.retain(|t| t.step.is_none());
    Json(now).into_response()
}

async fn delete_conversation(
    State(k): State<Arc<Kernel>>,
    Path(id): Path<String>,
    RawQuery(q): RawQuery,
    headers: HeaderMap,
) -> Response {
    let session = match k.caller(q, &headers) {
        Ok(s) => s,
        Err(r) => return r,
    };
    if !store::valid_id(&id) || k.store.load(&id).is_some_and(|c| c.session != session) {
        return error(StatusCode::NOT_FOUND, "no such conversation");
    }
    // Anything still running for it is stopped first; a late result cannot recreate it.
    k.cancel(&CancelRequest {
        scope: CancelScope::Task,
        conversation_id: Some(id.clone()),
        request_id: None,
        turn_id: None,
    });
    // What it proposed and nobody confirmed goes with it.
    lock(&k.pending_memory)
        .entry(session.clone())
        .or_default()
        .retain(|p| p.conversation != id);
    k.save_pending();
    if !k.store.delete(&id) {
        return error(StatusCode::NOT_FOUND, "no such conversation");
    }
    if let Some(a) = &k.actions {
        a.journal.forget(&id);
    }
    k.store
        .journal("conversation_deleted", json!({"conversation": id}));
    Json(json!({"deleted": true})).into_response()
}

/// The browser as it stands, for the desktop. Opening and closing go through ordinary turns, not through here.
impl Kernel {
    /// What is in front: the isolated application if it was opened last, otherwise the browser.
    fn surface(&self, session: &str) -> Option<Arc<web::Web>> {
        self.desk
            .clone()
            .filter(|d| self.desk_front.load(Ordering::SeqCst) && !d.held_by_other(session))
            .or_else(|| self.web.clone())
    }

    /// Only the session that has the isolated application may say whether it is in front.
    fn set_front(&self, session: &str, desk: bool) {
        if !self.desk.as_ref().is_some_and(|d| d.held_by_other(session)) {
            self.desk_front.store(desk, Ordering::SeqCst);
        }
    }

    #[allow(clippy::result_large_err)]
    /// The session a request is made for, proved where proof is needed.
    pub(super) fn caller(
        &self,
        q: Option<String>,
        headers: &HeaderMap,
    ) -> Result<String, Response> {
        let Some(session) = session_of(q) else {
            return Err(error(StatusCode::BAD_REQUEST, "not a session id"));
        };
        if !self.sessions.admits_headers(&session, headers) {
            return Err(error(
                StatusCode::FORBIDDEN,
                "that session needs its own key",
            ));
        }
        Ok(session)
    }
}

async fn get_web(
    State(k): State<Arc<Kernel>>,
    RawQuery(q): RawQuery,
    headers: HeaderMap,
) -> Response {
    let session = match k.caller(q, &headers) {
        Ok(s) => s,
        Err(r) => return r,
    };
    let Some(web) = k.surface(&session) else {
        return Json(json!({"enabled": false})).into_response();
    };
    let open = web.is_open(&session).await;
    Json(json!({"enabled": true, "open": open, "page": web.last(&session)})).into_response()
}

async fn get_view(
    State(k): State<Arc<Kernel>>,
    RawQuery(q): RawQuery,
    headers: HeaderMap,
) -> Response {
    let session = match k.caller(q, &headers) {
        Ok(s) => s,
        Err(r) => return r,
    };
    let Some(web) = k.surface(&session) else {
        return Json(json!({"enabled": false})).into_response();
    };
    let view = web
        .view(&session)
        .map(|v| visual::published(&v, &web.session_dir(&v.browser_session)));
    Json(json!({"enabled": web.vision().is_some(), "view": view})).into_response()
}

async fn get_tools(State(k): State<Arc<Kernel>>) -> Response {
    let mail = k.mail.configured();
    // Workspace tools are the resolver's only; the earlier planner is never offered them.
    let workspace = |id: &str| {
        k.workspace.is_some()
            && tools::workspace_tool(id)
            && (k.actions.is_some() || tools::spec(id).is_some_and(|t| tools::permitted(t.effect)))
    };
    Json(json!({"tools": tools::REGISTRY.iter().filter(|t| tools::enabled(t.id, mail, k.web.is_some(), k.actions.is_some()) || workspace(t.id) || (k.computer.is_some() && tools::computer_tool(t.id))).collect::<Vec<_>>(), "proposal_schema": tools::proposal_schema(mail, k.web.is_some(), k.actions.is_some())})).into_response()
}

pub fn router(kernel: Arc<Kernel>) -> Router {
    Router::new()
        .route("/v1/kernel/turns", post(post_turn))
        .route("/v1/kernel/sessions", post(new_session))
        .route("/v1/kernel/turns/heard", post(continuity::post_heard))
        .route("/v1/kernel/cancel", post(post_cancel))
        .route(
            "/v1/kernel/conversations",
            get(list_conversations).post(new_conversation),
        )
        .route(
            "/v1/kernel/conversations/{id}/select",
            post(select_conversation),
        )
        .route(
            "/v1/kernel/conversations/{id}",
            get(get_conversation).delete(delete_conversation),
        )
        .route(
            "/v1/kernel/conversations/{id}/rename",
            post(rename_conversation),
        )
        .route(
            "/v1/kernel/conversations/{id}/scope",
            post(scope_conversation),
        )
        .route("/v1/kernel/web", get(get_web))
        .route("/v1/kernel/view", get(get_view))
        .route("/v1/kernel/about", get(about::get_about))
        .route("/v1/kernel/memory", get(memory_turn::get_memory))
        .route(
            "/v1/kernel/memory/{verb}/{id}",
            post(memory_turn::act_memory),
        )
        .route("/v1/kernel/consent/{id}", post(memory_turn::test_consent))
        .route("/v1/kernel/workspace", get(workspace_turn::status))
        .route("/v1/kernel/workspace/revoke", post(workspace_turn::revoke))
        .route(
            "/v1/kernel/workspace/close",
            post(workspace_turn::close_app),
        )
        .route("/v1/kernel/computer", get(computer::status))
        .route("/v1/kernel/computer/windows", get(computer::windows))
        .route(
            "/v1/kernel/computer/window",
            post(computer::select).delete(computer::revoke),
        )
        .route("/v1/kernel/computer/view", get(computer::view))
        .route("/v1/kernel/computer/propose", post(computer::propose))
        .route("/v1/kernel/tools", get(get_tools))
        .route(
            "/v1/kernel/work",
            get(supervisor::list).post(supervisor::create),
        )
        .route("/v1/kernel/work/{id}", get(supervisor::one))
        .route("/v1/kernel/work/{id}/{verb}", post(supervisor::act))
        .route(
            "/v1/kernel/approver",
            get(approver::status).post(approver::open),
        )
        .route("/v1/kernel/actions", get(execute::list))
        .route("/v1/kernel/actions/{id}/approve", post(execute::approve))
        .route("/v1/kernel/actions/{id}/reject", post(execute::reject))
        .route("/v1/kernel/actions/{id}/cancel", post(execute::cancel))
        .route("/v1/kernel/actions/{id}/reconcile", post(execute::check))
        .route("/v1/kernel/grants", get(execute::grants))
        .route("/v1/kernel/grants/revoke", post(execute::revoke))
        .route("/v1/kernel/mail", get(hub::status))
        .route("/v1/kernel/mail/select", post(hub::select))
        .route("/v1/kernel/mail/connect", post(hub::connect))
        .route("/v1/kernel/mail/cancel", post(hub::cancel))
        .route("/v1/kernel/mail/disconnect", post(hub::disconnect))
        .with_state(kernel)
}

#[cfg(test)]
mod planner_tests {
    use super::planner_server;

    fn server(pairs: &[(&str, &str)]) -> Result<(String, Option<String>), String> {
        planner_server(&|name: &str| {
            pairs
                .iter()
                .find(|(n, _)| *n == name)
                .map(|(_, v)| v.to_string())
        })
        .map(|(addr, via)| (addr.to_string(), via.map(|v| v.label())))
    }

    #[test]
    fn the_planner_leaves_this_machine_only_with_both_opt_ins() {
        let local = Ok(("127.0.0.1:11434".to_string(), None));
        let host = ("DOCKET_INFERENCE_HOST", "https://models.example.test");
        let inference = ("DOCKET_ALLOW_REMOTE_INFERENCE", "true");
        let planner = ("DOCKET_ALLOW_REMOTE_PLANNER", "true");
        assert_eq!(server(&[]), local);
        assert_eq!(server(&[host]), local);
        assert_eq!(server(&[host, inference]), local);
        assert_eq!(server(&[host, planner]), local);
        assert_eq!(
            server(&[host, inference, planner]),
            Ok((
                "127.0.0.1:11434".into(),
                Some("models.example.test:443".into())
            ))
        );
        // Plain http to another machine needs its own opt-in, as for documents.
        let plain = ("DOCKET_INFERENCE_HOST", "http://10.0.0.9:11434");
        assert_eq!(server(&[plain, inference, planner]), local);
        assert!(server(&[("DOCKET_ALLOW_REMOTE_PLANNER", "maybe")]).is_err());
    }

    #[test]
    fn a_server_on_this_machine_is_followed_and_the_old_setting_wins() {
        let host = ("OLLAMA_HOST", "http://localhost:8080");
        assert_eq!(server(&[host]), Ok(("127.0.0.1:8080".into(), None)));
        assert_eq!(
            server(&[host, ("DOCKET_QUERY_MODEL_ADDR", "127.0.0.1:1")]),
            Ok(("127.0.0.1:8080".into(), None))
        );
        assert_eq!(
            server(&[host, ("DOCKET_KERNEL_MODEL_ADDR", "127.0.0.1:2")]),
            Ok(("127.0.0.1:2".into(), None))
        );
        assert!(server(&[("DOCKET_KERNEL_MODEL_ADDR", "10.0.0.9:2")]).is_err());
    }
}
