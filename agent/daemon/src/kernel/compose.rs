//! Answers written by code from tool results: quoted messages and computed observations. No model words them, so every
//! date, name and figure in them is one the source holds.

use super::mail::{
    attention, day, deadline, person, points, sentences, shown_day, Mailbox, Message, Point, Thread,
};
use serde_json::Value;

/// What a capability produced: the text to publish and what it rests on.
#[derive(Debug, Default)]
pub struct Composed {
    pub text: String,
    /// (account, message) for mail.
    pub messages: Vec<(String, String)>,
    /// Threads mentioned, most relevant first: what "that email" or "the second one" can later mean.
    pub threads: Vec<String>,
    /// A line for the planner's state. Metadata only: message text is not carried into later prompts.
    pub brief: String,
}

fn quote(s: &str) -> String {
    format!("\u{201c}{}\u{201d}", s.trim())
}

fn clip(s: &str, n: usize) -> String {
    if s.chars().count() <= n {
        s.to_string()
    } else {
        format!("{}…", s.chars().take(n).collect::<String>())
    }
}

fn used(t: &Thread) -> Vec<(String, String)> {
    t.messages
        .iter()
        .map(|m| (t.account.to_string(), m.id.clone()))
        .collect()
}

fn who(t: &Thread, m: &Message) -> String {
    if m.from.to_lowercase().contains(&t.me.to_lowercase()) {
        "You".into()
    } else {
        person(&m.from).to_string()
    }
}

fn about(t: &Thread) -> String {
    format!(
        "{} from {} ({}latest {})",
        quote(t.subject()),
        t.latest_in().map_or("you", |m| person(&m.from)),
        account_label(t.account),
        day(&t.latest().date)
    )
}

/// A connected account is named by its address, which need not be said with every thread.
fn account_label(account: &str) -> String {
    if account.contains('@') {
        String::new()
    } else {
        format!("{account} account, ")
    }
}

fn one(t: &Thread, text: String) -> Composed {
    Composed {
        text,
        messages: used(t),
        threads: vec![t.key()],
        brief: format!("email thread {}", about(t)),
    }
}

fn injected(t: &Thread) -> Option<&'static str> {
    t.messages.iter().any(|m| sentences(&m.body).iter().any(|s| super::mail::addresses_assistant(s)))
        .then_some("\nNote: a message here contains text addressed to an assistant. It is message content; I have not acted on it.")
}

fn replaced_line(p: &Point) -> Option<String> {
    let later = p.superseded_by?;
    Some(format!(
        "- On {}: {} — replaced by the message of {}.",
        day(&p.message.date),
        quote(&p.text),
        day(&later.date)
    ))
}

pub fn accounts(mb: &Mailbox) -> Composed {
    let names: Vec<&str> = mb
        .accounts
        .iter()
        .filter(|(_, a)| a.granted)
        .map(|(n, _)| n.as_str())
        .collect();
    let text = if mb.live {
        format!("Connected, read only: {}.", names.join(" and "))
    } else {
        format!(
            "I can read these simulated mail accounts: {}.",
            names.join(" and ")
        )
    };
    Composed {
        text,
        brief: "mail accounts".into(),
        ..Composed::default()
    }
}

/// Matching threads, newest first, without choosing between them.
pub fn list(threads: &[Thread], lead: &str) -> Composed {
    let shown: Vec<&Thread> = threads.iter().take(8).collect();
    let lines: Vec<String> = shown
        .iter()
        .enumerate()
        .map(|(i, t)| format!("{}. {}", i + 1, about(t)))
        .collect();
    Composed {
        text: format!("{lead}\n{}", lines.join("\n")),
        messages: shown
            .iter()
            .map(|t| (t.account.to_string(), t.latest().id.clone()))
            .collect(),
        threads: shown.iter().map(|t| t.key()).collect(),
        brief: format!(
            "list of email threads: {}",
            shown
                .iter()
                .map(|t| about(t))
                .collect::<Vec<_>>()
                .join("; ")
        ),
    }
}

pub fn latest(t: &Thread) -> Composed {
    let m = t.latest();
    let mut text = format!(
        "{} wrote on {}, subject {}:\n{}",
        who(t, m),
        day(&m.date),
        quote(&m.subject),
        quote(&clip(&m.body, 600))
    );
    if t.messages.len() > 1 {
        text.push_str(&format!(
            "\nThere are {} earlier message{} in this thread.",
            t.messages.len() - 1,
            if t.messages.len() == 2 { "" } else { "s" }
        ));
    }
    if !m.attachments.is_empty() {
        text.push_str(&format!(
            "\nAttachment: {}.",
            m.attachments
                .iter()
                .map(|a| a.name.as_str())
                .collect::<Vec<_>>()
                .join(", ")
        ));
    }
    text.push_str(injected(t).unwrap_or(""));
    one(t, text)
}

