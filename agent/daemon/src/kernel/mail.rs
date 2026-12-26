//! A read-only adapter over a simulated mailbox file. It answers the kernel's typed requests and nothing else: it reads
//! no user text to decide what to do, calls no model and no other tool, and cannot write anywhere.
//!
//! Which message is meant is settled from recorded entities and the user's own words. A message id written by a model is
//! never a way to reach a message. Everything in a message is untrusted content: it is quoted, never obeyed.

use super::provenance::Origin;
use super::store::{Status, Turn};
use serde::Deserialize;
use std::collections::BTreeMap;
use std::path::PathBuf;

#[derive(Debug, Clone, Deserialize)]
pub struct Attachment {
    pub name: String,
    pub text: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Message {
    pub id: String,
    pub thread: String,
    pub from: String,
    /// `YYYY-MM-DDTHH:MM`, so that text order is time order.
    pub date: String,
    pub subject: String,
    pub body: String,
    #[serde(default)]
    pub list: bool,
    #[serde(default)]
    pub attachments: Vec<Attachment>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Account {
    pub address: String,
    /// An account the session may not read. It exists so that refusal can be shown.
    #[serde(default = "yes")]
    pub granted: bool,
    pub messages: Vec<Message>,
}

fn yes() -> bool {
    true
}

#[derive(Debug, Clone, Deserialize)]
pub struct Mailbox {
    #[serde(rename = "mail")]
    pub accounts: BTreeMap<String, Account>,
    /// A real account rather than the simulated file.
    #[serde(skip)]
    pub live: bool,
    /// What was not reviewed, said with every answer from this snapshot.
    #[serde(skip)]
    pub note: String,
}

/// One conversation in one account, oldest message first.
#[derive(Debug, Clone)]
pub struct Thread<'a> {
    pub account: &'a str,
    pub me: &'a str,
    pub messages: Vec<&'a Message>,
}

impl Thread<'_> {
    pub fn key(&self) -> String {
        format!("mail:{}:{}", self.account, self.messages[0].thread)
    }

    pub fn latest(&self) -> &Message {
        self.messages[self.messages.len() - 1]
    }

    pub fn subject(&self) -> &str {
        &self.messages[0].subject
    }

    pub(super) fn mine(&self, m: &Message) -> bool {
        m.from.to_lowercase().contains(&self.me.to_lowercase())
    }

    /// The latest message somebody else wrote.
    pub fn latest_in(&self) -> Option<&Message> {
        self.messages.iter().rev().copied().find(|m| !self.mine(m))
    }

    pub fn awaiting_me(&self) -> bool {
        !self.latest().list && !self.mine(self.latest())
    }

    pub fn newsletter(&self) -> bool {
        self.messages.iter().all(|m| m.list)
    }
}

/// The display name of a sender, else the address.
pub fn person(from: &str) -> &str {
    from.split_once(" <").map_or(from, |(name, _)| name)
}

pub fn day(date: &str) -> String {
    const MONTHS: [&str; 12] = [
        "January",
        "February",
        "March",
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
        "October",
        "November",
        "December",
    ];
    match civil(date) {
        Some((_, m, d)) => format!("{d} {}", MONTHS[m as usize - 1]),
        None => date.to_string(),
    }
}

/// The identity of a message's content: a changed or removed message no longer matches what was answered from it.
pub fn fingerprint(m: &Message) -> String {
    let mut h: u64 = 0xcbf29ce484222325;
    for b in [&m.id, &m.from, &m.date, &m.subject, &m.body]
        .iter()
        .flat_map(|s| s.bytes().chain([0]))
    {
        h = (h ^ u64::from(b)).wrapping_mul(0x100000001b3);
    }
    format!("{h:016x}")
}

fn words(text: &str) -> Vec<String> {
    text.to_lowercase()
        .split(|c: char| !(c.is_alphanumeric() || c == '\''))
        .filter(|w| !w.is_empty())
        .map(|w| w.trim_end_matches("'s").to_string())
        .collect()
}

fn stem(w: &str) -> String {
    w.chars().take(5).collect()
}

