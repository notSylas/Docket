//! Live information from the internet. Off unless the person turned it on. Only the question's own words are used: no
//! document, mail, memory or conversation text goes out. The answer comes only from what was fetched, with the pages cited,
//! or says it cannot be given. It is done here (`live`); `DOCKET_LOOKUP_EXECUTION=python` hands the question to the helper
//! (voice/kivon/lookup.py, named by `DOCKET_LOOKUP_CMD`) instead.
mod html;
mod live;
mod net;
mod places;
#[cfg(test)]
mod tests_live;
mod weather;
mod web;

use super::{store::Status, store::Turn, Run};
use docket_proto::api::Citation;
use serde_json::Value;
use std::path::PathBuf;
use std::process::Stdio;
use std::time::Duration;
use tokio::io::AsyncWriteExt;

const LIMIT: Duration = Duration::from_secs(150);
const OFF: &str = "That needs the internet, and looking things up is turned off. Turn it on in Settings, under Internet.";
const MISSING: &str =
    "That needs the internet, and the part of Kivon that looks things up is not installed.";

fn python() -> bool {
    std::env::var("DOCKET_LOOKUP_EXECUTION").is_ok_and(|v| v.trim() == "python")
}

/// What goes to the internet is installed with this service: the helper, or the search service the launcher named.
pub(super) fn available() -> bool {
    let name = if python() {
        "DOCKET_LOOKUP_CMD"
    } else {
        "DOCKET_LOOKUP_SEARXNG"
    };
    std::env::var(name).is_ok_and(|c| !c.trim().is_empty())
}

const DAYS: [&str; 11] = [
    "today",
    "tonight",
    "tomorrow",
    "weekend",
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
];

fn follows_on(t: &str) -> bool {
    [" and ", " what about ", " how about "]
        .iter()
        .any(|p| t.starts_with(p))
}

/// The place and the day a weather question or follow-up names. A follow-up may name a place with nothing before it
/// ("what about Pune"); a full question names it after "in".
fn slots(text: &str, follow_up: bool) -> (Option<String>, Option<String>) {
    let t = words(text);
    let w: Vec<&str> = t.split_whitespace().collect();
    let day = w
        .iter()
        .rev()
        .find(|d| DAYS.contains(d))
        .map(|d| d.to_string());
    let filler = [
        "and", "what", "how", "about", "on", "this", "next", "the", "for", "then", "please",
        "there", "right", "now", "of", "weather", "like", "is", "in", "at",
    ];
    let after_in = w.iter().rposition(|x| *x == "in").map(|i| &w[i + 1..]);
    let named: Vec<&str> = match after_in {
        Some(rest) => rest
            .iter()
            .take_while(|x| {
                !DAYS.contains(x)
                    && !["this", "next", "on", "for", "at", "please", "right", "now"].contains(x)
            })
            .copied()
            .collect(),
        None if follow_up => w
            .iter()
            .filter(|x| !filler.contains(x) && !DAYS.contains(x))
            .copied()
            .collect(),
        None => vec![],
    };
    let place = ((1..=4).contains(&named.len())
        && named.iter().all(|x| x.chars().all(char::is_alphabetic)))
    .then(|| named.join(" "));
    (place, day)
}

/// The question to send for a follow-up, from the looked-up turns before it (oldest first). Weather carries the place and
/// the day, and the newest words win; anything else keeps the question that started it.
fn composed(before: &[String], now: &str) -> String {
    let start = before
        .iter()
        .rposition(|q| !follows_on(&words(q)))
        .unwrap_or(0);
    // What was left out of the first question for being personal stays out.
    let base = match personal_weather(&before[start]) {
        Some(Weather::Ask(q)) => q,
        Some(Weather::WherePlease) => String::new(),
        None => before[start].clone(),
    };
    let weather = WEATHER.iter().any(|w| words(&before[start]).contains(w));
    if weather {
        let (mut place, mut day) = slots(&base, false);
        for q in before[start + 1..].iter().map(String::as_str).chain([now]) {
            let (p, d) = slots(q, true);
            place = p.or(place);
            day = d.or(day);
        }
        if let Some(place) = place {
            return format!("weather in {place} {}", day.unwrap_or_default())
                .trim_end()
                .to_string();
        }
    }
    format!("{base} {now}").trim().to_string()
}

