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
const KEPT_DOCUMENT: &str = "That names one of your documents, so I haven't sent it to the internet. Ask me about the document, or ask the public question without its name.";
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

/// Said when a weather question names no place. The next message may be just the place.
pub(super) const WHERE: &str = "Which place? Name a city and I'll look up its weather.";

/// Says something about the person that they may not have meant to send out.
fn personal(t: &str) -> bool {
    [
        " i have ",
        " i've ",
        " i am ",
        " i'm ",
        " i was ",
        " i got ",
        " diagnosed ",
        " my ",
        " me and ",
    ]
    .iter()
    .any(|w| t.contains(w))
}

/// The person said in words to go to the internet.
fn asked_to_search(text: &str) -> bool {
    let t = words(text);
    [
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
    ]
    .iter()
    .any(|w| t.contains(w))
        || [" google ", " please google ", " can you google "]
            .iter()
            .any(|w| t.starts_with(w))
}

/// A question that is plainly about the weather somewhere, not one that only uses the word.
pub(super) fn direct_weather(text: &str) -> bool {
    let t = words(text);
    let has = |list: &[&str]| list.iter().any(|w| t.contains(w));
    if has(&[
        " poem ",
        " song ",
        " story ",
        " write ",
        " app ",
        " code ",
        " python ",
        " sensor ",
        " explain ",
        " under the weather ",
        " history ",
        " climate ",
        " how do i ",
        " how to ",
        " what is a ",
        " what is an ",
    ]) {
        return false;
    }
    if has(&[
        " weather in ",
        " weather for ",
        " weather at ",
        " weather like ",
        " forecast for ",
        " forecast in ",
        " temperature in ",
        " temperature at ",
        " tempertature in ",
        " temprature in ",
        " humidity in ",
        " will it rain ",
        " is it raining ",
        " going to rain ",
        " rain today ",
        " rain tomorrow ",
        " how hot is it ",
        " how cold is it ",
        " how warm is it ",
        " how humid is it ",
        " need an umbrella ",
    ]) {
        return true;
    }
    let w: Vec<&str> = t.split_whitespace().collect();
    let lead = [
        "hey", "ok", "okay", "so", "kivon", "please", "what", "what's", "whats", "is", "how",
        "how's", "hows", "tell", "me", "show", "the", "current", "today's", "todays", "check",
        "about", "and",
    ];
    let rest: Vec<&str> = w.iter().skip_while(|x| lead.contains(x)).copied().collect();
    let subject = |x: &&str| {
        matches!(
            *x,
            "weather" | "forecast" | "temperature" | "tempertature" | "temprature"
        )
    };
    // "weather", "weather today", "Pune weather this weekend".
    rest.first().is_some_and(subject) && rest.len() <= 4
        || w.len() <= 6
            && rest.iter().position(|x| subject(&x)).is_some_and(|i| {
                rest[i + 1..].iter().all(|x| {
                    DAYS.contains(x) || ["this", "next", "now", "please", "right"].contains(x)
                })
            })
}

/// Words a rewritten query may use that the person need not have said.
const FILLER: [&str; 34] = [
    "the", "a", "an", "of", "in", "on", "at", "to", "for", "and", "or", "is", "are", "was", "who",
    "what", "when", "where", "how", "which", "current", "latest", "today", "now", "news", "price",
    "with", "about", "does", "do", "did", "from", "by", "s",
];

/// Whether every word of a query the model wrote is one the person typed (in `said`), so that nothing from a document,
/// mail, memory or title can leave by way of the model.
fn own_words(query: &str, said: &str) -> bool {
    let split = |s: &str| -> Vec<String> {
        s.to_lowercase()
            .replace('\u{2019}', "'")
            .split(|c: char| !c.is_alphanumeric() && c != '\'')
            .map(|w| w.trim_end_matches("'s").trim_matches('\'').to_string())
            .filter(|w| !w.is_empty())
            .collect()
    };
    let have = split(said);
    let q = split(query);
    !q.is_empty()
        && q.iter()
            .all(|w| FILLER.contains(&w.as_str()) || have.contains(w))
}

