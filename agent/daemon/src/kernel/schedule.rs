//! Reminders, read-only checks and summaries the owner asked for. One file per job and one per notification. A job is
//! bounded (runs and expiry), runs only while the service does, and can notify and read; it can change nothing.
//! A notification's name is made from its job and the time it was due, so a restart cannot make the same one twice.

use super::clock::{self, Local};
use super::vault::Vault;
use serde::{Deserialize, Serialize};
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, PoisonError};

pub const MAX_JOBS: usize = 100;
const MAX_NOTICES: usize = 500;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Kind {
    Reminder,
    /// Read one value of one portal record and say when it changes.
    Check,
    /// Put together what is saved and what was done about one subject.
    Summary,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum State {
    Active,
    Paused,
    Cancelled,
    Done,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Job {
    pub id: String,
    pub owner: String,
    pub kind: Kind,
    pub purpose: String,
    /// What it may read: a project name, a subject, or nothing.
    pub scope: String,
    pub next_ms: u64,
    /// 0 is once; otherwise every this many days, at the same local time.
    pub every_days: u32,
    pub runs_left: u32,
    pub expires_ms: u64,
    pub state: State,
    pub created_ms: u64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub memory_id: Option<String>,
    /// What the last check saw, to compare the next one with.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub baseline: Option<String>,
    /// A summary that also prepares a report file. Writing it still needs its own approval each time.
    #[serde(default)]
    pub report: bool,
    /// The conversation it was asked in, where the report's approval belongs.
    #[serde(default)]
    pub conversation: String,
    #[serde(default)]
    pub last_ms: u64,
    #[serde(default)]
    pub last_outcome: String,
}

impl Job {
    pub fn open(&self) -> bool {
        matches!(self.state, State::Active | State::Paused)
    }

    pub fn say(&self) -> String {
        let when = match self.every_days {
            0 => clock::date_time(self.next_ms),
            n => format!(
                "{}, next {}, {} more at most",
                if n == 1 {
                    "every day".to_string()
                } else if n == 7 {
                    "every week".to_string()
                } else {
                    format!("every {n} days")
                },
                clock::date_time(self.next_ms),
                self.runs_left
            ),
        };
        let kind = match self.kind {
            Kind::Reminder => "Reminder",
            Kind::Check => "Check",
            Kind::Summary if self.report => "Report",
            Kind::Summary => "Summary",
        };
        format!(
            "{kind}: {} \u{2014} {when}{}",
            self.purpose,
            if self.state == State::Paused {
                " (paused)"
            } else {
                ""
            }
        )
    }

    /// Move past `now`. Times missed while nothing was running are skipped, not replayed.
    pub fn advance(&mut self, now: u64) {
        self.runs_left = self.runs_left.saturating_sub(1);
        if self.every_days == 0 || self.runs_left == 0 {
            self.state = State::Done;
            return;
        }
        let t = clock::local(self.next_ms);
        let mut k = 1;
        while clock::at(
            t.year,
            t.month,
            t.day + self.every_days * k,
            t.hour,
            t.minute,
        ) <= now
        {
            k += 1;
        }
        self.next_ms = clock::at(
            t.year,
            t.month,
            t.day + self.every_days * k,
            t.hour,
            t.minute,
        );
        if self.next_ms > self.expires_ms {
            self.state = State::Done;
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Notice {
    pub id: String,
    pub owner: String,
    pub job_id: String,
    pub at_ms: u64,
    pub due_ms: u64,
    pub text: String,
    pub dismissed: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub snoozed_until: Option<u64>,
}

pub struct Schedule {
    dir: PathBuf,
    vault: Vault,
    lock: Mutex<()>,
}

fn write<T: Serialize>(vault: &Vault, path: &Path, value: &T) -> std::io::Result<()> {
    vault.write(
        path,
        &serde_json::to_vec(value).map_err(std::io::Error::other)?,
    )
}

fn read_all<T: serde::de::DeserializeOwned>(vault: &Vault, dir: &Path) -> Vec<T> {
    let Ok(entries) = std::fs::read_dir(dir) else {
        return vec![];
    };
    entries
        .flatten()
        .map(|e| e.path())
        .filter(|p| p.extension().is_some_and(|x| x == "json"))
        .filter_map(|p| {
            vault
                .read(&p)
                .ok()
                .and_then(|b| serde_json::from_slice(&b).ok())
        })
        .collect()
}

impl Schedule {
    pub fn open(dir: PathBuf, vault: Vault) -> std::io::Result<Self> {
        for d in ["jobs", "notices"] {
            std::fs::create_dir_all(dir.join(d))?;
        }
        std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700))?;
        Ok(Self {
            dir,
            vault,
            lock: Mutex::new(()),
        })
    }

    fn guard(&self) -> std::sync::MutexGuard<'_, ()> {
        self.lock.lock().unwrap_or_else(PoisonError::into_inner)
    }

    pub fn jobs(&self, owner: Option<&str>) -> Vec<Job> {
        let _g = self.guard();
        let mut all: Vec<Job> = read_all(&self.vault, &self.dir.join("jobs"));
        all.retain(|j| owner.is_none_or(|o| j.owner == o));
        all.sort_by_key(|j| (j.created_ms, j.id.clone()));
        all
    }

    pub fn add(&self, job: &Job) -> Result<(), &'static str> {
        if self
            .jobs(Some(&job.owner))
            .iter()
            .filter(|j| j.open())
            .count()
            >= MAX_JOBS
        {
            return Err("too many scheduled items; cancel some first");
        }
        let _g = self.guard();
        write(
            &self.vault,
            &self.dir.join("jobs").join(format!("{}.json", job.id)),
            job,
        )
        .map_err(|_| "it could not be written")
    }

    /// Change one job of this owner, if it is there.
    pub fn update(&self, owner: &str, id: &str, f: impl FnOnce(&mut Job)) -> Option<Job> {
        let _g = self.guard();
        let path = self.dir.join("jobs").join(format!("{id}.json"));
        let mut job: Job = serde_json::from_slice(&self.vault.read(&path).ok()?).ok()?;
        if job.owner != owner || !super::store::valid_id(id) {
            return None;
        }
        f(&mut job);
        write(&self.vault, &path, &job).ok()?;
        Some(job)
    }

    /// Delete every job and notification that came from a forgotten memory, or that repeats what it said.
    pub fn forget(&self, owner: &str, memory: &[String], said: &[String]) {
        let quotes = |text: &str| {
            said.iter()
                .any(|s| !s.is_empty() && text.to_lowercase().contains(&s.to_lowercase()))
        };
        let jobs: Vec<String> = self
            .jobs(Some(owner))
            .into_iter()
            .filter(|j| {
                j.memory_id.as_ref().is_some_and(|m| memory.contains(m)) || quotes(&j.purpose)
            })
            .map(|j| j.id)
            .collect();
        let notices: Vec<String> = self
            .notices(owner)
            .into_iter()
            .filter(|n| jobs.contains(&n.job_id) || quotes(&n.text))
            .map(|n| n.id)
            .collect();
        let _g = self.guard();
        for id in jobs {
            let _ = std::fs::remove_file(self.dir.join("jobs").join(format!("{id}.json")));
        }
        for id in notices {
            let _ = std::fs::remove_file(self.dir.join("notices").join(format!("{id}.json")));
        }
    }

    pub fn notices(&self, owner: &str) -> Vec<Notice> {
        let _g = self.guard();
        let mut all: Vec<Notice> = read_all(&self.vault, &self.dir.join("notices"));
        all.retain(|n| n.owner == owner);
        all.sort_by_key(|n| (n.at_ms, n.id.clone()));
        all
    }

    /// Record one notification for a job's due time. `false` if that one already exists.
    pub fn notify(&self, job: &Job, due_ms: u64, now: u64, text: String) -> bool {
        let _g = self.guard();
        let id = format!("{}-{due_ms}", job.id);
        let path = self.dir.join("notices").join(format!("{id}.json"));
        if path.exists() {
            return false;
        }
        let mut old: Vec<Notice> = read_all(&self.vault, &self.dir.join("notices"));
        if old.len() >= MAX_NOTICES {
            old.sort_by_key(|n| (!n.dismissed, n.at_ms));
            let _ =
                std::fs::remove_file(self.dir.join("notices").join(format!("{}.json", old[0].id)));
        }
        write(
            &self.vault,
            &path,
            &Notice {
                id,
                owner: job.owner.clone(),
                job_id: job.id.clone(),
                at_ms: now,
                due_ms,
                text,
                dismissed: false,
                snoozed_until: None,
            },
        )
        .is_ok()
    }

    pub fn settle_notice(&self, owner: &str, id: &str, snooze_until: Option<u64>) -> bool {
        let _g = self.guard();
        if !super::store::valid_id(id) {
            return false;
        }
        let path = self.dir.join("notices").join(format!("{id}.json"));
        let Some(mut n) = self
            .vault
            .read(&path)
            .ok()
            .and_then(|b| serde_json::from_slice::<Notice>(&b).ok())
            .filter(|n| n.owner == owner)
        else {
            return false;
        };
        match snooze_until {
            Some(t) => n.snoozed_until = Some(t),
            None => n.dismissed = true,
        }
        write(&self.vault, &path, &n).is_ok()
    }
}

pub struct When {
    pub at_ms: u64,
    pub every_days: u32,
    pub runs: u32,
    /// The words with the time taken out.
    pub rest: String,
}

const DAYS: [&str; 7] = [
    "sunday",
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
];

/// "5pm", "17:30", "9 am".
fn hour_minute(word: &str, next: Option<&str>) -> Option<(u32, u32, bool)> {
    let (body, suffix, ate) = match word
        .strip_suffix("am")
        .map(|b| (b, "am"))
        .or_else(|| word.strip_suffix("pm").map(|b| (b, "pm")))
    {
        Some((b, s)) => (b, Some(s), false),
        None => (
            word,
            next.filter(|n| matches!(*n, "am" | "pm")),
            next.is_some_and(|n| matches!(n, "am" | "pm")),
        ),
    };
    let (h, m) = body.split_once(':').unwrap_or((body, "0"));
    let (mut h, m): (u32, u32) = (h.parse().ok()?, m.parse().ok()?);
    if h > 23 || m > 59 || (suffix.is_some() && (h == 0 || h > 12)) {
        return None;
    }
    match suffix {
        Some("pm") if h < 12 => h += 12,
        Some("am") if h == 12 => h = 0,
        _ => {}
    }
    Some((h, m, ate))
}

#[allow(clippy::type_complexity)]
/// The time words in a request, and what is left of it. `None` when no time is named.
pub fn when(text: &str, now: u64) -> Option<When> {
    let lower = text.trim().trim_end_matches(['.', '!', '?']).to_lowercase();
    let w: Vec<&str> = lower
        .split_whitespace()
        .map(|w| w.trim_end_matches(','))
        .collect();
    let original: Vec<&str> = text
        .trim()
        .trim_end_matches(['.', '!', '?'])
        .split_whitespace()
        .collect();
    let mut used = vec![false; w.len()];
    let Local {
        year,
        month,
        day,
        weekday,
        ..
    } = clock::local(now);
    let (mut date, mut time, mut after_ms, mut every, mut runs): (
        Option<(i32, u32, u32)>,
        Option<(u32, u32)>,
        Option<u64>,
        u32,
        Option<u32>,
    ) = (None, None, None, 0, None);
    for i in 0..w.len() {
        let next = w.get(i + 1).copied().unwrap_or("");
        let after = w.get(i + 2).copied().unwrap_or("");
        let unit = |u: &str| match u.trim_end_matches('s') {
            "minute" | "min" => Some(60_000u64),
            "hour" => Some(3_600_000),
            "day" => Some(86_400_000),
            "week" => Some(7 * 86_400_000),
            _ => None,
        };
        if w[i] == "every" && matches!(next, "day" | "week" | "morning")
            || DAYS.contains(&next) && w[i] == "every"
        {
            every = if next == "day" || next == "morning" {
                1
            } else {
                7
            };
            if let Some(d) = DAYS.iter().position(|d| *d == next) {
                date = Some((year, month, day + (d as u32 + 7 - weekday) % 7));
            }
            (used[i], used[i + 1]) = (true, true);
        } else if matches!(w[i], "daily" | "weekly") {
            every = if w[i] == "daily" { 1 } else { 7 };
            used[i] = true;
        } else if matches!(w[i], "in" | "for")
            && next.parse::<u64>().is_ok()
            && unit(after).is_some()
        {
            let n: u64 = next.parse().ok().filter(|n| *n <= 1000)?;
            if w[i] == "in" {
                after_ms = Some(n * unit(after)?);
            } else {
                runs = Some(n as u32);
            }
            (used[i], used[i + 1], used[i + 2]) = (true, true, true);
        } else if w[i] == "for" && (next == "tomorrow" || next == "next" && DAYS.contains(&after)) {
            used[i] = true;
        } else if w[i] == "tomorrow" {
            date = Some((year, month, day + 1));
            used[i] = true;
        } else if w[i] == "next" && next == "week" {
            date = Some((year, month, day + 7));
            (used[i], used[i + 1]) = (true, true);
        } else if matches!(w[i], "on" | "next" | "this" | "for") && DAYS.contains(&next) {
            let d = DAYS.iter().position(|d| *d == next)? as u32;
            date = Some((year, month, day + ((d + 6 - weekday) % 7) + 1));
            (used[i], used[i + 1]) = (true, true);
        } else if w[i] == "at" {
            if let Some((h, m, ate)) = hour_minute(next, w.get(i + 2).copied()) {
                time = Some((h, m));
                (used[i], used[i + 1]) = (true, true);
                if ate {
                    used[i + 2] = true;
                }
            }
        } else if w[i] == "on" {
            let phrase = [next, after, w.get(i + 3).copied().unwrap_or("")].join(" ");
            if let Some(d) = clock::read_date(&phrase, now) {
                date = Some(d);
                used[i] = true;
                for (k, word) in w.iter().enumerate().skip(i + 1).take(3) {
                    let is_date = clock::MONTHS
                        .iter()
                        .any(|m| m.to_lowercase().starts_with(word) && word.len() >= 3)
                        || word
                            .trim_end_matches(|c: char| c.is_alphabetic())
                            .parse::<u32>()
                            .is_ok();
                    used[k] = is_date;
                    if !is_date {
                        break;
                    }
                }
            }
        }
    }
    if date.is_none() && time.is_none() && after_ms.is_none() && every == 0 {
        return None;
    }
    let (h, m) = time.unwrap_or((9, 0));
    let at_ms = match (after_ms, date) {
        (Some(d), _) => now + d,
        (None, Some((y, mo, d))) => clock::at(y, mo, d, h, m),
        (None, None) => {
            let today = clock::at(year, month, day, h, m);
            if today > now {
                today
            } else {
                clock::at(year, month, day + 1, h, m)
            }
        }
    };
    let rest = original
        .iter()
        .enumerate()
        .filter(|(i, _)| !used.get(*i).copied().unwrap_or(false))
        .map(|(_, w)| *w)
        .collect::<Vec<_>>()
        .join(" ");
    let runs = if every == 0 {
        1
    } else {
        runs.unwrap_or(if every == 1 { 30 } else { 12 })
            .clamp(1, 60)
    };
    Some(When {
        at_ms,
        every_days: every,
        runs,
        rest,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn job(dir: &Path) -> (Schedule, Job) {
        let s = Schedule::open(dir.into(), Default::default()).unwrap();
        let t = clock::at(2026, 3, 1, 9, 0);
        let j = Job {
            id: "j1".into(),
            owner: "local".into(),
            kind: Kind::Reminder,
            purpose: "p".into(),
            scope: String::new(),
            next_ms: t,
            every_days: 1,
            runs_left: 30,
            expires_ms: t + 100 * 86_400_000,
            state: State::Active,
            created_ms: t,
            memory_id: None,
            baseline: None,
            report: false,
            conversation: String::new(),
            last_ms: 0,
            last_outcome: String::new(),
        };
        s.add(&j).unwrap();
        (s, j)
    }

    #[test]
    fn missed_runs_are_skipped_and_one_due_time_notifies_once() {
        let dir = tempfile::tempdir().unwrap();
        let (s, mut j) = job(dir.path());
        let due = j.next_ms;
        let late = due + 5 * 86_400_000 + 3_600_000;
        assert!(s.notify(&j, due, late, "a".into()) && !s.notify(&j, due, late, "a".into()));
        assert!(!Schedule::open(dir.path().into(), Default::default())
            .unwrap()
            .notify(&j, due, late, "a".into()));
        j.advance(late);
        let t = clock::local(j.next_ms);
        assert_eq!((t.day, t.hour, j.runs_left), (7, 9, 29));
        // A clock set back does not bring an old time round again.
        assert!(j.next_ms > due);
    }

    #[test]
    fn time_words_are_read_and_taken_out() {
        let now = clock::at(2026, 12, 20, 10, 0);
        let show = |ms| {
            let t = clock::local(ms);
            (t.year, t.month, t.day, t.hour, t.minute)
        };
        for (said, at, every, rest) in [
            (
                "call Priya tomorrow at 5pm",
                (2026, 12, 21, 17, 0),
                0,
                "call Priya",
            ),
            (
                "the report on January 14",
                (2027, 1, 14, 9, 0),
                0,
                "the report",
            ),
            (
                "check the logs in 2 hours",
                (2026, 12, 20, 12, 0),
                0,
                "check the logs",
            ),
            (
                "stand up every day at 9:30",
                (2026, 12, 21, 9, 30),
                1,
                "stand up",
            ),
        ] {
            let w = when(said, now).unwrap();
            assert_eq!(
                (show(w.at_ms), w.every_days, w.rest.as_str()),
                (at, every, rest),
                "{said}"
            );
        }
        assert!(when("the Atlas testing deadline", now).is_none());
    }
}
