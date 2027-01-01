//! Asking for a reminder, a watch or a summary, and running them. A job is shown before it starts and only the owner's
//! yes starts it. Running one can read and notify; anything that would change something still needs its own approval.

use super::memory::{self, Category};
use super::memory_turn::Change;
use super::schedule::{self, Job, Kind, Repeat, State};
use super::web::WebError;
use super::{clock, Kernel, Run, Status, Turn};
use crate::worker::CancelToken;
use std::sync::atomic::Ordering;
use std::sync::Arc;

const LATE_MS: u64 = 10 * 60_000;
const BUSY_RETRY_MS: u64 = 5 * 60_000;
const EXPIRY_MS: u64 = 366 * 86_400_000;

fn bare(said: &str) -> String {
    said.to_lowercase()
        .split(|c: char| !c.is_alphanumeric())
        .filter(|w| !w.is_empty())
        .collect::<Vec<_>>()
        .join(" ")
}

const UNCLEAR: &str = "Morning or evening?";

/// The question about an hour that could be either. Nothing is set until it is answered.
pub(super) fn unclear(hour: u32) -> String {
    format!("{UNCLEAR} Did you mean {hour} am or {hour} pm? Say \u{201c}am\u{201d} or \u{201c}pm\u{201d}.")
}

/// Asking to see what is scheduled, in any of the usual ways.
fn lists_reminders(words: &str) -> bool {
    let asks = [
        "do i have",
        "show ",
        "list ",
        "what reminder",
        "what timer",
        "what alarm",
        "what are my",
        "what s my",
        "which reminder",
        "any reminder",
        "any timer",
        "any alarm",
        "tell me my",
        "have i got",
        "are there any",
        "what have you scheduled",
        "what is scheduled",
        "what s scheduled",
    ]
    .iter()
    .any(|a| words.starts_with(a));
    let about = words.split(' ').any(|w| {
        matches!(
            w,
            "reminder" | "reminders" | "timer" | "timers" | "alarm" | "alarms" | "scheduled"
        )
    });
    asks && about && !words.contains("due") && !words.contains("how to")
}

/// What follows "remind me" is a question about something, with no "to" to make it a task.
fn asks_to_be_told(rest: &str) -> bool {
    let low = rest.to_lowercase();
    let low = ["about ", "of "]
        .iter()
        .find_map(|p| low.strip_prefix(p))
        .unwrap_or(&low);
    matches!(
        low.split(|c: char| !c.is_alphanumeric()).next(),
        Some("what" | "who" | "how" | "why" | "when" | "where" | "which" | "whether")
    )
}

/// "the Atlas project status", "project Atlas": the name.
pub(super) fn project_named(words: &str) -> Option<String> {
    let w: Vec<&str> = words.split_whitespace().collect();
    let w: Vec<&str> = w
        .into_iter()
        .map(|x| x.trim_end_matches(['.', ',', '?', '!']))
        .collect();
    let at = w.iter().position(|x| x.eq_ignore_ascii_case("project"))?;
    let stop = [
        "the", "status", "of", "for", "my", "our", "that", "a", "check", "watch",
    ];
    let named = |x: &&str| !stop.contains(&x.to_lowercase().as_str());
    let before = at.checked_sub(1).map(|i| w[i]).filter(|x| named(x));
    before
        .or_else(|| {
            w.get(at + 1)
                .copied()
                .filter(|x| named(x) && x.chars().next().is_some_and(char::is_uppercase))
        })
        .map(|x| {
            x.trim_end_matches("'s")
                .trim_matches(|c: char| !c.is_alphanumeric())
                .to_string()
        })
}

