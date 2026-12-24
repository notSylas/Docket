//! Talking about tasks. Status, cancel, pause, resume, showing a result and answering a task's question are read by code,
//! so that they never wait for the model and never guess which task is meant. Starting one is the resolver's goal.

use super::clarify::{self, Reply};
use super::cognition::Reading;
use super::supervisor::{cap, Verb};
use super::work::{State, StepState, Task};
use super::{Run, Status, Turn};
use std::collections::BTreeMap;

#[derive(Debug, Clone, Copy, PartialEq)]
enum Ask {
    List,
    Approval,
    Progress,
    Show,
    Cancel,
    Pause,
    Resume,
    StopAll,
}

const KINDS: [&str; 9] = [
    "task",
    "tasks",
    "analysis",
    "comparison",
    "workflow",
    "discrepancy",
    "check",
    "job",
    "jobs",
];
const CALL_OFF: [&str; 7] = [
    "call off",
    "give up on",
    "forget about",
    "don't bother with",
    "do not bother with",
    "shut down",
    "get rid of",
];
const CANCEL: [&str; 9] = [
    "cancel", "stop", "abort", "drop", "kill", "halt", "scrap", "abandon", "end",
];

fn words_of(t: &str) -> Vec<&str> {
    t.split(|c: char| !c.is_alphanumeric())
        .filter(|w| !w.is_empty())
        .collect()
}

