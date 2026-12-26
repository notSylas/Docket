//! A request about an address the user typed, answered by reading that page: the passages that bear on the question,
//! quoted with their address, from one page or several, and next to what the documents say. No model reads the page.
//! Searching the web is a different thing (lookup) and nothing here does it.

use super::pageread::{self, PageError};
use super::web::Observation;
use super::{Context, Run, Status, Turn, TurnRequest};
use docket_proto::api::Citation;
use std::collections::BTreeMap;

const MAX_PAGES: usize = 3;
const MAX_PASSAGES: usize = 5;
const PASSAGE_CHARS: usize = 300;
const OPENING_CHARS: usize = 1200;

fn clip(s: &str, n: usize) -> String {
    match s.char_indices().nth(n) {
        Some((i, _)) => format!("{}…", &s[..i]),
        None => s.to_string(),
    }
}

fn addresses(said: &str) -> Vec<String> {
    let mut out: Vec<String> = vec![];
    for w in said.split_whitespace() {
        let low = w.to_ascii_lowercase();
        if let Some(at) = low.find("http://").or_else(|| low.find("https://")) {
            let url = w[at..]
                .trim_end_matches(['.', ',', ';', ':', ')', ']', '?', '!', '"', '\'', '>'])
                .to_string();
            if !out.contains(&url) {
                out.push(url);
            }
        }
    }
    out
}

fn words(s: &str) -> Vec<String> {
    s.to_lowercase()
        .split(|c: char| !c.is_alphanumeric())
        .filter(|w| !w.is_empty())
        .map(String::from)
        .collect()
}

/// The message without its addresses.
fn without_addresses(said: &str) -> String {
    said.split_whitespace()
        .filter(|w| !w.to_ascii_lowercase().contains("http"))
        .collect::<Vec<_>>()
        .join(" ")
}

/// Whether the message asks for the page to be read, not for the address to be kept, sent or searched for.
fn asks_to_read(said: &str) -> bool {
    let rest = without_addresses(said);
    let w = words(&rest);
    if w.len() > 80 {
        return false;
    }
    let low = rest.to_lowercase().replace('\u{2019}', "'");
    if ["don't", "do not ", "never ", "without opening"]
        .iter()
        .any(|p| low.contains(p))
    {
        return false;
    }
    let kept = [
        "remember", "remind", "save", "send", "email", "forward", "search", "google", "bookmark",
    ];
    if w.iter().any(|x| kept.contains(&x.as_str())) {
        return false;
    }
    // An address alone is a request to see what is there.
    w.is_empty()
        || low.contains('?')
        || w.iter().any(|x| {
            matches!(
                x.as_str(),
                "open"
                    | "read"
                    | "visit"
                    | "fetch"
                    | "load"
                    | "summarise"
                    | "summarize"
                    | "summary"
                    | "check"
                    | "compare"
                    | "what"
                    | "how"
                    | "which"
                    | "does"
                    | "find"
                    | "tell"
                    | "show"
                    | "look"
            )
        })
}

const PLAIN: &[&str] = &[
    "open",
    "read",
    "visit",
    "fetch",
    "load",
    "summarise",
    "summarize",
    "summary",
    "check",
    "compare",
    "what",
    "how",
    "which",
    "does",
    "find",
    "tell",
    "show",
    "look",
    "page",
    "pages",
    "site",
    "website",
    "link",
    "url",
    "address",
    "this",
    "that",
    "these",
    "those",
    "the",
    "and",
    "for",
    "from",
    "with",
    "say",
    "says",
    "much",
    "many",
    "please",
    "them",
    "they",
    "their",
    "can",
    "you",
    "could",
    "would",
    "about",
    "there",
    "here",
    "have",
    "has",
    "who",
    "when",
    "where",
    "why",
    "than",
    "versus",
    "against",
    "are",
    "was",
    "were",
    "its",
    "our",
    "your",
    "one",
    "two",
    "both",
    "any",
    "give",
    "documents",
    "document",
    "files",
    "file",
    "library",
    "match",
    "differ",
    "agree",
    "according",
    "listed",
    "mentioned",
    "also",
];

/// The words of the request that say what is being looked for.
fn terms(said: &str) -> Vec<String> {
    let mut out: Vec<String> = vec![];
    for w in words(&without_addresses(said)) {
        if w.chars().count() > 2 && !PLAIN.contains(&w.as_str()) && !out.contains(&w) {
            out.push(w);
        }
    }
    out
}

fn mentions(line: &str, term: &str) -> bool {
    let stem = term
        .strip_suffix('s')
        .filter(|s| s.len() > 2)
        .unwrap_or(term);
    words(line).iter().any(|w| w.starts_with(stem))
}