impl Run<'_> {
    fn job(
        &self,
        kind: Kind,
        purpose: String,
        scope: String,
        at: u64,
        every: u32,
        runs: u32,
    ) -> Job {
        let now = self.k.clock.now();
        Job {
            id: self.k.id(&format!("job-{now:x}")),
            owner: self.session.clone(),
            kind,
            purpose,
            scope,
            next_ms: at,
            every_days: every,
            repeat: None,
            runs_left: runs,
            expires_ms: at.saturating_add(EXPIRY_MS),
            state: State::Active,
            created_ms: now,
            memory_id: None,
            baseline: None,
            report: false,
            conversation: self.conv.clone(),
            last_ms: 0,
            last_outcome: String::new(),
        }
    }

    /// A job for a time that was read, with its repeat.
    fn job_at(&self, purpose: String, w: &schedule::When) -> Job {
        let mut job = self.job(
            Kind::Reminder,
            purpose,
            String::new(),
            w.at_ms,
            w.every_days,
            w.runs,
        );
        job.repeat = w.repeat;
        if matches!(w.repeat, Some(Repeat::Months { every, .. }) if every >= 12) {
            job.expires_ms = w.at_ms.saturating_add(5 * EXPIRY_MS);
        }
        job
    }

    fn offer_job(&mut self, turn: &mut Turn, job: Job) {
        let what = match job.kind {
            Kind::Summary if job.report => format!("Read the workspace files about {0}, prepare a report on it, and ask you to approve the exact file before writing it", job.scope),
            Kind::Reminder => format!("Remind you \u{201c}{}\u{201d}", job.purpose),
            Kind::Check => format!("Read the {} project in the portal, without changing anything, and tell you when it changes", job.scope),
            Kind::Summary => format!("Put together what I have on {} and notify you", job.scope),
        };
        let when = match job.every_days {
            _ if job.repeat.is_some() => format!(
                "{} from {}, {} times at most",
                job.repeat.map(Repeat::say).unwrap_or_default(),
                clock::date_time(job.next_ms),
                job.runs_left
            ),
            0 => format!("on {}", clock::date_time(job.next_ms)),
            1 => format!(
                "every day from {}, {} times at most",
                clock::date_time(job.next_ms),
                job.runs_left
            ),
            n => format!(
                "every {} from {}, {} times at most",
                if n == 7 {
                    "week".into()
                } else {
                    format!("{n} days")
                },
                clock::date_time(job.next_ms),
                job.runs_left
            ),
        };
        let first = if job.kind == Kind::Check {
            " The first look, now, only notes what is there."
        } else {
            ""
        };
        let preview = format!("{what}, {when}.{first} It runs only while Docket is running; a time missed then is reported once, late. Say \u{201c}schedule it\u{201d} or \u{201c}discard\u{201d}.");
        let id = job.id.clone();
        self.propose_memory(turn, id, preview, Change::Schedule(Box::new(job)));
    }

    /// A timer or an alarm is a reminder said another way, and is confirmed like one. `false` when these words ask for
    /// neither.
    fn timer_or_alarm(
        &mut self,
        turn: &mut Turn,
        said: &str,
        now: u64,
        half: Option<bool>,
    ) -> bool {
        let low = said.to_lowercase();
        let low = low.trim_end_matches(['.', '!', '?']);
        let low = ["please ", "can you ", "could you "]
            .iter()
            .find_map(|p| low.strip_prefix(p))
            .unwrap_or(low);
        let after = |leads: &[&str]| leads.iter().find_map(|l| low.strip_prefix(l));
        let timer = after(&[
            "set a timer for ",
            "set the timer for ",
            "set timer for ",
            "start a timer for ",
            "timer for ",
        ]);
        let alarm = after(&[
            "set an alarm for ",
            "set the alarm for ",
            "set alarm for ",
            "set an alarm at ",
            "wake me up at ",
            "wake me at ",
            "alarm for ",
        ]);
        let (purpose, timed) = if let Some(length) = timer {
            (
                format!("Your timer for {length} is up"),
                schedule::when_half(&format!("in {length}"), now, half),
            )
        } else if let Some(time) = alarm {
            // "for 7 am" and "for tomorrow at 7" both name a time of day.
            let time = if time.contains(" at ") {
                time.to_string()
            } else {
                format!("at {time}")
            };
            ("Alarm".to_string(), schedule::when_half(&time, now, half))
        } else {
            return false;
        };
        let Some(w) = timed else {
            let ask = if timer.is_some() {
                "For how long? For example, \u{201c}set a timer for 10 minutes\u{201d}."
            } else {
                "What time? For example, \u{201c}set an alarm for 7 am\u{201d}."
            };
            self.end(turn, Status::NeedsClarification, ask);
            return true;
        };
        if let Some(hour) = w.unclear_hour {
            self.end(turn, Status::NeedsClarification, &unclear(hour));
            return true;
        }
        if w.at_ms <= now {
            self.end(
                turn,
                Status::NeedsClarification,
                "That time has passed. When should it be?",
            );
            return true;
        }
        let job = self.job_at(purpose, &w);
        self.offer_job(turn, job);
        true
    }

    /// Offer to watch the project these words name. `false` when they name none.
    pub(super) fn watch_project(&mut self, turn: &mut Turn) -> bool {
        let said = turn.original.clone();
        if !bare(&said).split(' ').any(|w| w == "project") {
            return false;
        }
        match project_named(&said) {
            Some(name) => self.watch_named(turn, &name),
            None => false,
        }
    }

    /// Offer to watch the project of this name. The name has to be one the user said: a model's reading of the request may
    /// say which of their words is the project, never supply a new one. `false` when it is not theirs.
    pub(super) fn watch_named(&mut self, turn: &mut Turn, name: &str) -> bool {
        let said = turn.original.clone();
        let spoken = bare(&said);
        let spoken: Vec<&str> = spoken
            .split(' ')
            .map(|w| w.trim_end_matches("'s"))
            .collect();
        let wanted: Vec<String> = bare(name)
            .split(' ')
            .filter(|w| !w.is_empty() && !["the", "project"].contains(w))
            .map(String::from)
            .collect();
        if wanted.is_empty() || !wanted.iter().all(|w| spoken.contains(&w.as_str())) {
            return false;
        }
        let name = said
            .split_whitespace()
            .map(|w| {
                w.trim_matches(|c: char| !c.is_alphanumeric())
                    .trim_end_matches("'s")
            })
            .filter(|w| wanted.contains(&w.to_lowercase()))
            .collect::<Vec<_>>()
            .join(" ");
        if self.k.web.is_none() {
            self.end(
                turn,
                Status::Denied,
                "I have no portal to read here, so I can't watch it.",
            );
            return true;
        }
        let now = self.k.clock.now();
        let w = schedule::when(&said, now);
        let (every, runs) = w.as_ref().map_or((1, 30), |w| {
            (
                w.every_days.max(1),
                if w.every_days == 0 { 30 } else { w.runs },
            )
        });
        let job = self.job(
            Kind::Check,
            format!("watch the {name} project for changes"),
            name,
            now,
            every,
            runs,
        );
        self.offer_job(turn, job);
        true
    }

    /// The earlier request with this answer added, when the last thing said was a question about when.
    fn answers_when(&self, turn: &Turn, said: &str, now: u64) -> Option<String> {
        let held = self.k.store.load(&self.conv)?;
        let before = held.turns.iter().rev().find(|t| t.id != turn.id)?;
        let asked = before.answer.as_str();
        if !["When should I remind you", "For how long?", "What time?"]
            .iter()
            .any(|q| asked.starts_with(q))
        {
            return None;
        }
        // Only a time, give or take a few words: anything longer is a new request.
        let timed = |words: &str| {
            schedule::when(words, now)
                .filter(|w| w.rest.split_whitespace().count() <= 1)
                .map(|_| words.to_string())
        };
        let answer = said.trim_end_matches(['.', '!']);
        if asked.starts_with("For how long?") {
            let length = answer.trim_start_matches("for ");
            timed(&format!("in {length}"))?;
            return Some(format!("set a timer for {length}"));
        }
        if asked.starts_with("What time?") {
            let at = answer.trim_start_matches("at ").trim_start_matches("for ");
            timed(&format!("at {at}"))?;
            return Some(format!("set an alarm for {at}"));
        }
        let answer = timed(answer)?;
        let about = asked
            .split_once('\u{201c}')
            .and_then(|(_, r)| r.split_once('\u{201d}'))
            .map(|(about, _)| about.to_string())
            .filter(|a| !a.starts_with("remember that"));
        Some(match about {
            Some(about) => format!("remind me about {about} {answer}"),
            None => format!("{} {answer}", before.normalized),
        })
    }

    fn open_jobs(&self) -> Vec<Job> {
        self.k
            .schedule
            .jobs(Some(&self.session))
            .into_iter()
            .filter(Job::open)
            .collect()
    }

    /// What is scheduled, from the record of it and nowhere else.
    pub(super) fn list_jobs(&mut self, turn: &mut Turn) {
        let jobs = self.open_jobs();
        let mut text = if jobs.is_empty() {
            "Nothing is scheduled.".to_string()
        } else {
            jobs.iter()
                .map(|j| format!("\u{2022} {}", j.say()))
                .collect::<Vec<_>>()
                .join("\n")
        };
        let unconfirmed = self.unconfirmed_jobs();
        if !unconfirmed.is_empty() {
            text.push_str(&format!(
                "\nNot set yet, still waiting for your yes:\n{}",
                unconfirmed.join("\n")
            ));
        }
        self.end(turn, Status::Answered, &text);
    }

    /// "Move the call mom reminder to 8pm", "snooze it", "delete all my reminders".
    fn change_request(&mut self, turn: &mut Turn, words: &str) -> bool {
        let verb = words.split(' ').next().unwrap_or("");
        let verb = match verb {
            "cancel" | "delete" | "remove" | "clear" => "cancel",
            "pause" | "resume" | "stop" | "snooze" => verb,
            "move" | "reschedule" | "change" | "push" | "postpone" => "move",
            _ => return false,
        };
        let kinds = [
            "reminder",
            "reminders",
            "timer",
            "timers",
            "alarm",
            "alarms",
            "check",
            "summary",
            "watching",
            "monitoring",
        ];
        let named_kind = words.split(' ').any(|w| kinds.contains(&w));
        let pointed = matches!(words.split(' ').nth(1), Some("it" | "that")) || words == "snooze";
        if !named_kind && !(verb == "snooze" && (pointed || words.starts_with("snooze for "))) {
            return false;
        }
        let said = turn
            .normalized
            .trim_end_matches(['.', '!', '?'])
            .to_string();
        let now = self.k.clock.now();
        // Snoozing something that has just gone off.
        if verb == "snooze" {
            let fired = self
                .k
                .schedule
                .notices(&self.session)
                .into_iter()
                .rev()
                .find(|n| !n.dismissed && n.snoozed_until.is_none_or(|t| t <= now));
            let until = schedule::when(&said.replacen(" for ", " in ", 1), now)
                .map_or(now + 600_000, |w| w.at_ms);
            if let Some(n) = fired {
                let done = self
                    .k
                    .schedule
                    .settle_notice(&self.session, &n.id, Some(until));
                let text = if done {
                    format!("Snoozed until {}: {}", clock::date_time(until), n.text)
                } else {
                    "I couldn't change it.".to_string()
                };
                self.end(turn, Status::Answered, &text);
                return true;
            }
        }
        let (what, to) = match (verb, said.rsplit_once(" to ")) {
            ("move", Some((what, to))) => (what.to_string(), Some(to.to_string())),
            _ => (said.clone(), None),
        };
        let everything = what
            .to_lowercase()
            .split(' ')
            .any(|w| w == "all" || w == "every");
        let kind = if ["reminder", "timer", "alarm"]
            .iter()
            .any(|w| words.contains(w))
            || !named_kind
        {
            Kind::Reminder
        } else if words.contains("summary") {
            Kind::Summary
        } else {
            Kind::Check
        };
        let generic = [
            "cancel",
            "delete",
            "remove",
            "clear",
            "pause",
            "resume",
            "stop",
            "snooze",
            "move",
            "reschedule",
            "change",
            "push",
            "postpone",
            "remind",
            "check",
            "summar",
            "watchi",
            "monito",
            "timer",
            "timers",
            "alarm",
            "alarms",
            "the",
            "all",
            "it",
            "that",
            "my",
            "for",
            "every",
        ];
        let wanted: Vec<String> = memory::terms(&what)
            .into_iter()
            .filter(|t| {
                !generic
                    .iter()
                    .any(|g| t == g || memory::terms(g).contains(t))
            })
            .collect();
        let found: Vec<Job> = self
            .open_jobs()
            .into_iter()
            .filter(|j| j.kind == kind)
            .filter(|j| {
                wanted
                    .iter()
                    .all(|t| memory::terms(&format!("{} {}", j.purpose, j.scope)).contains(t))
            })
            .collect();
        let many = everything && matches!(verb, "cancel" | "pause" | "resume");
        if found.is_empty() || found.len() > 1 && !many {
            let text = if found.is_empty() && verb == "move" && !self.unconfirmed_jobs().is_empty()
            {
                "That one isn't set yet, so there is nothing to move. Ask for it again with the new time, or say “schedule it” to keep the old one.".to_string()
            } else if found.is_empty() {
                "I have nothing scheduled that matches.".to_string()
            } else {
                format!(
                    "Which one?\n{}",
                    found
                        .iter()
                        .map(|j| format!("\u{2022} {}", j.say()))
                        .collect::<Vec<_>>()
                        .join("\n")
                )
            };
            self.end(turn, Status::NeedsClarification, &text);
            return true;
        }
        // A new time is shown and agreed to, like the first one. The job keeps its name, so yes replaces the old time.
        if matches!(verb, "move" | "snooze") {
            let mut job = found[0].clone();
            let at = match (&to, verb) {
                (Some(to), _) => {
                    schedule::when(to, now).or_else(|| schedule::when(&format!("at {to}"), now))
                }
                (None, "snooze") => schedule::when(&said.replacen(" for ", " in ", 1), now),
                _ => None,
            };
            let at = match at {
                Some(w) if w.unclear_hour.is_some() => {
                    let hour = w.unclear_hour.unwrap_or(0);
                    self.end(
                        turn,
                        Status::NeedsClarification,
                        &format!("Morning or evening? Say it again with {hour} am or {hour} pm."),
                    );
                    return true;
                }
                Some(w) => w.at_ms,
                None if verb == "snooze" => job.next_ms.max(now) + 600_000,
                None => {
                    self.end(turn, Status::NeedsClarification, "Move it to when?");
                    return true;
                }
            };
            if at <= now {
                self.end(
                    turn,
                    Status::NeedsClarification,
                    "That time has passed. When should it be?",
                );
                return true;
            }
            job.next_ms = at;
            job.expires_ms = job.expires_ms.max(at.saturating_add(EXPIRY_MS));
            self.offer_job(turn, job);
            return true;
        }
        let (to, done) = match verb {
            "pause" => (State::Paused, "Paused"),
            "resume" => (State::Active, "Resumed"),
            _ => (State::Cancelled, "Cancelled"),
        };
        let changed: Vec<String> = found
            .iter()
            .filter_map(|j| {
                self.k
                    .schedule
                    .update(&self.session, &j.id, |j| j.state = to)
            })
            .map(|j| j.purpose)
            .collect();
        let text = if changed.is_empty() {
            "I couldn't change it.".to_string()
        } else {
            format!("{done}: {}.", changed.join(", "))
        };
        self.end(turn, Status::Answered, &text);
        true
    }

    /// The resolver's reading of a change to a reminder, put into the words the rule above understands. The name and
    /// the time are checked there like the user's own.
    pub(super) fn change_job(&mut self, turn: &mut Turn, item: &str, value: &str) {
        let item = item.trim();
        let words = match value.trim().to_lowercase().as_str() {
            "cancel" | "delete" => format!("cancel the {item} reminder"),
            "snooze" | "" => format!("snooze the {item} reminder"),
            _ => format!("move the {item} reminder to {}", value.trim()),
        };
        // Cancelling everything has to have been said, not inferred.
        let said_all = bare(&turn.original)
            .split(' ')
            .any(|w| w == "all" || w == "every");
        if item.eq_ignore_ascii_case("all") && !said_all {
            return self.end(turn, Status::NeedsClarification, "Which one do you mean?");
        }
        let said = std::mem::replace(&mut turn.normalized, words);
        if !self.change_request(turn, &bare(&turn.normalized.clone())) {
            self.end(
                turn,
                Status::NeedsClarification,
                "Which reminder do you mean, and what should happen to it?",
            );
        }
        turn.normalized = said;
    }

    /// Whether this turn was about something scheduled, and has now been answered.
    pub(super) fn schedule_turn(&mut self, turn: &mut Turn) -> bool {
        let said = turn.normalized.clone();
        let words = bare(&said);
        let words = words.strip_prefix("please ").unwrap_or(&words).to_string();
        let now = self.k.clock.now();

        if lists_reminders(&words) {
            self.list_jobs(turn);
            return true;
        }
        if [
            "any notifications",
            "do i have any notifications",
            "what did i miss",
            "show my notifications",
            "any reminders due",
        ]
        .contains(&words.as_str())
        {
            let open: Vec<String> = self
                .k
                .schedule
                .notices(&self.session)
                .into_iter()
                .filter(|n| !n.dismissed && n.snoozed_until.is_none_or(|t| t <= now))
                .map(|n| format!("\u{2022} {}", n.text))
                .collect();
            let text = if open.is_empty() {
                "No notifications are waiting.".to_string()
            } else {
                open.join("\n")
            };
            self.end(turn, Status::Answered, &text);
            return true;
        }

        if self.change_request(turn, &words) {
            return true;
        }

        // "pm", said to the question about an unclear hour, finishes the reminder that was being asked about.
        let half = match words.strip_prefix("in the ").unwrap_or(&words) {
            "am" | "a m" | "morning" => Some(false),
            "pm" | "p m" | "afternoon" | "evening" | "night" => Some(true),
            _ => None,
        };
        let asked = half.and_then(|_| {
            let held = self.k.store.load(&self.conv)?;
            let before = held.turns.iter().rev().find(|t| t.id != turn.id)?;
            before
                .answer
                .starts_with(UNCLEAR)
                .then(|| before.normalized.clone())
        });
        let half = half.filter(|_| asked.is_some());
        // "In 10 minutes", said to "When should I remind you?", finishes the request that was asked about.
        let said = asked
            .or_else(|| self.answers_when(turn, &said, now))
            .unwrap_or(said);

        if self.timer_or_alarm(turn, &said, now, half) {
            return true;
        }

        let lower = said.to_lowercase();
        let lead = ["remind me ", "please remind me ", "can you remind me "]
            .iter()
            .find(|l| lower.starts_with(**l));
        // The model path may have asked about wording with no "remind me" in front.
        if let Some(skip) = lead.map(|l| l.len()).or(half.map(|_| 0)) {
            let rest = said[skip..].trim();
            let timed = schedule::when_half(rest, now, half);
            // "Remind me what the contract says" asks to be told something, not to be reminded later.
            if timed.is_none() && asks_to_be_told(rest) {
                return false;
            }
            if schedule::unsupported_repeat(rest) {
                self.end(turn, Status::NeedsClarification, "I can only repeat a reminder daily, weekly or every few days, not by the hour or month, so I haven't set it. How should it repeat?");
                return true;
            }
            if let Some(hour) = timed.as_ref().and_then(|w| w.unclear_hour) {
                self.end(turn, Status::NeedsClarification, &unclear(hour));
                return true;
            }
            let mut purpose = timed
                .as_ref()
                .map_or(rest, |w| w.rest.as_str())
                .trim()
                .trim_end_matches(['.', '!'])
                .to_string();
            for p in ["to ", "about ", "that ", "of "] {
                if purpose.to_lowercase().starts_with(p) {
                    purpose = purpose[p.len()..].to_string();
                }
            }
            // "… and also what is the capital of France" is a second request, not part of the reminder.
            let mut aside = None;
            let low = purpose.to_ascii_lowercase();
            if let Some(at) = [
                " and also ",
                " and what ",
                " and who ",
                " and how ",
                " and when is ",
                ", also ",
                " also what ",
            ]
            .iter()
            .filter_map(|p| low.find(p).map(|i| (i, p.len())))
            .min()
            {
                let rest = purpose[at.0..].trim_start_matches(',').trim();
                aside = Some(
                    rest.trim_start_matches("and ")
                        .trim_start_matches("also ")
                        .to_string(),
                );
                purpose.truncate(at.0);
            }
            if purpose.is_empty() {
                self.end(turn, Status::NeedsClarification, "Remind you of what?");
                return true;
            }
            let known = self
                .k
                .memory
                .recall(&self.session, &purpose, now)
                .into_iter()
                .find(|r| {
                    r.category == Category::Prospective
                        && memory::terms(&r.attribute)
                            .iter()
                            .any(|t| memory::terms(&purpose).contains(t))
                });
            let job = match (timed, &known) {
                (Some(w), _) => {
                    if w.at_ms <= now {
                        self.end(
                            turn,
                            Status::NeedsClarification,
                            "That time has passed. When should it be?",
                        );
                        return true;
                    }
                    let mut job = self.job_at(purpose, &w);
                    job.memory_id = known.map(|r| r.id);
                    job
                }
                (None, Some(r)) => {
                    // The day before a saved date, or that morning if the day before has gone.
                    let at = clock::read_date(&r.value, r.observed_ms).and_then(|(y, m, d)| {
                        [clock::at(y, m, d - 1, 9, 0), clock::at(y, m, d, 9, 0)]
                            .into_iter()
                            .find(|t| *t > now)
                    });
                    let Some(at) = at else {
                        self.end(turn, Status::NeedsClarification, &format!("I have \u{201c}{}\u{201d}, and I can't take a future date from it. When should I remind you?", r.statement()));
                        return true;
                    };
                    let mut job = self.job(Kind::Reminder, r.statement(), String::new(), at, 0, 1);
                    job.memory_id = Some(r.id.clone());
                    job
                }
                (None, None) => {
                    self.end(
                        turn,
                        Status::NeedsClarification,
                        "When should I remind you?",
                    );
                    return true;
                }
            };
            turn.memories.extend(job.memory_id.clone());
            self.offer_job(turn, job);
            if let Some(rest) = aside {
                turn.answer.push_str(&format!(
                    "\nI have only taken the reminder. Ask me the other part on its own: \u{201c}{rest}\u{201d}."
                ));
            }
            return true;
        }

        let watches = [
            "tell me if ",
            "tell me when ",
            "let me know if ",
            "let me know when ",
            "notify me if ",
            "notify me when ",
            "watch ",
            "monitor ",
            "keep an eye on ",
        ]
        .iter()
        .any(|l| words.starts_with(l.trim_end()))
            || words.starts_with("check ")
                && (words.contains(" every ")
                    || words.ends_with(" daily")
                    || words.ends_with(" weekly")
                    || words.contains("tell me if"));
        if watches && self.watch_project(turn) {
            return true;
        }

        let report = words.contains("report")
            && [
                "prepare ",
                "write ",
                "create ",
                "make ",
                "draft ",
                "summarise ",
                "summarize ",
            ]
            .iter()
            .any(|v| words.starts_with(v));
        if (report
            || words.starts_with("summarise ")
            || words.starts_with("summarize ")
            || words.contains("summary of "))
            && (words.contains(" every ") || words.contains("weekly") || words.contains("daily"))
        {
            let Some(w) = schedule::when(&said, now) else {
                return false;
            };
            let after = [" of ", " on ", " about ", " for "]
                .iter()
                .find_map(|p| w.rest.split_once(p))
                .map(|(_, r)| r.to_string())
                .unwrap_or_else(|| {
                    w.rest
                        .split_once(' ')
                        .map_or(String::new(), |(_, r)| r.to_string())
                });
            // "… and prepare a report" is what to do with it, not part of what it is about.
            let after = [
                " and prepare",
                " and write",
                " and create",
                " and make",
                " as a report",
            ]
            .iter()
            .fold(after, |a, p| a.split(p).next().unwrap_or("").to_string());
            let subject = after
                .trim()
                .trim_start_matches("the ")
                .trim_end_matches(" project")
                .trim_matches(|c: char| !c.is_alphanumeric())
                .to_string();
            if subject.is_empty() {
                self.end(turn, Status::NeedsClarification, "A summary of what?");
                return true;
            }
            if report
                && (self
                    .k
                    .workspace
                    .as_ref()
                    .is_none_or(|ws| !ws.may_read(&self.session))
                    || self.k.actions.is_none())
            {
                self.end(turn, Status::Denied, "I can't write a report file here: it needs a workspace you have allowed and changes switched on. I can schedule a summary that only notifies you.");
                return true;
            }
            let purpose = if report {
                format!("report on {subject}")
            } else {
                format!("summary of {subject}")
            };
            let mut job = self.job(
                Kind::Summary,
                purpose,
                subject,
                w.at_ms,
                w.every_days.max(7),
                w.runs,
            );
            job.report = report;
            self.offer_job(turn, job);
            return true;
        }
        false
    }
}