impl Run<'_> {
    /// Before the model is asked: a request that plainly needs the internet. `earlier` holds the looked-up questions just
    /// before this one, oldest first, so "and tomorrow?" keeps its subject.
    ///
    /// With the semantic resolver on, only what cannot be mistaken is taken here: an explicit "search the web", a plain
    /// weather question, and a follow-up to one. Everything else is the model's `web_lookup` goal.
    pub(super) async fn lookup_turn(
        &mut self,
        turn: &mut Turn,
        earlier: &[String],
        asked_where: bool,
    ) -> bool {
        let t = words(&turn.original);
        let weather_before = earlier.iter().any(|q| direct_weather(q));
        let follows = !earlier.is_empty()
            && follows_on(&t)
            && !own_things(&t)
            && (!self.k.cognition || weather_before);
        let place = asked_where
            && turn.original.split_whitespace().count() <= 4
            && !own_things(&t)
            && !turn.original.trim_end().ends_with('?');
        let personal = personal_weather(&turn.original);
        let plain = if self.k.cognition {
            asked_to_search(&turn.original) && wants(&turn.original)
                || direct_weather(&turn.original) && wants(&turn.original)
        } else {
            wants(&turn.original)
        };
        if !follows && !place && personal.is_none() && !plain {
            return false;
        }
        // A selection of documents, or the name of one, keeps the question on this computer unless it asks for the web.
        if !asked_to_search(&turn.original)
            && personal.is_none()
            && !direct_weather(&turn.original)
            && (self.authz.selected() || self.names_library(&turn.original, true).await)
        {
            return false;
        }
        if asked_to_search(&turn.original) && self.names_library(&turn.original, false).await {
            self.end(turn, Status::NeedsClarification, KEPT_DOCUMENT);
            return true;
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
            None if place => format!("weather in {}", turn.original.trim_end_matches(['.', '!'])),
            None if follows => composed(earlier, &turn.original),
            None => turn.original.clone(),
        };
        self.look_up(turn, &question).await;
        true
    }

    /// The request names one of the library's documents: its whole name, or with `any_word` any word that tells it apart.
    async fn names_library(&self, said: &str, any_word: bool) -> bool {
        let Ok(docs) = self.inventory().await else {
            // Not knowing what the library holds, only an explicit request to search goes out.
            return any_word;
        };
        let have = words(said);
        docs.iter().any(|(_, name)| {
            super::provenance::names_document(said, name)
                && super::provenance::name_words(name).len() > 1
                || any_word
                    && super::cognition::distinctive(name)
                        .iter()
                        .any(|w| have.contains(&format!(" {w} ")))
        })
    }

    /// The resolver's `web_lookup` goal. `query` is the model's standalone wording; it is used only if every word of it
    /// is the person's own. `typed` holds what they typed just before, oldest first.
    pub(super) async fn web_lookup(
        &mut self,
        turn: &mut Turn,
        query: &str,
        typed: &[String],
        earlier: &[String],
    ) {
        if !available() {
            return self.end(turn, Status::Failed, MISSING);
        }
        if !enabled() {
            turn.lookup_off = true;
            return self.end(turn, Status::NeedsClarification, OFF);
        }
        let said = typed
            .iter()
            .map(String::as_str)
            .chain([turn.original.as_str()])
            .collect::<Vec<_>>()
            .join(" ");
        let question = if own_words(query, &said) {
            query.to_string()
        } else if follows_on(&words(&turn.original)) && !earlier.is_empty() {
            composed(earlier, &turn.original)
        } else {
            turn.original.clone()
        };
        let explicit = asked_to_search(&turn.original);
        let (asked, sent) = (words(&turn.original), words(&question));
        if own_things(&asked) || own_things(&sent) {
            return self.end(turn, Status::NeedsClarification, "That sounds like it is about your own things, so I haven't sent it to the internet. Ask me about your documents, or ask the public question on its own.");
        }
        if self.authz.selected() && !explicit {
            let text = format!("You have documents selected, so I kept that on this computer. To search the internet, say \u{201c}search the web for {question}\u{201d}.");
            return self.end(turn, Status::NeedsClarification, &text);
        }
        if self.names_library(&question, !explicit).await {
            return self.end(turn, Status::NeedsClarification, KEPT_DOCUMENT);
        }
        if !explicit && (personal(&asked) || personal(&sent)) {
            let text = format!("That mentions something about you. I would send a search engine \u{201c}{question}\u{201d}. Say \u{201c}search the web for \u{2026}\u{201d} with the words you want sent.");
            return self.end(turn, Status::NeedsClarification, &text);
        }
        self.look_up(turn, &question).await;
    }

    async fn look_up(&mut self, turn: &mut Turn, question: &str) {
        let stop = self.active.stop.clone();
        self.send("phase", serde_json::json!({"phase": "looking_up"}));
        let work = async {
            if python() {
                let (name, addr) = (self.k.model.name.clone(), self.k.model.addr.to_string());
                return run(question, &name, &addr).await;
            }
            let config = live::Config::from_env(&self.k.dir)?;
            Some(
                live::answer(
                    &config.gated(self.k.gate.clone()),
                    question,
                    &self.k.model,
                    &stop,
                )
                .await,
            )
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
        let status = if answer == WHERE {
            Status::NeedsClarification
        } else {
            Status::Answered
        };
        self.end(turn, status, &answer);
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
    fn only_a_plain_weather_question_is_taken_as_weather() {
        for q in [
            "weather in Hyderabad",
            "what is the current tempertature in Hyderabad, miyapur",
            "what's the weather",
            "Pune weather this weekend",
            "will it rain in Delhi tomorrow",
        ] {
            assert!(direct_weather(q), "{q}");
        }
        for q in [
            "write a poem about the weather",
            "I am feeling under the weather today",
            "how do I make a weather app in python",
            "explain what a temperature sensor does",
        ] {
            assert!(!direct_weather(q), "{q}");
        }
    }

    #[test]
    fn a_rewritten_query_may_only_use_the_persons_own_words() {
        let said = "latest news about ISRO. who is their chairman?";
        assert!(own_words("ISRO chairman", said));
        assert!(!own_words("ISRO chairman salary Project Falcon", said));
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
    }
}
