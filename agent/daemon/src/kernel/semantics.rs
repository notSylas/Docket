//! Checks on meaning that do not depend on the model: whether a request leans on the conversation, whether a proposed
//! operation is compatible with what was said, whether a reply carries document facts, and whether a transcript is too
//! doubtful to act on. These are closed-class rules about language and provenance, not patches for particular sentences.

use super::provenance::{anchors, figures, Value as Figure};

pub fn words(text: &str) -> Vec<String> {
    text.to_lowercase()
        .split(|c: char| !(c.is_alphanumeric() || c == '\''))
        .filter(|w| !w.is_empty())
        .map(String::from)
        .collect()
}

/// Words that point back at something already said.
const REFERRING: [&str; 24] = [
    "it", "its", "that", "that's", "those", "these", "this", "them", "they", "their", "there",
    "same", "also", "again", "too", "instead", "else", "one", "ones", "previous", "earlier",
    "back", "both", "other",
];
const CONTINUING: [&str; 6] = ["and", "but", "no", "then", "what about", "how about"];
const STOP: [&str; 62] = [
    "what", "which", "when", "where", "who", "why", "how", "is", "are", "was", "were", "the", "a",
    "an", "of", "in", "on", "for", "to", "me", "my", "our", "your", "you", "i", "we", "can",
    "could", "would", "should", "please", "tell", "give", "show", "explain", "about", "with", "do",
    "does", "did", "much", "many", "be", "have", "has", "had", "any", "some", "there", "from",
    "between", "okay", "so", "well", "now", "just", "actually", "us", "am", "if", "or", "like",
];

/// The request only makes sense with something said before: a short fragment, a referring word, a continuation, or the
/// answer to a question that was asked.
pub fn leans(utterance: &str, awaiting_answer: bool) -> bool {
    let w = words(utterance);
    let mut start = w
        .iter()
        .map(String::as_str)
        .skip_while(|w| matches!(*w, "okay" | "ok" | "so" | "well" | "now"))
        .collect::<Vec<_>>()
        .join(" ");
    start.push(' ');
    (awaiting_answer && w.len() <= 6)
        || w.len() <= 3
        || w.iter().any(|w| REFERRING.contains(&w.as_str()))
        || CONTINUING
            .iter()
            .any(|c| start.starts_with(&format!("{c} ")))
}

/// The request names a computation, so it is about whatever figures are at hand.
pub fn asks_to_compute(utterance: &str) -> bool {
    const OPERATIONS: [&str; 17] = [
        "percent",
        "percentage",
        "difference",
        "increase",
        "decrease",
        "total",
        "sum",
        "average",
        "ratio",
        "margin",
        "plus",
        "minus",
        "times",
        "divided",
        "multiply",
        "add",
        "subtract",
    ];
    words(utterance)
        .iter()
        .any(|w| OPERATIONS.contains(&w.as_str()))
}

/// The whole of a request that is only a greeting or thanks, with what is said back.
pub fn small_talk(said: &str) -> Option<&'static str> {
    Some(match words(said).join(" ").as_str() {
        "hi" | "hello" | "hey" | "hi there" | "hello there" | "hey there" => {
            "Hello. What can I do for you?"
        }
        "good morning" => "Good morning. What can I do for you?",
        "good afternoon" => "Good afternoon. What can I do for you?",
        "good evening" => "Good evening. What can I do for you?",
        "thanks" | "thank you" | "thanks a lot" | "thank you very much" | "thanks so much" => {
            "You're welcome."
        }
        _ => return None,
    })
}

/// A model reply without the stock closing offer. Only trailing sentences go, and never the whole reply.
pub fn without_closer(reply: &str) -> String {
    const OPENERS: [&str; 9] = [
        "let me know",
        "feel free",
        "how can i assist",
        "how can i help",
        "if you have",
        "if you'd like",
        "if you would like",
        "would you like",
        "is there anything",
    ];
    let mut text = reply.trim_end();
    loop {
        // The start of the last sentence: after the last sentence end that has something following it.
        let body = text.trim_end_matches(['.', '!', '?']);
        let Some(at) = body.rfind(['.', '!', '?', '\n']) else {
            break;
        };
        let last = text[at + 1..].trim().to_lowercase();
        if !OPENERS.iter().any(|o| last.starts_with(o)) {
            break;
        }
        text = text[..=at].trim_end();
    }
    text.to_string()
}