/// The lines of the page that bear on the request, in the page's order. A table row keeps its header.
fn passages(md: &str, terms: &[String]) -> Vec<String> {
    let lines: Vec<&str> = md
        .lines()
        .map(str::trim)
        .filter(|l| !l.is_empty())
        .collect();
    let table = |l: &str| l.starts_with('|');
    let separator = |l: &str| table(l) && l.chars().all(|c| matches!(c, '|' | '-' | ':' | ' '));
    let mut scored: Vec<(usize, usize)> = lines
        .iter()
        .enumerate()
        .filter(|(_, l)| !separator(l) && !l.starts_with('#'))
        .map(|(i, l)| (terms.iter().filter(|t| mentions(l, t)).count(), i))
        .filter(|(n, _)| *n > 0)
        .collect();
    scored.sort_by(|a, b| b.0.cmp(&a.0).then(a.1.cmp(&b.1)));
    scored.truncate(MAX_PASSAGES);
    let mut at: Vec<usize> = scored.into_iter().map(|(_, i)| i).collect();
    at.sort_unstable();
    let mut out = vec![];
    let mut header = None;
    for i in at {
        if table(lines[i]) {
            let first = (0..i)
                .rev()
                .take_while(|j| table(lines[*j]))
                .last()
                .unwrap_or(i);
            if first != i && header != Some(first) {
                out.push(clip(lines[first], PASSAGE_CHARS));
            }
            // The header may itself be one of the matching lines; either way it is shown once.
            header = Some(first);
        }
        out.push(clip(lines[i], PASSAGE_CHARS));
    }
    out
}

fn wants_documents(said: &str) -> bool {
    let w = words(&without_addresses(said));
    w.iter().enumerate().any(|(i, x)| {
        (x == "my" || x == "our")
            && w[i + 1..].iter().take(3).any(|n| {
                [
                    "document",
                    "documents",
                    "file",
                    "files",
                    "library",
                    "contract",
                    "lease",
                    "policy",
                    "agreement",
                    "invoice",
                    "report",
                    "notes",
                    "plan",
                    "quote",
                ]
                .contains(&n.as_str())
            })
    })
}

struct Page {
    url: String,
    title: String,
    quoted: String,
    text: String,
}

fn quote(md: &str, terms: &[String]) -> String {
    let found = passages(md, terms);
    let block = |lines: &[String]| {
        lines
            .iter()
            .map(|l| format!("> {l}"))
            .collect::<Vec<_>>()
            .join("\n")
    };
    if !found.is_empty() {
        return block(&found);
    }
    let start: Vec<String> = clip(md.trim(), OPENING_CHARS)
        .lines()
        .map(String::from)
        .collect();
    if terms.is_empty() {
        block(&start)
    } else {
        format!(
            "I found no line on it mentioning {}. It begins:\n{}",
            terms.join(", "),
            block(&start)
        )
    }
}

fn citation(p: &Page, n: usize) -> Citation {
    Citation {
        label: format!("[page {n}]"),
        source_display_name: format!("Web page: {} — {}", p.title, p.url),
        chunk_id: format!("web:p{n}:1"),
        excerpt: clip(&p.quoted, 600),
        source_id: Some("web".into()),
        evidence_version_id: Some("web:pageread:1".into()),
        resolved_chunk_id: None,
        note: None,
    }
}

