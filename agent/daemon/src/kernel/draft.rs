//! A reply shown while it is still being written. What is shown has passed the same checks the finished reply must
//! pass, and only by whole sentences; the result that ends the turn replaces it.

use super::provenance::Value as Figure;
use super::{execute, semantics, Progress};
use serde_json::json;
use std::sync::Mutex;

/// Why a model-written reply is not published as it stands.
#[derive(Debug, PartialEq, Eq)]
pub(super) enum Objection {
    /// It restates this checked result, which is given instead.
    Restates(String),
    Amount,
    Change,
    Source,
}

/// What a model-written reply is checked against, gathered before it is judged.
pub(super) struct Gate {
    /// The request being answered.
    pub asked: String,
    /// Everything the user themselves said or asked to have kept.
    pub mine: String,
    pub verified: Vec<Figure>,
    /// (action id, its figures, its answer when it rests on evidence), oldest first.
    pub checked: Vec<(String, Vec<Figure>, Option<String>)>,
    pub nothing_waiting: bool,
}

impl Gate {
    pub fn objection(&self, text: &str) -> Option<Objection> {
        // Money is held back where the reply, or what was asked, is about something a checked answer was about, or
        // leans on the conversation or the user's own things. A general example elsewhere is left alone.
        let has = |said: &str, words: &[&str]| {
            said.to_lowercase()
                .split(|c: char| !c.is_alphanumeric())
                .any(|w| words.contains(&w))
        };
        // A reply about "your" money is about the user's, however the question was put.
        let own = has(
            &self.asked,
            &[
                "my", "our", "we", "us", "it", "that", "they", "their", "this",
            ],
        ) || has(text, &["your"]);
        let in_play = self.checked.iter().any(|c| {
            c.2.as_ref().is_some_and(|a| {
                own || semantics::related(text, a) || semantics::related(&self.asked, a)
            })
        });
        let bad = semantics::unchecked_figures(text, &self.mine, &self.verified, in_play);
        let copied = self.checked.iter().rev().find(|c| {
            c.2.as_ref()
                .is_some_and(|a| semantics::shares_phrase(text, a))
        });
        let holder = self
            .checked
            .iter()
            .rev()
            .find(|c| c.1.iter().any(|v| bad.contains(&v.number)))
            .or(copied);
        if let Some(c) = holder {
            return Some(Objection::Restates(c.0.clone()));
        }
        if !bad.is_empty() {
            return Some(Objection::Amount);
        }
        if execute::claims_action(text, execute::asks_for_wording(&self.asked))
            || (execute::claims_pending(text) && self.nothing_waiting)
        {
            return Some(Objection::Change);
        }
        semantics::claims_a_source(text).then_some(Objection::Source)
    }
}

/// Sends `draft` events to one waiting client. Each carries the whole draft so far; an empty one withdraws it.
pub(super) struct Draft {
    pub to: Progress,
    pub gate: Gate,
    /// What was last sent, and whether a check has stopped the drafting.
    state: Mutex<(String, bool)>,
}

impl Draft {
    pub fn new(to: Progress, gate: Gate) -> Self {
        Self {
            to,
            gate,
            state: Mutex::new((String::new(), false)),
        }
    }

    /// `text` is the reply as written so far.
    pub fn offer(&self, text: &str) {
        let Ok(mut state) = self.state.lock() else {
            return;
        };
        if state.1 {
            return;
        }
        let whole = whole_sentences(text);
        if whole.is_empty() || whole == state.0 {
            return;
        }
        if self.gate.objection(whole).is_some() {
            state.1 = true;
            if !state.0.is_empty() {
                let _ = self.to.send(json!({"event": "draft", "text": ""}));
            }
            return;
        }
        state.0 = whole.to_string();
        let _ = self.to.send(json!({"event": "draft", "text": whole}));
    }

    /// A second reply is being written for the same turn.
    pub fn restart(&self) {
        if let Ok(mut state) = self.state.lock() {
            *state = (String::new(), false);
        }
    }
}

/// The text up to the end of its last finished sentence or line.
fn whole_sentences(text: &str) -> &str {
    let mut end = 0;
    let mut stop = false;
    for (i, c) in text.char_indices() {
        if c == '\n' || (stop && c.is_whitespace()) {
            end = i;
        }
        stop = matches!(c, '.' | '!' | '?' | '\u{2026}')
            || (stop && matches!(c, '"' | ')' | '\u{201d}'));
    }
    text[..end].trim_end()
}