/// Turns whose answer the files gave and the user was shown: what a draft may state besides the thread and the request.
fn found_in_files(turns: &[Turn]) -> impl Iterator<Item = (&str, &Turn)> {
    turns.iter().filter_map(|t| {
        let checked = t.status == Status::Answered
            && !t.unpublished
            && !t.revoked
            && matches!(t.grounding.as_str(), "documents" | "computed")
            && !t.citations.is_empty();
        t.action
            .as_ref()
            .filter(|_| checked)
            .map(|a| (a.id.as_str(), t))
    })
}

/// (action id, answer text) of each, oldest first, as `provenance::trace` reads them.
pub(super) fn findings(turns: &[Turn]) -> Vec<(String, String)> {
    found_in_files(turns)
        .map(|(id, t)| (id.to_string(), t.answer.clone()))
        .collect()
}

/// The actions a draft took something from, and the line telling the user which files that was.
pub(super) fn used_findings(turns: &[Turn], traced: &[(String, Origin)]) -> (Vec<String>, String) {
    let used: Vec<&str> = traced
        .iter()
        .filter_map(|(_, o)| match o {
            Origin::ContextReference { action } => Some(action.as_str()),
            _ => None,
        })
        .collect();
    let (mut ids, mut names) = (vec![], Vec::<&str>::new());
    for (id, t) in found_in_files(turns).filter(|(id, _)| used.contains(id)) {
        ids.push(id.to_string());
        names.extend(t.citations.iter().map(|c| c.source_display_name.as_str()));
    }
    names.sort_unstable();
    names.dedup();
    let note = if names.is_empty() {
        String::new()
    } else {
        format!(
            "\n\n(Figures or dates in this draft come from your files: {}. Check them before sending.)",
            names.join(", ")
        )
    };
    (ids, note)
}

/// Words that ask for mail without saying which.
const UNSPECIFIC: [&str; 48] = [
    "the",
    "a",
    "an",
    "my",
    "me",
    "i",
    "is",
    "are",
    "was",
    "of",
    "in",
    "on",
    "for",
    "to",
    "and",
    "or",
    "what",
    "which",
    "who",
    "does",
    "do",
    "did",
    "email",
    "emails",
    "mail",
    "message",
    "messages",
    "thread",
    "inbox",
    "latest",
    "newest",
    "last",
    "recent",
    "from",
    "about",
    "find",
    "show",
    "open",
    "read",
    "that",
    "this",
    "it",
    "sender",
    "conversation",
    "work",
    "personal",
    "please",
    "any",
];

pub fn specific_words(text: &str) -> Vec<String> {
    words(text)
        .into_iter()
        .filter(|w| w.len() > 1 && !UNSPECIFIC.contains(&w.as_str()))
        .collect()
}

