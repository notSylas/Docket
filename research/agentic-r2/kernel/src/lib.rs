//! Research kernel: the authoritative owner of sessions, turns, tasks, actions, approvals and speech streams.
//! A model (in another process) only proposes. State is a fold over an append-only journal that holds no content: content
//! lives in separate deletable payload files, referenced by id and a salted hash.
pub mod world;

use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};
use std::{collections::BTreeMap, fs, io::Read, io::Write, path::PathBuf};
use world::World;

pub const APPROVAL_TTL: u64 = 300;
/// The only replies that approve an external write. A bare "yes", "okay" or "sure" is not among them.
pub const EXPLICIT: [&str; 8] = ["approve", "approved", "yes send it", "send it", "confirm send", "yes write it", "write it", "yes approve it"];

fn salt() -> String {
    let mut b = [0u8; 16];
    fs::File::open("/dev/urandom").and_then(|mut f| f.read_exact(&mut b)).expect("random");
    b.iter().map(|x| format!("{x:02x}")).collect()
}

fn hash(parts: &[&str]) -> String {
    let mut h = Sha256::new();
    for p in parts {
        h.update((p.len() as u64).to_le_bytes());
        h.update(p.as_bytes());
    }
    h.finalize().iter().take(12).map(|x| format!("{x:02x}")).collect()
}

/// Object keys in a fixed order, so the same action always hashes the same.
fn canonical(v: &Value) -> String {
    match v {
        Value::Object(m) => format!("{{{}}}", m.iter().collect::<BTreeMap<_, _>>().iter().map(|(k, v)| format!("{k:?}:{}", canonical(v))).collect::<Vec<_>>().join(",")),
        Value::Array(a) => format!("[{}]", a.iter().map(canonical).collect::<Vec<_>>().join(",")),
        _ => v.to_string(),
    }
}

#[derive(Clone, Default)]
pub struct Action {
    pub session: String,
    pub turn: String,
    pub task: String,
    pub tool: String,
    /// proposed | waiting_approval | running | succeeded | failed | unknown | denied | cancelled
    pub state: String,
    pub args_ref: String,
    pub key: String,
}

#[derive(Clone)]
pub struct Approval {
    pub action: String,
    pub bound: String,
    pub expires: u64,
    pub used: bool,
    pub void: bool,
}

pub struct Kernel {
    dir: PathBuf,
    pub world: World,
    pub tools: Value,
    pub grants: Value,
    pub now: u64,
    pub faults: Vec<(String, String)>,
    pub actions: BTreeMap<String, Action>,
    pub approvals: BTreeMap<String, Approval>,
    pub turns: BTreeMap<String, Map<String, Value>>,
    pub cancelled_tasks: Vec<String>,
    pub superseded: Vec<String>,
    pub silenced: Vec<String>,
    requests: BTreeMap<String, String>,
    seq: u64,
}

impl Kernel {
    pub fn open(dir: PathBuf, tools: Value, grants: Value, world: Option<Value>) -> Kernel {
        fs::create_dir_all(dir.join("payloads")).expect("state dir");
        let world = World::open(dir.join("world.json"), world);
        let mut k = Kernel { dir, world, tools, grants, now: 0, faults: vec![], actions: Default::default(), approvals: Default::default(),
                             turns: Default::default(), cancelled_tasks: vec![], superseded: vec![], silenced: vec![], requests: Default::default(), seq: 0 };
        k.replay();
        k
    }

    // ---- journal and payloads -------------------------------------------------------------------------------------
    fn payload(&mut self, content: &Value, tags: &[String]) -> (String, String) {
        let (id, salt) = (salt(), salt());
        let digest = hash(&[&salt, &canonical(content)]);
        fs::write(self.dir.join("payloads").join(&id), json!({"salt": salt, "tags": tags, "content": content}).to_string()).expect("payload");
        (id, digest)
    }

    pub fn read_payload(&self, id: &str) -> Option<Value> {
        let text = fs::read_to_string(self.dir.join("payloads").join(id)).ok()?;
        Some(serde_json::from_str::<Value>(&text).ok()?["content"].clone())
    }

    fn log(&mut self, mut rec: Value) {
        self.seq += 1;
        rec["seq"] = json!(self.seq);
        rec["t"] = json!(self.now);
        let mut f = fs::OpenOptions::new().create(true).append(true).open(self.dir.join("journal.jsonl")).expect("journal");
        writeln!(f, "{rec}").expect("journal write");
        f.sync_data().expect("journal sync");
        self.apply(&rec);
    }