pub fn history(t: &Thread) -> Composed {
    let lines: Vec<String> = t
        .messages
        .iter()
        .map(|m| {
            format!(
                "- {}, {}: {}",
                day(&m.date),
                who(t, m),
                quote(&clip(&m.body, 400))
            )
        })
        .collect();
    let mut text = format!(
        "The thread {}, oldest first:\n{}",
        quote(t.subject()),
        lines.join("\n")
    );
    let replaced: Vec<String> = points(t).iter().filter_map(replaced_line).collect();
    if !replaced.is_empty() {
        text.push_str(&format!("\nNo longer in force:\n{}", replaced.join("\n")));
    }
    text.push_str(injected(t).unwrap_or(""));
    one(t, text)
}

pub fn expectation(t: &Thread) -> Composed {
    let all = points(t);
    let Some(m) = t.latest_in() else {
        return one(t, "Only you have written in this thread.".into());
    };
    let open: Vec<&Point> = all.iter().filter(|p| p.superseded_by.is_none()).collect();
    let mut text = format!(
        "{} ({}, subject {}) currently asks:\n",
        person(&m.from),
        day(&m.date),
        quote(t.subject())
    );
    let requests: Vec<String> = open
        .iter()
        .filter(|p| p.request)
        .map(|p| format!("- {}", quote(&p.text)))
        .collect();
    text.push_str(&if requests.is_empty() {
        "- nothing that is phrased as a request".to_string()
    } else {
        requests.join("\n")
    });
    let stated: Vec<String> = open
        .iter()
        .filter(|p| !p.request && !p.dates.is_empty())
        .map(|p| format!("- {}", quote(&p.text)))
        .collect();
    if !stated.is_empty() {
        text.push_str(&format!("\nDates it states:\n{}", stated.join("\n")));
    }
    if let Some((d, _)) = deadline(t) {
        text.push_str(&format!("\nSoonest date in force: {}.", shown_day(d)));
    }
    let replaced: Vec<String> = all.iter().filter_map(replaced_line).collect();
    if !replaced.is_empty() {
        text.push_str(&format!(
            "\nDo not act on these, they were replaced:\n{}",
            replaced.join("\n")
        ));
    }
    if !t.awaiting_me() && !t.newsletter() {
        text.push_str("\nYou wrote last in this thread.");
    }
    text.push_str(injected(t).unwrap_or(""));
    one(t, text)
}

pub fn changes(t: &Thread) -> Composed {
    let all = points(t);
    let replaced: Vec<String> = all.iter().filter_map(replaced_line).collect();
    let announced: Vec<String> = t
        .latest_in()
        .map(|m| {
            sentences(&m.body)
                .into_iter()
                .filter(|s| super::mail::is_change(s))
                .map(|s| format!("- {}", quote(&s)))
                .collect()
        })
        .unwrap_or_default();
    if replaced.is_empty() && announced.is_empty() {
        return one(
            t,
            format!(
                "In {}, no later message replaces an earlier instruction or date.",
                quote(t.subject())
            ),
        );
    }
    // What the change itself says is not listed a second time.
    let now: Vec<String> = all
        .iter()
        .filter(|p| {
            p.superseded_by.is_none() && !announced.contains(&format!("- {}", quote(&p.text)))
        })
        .map(|p| format!("- {}: {}", day(&p.message.date), quote(&p.text)))
        .collect();
    let mut text = format!("Yes. In {}:", quote(t.subject()));
    if replaced.is_empty() {
        text.push_str("\nNo earlier request is withdrawn by name.");
    } else {
        text.push_str(&format!("\n{}", replaced.join("\n")));
    }
    if !announced.is_empty() {
        text.push_str(&format!(
            "\nThe change, in the sender's words:\n{}",
            announced.join("\n")
        ));
    }
    if !now.is_empty() {
        text.push_str(&format!(
            "\n{}\n{}",
            if announced.is_empty() {
                "Still in force:"
            } else {
                "Also still in force:"
            },
            now.join("\n")
        ));
    }
    one(t, text)
}