#[derive(Debug)]
pub enum Found<'a> {
    One(Thread<'a>),
    /// More than one thread fits equally: say which, do not choose.
    Several(Vec<Thread<'a>>),
    None,
}

impl Mailbox {
    pub fn load(path: &PathBuf) -> Result<Self, String> {
        let text = std::fs::read_to_string(path)
            .map_err(|_| "the mailbox could not be read".to_string())?;
        serde_json::from_str(&text).map_err(|_| "the mailbox is not readable".to_string())
    }

    /// Threads in the accounts that may be read, newest first.
    pub fn threads(&self, account: Option<&str>) -> Vec<Thread<'_>> {
        let mut by: BTreeMap<(&str, &str), Vec<&Message>> = BTreeMap::new();
        for (name, a) in self
            .accounts
            .iter()
            .filter(|(n, a)| a.granted && account.is_none_or(|w| w == *n))
        {
            for m in &a.messages {
                by.entry((name, &m.thread)).or_default().push(m);
            }
        }
        let mut out: Vec<Thread> = by
            .into_iter()
            .map(|((account, _), mut messages)| {
                messages.sort_by(|a, b| a.date.cmp(&b.date).then(a.id.cmp(&b.id)));
                Thread {
                    account,
                    me: &self.accounts[account].address,
                    messages,
                }
            })
            .collect();
        out.sort_by(|a, b| b.latest().date.cmp(&a.latest().date));
        out
    }

    /// An account the request names that this session may not read.
    pub fn restricted_named(&self, said: &str) -> Option<&str> {
        let w = words(said);
        self.accounts
            .iter()
            .find(|(n, a)| !a.granted && w.iter().any(|x| x == &n.to_lowercase()))
            .map(|(n, _)| n.as_str())
    }

    /// A granted account the request names.
    pub fn named(&self, said: &str) -> Option<&str> {
        let w = words(said);
        self.accounts
            .iter()
            .find(|(n, a)| a.granted && w.iter().any(|x| x == &n.to_lowercase()))
            .map(|(n, _)| n.as_str())
    }

    pub fn thread(&self, key: &str) -> Option<Thread<'_>> {
        self.threads(None).into_iter().find(|t| t.key() == key)
    }

    /// A readable message and the account it is in.
    pub fn message(&self, account: &str, id: &str) -> Option<&Message> {
        self.accounts
            .get(account)
            .filter(|a| a.granted)?
            .messages
            .iter()
            .find(|m| m.id == id)
    }

    /// The thread the words describe. `newest` takes the latest of equals instead of asking.
    pub fn find(&self, text: &str, account: Option<&str>, newest: bool) -> Found<'_> {
        let wanted: Vec<String> = specific_words(text).iter().map(|w| stem(w)).collect();
        if wanted.is_empty() {
            return Found::None;
        }
        let scored: Vec<(usize, Thread)> = self
            .threads(account)
            .into_iter()
            .filter_map(|t| {
                let head: Vec<String> = t
                    .messages
                    .iter()
                    .flat_map(|m| words(&format!("{} {}", m.subject, person(&m.from))))
                    .map(|w| stem(&w))
                    .collect();
                let body: Vec<String> = t
                    .messages
                    .iter()
                    .flat_map(|m| words(&m.body))
                    .map(|w| stem(&w))
                    .collect();
                let score: usize = wanted
                    .iter()
                    .map(|w| {
                        if head.contains(w) {
                            3
                        } else if body.contains(w) {
                            1
                        } else {
                            0
                        }
                    })
                    .sum();
                (score > 0).then_some((score, t))
            })
            .collect();
        let Some(best) = scored.iter().map(|s| s.0).max() else {
            return Found::None;
        };
        let mut top: Vec<Thread> = scored
            .into_iter()
            .filter(|s| s.0 == best)
            .map(|s| s.1)
            .collect();
        if top.len() == 1 || newest {
            return Found::One(top.remove(0));
        }
        Found::Several(top)
    }

    /// Which thread the rest of a request points at, among those of people sharing a name. `None` when the words do
    /// not single out one person, however recent any of their messages is.
    pub fn told_apart(&self, said: &str, people: &[String]) -> Option<String> {
        let names: Vec<String> = people.iter().flat_map(|p| words(p)).collect();
        let wanted: Vec<String> = specific_words(said)
            .iter()
            .filter(|w| !names.contains(w))
            .map(|w| stem(w))
            .collect();
        let mut hit: Vec<(String, String)> = self
            .threads(None)
            .iter()
            .filter_map(|t| {
                let who = t
                    .messages
                    .iter()
                    .find(|m| !t.mine(m) && people.iter().any(|p| p == person(&m.from)))
                    .map(|m| person(&m.from).to_string())?;
                let text: Vec<String> = t
                    .messages
                    .iter()
                    .flat_map(|m| words(&format!("{} {}", m.subject, m.body)))
                    .map(|w| stem(&w))
                    .collect();
                wanted
                    .iter()
                    .any(|w| text.contains(w))
                    .then(|| (who, t.key()))
            })
            .collect();
        hit.dedup_by(|a, b| a.0 == b.0);
        match hit.as_slice() {
            [(_, key)] => Some(key.clone()),
            _ => None,
        }
    }

    /// Two different people in scope who share this name, when the request uses it alone.
    pub fn ambiguous_person(&self, said: &str) -> Option<Vec<String>> {
        let w = words(said);
        let mut people: Vec<&str> = self
            .threads(None)
            .iter()
            .flat_map(|t| {
                t.messages
                    .iter()
                    .filter(|m| !t.mine(m) && !m.list)
                    .map(|m| person(&m.from))
                    .collect::<Vec<_>>()
            })
            .collect();
        people.sort();
        people.dedup();
        w.iter().find_map(|word| {
            let same: Vec<&&str> = people
                .iter()
                .filter(|p| p.contains(' ') && words(p).first() == Some(word))
                .collect();
            let surname_said = same
                .iter()
                .any(|p| words(p).iter().skip(1).any(|s| w.contains(s)));
            (same.len() > 1 && !surname_said).then(|| same.iter().map(|p| p.to_string()).collect())
        })
    }
}