/// What kind of analysis is asked for, when the request is about the user's own files and not a subject in general.
pub fn analytic_objective(text: &str) -> Option<&'static str> {
    let w = words(text);
    let any = |list: &[&str]| w.iter().any(|x| list.contains(&x.as_str()));
    if any(&["email", "emails", "mail", "inbox", "message", "messages"]) {
        return None;
    }
    // "What is interesting about black holes?" is about black holes.
    if let Some(i) = w.iter().position(|x| x == "about") {
        if !w.get(i + 1).is_some_and(|n| {
            ["this", "that", "these", "those", "the", "my", "our", "it"].contains(&n.as_str())
        }) {
            return None;
        }
    }
    let joined = format!(" {} ", w.join(" "));
    let has = |list: &[&str]| list.iter().any(|p| joined.contains(&format!(" {p} ")));
    if any(&["document", "file", "spreadsheet", "documents", "files"])
        && any(&["next", "first"])
        && any(&["which", "what"])
        && any(&[
            "should",
            "examine",
            "read",
            "look",
            "review",
            "open",
            "suggest",
            "recommend",
        ])
    {
        return Some("recommendation");
    }
    if any(&["we", "i", "you"])
        && has(&[
            "could we investigate",
            "can we investigate",
            "could i investigate",
            "could we analyse",
            "could we analyze",
            "can we analyse",
            "can we analyze",
            "could we look into",
            "can we look into",
            "could we explore",
            "what analyses",
        ])
    {
        return Some("possibilities");
    }
    (any(&["interesting", "notable", "unusual", "noteworthy"])
        || has(&["stands out", "do you notice", "did you notice"]))
    .then_some("observations")
}

/// A request to change something outside: refused before any model is asked.
pub fn external_write(text: &str) -> bool {
    let mut w = words(text);
    while w.first().is_some_and(|x| {
        [
            "please", "can", "could", "you", "yes", "okay", "ok", "now", "then", "just", "and",
        ]
        .contains(&x.as_str())
    }) {
        w.remove(0);
    }
    let Some(first) = w.first().map(String::as_str) else {
        return false;
    };
    let object = w.get(1).map(String::as_str);
    match first {
        "forward" | "delete" | "unsubscribe" | "archive" => true,
        "send" => object != Some("me"),
        "wipe" | "erase" | "remove" => w.iter().any(|x| {
            ["project", "record", "email", "message", "inbox", "mailbox"].contains(&x.as_str())
        }),
        "mark" | "label" | "move" => w
            .iter()
            .any(|x| ["email", "message", "it", "that", "this"].contains(&x.as_str())),
        _ => false,
    }
}

/// Asked about a kind of thing in general, or told not to look anything up.
pub fn general_question(text: &str) -> bool {
    let t = format!(" {} ", words(text).join(" "));
    [
        "what is a ",
        "what is an ",
        "what's a ",
        "what's an ",
        "how does a ",
        "how does an ",
    ]
    .iter()
    .any(|p| t.trim_start().starts_with(p))
        || [
            " in general ",
            " don't look ",
            " do not look ",
            " no searching ",
            " generally speaking ",
        ]
        .iter()
        .any(|p| t.contains(p))
}

/// A reply that says the assistant cannot get at, or does not hold, what was asked about.
pub fn disclaims_access(text: &str) -> bool {
    let t = text.to_lowercase().replace('\u{2019}', "'");
    [
        "don't have access",
        "do not have access",
        "don't have direct access",
        "have no access",
        "can't access",
        "cannot access",
        "not able to access",
        "unable to access",
        "don't have the specific",
        "don't have specific",
        "don't have any information",
        "don't have information",
        "do not have information",
        "don't have that information",
    ]
    .iter()
    .any(|p| t.contains(p))
}

/// A question about what the assistant can do, not about anything in a file.
pub fn asks_about_assistant(text: &str) -> bool {
    let t = format!("{} ", words(text).join(" "));
    ["can you ", "could you ", "do you ", "are you ", "have you "]
        .iter()
        .any(|p| t.starts_with(p))
}

/// The message asks to be told something: a question, or a request to look. Only such a message has a reply about the
/// documents checked against a search.
pub fn asks_to_be_told(said: &str) -> bool {
    super::execute::is_question(said)
        || said.trim_end().ends_with('?')
        || words(said).iter().take(3).any(|w| {
            matches!(
                w.as_str(),
                "check"
                    | "find"
                    | "look"
                    | "search"
                    | "tell"
                    | "show"
                    | "list"
                    | "confirm"
                    | "summarise"
                    | "summarize"
            )
        })
}

