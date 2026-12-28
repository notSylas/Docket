//! Runs tasks: a bounded queue, admission by free memory, cancellation, pause, approval parking and restart recovery.
//! Only this module changes a task's state. A task's steps run through the ordinary tools, in the task's own record, so
//! permissions, revocation, approval and the action journal are the same ones a turn uses.

use super::actions::{Record, State as ActionState};
use super::cognition::Reading;
use super::store::{now_ms, Status, Turn};
use super::work::{State, Step, StepState, Task};
use super::workflows::{self, Next};
use super::{gate, lock, store, Active, Kernel, Run};
use crate::worker::CancelToken;
use axum::extract::{Path, RawQuery, State as Server};
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::Json;
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::sync::atomic::AtomicBool;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

/// Tasks working at once. Their generations still go one at a time through the gate.
pub const RUNNING: usize = 2;
/// Tasks not yet finished. A further one is refused rather than queued without end.
pub const OPEN: usize = 8;
const TIME_BUDGET_MS: u64 = 10 * 60 * 1000;
const GENERATION_BUDGET: u32 = 4;
/// A task starts only with this much system memory free.
const RESERVE_MIB: u64 = 3000;
const TICK: Duration = Duration::from_millis(250);

#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Verb {
    Cancel,
    Pause,
    Resume,
}

impl Kernel {
    fn reserve_mib() -> u64 {
        std::env::var("DOCKET_KERNEL_RESERVE_MIB")
            .ok()
            .and_then(|v| v.parse().ok())
            .unwrap_or(RESERVE_MIB)
    }

    /// Start the loop that admits queued tasks and watches parked ones. It ends when the kernel does.
    pub(super) fn supervise(self: &Arc<Self>) {
        // What was in flight when the last service stopped is not resumed by itself.
        for t in self.work.all() {
            if matches!(
                t.state,
                State::Created | State::Queued | State::Running | State::Verifying
            ) {
                self.work.update(&t.id, |t| {
                    t.state = if t.state == State::Created {
                        State::Cancelled
                    } else {
                        State::Interrupted
                    };
                    t.error =
                        "The service stopped while this was running. Resume it to continue.".into();
                    t.announced = false;
                });
            }
        }
        let Ok(handle) = tokio::runtime::Handle::try_current() else {
            return;
        };
        let weak = Arc::downgrade(self);
        let wake = self.wake.clone();
        handle.spawn(async move {
            loop {
                tokio::select! {
                    _ = wake.notified() => {}
                    _ = tokio::time::sleep(TICK) => {}
                }
                let Some(k) = weak.upgrade() else { break };
                k.tick().await;
            }
        });
    }

    async fn tick(self: &Arc<Self>) {
        self.run_due();
        let now = now_ms();
        for t in self.work.all().into_iter().filter(Task::open) {
            match t.state {
                State::WaitingApproval => self.settle(&t).await,
                State::WaitingClarification
                    if t.clarification.as_ref().is_none_or(|c| c.expires_ms < now) =>
                {
                    self.finish_task(&t.id, State::Failed, "I asked which one you meant and the question expired, so nothing was changed.");
                }
                State::Queued => {
                    if lock(&self.running).len() >= RUNNING
                        || lock(&self.running).contains_key(&t.id)
                    {
                        continue;
                    }
                    if gate::available_mib().is_some_and(|free| free < Self::reserve_mib()) {
                        self.work.update(&t.id, |t| {
                            t.error = "Waiting for system memory to free up.".into()
                        });
                        continue;
                    }
                    self.start_task(&t.id, |t| {
                        t.state = State::Running;
                        t.error.clear();
                    });
                }
                // No runner holds it (its step could not be recorded, say): said so, never left "working" for good.
                State::Running | State::Verifying if self.orphaned(&t.id) => {
                    self.work.update(&t.id, |t| {
                        t.state = State::Interrupted;
                        t.error = "This stopped before it finished. Resume it to continue.".into();
                        t.announced = false;
                    });
                }
                _ => {}
            }
        }
    }