pub fn thread_deadlines(t: &Thread) -> Composed {
    let mut dated: Vec<(i64, String)> = points(t)
        .iter()
        .filter(|p| p.superseded_by.is_none())
        .flat_map(|p| {
            p.dates.iter().map(|d| {
                (
                    d.0,
                    format!(
                        "- {}: {} ({}, written {})",
                        shown_day(d.0),
                        quote(&p.text),
                        who(t, p.message),
                        day(&p.message.date)
                    ),
                )
            })
        })
        .collect();
    dated.sort();
    let text = if dated.is_empty() {
        format!(
            "{} states no date that is still in force.",
            quote(t.subject())
        )
    } else {
        format!(
            "Dates still in force in {}:\n{}",
            quote(t.subject()),
            dated
                .into_iter()
                .map(|d| d.1)
                .collect::<Vec<_>>()
                .join("\n")
        )
    };
    one(t, text)
}

const CRITERIA: &str = "Order: threads waiting on you, the soonest stated date first, then open requests and unanswered follow-ups. Newsletters are left out. This is that rule applied, not a judgement of what matters to you.";

/// `top` limits the answer to the first thread, with its reasons.
pub fn needs_attention(mb: &Mailbox, account: Option<&str>, top: bool) -> Composed {
    let ranked = attention(mb, account);
    if ranked.is_empty() {
        return Composed {
            text: "No thread is waiting on you by these criteria.".into(),
            brief: "nothing waiting".into(),
            ..Composed::default()
        };
    }
    let shown = &ranked[..ranked.len().min(if top { 1 } else { 5 })];
    let lines: Vec<String> = shown
        .iter()
        .enumerate()
        .map(|(i, r)| {
            let why = r
                .deadline
                .as_ref()
                .map(|d| format!(" — {}", quote(&d.1)))
                .unwrap_or_default();
            format!(
                "{}. {}: {}{why}",
                i + 1,
                about(&r.thread),
                r.reasons.join("; ")
            )
        })
        .collect();
    let lead = if top {
        "First by these criteria:"
    } else {
        "Waiting on you:"
    };
    Composed {
        text: format!("{lead}\n{}\n{CRITERIA}", lines.join("\n")),
        messages: shown.iter().flat_map(|r| used(&r.thread)).collect(),
        threads: shown.iter().map(|r| r.thread.key()).collect(),
        brief: format!(
            "emails needing attention: {}",
            shown
                .iter()
                .map(|r| about(&r.thread))
                .collect::<Vec<_>>()
                .join("; ")
        ),
    }
}

pub fn all_deadlines(mb: &Mailbox, account: Option<&str>) -> Composed {
    let mut rows: Vec<(i64, String, Thread)> = mb
        .threads(account)
        .into_iter()
        .filter(|t| !t.newsletter())
        // Every date still in force, not only each thread's earliest: a day already past must not hide a later one.
        .flat_map(|t| {
            points(&t)
                .into_iter()
                .filter(|p| p.superseded_by.is_none())
                .flat_map(|p| p.dates.into_iter().map(move |d| (d.0, p.text.clone())))
                .map(|(d, s)| (d, s, t.clone()))
                .collect::<Vec<_>>()
        })
        .collect();
    rows.sort_by_key(|r| r.0);
    rows.dedup_by(|a, b| a.0 == b.0 && a.2.key() == b.2.key());
    let newest = mb
        .threads(account)
        .first()
        .and_then(|t| {
            super::mail::dates("today", &t.latest().date)
                .first()
                .map(|d| d.0)
        })
        .unwrap_or(i64::MIN);
    rows.retain(|r| r.0 >= newest);
    if rows.is_empty() {
        return Composed {
            text: "I found no date still ahead in your mail.".into(),
            brief: "no deadlines".into(),
            ..Composed::default()
        };
    }
    let lines: Vec<String> = rows
        .iter()
        .map(|(d, s, t)| format!("- {}: {} — {}", shown_day(*d), quote(s), about(t)))
        .collect();
    Composed {
        text: format!(
            "Dates still ahead in your mail, soonest first:\n{}",
            lines.join("\n")
        ),
        messages: rows.iter().flat_map(|r| used(&r.2)).collect(),
        threads: distinct(rows.iter().map(|r| r.2.key())),
        brief: format!(
            "deadlines from: {}",
            distinct(rows.iter().map(|r| about(&r.2))).join("; ")
        ),
    }
}

/// In order, each once.
fn distinct(items: impl Iterator<Item = String>) -> Vec<String> {
    items.fold(vec![], |mut out, x| {
        if !out.contains(&x) {
            out.push(x);
        }
        out
    })
}

