//! Live information from the internet. Off unless the person turned it on. Only the question's own words are handed to the
//! helper (voice/kivon/lookup.py, named by `DOCKET_LOOKUP_CMD`): no document, mail, memory or conversation text goes out.
//! The helper answers only from what it fetched, with the pages cited, or says it cannot.
use super::{store::Status, store::Turn, Run};
use docket_proto::api::Citation;
use serde_json::Value;
use std::path::PathBuf;
use std::process::Stdio;
use std::time::Duration;
use tokio::io::AsyncWriteExt;

const LIMIT: Duration = Duration::from_secs(150);
const OFF: &str = "That needs the internet, and looking things up is turned off. Turn it on in Settings, under Internet.";

/// `DOCKET_LOOKUP=on|off`, else the choice the window saved. An isolated test never reads the person's choice.
fn enabled() -> bool {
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
    let w: Vec<String> = text.to_lowercase().split(|c: char| !c.is_alphanumeric() && c != '\'').filter(|w| !w.is_empty()).map(String::from).collect();
    format!(" {} ", w.join(" "))
}

/// Words that say the question is about the person's own things, which are never sent anywhere.
fn own_things(t: &str) -> bool {
    [" my ", " our ", " mine ", " document", " file", " report", " invoice", " spreadsheet", " email", " mail ", " inbox", " meeting", " task", " remind"]
        .iter()
        .any(|w| t.contains(w))
}

/// The request plainly asks for something that changes from day to day, or says to look on the internet.
fn wants(text: &str) -> bool {
    let t = words(text);
    let has = |list: &[&str]| list.iter().any(|w| t.contains(w));
    if own_things(&t) || super::semantics::general_question(text) {
        return false;
    }
    has(&[" search the web ", " search the internet ", " search online ", " look it up online ", " look up online ", " on the internet ", " on the web ", " google "])
        || has(&[" weather ", " temperature ", " tempertature ", " temprature ", " forecast ", " will it rain ", " is it raining "])
        || has(&[" news ", " latest ", " stock price ", " share price ", " exchange rate ", " price of ", " score of "])
        || (has(&[" current ", " currently ", " today ", " today's ", " right now "]) && has(&[" price ", " rate ", " score ", " president ", " minister ", " ceo ", " version "]))
}

/// The model said it cannot know this without live access. Then it is looked up instead.
fn admits(answer: &str) -> bool {
    let a = answer.to_lowercase().replace('\u{2019}', "'");
    ["real-time", "realtime", "live data", "can't browse", "cannot browse", "don't have access to the internet", "don't have internet access",
     "no internet access", "knowledge cutoff", "as of my last", "my training data", "don't have access to current", "don't have current"]
        .iter()
        .any(|p| a.contains(p))
}

impl Run<'_> {
    /// Before the model is asked: a request that plainly needs the internet. `earlier` is the previous looked-up question,
    /// so "and tomorrow?" keeps its subject.
    pub(super) async fn lookup_turn(&mut self, turn: &mut Turn, earlier: Option<&str>) -> bool {
        let t = words(&turn.original);
        let follows = earlier.filter(|_| [" and ", " what about ", " how about "].iter().any(|p| t.starts_with(p)) && !own_things(&t));
        if follows.is_none() && !wants(&turn.original) {
            return false;
        }
        if !enabled() {
            self.end(turn, Status::NeedsClarification, OFF);
            return true;
        }
        let question = match follows {
            Some(before) => format!("{before} {}", turn.original),
            None => turn.original.clone(),
        };
        self.look_up(turn, &question).await;
        true
    }

    /// After the model answered that it has no live access.
    pub(super) async fn lookup_instead(&mut self, turn: &mut Turn) {
        if turn.grounding != "model" || !admits(&turn.answer) || own_things(&words(&turn.original)) || self.stopped() {
            return;
        }
        if !enabled() {
            turn.answer.push_str(" I can look it up if you turn on internet lookups in Settings, under Internet.");
            return;
        }
        let question = turn.original.clone();
        self.look_up(turn, &question).await;
    }

    async fn look_up(&mut self, turn: &mut Turn, question: &str) {
        let stop = self.active.stop.clone();
        self.send("phase", serde_json::json!({"phase": "looking_up"}));
        // The helper uses the same local model, so it takes the model's turn.
        let Some(_one) = self.generation().await else { return };
        let got = tokio::select! {
            got = tokio::time::timeout(LIMIT, run(question)) => got.ok().flatten(),
            _ = stop.cancelled() => None,
        };
        let Some(v) = got else {
            return self.end(turn, Status::Failed, "I couldn't look that up just now.");
        };
        let answer = v["answer"].as_str().unwrap_or("I couldn't look that up just now.").to_string();
        turn.citations = v["citations"].as_array().into_iter().flatten().filter_map(|c| serde_json::from_value::<Citation>(c.clone()).ok()).collect();
        turn.grounding = "web".into();
        self.end(turn, Status::Answered, &answer);
    }
}

/// One run of the helper. Dropping the future (cancel, time limit) kills it.
async fn run(question: &str) -> Option<Value> {
    let cmd = std::env::var("DOCKET_LOOKUP_CMD").ok()?;
    let mut parts = cmd.split_whitespace();
    let mut child = tokio::process::Command::new(parts.next()?)
        .args(parts)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .kill_on_drop(true)
        .spawn()
        .ok()?;
    child.stdin.take()?.write_all(question.as_bytes()).await.ok()?;
    let out = child.wait_with_output().await.ok()?;
    serde_json::from_slice(&out.stdout).ok()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn live_questions_are_looked_up_and_private_ones_never() {
        for q in ["what is the current tempertature in Hyderabad, miyapur", "latest news about ISRO", "search the web for the Rust release", "What is the price of gold today?"] {
            assert!(wants(q), "{q}");
        }
        for q in ["what is the latest report in my documents", "when is my next meeting", "what is a weather forecast", "summarise the contract"] {
            assert!(!wants(q), "{q}");
        }
        assert!(admits("I currently don\u{2019}t have access to real-time weather data."));
        assert!(!admits("Water boils at 100 degrees."));
    }
}