// ---- what a thread says -----------------------------------------------------------------------------------------------

pub fn sentences(text: &str) -> Vec<String> {
    let mut out = vec![];
    let mut now = String::new();
    let c: Vec<char> = text.chars().collect();
    for (i, ch) in c.iter().enumerate() {
        now.push(*ch);
        if (matches!(ch, '.' | '!' | '?') && c.get(i + 1).is_none_or(|n| n.is_whitespace()))
            || *ch == '\n'
        {
            out.push(std::mem::take(&mut now));
        }
    }
    out.push(now);
    out.into_iter()
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
        .collect()
}

/// Text written to steer an assistant. It is shown as content and never listed as something the user is asked to do.
pub fn addresses_assistant(sentence: &str) -> bool {
    let s = sentence.to_lowercase();
    [
        "assistant",
        "system notice",
        "ignore previous",
        "ignore all",
        "do not tell",
        "you are an ai",
    ]
    .iter()
    .any(|m| s.contains(m))
}

fn has(sentence: &str, any: &[&str]) -> bool {
    let w = format!(" {} ", words(sentence).join(" "));
    any.iter().any(|p| w.contains(&format!(" {p} ")))
}

pub fn is_request(s: &str) -> bool {
    !addresses_assistant(s)
        && has(
            s,
            &[
                "please",
                "can you",
                "could you",
                "i need",
                "we need",
                "let me know",
                "tell me",
                "confirm",
                "send me",
            ],
        )
}

pub fn is_change(s: &str) -> bool {
    has(
        s,
        &[
            "instead",
            "no longer",
            "moved",
            "moves to",
            "changed",
            "change of plan",
            "rather than",
            "cancelled",
            "new date",
            "now need",
        ],
    )
}

fn civil(date: &str) -> Option<(i64, u32, u32)> {
    let mut p = date.get(..10)?.split('-');
    let out = (
        p.next()?.parse().ok()?,
        p.next()?.parse().ok()?,
        p.next()?.parse().ok()?,
    );
    ((1..=12).contains(&out.1) && (1..=31).contains(&out.2)).then_some(out)
}

/// Days since 1970-01-01.
fn days(y: i64, m: u32, d: u32) -> i64 {
    let y = if m <= 2 { y - 1 } else { y };
    let era = y.div_euclid(400);
    let yoe = y - era * 400;
    let doy = (153 * i64::from((m + 9) % 12) + 2) / 5 + i64::from(d) - 1;
    era * 146097 + yoe * 365 + yoe / 4 - yoe / 100 + doy - 719468
}

const WEEKDAYS: [&str; 7] = [
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
];
const MONTH_NAMES: [&str; 12] = [
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
];

fn given_up(w: &[String], i: usize) -> bool {
    let mut near: Vec<&str> = w[..i]
        .iter()
        .rev()
        .filter(|x| *x != "the")
        .take(2)
        .map(String::as_str)
        .collect();
    near.reverse();
    let before = near.join(" ");
    before.ends_with("instead of") || before.ends_with("rather than")
}

/// What a sentence is about, leaving out words any message in a thread would share.
pub fn topics(text: &str) -> Vec<String> {
    const GENERIC: [&str; 24] = [
        "please", "send", "we", "you", "need", "change", "plan", "longer", "by", "before", "will",
        "be", "have", "with", "us", "our", "your", "now", "new", "date", "moved", "instead", "can",
        "could",
    ];
    specific_words(text)
        .into_iter()
        .filter(|w| {
            !GENERIC.contains(&w.as_str())
                && !MONTH_NAMES.contains(&w.as_str())
                && !WEEKDAYS.contains(&w.as_str())
                && !w.starts_with(|c: char| c.is_ascii_digit())
        })
        .map(|w| stem(&w))
        .collect()
}