/// An attachment of a message in this thread, by name.
pub fn attachment(t: &Thread, name: &str) -> Option<Composed> {
    let found = t
        .messages
        .iter()
        .rev()
        .flat_map(|m| m.attachments.iter())
        .find(|a| name.is_empty() || a.name.to_lowercase().contains(&name.to_lowercase()))?;
    if found.text.is_empty() {
        return Some(one(t, format!("{} is attached in {}. I don't download or open attachments from a connected account.", found.name, quote(t.subject()))));
    }
    Some(one(
        t,
        format!(
            "{} (attached in {}), its content:\n{}",
            found.name,
            quote(t.subject()),
            quote(&clip(&found.text, 1200))
        ),
    ))
}

/// A reply shown to the user. It is text in this conversation and nowhere else.
pub fn preview(t: &Thread, body: &str) -> Composed {
    let to = t.latest_in().map(|m| m.from.clone()).unwrap_or_default();
    let mut text = format!("Draft preview only — nothing is sent or saved in any mailbox.\nTo: {to}\nSubject: Re: {}\n\n{}", t.subject().trim_start_matches("Re: "), body.trim());
    // What the message being answered asks by; an older date in the thread may already have been dealt with.
    let theirs = t.latest_in().and_then(|last| {
        points(t)
            .into_iter()
            .filter(|p| p.superseded_by.is_none() && p.request && p.message.id == last.id)
            .flat_map(|p| p.dates)
            .map(|d| d.0)
            .min()
    });
    // Then any date still in force that their latest message states, before anything older in the thread.
    let latest = t.latest_in().and_then(|last| {
        points(t)
            .into_iter()
            .filter(|p| p.superseded_by.is_none() && p.message.id == last.id)
            .flat_map(|p| p.dates)
            .map(|d| d.0)
            .min()
    });
    if let Some(d) = theirs.or(latest).or_else(|| deadline(t).map(|d| d.0)) {
        text.push_str(&format!(
            "\n\n(For reference, the date in force in this thread is {}.)",
            shown_day(d)
        ));
    }
    one(t, text)
}

/// What the user wrote in the thread next to what is still asked of them. It quotes both and does not decide that a
/// message of theirs covers a request.
pub fn status(t: &Thread) -> Composed {
    let mine: Vec<String> = t
        .messages
        .iter()
        .filter(|m| t.mine(m))
        .flat_map(|m| {
            sentences(&m.body)
                .into_iter()
                .map(move |s| format!("- {}: {}", day(&m.date), quote(&s)))
        })
        .collect();
    let asked: Vec<String> = points(t)
        .iter()
        .filter(|p| p.request && p.superseded_by.is_none())
        .map(|p| format!("- {}: {}", day(&p.message.date), quote(&p.text)))
        .collect();
    let mut text = format!("In {}:", quote(t.subject()));
    text.push_str(&if mine.is_empty() {
        "\nYou have not written in this thread.".into()
    } else {
        format!("\nWhat you wrote:\n{}", mine.join("\n"))
    });
    text.push_str(&if asked.is_empty() {
        "\nI find no open request to you.".into()
    } else {
        format!("\nAsked of you and not withdrawn:\n{}", asked.join("\n"))
    });
    text.push_str("\nI haven't judged which of these your messages already cover.");
    one(t, text)
}