fn spoken_number(w: &str) -> Option<u64> {
    [
        "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    ]
    .iter()
    .position(|n| *n == w)
    .map(|i| i as u64 + 1)
    .or_else(|| w.parse().ok())
}

/// The task number the words name: "task 4", "task number four".
pub(super) fn task_number(said: &str) -> Option<u64> {
    let t = said.to_lowercase();
    let w = words_of(&t);
    let at = w.iter().position(|x| *x == "task")?;
    let next = w.get(at + 1).copied()?;
    spoken_number(if next == "number" {
        w.get(at + 2).copied()?
    } else {
        next
    })
}

/// "Number two", said without the word task.
fn bare_number(said: &str) -> Option<u64> {
    let t = said.to_lowercase();
    let w = words_of(&t);
    let at = w.iter().position(|x| *x == "number")?;
    spoken_number(w.get(at + 1).copied()?)
}

fn lowered(said: &str) -> String {
    said.to_lowercase()
        .replace('\u{2019}', "'")
        .trim()
        .trim_end_matches(['?', '.', '!'])
        .trim()
        .trim_start_matches("please ")
        .to_string()
}

/// The words speak of a task or a kind of task.
fn about_task(t: &str) -> bool {
    let w = words_of(t);
    task_number(t).is_some()
        || KINDS.iter().any(|k| w.contains(k))
        || [
            "follow up",
            "follow-up",
            "workspace report",
            "project update",
            "write-up",
            "write up",
        ]
        .iter()
        .any(|k| t.contains(k))
}

/// Which command about tasks the words are, if any. `named` is true when they name a task or a kind of task.
fn command(said: &str) -> Option<(Ask, bool)> {
    let t = lowered(said);
    let w = words_of(&t);
    let has = |x: &str| w.contains(&x);
    let kind = about_task(&t);
    let numbered = task_number(&t).is_some();
    if [
        "stop everything",
        "stop all work",
        "stop all tasks",
        "cancel everything",
        "cancel all tasks",
        "cancel all work",
        "stop all active work",
        "cancel all active tasks",
        "call everything off",
    ]
    .contains(&t.as_str())
    {
        return Some((Ask::StopAll, true));
    }
    if w.len() > 14 {
        return None;
    }
    if t.contains("what are you working on")
        || t.contains("what tasks")
        || t.contains("still running")
        || t.contains("still going on") && has("tasks")
        || matches!(
            t.as_str(),
            "list tasks" | "show my tasks" | "show the tasks" | "my tasks" | "task status"
        )
    {
        return Some((Ask::List, true));
    }
    if t.contains("waiting for me")
        || t.contains("waiting on me")
        || t.contains("need anything from me")
        || t.contains("needs anything from me")
        || (has("task") || has("tasks"))
            && (t.contains("needs my approval")
                || t.contains("need my approval")
                || t.contains("waiting for"))
    {
        return Some((Ask::Approval, true));
    }
    let first = w.first().copied().unwrap_or("");
    let lead = |v: &str| first == v || (matches!(first, "can" | "could") && w.get(2) == Some(&v));
    // A question ("did you stop task 2?") asks about a task; it does not command it.
    let asks = [
        "did ", "has ", "have ", "is ", "was ", "why ", "what ", "when ", "how ", "are ",
    ]
    .iter()
    .any(|q| t.starts_with(q));
    // A task number with a calling-off word anywhere, or a calling-off verb first with a task or kind of task.
    let off = CALL_OFF.iter().any(|p| t.contains(p)) || has("call") && has("off");
    if !asks
        && (numbered && (off || CANCEL.iter().any(|v| has(v)) || has("cancelled"))
            || kind && (off || CANCEL.iter().any(|v| lead(v)))
            || has("report") && (lead("cancel") || lead("abort") || off))
    {
        return Some((Ask::Cancel, true));
    }
    for (verb, ask) in [
        ("pause", Ask::Pause),
        ("hold", Ask::Pause),
        ("resume", Ask::Resume),
        ("continue", Ask::Resume),
    ] {
        // "continue" and "hold on" alone are about what is being said, not about a task.
        if lead(verb) && (kind || has("report")) {
            return Some((ask, true));
        }
    }
    if t.contains("how far")
        || t.starts_with("status of")
        || t.starts_with("progress")
        || (t.starts_with("how is") && (t.ends_with("going") || t.ends_with("coming along")))
    {
        return Some((Ask::Progress, kind));
    }
    let asks_after = [
        "where are things with",
        "where are we with",
        "where is",
        "what happened to",
        "what happened with",
        "any update on",
        "any news on",
        "is the",
        "is my",
        "is that",
        "has the",
        "did the",
        "did you finish",
        "have you finished",
    ]
    .iter()
    .any(|p| t.starts_with(p));
    if asks_after
        && (kind
            || has("report")
                && ["ready", "done", "finished", "complete"]
                    .iter()
                    .any(|k| has(k)))
    {
        return Some((Ask::Progress, true));
    }
    if kind
        && (t.starts_with("return to")
            || t.starts_with("go back to")
            || t.starts_with("back to")
            || t.starts_with("show ")
            || (t.starts_with("what did") && t.ends_with("find"))
            || t.starts_with("result of")
            || t.starts_with("what is the result"))
    {
        return Some((Ask::Show, true));
    }
    None
}

/// The tasks the words can mean. A number settles it; otherwise the kind of task and the words of its title do.
fn meant<'a>(said: &str, tasks: &'a [Task]) -> Vec<&'a Task> {
    let t = said.to_lowercase();
    let w: Vec<&str> = t
        .split(|c: char| !c.is_alphanumeric())
        .filter(|w| !w.is_empty())
        .collect();
    if let Some(n) = task_number(&t) {
        return tasks.iter().filter(|x| x.number == n).collect();
    }
    let template = |x: &Task| match x.template.as_str() {
        "discrepancy_check" => ["analysis", "comparison", "discrepancy", "check"]
            .iter()
            .any(|k| w.contains(k)),
        "email_followup" => ["email", "follow", "reply", "mail"]
            .iter()
            .any(|k| w.contains(k)),
        "workspace_report" => w.contains(&"report") || w.contains(&"summary"),
        "screen_check" => ["comparison", "compare", "visual", "screen"]
            .iter()
            .any(|k| w.contains(k)),
        _ => w.contains(&"update"),
    };
    let score = |x: &Task| {
        let item = x
            .params
            .get("item")
            .map(|i| i.to_lowercase())
            .unwrap_or_default();
        let named = item
            .split(|c: char| !c.is_alphanumeric())
            .filter(|i| i.len() > 2 && w.contains(i))
            .count();
        usize::from(template(x)) + 2 * named
    };
    let best = tasks.iter().map(score).max().unwrap_or(0);
    tasks.iter().filter(|x| score(x) == best).collect()
}

/// The words name this task's own subject ("the Marigold one").
fn names_subject(said: &str, task: &Task) -> bool {
    let t = said.to_lowercase();
    let w = words_of(&t);
    task.params.get("item").is_some_and(|item| {
        words_of(&item.to_lowercase())
            .iter()
            .any(|i| i.len() > 2 && !matches!(*i, "project" | "the") && w.contains(i))
    })
}