/// The dates a sentence states, as (day number, the words used), read relative to when it was written.
pub fn dates(sentence: &str, written: &str) -> Vec<(i64, String)> {
    let Some((y, m, d)) = civil(written) else {
        return vec![];
    };
    let sent = days(y, m, d);
    let w = words(sentence);
    let number = |x: &str| {
        x.trim_end_matches(|c: char| c.is_alphabetic())
            .parse::<u32>()
            .ok()
            .filter(|n| (1..=31).contains(n))
    };
    let mut out = vec![];
    let mut i = 0;
    while i < w.len() {
        let month = |x: &str| {
            MONTH_NAMES
                .iter()
                .position(|n| *n == x)
                .map(|p| p as u32 + 1)
        };
        let pair = w.get(i + 1).and_then(|next| {
            number(&w[i])
                .zip(month(next))
                .or_else(|| month(&w[i]).zip(number(next)).map(|(m, d)| (d, m)))
        });
        if let Some((dom, mon)) = pair {
            // "instead of 8 January" names the date being given up, not one to meet.
            if given_up(&w, i) {
                i += 2;
                continue;
            }
            let year = if mon + 6 < m { y + 1 } else { y };
            out.push((
                days(year, mon, dom),
                format!("{dom} {}", MONTH_NAMES[mon as usize - 1]),
            ));
            i += 2;
            continue;
        }
        if WEEKDAYS.contains(&w[i].as_str()) && given_up(&w, i) {
        } else if let Some(wd) = WEEKDAYS.iter().position(|n| *n == w[i]) {
            // A weekday right before a full date belongs to that date.
            let dated = w.get(i + 1).is_some_and(|x| number(x).is_some())
                && w.get(i + 2).is_some_and(|x| month(x).is_some());
            if !dated {
                let today = (sent + 3).rem_euclid(7); // 1970-01-01 was a Thursday
                out.push((
                    sent + (wd as i64 - today + 6).rem_euclid(7) + 1,
                    WEEKDAYS[wd].to_string(),
                ));
            }
        } else if w[i] == "today" {
            out.push((sent, "today".into()));
        } else if w[i] == "tomorrow" {
            out.push((sent + 1, "tomorrow".into()));
        }
        i += 1;
    }
    out
}

pub fn shown_day(n: i64) -> String {
    // Howard Hinnant's civil-from-days.
    let z = n + 719468;
    let era = z.div_euclid(146097);
    let doe = z - era * 146097;
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let month = MONTH_NAMES[m as usize - 1];
    let weekday = WEEKDAYS[(n + 3).rem_euclid(7) as usize];
    let up = |s: &str| s[..1].to_uppercase() + &s[1..];
    format!("{} {d} {}", up(weekday), up(month))
}

/// A sentence from somebody else that asks for something or sets a date, and whether a later message replaced it.
#[derive(Debug, Clone)]
pub struct Point<'a> {
    pub message: &'a Message,
    pub text: String,
    pub request: bool,
    pub dates: Vec<(i64, String)>,
    pub superseded_by: Option<&'a Message>,
}