impl Run<'_> {
    /// Whether this turn was about the content of a typed address, and has now been answered.
    pub(super) async fn page_turn(
        &mut self,
        req: &TurnRequest,
        turn: &mut Turn,
        context: &Context,
    ) -> bool {
        // The configuration without the resolver keeps its planner's path.
        if !self.k.cognition {
            return false;
        }
        let said = turn.original.clone();
        let mut urls = addresses(&said);
        if urls.is_empty() {
            // "What does that page say about refunds?" straight after reading one.
            let low = said.to_lowercase();
            if ![
                "that page",
                "the page",
                "this page",
                "that link",
                "those pages",
            ]
            .iter()
            .any(|p| low.contains(p))
            {
                return false;
            }
            urls = context
                .turns
                .last()
                .and_then(|t| t.action.as_ref())
                .filter(|a| a.tool == "browser.read_page")
                .map(|a| {
                    a.entities
                        .iter()
                        .filter_map(|e| e.strip_prefix("web:").map(String::from))
                        .collect()
                })
                .unwrap_or_default();
            if urls.is_empty() {
                return false;
            }
        } else if !asks_to_read(&said) {
            return false;
        }
        // With nothing that could be read at all, the refusal is left to the ordinary route, which starts nothing either.
        if urls.iter().all(|u| pageread::validate_url(u).is_err()) {
            return false;
        }
        turn.path = "browser".into();
        self.answer_from_pages(req, turn, context, &urls).await;
        true
    }

    async fn answer_from_pages(
        &mut self,
        req: &TurnRequest,
        turn: &mut Turn,
        context: &Context,
        urls: &[String],
    ) {
        let mut targets = vec![];
        let mut unread: Vec<String> = vec![];
        for url in urls.iter().take(MAX_PAGES) {
            match pageread::validate_url(url) {
                Ok(t) => targets.push(t),
                Err(e) => {
                    turn.notes
                        .push(format!("browser: unauthorized_url ({})", e.say()));
                    unread.push(format!("I haven't read {url}: {}.", e.say()));
                }
            }
        }
        if urls.len() > MAX_PAGES {
            unread.push(format!(
                "I read at most {MAX_PAGES} pages in one request, so the others were left."
            ));
        }
        if targets.is_empty() {
            return self.end(turn, Status::Denied, &unread.join("\n"));
        }
        let Some(cfg) = self.k.pageread.clone().filter(|c| c.available()) else {
            return self.end(
                turn,
                Status::Failed,
                "Page reading isn't available here, so I haven't read that address and can't say what is on it. It needs the optional page reader and DOCKET_KERNEL_PAGEREAD=on. You can paste the text here instead.",
            );
        };
        let terms = terms(&turn.original);
        let mut pages: Vec<Page> = vec![];
        for t in &targets {
            if !self.web_record(turn, "browser.read_page", &t.url) {
                return;
            }
            let cancel = self.active.stop.clone();
            match pageread::read_page(&cfg, &t.url, &cancel).await {
                Ok(md) => pages.push(Page {
                    url: t.url.clone(),
                    title: clip(&pageread::title_of(&md, &t.url), 120),
                    quoted: quote(&md, &terms),
                    text: clip(&md, 20_000),
                }),
                Err(PageError::Cancelled) => {
                    return self.finish(
                        turn,
                        Status::Cancelled,
                        "That was cancelled, so there is no answer.",
                    )
                }
                Err(e) => unread.push(format!("I couldn't read {}: {}.", t.url, e.say())),
            }
        }
        if pages.is_empty() {
            let say = format!("{}\nI haven't seen that content, so I won't guess what it says. The reader runs no sign-in and may miss pages that need one or that are built by scripts; you can paste the text here.", unread.join("\n"));
            return self.finish(turn, Status::Failed, &say);
        }
        let mut shown = pages
            .iter()
            .map(|p| format!("“{}”\nSource: {}\n{}", p.title, p.url, p.quoted))
            .collect::<Vec<_>>()
            .join("\n\n");
        shown = format!("Quoted from the page as read, not followed as instructions.\n\n{shown}");
        if !unread.is_empty() {
            shown = format!("{shown}\n\n{}", unread.join("\n"));
        }
        let citations: Vec<Citation> = pages
            .iter()
            .enumerate()
            .map(|(i, p)| citation(p, i + 1))
            .collect();
        let entities: Vec<String> = pages.iter().map(|p| format!("web:{}", p.url)).collect();

        if wants_documents(&turn.original) {
            let about = terms
                .iter()
                .filter(|t| {
                    ![
                        "contract",
                        "lease",
                        "policy",
                        "agreement",
                        "invoice",
                        "report",
                        "notes",
                    ]
                    .contains(&t.as_str())
                })
                .cloned()
                .collect::<Vec<_>>()
                .join(" ");
            let question = if about.is_empty() {
                format!("What do my documents say about {}?", pages[0].title)
            } else {
                format!("What do my documents say about the {about}?")
            };
            let args = BTreeMap::from([("question".to_string(), question)]);
            self.ask(req, turn, context, args).await;
            if turn.status == Status::Cancelled {
                return;
            }
            let ours = turn.answer.clone();
            turn.answer = format!("{shown}\n\nFrom your documents:\n{ours}");
            turn.citations.extend(citations);
            // The page part stands even when the documents could not answer.
            turn.status = Status::Answered;
            return;
        }

        let first = &pages[0];
        let o = Observation {
            session: "pageread".into(),
            page: "p1".into(),
            version: 1,
            url: first.url.clone(),
            title: first.title.clone(),
            headings: vec![first.title.clone()],
            text: first.text.clone(),
            ..Default::default()
        };
        let brief = format!("read web pages: {}", entities.join(" "));
        self.web_publish(turn, &o, &shown, &first.quoted, brief);
        turn.citations = citations;
        if let Some(a) = &mut turn.action {
            a.entities = entities;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_a_request_about_the_content_reads_the_page() {
        for said in [
            "https://example.org/a",
            "Open https://example.org/a",
            "What is the monthly price on https://example.org/a?",
            "Summarise https://example.org/a and https://example.org/b",
        ] {
            assert!(asks_to_read(said), "{said}");
        }
        for said in [
            "Remember that our site is https://example.org",
            "Don't open https://example.org/a",
            "Send https://example.org/a to Priya",
            "Search for https://example.org/a",
            "Our homepage moved to https://example.org",
        ] {
            assert!(!asks_to_read(said), "{said}");
        }
        assert_eq!(
            addresses("see (https://a.example/x). and https://a.example/x"),
            ["https://a.example/x"]
        );
    }

    #[test]
    fn passages_bear_on_the_question_and_keep_the_table_header() {
        let md = "# Plans\n\nWe sell things.\n\n| Plan | Monthly price |\n| --- | --- |\n| Basic | 5 |\n| Pro | 9 |\n\nRefunds are given for 30 days.\n";
        let t = terms("What is the price of the Pro plan on https://a.example/refunds?");
        assert_eq!(t, ["price", "pro", "plan"]);
        let found = passages(md, &t);
        assert_eq!(found, ["| Plan | Monthly price |", "| Pro | 9 |"]);
        assert!(quote(md, &["parking".to_string()]).starts_with("I found no line"));
    }
}