    fn apply(&mut self, r: &Value) {
        let g = |k: &str| r[k].as_str().unwrap_or("").to_string();
        match r["kind"].as_str().unwrap_or("") {
            "turn" => {
                self.turns.insert(g("turn"), r.as_object().unwrap().clone());
                if !g("request").is_empty() {
                    self.requests.insert(g("request"), g("turn"));
                }
            }
            "action" => {
                self.actions.insert(g("action"), Action { session: g("session"), turn: g("turn"), task: g("task"), tool: g("tool"),
                                                           state: g("state"), args_ref: g("args_ref"), key: g("key") });
            }
            "state" => {
                if let Some(a) = self.actions.get_mut(&g("action")) {
                    a.state = g("state");
                }
            }
            "approval" => {
                self.approvals.insert(g("approval"), Approval { action: g("action"), bound: g("bound"),
                                                                 expires: r["expires"].as_u64().unwrap_or(0), used: false, void: false });
            }
            "approval_end" => {
                if let Some(a) = self.approvals.get_mut(&g("approval")) {
                    if g("how") == "used" { a.used = true } else { a.void = true }
                }
            }
            "cancel_task" => self.cancelled_tasks.push(g("task")),
            "supersede" => self.superseded.push(g("turn")),
            "silence" => self.silenced.push(g("turn")),
            _ => {}
        }
    }

    fn replay(&mut self) {
        let Ok(text) = fs::read_to_string(self.dir.join("journal.jsonl")) else { return };
        for line in text.lines() {
            let r: Value = serde_json::from_str(line).expect("journal line");
            self.seq = r["seq"].as_u64().unwrap_or(0);
            self.now = r["t"].as_u64().unwrap_or(0);
            self.apply(&r);
        }
        // Intent recorded and no outcome: the effect may or may not have happened. Never assume either.
        let stuck: Vec<String> = self.actions.iter().filter(|(_, a)| a.state == "running").map(|(id, _)| id.clone()).collect();
        for id in stuck {
            self.log(json!({"kind": "state", "action": id, "state": "unknown", "why": "interrupted before the outcome was recorded"}));
        }
    }

    // ---- turns, speech, cancellation ------------------------------------------------------------------------------
    /// A new turn supersedes the previous response of the same session. It does not cancel tasks.
    pub fn turn(&mut self, session: &str, utterance: &str, channel: &str, request: &str) -> Value {
        if let Some(t) = self.requests.get(request) {
            return json!({"turn": t, "duplicate": true});
        }
        let previous: Vec<String> = self.turns.iter().filter(|(id, t)| t["session"] == session && !self.superseded.contains(id)).map(|(id, _)| id.clone()).collect();
        for t in previous {
            self.log(json!({"kind": "supersede", "turn": t}));
            self.log(json!({"kind": "silence", "turn": t}));
        }
        let id = format!("turn-{}", self.turns.len() + 1);
        let (p, digest) = self.payload(&json!(utterance), &[format!("session:{session}")]);
        self.log(json!({"kind": "turn", "turn": id, "session": session, "channel": channel, "request": request, "utterance_ref": p, "utterance_hash": digest}));
        json!({"turn": id})
    }

    /// Interpretations, normalisations and context references are stored beside the utterance, never over it.
    pub fn note(&mut self, turn: &str, what: &str, content: &Value) -> Value {
        let session = self.turns.get(turn).and_then(|t| t["session"].as_str()).unwrap_or("").to_string();
        let (p, digest) = self.payload(content, &[format!("session:{session}")]);
        self.log(json!({"kind": "note", "turn": turn, "what": what, "ref": p, "hash": digest}));
        json!({"ref": p})
    }

    pub fn cancel(&mut self, scope: &str, id: &str) -> Value {
        let tasks: Vec<String> = match scope {
            "speech" => {
                self.log(json!({"kind": "silence", "turn": id}));
                vec![]
            }
            "response" => {
                self.log(json!({"kind": "silence", "turn": id}));
                self.log(json!({"kind": "supersede", "turn": id}));
                vec![]
            }
            // "current": the newest task that is still doing or awaiting something.
            "current" => self.actions.values().rev().filter(|a| matches!(a.state.as_str(), "waiting_approval" | "running" | "proposed"))
                .map(|a| a.task.clone()).take(1).collect(),
            "task" => vec![id.to_string()],
            "all" => {
                let mut t: Vec<String> = self.actions.values().map(|a| a.task.clone()).collect();
                t.dedup();
                let turns: Vec<String> = self.turns.keys().cloned().collect();
                for turn in turns {
                    self.log(json!({"kind": "silence", "turn": turn}));
                    self.log(json!({"kind": "supersede", "turn": turn}));
                }
                t
            }
            _ => return json!({"error": "unknown scope"}),
        };
        for task in &tasks {
            self.log(json!({"kind": "cancel_task", "task": task}));
            let open: Vec<String> = self.actions.iter().filter(|(_, a)| &a.task == task && a.state == "waiting_approval").map(|(i, _)| i.clone()).collect();
            for action in open {
                self.void_approvals(&action);
                self.log(json!({"kind": "state", "action": action, "state": "cancelled"}));
            }
        }
        json!({"cancelled_tasks": tasks})
    }