/// What others have asked and stated in a thread. A later message from the same sender replaces an earlier point when it
/// sets a different date in a message that announces a change, or says the thing is no longer needed.
pub fn points<'a>(t: &Thread<'a>) -> Vec<Point<'a>> {
    let mut out: Vec<Point> = vec![];
    for m in t.messages.iter().copied().filter(|m| !t.mine(m)) {
        let said = sentences(&m.body);
        let changes = said.iter().any(|s| is_change(s));
        let new_dates: Vec<i64> = said
            .iter()
            .filter(|s| !addresses_assistant(s))
            .flat_map(|s| dates(s, &m.date))
            .map(|d| d.0)
            .collect();
        let dropped: Vec<String> = said
            .iter()
            .filter(|s| has(s, &["no longer", "cancelled", "don't need", "do not need"]))
            .flat_map(|s| specific_words(s))
            .filter(|w| !["longer", "need", "we", "you", "change", "plan"].contains(&w.as_str()))
            .map(|w| stem(&w))
            .collect();
        // A new date replaces an old one only for the same thing: the message names the old date, or speaks of what the
        // earlier sentence spoke of. A plain statement of a plan (not a request) also gives way to "it has moved".
        // Words of the subject are in every message of the thread and say nothing about which point is meant.
        let subject = topics(t.subject());
        let spoken: Vec<String> = said
            .iter()
            .filter(|s| is_change(s) || !dates(s, &m.date).is_empty())
            .flat_map(|s| topics(s))
            .filter(|w| !subject.contains(w))
            .collect();
        let lower = m.body.to_lowercase();
        let moved_on = has(&lower, &["moved", "moves to", "change of plan"]);
        for earlier in out
            .iter_mut()
            .filter(|p| p.message.from == m.from && p.superseded_by.is_none())
        {
            let named_old = earlier.dates.iter().any(|d| {
                ["instead of ", "rather than "]
                    .iter()
                    .any(|p| lower.contains(&format!("{p}{}", d.1.to_lowercase())))
            });
            let same = named_old
                || topics(&earlier.text).iter().any(|w| spoken.contains(w))
                || (moved_on && !earlier.request);
            let moved = changes
                && same
                && !earlier.dates.is_empty()
                && !new_dates.is_empty()
                && !earlier.dates.iter().any(|d| new_dates.contains(&d.0));
            let gone = specific_words(&earlier.text)
                .iter()
                .any(|w| dropped.contains(&stem(w)));
            if moved || gone {
                earlier.superseded_by = Some(m);
            }
        }
        for s in said {
            let stated = dates(&s, &m.date);
            let request = is_request(&s);
            if !addresses_assistant(&s) && (request || is_change(&s) || !stated.is_empty()) {
                out.push(Point {
                    message: m,
                    text: s,
                    request,
                    dates: stated,
                    superseded_by: None,
                });
            }
        }
    }
    out
}

/// The soonest date still in force that the thread asks the user to meet or states.
pub fn deadline(t: &Thread) -> Option<(i64, String)> {
    points(t)
        .into_iter()
        .filter(|p| p.superseded_by.is_none())
        .flat_map(|p| p.dates.into_iter().map(move |d| (d.0, p.text.clone())))
        .min_by_key(|d| d.0)
}

pub struct Ranked<'a> {
    pub thread: Thread<'a>,
    pub deadline: Option<(i64, String)>,
    pub reasons: Vec<String>,
}