fn progress(t: &Task) -> String {
    let done: Vec<&str> = t
        .steps
        .iter()
        .filter(|s| s.state == StepState::Done)
        .map(|s| s.title.as_str())
        .collect();
    let now = t
        .steps
        .iter()
        .find(|s| s.state == StepState::Running)
        .or_else(|| t.steps.iter().find(|s| s.state == StepState::Pending));
    let left = t
        .steps
        .iter()
        .filter(|s| matches!(s.state, StepState::Pending | StepState::Running))
        .count();
    let mut out = format!("Task {}, {}: {}.", t.number, t.title, t.state.say());
    if !done.is_empty() {
        out.push_str(&format!(" Done: {}.", done.join(", ").to_lowercase()));
    }
    if let Some(s) = now.filter(|_| t.open()) {
        out.push_str(&format!(
            " Next: {} ({} step{} left).",
            s.title.to_lowercase(),
            left,
            if left == 1 { "" } else { "s" }
        ));
    }
    if !t.error.is_empty() {
        out.push_str(&format!(" {}", t.error));
    }
    if t.state == State::WaitingClarification {
        if let Some(s) = now {
            out.push_str(&format!(" {}", s.note));
        }
    }
    out
}

impl Run<'_> {
    fn my_tasks(&self) -> Vec<Task> {
        self.k
            .work
            .all()
            .into_iter()
            .filter(|t| t.session == self.session)
            .collect()
    }

    fn say_tasks(&mut self, turn: &mut Turn, text: &str) {
        // A list is shown, but read aloud only as its heading; a spoken reply says the items as sentences.
        let spoken = (turn.channel == "voice").then(|| text.replace("\n- ", " "));
        let text = spoken.as_deref().unwrap_or(text);
        turn.grounding = "tasks".into();
        turn.path = "tasks".into();
        self.end(turn, Status::Answered, text);
    }

    /// An answer to the one task question that is open, when the words pick one of its candidates.
    fn answer_task_question(&mut self, turn: &mut Turn) -> bool {
        let waiting: Vec<Task> = self
            .my_tasks()
            .into_iter()
            .filter(|t| t.state == State::WaitingClarification && t.clarification.is_some())
            .collect();
        let hits: Vec<(&Task, Reply)> = waiting
            .iter()
            .filter_map(|t| {
                let r = clarify::read(t.clarification.as_ref()?, &turn.original);
                (r != Reply::NotAnAnswer).then_some((t, r))
            })
            .collect();
        match hits.as_slice() {
            [] => false,
            [(t, Reply::Chosen(i))] => {
                let said = self.k.answer_task(&t.id, *i).unwrap_or_else(|why| why);
                self.say_tasks(turn, &said);
                true
            }
            [(t, _)] => {
                self.k
                    .finish_task(&t.id, State::Cancelled, "You declined every choice.");
                let n = t.number;
                self.say_tasks(
                    turn,
                    &format!("All right, I've dropped task {n}. Nothing was changed."),
                );
                true
            }
            many => {
                let list = many
                    .iter()
                    .map(|(t, _)| format!("task {} ({})", t.number, t.title))
                    .collect::<Vec<_>>()
                    .join(" or ");
                self.say_tasks(
                    turn,
                    &format!("That could answer {list}. Say which task and which choice."),
                );
                true
            }
        }
    }

    /// One line on what is still unfinished here, from the task records.
    pub(super) fn unfinished(&self) -> String {
        let open: Vec<String> = self
            .my_tasks()
            .iter()
            .filter(|t| t.open())
            .map(|t| format!("task {} ({}): {}", t.number, t.title, t.state.say()))
            .collect();
        if open.is_empty() {
            "I have no unfinished task.".to_string()
        } else {
            format!("Still unfinished: {}.", open.join("; "))
        }
    }

    /// What the resolver read as a question about, or a withdrawal of, pending work may be about a task. The task and its
    /// state come from the supervisor and the words said; nothing comes from the model's reading but the kind of request.
    /// Returns false when tasks have nothing to do with it.
    pub(super) async fn task_instead(&mut self, turn: &mut Turn, goal: &str) -> bool {
        let cancel = goal == "cancel_pending";
        let all = self.my_tasks();
        if all.is_empty() {
            return false;
        }
        let said = lowered(&turn.original);
        let open: Vec<&Task> = all.iter().filter(|t| t.open()).collect();
        // A change waiting in this conversation that no task prepared has its own path.
        let from_tasks: Vec<&str> = all.iter().filter_map(|t| t.action.as_deref()).collect();
        let waiting = self.actions_here().into_iter().any(|r| {
            r.state == super::actions::State::AwaitingApproval
                && !from_tasks.contains(&r.id.as_str())
        });
        // "Number two" after a list of tasks is task two, unless something else is waiting that it could mean.
        let number = task_number(&said).or_else(|| if waiting { None } else { bare_number(&said) });
        let named =
            number.is_some() || about_task(&said) || all.iter().any(|t| names_subject(&said, t));
        if cancel {
            if !named {
                return false;
            }
            let hits: Vec<Task> = match number {
                Some(n) => all.iter().filter(|t| t.number == n).cloned().collect(),
                None => meant(
                    &said,
                    &open.iter().map(|t| (*t).clone()).collect::<Vec<_>>(),
                )
                .into_iter()
                .cloned()
                .collect(),
            };
            let text = match hits.as_slice() {
                [] => number.map_or(
                    "I have no unfinished task that fits, so nothing was cancelled.".to_string(),
                    |n| format!("There is no task {n}."),
                ),
                [t] if !t.open() => format!(
                    "Task {}, {}, is already {}, so there is nothing to cancel.",
                    t.number,
                    t.title,
                    t.state.say()
                ),
                [t] => {
                    let Some(kernel) = self.arc() else {
                        return false;
                    };
                    kernel
                        .control(&t.id, Verb::Cancel)
                        .await
                        .unwrap_or_else(|why| why)
                }
                many => {
                    let list = many
                        .iter()
                        .map(|t| format!("task {} ({})", t.number, t.title))
                        .collect::<Vec<_>>()
                        .join(" or ");
                    turn.grounding = "tasks".into();
                    self.end(
                        turn,
                        Status::NeedsClarification,
                        &format!("Which one: {list}? Say it with the task number."),
                    );
                    return true;
                }
            };
            self.say_tasks(turn, &text);
            return true;
        }
        // Otherwise "did it happen" is about the change that is waiting, unless a task was named.
        if !named && (waiting || goal == "change_status") {
            return false;
        }
        let asked: Vec<&Task> = match number {
            Some(n) => all.iter().filter(|t| t.number == n).collect(),
            None if all.iter().any(|t| names_subject(&said, t)) => {
                all.iter().filter(|t| names_subject(&said, t)).collect()
            }
            None => open.clone(),
        };
        let mut lines: Vec<String> = asked.iter().map(|t| progress(t)).collect();
        if lines.is_empty() {
            let last = all.iter().max_by_key(|t| t.updated_ms);
            lines.extend(last.map(progress));
        }
        if waiting {
            lines.push(
                "A change you asked for here is also waiting for your approval in the desktop."
                    .into(),
            );
        }
        self.say_tasks(turn, &lines.join("\n"));
        true
    }

    /// True when the request was about tasks and has been answered.
    pub(super) async fn task_command(&mut self, turn: &mut Turn) -> bool {
        let Some((ask, named)) = command(&turn.original) else {
            return self.answer_task_question(turn);
        };
        let all = self.my_tasks();
        if ask == Ask::StopAll {
            let others: Vec<std::sync::Arc<super::Active>> = super::lock(&self.k.active)
                .values()
                .flatten()
                .filter(|a| a.turn != turn.id)
                .cloned()
                .collect();
            others.iter().for_each(|a| self.k.stop(a));
            let kernel = self.arc();
            let Some(kernel) = kernel else { return false };
            let said = kernel.stop_everything(&self.session).await;
            self.say_tasks(turn, &said);
            return true;
        }
        if all.is_empty() {
            if matches!(ask, Ask::List) || (named && matches!(ask, Ask::Progress)) {
                self.say_tasks(turn, "I'm not working on any task.");
                return true;
            }
            return false;
        }
        if ask == Ask::List || ask == Ask::Approval {
            let shown: Vec<String> = all
                .iter()
                .filter(|t| {
                    if ask == Ask::Approval {
                        t.state == State::WaitingApproval
                    } else {
                        t.open()
                    }
                })
                .map(|t| format!("- Task {}, {}: {}.", t.number, t.title, t.state.say()))
                .collect();
            let text = match (ask, shown.is_empty()) {
                (Ask::Approval, true) => "No task is waiting for your approval.".to_string(),
                (Ask::Approval, false) => format!(
                    "Waiting for your approval in the desktop:\n{}",
                    shown.join("\n")
                ),
                (_, true) => {
                    let last = all.iter().max_by_key(|t| t.updated_ms);
                    format!(
                        "Nothing is in progress.{}",
                        last.map_or(String::new(), |t| format!(
                            " The last was task {}, {}: {}.",
                            t.number,
                            t.title,
                            t.state.say()
                        ))
                    )
                }
                _ => format!(
                    "I have {} unfinished task{}:\n{}",
                    shown.len(),
                    if shown.len() == 1 { "" } else { "s" },
                    shown.join("\n")
                ),
            };
            self.say_tasks(turn, &text);
            return true;
        }
        // A number means that task and no other, whatever state it is in.
        if let Some(n) = task_number(&turn.original).filter(|_| named) {
            match all.iter().find(|t| t.number == n) {
                None => {
                    self.say_tasks(turn, &format!("There is no task {n}."));
                    return true;
                }
                Some(t) if !t.open() && matches!(ask, Ask::Cancel | Ask::Pause | Ask::Resume) => {
                    let text = format!(
                        "Task {n}, {}, is already {}, so there is nothing to do.",
                        t.title,
                        t.state.say()
                    );
                    self.say_tasks(turn, &text);
                    return true;
                }
                Some(t) if ask == Ask::Progress => {
                    let text = progress(t);
                    self.say_tasks(turn, &text);
                    return true;
                }
                _ => {}
            }
        }
        // Commands look among unfinished tasks first; a finished one can still be asked about.
        let open: Vec<Task> = all.iter().filter(|t| t.open()).cloned().collect();
        let pool = match ask {
            Ask::Show => all.clone(),
            // "What happened to that comparison" may mean one that has ended.
            Ask::Progress if open.is_empty() || named => all.clone(),
            _ => open.clone(),
        };
        let mut chosen: Vec<Task> = if named {
            meant(&turn.original, &pool).into_iter().cloned().collect()
        } else {
            pool.clone()
        };
        if ask == Ask::Show && chosen.len() > 1 {
            // "The earlier analysis": the most recent of its kind, unless two different subjects fit.
            let mut subjects: Vec<String> = chosen.iter().map(|t| t.title.clone()).collect();
            subjects.dedup();
            if subjects.len() == 1 {
                chosen = chosen.pop().into_iter().collect();
            }
        }
        if chosen.is_empty() {
            self.say_tasks(
                turn,
                "I have no unfinished task that fits. Ask what I'm working on to see them.",
            );
            return true;
        }
        if chosen.len() > 1 && ask == Ask::Progress && !named {
            let text = chosen.iter().map(progress).collect::<Vec<_>>().join("\n");
            self.say_tasks(turn, &text);
            return true;
        }
        if chosen.len() > 1 {
            let list = chosen
                .iter()
                .map(|t| format!("task {} ({})", t.number, t.title))
                .collect::<Vec<_>>()
                .join(" or ");
            turn.grounding = "tasks".into();
            self.end(
                turn,
                Status::NeedsClarification,
                &format!("Which one: {list}? Say it with the task number."),
            );
            return true;
        }
        let t = chosen.remove(0);
        let text = match ask {
            Ask::Progress => progress(&t),
            Ask::Show => {
                let Some(kernel) = self.arc() else {
                    return false;
                };
                let t = kernel.task_as_usable(t).await;
                if !t.result.is_empty() {
                    // Quoted on request only; marked so that it goes when its sources do.
                    turn.source_account = t
                        .used_workspace
                        .then(|| {
                            self.k
                                .workspace
                                .as_ref()
                                .map(|w| format!("workspace:{}", w.id))
                        })
                        .flatten();
                    format!(
                        "Task {}, {} ({}):\n{}",
                        t.number,
                        t.title,
                        t.state.say(),
                        t.result
                    )
                } else {
                    progress(&t)
                }
            }
            Ask::Cancel | Ask::Pause | Ask::Resume => {
                let Some(kernel) = self.arc() else {
                    return false;
                };
                let verb = match ask {
                    Ask::Cancel => Verb::Cancel,
                    Ask::Pause => Verb::Pause,
                    _ => Verb::Resume,
                };
                kernel.control(&t.id, verb).await.unwrap_or_else(|why| why)
            }
            Ask::List | Ask::Approval | Ask::StopAll => return false,
        };
        self.say_tasks(turn, &text);
        true
    }

    /// The resolver read a request for a longer job. Only the template and its parameters come from the model.
    pub(super) fn start_task(&mut self, turn: &mut Turn, r: &Reading) {
        let template = match r.goal.as_str() {
            "task_check" => "discrepancy_check",
            "task_followup" => "email_followup",
            "task_report" => "workspace_report",
            _ => "project_update",
        };
        let said = turn.original.to_lowercase();
        let mut params = BTreeMap::new();
        let item = super::cognition::named(&r.item).map(String::from);
        if let Some(item) = item {
            params.insert("item".to_string(), item);
        }
        if template == "project_update" {
            params.insert("property".to_string(), r.property.clone());
            params.insert("value".to_string(), r.value.clone());
        }
        if [
            "don't write",
            "do not write",
            "without writing",
            "no file",
            "don't send",
            "do not send",
            "just draft",
            "don't save",
        ]
        .iter()
        .any(|w| said.contains(w))
        {
            params.insert("write".to_string(), "no".to_string());
        }
        if template != "email_followup" && !params.contains_key("item") {
            return self.end(
                turn,
                Status::NeedsClarification,
                "Which project or topic should that be about?",
            );
        }
        match self.k.new_task(
            &self.session,
            &self.conv,
            template,
            params,
            &turn.original,
            &turn.request_id,
        ) {
            Ok((t, fresh)) => {
                turn.grounding = "tasks".into();
                turn.path = "tasks".into();
                let steps = t
                    .steps
                    .iter()
                    .map(|s| s.title.to_lowercase())
                    .collect::<Vec<_>>()
                    .join(", ");
                let lead = if fresh {
                    "I've started"
                } else {
                    "That is already"
                };
                self.end(turn, Status::Answered, &format!("{lead} task {}: {}. Steps: {steps}. You can keep talking; ask how far it has got.", t.number, t.title));
            }
            Err(why) => self.end(turn, Status::Failed, &why),
        }
    }

    /// What the resolver may know about tasks: which there are, never what they found.
    pub(super) fn task_titles(&self) -> Vec<String> {
        self.my_tasks()
            .iter()
            .rev()
            .take(4)
            .map(|t| format!("task {}: {} ({})", t.number, cap(&t.title), t.state.say()))
            .collect()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn task_commands_are_told_apart_from_ordinary_requests() {
        for (said, ask) in [
            ("What are you working on?", Ask::List),
            ("How far have you got?", Ask::Progress),
            ("Which task needs my approval?", Ask::Approval),
            ("Cancel the workspace report.", Ask::Cancel),
            ("Cancel task 2", Ask::Cancel),
            ("Can you pause the analysis?", Ask::Pause),
            ("Resume task 1", Ask::Resume),
            ("Return to the earlier analysis.", Ask::Show),
            ("What did the Atlas check find?", Ask::Show),
            ("Stop everything.", Ask::StopAll),
            ("Call off task 4.", Ask::Cancel),
            ("Drop task number four", Ask::Cancel),
            ("I want task 2 cancelled", Ask::Cancel),
            ("Scrap the comparison", Ask::Cancel),
            ("Forget about the project update", Ask::Cancel),
            ("Where are things with that check?", Ask::Progress),
            ("What happened to that comparison?", Ask::Progress),
            ("Is the report ready?", Ask::Progress),
            ("Are you waiting for me?", Ask::Approval),
            ("Which tasks are still running?", Ask::List),
        ] {
            assert_eq!(command(said).map(|c| c.0), Some(ask), "{said}");
        }
        for said in [
            "Stop.",
            "Cancel that",
            "Stop speaking",
            "cancel the reply",
            "Show me the Atlas status report",
            "What is waiting for approval?",
            "Open the Ember risk report",
            "How is the weather",
            "Explain something else instead",
            "stop the music",
            "continue",
            "Drop it",
            "Forget about it",
            "End of the month is fine",
            "Is the deadline moved?",
            "Did you stop task 2?",
            "Where is the Atlas status report?",
        ] {
            let got = command(said);
            assert!(got.is_none() || !got.unwrap().1, "{said}: {got:?}");
        }
    }
}