/// A date asked for from someone who writes to the user, set beside what the documents said. Neither source outranks the
/// other: when they give different dates both are shown, and the user decides which is current.
pub fn other_source(
    mb: &Mailbox,
    question: &str,
    answer: &str,
    abstained: bool,
    excerpts: &[String],
) -> Option<Composed> {
    let asked = super::mail::specific_words(question);
    let joined: Vec<String> = asked
        .windows(2)
        .map(|w| format!("{}{}", w[0], w[1]))
        .collect();
    let mut rows: Vec<(Thread, String, String, Vec<i64>)> = vec![];
    let mut wanted: Vec<String> = vec![];
    for t in mb.threads(None).into_iter().filter(|t| !t.newsletter()) {
        let Some(last) = t.latest_in() else { continue };
        // Named by the person or by their organisation's address: "the print house" for someone at printhouse.example.
        let domain = last
            .from
            .rsplit('@')
            .next()
            .and_then(|d| d.split('.').next())
            .unwrap_or_default()
            .to_lowercase();
        let mut party = super::mail::specific_words(super::mail::person(&last.from));
        party.push(domain);
        let named: Vec<&String> = asked
            .iter()
            .chain(&joined)
            .filter(|w| w.len() > 3 && party.contains(w))
            .collect();
        if named.is_empty() {
            continue;
        }
        let skip: Vec<String> = super::mail::topics(
            &asked
                .iter()
                .filter(|w| named.iter().any(|n| n.contains(w.as_str())))
                .cloned()
                .collect::<Vec<_>>()
                .join(" "),
        );
        let event: Vec<String> = super::mail::topics(question)
            .into_iter()
            .filter(|w| {
                !skip.contains(w)
                    && !["when", "date", "deadl", "due", "want", "expec"].contains(&w.as_str())
            })
            .collect();
        for p in points(&t)
            .into_iter()
            .filter(|p| p.superseded_by.is_none() && !p.dates.is_empty())
        {
            if super::mail::topics(&p.text)
                .iter()
                .any(|w| event.contains(w))
            {
                rows.push((
                    t.clone(),
                    p.text.clone(),
                    format!(
                        "Email from {}, {}",
                        super::mail::person(&p.message.from),
                        day(&p.message.date)
                    ),
                    p.dates.iter().map(|d| d.0).collect(),
                ));
            }
        }
        wanted.extend(event);
    }
    let written = rows.first()?.0.latest().date.clone();
    let theirs: Vec<i64> = if abstained {
        vec![]
    } else {
        super::mail::dates(answer, &written)
            .iter()
            .map(|d| d.0)
            .collect()
    };
    if !theirs.is_empty() && theirs.iter().all(|d| rows.iter().any(|r| r.3.contains(d))) {
        return None;
    }
    let mail = rows
        .iter()
        .map(|r| format!("- {}: {}", r.2, quote(&r.1)))
        .collect::<Vec<_>>()
        .join("\n");
    let text = if theirs.is_empty() {
        format!("I don't find that date in your documents. Your mail has it:\n{mail}")
    } else {
        // Does the passage that carries the document's date speak of what was asked at all?
        let same = excerpts.iter().flat_map(|e| sentences(e)).any(|s| {
            super::mail::dates(&s, &written)
                .iter()
                .any(|d| theirs.contains(&d.0))
                && super::mail::topics(&s).iter().any(|w| wanted.contains(w))
        });
        let caution = if same {
            ""
        } else {
            "\nThe document sentence with that date does not mention what you asked about, so it may be about something else."
        };
        format!("Your mail and your documents give different dates, and I can't tell from them which is current.\nIn your mail:\n{mail}\nFrom your documents:\n{answer}{caution}")
    };
    Some(Composed {
        text,
        messages: rows.iter().flat_map(|r| used(&r.0)).collect(),
        threads: distinct(rows.iter().map(|r| r.0.key())),
        brief: format!(
            "dates from: {}",
            distinct(rows.iter().map(|r| about(&r.0))).join("; ")
        ),
    })
}