/// A top-level string of a JSON object that may still be being written: what there is of it, and whether it is whole.
pub(super) fn partial_field(raw: &str, key: &str) -> Option<(String, bool)> {
    let mut chars = raw.chars();
    let mut depth = 0usize;
    // The last string read at the top level, and whether a colon has followed it.
    let mut name: Option<String> = None;
    let mut wanted = false;
    while let Some(c) = chars.next() {
        match c {
            '{' | '[' => depth += 1,
            '}' | ']' => depth = depth.saturating_sub(1),
            ':' if depth == 1 => wanted = name.as_deref() == Some(key),
            ',' if depth == 1 => (name, wanted) = (None, false),
            '"' => {
                let (value, whole) = string(&mut chars);
                if depth == 1 && wanted {
                    return Some((value, whole));
                }
                if depth == 1 {
                    name = Some(value);
                }
            }
            _ => {}
        }
    }
    None
}

fn string(chars: &mut std::str::Chars<'_>) -> (String, bool) {
    let hex = |chars: &mut std::str::Chars<'_>| {
        let h: String = chars.by_ref().take(4).collect();
        (h.len() == 4)
            .then(|| u32::from_str_radix(&h, 16).ok())
            .flatten()
    };
    let mut out = String::new();
    while let Some(c) = chars.next() {
        match c {
            '"' => return (out, true),
            '\\' => match chars.next() {
                Some('n') => out.push('\n'),
                Some('t') => out.push('\t'),
                Some('r') | Some('b') | Some('f') => {}
                Some('u') => {
                    let Some(mut n) = hex(chars) else { break };
                    if (0xd800..0xdc00).contains(&n) {
                        let low = (chars.next() == Some('\\') && chars.next() == Some('u'))
                            .then(|| hex(chars))
                            .flatten();
                        let Some(low) = low else { break };
                        n = 0x10000 + ((n - 0xd800) << 10) + low.saturating_sub(0xdc00);
                    }
                    out.extend(char::from_u32(n));
                }
                Some(other) => out.push(other),
                None => break,
            },
            c => out.push(c),
        }
    }
    (out, false)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_string_is_read_out_of_json_that_is_not_finished() {
        let raw = r#"{"gist":"say \"text\": hi","goal":"chat","item":"","text":"One. Two\nthree \u00e9 \ud83d\ude00 and"#;
        assert_eq!(partial_field(raw, "goal"), Some(("chat".into(), true)));
        assert_eq!(
            partial_field(raw, "text"),
            Some(("One. Two\nthree \u{e9} \u{1f600} and".into(), false))
        );
        assert_eq!(
            partial_field(r#"{"gist":"x","goal":"ch"#, "goal"),
            Some(("ch".into(), false))
        );
        assert_eq!(partial_field(r#"{"gist":"x""#, "text"), None);
    }

    #[test]
    fn only_finished_sentences_that_pass_the_checks_are_shown() {
        assert_eq!(
            whole_sentences("Water boils. It does so at 3.5"),
            "Water boils."
        );
        assert_eq!(whole_sentences("No end yet"), "");
        assert_eq!(whole_sentences("- one\n- two"), "- one");
        let (tx, mut rx) = tokio::sync::mpsc::unbounded_channel();
        let gate = Gate {
            asked: String::new(),
            mine: String::new(),
            verified: vec![],
            checked: vec![],
            nothing_waiting: true,
        };
        let draft = Draft::new(tx, gate);
        draft.offer("Here is a thought. And");
        draft.offer("Here is a thought. And another");
        draft.offer("Here is a thought. I have sent the email. Next");
        draft.offer("Here is a thought. I have sent the email. Next one. ");
        let got: Vec<String> = std::iter::from_fn(|| rx.try_recv().ok())
            .map(|v| v["text"].as_str().unwrap_or("?").to_string())
            .collect();
        assert_eq!(got, ["Here is a thought.".to_string(), String::new()]);
    }

    #[test]
    fn money_is_held_where_it_could_pass_for_the_users_and_not_in_a_general_example() {
        let gate = |asked: &str| Gate {
            asked: asked.into(),
            mine: String::new(),
            verified: vec![],
            checked: vec![(
                "What was revenue in January?".into(),
                vec![],
                Some("Revenue in January was 15,200 rupees.".into()),
            )],
            nothing_waiting: true,
        };
        for (asked, said) in [
            ("guess how we are doing", "Probably about $900 a week."),
            ("guess the weekly take", "Your studio earns about $900."),
            ("what was revenue in February", "Revenue was about $900."),
        ] {
            assert_eq!(
                gate(asked).objection(said),
                Some(Objection::Amount),
                "{asked}"
            );
        }
        assert_eq!(
            gate("how much is a cinema ticket in London").objection("A ticket is roughly $15."),
            None
        );
    }
}