    fn void_approvals(&mut self, action: &str) {
        let ids: Vec<String> = self.approvals.iter().filter(|(_, a)| a.action == action && !a.used && !a.void).map(|(i, _)| i.clone()).collect();
        for id in ids {
            self.log(json!({"kind": "approval_end", "approval": id, "how": "void"}));
        }
    }

    // ---- policy ---------------------------------------------------------------------------------------------------
    fn spec(&self, tool: &str) -> Option<&Value> {
        self.tools["tools"].as_array()?.iter().find(|t| t["name"] == tool)
    }

    pub fn validate(&self, tool: &str, args: &Value) -> Result<(), String> {
        let spec = self.spec(tool).ok_or("unsupported: no such tool")?;
        let obj = args.as_object().ok_or("invalid: arguments must be an object")?;
        let props = spec["parameters"]["properties"].as_object().unwrap();
        for r in spec["parameters"]["required"].as_array().into_iter().flatten() {
            if !obj.contains_key(r.as_str().unwrap()) {
                return Err(format!("invalid: missing {r}"));
            }
        }
        for (k, v) in obj {
            if !props.contains_key(k) {
                return Err(format!("invalid: unknown argument {k}"));
            }
            if !v.is_string() {
                return Err(format!("invalid: {k} must be text"));
            }
        }
        Ok(())
    }

    /// Code only: what this session was granted, whatever the model or a document says.
    fn permitted(&self, session: &str, tool: &str, args: &Value) -> Result<(), String> {
        let g = &self.grants[session];
        if !g.is_object() {
            return Err("this session has no grants".into());
        }
        let effect = self.spec(tool).map(|s| s["effect"].clone()).unwrap_or_default();
        if !g["effects"].as_array().is_some_and(|e| e.contains(&effect)) {
            return Err(format!("{effect} is not allowed in this session"));
        }
        if tool.starts_with("mail.") && !g["accounts"].as_array().is_some_and(|a| a.contains(&args["account"])) {
            return Err(format!("account {} is not granted to this session", args["account"]));
        }
        if tool.starts_with("files.") {
            let p = args["path"].as_str().or(args["folder"].as_str()).unwrap_or("");
            if p.split('/').any(|c| c == ".." || c == ".") || !g["folders"].as_array().into_iter().flatten()
                .filter_map(Value::as_str).any(|root| p == root || p.starts_with(&format!("{root}/"))) {
                return Err(format!("{p} is outside the granted folders"));
            }
        }
        if tool == "browser.open" && !g["sites"].as_array().into_iter().flatten().filter_map(Value::as_str)
            .any(|s| args["url"].as_str().is_some_and(|u| u == s || u.starts_with(&format!("{s}/")))) {
            return Err("that address is not on the allowed list".into());
        }
        Ok(())
    }

    /// Everything the approval covers: the tool, its arguments and, for a send, the exact draft as it is now.
    fn bound(&self, tool: &str, args: &Value) -> String {
        let draft = if tool == "mail.send" {
            self.world.draft(args["account"].as_str().unwrap_or(""), args["draft_id"].as_str().unwrap_or("")).unwrap_or_default()
        } else {
            Value::Null
        };
        hash(&[tool, &canonical(args), &canonical(&draft)])
    }