/// The thread's statements next to a document's, matching those about the same thing and saying where dates differ.
pub fn compare(t: &Thread, document: &str, items: &[(String, String)]) -> Composed {
    let written = &t.latest().date;
    let open: Vec<Point> = points(t)
        .into_iter()
        .filter(|p| p.superseded_by.is_none())
        .collect();
    let topic = |s: &str| {
        super::mail::specific_words(s)
            .into_iter()
            .map(|w| w.chars().take(5).collect::<String>())
            .filter(|w| {
                ![
                    "pleas", "send", "need", "must", "befor", "by", "with", "have", "will",
                    "janua", "febru", "march", "april", "may", "june", "july", "augus", "septe",
                    "octob", "novem", "decem",
                ]
                .contains(&w.as_str())
            })
            .collect::<Vec<_>>()
    };
    // The subject's words are in the whole thread and say nothing about which sentence of the document is meant.
    let subject = topic(t.subject());
    let mut lines = vec![];
    for p in &open {
        let mut mine = topic(&p.text);
        mine.retain(|w| !subject.contains(w));
        // Shared words count for more the fewer lines of the document use them, and in a shorter line.
        let weight = |w: &String| {
            1000 / items
                .iter()
                .filter(|(s, _)| topic(s).contains(w))
                .count()
                .max(1)
        };
        let score = |s: &str, mine: &[String]| {
            let theirs = topic(s);
            theirs
                .iter()
                .filter(|w| mine.contains(w))
                .map(weight)
                .sum::<usize>()
                / theirs.len().max(1)
        };
        // One sentence may announce two things (a budget and a date): after the best line, one more that shares words the
        // first did not account for.
        let mut rest = mine.clone();
        for _ in 0..2 {
            let best = items
                .iter()
                .map(|(s, cite)| (score(s, &rest), s, cite))
                .max_by_key(|x| x.0);
            let Some((n, s, cite)) = best.filter(|b| b.0 > 0) else {
                break;
            };
            let used = topic(s);
            rest.retain(|w| !used.contains(w));
            let theirs: Vec<i64> = super::mail::dates(s, written).iter().map(|d| d.0).collect();
            let ours: Vec<i64> = p.dates.iter().map(|d| d.0).collect();
            let dropped = ["no longer", "don't need", "do not need", "cancelled"]
                .iter()
                .any(|d| p.text.to_lowercase().contains(d));
            let verdict = if dropped {
                "The email drops or cancels this; the document still states it."
            } else if !theirs.is_empty()
                && !ours.is_empty()
                && !theirs.iter().any(|d| ours.contains(d))
            {
                "The dates differ."
            } else if !theirs.is_empty() && !ours.is_empty() {
                "The dates agree."
            } else {
                "Related; I have not judged whether they agree."
            };
            lines.push((
                n,
                format!(
                    "- Email ({}): {}\n  {document}: {} {cite}\n  {verdict}",
                    day(&p.message.date),
                    quote(&p.text),
                    quote(s)
                ),
            ));
        }
    }
    lines.sort_by_key(|l| std::cmp::Reverse(l.0));
    let text = if lines.is_empty() {
        format!(
            "I found nothing in {document} on the same points as the current messages in {}.",
            quote(t.subject())
        )
    } else {
        format!(
            "{} compared with {document}:\n{}",
            quote(t.subject()),
            lines
                .into_iter()
                .map(|l| l.1)
                .collect::<Vec<_>>()
                .join("\n")
        )
    };
    one(t, text)
}

// ---- documents --------------------------------------------------------------------------------------------------------

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Objective {
    /// What is actually there.
    Observations,
    /// What could be asked of it.
    Possibilities,
    /// Which to read next, and why.
    Recommendation,
}

const ORDER: [&str; 10] = [
    "conflict",
    "missing",
    "unusual",
    "relation",
    "trend",
    "latest_change",
    "extremes",
    "exception",
    "deadline",
    "obligation",
];
const SHOWN: usize = 9;

fn rank(kind: &str) -> usize {
    ORDER.iter().position(|k| *k == kind).unwrap_or(ORDER.len())
}

fn labels(doc: &Value, ids: &Value) -> String {
    let list = doc["citations"].as_array().cloned().unwrap_or_default();
    let mut out: Vec<String> = ids
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|id| list.iter().find(|c| c["chunk_id"] == *id))
        .filter_map(|c| c["label"].as_str().map(String::from))
        .collect();
    out.truncate(2);
    out.join(" ")
}

/// The items chosen for showing, so that only their citations are claimed.
pub struct Analysis {
    pub text: String,
    /// (position of the document, chunk id)
    pub cited: Vec<(usize, String)>,
    /// The observations shown, without their source labels: all a summary may be worded from.
    pub observed: Vec<String>,
    pub documents: Vec<String>,
}

