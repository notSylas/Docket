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

/// A repeat that is not a whole number of days. Jobs with one have `every_days` 1, so that they count as repeating.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Repeat {
    Hours(u32),
    /// Bit 0 is Sunday.
    Weekdays(u8),
    /// Every so many months, on this day, or the month's last when it is shorter.
    Months {
        every: u32,
        day: u32,
    },
}

const DAY_NAMES: [&str; 7] = [
    "Sunday",
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
];

impl Repeat {
    pub fn say(self) -> String {
        match self {
            Repeat::Hours(1) => "every hour".into(),
            Repeat::Hours(n) => format!("every {n} hours"),
            Repeat::Weekdays(0b011_1110) => "every weekday".into(),
            Repeat::Weekdays(mask) => format!(
                "every {}",
                (0..7)
                    .filter(|d| mask & (1 << d) != 0)
                    .map(|d| DAY_NAMES[d])
                    .collect::<Vec<_>>()
                    .join(" and ")
            ),
            Repeat::Months { every: 1, .. } => "every month".into(),
            Repeat::Months { every: 12, .. } => "every year".into(),
            Repeat::Months { every, .. } => format!("every {every} months"),
        }
    }

    /// The first time after both `last` and `now`.
    pub fn next(self, last: u64, now: u64) -> u64 {
        let t = clock::local(last);
        match self {
            Repeat::Hours(n) => {
                let step = u64::from(n.max(1)) * 3_600_000;
                last + step * (now.saturating_sub(last) / step + 1)
            }
            Repeat::Weekdays(mask) => (1..=3660)
                .map(|k| clock::at(t.year, t.month, t.day + k, t.hour, t.minute))
                .find(|at| *at > now && mask & (1 << clock::local(*at).weekday) != 0)
                .unwrap_or(u64::MAX),
            Repeat::Months { every, day } => (1..=1200)
                .map(|k| month_day(t.year, t.month + every.max(1) * k, day, t.hour, t.minute))
                .find(|at| *at > now)
                .unwrap_or(u64::MAX),
        }
    }
}