impl Kernel {
    /// Run whatever has come due, one pass at a time.
    pub(super) fn run_due(self: &Arc<Self>) {
        let now = self.clock.now();
        if !self
            .schedule
            .jobs(None)
            .iter()
            .any(|j| j.state == State::Active && j.next_ms <= now)
            || self.scheduling.swap(true, Ordering::SeqCst)
        {
            return;
        }
        let k = self.clone();
        tokio::spawn(async move {
            // Kept apart so that a panic in one job frees the scheduler for the rest.
            let work = tokio::spawn({
                let k = k.clone();
                async move {
                    let now = k.clock.now();
                    for job in k
                        .schedule
                        .jobs(None)
                        .into_iter()
                        .filter(|j| j.state == State::Active && j.next_ms <= now)
                    {
                        k.run_job(job, now).await;
                    }
                }
            });
            let _ = work.await;
            k.scheduling.store(false, Ordering::SeqCst);
        });
    }

    async fn run_job(&self, job: Job, now: u64) {
        let due = job.next_ms;
        let late = if now > due + LATE_MS && job.kind != Kind::Check {
            format!(
                " (was due on {}; Docket was not running then)",
                clock::date_time(due)
            )
        } else {
            String::new()
        };
        let (notice, outcome, baseline) = match job.kind {
            Kind::Reminder => {
                let mut text = format!("Reminder: {}{late}", job.purpose);
                // A saved value that has since been corrected or withdrawn is said, not repeated as current.
                if let Some(r) = job
                    .memory_id
                    .as_ref()
                    .and_then(|id| self.memory.get(&job.owner, id))
                {
                    if r.validity != memory::Validity::Active {
                        match self
                            .memory
                            .all(&job.owner)
                            .iter()
                            .find(|n| n.supersedes.as_ref() == Some(&r.id) && n.current(now))
                        {
                            Some(n) => text.push_str(&format!(
                                ". Since you set this it has changed: {}",
                                n.statement()
                            )),
                            None => text.push_str(". What this was about has since been withdrawn"),
                        }
                    }
                }
                (Some(text), "notified".to_string(), None)
            }
            Kind::Summary if job.report => {
                // Preparing reads only; the file is written after the owner approves that exact text. The request key
                // is the job and its due time, so a restart cannot start the same week's report twice.
                let params =
                    std::collections::BTreeMap::from([("item".to_string(), job.scope.clone())]);
                match self.new_task(&job.owner, &job.conversation, "workspace_report", params, &format!("Scheduled report on {}", job.scope), &format!("{}-{due}", job.id)) {
                    Ok((t, _)) => (Some(format!("Your report on {}{late} is being prepared as task {}. It will ask you to approve the exact file before anything is written.", job.scope, t.number)), "prepared".to_string(), None),
                    Err(why) => (Some(format!("I couldn't start the report on {}: {why}", job.scope)), "not started".to_string(), None),
                }
            }
            Kind::Summary => {
                let known: Vec<String> = self
                    .memory
                    .recall(&job.owner, &job.scope, now)
                    .iter()
                    .map(|r| format!("\u{2022} {}", r.statement()))
                    .collect();
                let tasks: Vec<String> = self
                    .work
                    .all()
                    .iter()
                    .filter(|t| {
                        t.session == job.owner
                            && format!("{} {}", t.title, t.goal)
                                .to_lowercase()
                                .contains(&job.scope.to_lowercase())
                    })
                    .rev()
                    .take(5)
                    .map(|t| {
                        format!(
                            "\u{2022} Task: {} ({})",
                            t.title,
                            format!("{:?}", t.state).to_lowercase()
                        )
                    })
                    .collect();
                let body = if known.is_empty() && tasks.is_empty() {
                    "Nothing is saved or recorded about it.".to_string()
                } else {
                    [known, tasks].concat().join("\n")
                };
                (
                    Some(format!(
                        "Summary of {}{late}, from memory and tasks:\n{body}",
                        job.scope
                    )),
                    "notified".to_string(),
                    None,
                )
            }
            Kind::Check => match self.read_project(&job.owner, &job.scope).await {
                Ok(Some(seen)) => {
                    let was: Vec<(String, String)> = job
                        .baseline
                        .as_ref()
                        .and_then(|b| serde_json::from_str(b).ok())
                        .unwrap_or_default();
                    let changed: Vec<String> = seen
                        .iter()
                        .filter_map(|(l, v)| {
                            was.iter()
                                .find(|(wl, wv)| wl == l && wv != v)
                                .map(|(_, wv)| format!("{l}: {wv} \u{2192} {v}"))
                        })
                        .collect();
                    let kept = serde_json::to_string(&seen).unwrap_or_default();
                    match (job.baseline.is_some(), changed.is_empty()) {
                        (false, _) => (None, "noted what is there".to_string(), Some(kept)),
                        (true, true) => (None, "no change".to_string(), Some(kept)),
                        (true, false) => (
                            Some(format!(
                                "The {} project changed \u{2014} {}. I only read it.",
                                job.scope,
                                changed.join("; ")
                            )),
                            "changed".to_string(),
                            Some(kept),
                        ),
                    }
                }
                Ok(None) => (
                    Some(format!(
                        "I couldn't find one {} project to check.",
                        job.scope
                    )),
                    "not found".to_string(),
                    None,
                ),
                Err(WebError::Held) => {
                    self.schedule.update(&job.owner, &job.id, |j| {
                        j.next_ms = now + BUSY_RETRY_MS;
                        j.last_outcome = "waiting: the browser is in use by another session".into();
                    });
                    return;
                }
                Err(e) => (None, format!("could not read: {}", e.say()), None),
            },
        };
        // The notification is written first: stopping between the two writes must not lose it, and its name stops a second.
        if let Some(text) = notice {
            self.schedule.notify(&job, due, now, text);
            self.store
                .journal("notified", serde_json::json!({"job": job.id}));
        }
        self.schedule.update(&job.owner, &job.id, |j| {
            // Cancelled or paused while it was running stays so.
            if j.state != State::Active {
                return;
            }
            j.last_ms = now;
            j.last_outcome = outcome;
            if let Some(b) = baseline {
                j.baseline = Some(b);
            }
            j.advance(now);
        });
    }

    /// One project's recorded values, read from the portal. A browser opened for this is closed again.
    async fn read_project(
        &self,
        owner: &str,
        name: &str,
    ) -> Result<Option<Vec<(String, String)>>, WebError> {
        let web = self.web.as_ref().ok_or(WebError::NotOpen)?;
        let opened = !web.is_open(owner).await;
        let cancel = CancelToken::new();
        let got = async {
            let found = self.find_projects(owner, name, &cancel).await?;
            let wanted: Vec<&(String, String)> = found
                .iter()
                .filter(|(n, _)| {
                    n.to_lowercase()
                        .split_whitespace()
                        .any(|w| w == name.to_lowercase())
                })
                .collect();
            let [(_, slug)] = wanted.as_slice() else {
                return Ok(None);
            };
            let page = self
                .portal_page(owner, &format!("/projects/{slug}"), &cancel)
                .await?;
            Ok(Some(page.fields.clone()))
        }
        .await;
        if opened && web.is_open(owner).await {
            let _ = web
                .call(owner, "close", serde_json::json!({}), &cancel)
                .await;
        }
        got
    }
}