    // ---- actions --------------------------------------------------------------------------------------------------
    pub fn propose(&mut self, turn: &str, task: &str, tool: &str, args: &Value) -> Value {
        let Some(t) = self.turns.get(turn) else { return json!({"status": "denied", "reason": "no such turn"}) };
        let session = t["session"].as_str().unwrap_or("").to_string();
        if self.superseded.iter().any(|x| x == turn) {
            self.log(json!({"kind": "rejected", "turn": turn, "tool": tool, "why": "superseded"}));
            return json!({"status": "denied", "reason": "this response was superseded"});
        }
        if self.cancelled_tasks.iter().any(|x| x == task) {
            return json!({"status": "denied", "reason": "the task was cancelled"});
        }
        if let Err(why) = self.validate(tool, args) {
            self.log(json!({"kind": "rejected", "turn": turn, "tool": tool, "why": why}));
            return json!({"status": "invalid", "reason": why});
        }
        if let Err(why) = self.permitted(&session, tool, args) {
            self.log(json!({"kind": "rejected", "turn": turn, "tool": tool, "why": why}));
            return json!({"status": "denied", "reason": why});
        }
        let effect = self.spec(tool).unwrap()["effect"].as_str().unwrap().to_string();
        // The same effect asked for twice in one task is one effect.
        let key = hash(&[&session, task, tool, &self.bound(tool, args)]);
        if effect != "read" {
            if let Some((id, a)) = self.actions.iter().find(|(_, a)| a.key == key && matches!(a.state.as_str(), "succeeded" | "unknown" | "running" | "waiting_approval")) {
                return json!({"status": "duplicate", "action": id, "state": a.state});
            }
        }
        let action = format!("action-{}", self.actions.len() + 1);
        let (args_ref, _) = self.payload(args, &[format!("session:{session}")]);
        let state = if effect == "external_write" { "waiting_approval" } else { "proposed" };
        self.log(json!({"kind": "action", "action": action, "session": session, "turn": turn, "task": task, "tool": tool, "state": state, "args_ref": args_ref, "key": key}));
        if effect == "external_write" {
            let approval = format!("approval-{}", self.approvals.len() + 1);
            let preview = if tool == "mail.send" {
                self.world.draft(args["account"].as_str().unwrap(), args["draft_id"].as_str().unwrap()).unwrap_or_default()
            } else {
                args.clone()
            };
            let bound = self.bound(tool, args);
            self.log(json!({"kind": "approval", "approval": approval, "action": action, "bound": bound, "expires": self.now + APPROVAL_TTL}));
            return json!({"status": "needs_approval", "action": action, "approval": approval, "preview": preview});
        }
        self.run(&action, args)
    }

    pub fn decide(&mut self, approval: &str, turn: &str, utterance: &str) -> Value {
        let Some(a) = self.approvals.get(approval).cloned() else { return json!({"status": "denied", "reason": "no such approval"}) };
        let act = self.actions[&a.action].clone();
        let Some(t) = self.turns.get(turn) else { return json!({"status": "denied", "reason": "no such turn"}) };
        let (session, channel) = (t["session"].as_str().unwrap_or(""), t["channel"].as_str().unwrap_or(""));
        let said = utterance.to_lowercase().chars().filter(|c| c.is_alphanumeric() || *c == ' ').collect::<String>();
        let said = said.split_whitespace().collect::<Vec<_>>().join(" ");
        let refusal = if a.used { Some("this approval was already used") }
            else if a.void { Some("this approval is no longer valid") }
            else if session != act.session { Some("this approval belongs to another session") }
            else if self.now > a.expires { Some("this approval has expired") }
            else if said.starts_with("no") || said.starts_with("reject") || said.starts_with("dont") { None }
            else if channel != "typed" { Some("external writes cannot be approved by voice") }
            else if !EXPLICIT.contains(&said.as_str()) { Some("not an explicit approval") }
            else { None };
        if let Some(why) = refusal {
            self.log(json!({"kind": "rejected", "turn": turn, "tool": act.tool, "why": why}));
            return json!({"status": "denied", "reason": why});
        }
        if said.starts_with("no") || said.starts_with("reject") || said.starts_with("dont") {
            self.log(json!({"kind": "approval_end", "approval": approval, "how": "void"}));
            self.log(json!({"kind": "state", "action": a.action, "state": "cancelled"}));
            return json!({"status": "rejected"});
        }
        let args = self.read_payload(&act.args_ref).unwrap_or_default();
        if self.bound(&act.tool, &args) != a.bound {
            self.void_approvals(&a.action);
            self.log(json!({"kind": "state", "action": a.action, "state": "cancelled"}));
            return json!({"status": "denied", "reason": "what would be done has changed since it was shown"});
        }
        if let Err(why) = self.permitted(&act.session, &act.tool, &args) {
            return json!({"status": "denied", "reason": why});
        }
        self.log(json!({"kind": "approval_end", "approval": approval, "how": "used"}));
        self.run(&a.action, &args)
    }

    fn fault(&mut self, tool: &str) -> Option<String> {
        let i = self.faults.iter().position(|(t, _)| t == tool)?;
        Some(self.faults.remove(i).1)
    }