    /// Still working on record, with nothing running it. Read again: a runner that has just left may have settled it.
    fn orphaned(&self, id: &str) -> bool {
        !lock(&self.running).contains_key(id)
            && self
                .work
                .get(id)
                .is_some_and(|t| matches!(t.state, State::Running | State::Verifying))
    }

    /// Move a task into work and run its steps away from the supervisor loop, which goes on with reminders, other tasks
    /// and approvals meanwhile. A panic in a step ends that task and frees its place.
    fn start_task(self: &Arc<Self>, id: &str, enter: impl FnOnce(&mut Task)) {
        let active = Arc::new(Active {
            said: String::new(),
            turn: self.id("tk"),
            request: id.to_string(),
            stop: CancelToken::new(),
            model: CancelToken::new(),
            superseded: AtomicBool::new(false),
            task: Mutex::new(None),
        });
        lock(&self.running).insert(id.to_string(), active.clone());
        if self.work.update(id, enter).is_none() {
            lock(&self.running).remove(id);
            return;
        }
        let (k, id) = (self.clone(), id.to_string());
        tokio::spawn(async move {
            let work = tokio::spawn({
                let (k, id, active) = (k.clone(), id.clone(), active.clone());
                async move { k.run_task(&id, &active).await }
            });
            if work.await.is_err() {
                k.finish_task(
                    &id,
                    State::Failed,
                    "A step failed unexpectedly. Nothing further was done.",
                );
            }
            lock(&k.running).remove(&id);
            if active.stop.is_cancelled() {
                k.store.journal("task_released", json!({"task": id}));
            }
            k.wake.notify_one();
        });
    }

    pub(super) fn finish_task(&self, id: &str, state: State, text: &str) -> Option<Task> {
        let done = self.work.update(id, |t| {
            t.state = state;
            t.announced = false;
            t.clarification = None;
            if state == State::Completed {
                t.result = text.into();
                t.error.clear();
            } else {
                t.error = text.into();
            }
            for s in &mut t.steps {
                if s.state == StepState::Running {
                    s.state = StepState::Failed;
                    s.ended_ms = now_ms();
                }
            }
        });
        if done.is_some() {
            self.store
                .journal("task_state", json!({"task": id, "state": state}));
        }
        done
    }

    /// Make a task from a predefined template. A repeated request returns the task it already made.
    pub(super) fn new_task(
        &self,
        session: &str,
        origin: &str,
        template: &str,
        params: BTreeMap<String, String>,
        goal: &str,
        request_key: &str,
    ) -> Result<(Task, bool), String> {
        let Some((title, steps)) = workflows::template(template, &params) else {
            return Err("I have no workflow of that kind.".into());
        };
        let t = Task {
            id: self.id("w"),
            number: 0,
            session: session.into(),
            origin: origin.into(),
            request_key: request_key.into(),
            template: template.into(),
            title,
            goal: goal.into(),
            params,
            state: State::Created,
            steps: steps
                .iter()
                .enumerate()
                .map(|(i, (name, title))| Step {
                    id: format!("s{}", i + 1),
                    name: (*name).into(),
                    title: (*title).into(),
                    state: StepState::Pending,
                    note: String::new(),
                    started_ms: 0,
                    ended_ms: 0,
                    executions: vec![],
                })
                .collect(),
            outputs: BTreeMap::new(),
            evidence: vec![],
            clarification: None,
            action: None,
            result: String::new(),
            error: String::new(),
            created_ms: now_ms(),
            updated_ms: now_ms(),
            generations: 0,
            active_ms: 0,
            pause_requested: false,
            announced: true,
            used_workspace: false,
        };
        match self.work.add(t, OPEN) {
            Ok(Some((t, false))) => Ok((t, false)),
            Ok(Some((t, true))) => {
                let t = self
                    .work
                    .move_to(&t.id, State::Queued)
                    .ok_or("I couldn't record the task, so I haven't started it.")?;
                self.store
                    .journal("task_created", json!({"task": t.id, "template": template}));
                self.wake.notify_one();
                Ok((t, true))
            }
            Ok(None) => Err(format!(
                "There are already {OPEN} unfinished tasks. Cancel or finish one first."
            )),
            Err(_) => Err("I couldn't record the task, so I haven't started it.".into()),
        }
    }