/// `DOCKET_LOOKUP=on|off`, else the choice the window saved. An isolated test never reads the person's choice.
pub(super) fn enabled() -> bool {
    match std::env::var("DOCKET_LOOKUP").ok().as_deref() {
        Some("on") => true,
        Some(_) => false,
        None if std::env::var("DOCKET_ISOLATED").is_ok_and(|v| v == "1") => false,
        None => std::env::var_os("XDG_CONFIG_HOME")
            .filter(|v| !v.is_empty())
            .map(PathBuf::from)
            .or_else(|| std::env::var_os("HOME").map(|h| PathBuf::from(h).join(".config")))
            .and_then(|d| std::fs::read_to_string(d.join("docket/lookup")).ok())
            .is_some_and(|t| t.trim() == "on"),
    }
}

fn words(text: &str) -> String {
    let w: Vec<String> = text
        .to_lowercase()
        .split(|c: char| !c.is_alphanumeric() && c != '\'')
        .filter(|w| !w.is_empty())
        .map(String::from)
        .collect();
    format!(" {} ", w.join(" "))
}

/// Words that say the question is about the person's own things, which are never sent anywhere.
fn own_things(t: &str) -> bool {
    [
        " my ",
        " our ",
        " mine ",
        " document",
        " file",
        " report",
        " invoice",
        " spreadsheet",
        " email",
        " mail ",
        " inbox",
        " meeting",
        " task",
        " remind",
    ]
    .iter()
    .any(|w| t.contains(w))
}

const WEATHER: [&str; 9] = [
    " weather ",
    " temperature ",
    " tempertature ",
    " temprature ",
    " forecast ",
    " will it rain ",
    " is it raining ",
    " going to rain ",
    " rain today ",
];

/// A weather question that mentions the person's own things ("in my city", "for my meeting in Delhi"). Their words are not
/// sent: only a place they named and the day, or nothing until they name one.
enum Weather {
    Ask(String),
    WherePlease,
}

fn personal_weather(text: &str) -> Option<Weather> {
    let t = words(text);
    let about_records = [
        " document",
        " file",
        " report",
        " invoice",
        " spreadsheet",
        " email",
        " mail ",
        " inbox",
        " remind",
        " say",
        " said ",
        " did ",
        " wrote ",
        " remember",
    ];
    if !own_things(&t)
        || !WEATHER.iter().any(|w| t.contains(w))
        || about_records.iter().any(|w| t.contains(w))
        || general(&t)
        || super::semantics::general_question(text)
    {
        return None;
    }
    let w: Vec<&str> = t.split_whitespace().collect();
    let day = ["tomorrow", "tonight", "today"]
        .into_iter()
        .find(|d| w.contains(d))
        .unwrap_or("");
    let ends = [
        "tomorrow", "tonight", "today", "this", "next", "on", "for", "at", "in", "please", "right",
        "now", "and", "when", "with", "during",
    ];
    let not_places = ["my", "our", "mine", "the", "a", "an", "meeting", "task"];
    let place = w.iter().rposition(|x| *x == "in").map(|i| {
        w[i + 1..]
            .iter()
            .take_while(|x| !ends.contains(x))
            .copied()
            .collect::<Vec<_>>()
    });
    Some(match place {
        Some(p)
            if (1..=4).contains(&p.len())
                && p.iter().all(|x| {
                    !not_places.contains(x)
                        && !x.contains('\'')
                        && x.chars().all(char::is_alphabetic)
                }) =>
        {
            Weather::Ask(
                format!("weather in {} {day}", p.join(" "))
                    .trim_end()
                    .to_string(),
            )
        }
        _ => Weather::WherePlease,
    })
}

/// Advice or general knowledge that happens to use a live-sounding word.
fn general(t: &str) -> bool {
    [
        " should i ",
        " should we ",
        " should you ",
        " bake ",
        " baking ",
        " cook ",
        " cooking ",
        " fry ",
        " roast ",
        " oven ",
        " boil ",
        " boiling ",
        " price of a ",
        " price of an ",
    ]
    .iter()
    .any(|w| t.contains(w))
}

