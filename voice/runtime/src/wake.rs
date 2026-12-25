//! Does a transcript start with the wake phrase? A greeting, then something close to the assistant's name.
//! The transcript comes from the local CPU recognizer and is dropped at once when this says no.

const GREETINGS: [&str; 7] = ["hey", "hay", "hi", "a", "ok", "okay", "hello"];

/// Spelling differences that do not change the sound much.
fn sound(w: &str) -> Vec<char> {
    w.chars().filter(|c| c.is_alphanumeric()).map(|c| match c.to_ascii_lowercase() {
        'c' | 'q' => 'k',
        'b' | 'w' => 'v',
        c => c,
    }).collect()
}

/// 2 * longest common subsequence / total length.
fn similarity(a: &[char], b: &[char]) -> f64 {
    let mut row = vec![0usize; b.len() + 1];
    for x in a {
        let mut diag = 0;
        for (j, y) in b.iter().enumerate() {
            let up = row[j + 1];
            row[j + 1] = if x == y { diag + 1 } else { up.max(row[j]) };
            diag = up;
        }
    }
    2.0 * row[b.len()] as f64 / (a.len() + b.len()).max(1) as f64
}

/// How whisper and parakeet have been seen to write the name (the founder's microphone, 2026-12-17: "K1", "Kvan", "Kavan").
/// Matched only inside the wake-phrase prefix, never elsewhere in a sentence.
const MISHEARD: [&str; 12] = ["k1", "kvan", "kavan", "kevan", "kivin", "kibon", "kivvon", "kiwon", "kevon", "keevon", "kivn", "kyvon"];

/// Words a speaker may say before the greeting ("I said, hey Kivon ...").
const LEAD_IN: [&str; 2] = ["i", "we"];
const LEAD_VERB: [&str; 5] = ["asked", "said", "say", "ask", "told"];
const FILLER: [&str; 6] = ["uh", "um", "uhh", "umm", "er", "erm"];

/// The wake phrase and what follows it, kept apart: the request is never contaminated by the name.
#[derive(Debug, PartialEq, Clone)]
pub struct Woken {
    /// Exactly what was said up to and including the name.
    pub prefix: String,
    /// The request: everything after the name, without leading punctuation or hesitation sounds.
    pub command: String,
    /// False for a bare name set off by a comma, which is accepted only when the assistant is already awake.
    pub greeted: bool,
}

fn word_spans(t: &str) -> Vec<(usize, usize)> {
    let mut out = Vec::new();
    let mut start = None;
    for (i, c) in t.char_indices() {
        let w = c.is_alphanumeric() || c == '\'';
        match (w, start) {
            (true, None) => start = Some(i),
            (false, Some(s)) => {
                out.push((s, i));
                start = None;
            }
            _ => {}
        }
    }
    if let Some(s) = start {
        out.push((s, t.len()));
    }
    out
}

fn is_name(said: &str, names: &[String]) -> bool {
    let plain: String = said.chars().filter(|c| c.is_alphanumeric()).collect::<String>().to_lowercase();
    if MISHEARD.contains(&plain.as_str()) {
        return true;
    }
    let said = sound(said);
    // The name must start with its own sound: "given" and "even" are otherwise close enough.
    names.iter().map(|n| sound(n)).any(|n| said.first() == n.first() && similarity(&said, &n) >= 0.8)
}