    async fn run_task(self: Arc<Self>, id: &str, active: &Arc<Active>) {
        loop {
            let Some(mut t) = self.work.get(id) else {
                return;
            };
            if !matches!(t.state, State::Running | State::Verifying) || active.stop.is_cancelled() {
                return;
            }
            if t.pause_requested {
                self.work.update(id, |t| {
                    t.state = State::Paused;
                    t.pause_requested = false;
                    t.announced = false;
                });
                return;
            }
            if t.active_ms > TIME_BUDGET_MS || t.generations > GENERATION_BUDGET {
                self.finish_task(
                    id,
                    State::Failed,
                    "This used up its time or model allowance, so I stopped it.",
                );
                return;
            }
            let Some(i) = t
                .steps
                .iter()
                .position(|s| matches!(s.state, StepState::Pending | StepState::Running))
            else {
                let result = t
                    .outputs
                    .get("result")
                    .and_then(Value::as_str)
                    .unwrap_or("Done.")
                    .to_string();
                self.finish_task(id, State::Completed, &result);
                return;
            };
            let name = t.steps[i].name.clone();
            let turn_id = self.id("tr");
            let (session, conv) = (t.session.clone(), t.conversation());
            let mut turn = Turn {
                id: turn_id.clone(),
                request_id: format!("{}-{}", t.steps[i].id, turn_id),
                original: t.goal.clone(),
                normalized: t.goal.clone(),
                channel: "task".into(),
                status: Status::Running,
                proposal: None,
                relation: String::new(),
                refers_to: vec![],
                path: "workflow".into(),
                action: None,
                answer: String::new(),
                grounding: "none".into(),
                citations: vec![],
                notes: vec![],
                unpublished: false,
                lookup_off: false,
                revoked: false,
                at_ms: now_ms(),
                source_account: None,
                heard: None,
                clarification: None,
                settles: None,
                memories: vec![],
                outcome: None,
                abstention_reason: None,
                warning_codes: vec![],
                citation_violations: vec![],
                completeness: None,
                thread: None,
                diagnostic_trace: None,
                playback: None,
                step: None,
                asked_yes: false,
                from_rows: false,
                settled: false,
            };
            if self
                .store
                .update(&conv, &session, |c| c.turns.push(turn.clone()))
                .is_err()
            {
                self.finish_task(
                    id,
                    State::Failed,
                    "I couldn't record the step, so I didn't run it.",
                );
                return;
            }
            let Some(now) = self.work.update(id, |t| {
                t.steps[i].state = StepState::Running;
                t.steps[i].started_ms = now_ms();
            }) else {
                return;
            };
            t = now;
            self.store
                .journal("step_started", json!({"task": id, "step": name}));
            let began = Instant::now();
            let context = self.context(&conv, &session, Some(&turn.id)).await;
            let mut run = Run {
                k: &self,
                active,
                conv: conv.clone(),
                session: session.clone(),
                events: vec![],
                calls: 0,
                cut_off: false,
                progress: None,
                drafts: false,
                draft: None,
                background: true,
                chosen: None,
                in_plan: true,
                unavailable: false,
                steps: vec![],
                reading: Reading::default(),
                near: vec![],
                authz: Default::default(),
            };
            let next = workflows::step(&mut run, &mut turn, &context, &t, &name).await;
            let calls = run.calls;
            turn.status = if active.stop.is_cancelled() {
                Status::Cancelled
            } else {
                Status::Answered
            };
            let execution = turn.action.as_ref().map(|a| a.id.clone());
            let evidence = turn
                .action
                .as_ref()
                .map(|a| a.evidence.clone())
                .unwrap_or_default();
            let _ = self.store.amend(&conv, |c| {
                if let Some(x) = c.turns.iter_mut().find(|x| x.id == turn.id) {
                    *x = turn.clone();
                }
            });
            let spent = began.elapsed().as_millis() as u64;
            let cancelled = active.stop.is_cancelled();
            let after = self.work.update(id, |t| {
                t.generations += calls;
                t.active_ms += spent;
                for e in &evidence {
                    if !t
                        .evidence
                        .iter()
                        .any(|x| x.chunk_id == e.chunk_id && x.version_id == e.version_id)
                    {
                        t.evidence.push(e.clone());
                    }
                }
                let step = &mut t.steps[i];
                step.executions.extend(execution.clone());
                step.ended_ms = now_ms();
                if cancelled {
                    step.state = StepState::Failed;
                    return;
                }
                match &next {
                    Next::Done { note, output } => {
                        step.state = StepState::Done;
                        step.note = note.clone();
                        if let Some(o) = output {
                            t.outputs.insert(name.clone(), o.clone());
                        }
                    }
                    Next::Skip(why) => {
                        step.state = StepState::Skipped;
                        step.note = why.clone();
                    }
                    Next::Ask(c) => {
                        step.state = StepState::Pending;
                        step.note = turn.answer.clone();
                        t.clarification = Some((**c).clone());
                        t.state = State::WaitingClarification;
                        t.announced = false;
                    }
                    Next::Approve(action) => {
                        step.note = "Prepared; waiting for your approval under Activity in the desktop window.".into();
                        t.action = Some(action.clone());
                        t.state = State::WaitingApproval;
                        t.announced = false;
                    }
                    Next::Fail(why) => {
                        step.state = StepState::Failed;
                        step.note = why.clone();
                    }
                    Next::Unknown(why) => {
                        step.state = StepState::Failed;
                        step.note = why.clone();
                    }
                }
            });
            // Cancelled or otherwise moved while the step ran: nothing more is dispatched.
            let Some(after) = after else { return };
            self.store.journal(
                "step_finished",
                json!({"task": id, "step": name, "model_calls": calls, "ms": spent}),
            );
            if cancelled {
                // A proposal made by a step that was cancelled is withdrawn.
                if let Some(a) = &self.actions {
                    for r in a
                        .journal
                        .list(Some(&conv))
                        .into_iter()
                        .filter(|r| r.turn == turn_id)
                    {
                        a.cancel(&r.id);
                    }
                }
                return;
            }
            match next {
                Next::Fail(why) => {
                    self.finish_task(id, State::Failed, &why);
                    return;
                }
                Next::Unknown(why) => {
                    self.finish_task(id, State::OutcomeUnknown, &why);
                    return;
                }
                _ => {}
            }
            if after.state != State::Running && after.state != State::Verifying {
                return;
            }
        }
    }