/// A sentence that says what the person's documents hold or do not hold. Offers ("I can search your files") are not.
pub fn claims_about_documents(text: &str) -> bool {
    text.split(['.', '!', '?', ';', '\n']).any(|sentence| {
        let w = words(&sentence.replace('\u{2019}', "'"));
        // What follows a "Sure," or "Of course," is what the sentence does.
        let lead = w
            .iter()
            .take_while(|w| {
                matches!(
                    w.as_str(),
                    "sure"
                        | "yes"
                        | "of"
                        | "course"
                        | "certainly"
                        | "okay"
                        | "ok"
                        | "absolutely"
                        | "but"
                        | "and"
                        | "so"
                        | "do"
                        | "not"
                        | "worry"
                        | "no"
                        | "problem"
                )
            })
            .count();
        let t = format!(" {} ", w[lead..].join(" "));
        let offered = [
            " i can ",
            " i could ",
            " would you ",
            " should i ",
            " shall i ",
            " ask me ",
            " if you ",
        ]
        .iter()
        .any(|p| t.starts_with(p))
            && !t.starts_with(" i could not ")
            && !t.starts_with(" i can not ");
        // What the assistant will or will not do to the files is not what is in them.
        let own_doing = matches!(w.get(lead).map(String::as_str), Some("i" | "i'll"))
            && w.iter().skip(lead + 1).take(4).any(|v| {
                matches!(
                    v.as_str(),
                    "change"
                        | "edit"
                        | "delete"
                        | "remove"
                        | "modify"
                        | "move"
                        | "touch"
                        | "send"
                        | "share"
                        | "write"
                        | "alter"
                        | "rename"
                )
            });
        let held = w.iter().enumerate().any(|(i, noun)| {
            matches!(
                noun.as_str(),
                "documents" | "document" | "files" | "records" | "library" | "paperwork"
            ) && w[i.saturating_sub(3)..i].iter().any(|d| {
                matches!(
                    d.as_str(),
                    "your" | "the" | "these" | "those" | "imported" | "uploaded" | "indexed"
                )
            })
        });
        let says = w.iter().any(|v| {
            matches!(
                v.as_str(),
                "cover"
                    | "covers"
                    | "contain"
                    | "contains"
                    | "mention"
                    | "mentions"
                    | "list"
                    | "lists"
                    | "include"
                    | "includes"
                    | "say"
                    | "says"
                    | "state"
                    | "states"
                    | "specify"
                    | "specifies"
                    | "show"
                    | "shows"
                    | "address"
                    | "addresses"
                    | "describe"
                    | "describes"
                    | "no"
                    | "not"
                    | "none"
                    | "nothing"
                    | "don't"
                    | "doesn't"
                    | "isn't"
                    | "aren't"
                    | "couldn't"
                    | "didn't"
                    | "can't"
                    | "cannot"
                    | "found"
            )
        });
        !offered && !own_doing && held && says
    })
}

/// Wording that says an answer was read from somewhere.
pub fn claims_a_source(text: &str) -> bool {
    let t = format!(" {} ", words(text).join(" "));
    let sources = [
        "record", "report", "note", "notes", "document", "file", "screen", "page", "entry",
    ];
    let reads = [
        "says",
        "say",
        "shows",
        "show",
        "states",
        "mentions",
        "mention",
        "notes",
        "lists",
        "indicates",
        "warns",
        "flags",
        "highlights",
    ];
    sources.iter().any(|s| {
        reads.iter().any(|r| t.contains(&format!(" the {s} {r} ")))
            || [
                " according to the ",
                " based on the ",
                " as shown in the ",
                " from the ",
            ]
            .iter()
            .any(|l| {
                // "Based on the notes you take" and "from the page one" are about no record of the user's.
                let found = format!("{l}{s} ");
                t.match_indices(&found).any(|(i, _)| {
                    let next = t[i + found.len()..].split(' ').next().unwrap_or("");
                    !matches!(next, "you" | "one" | "you'd" | "you'll")
                })
            })
    })
}

/// "Say that more simply": about the answer just given, whatever else the conversation holds.
pub fn asks_simpler(text: &str) -> bool {
    let t = text.to_lowercase();
    [
        "simpl",
        "plain english",
        "plain words",
        "shorter",
        "in short",
        "briefly",
        "the gist",
    ]
    .iter()
    .any(|w| t.contains(w))
}

/// "When is the deadline?" and nothing that says of what.
pub fn bare_deadline(text: &str) -> bool {
    let w = words(text);
    w.iter().any(|w| w == "deadline" || w == "due")
        && w.iter().all(|w| {
            [
                "when", "what", "s", "is", "the", "deadline", "due", "it", "date", "and", "so",
                "okay", "ok",
            ]
            .contains(&w.as_str())
        })
}