/// The request plainly asks for something that changes from day to day, or says to look on the internet.
fn wants(text: &str) -> bool {
    let t = words(text);
    let has = |list: &[&str]| list.iter().any(|w| t.contains(w));
    let asked_to = has(&[
        " search the web ",
        " search the internet ",
        " search online ",
        " look it up online ",
        " look up online ",
        " on the internet ",
        " on the web ",
        " on google ",
        " google it ",
        " google that ",
    ]) || [" google ", " please google ", " can you google "]
        .iter()
        .any(|w| t.starts_with(w));
    if own_things(&t) || super::semantics::general_question(text) || (!asked_to && general(&t)) {
        return false;
    }
    asked_to
        || has(&WEATHER)
        || has(&[
            " news ",
            " latest ",
            " stock price ",
            " share price ",
            " exchange rate ",
            " price of ",
            " score of ",
        ])
        || (has(&[
            " current ",
            " currently ",
            " today ",
            " today's ",
            " right now ",
        ]) && has(&[
            " price ",
            " rate ",
            " score ",
            " president ",
            " minister ",
            " ceo ",
            " version ",
        ]))
}

/// The model said it cannot know this without live access. Then it is looked up instead.
fn admits(answer: &str) -> bool {
    let a = answer.to_lowercase().replace('\u{2019}', "'");
    [
        "real-time",
        "realtime",
        "live data",
        "can't browse",
        "cannot browse",
        "don't have access to the internet",
        "don't have internet access",
        "no internet access",
        "knowledge cutoff",
        "as of my last",
        "my training data",
        "don't have access to current",
        "don't have current",
    ]
    .iter()
    .any(|p| a.contains(p))
}

impl Run<'_> {
    /// Before the model is asked: a request that plainly needs the internet. `earlier` holds the looked-up questions just
    /// before this one, oldest first, so "and tomorrow?" keeps its subject.
    pub(super) async fn lookup_turn(&mut self, turn: &mut Turn, earlier: &[String]) -> bool {
        let t = words(&turn.original);
        let follows = !earlier.is_empty() && follows_on(&t) && !own_things(&t);
        let personal = personal_weather(&turn.original);
        if !follows && personal.is_none() && !wants(&turn.original) {
            return false;
        }
        if !enabled() {
            turn.lookup_off = true;
            self.end(turn, Status::NeedsClarification, OFF);
            return true;
        }
        if !available() {
            self.end(turn, Status::Failed, MISSING);
            return true;
        }
        let question = match personal {
            Some(Weather::Ask(q)) => q,
            Some(Weather::WherePlease) => {
                self.end(turn, Status::NeedsClarification, "Which place? Ask for the weather in a named city. I don't send anything about you to work it out.");
                return true;
            }
            None if follows => composed(earlier, &turn.original),
            None => turn.original.clone(),
        };
        self.look_up(turn, &question).await;
        true
    }

    /// After the model answered that it has no live access.
    pub(super) async fn lookup_instead(&mut self, turn: &mut Turn) {
        if turn.grounding != "model"
            || !admits(&turn.answer)
            || own_things(&words(&turn.original))
            || self.stopped()
        {
            return;
        }
        if !available() {
            return;
        }
        if !enabled() {
            turn.lookup_off = true;
            turn.answer.push_str(
                " I can look it up if you turn on internet lookups in Settings, under Internet.",
            );
            return;
        }
        let question = turn.original.clone();
        self.look_up(turn, &question).await;
    }

    async fn look_up(&mut self, turn: &mut Turn, question: &str) {
        let stop = self.active.stop.clone();
        self.send("phase", serde_json::json!({"phase": "looking_up"}));
        // A web search uses the same local model for a web search, so that takes the model's turn. Weather needs no model
        // and holds nothing else up.
        let weather = WEATHER.iter().any(|w| words(question).contains(w));
        let _one = if weather {
            None
        } else {
            let Some(one) = self.generation().await else {
                return;
            };
            Some(one)
        };
        let work = async {
            if python() {
                let (name, addr) = (self.k.model.name.clone(), self.k.model.addr.to_string());
                return run(question, &name, &addr).await;
            }
            let config = live::Config::from_env(&self.k.dir)?;
            Some(live::answer(&config, question, &self.k.model, &stop).await)
        };
        let got = tokio::select! {
            got = tokio::time::timeout(LIMIT, work) => got.ok().flatten(),
            _ = stop.cancelled() => None,
        };
        let Some(v) = got else {
            return self.end(turn, Status::Failed, "I couldn't look that up just now.");
        };
        let answer = v["answer"]
            .as_str()
            .unwrap_or("I couldn't look that up just now.")
            .to_string();
        turn.citations = v["citations"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(|c| serde_json::from_value::<Citation>(c.clone()).ok())
            .collect();
        turn.grounding = "web".into();
        self.end(turn, Status::Answered, &answer);
    }
}