    /// A task parked on an approval moves only when the action journal says the action has moved.
    async fn settle(self: &Arc<Self>, t: &Task) {
        let Some(actions) = &self.actions else {
            // Restarted with changes switched off: the approval it waits for can never come.
            self.work.update(&t.id, |t| {
                t.state = State::Interrupted;
                t.action = None;
                t.error = "Changes are switched off now, so the prepared change cannot be approved. Nothing was changed."
                    .into();
                t.announced = false;
                for s in t.steps.iter_mut().filter(|s| s.state == StepState::Running) {
                    s.state = StepState::Pending;
                }
            });
            return;
        };
        let Some(r) = t.action.as_ref().and_then(|a| actions.journal.get(a)) else {
            self.finish_task(
                &t.id,
                State::Failed,
                "The prepared change is gone, so nothing was changed.",
            );
            return;
        };
        let applied = r.state == ActionState::Succeeded
            || (r.state == ActionState::Reconciled && r.applied == Some(true));
        match r.state {
            ActionState::AwaitingApproval => {
                // An approval window that ran out is recorded as such by the journal the next time it is asked.
                if r.approval.as_ref().is_some_and(|a| a.expires_ms < now_ms()) {
                    actions
                        .journal
                        .update(&r.id, |r| r.state = ActionState::Expired);
                }
            }
            ActionState::Executing | ActionState::Verifying => {}
            _ if applied => self.start_task(&t.id, |t| {
                t.state = State::Verifying;
                for s in t.steps.iter_mut().filter(|s| s.state == StepState::Running) {
                    s.state = StepState::Done;
                    s.note = "Approved and carried out.".into();
                    s.ended_ms = now_ms();
                }
            }),
            ActionState::Rejected => {
                let summary = t
                    .outputs
                    .get("result")
                    .and_then(Value::as_str)
                    .unwrap_or_default()
                    .to_string();
                self.skip_rest(&t.id, "You turned the change down.");
                self.finish_task(&t.id, State::Completed, format!("{summary}\nYou turned the change down, so nothing was written, sent or changed.").trim());
            }
            ActionState::Cancelled => {
                self.finish_task(
                    &t.id,
                    State::Cancelled,
                    "The prepared change was withdrawn, so nothing was changed.",
                );
            }
            ActionState::Expired => {
                self.finish_task(
                    &t.id,
                    State::Failed,
                    "The approval window ran out, so nothing was changed.",
                );
            }
            ActionState::ReconciliationRequired => {
                self.reconcile_action(&r).await;
            }
            ActionState::Invalidated if r.events.last().is_some_and(|e| e.what == "restart") => {
                self.work.update(&t.id, |t| {
                    t.state = State::Interrupted;
                    t.action = None;
                    t.error = "The service restarted before you approved. Resume it to prepare the change again for a new approval.".into();
                    t.announced = false;
                    for s in t.steps.iter_mut().filter(|s| s.state == StepState::Running) {
                        s.state = StepState::Pending;
                    }
                });
            }
            ActionState::OutcomeUnknown | ActionState::Reconciled => {
                if r.state == ActionState::OutcomeUnknown {
                    self.finish_task(&t.id, State::OutcomeUnknown, &r.report());
                } else {
                    self.finish_task(&t.id, State::Failed, &r.report());
                }
            }
            _ => {
                self.finish_task(
                    &t.id,
                    State::Failed,
                    &format!("The change was not made. {}", r.report()),
                );
            }
        }
    }