/// Split a transcript into the verified wake-phrase prefix and the request. None: it does not begin with the wake phrase.
/// The greeting is required (so "Kivon is a name" is not a wake), except for the exact configured name followed by a comma.
pub fn parse(transcript: &str, names: &[String]) -> Option<Woken> {
    let spans = word_spans(transcript);
    let word = |i: usize| spans.get(i).map(|&(a, b)| transcript[a..b].to_lowercase());
    let mut i = 0;
    if word(0).is_some_and(|w| LEAD_IN.contains(&w.as_str())) && word(1).is_some_and(|w| LEAD_VERB.contains(&w.as_str())) {
        i = 2;
    }
    // A quickly said greeting runs into the name ("Ikivan" for "Hey Kivan").
    let fused = word(i).is_some_and(|w| ["hey", "hay", "ay", "ei", "a", "e", "i"].iter().any(|g| w.strip_prefix(g).is_some_and(|rest| rest.len() >= 4 && is_name(rest, names))
                                        && !is_name(&w, names)));
    let greeted = fused || word(i).is_some_and(|w| GREETINGS.contains(&w.as_str()));
    let name_at = if greeted && !fused { i + 1 } else { i };
    for used in [1usize, 2] {
        if spans.len() < name_at + used {
            break;
        }
        let (a, b) = (spans[name_at].0, spans[name_at + used - 1].1);
        let said = &transcript[a..b];
        let exact_with_comma = !greeted && used == 1 && names.iter().any(|n| n.eq_ignore_ascii_case(said)) && transcript[b..].starts_with(',');
        if (greeted && is_name(said, names)) || (fused && used == 1) || exact_with_comma {
            let mut rest = transcript[b..].trim_start_matches(|c: char| !c.is_alphanumeric());
            loop {
                let first = rest.split(|c: char| !c.is_alphanumeric()).next().unwrap_or("").to_lowercase();
                if !FILLER.contains(&first.as_str()) {
                    break;
                }
                rest = rest[first.len()..].trim_start_matches(|c: char| !c.is_alphanumeric());
            }
            return Some(Woken { prefix: transcript[..b].to_string(), command: rest.trim().trim_end_matches('"').trim().to_string(), greeted });
        }
    }
    None
}

/// None: not woken. Some(true): a request follows the wake phrase in the same utterance.
pub fn wake(transcript: &str, names: &[String]) -> Option<bool> {
    // The spotter needs the greeting: a bare name inside ordinary speech must not wake anything.
    parse(transcript, names).filter(|w| w.greeted).map(|w| !w.command.is_empty())
}

/// What follows the last mention of the assistant's name anywhere in `transcript`; None when it is not mentioned.
pub fn after_name(transcript: &str, names: &[String]) -> Option<String> {
    let spans = word_spans(transcript);
    let at = (0..spans.len()).rev().find(|&i| is_name(&transcript[spans[i].0..spans[i].1], names))?;
    Some(transcript[spans[at].1..].trim_start_matches(|c: char| !c.is_alphanumeric()).trim().to_string())
}

#[derive(Debug, PartialEq, Clone, Copy)]
pub enum Interrupt {
    /// "Stop": silence, nothing further.
    Stop,
    /// The wake name: stop talking and listen.
    Name,
}

/// Whether what was heard over a reply is an explicit interruption. A word the assistant itself has just said never counts,
/// so its own voice coming back cannot silence it.
pub fn interruption<'a>(heard: &str, names: &[String], said: impl IntoIterator<Item = &'a String>) -> Option<Interrupt> {
    let said: Vec<String> = said.into_iter().flat_map(|s| word_spans(s).into_iter().map(|(a, b)| s[a..b].to_lowercase()).collect::<Vec<_>>()).collect();
    let spans = word_spans(heard);
    let words: Vec<String> = spans.iter().map(|&(a, b)| heard[a..b].to_lowercase()).collect();
    if words.iter().any(|w| is_name(w, names)) && !said.iter().any(|w| is_name(w, names)) {
        return Some(Interrupt::Name);
    }
    (words.iter().any(|w| w == "stop") && !said.iter().any(|w| w == "stop")).then_some(Interrupt::Stop)
}

/// "Stop listening" turns the microphone off, which is more than waiting for the wake phrase again.
pub fn is_stop_listening(command: &str) -> bool {
    let words: String = command.to_lowercase().chars().map(|c| if c.is_alphanumeric() { c } else { ' ' }).collect();
    let said: Vec<&str> = words.split_whitespace().filter(|w| !matches!(*w, "okay" | "ok" | "please" | "now")).collect();
    matches!(said.join(" ").as_str(), "stop listening" | "stop listening to me" | "turn off the microphone" | "mute the microphone")
}

/// "Go to sleep": back to waiting for the wake phrase. The whole request must be this, so that a question that merely
/// mentions sleeping is still asked. The legacy gateway recognised these itself; the kernel has no notion of listening.
pub fn is_sleep_request(command: &str) -> bool {
    let words: String = command.to_lowercase().chars().filter(|c| *c != '\'').map(|c| if c.is_alphanumeric() { c } else { ' ' }).collect();
    let said: Vec<&str> = words.split_whitespace().filter(|w| !matches!(*w, "okay" | "ok" | "please" | "now")).collect();
    matches!(said.join(" ").as_str(), "go to sleep" | "sleep" | "stop listening" | "thats all" | "that is all" | "goodbye")
}