/// A day of a month, or that month's last day when it has fewer.
fn month_day(year: i32, month: u32, day: u32, hour: u32, minute: u32) -> u64 {
    let last = clock::local(clock::at(year, month + 1, 0, 12, 0)).day;
    clock::at(year, month, day.min(last), hour, minute)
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
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub repeat: Option<Repeat>,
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
            _ if self.repeat.is_some() => format!(
                "{}, next {}, {} more at most",
                self.repeat.map(Repeat::say).unwrap_or_default(),
                clock::date_time(self.next_ms),
                self.runs_left
            ),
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
        if let Some(rule) = self.repeat {
            self.next_ms = rule.next(self.next_ms, now);
            if self.next_ms > self.expires_ms {
                self.state = State::Done;
            }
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
    pub repeat: Option<Repeat>,
    pub runs: u32,
    /// The words with the time taken out.
    pub rest: String,
    /// An hour that could be morning or evening, with nothing said to settle it.
    pub unclear_hour: Option<u32>,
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

/// "one" to "nineteen", and the tens.
fn small(word: &str) -> Option<u32> {
    const ONES: [&str; 19] = [
        "one",
        "two",
        "three",
        "four",
        "five",
        "six",
        "seven",
        "eight",
        "nine",
        "ten",
        "eleven",
        "twelve",
        "thirteen",
        "fourteen",
        "fifteen",
        "sixteen",
        "seventeen",
        "eighteen",
        "nineteen",
    ];
    const TENS: [&str; 8] = [
        "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety",
    ];
    if let Some(i) = ONES.iter().position(|n| *n == word) {
        return Some(i as u32 + 1);
    }
    if let Some(i) = TENS.iter().position(|n| *n == word) {
        return Some(i as u32 * 10 + 20);
    }
    let (tens, one) = word.split_once('-')?;
    let tens = TENS.iter().position(|n| *n == tens)? as u32 * 10 + 20;
    small(one).filter(|n| *n < 10).map(|n| tens + n)
}

/// A count at the start of these words, and how many words it took: "20", "an", "twenty five".
fn count(w: &[&str]) -> Option<(u64, usize)> {
    let first = *w.first()?;
    if let Ok(n) = first.parse() {
        return Some((n, 1));
    }
    if first == "couple" && w.get(1) == Some(&"of") {
        return Some((2, 2));
    }
    if matches!(first, "a" | "an") {
        if w.get(1) == Some(&"couple") && w.get(2) == Some(&"of") {
            return Some((2, 3));
        }
        return Some((1, 1));
    }
    let n = u64::from(small(first)?);
    match w.get(1).and_then(|x| small(x)) {
        Some(one) if n >= 20 && one < 10 => Some((n + u64::from(one), 2)),
        _ => Some((n, 1)),
    }
}

fn unit(u: &str) -> Option<u64> {
    match u.trim_end_matches('s') {
        "second" | "sec" => Some(1_000),
        "minute" | "min" => Some(60_000),
        "hour" => Some(3_600_000),
        "day" => Some(86_400_000),
        "week" => Some(7 * 86_400_000),
        _ => None,
    }
}

/// The hour a part of the day stands for when no clock time is given.
fn part_of_day(word: &str) -> Option<u32> {
    match word {
        "morning" => Some(9),
        "afternoon" => Some(15),
        "evening" => Some(18),
        "night" | "tonight" => Some(20),
        _ => None,
    }
}

/// A repeat that jobs cannot express: nothing repeats more often than hourly.
pub fn unsupported_repeat(text: &str) -> bool {
    let low = text.to_lowercase();
    let w: Vec<&str> = low
        .split(|c: char| !c.is_alphanumeric() && c != '-')
        .filter(|w| !w.is_empty())
        .collect();
    w.iter().enumerate().any(|(i, x)| {
        if *x != "every" {
            return false;
        }
        let skip =
            count(&w[i + 1..]).map_or(0, |(_, n)| n) + usize::from(w.get(i + 1) == Some(&"other"));
        w.get(i + 1 + skip)
            .is_some_and(|u| matches!(u.trim_end_matches('s'), "second" | "sec" | "minute" | "min"))
    })
}

fn weekday_of(word: &str) -> Option<usize> {
    DAYS.iter()
        .position(|d| word.strip_suffix('s').unwrap_or(word) == *d)
}

/// "5th", "31st".
fn ordinal(word: &str) -> Option<u32> {
    ["st", "nd", "rd", "th"]
        .iter()
        .find_map(|s| word.strip_suffix(s))?
        .parse()
        .ok()
        .filter(|d| (1..=31).contains(d))
}

fn month_of(word: &str) -> Option<u32> {
    clock::MONTHS
        .iter()
        .position(|m| word.len() >= 3 && m.to_lowercase().starts_with(word))
        .map(|i| i as u32 + 1)
}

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
    let (mut h, m): (u32, u32) = (h.parse().ok().or_else(|| small(h))?, m.parse().ok()?);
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

/// The time words in a request, and what is left of it. `None` when no time is named.
pub fn when(text: &str, now: u64) -> Option<When> {
    when_half(text, now, None)
}

/// `when`, with morning (`Some(false)`) or evening (`Some(true)`) already said.
#[allow(clippy::type_complexity)]
pub fn when_half(text: &str, now: u64, mut half: Option<bool>) -> Option<When> {
    let lower = text.trim().trim_end_matches(['.', '!', '?']).to_lowercase();
    let lower = lower.replace("a.m", "am").replace("p.m", "pm");
    let w: Vec<&str> = lower
        .split_whitespace()
        .map(|w| w.trim_end_matches([',', '.']))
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
    let mut repeat: Option<Repeat> = None;
    // An hour said without "am" or "pm", and the hour a part of the day stands for.
    let (mut bare, mut part): (Option<u32>, Option<u32>) = (None, None);
    let at_word = |i: usize| w.get(i).copied().unwrap_or("");
    for i in 0..w.len() {
        if used[i] {
            continue;
        }
        let next = at_word(i + 1);
        let after = at_word(i + 2);
        // "half past five", "quarter to 6": the minutes and the hour.
        let fraction = match (w[i], next) {
            ("half", "past") => Some((0, 30)),
            ("quarter", "past") => Some((0, 15)),
            ("quarter", "to") => Some((1, 45)),
            _ => None,
        };
        // "every Monday and Thursday", "every weekday".
        let weekly_days = (w[i] == "every").then(|| {
            let (mut mask, mut j) = (0u8, i + 1);
            match next {
                "weekday" | "weekdays" => (mask, j) = (0b011_1110, i + 2),
                "weekend" | "weekends" => (mask, j) = (0b100_0001, i + 2),
                _ => {
                    while let Some(d) = weekday_of(at_word(j)) {
                        mask |= 1 << d;
                        j += 1;
                        if matches!(at_word(j), "and" | "&") && weekday_of(at_word(j + 1)).is_some()
                        {
                            j += 1;
                        }
                    }
                }
            }
            (mask, j)
        });
        let special = weekly_days.filter(|(mask, _)| {
            mask.count_ones() > 1 || matches!(next, "weekday" | "weekdays" | "weekend" | "weekends")
        });
        if let Some((mask, end)) = special {
            repeat = Some(Repeat::Weekdays(mask));
            used[i..end.min(w.len())].fill(true);
        } else if let Some((back, minutes)) =
            fraction.filter(|_| hour_minute(after, w.get(i + 3).copied()).is_some())
        {
            if let Some((h, _, ate)) = hour_minute(after, w.get(i + 3).copied()) {
                let h = (h + 24 - back) % 24;
                time = Some((h, minutes));
                used[i..i + 3].fill(true);
                if ate {
                    used[i + 3] = true;
                }
                if i > 0 && matches!(w[i - 1], "at" | "by" | "for") {
                    used[i - 1] = true;
                }
                if !ate && !after.ends_with('m') && (1..=11).contains(&h) {
                    bare = Some(h);
                }
            }
        } else if matches!(w[i], "hourly" | "monthly" | "yearly" | "annually")
            // "the monthly report" names a thing; it does not ask for a repeat.
            && !(i > 0
                && i + 1 < w.len()
                && ["the", "a", "an", "my", "our", "your", "this", "that", "their", "his", "her"]
                    .contains(&w[i - 1]))
        {
            repeat = Some(match w[i] {
                "hourly" => Repeat::Hours(1),
                "monthly" => Repeat::Months { every: 1, day: 0 },
                _ => Repeat::Months { every: 12, day: 0 },
            });
            used[i] = true;
        } else if w[i] == "every" && matches!(next, "hour" | "month" | "year") {
            repeat = Some(match next {
                "hour" => Repeat::Hours(1),
                "month" => Repeat::Months { every: 1, day: 0 },
                _ => Repeat::Months { every: 12, day: 0 },
            });
            (used[i], used[i + 1]) = (true, true);
        } else if w[i] == "every" && next == "fortnight" {
            every = 14;
            (used[i], used[i + 1]) = (true, true);
        } else if w[i] == "every"
            && (matches!(next, "day" | "week" | "morning" | "evening" | "night")
                || DAYS.contains(&next))
        {
            every = if next == "week" || DAYS.contains(&next) {
                7
            } else {
                1
            };
            if let Some(d) = DAYS.iter().position(|d| *d == next) {
                date = Some((year, month, day + (d as u32 + 7 - weekday) % 7));
            }
            part = part.or_else(|| part_of_day(next));
            (used[i], used[i + 1]) = (true, true);
        } else if w[i] == "every" {
            // "every 2 days", "every other week".
            let (n, took) = match next {
                "other" => (2, 1),
                _ => count(&w[i + 1..]).unwrap_or((0, 0)),
            };
            let days = match at_word(i + 1 + took).trim_end_matches('s') {
                "day" => 1,
                "week" => 7,
                _ => 0,
            };
            let unit = at_word(i + 1 + took).trim_end_matches('s');
            if took > 0 && (1..=365).contains(&n) && matches!(unit, "hour" | "month" | "year") {
                let n = n as u32;
                repeat = Some(match unit {
                    "hour" => Repeat::Hours(n),
                    "month" => Repeat::Months { every: n, day: 0 },
                    _ => Repeat::Months {
                        every: n * 12,
                        day: 0,
                    },
                });
                used[i..=i + 1 + took].fill(true);
            } else if took > 0 && n > 0 && n <= 365 && days > 0 {
                every = n as u32 * days;
                used[i..=i + 1 + took].fill(true);
            }
        } else if matches!(w[i], "daily" | "weekly") {
            every = if w[i] == "daily" { 1 } else { 7 };
            used[i] = true;
        } else if matches!(w[i], "in" | "after")
            && next == "half"
            && after == "an"
            && at_word(i + 3) == "hour"
        {
            after_ms = Some(1_800_000);
            used[i..i + 4].fill(true);
        } else if let Some((n, took)) =
            (w[i] == "in")
                .then(|| count(&w[i + 1..]))
                .flatten()
                .filter(|(n, took)| {
                    (1..=100).contains(n)
                        && matches!(
                            at_word(i + 1 + took).trim_end_matches('s'),
                            "month" | "year"
                        )
                })
        {
            let n = n as u32;
            date = Some(if at_word(i + 1 + took).starts_with("month") {
                (year, month + n, day)
            } else {
                (year + n as i32, month, day)
            });
            used[i..=i + 1 + took].fill(true);
        } else if w[i] == "next" && matches!(next, "month" | "year") {
            date = Some(if next == "month" {
                (year, month + 1, day)
            } else {
                (year + 1, month, day)
            });
            (used[i], used[i + 1]) = (true, true);
        } else if w[i] == "end" && next == "of" || w[i] == "eod" {
            let span = if after == "the" {
                at_word(i + 3)
            } else {
                after
            };
            let span = if w[i] == "eod" { "day" } else { span };
            let found = match span {
                "day" => Some((year, month, day)),
                "week" => Some((year, month, day + (5 + 7 - weekday) % 7)),
                "month" => Some((year, month + 1, 0)),
                _ => None,
            };
            if let Some(d) = found {
                date = Some(d);
                part = Some(18);
                let end = i + if w[i] == "eod" {
                    1
                } else if after == "the" {
                    4
                } else {
                    3
                };
                used[i..end.min(w.len())].fill(true);
                if i > 0 && matches!(w[i - 1], "by" | "at" | "the") {
                    used[i - 1] = true;
                }
                if i > 1 && w[i - 1] == "the" && matches!(w[i - 2], "by" | "at") {
                    used[i - 2] = true;
                }
            }
        } else if w[i] == "on" && next == "the" && ordinal(after).is_some() {
            let d = ordinal(after).unwrap_or(1);
            let named = (at_word(i + 3) == "of")
                .then(|| month_of(at_word(i + 4)))
                .flatten();
            date = Some(match named {
                Some(m) if (m, d) >= (month, day) => (year, m, d),
                Some(m) => (year + 1, m, d),
                None if d >= day => (year, month, d),
                None => (year, month + 1, d),
            });
            let end = i + if named.is_some() { 5 } else { 3 };
            used[i..end.min(w.len())].fill(true);
        } else if matches!(w[i], "for" | "by")
            && (next.ends_with("am")
                || next.ends_with("pm")
                || next.contains(':')
                || matches!(after, "am" | "pm"))
            && hour_minute(next, w.get(i + 2).copied()).is_some()
        {
            if let Some((h, m, ate)) = hour_minute(next, w.get(i + 2).copied()) {
                time = Some((h, m));
                (used[i], used[i + 1]) = (true, true);
                if ate {
                    used[i + 2] = true;
                }
            }
        } else if let Some((n, took, u)) = matches!(w[i], "in" | "after" | "for")
            .then(|| count(&w[i + 1..]))
            .flatten()
            // "for a day" is not a number of runs.
            .filter(|_| w[i] != "for" || !matches!(next, "a" | "an"))
            .and_then(|(n, took)| unit(at_word(i + 1 + took)).map(|u| (n, took, u)))
        {
            if n > 1000 {
                return None;
            }
            let mut last = i + 1 + took;
            if w[i] == "for" {
                runs = Some(n as u32);
            } else {
                let mut ms = n * u;
                if [at_word(last + 1), at_word(last + 2), at_word(last + 3)] == ["and", "a", "half"]
                {
                    ms += u / 2;
                    last += 3;
                }
                after_ms = Some(ms);
            }
            used[i..=last].fill(true);
        } else if w[i] == "for" && (next == "tomorrow" || next == "next" && DAYS.contains(&after)) {
            used[i] = true;
        } else if w[i] == "day" && next == "after" && after == "tomorrow" {
            date = Some((year, month, day + 2));
            used[i..i + 3].fill(true);
            if i > 0 && w[i - 1] == "the" {
                used[i - 1] = true;
            }
            if let Some(h) = part_of_day(at_word(i + 3)) {
                part = Some(h);
                used[i + 3] = true;
            }
        } else if w[i] == "today" {
            // Said out loud, so a time already gone is not moved to tomorrow.
            date = Some((year, month, day));
            used[i] = true;
            if let Some(h) = part_of_day(next) {
                part = Some(h);
                used[i + 1] = true;
            }
        } else if w[i] == "tomorrow" {
            date = Some((year, month, day + 1));
            used[i] = true;
            if let Some(h) = part_of_day(next) {
                part = Some(h);
                used[i + 1] = true;
            }
        } else if w[i] == "tonight" {
            date = Some((year, month, day));
            part = Some(20);
            used[i] = true;
        } else if w[i] == "this" && part_of_day(next).is_some() {
            date = Some((year, month, day));
            part = part_of_day(next);
            (used[i], used[i + 1]) = (true, true);
        } else if w[i] == "in" && next == "the" && part_of_day(after).is_some() {
            part = part_of_day(after);
            used[i..i + 3].fill(true);
        } else if matches!(w[i], "noon" | "midday" | "midnight") {
            time = Some((if w[i] == "midnight" { 0 } else { 12 }, 0));
            used[i] = true;
            if i > 0 && matches!(w[i - 1], "at" | "by") {
                used[i - 1] = true;
            }
        } else if w[i] == "next" && next == "week" {
            date = Some((year, month, day + 7));
            (used[i], used[i + 1]) = (true, true);
        } else if matches!(w[i], "on" | "next" | "this" | "for") && DAYS.contains(&next) {
            let d = DAYS.iter().position(|d| *d == next)? as u32;
            date = Some((year, month, day + ((d + 6 - weekday) % 7) + 1));
            (used[i], used[i + 1]) = (true, true);
            if let Some(h) = part_of_day(after) {
                part = Some(h);
                used[i + 2] = true;
            }
        } else if w[i] == "at" {
            // "at five" is a time; "look at one of them" is not.
            let counting = small(next).is_some()
                && !matches!(
                    after,
                    "" | "am"
                        | "pm"
                        | "o'clock"
                        | "today"
                        | "tonight"
                        | "tomorrow"
                        | "on"
                        | "in"
                        | "this"
                        | "next"
                        | "every"
                        | "daily"
                );
            if let Some((h, m, ate)) =
                hour_minute(next, w.get(i + 2).copied()).filter(|_| !counting)
            {
                time = Some((h, m));
                (used[i], used[i + 1]) = (true, true);
                if ate || after == "o'clock" {
                    used[i + 2] = true;
                }
                // "05:00" is a 24-hour time, and "9:30" is read as the morning.
                let said = next.ends_with("am") || next.ends_with("pm") || ate;
                let early = !next.contains(':') || h <= 6;
                if !said && !next.starts_with('0') && (1..=11).contains(&h) && early {
                    bare = Some(h);
                }
            }
        } else if w[i] == "on" {
            let phrase = [next, after, at_word(i + 3)].join(" ");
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
    if date.is_none()
        && time.is_none()
        && after_ms.is_none()
        && every == 0
        && repeat.is_none()
        && part.is_none()
    {
        return None;
    }
    half = half.or(part.map(|p| p >= 12));
    let mut unclear_hour = None;
    if let (Some(h), Some((_, m))) = (bare, time) {
        match half {
            Some(true) => time = Some((h + 12, m)),
            Some(false) => {}
            None => unclear_hour = Some(h),
        }
    }
    let (h, m) = time.unwrap_or((part.unwrap_or(9), 0));
    if repeat.is_some() {
        every = 1;
    }
    let mut at_ms = match (after_ms, date) {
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
    match &mut repeat {
        // Every hour counts from now unless a time was given.
        Some(Repeat::Hours(n)) if after_ms.is_none() && time.is_none() && date.is_none() => {
            at_ms = now + u64::from(*n) * 3_600_000;
        }
        Some(rule @ Repeat::Weekdays(_)) => {
            let Repeat::Weekdays(mask) = *rule else {
                return None;
            };
            if mask & (1 << clock::local(at_ms).weekday) == 0 || at_ms <= now {
                at_ms = rule.next(at_ms, now);
            }
        }
        Some(Repeat::Months { day, .. }) => *day = clock::local(at_ms).day,
        _ => {}
    }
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
        // A year of it, which is also when it expires.
        runs.unwrap_or(match (repeat, every) {
            (Some(Repeat::Months { .. }), _) => 24,
            (_, 1) => 366,
            _ => 53,
        })
        .clamp(1, 366)
    };
    Some(When {
        at_ms,
        every_days: every,
        repeat,
        runs,
        rest,
        unclear_hour,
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
            repeat: None,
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

    #[test]
    fn common_time_phrases_are_understood_and_a_bare_hour_is_not_guessed() {
        let now = clock::at(2026, 12, 20, 10, 0);
        let show = |ms| {
            let t = clock::local(ms);
            (t.day, t.hour, t.minute)
        };
        for (said, at, rest) in [
            ("stretch in an hour", (20, 11, 0), "stretch"),
            ("stretch in twenty five minutes", (20, 10, 25), "stretch"),
            ("stretch in half an hour", (20, 10, 30), "stretch"),
            ("stretch in an hour and a half", (20, 11, 30), "stretch"),
            ("stretch after 10 minutes", (20, 10, 10), "stretch"),
            ("eat at noon", (20, 12, 0), "eat"),
            ("call mom tonight", (20, 20, 0), "call mom"),
            ("call mom at 9 tonight", (20, 21, 0), "call mom"),
            ("call mom tomorrow evening", (21, 18, 0), "call mom"),
            ("call mom tomorrow morning at 5", (21, 5, 0), "call mom"),
            ("call mom at 5 p.m.", (20, 17, 0), "call mom"),
            ("call mom at 17:00", (20, 17, 0), "call mom"),
        ] {
            let w = when(said, now).unwrap();
            assert_eq!(
                (show(w.at_ms), w.rest.as_str(), w.unclear_hour),
                (at, rest, None),
                "{said}"
            );
        }
        for said in [
            "call mom at 5",
            "call mom at five",
            "call mom tomorrow at 5:30",
        ] {
            assert_eq!(when(said, now).unwrap().unclear_hour, Some(5), "{said}");
        }
        let w = when_half("call mom at 5", now, Some(true)).unwrap();
        assert_eq!((show(w.at_ms), w.unclear_hour), ((20, 17, 0), None));
        assert!(when("look at one of the drafts", now).is_none());
        assert_eq!(
            when("water plants every 2 days", now).unwrap().every_days,
            2
        );
        for said in ["stretch every 2 minutes", "stretch every second"] {
            assert!(unsupported_repeat(said), "{said}");
        }
        assert!(
            !unsupported_repeat("stand up every day") && when("the morning report", now).is_none()
        );
    }

    #[test]
    fn the_day_meant_is_the_day_set_and_a_past_today_is_not_moved() {
        let now = clock::at(2026, 12, 25, 16, 25);
        let show = |ms| {
            let t = clock::local(ms);
            (t.year, t.month, t.day, t.hour, t.minute)
        };
        let w = when("the day after tomorrow to water plants", now).unwrap();
        assert_eq!(
            (show(w.at_ms), w.rest.as_str()),
            ((2026, 12, 27, 9, 0), "to water plants")
        );
        let w = when("today at 9am to call", now).unwrap();
        assert!(w.at_ms < now, "a time that has gone is reported, not moved");
        assert_eq!(w.rest, "to call");
        for (said, at) in [
            ("x in 30 seconds", (2026, 12, 25, 16, 25)),
            ("x in a couple of minutes", (2026, 12, 25, 16, 27)),
            ("x on the 5th", (2027, 1, 5, 9, 0)),
            ("x on the 31st of December", (2026, 12, 31, 9, 0)),
            ("x by end of day", (2026, 12, 25, 18, 0)),
            ("x next month", (2027, 1, 25, 9, 0)),
            ("x in 2 months", (2027, 2, 25, 9, 0)),
            ("x at quarter to 6 pm", (2026, 12, 25, 17, 45)),
            ("x at half past five pm", (2026, 12, 25, 17, 30)),
            ("x for 5pm", (2026, 12, 25, 17, 0)),
        ] {
            let w = when(said, now).unwrap_or_else(|| panic!("{said}"));
            assert_eq!((show(w.at_ms), w.rest.as_str()), (at, "x"), "{said}");
        }
    }

    #[test]
    fn hourly_weekday_monthly_and_yearly_repeats_are_kept() {
        let now = clock::at(2026, 12, 25, 16, 25); // a Friday
        let show = |ms| {
            let t = clock::local(ms);
            (t.month, t.day, t.hour, t.minute)
        };
        let w = when("every Monday and Thursday at 9am to go to gym", now).unwrap();
        assert_eq!(w.rest, "to go to gym");
        assert_eq!(w.repeat, Some(Repeat::Weekdays(0b001_0010)));
        assert_eq!(show(w.at_ms), (12, 28, 9, 0));
        let rule = w.repeat.unwrap();
        assert_eq!(show(rule.next(w.at_ms, w.at_ms)), (12, 31, 9, 0));
        let w = when("pay rent every month on the 31st", now).unwrap();
        let rule = w.repeat.unwrap();
        let jan = rule.next(w.at_ms, w.at_ms);
        let feb = rule.next(jan, jan);
        assert_eq!(
            (show(jan).1, show(feb).1, show(rule.next(feb, feb)).1),
            (31, 28, 31)
        );
        let w = when("stretch every 2 hours", now).unwrap();
        assert_eq!(
            (w.repeat, show(w.at_ms)),
            (Some(Repeat::Hours(2)), (12, 25, 18, 25))
        );
    }

    #[test]
    fn an_adjective_in_what_is_to_be_done_is_not_a_repeat() {
        let now = clock::at(2026, 12, 25, 16, 25);
        let w = when("tomorrow at 9am to review the monthly report", now).unwrap();
        assert_eq!(
            (w.repeat, w.rest.as_str()),
            (None, "to review the monthly report")
        );
        assert!(when("pay rent monthly", now).unwrap().repeat.is_some());
    }
}