    fn skip_rest(&self, id: &str, why: &str) {
        self.work.update(id, |t| {
            for s in t
                .steps
                .iter_mut()
                .filter(|s| matches!(s.state, StepState::Pending | StepState::Running))
            {
                s.state = StepState::Skipped;
                s.note = why.into();
            }
        });
    }

    pub(super) async fn reconcile_action(self: &Arc<Self>, r: &Record) {
        self.reconcile(&r.id).await;
    }

    /// Cancel, pause or resume one task. The reply says what actually happened.
    pub(super) async fn control(self: &Arc<Self>, id: &str, verb: Verb) -> Result<String, String> {
        let t = self.work.get(id).ok_or("I have no such task.")?;
        let name = format!("task {} ({})", t.number, t.title);
        if t.state.terminal() {
            return Err(format!("{} is already {}.", cap(&name), t.state.say()));
        }
        match verb {
            Verb::Pause => match t.state {
                State::Running => {
                    self.work.update(id, |t| t.pause_requested = true);
                    Ok(format!(
                        "{} will pause after the step it is on.",
                        cap(&name)
                    ))
                }
                State::Queued => {
                    self.work
                        .move_to(id, State::Paused)
                        .ok_or("I couldn't pause it.")?;
                    Ok(format!("I've paused {name}."))
                }
                other => Err(format!(
                    "{} is {}, so there is nothing to pause.",
                    cap(&name),
                    other.say()
                )),
            },
            Verb::Cancel => {
                // Waiting on a change: it may already be past the point of no return.
                let record = t
                    .action
                    .as_ref()
                    .and_then(|a| self.actions.as_ref()?.journal.get(a));
                if let (Some(r), Some(a)) = (record, &self.actions) {
                    let after = a.cancel(&r.id).unwrap_or(r);
                    if matches!(
                        after.state,
                        ActionState::Executing
                            | ActionState::Verifying
                            | ActionState::Succeeded
                            | ActionState::OutcomeUnknown
                    ) {
                        return Ok(format!(
                            "It was too late to stop the change in {name}. {}",
                            after.report()
                        ));
                    }
                }
                let active = lock(&self.running).get(id).cloned();
                // Recorded first: from here nothing more is dispatched for this task.
                self.finish_task(id, State::Cancelled, "You cancelled it.")
                    .ok_or_else(|| format!("{} can no longer be cancelled.", cap(&name)))?;
                if let Some(a) = active {
                    self.stop(&a);
                }
                let done: Vec<&str> = t
                    .steps
                    .iter()
                    .filter(|s| s.state == StepState::Done)
                    .map(|s| s.title.as_str())
                    .collect();
                Ok(format!(
                    "I've cancelled {name}.{}",
                    if done.is_empty() {
                        String::new()
                    } else {
                        format!(
                            " Already done, all read only: {}.",
                            done.join(", ").to_lowercase()
                        )
                    }
                ))
            }
            Verb::Resume => {
                if !matches!(t.state, State::Paused | State::Interrupted) {
                    return Err(format!(
                        "{} is {}, so there is nothing to resume.",
                        cap(&name),
                        t.state.say()
                    ));
                }
                let mut applied = false;
                if let Some(r) = t
                    .action
                    .as_ref()
                    .and_then(|a| self.actions.as_ref()?.journal.get(a))
                {
                    let r = if matches!(
                        r.state,
                        ActionState::ReconciliationRequired | ActionState::OutcomeUnknown
                    ) {
                        self.reconcile(&r.id).await.unwrap_or(r)
                    } else {
                        r
                    };
                    if r.state.unresolved() {
                        return Err(format!(
                            "I can't resume {name}: I don't know whether its change happened. {}",
                            r.report()
                        ));
                    }
                    applied = r.state == ActionState::Succeeded || r.applied == Some(true);
                }
                self.work
                    .update(id, |t| {
                        t.state = State::Queued;
                        t.error.clear();
                        t.pause_requested = false;
                        if !applied {
                            t.action = None;
                        }
                        for s in &mut t.steps {
                            if matches!(s.state, StepState::Running | StepState::Failed) {
                                s.state = if applied && s.name == "propose" {
                                    StepState::Done
                                } else {
                                    StepState::Pending
                                };
                            }
                        }
                    })
                    .ok_or("I couldn't resume it.")?;
                self.wake.notify_one();
                Ok(format!("I've resumed {name}."))
            }
        }
    }

