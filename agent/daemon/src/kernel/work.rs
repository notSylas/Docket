//! Long-running tasks: the record, the only legal changes of state, and one atomically replaced file per task. A task is
//! separate from the turn that asked for it. Nothing a model writes changes its state.
//!
//! One file per task is enough here: every change is to one record, under one lock, written to a new file, synced and
//! renamed. No change spans two records.

use super::clarify::Clarification;
use super::store::{now_ms, Evidence};
use super::vault::Vault;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::os::unix::fs::PermissionsExt;
use std::path::PathBuf;
use std::sync::{Mutex, PoisonError};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum State {
    Created,
    Queued,
    Running,
    WaitingClarification,
    WaitingApproval,
    Paused,
    Verifying,
    Completed,
    Failed,
    Cancelled,
    Interrupted,
    OutcomeUnknown,
}

impl State {
    pub fn terminal(self) -> bool {
        matches!(self, State::Completed | State::Failed | State::Cancelled)
    }

    pub fn say(self) -> &'static str {
        match self {
            State::Created | State::Queued => "queued",
            State::Running => "running",
            State::WaitingClarification => "waiting for your answer",
            State::WaitingApproval => "waiting for your approval",
            State::Paused => "paused",
            State::Verifying => "checking the result",
            State::Completed => "finished",
            State::Failed => "failed",
            State::Cancelled => "cancelled",
            State::Interrupted => "interrupted",
            State::OutcomeUnknown => "finished with an unknown outcome",
        }
    }

    /// The whole lifecycle. A change not listed here does not happen.
    pub fn may_become(self, next: State) -> bool {
        use State::*;
        match self {
            Created => matches!(next, Queued | Cancelled | Failed),
            Queued => matches!(next, Running | Paused | Cancelled | Failed | Interrupted),
            Running => matches!(
                next,
                WaitingClarification
                    | WaitingApproval
                    | Paused
                    | Verifying
                    | Completed
                    | Failed
                    | Cancelled
                    | Interrupted
                    | OutcomeUnknown
            ),
            WaitingClarification => matches!(next, Queued | Cancelled | Failed),
            WaitingApproval => matches!(
                next,
                Verifying | Completed | Failed | Cancelled | Interrupted | OutcomeUnknown
            ),
            Paused => matches!(next, Queued | Cancelled),
            Verifying => matches!(next, Completed | Failed | OutcomeUnknown | Interrupted),
            Interrupted => matches!(next, Queued | Cancelled),
            OutcomeUnknown => matches!(next, Completed | Failed),
            Completed | Failed | Cancelled => false,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum StepState {
    Pending,
    Running,
    Done,
    Skipped,
    Failed,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Step {
    pub id: String,
    pub name: String,
    pub title: String,
    pub state: StepState,
    /// What actually happened, in one line written by code.
    #[serde(default)]
    pub note: String,
    #[serde(default)]
    pub started_ms: u64,
    #[serde(default)]
    pub ended_ms: u64,
    /// Tool executions, by their id in the task's own record.
    #[serde(default)]
    pub executions: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Task {
    pub id: String,
    /// What the user calls it: "task 2".
    pub number: u64,
    pub session: String,
    /// The conversation that asked. It does not own the task.
    pub origin: String,
    #[serde(default)]
    pub request_key: String,
    pub template: String,
    pub title: String,
    /// The user's own words.
    pub goal: String,
    pub params: BTreeMap<String, String>,
    pub state: State,
    pub steps: Vec<Step>,
    /// Verified intermediate results, by step name.
    #[serde(default)]
    pub outputs: BTreeMap<String, serde_json::Value>,
    #[serde(default)]
    pub evidence: Vec<Evidence>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub clarification: Option<Clarification>,
    /// The one change waiting for, or carried out after, approval.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub action: Option<String>,
    #[serde(default)]
    pub result: String,
    #[serde(default)]
    pub error: String,
    pub created_ms: u64,
    pub updated_ms: u64,
    #[serde(default)]
    pub generations: u32,
    #[serde(default)]
    pub active_ms: u64,
    /// Held back at the next step boundary.
    #[serde(default)]
    pub pause_requested: bool,
    /// The conversation has been told that it stopped or needs something.
    #[serde(default)]
    pub announced: bool,
    #[serde(default)]
    pub used_workspace: bool,
}

impl Task {
    /// The private record its steps run in. Never a conversation the user talks in.
    pub fn conversation(&self) -> String {
        format!("task-{}", self.id)
    }

    pub fn open(&self) -> bool {
        !self.state.terminal()
    }

    /// Drop everything taken from a source that has gone.
    pub fn erase(&mut self) {
        self.outputs.clear();
        self.evidence.clear();
        self.clarification = None;
        self.result =
            "Its results were removed because a source they came from is no longer available."
                .into();
        for s in &mut self.steps {
            s.note.clear();
        }
    }
}

pub const FINISHED_KEPT: usize = 100;

pub struct Tasks {
    vault: Vault,
    dir: PathBuf,
    lock: Mutex<()>,
}

impl Tasks {
    pub fn open(dir: PathBuf, vault: Vault) -> std::io::Result<Self> {
        std::fs::create_dir_all(&dir)?;
        std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700))?;
        Ok(Self {
            dir,
            vault,
            lock: Mutex::new(()),
        })
    }

    fn path(&self, id: &str) -> PathBuf {
        self.dir.join(format!("{id}.task.json"))
    }

    fn read(&self, id: &str) -> Option<Task> {
        serde_json::from_slice(&self.vault.read(&self.path(id)).ok()?).ok()
    }

    fn write(&self, t: &Task) -> std::io::Result<()> {
        self.vault.write(
            &self.path(&t.id),
            &serde_json::to_vec(t).map_err(std::io::Error::other)?,
        )
    }

    /// Oldest first. A damaged file is left where it is and not listed.
    pub fn all(&self) -> Vec<Task> {
        let _g = self.lock.lock().unwrap_or_else(PoisonError::into_inner);
        self.list_locked()
    }

    fn list_locked(&self) -> Vec<Task> {
        let Ok(dir) = std::fs::read_dir(&self.dir) else {
            return vec![];
        };
        let mut out: Vec<Task> = dir
            .flatten()
            .map(|e| e.path())
            .filter(|p| p.to_string_lossy().ends_with(".task.json"))
            .filter_map(|p| serde_json::from_slice(&self.vault.read(&p).ok()?).ok())
            .collect();
        out.sort_by_key(|t| t.number);
        out
    }

    pub fn get(&self, id: &str) -> Option<Task> {
        let _g = self.lock.lock().unwrap_or_else(PoisonError::into_inner);
        self.read(id)
    }

    /// Add a task unless the same request already made one, numbering it under the lock. The bool is false for a repeat.
    pub fn add(&self, mut t: Task, open_limit: usize) -> std::io::Result<Option<(Task, bool)>> {
        let _g = self.lock.lock().unwrap_or_else(PoisonError::into_inner);
        let all = self.list_locked();
        if !t.request_key.is_empty() {
            if let Some(same) = all
                .iter()
                .find(|x| x.request_key == t.request_key && x.session == t.session)
            {
                return Ok(Some((same.clone(), false)));
            }
        }
        if all.iter().filter(|x| x.open()).count() >= open_limit {
            return Ok(None);
        }
        t.number = all.iter().map(|x| x.number).max().unwrap_or(0) + 1;
        self.write(&t)?;
        let finished: Vec<&Task> = all.iter().filter(|x| x.state.terminal()).collect();
        for old in finished
            .iter()
            .take(finished.len().saturating_sub(FINISHED_KEPT))
        {
            let _ = std::fs::remove_file(self.path(&old.id));
        }
        Ok(Some((t, true)))
    }

    /// Change one task. A state change that the lifecycle does not allow is refused and nothing is written.
    pub fn update(&self, id: &str, f: impl FnOnce(&mut Task)) -> Option<Task> {
        let _g = self.lock.lock().unwrap_or_else(PoisonError::into_inner);
        let mut t = self.read(id)?;
        let before = t.state;
        f(&mut t);
        if t.state != before && !before.may_become(t.state) {
            tracing::warn!(target: "docketd::kernel", task = %id, "refused state change {before:?} -> {:?}", t.state);
            return None;
        }
        t.updated_ms = now_ms();
        self.write(&t).ok()?;
        Some(t)
    }

    pub fn move_to(&self, id: &str, next: State) -> Option<Task> {
        self.update(id, |t| t.state = next)
            .filter(|t| t.state == next)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn task(key: &str) -> Task {
        Task {
            id: format!("t{key}"),
            number: 0,
            session: "local".into(),
            origin: "c1".into(),
            request_key: key.into(),
            template: "x".into(),
            title: "x".into(),
            goal: "g".into(),
            params: BTreeMap::new(),
            state: State::Created,
            steps: vec![],
            outputs: BTreeMap::new(),
            evidence: vec![],
            clarification: None,
            action: None,
            result: String::new(),
            error: String::new(),
            created_ms: 0,
            updated_ms: 0,
            generations: 0,
            active_ms: 0,
            pause_requested: false,
            announced: false,
            used_workspace: false,
        }
    }

    #[test]
    fn a_finished_task_never_moves_again_and_a_repeated_request_adds_nothing() {
        let dir = tempfile::tempdir().unwrap();
        let s = Tasks::open(dir.path().into(), Default::default()).unwrap();
        let (a, fresh) = s.add(task("1"), 2).unwrap().unwrap();
        assert!(fresh && a.number == 1);
        assert!(!s.add(task("1"), 2).unwrap().unwrap().1);
        assert!(
            s.move_to(&a.id, State::Running).is_none(),
            "created tasks are queued first"
        );
        for next in [State::Queued, State::Running, State::Cancelled] {
            assert!(s.move_to(&a.id, next).is_some());
        }
        for next in [
            State::Queued,
            State::Running,
            State::Completed,
            State::Interrupted,
        ] {
            assert!(s.move_to(&a.id, next).is_none(), "{next:?}");
        }
        assert_eq!(s.get(&a.id).unwrap().state, State::Cancelled);
        s.add(task("2"), 2).unwrap().unwrap();
        s.add(task("3"), 2).unwrap().unwrap();
        assert!(
            s.add(task("4"), 2).unwrap().is_none(),
            "two are open already"
        );
    }
}