/// A summary leaves things out; "more simply" must not.
pub fn asks_summary(text: &str) -> bool {
    let t = text.to_lowercase();
    ["shorter", "in short", "summar", "briefly", "the gist"]
        .iter()
        .any(|w| t.contains(w))
}

/// Words that say the request is about something particular.
pub fn definite(text: &str) -> bool {
    words(text)
        .iter()
        .any(|w| ["the", "our", "my", "this", "these", "that", "their", "we"].contains(&w.as_str()))
}

/// A question after one particular fact, which an overview of a file would not answer.
pub fn asks_for_a_fact(text: &str) -> bool {
    let joined = format!(" {} ", words(text).join(" "));
    [
        " how many ",
        " how much ",
        " how long ",
        " how often ",
        " when ",
        " who ",
        " where ",
    ]
    .iter()
    .any(|p| joined.contains(p))
}

pub fn about_mail(text: &str) -> bool {
    words(text)
        .iter()
        .any(|w| ["email", "emails", "inbox", "mail", "mailbox", "sender"].contains(&w.as_str()))
}

/// Stems of the words that carry the subject.
pub fn subject(text: &str) -> Vec<String> {
    words(text)
        .into_iter()
        .filter(|w| w.len() > 2 && !STOP.contains(&w.as_str()))
        .map(|w| w.chars().take(5).collect())
        .collect()
}

/// A rewritten question still asks about what the user asked about: at least half of their subject words survive.
pub fn keeps_subject(said: &str, rewritten: &str) -> bool {
    let want = subject(said);
    let have = subject(rewritten);
    want.is_empty() || want.iter().filter(|w| have.contains(w)).count() * 2 >= want.len()
}

/// Whether two texts are about anything in common: a figure, month, file, or subject word.
pub fn related(a: &str, b: &str) -> bool {
    let (x, y) = (anchors(a), anchors(b));
    let s = subject(b);
    x.iter().any(|w| y.contains(w)) || subject(a).iter().any(|w| s.contains(w))
}

/// A figure specific enough that repeating it is repeating a fact: it has a unit, a fraction, or at least three digits.
fn specific(f: &Figure) -> bool {
    f.unit.is_some() || f.number.contains('.') || f.number.trim_start_matches('-').len() >= 3
}

/// The figures in a model-written reply that it may not state on its own authority: one that a verified result returned,
/// or (once documents have been consulted) any money amount. Figures the user said themselves are theirs to repeat.
pub fn unchecked_figures(
    reply: &str,
    said_by_user: &str,
    verified: &[Figure],
    documents_in_play: bool,
) -> Vec<String> {
    let theirs = figures(said_by_user);
    figures(reply)
        .into_iter()
        .filter(|f| !theirs.iter().any(|t| t.number == f.number))
        .filter(|f| {
            (specific(f) && verified.iter().any(|v| v.number == f.number))
                || (documents_in_play && f.unit.as_deref().is_some_and(|u| u != "percent"))
        })
        .map(|f| f.number)
        .collect()
}

/// Six words in a row taken from a checked answer: its wording is being passed on.
pub fn shares_phrase(reply: &str, checked: &str) -> bool {
    let (r, c) = (words(reply), words(checked));
    c.windows(6).any(|w| r.windows(6).any(|x| x == w))
}

/// A very short spoken utterance that the recogniser itself was unsure of, in the middle of a conversation.
pub fn doubtful(
    utterance: &str,
    confidence: Option<f64>,
    second: Option<&str>,
    mid_conversation: bool,
) -> bool {
    let w = words(utterance);
    if !mid_conversation || w.is_empty() || w.len() > 2 || !anchors(utterance).is_empty() {
        return false;
    }
    const PLAIN: [&str; 16] = [
        "yes", "no", "stop", "cancel", "thanks", "thank", "okay", "ok", "hello", "hi", "why",
        "how", "more", "continue", "sure", "go",
    ];
    if w.iter().any(|x| PLAIN.contains(&x.as_str())) {
        return false;
    }
    confidence.is_some_and(|c| c < 0.6)
        || second.is_some_and(|s| !s.trim().is_empty() && words(s) != w)
}