    /// A clarification of a task has been answered; only the missing argument changes.
    pub(super) fn answer_task(&self, id: &str, choice: usize) -> Result<String, String> {
        let t = self.work.get(id).ok_or("I have no such task.")?;
        let c = t
            .clarification
            .as_ref()
            .filter(|_| t.state == State::WaitingClarification)
            .ok_or("That task is not waiting for an answer.")?;
        let chosen = c
            .candidates
            .get(choice)
            .ok_or("That is not one of the choices.")?
            .clone();
        if c.expires_ms < now_ms() {
            return Err("That question has expired.".into());
        }
        let missing = c.missing.clone();
        self.work
            .update(id, |t| {
                t.params
                    .insert(format!("chosen_{missing}"), chosen.id.clone());
                t.clarification = None;
                t.state = State::Queued;
            })
            .ok_or("I couldn't record the answer.")?;
        self.wake.notify_one();
        Ok(format!("Using {} for task {}.", chosen.label, t.number))
    }

    /// The task as it may be shown now: what came from a source that is gone is removed first.
    pub(super) async fn task_as_usable(&self, t: Task) -> Task {
        let mut gone = t.used_workspace
            && !self
                .workspace
                .as_ref()
                .is_some_and(|w| w.may_read(&t.session));
        for e in &t.evidence {
            if gone {
                break;
            }
            gone = self.still_valid(e).await == Some(false);
        }
        if !gone || (t.outputs.is_empty() && t.evidence.is_empty()) {
            return t;
        }
        if t.open() {
            self.finish_task(
                &t.id,
                State::Failed,
                "A source it was using is no longer available, so I stopped it.",
            );
            if let Some(a) = lock(&self.running).get(&t.id).cloned() {
                self.stop(&a);
            }
        }
        self.work.update(&t.id, Task::erase).unwrap_or(t)
    }