#[cfg(test)]
mod tests {
    #[test]
    fn only_a_whole_request_to_sleep_puts_it_to_sleep() {
        assert!(super::is_stop_listening("Please stop listening."));
        assert!(!super::is_stop_listening("Stop listening to the March figures") && !super::is_stop_listening("Stop."));
        for yes in ["Go to sleep.", "Please go to sleep now.", "That's all.", "Stop listening", "Goodbye."] {
            assert!(super::is_sleep_request(yes), "{yes}");
        }
        for no in ["How much sleep do I need?", "What is all the rent?", "Stop listening to the March figures", "Stop."] {
            assert!(!super::is_sleep_request(no), "{no}");
        }
    }

    use super::*;

    #[test]
    fn the_phrase_wakes_and_near_misses_do_not() {
        let names: Vec<String> = ["kivon", "kivan", "keyvon", "keevan", "keeven", "kiven"].map(String::from).to_vec();
        for (said, want) in [("Hey Kivon.", Some(false)), ("Hey, Kivan, what was revenue?", Some(true)), ("A Kibans list files", Some(true)),
                             ("Hey Kiv on", Some(false)), ("Ikivan, show me the report", Some(true)), ("Akevin, send it", None), ("Hey Kevin, send the file", None), ("Hey given the budget", None),
                             ("Hey, keep on going", None), ("I asked Kivon yesterday", None), ("Kivon is a name", None),
                             ("Hey Simon", None), ("Okay, even so, carry on", None), ("", None)] {
            assert_eq!(wake(said, &names), want, "{said}");
        }
    }

    fn names() -> Vec<String> {
        ["kivon", "kivan", "keyvon", "keevan", "keeven", "kiven"].map(String::from).to_vec()
    }

    #[test]
    fn the_founders_transcripts_are_split_into_name_and_request() {
        for (said, command) in [
            ("Hey K1, what is the notice period in the supplier agreement ?", "what is the notice period in the supplier agreement ?"),
            ("Hey Kvan, uh what is the notice period in the supplier agreement?", "what is the notice period in the supplier agreement?"),
            ("Hey Kavan, what is the notice period in the Suppl iers Agreement?", "what is the notice period in the Suppl iers Agreement?"),
            ("I asked, \"Hey Kavan, what is the notice period in the Suppl iers Agreement?\"", "what is the notice period in the Suppl iers Agreement?"),
            ("Hey Kivon. What was March revenue?", "What was March revenue?"),
            ("Hey K 1, what was March revenue", "what was March revenue"),
            ("Hey Kivon", ""), ("Hey, Kivon.", ""),
        ] {
            let w = parse(said, &names()).unwrap_or_else(|| panic!("{said}"));
            assert_eq!(w.command, command, "{said}");
            assert_eq!(wake(said, &names()), Some(!command.is_empty()), "{said}");
        }
    }

    #[test]
    fn the_name_is_only_touched_inside_the_wake_prefix() {
        for said in ["What does K1 mean in the table?", "Show the Kavan invoice", "The Kvan account balance", "Is Kivon a trademark", "Hey Kevin, send the file"] {
            assert_eq!(parse(said, &names()), None, "{said}");
        }
        // a bare name is accepted only when awake and set off by a comma
        assert_eq!(parse("Kivon, what was revenue?", &names()).unwrap().command, "what was revenue?");
        assert_eq!(wake("Kivon, what was revenue?", &names()), None);
    }

    #[test]
    fn only_the_name_or_stop_interrupts_a_reply_and_never_our_own_words() {
        let names = vec!["kivon".to_string(), "kivan".to_string()];
        let said = vec!["The bakery opens at six thirty and ovens are cleaned at the end of every shift.".to_string()];
        assert_eq!(interruption("the bakery opens stop", &names, &said), Some(Interrupt::Stop));
        assert_eq!(interruption("end of every shift hey Kivon", &names, &said), Some(Interrupt::Name));
        for quiet in ["the bakery opens at six thirty", "mm-hmm", "what a nice shop", "", "given the ovens"] {
            assert_eq!(interruption(quiet, &names, &said), None, "{quiet}");
        }
        let about_stopping = vec!["Kivon will stop when you ask.".to_string()];
        assert_eq!(interruption("Kivon will stop", &names, &about_stopping), None);
        assert_eq!(after_name("cleaned at the end, hey Kivon, what about April?", &names).as_deref(), Some("what about April?"));
        assert_eq!(after_name("Hey Kivon.", &names).as_deref(), Some(""));
        assert_eq!(after_name("what about April", &names), None);
    }
}