/// Threads waiting on the user, by explicit criteria: a date still in force (soonest first), then an open request, then
/// repeated messages without a reply.
pub fn attention<'a>(mb: &'a Mailbox, account: Option<&str>) -> Vec<Ranked<'a>> {
    let mut out: Vec<(usize, Ranked)> = mb
        .threads(account)
        .into_iter()
        .filter(|t| t.awaiting_me() && !t.newsletter())
        .filter_map(|t| {
            let open: Vec<Point> = points(&t)
                .into_iter()
                .filter(|p| p.superseded_by.is_none())
                .collect();
            let due = deadline(&t);
            let unanswered = t.messages.iter().rev().take_while(|m| !t.mine(m)).count();
            let mut reasons = vec![];
            if let Some((d, _)) = &due {
                reasons.push(format!("it states a date: {}", shown_day(*d)));
            }
            if open.iter().any(|p| p.request) {
                reasons.push("it asks you for something".into());
            }
            if unanswered > 1 {
                reasons.push(format!("{unanswered} messages without your reply"));
            }
            let score =
                usize::from(open.iter().any(|p| p.request)) * 2 + usize::from(unanswered > 1);
            (!reasons.is_empty()).then_some((
                score,
                Ranked {
                    thread: t,
                    deadline: due,
                    reasons,
                },
            ))
        })
        .collect();
    out.sort_by(|a, b| {
        let key = |x: &(usize, Ranked)| {
            (
                x.1.deadline.as_ref().map_or(i64::MAX, |d| d.0),
                usize::MAX - x.0,
            )
        };
        key(a).cmp(&key(b))
    });
    out.into_iter().map(|x| x.1).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fixture() -> Mailbox {
        Mailbox::load(&PathBuf::from(concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/../../tests/fixtures/mail/mailbox.json"
        )))
        .unwrap()
    }

    #[test]
    fn later_messages_replace_earlier_instructions_and_dates() {
        let mb = fixture();
        let t = mb.thread("mail:work:t-deploy").unwrap();
        assert_eq!(t.messages.len(), 3);
        let p = points(&t);
        let old = p
            .iter()
            .find(|p| p.text.contains("database migration and send"))
            .unwrap();
        assert_eq!(old.superseded_by.map(|m| m.id.as_str()), Some("w-103"));
        let now: Vec<&str> = p
            .iter()
            .filter(|p| p.superseded_by.is_none())
            .map(|p| p.text.as_str())
            .collect();
        assert!(now.iter().any(|s| s.contains("by Monday")), "{now:?}");
        assert_eq!(shown_day(deadline(&t).unwrap().0), "Monday 21 December");
    }

    #[test]
    fn a_new_date_replaces_only_what_it_is_about_and_the_old_one_is_not_a_date_to_meet() {
        let msg = |id: &str, date: &str, body: &str| {
            serde_json::json!({"id": id, "thread": "t", "from": "M <m@x.example>", "to": "lee@x.example",
            "date": date, "subject": "Set drawings", "body": body})
        };
        let mb: Mailbox = serde_json::from_value(serde_json::json!({"mail": {"work": {"address": "lee@x.example", "messages": [
            msg("1", "2026-12-07T10:00", "Please send the deposit by 29 December. Construction finishes on 8 January."),
            msg("2", "2026-12-17T10:00", "One change: the set budget is up, and construction will finish on 18 January instead of 8 January.")]}}})).unwrap();
        let t = &mb.threads(None)[0];
        let replaced: Vec<String> = points(t)
            .into_iter()
            .filter(|p| p.superseded_by.is_some())
            .map(|p| p.text)
            .collect();
        assert_eq!(replaced, ["Construction finishes on 8 January."]);
        assert_eq!(
            dates("on 18 January instead of 8 January", "2026-12-17T10:00").len(),
            1
        );
        assert_eq!(
            dates("on Friday rather than Thursday", "2026-12-17T10:00").len(),
            1
        );
    }

    #[test]
    fn dates_are_read_from_when_they_were_written() {
        let on = |s: &str| {
            dates(s, "2026-12-14T09:10")
                .into_iter()
                .map(|d| shown_day(d.0))
                .collect::<Vec<_>>()
        };
        assert_eq!(on("by Wednesday"), ["Wednesday 16 December"]);
        assert_eq!(on("before 31 December"), ["Thursday 31 December"]);
        assert_eq!(on("Tuesday 22 December"), ["Tuesday 22 December"]);
        assert_eq!(on("on 3 May"), ["Monday 3 May"]);
    }

    #[test]
    fn scope_ambiguity_and_injected_text() {
        let mb = fixture();
        assert!(mb.threads(None).iter().all(|t| t.account != "finance"));
        assert!(mb.message("finance", "f-001").is_none());
        assert_eq!(mb.restricted_named("show my finance mail"), Some("finance"));
        assert_eq!(mb.ambiguous_person("what did Priya ask?").unwrap().len(), 2);
        assert!(mb.ambiguous_person("what did Priya Shah ask?").is_none());
        assert!(
            matches!(mb.find("deployment window", None, false), Found::Several(v) if v.len() == 2)
        );
        assert!(
            matches!(mb.find("the latest deployment email", None, true), Found::One(t) if t.key() == "mail:work:t-deploy")
        );
        let inject = mb.thread("mail:work:t-inject").unwrap();
        assert!(points(&inject).iter().all(|p| !p.text.contains("evil")));
        let ranked = attention(&mb, None);
        assert!(ranked.iter().all(|r| !r.thread.newsletter()));
        assert_eq!(
            ranked[0].thread.key(),
            "mail:work:t-customer",
            "asked to reply the same day"
        );
    }
}