    pub(super) fn revoke_tasks(&self, versions: &[String]) {
        for t in self
            .work
            .all()
            .into_iter()
            .filter(|t| t.evidence.iter().any(|e| versions.contains(&e.version_id)))
        {
            self.work.update(&t.id, Task::erase);
        }
    }

    pub(super) fn task_view(&self, t: &Task) -> Value {
        let record = t
            .action
            .as_ref()
            .and_then(|a| self.actions.as_ref()?.journal.get(a));
        let mut sources: Vec<&str> = t.evidence.iter().map(|e| e.name.as_str()).collect();
        sources.dedup();
        json!({"id": t.id, "number": t.number, "title": t.title, "template": t.template, "goal": t.goal, "state": t.state, "status": t.state.say(),
               "steps": t.steps, "result": t.result, "error": t.error, "evidence": sources,
               "question": t.clarification.as_ref().map(|c| json!({"choices": c.candidates.iter().map(|x| x.label.clone()).collect::<Vec<_>>()})),
               "action": record.map(|r| json!({"id": r.id, "tool": r.tool, "target": r.target, "state": r.state, "report": r.report()})),
               "created_ms": t.created_ms, "updated_ms": t.updated_ms, "generations": t.generations, "active_ms": t.active_ms,
               "can": {"cancel": t.open(), "pause": matches!(t.state, State::Running | State::Queued), "resume": matches!(t.state, State::Paused | State::Interrupted)}})
    }

    pub(super) fn resources(&self) -> Value {
        json!({"generation_gate": self.gate.stats(), "tasks_running": lock(&self.running).len(), "tasks_open": self.work.all().iter().filter(|t| t.open()).count(),
               "limits": {"running": RUNNING, "open": OPEN, "reserve_mib": Self::reserve_mib()}, "memory_available_mib": gate::available_mib()})
    }

    /// Stop every turn and every task, and withdraw what has not reached its commit point.
    pub(super) async fn stop_everything(self: &Arc<Self>, session: &str) -> String {
        let mine: Vec<Task> = self
            .work
            .all()
            .into_iter()
            .filter(|t| t.open() && t.session == session)
            .collect();
        let mut said = vec![];
        for t in &mine {
            match self.control(&t.id, Verb::Cancel).await {
                Ok(s) | Err(s) => said.push(s),
            }
        }
        if said.is_empty() {
            "Stopped. No task was running.".into()
        } else {
            format!("Stopped. {}", said.join(" "))
        }
    }
}

pub(super) fn cap(s: &str) -> String {
    let mut c = s.chars();
    c.next()
        .map(|f| f.to_uppercase().collect::<String>() + c.as_str())
        .unwrap_or_default()
}

// ---- HTTP -------------------------------------------------------------------------------------------------------------