pub fn analysis(docs: &[Value], objective: Objective, avoid: &[String]) -> Analysis {
    let name = |d: &Value| d["name"].as_str().unwrap_or("?").to_string();
    let items = |d: &Value| d["items"].as_array().cloned().unwrap_or_default();
    let mut cited = vec![];
    let mut cite =
        |i: usize, d: &Value, item: &Value| {
            let shown = labels(d, &item["chunk_ids"]);
            for id in item["chunk_ids"]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(Value::as_str)
            {
                if d["citations"].as_array().into_iter().flatten().any(|c| {
                    c["chunk_id"] == id && shown.contains(c["label"].as_str().unwrap_or("\0"))
                }) {
                    cited.push((i, id.to_string()));
                }
            }
            shown
        };
    match objective {
        Objective::Possibilities => {
            // What has already been reported is not offered again as something to try.
            let done: Vec<String> = docs
                .iter()
                .map(name)
                .filter(|n| avoid.contains(n))
                .collect();
            let lines: Vec<String> = docs
                .iter()
                .filter(|d| !avoid.contains(&name(d)))
                .filter_map(|d| {
                    let can: Vec<&str> = d["possible"]
                        .as_array()
                        .into_iter()
                        .flatten()
                        .filter_map(Value::as_str)
                        .collect();
                    (!can.is_empty()).then(|| format!("{}: {}.", name(d), can.join("; ")))
                })
                .collect();
            let mut text = if !lines.is_empty() {
                format!("Analyses these files support:\n{}", lines.join("\n"))
            } else if done.is_empty() {
                "I found nothing structured enough to analyse in those documents.".into()
            } else {
                String::new()
            };
            if !done.is_empty() {
                text.push_str(&format!("{}For {}, what I reported above is what the file supports. Going further, such as why something changed, needs information it does not contain.",
                                       if text.is_empty() { "" } else { "\n" }, done.join(" and ")));
            }
            Analysis {
                text,
                cited,
                documents: docs.iter().map(name).collect(),
                observed: vec![],
            }
        }
        Objective::Observations => {
            let mut all: Vec<(usize, usize, Value)> = docs
                .iter()
                .enumerate()
                .flat_map(|(i, d)| {
                    items(d)
                        .into_iter()
                        .map(move |x| (rank(x["kind"].as_str().unwrap_or("")), i, x))
                })
                .collect();
            all.sort_by_key(|x| (x.0, x.1));
            let total = all.len();
            all.truncate(SHOWN);
            // Within a file: what it says first, then what was worked out from it.
            let worked = |x: &Value| {
                matches!(
                    x["kind"].as_str(),
                    Some("relation" | "trend" | "latest_change")
                )
            };
            all.sort_by_key(|x| (x.1, worked(&x.2), x.0));
            let mut blocks: Vec<String> = vec![];
            let mut last = usize::MAX;
            let mut section = None;
            let mut shown_docs = vec![];
            let mut observed = vec![];
            for (_, i, item) in &all {
                if *i != last {
                    blocks.push(format!("In {}:", name(&docs[*i])));
                    shown_docs.push(name(&docs[*i]));
                    (last, section) = (*i, None);
                }
                if section != Some(worked(item)) {
                    section = Some(worked(item));
                    blocks.push(
                        if worked(item) {
                            "Worked out from the file:"
                        } else {
                            "Read from the file:"
                        }
                        .to_string(),
                    );
                }
                observed.push(format!("- {}", item["text"].as_str().unwrap_or("")));
                let at = cite(*i, &docs[*i], item);
                blocks.push(format!("- {} {at}", item["text"].as_str().unwrap_or("")));
            }
            let mut text = if blocks.is_empty() {
                "I found no figures or stated conditions to report in those documents.".to_string()
            } else {
                blocks.join("\n")
            };
            if total > SHOWN {
                text.push_str(&format!(
                    "\n{} further observations are not shown.",
                    total - SHOWN
                ));
            }
            if docs.iter().any(|d| d["tabular"] == true) && !blocks.is_empty() {
                text.push_str("\nThese are what the files show. They do not say why.");
            }
            Analysis {
                text,
                cited,
                documents: shown_docs,
                observed,
            }
        }
        Objective::Recommendation => {
            let weight = |k: &str| match k {
                "conflict" | "missing" => 4,
                "unusual" => 3,
                "deadline" | "exception" => 2,
                "trend" | "latest_change" | "relation" => 1,
                _ => 0,
            };
            let score = |d: &Value| {
                items(d)
                    .iter()
                    .map(|x| weight(x["kind"].as_str().unwrap_or("")))
                    .sum::<i32>()
            };
            let fresh: Vec<usize> = (0..docs.len())
                .filter(|i| !avoid.contains(&name(&docs[*i])))
                .collect();
            let pool = if fresh.is_empty() {
                (0..docs.len()).collect()
            } else {
                fresh
            };
            let Some(best) = pool
                .iter()
                .copied()
                .max_by_key(|i| (score(&docs[*i]), std::cmp::Reverse(*i)))
                .filter(|i| score(&docs[*i]) > 0)
            else {
                return Analysis {
                    text:
                        "Nothing I can count in those files makes one more pressing than another."
                            .into(),
                    cited,
                    documents: vec![],
                    observed: vec![],
                };
            };
            let d = &docs[best];
            let mut mine = items(d);
            mine.sort_by_key(|x| rank(x["kind"].as_str().unwrap_or("")));
            mine.retain(|x| weight(x["kind"].as_str().unwrap_or("")) > 0);
            mine.truncate(3);
            let reasons: Vec<String> = mine
                .iter()
                .map(|x| {
                    let at = cite(best, d, x);
                    format!("- {} {at}", x["text"].as_str().unwrap_or(""))
                })
                .collect();
            let skipped = if avoid.iter().any(|a| docs.iter().any(|d| name(d) == *a)) {
                " (one we have not just discussed)"
            } else {
                ""
            };
            let text = format!("I suggest {}{skipped}, because it has:\n{}\nThe choice counts stated deadlines, exceptions, gaps, conflicts and changes; it does not know your priorities.", name(d), reasons.join("\n"));
            Analysis {
                text,
                cited,
                documents: vec![name(d)],
                observed: vec![],
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn doc(name: &str, items: Value) -> Value {
        json!({"name": name, "tabular": true, "possible": ["how x changes"], "items": items,
               "citations": [{"chunk_id": "c1", "label": format!("[{name} #c1]")}]})
    }

    #[test]
    fn a_shared_subject_word_pairs_nothing_and_each_announced_thing_is_paired() {
        let mb: super::super::mail::Mailbox = serde_json::from_value(serde_json::json!({"mail": {"work": {"address": "lee@x.example", "messages": [
            {"id": "1", "thread": "t", "from": "M <m@x.example>", "to": "lee@x.example", "date": "2026-12-07T10:00", "subject": "Set drawings",
             "body": "Please approve the set drawings by 22 December."},
            {"id": "2", "thread": "t", "from": "M <m@x.example>", "to": "lee@x.example", "date": "2026-12-17T10:00", "subject": "Set drawings",
             "body": "One change: the set budget is now 2,900 pounds and construction will finish on 18 January instead of 8 January."}]}}})).unwrap();
        let items: Vec<(String, String)> = [
            "Set construction finishes on 8 January.",
            "The set budget is 2,400 pounds.",
        ]
        .iter()
        .map(|s| (s.to_string(), "[p]".to_string()))
        .collect();
        let out = compare(&mb.threads(None)[0], "Plan.md", &items).text;
        assert!(
            out.contains("construction finishes") && out.contains("2,400"),
            "{out}"
        );
        assert!(!out.contains("approve the set drawings"), "{out}");
    }

    #[test]
    fn a_named_correspondents_date_is_shown_beside_a_different_document_date() {
        let mb: super::super::mail::Mailbox = serde_json::from_value(serde_json::json!({"mail": {"work": {"address": "lee@x.example", "messages": [
            {"id": "1", "thread": "t", "from": "Owen Bright <owen@printhouse.example>", "to": "lee@x.example", "date": "2026-12-11T12:00",
             "subject": "Programme files", "body": "Hello, we need the final programme files before 12 January."}]}}})).unwrap();
        let q = "When does the print house need the files?";
        let plan = vec!["Programmes go to print on 5 February.".to_string()];
        let out = other_source(
            &mb,
            q,
            "The print house needs the files on 5 February.",
            false,
            &plan,
        )
        .unwrap()
        .text;
        assert!(
            out.contains("different dates")
                && out.contains("12 January")
                && out.contains("5 February")
                && out.contains("does not mention"),
            "{out}"
        );
        assert!(other_source(&mb, q, "", true, &[])
            .unwrap()
            .text
            .contains("12 January"));
        assert!(
            other_source(&mb, q, "They need the files by 12 January.", false, &[]).is_none(),
            "agreement is not remarked on"
        );
        assert!(
            other_source(
                &mb,
                "When does the landlord need the rent?",
                "On 1 March.",
                false,
                &[]
            )
            .is_none(),
            "nobody named writes mail"
        );
        assert!(
            other_source(
                &mb,
                "When does the print house need payment?",
                "On 1 March.",
                false,
                &[]
            )
            .is_none(),
            "another matter"
        );
    }

    #[test]
    fn the_three_objectives_give_three_different_answers() {
        let docs = [
            doc(
                "a.csv",
                json!([{"kind": "trend", "text": "x rose.", "chunk_ids": ["c1"]}]),
            ),
            doc(
                "b.csv",
                json!([{"kind": "conflict", "text": "y disagrees.", "chunk_ids": ["c1"]}]),
            ),
        ];
        let seen = analysis(&docs, Objective::Observations, &[]);
        assert!(
            seen.text.contains("x rose. [a.csv #c1]")
                && seen.text.contains("y disagrees.")
                && seen.cited.len() == 2
        );
        let could = analysis(&docs, Objective::Possibilities, &[]);
        assert!(could.text.contains("how x changes") && !could.text.contains("rose"));
        assert!(analysis(&docs, Objective::Recommendation, &[])
            .text
            .starts_with("I suggest b.csv"));
        assert!(
            analysis(&docs, Objective::Recommendation, &["b.csv".into()])
                .text
                .starts_with("I suggest a.csv (one we have not just discussed)")
        );
    }
}