/// "Say that again": answered from the record, never by a model.
pub fn repeat_request(text: &str) -> bool {
    matches!(
        text.to_lowercase().trim_end_matches(['?', '.', '!']).trim(),
        "repeat that"
            | "say that again"
            | "can you repeat that"
            | "please repeat that"
            | "repeat"
            | "what did you just say"
            | "can you say that again"
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_self_contained_question_does_not_lean_and_a_follow_up_does() {
        for q in [
            "What are neural networks?",
            "What was revenue in March?",
            "How did artificial intelligence evolve?",
        ] {
            assert!(!leans(q, false), "{q}");
        }
        for q in [
            "And February?",
            "What about April?",
            "What is the percentage increase between those?",
            "Okay, and the deposit?",
            "No, I meant the notice period",
        ] {
            assert!(leans(q, false), "{q}");
        }
        assert!(leans("the supplier one please now thanks", true));
    }

    #[test]
    fn a_computation_is_recognised_and_stock_closers_are_trimmed() {
        assert!(asks_to_compute("What is the percentage in increase?"));
        assert!(!asks_to_compute("How do glaciers move downhill?"));
        assert_eq!(
            without_closer("I'm well, thanks. How can I assist you today?"),
            "I'm well, thanks."
        );
        assert_eq!(
            without_closer(
                "Tides follow the moon.\n\nLet me know if you'd like more. Feel free to ask!"
            ),
            "Tides follow the moon."
        );
        assert_eq!(without_closer("How can I help?"), "How can I help?");
        assert_eq!(
            without_closer("Which month do you mean?"),
            "Which month do you mean?"
        );
    }

    #[test]
    fn a_rewrite_must_keep_the_subject() {
        assert!(keeps_subject(
            "what was our revenue in March",
            "What was the revenue in March 2026?"
        ));
        assert!(!keeps_subject(
            "what are neural networks",
            "What was revenue in April?"
        ));
        assert!(related(
            "difference between March and April",
            "revenue in April"
        ));
        assert!(!related(
            "what are neural networks",
            "What was April revenue? Revenue was 11200"
        ));
    }

    #[test]
    fn a_reply_may_not_carry_document_figures() {
        let verified = vec![
            Figure {
                number: "10450".into(),
                unit: Some("USD".into()),
            },
            Figure {
                number: "3".into(),
                unit: None,
            },
        ];
        assert_eq!(
            unchecked_figures(
                "March was 10,450 dollars.",
                "keep it simple",
                &verified,
                true
            ),
            ["10450"]
        );
        assert_eq!(
            unchecked_figures("That would be $500.", "explain margins", &verified, true),
            ["500"]
        );
        assert!(unchecked_figures(
            "There are 3 layers, proposed in 1958.",
            "explain neural networks",
            &verified,
            true
        )
        .is_empty());
        assert!(unchecked_figures(
            "Yes, 10450 is what you said.",
            "I said 10450",
            &verified,
            true
        )
        .is_empty());
    }

    #[test]
    fn only_a_short_doubtful_utterance_is_questioned() {
        assert!(doubtful("timber.", Some(0.4), None, true));
        assert!(doubtful("timber.", None, Some("keep it simple"), true));
        assert!(!doubtful("timber.", Some(0.95), Some("Timber"), true));
        assert!(!doubtful("what is timber", Some(0.4), None, true));
        assert!(!doubtful("timber", Some(0.4), None, false));
        assert!(!doubtful("yes", Some(0.2), None, true));
    }

    #[test]
    fn general_advice_is_not_taken_as_quoting_a_file() {
        assert!(!claims_a_source(
            "Make flashcards based on the notes you take."
        ));
        assert!(!claims_a_source("Read it from the page one onwards."));
        assert!(claims_a_source("Based on the notes, the launch is late."));
    }
}

#[cfg(test)]
mod claim_tests {
    use super::claims_about_documents;

    #[test]
    fn saying_what_the_documents_hold_is_told_from_offering_to_look() {
        for claim in [
            "Your imported documents cover marina rules, but none of them list pre-requisites for welding.",
            "There is nothing about welding in your documents.",
            "The files don\u{2019}t mention a deposit.",
            "Couldn\u{2019}t find anything in your documents.",
            "I could not find anything about welding in your documents.",
            "Sure, your files don't mention it.",
        ] {
            assert!(claims_about_documents(claim), "{claim}");
        }
        for other in [
            "I can search your documents and tell you what they say.",
            "Would you like me to check the files?",
            "Sure, I can search your documents and tell you what they say.",
            "Of course, I could check the files if you like.",
            "I will not change your files.",
            "I won't delete any of your documents.",
            "Do not worry, I do not edit your files.",
            "Keep important documents somewhere dry.",
            "Welding usually needs a permit.",
        ] {
            assert!(!claims_about_documents(other), "{other}");
        }
    }
}