fn error(status: StatusCode, message: &str) -> Response {
    (
        status,
        Json(json!({"error": {"code": "work", "message": message}})),
    )
        .into_response()
}

/// A task is visible to the session that owns it and to nobody else.
async fn mine(k: &Arc<Kernel>, id: &str, session: &str) -> Option<Task> {
    k.work.get(id).filter(|t| t.session == session)
}

pub async fn list(
    Server(k): Server<Arc<Kernel>>,
    RawQuery(q): RawQuery,
    headers: axum::http::HeaderMap,
) -> Response {
    let session = match k.caller(q, &headers) {
        Ok(s) => s,
        Err(r) => return r,
    };
    let mut out = vec![];
    for t in k.work.all().into_iter().filter(|t| t.session == session) {
        let t = k.task_as_usable(t).await;
        out.push(k.task_view(&t));
    }
    out.reverse();
    Json(json!({"tasks": out, "resources": k.resources()})).into_response()
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct NewTask {
    pub template: String,
    #[serde(default)]
    pub params: BTreeMap<String, String>,
    pub goal: String,
    pub request_id: Option<String>,
    pub session_id: Option<String>,
    pub session_key: Option<String>,
}

pub async fn create(Server(k): Server<Arc<Kernel>>, Json(req): Json<NewTask>) -> Response {
    let session = req.session_id.unwrap_or_else(|| "local".into());
    let key = req.request_id.unwrap_or_default();
    if !store::valid_id(&session)
        || !(key.is_empty() || store::valid_id(&key))
        || req.goal.chars().count() > 2000
        || req.params.values().any(|v| v.chars().count() > 500)
        || req.params.keys().any(|k| k.starts_with("chosen_"))
    {
        return error(StatusCode::BAD_REQUEST, "not a task request");
    }
    if !k.sessions.admits(&session, req.session_key.as_deref()) {
        return error(StatusCode::FORBIDDEN, "that session needs its own key");
    }
    let origin = k.store.current(&session).unwrap_or_default();
    match k.new_task(
        &session,
        &origin,
        &req.template,
        req.params,
        &req.goal,
        &key,
    ) {
        Ok((t, fresh)) => {
            Json(json!({"task": k.task_view(&t), "duplicate": !fresh})).into_response()
        }
        Err(why) => error(StatusCode::CONFLICT, &why),
    }
}

pub async fn one(
    Server(k): Server<Arc<Kernel>>,
    Path(id): Path<String>,
    RawQuery(q): RawQuery,
    headers: axum::http::HeaderMap,
) -> Response {
    let session = match k.caller(q, &headers) {
        Ok(s) => s,
        Err(r) => return r,
    };
    let Some(t) = mine(&k, &id, &session).await else {
        return error(StatusCode::NOT_FOUND, "no such task");
    };
    let t = k.task_as_usable(t).await;
    Json(k.task_view(&t)).into_response()
}

pub async fn act(
    Server(k): Server<Arc<Kernel>>,
    Path((id, verb)): Path<(String, String)>,
    RawQuery(q): RawQuery,
    headers: axum::http::HeaderMap,
) -> Response {
    let session = match k.caller(q, &headers) {
        Ok(s) => s,
        Err(r) => return r,
    };
    if mine(&k, &id, &session).await.is_none() {
        return error(StatusCode::NOT_FOUND, "no such task");
    }
    let said = match verb.as_str() {
        "cancel" => k.control(&id, Verb::Cancel).await,
        "pause" => k.control(&id, Verb::Pause).await,
        "resume" => k.control(&id, Verb::Resume).await,
        choice => match choice.strip_prefix("answer-").and_then(|n| n.parse().ok()) {
            Some(n) => k.answer_task(&id, n),
            None => return error(StatusCode::NOT_FOUND, "no such operation"),
        },
    };
    match said {
        Ok(said) => Json(json!({"said": said})).into_response(),
        Err(why) => error(StatusCode::CONFLICT, &why),
    }
}