/// One run of the helper. Dropping the future (cancel, time limit) kills it.
async fn run(question: &str, model: &str, addr: &str) -> Option<Value> {
    let cmd = std::env::var("DOCKET_LOOKUP_CMD").ok()?;
    let mut parts = cmd.split_whitespace();
    let mut child = tokio::process::Command::new(parts.next()?)
        .args(parts)
        // The person's choice of model and server, which the service itself is using.
        .env("DOCKET_LOOKUP_MODEL", model)
        .env("DOCKET_LOOKUP_OLLAMA", format!("http://{addr}"))
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .kill_on_drop(true)
        .spawn()
        .ok()?;
    child
        .stdin
        .take()?
        .write_all(question.as_bytes())
        .await
        .ok()?;
    let out = child.wait_with_output().await.ok()?;
    serde_json::from_slice(&out.stdout).ok()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_follow_up_takes_the_new_place_and_day_and_keeps_the_subject() {
        let q = |s: &[&str]| s.iter().map(|s| s.to_string()).collect::<Vec<_>>();
        let first = "weather in Hyderabad";
        assert_eq!(
            composed(&q(&[first]), "what about Pune?"),
            "weather in pune"
        );
        assert_eq!(
            composed(&q(&[first]), "and tomorrow?"),
            "weather in hyderabad tomorrow"
        );
        assert_eq!(
            composed(&q(&[first, "what about Pune?"]), "and on Friday?"),
            "weather in pune friday"
        );
        assert_eq!(
            composed(&q(&["weather for my meeting in Delhi"]), "and tomorrow?"),
            "weather in delhi tomorrow"
        );
        assert_eq!(
            composed(
                &q(&["latest news about ISRO", "what about NASA"]),
                "and ESA"
            ),
            "latest news about ISRO and ESA"
        );
    }

    #[test]
    fn live_questions_are_looked_up_and_private_ones_never() {
        for q in [
            "what is the current tempertature in Hyderabad, miyapur",
            "latest news about ISRO",
            "search the web for the Rust release",
            "What is the price of gold today?",
        ] {
            assert!(wants(q), "{q}");
        }
        for q in [
            "what is the latest report in my documents",
            "when is my next meeting",
            "what is a weather forecast",
            "summarise the contract",
        ] {
            assert!(!wants(q), "{q}");
        }
        for q in [
            "What temperature should I bake a cake at?",
            "What is the price of a good habit?",
            "how does google make money",
        ] {
            assert!(!wants(q), "{q}");
        }
        assert!(wants("google the opening hours of the Louvre"));
        for (q, sent) in [
            (
                "weather for my meeting in Delhi tomorrow",
                "weather in delhi tomorrow",
            ),
            (
                "what's the weather in New Delhi for our offsite",
                "weather in new delhi",
            ),
        ] {
            assert!(
                matches!(personal_weather(q), Some(Weather::Ask(s)) if s == sent),
                "{q}"
            );
        }
        for q in [
            "What's the weather in my city?",
            "will it rain during my task",
        ] {
            assert!(
                matches!(personal_weather(q), Some(Weather::WherePlease)),
                "{q}"
            );
        }
        for q in [
            "what does my report say about the weather in Delhi",
            "when is my next meeting",
            "weather in Delhi",
        ] {
            assert!(personal_weather(q).is_none(), "{q}");
        }
        assert!(admits(
            "I currently don\u{2019}t have access to real-time weather data."
        ));
        assert!(!admits("Water boils at 100 degrees."));
    }
}