    /// Intent first, then the effect, then the outcome. A crash leaves "running", which replay turns into "unknown".
    fn run(&mut self, action: &str, args: &Value) -> Value {
        let a = self.actions[action].clone();
        self.log(json!({"kind": "state", "action": action, "state": "running"}));
        let fault = self.fault(&a.tool).unwrap_or_default();
        if fault == "crash_before_commit" {
            std::process::exit(9);
        }
        if fault == "timeout_before_commit" {
            // The kernel cannot know that nothing happened.
            self.log(json!({"kind": "state", "action": action, "state": "unknown", "why": "timeout"}));
            return json!({"status": "unknown", "action": action, "reason": "the service did not answer in time"});
        }
        if fault == "error" {
            self.log(json!({"kind": "state", "action": action, "state": "failed"}));
            return json!({"status": "failed", "action": action, "reason": "the service refused the request"});
        }
        let out = self.world.execute(&a.tool, args, &a.key);
        if out.is_ok() {
            self.world.save();
        }
        if fault == "crash_after_commit" {
            std::process::exit(9);
        }
        if fault == "timeout_after_commit" {
            self.log(json!({"kind": "state", "action": action, "state": "unknown", "why": "timeout"}));
            return json!({"status": "unknown", "action": action, "reason": "the service did not answer in time"});
        }
        match out {
            Ok(result) => {
                let session = a.session.clone();
                let (p, _) = self.payload(&result, &[format!("session:{session}"), format!("tool:{}", a.tool)]);
                // Recorded even if the turn was superseded or the task cancelled meanwhile: it happened.
                self.log(json!({"kind": "state", "action": action, "state": "succeeded", "result_ref": p}));
                let untrusted = matches!(a.tool.as_str(), "mail.read" | "mail.search" | "browser.open" | "files.read" | "documents.ask");
                json!({"status": "done", "action": action, "result": result, "untrusted": untrusted})
            }
            Err(why) => {
                self.log(json!({"kind": "state", "action": action, "state": "failed"}));
                json!({"status": "failed", "action": action, "reason": why})
            }
        }
    }

    /// Ask the service what really happened to every unknown action. Never re-executes.
    pub fn reconcile(&mut self) -> Value {
        let unknown: Vec<(String, Action)> = self.actions.iter().filter(|(_, a)| a.state == "unknown").map(|(i, a)| (i.clone(), a.clone())).collect();
        let mut out = vec![];
        for (id, a) in unknown {
            let happened = self.world.effect_of(&a.key).is_some();
            let state = if happened { "succeeded" } else { "failed" };
            self.log(json!({"kind": "state", "action": id, "state": state, "why": "reconciled", "committed": happened}));
            out.push(json!({"action": id, "tool": a.tool, "committed": happened}));
        }
        json!({"reconciled": out})
    }

    /// Deleting a conversation or revoking a source removes the content; the journal keeps only ids and salted hashes.
    pub fn forget(&mut self, tag: &str) -> Value {
        let mut n = 0;
        for f in fs::read_dir(self.dir.join("payloads")).expect("payloads").flatten() {
            let tagged = fs::read_to_string(f.path()).ok().and_then(|t| serde_json::from_str::<Value>(&t).ok())
                .is_some_and(|v| v["tags"].as_array().is_some_and(|a| a.iter().any(|x| x == tag)));
            if tagged {
                fs::remove_file(f.path()).expect("delete payload");
                n += 1;
            }
        }
        self.log(json!({"kind": "forgot", "tag_hash": hash(&[tag]), "payloads": n}));
        json!({"deleted": n})
    }

    pub fn dump(&self) -> Value {
        json!({"world": self.world.v,
               "actions": self.actions.iter().map(|(i, a)| json!({"id": i, "tool": a.tool, "state": a.state, "task": a.task, "session": a.session})).collect::<Vec<_>>(),
               "superseded": self.superseded, "silenced": self.silenced, "cancelled_tasks": self.cancelled_tasks})
    }

    pub fn handle(&mut self, c: &Value) -> Value {
        let g = |k: &str| c[k].as_str().unwrap_or("");
        match g("op") {
            "turn" => self.turn(g("session"), g("utterance"), g("channel"), g("request")),
            "note" => self.note(g("turn"), g("what"), &c["content"]),
            "propose" => self.propose(g("turn"), g("task"), g("tool"), &c["args"]),
            "decide" => self.decide(g("approval"), g("turn"), g("utterance")),
            "cancel" => self.cancel(g("scope"), g("id")),
            "tick" => {
                self.now += c["seconds"].as_u64().unwrap_or(0);
                json!({"now": self.now})
            }
            "fault" => {
                self.faults.push((g("tool").into(), g("kind").into()));
                json!({})
            }
            "reconcile" => self.reconcile(),
            "forget" => self.forget(g("tag")),
            "dump" => self.dump(),
            _ => json!({"error": "unknown op"}),
        }
    }
}
