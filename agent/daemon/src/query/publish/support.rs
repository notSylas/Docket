//! The publication proof for generated prose (port of `query/prose_support.py`). A draft is published only when every line of
//! it is established by a cited passage; otherwise the passages themselves are quoted, in full, as a limited answer.
//!
//! Stricter than Python in two places, because the citation audit's entity and period binding is not ported: a figure
//! statement needs one passage sentence that states every content word of the claim in the same order, and a question that
//! asks to select or aggregate (highest, total, average ...) accepts only whole source sentences.

use super::citations::ABSTENTION;
use super::paraphrase;
use super::text::{
    contains, figures, find_all, is_match, re, replace_all, segments, sentence_spans, without_tags,
    CITATION_TAG,
};
use docket_core::audit::dates::canonical_dates;
use docket_core::audit::text::canonical_numbers;
use docket_core::decimal::Decimal;
use docket_core::derive::Derivation;
use std::collections::BTreeSet;

const MAX_QUOTATION_CHARS: usize = 16_000;
const ARTICLES: [&str; 5] = ["a", "an", "the", "each", "every"];
/// Words a restatement may add to what the passage prints: nothing here negates, compares, qualifies or relates two things.
const NEUTRAL: &str = " a an the of in for on at to was were is are be had has it its their this that as per by with and amount value figure rate report result data shown table according ";
const UNITS: &str = " day week month year hour minute gbp usd eur inr percent per ";

/// A cited passage as it may support a claim: `text` holds no instruction-like sentence.
#[derive(Debug, Clone)]
pub struct Support {
    pub chunk_id: String,
    pub label: String,
    pub section: Option<String>,
    pub text: String,
}

pub struct Proven {
    pub answer: String,
    pub cited: Vec<String>,
    /// The draft was not established; the answer quotes the passages instead.
    pub limited: bool,
    /// Statements no passage establishes were left out of the draft.
    pub omitted: bool,
    /// The draft itself left part of the question unanswered.
    pub unanswered: bool,
}

fn neutral(word: &str) -> bool {
    NEUTRAL.contains(&format!(" {word} "))
}

fn article(word: &str) -> bool {
    ARTICLES.contains(&word)
}

pub(super) fn tokens(text: &str) -> Vec<String> {
    // the "A" of "Plan A" is a name, not an article; a currency sign is part of the figure ("$5" is not "£5")
    let text = replace_all(re!(r"(?<=[a-z] )A\b(?!-)"), &without_tags(text), "Aname")
        .replace('\u{2212}', "-")
        .replace('£', " gbp ")
        .replace('€', " eur ")
        .replace('₹', " inr ")
        .replace('$', " dollarsign ")
        .to_lowercase();
    let text = replace_all(re!(r"\bfy\s?(\d{4})\b"), &text, "full year $1");
    let text = canonical_numbers(&canonical_dates(&text));
    let mut text = text;
    for (word, n) in [("first", 1), ("second", 2), ("third", 3), ("fourth", 4)] {
        text = text.replace(&format!("{word} quarter"), &format!("q{n}"));
    }
    let mut out = vec![];
    // every letter, mark and number of every script is a token: what is dropped here would go unproven. Scripts written
    // without spaces are read one character at a time.
    for t in find_all(
        re!(
            r"(?<![\p{L}\p{M}\p{N}])-?\d+(?:[.,:]\d+)*%?|[\p{Han}\p{Hiragana}\p{Katakana}\p{Thai}]|(?:(?![\p{Han}\p{Hiragana}\p{Katakana}\p{Thai}])[\p{L}\p{M}])+\d*|\d+|%|\p{N}"
        ),
        &text,
    ) {
        if t == "%" {
            out.push("percent".into());
        } else if let Some(n) = t.strip_suffix('%') {
            out.push(n.replace(',', ""));
            out.push("percent".into());
        } else if t.starts_with(|c: char| c.is_ascii_digit() || c == '-') {
            out.push(t.replace(',', ""));
        } else if t.len() > 3 && t.ends_with('s') && !t.ends_with("ss") {
            out.push(t[..t.len() - 1].to_string());
        } else {
            out.push(t.to_string());
        }
    }
    out
}

/// The English word rules (negation, qualifiers, comparison) cannot read a claim written in another script, so such a
/// claim is established only by being a whole sentence of the passage.
fn foreign(claim: &str) -> bool {
    is_match(re!(r"(?![\p{Latin}\p{Common}\p{Inherited}])\p{L}"), claim)
}

/// A line without citation tags, list markers or emphasis.
fn plain(line: &str) -> String {
    let line = replace_all(&CITATION_TAG, line, "")
        .replace("**", "")
        .replace('`', "");
    replace_all(re!(r"^\s*(?:[-*•]\s+|\d+[.)]\s+)"), &line, "")
        .trim()
        .to_string()
}

/// The headings a passage's location line may name: "Section: A > B; Table: t (page 2)" or "Location: f.md > A, lines 1-3".
fn headings(section: &str) -> Vec<&str> {
    let section = section.trim();
    let path = if let Some(path) = section.strip_prefix("Section: ") {
        let path = path.split_once("; Table: ").map_or(path, |p| p.0);
        path.rsplit_once(" (page").map_or(path, |p| p.0)
    } else if let Some(path) = section.strip_prefix("Location: ") {
        let path = path.split_once(" > ").map_or("", |p| p.1);
        path.rsplit_once(", ").map_or(path, |p| p.0)
    } else {
        section
    };
    path.split(" > ")
        .map(str::trim)
        .filter(|h| !h.is_empty())
        .collect()
}

/// A section stored as one line "## Heading Body ..." has its own heading split off, never one that limits what follows.
fn heading_apart(passage: &Support) -> String {
    let mut text = passage.text.clone();
    for heading in headings(passage.section.as_deref().unwrap_or("")) {
        if is_match(
            re!(
                r"(?i)\b(?:except\w*|exclu\w*|not|never|prohibit\w*|forbid\w*|former\w*|previous\w*|superseded|withdrawn|draft|proposed|example)\b"
            ),
            heading,
        ) {
            continue;
        }
        for marks in 1..=6 {
            let prefix = format!("{} {heading} ", "#".repeat(marks));
            text = text.replace(&prefix, &format!("{}\n\n", prefix.trim_end()));
        }
    }
    text
}

/// Says that something is not, or is no longer, in force.
fn not_in_force(text: &str) -> bool {
    is_match(
        re!(
            r"(?i)\b(?:withdrawn|superseded|obsolete|rescinded|repealed|revoked|discontinued|proposed|draft|no longer (?:appl\w+|in (?:force|effect|use)|valid)|not (?:yet )?(?:approved|in force|adopted|agreed))\b"
        ),
        text,
    )
}

/// Says so of the text after it: "Proposed changes, not yet approved:", "The following rules were withdrawn".
fn governs(line: &str) -> bool {
    not_in_force(line)
        && (line.trim_end().ends_with(':')
            || is_match(
                re!(
                    r"(?i)^\W*status\s*:|\b(?:following|below|these|this (?:section|part|chapter|list|page|document|policy|schedule))\b"
                ),
                line,
            ))
}

/// The source sentences a claim may be proven from. None that stands under a heading or a statement saying that what
/// follows is withdrawn, superseded or only proposed.
pub(super) fn sentences(passage: &Support) -> Vec<String> {
    let mut out = read(passage);
    out.retain(|s| !s.1);
    out.into_iter().map(|s| s.0).collect()
}

/// Source sentences, each with whether it stands under such a notice. A wrapped line is not a boundary; blank, heading
/// and table lines are.
fn read(passage: &Support) -> Vec<(String, bool)> {
    let text = heading_apart(passage);
    let mut out = vec![];
    let mut block = String::new();
    // the heading level that ends what a notice covers: 0 is none in force
    let mut under: Option<usize> = None;
    let flush = |block: &mut String, out: &mut Vec<(String, bool)>, under: &mut Option<usize>| {
        let joined = block.split_whitespace().collect::<Vec<_>>().join(" ");
        for (a, b) in sentence_spans(&joined) {
            // the number of a list item is not part of what it says
            let sentence = replace_all(re!(r"^\d{1,2}[.)]\s+"), &joined[a..b], "");
            if sentence.is_empty() {
                continue;
            }
            // the notice itself can be said: it says what it is
            out.push((sentence.clone(), under.is_some()));
            if under.is_none() && governs(&sentence) {
                *under = Some(usize::MAX);
            }
        }
        block.clear();
    };
    for line in text.lines() {
        if line.starts_with('#') {
            flush(&mut block, &mut out, &mut under);
            let level = line.chars().take_while(|c| *c == '#').count();
            // a heading at the notice's level or above ends what it covers
            if under.is_some_and(|u| level <= u) {
                under = None;
            }
            if under.is_none() && not_in_force(line) {
                under = Some(level);
            }
        } else if line.trim().is_empty() || line.starts_with('|') {
            flush(&mut block, &mut out, &mut under);
        } else {
            block.push_str(line);
            block.push('\n');
            if line.trim_end().ends_with(':') && governs(line) {
                flush(&mut block, &mut out, &mut under);
            }
        }
    }
    flush(&mut block, &mut out, &mut under);
    out
}

/// A table that stands under such a notice proves no cell.
fn table_not_in_force(passage: &Support) -> bool {
    let before = passage.text.split("\n|").next().unwrap_or("");
    before
        .lines()
        .any(|l| (l.starts_with('#') && not_in_force(l)) || governs(l))
}

/// The claim is a whole sentence of the passage, and the next sentence does not open an exception to it.
fn extractive(claim: &str, passage: &Support) -> bool {
    let words = |s: &str| {
        tokens(s)
            .into_iter()
            .filter(|t| !article(t))
            .collect::<Vec<_>>()
    };
    // punctuation inside a sentence can move a condition ("no, ..."), so it must agree as well
    let marks = |s: &str| {
        s.trim_end_matches(['.', ':', '。', '।'])
            .chars()
            .filter(|c| ";:?()；：？（）؟".contains(*c))
            .collect::<String>()
    };
    let want = words(claim);
    if want.is_empty() {
        return false;
    }
    let found = sentences(passage);
    found.iter().enumerate().any(|(i, sentence)| {
        words(sentence) == want
            && marks(sentence) == marks(claim)
            && !excepted(found.get(i + 1).map_or("", String::as_str))
    })
}

/// A sentence that opens an exception to the one before it.
pub(super) fn excepted(next: &str) -> bool {
    is_match(
        re!(
            r"(?i)^\W*(?:however|but|except|unless|only|provided|notwithstanding|nevertheless|that said|subject to|not\b|exceptions?\b|(?:this|these|that|the above)\b[^.]{0,40}?\b(?:not|only|except|unless|no longer)\b)"
        ),
        next,
    )
}

/// A whole sentence of the passage, as printed or in other words.
fn said_by(claim: &str, passage: &Support) -> bool {
    extractive(claim, passage) || paraphrase::restated(claim, passage, &context(passage))
}

/// Two or more whole sentences joined into one claim: the passages that say them, when every part is said.
fn joined<'a>(claim: &str, pool: &[&'a Support]) -> Option<Vec<&'a Support>> {
    paraphrase::parts(claim)?
        .iter()
        .map(|part| {
            let part = part.trim_end_matches('.');
            pool.iter().find(|c| said_by(part, c)).copied()
        })
        .collect()
}

struct Row {
    group: String,
    label: String,
    cells: Vec<(String, String)>,
}

fn markdown_tables(text: &str) -> Vec<Vec<Row>> {
    let mut tables = vec![];
    let lines: Vec<&str> = text.lines().collect();
    let mut i = 0;
    while i < lines.len() {
        if !lines[i].trim_start().starts_with('|') {
            i += 1;
            continue;
        }
        let mut block: Vec<Vec<String>> = vec![];
        while i < lines.len() && lines[i].trim_start().starts_with('|') {
            block.push(
                lines[i]
                    .trim()
                    .trim_matches('|')
                    .split('|')
                    .map(|c| c.trim().trim_matches('*').trim().to_string())
                    .collect(),
            );
            i += 1;
        }
        if block.len() < 3
            || !block[1]
                .iter()
                .all(|c| c.chars().all(|x| "-: ".contains(x)))
        {
            continue;
        }
        let header = block[0].clone();
        let (mut rows, mut group) = (vec![], String::new());
        for cells in &block[2..] {
            if cells.len() != header.len() || cells[0].is_empty() {
                continue;
            }
            if cells[1..].iter().all(String::is_empty) {
                group = cells[0].clone();
                continue;
            }
            rows.push(Row {
                group: group.clone(),
                label: cells[0].clone(),
                cells: header[1..]
                    .iter()
                    .cloned()
                    .zip(cells[1..].iter().cloned())
                    .collect(),
            });
        }
        tables.push(rows);
    }
    // the spreadsheet record form: "Sheet: s | Row: n" then one "Column: value" line each
    if lines
        .first()
        .is_some_and(|l| is_match(re!(r"^Sheet: .*\| Row: \d+\s*$"), l))
    {
        let pairs: Vec<(String, String)> = lines[1..]
            .iter()
            .filter_map(|l| l.split_once(':'))
            .map(|(a, b)| (a.trim().to_string(), b.trim().to_string()))
            .collect();
        if pairs.len() >= 2 {
            tables.push(vec![Row {
                group: String::new(),
                label: pairs[0].1.clone(),
                cells: pairs[1..].to_vec(),
            }]);
        }
    }
    tables
}

/// Markdown table lines as "Heading: value; ..." rows, so that a quotation is readable. Other lines are left as they are.
fn as_rows(lines: Vec<String>) -> Vec<String> {
    let cells = |line: &str| -> Vec<String> {
        line.trim()
            .trim_matches('|')
            .split('|')
            .map(|c| c.trim().trim_matches('*').trim().to_string())
            .collect()
    };
    let rule =
        |line: &str| line.trim().starts_with('|') && line.chars().all(|c| "|-: ".contains(c));
    let mut out = vec![];
    let mut head: Option<Vec<String>> = None;
    for (i, line) in lines.iter().enumerate() {
        if !line.trim_start().starts_with('|') {
            head = None;
            out.push(line.clone());
        } else if rule(line) {
        } else if let Some(head) = &head {
            let row = cells(line);
            if row.len() == head.len() {
                let named: Vec<String> = head
                    .iter()
                    .zip(&row)
                    .filter(|(_, v)| !v.is_empty())
                    .map(|(h, v)| format!("{h}: {v}"))
                    .collect();
                out.push(named.join("; "));
            } else {
                out.push(line.clone());
            }
        } else if lines.get(i + 1).is_some_and(|next| rule(next)) {
            head = Some(cells(line));
        } else {
            out.push(line.clone());
        }
    }
    out
}

/// The words a passage's table is described by: file name, headings and captions, never its prose.
fn context(passage: &Support) -> Vec<String> {
    let inner = passage.label.trim_matches(['[', ']']);
    let name = inner.rsplit_once(" #").map_or(inner, |p| p.0);
    let mut words = vec![name.replace(['_', '.', '-'], " ")];
    words.extend(
        passage
            .text
            .lines()
            .filter(|l| {
                is_match(
                    re!(r"^\s*(?:#|\**Table \d|Amounts (?:are )?in\b|Sheet: )"),
                    l,
                )
            })
            .map(str::to_string),
    );
    tokens(&words.join(" "))
}

/// One printed cell, named by its row label and column heading, in a closed vocabulary.
fn cell_statement(claim: &str, passage: &Support) -> bool {
    let said = tokens(claim);
    let context = context(passage);
    let head: String = passage
        .text
        .lines()
        .filter(|l| is_match(re!(r"^\s*(?:#|\**Table \d)"), l))
        .collect::<Vec<_>>()
        .join(" ");
    let original = !is_match(
        re!(r"(?i)revis|restate|amend|updat|correct|supersed|draft"),
        &format!("{} {head}", passage.label),
    );
    let within = |part: &[String], whole: &[String]| part.iter().all(|t| whole.contains(t));
    if table_not_in_force(passage) {
        return false;
    }
    for rows in markdown_tables(&passage.text) {
        for row in &rows {
            let (label, group) = (tokens(&row.label), tokens(&row.group));
            let repeated = rows
                .iter()
                .filter(|r| r.label.to_lowercase() == row.label.to_lowercase())
                .count()
                > 1;
            if label.is_empty()
                || !within(&label, &said)
                || (repeated && (group.is_empty() || !within(&group, &said)))
            {
                continue;
            }
            let headings: Vec<Vec<String>> = row
                .cells
                .iter()
                .map(|(h, _)| {
                    let mut t = tokens(h);
                    t.sort();
                    t.dedup();
                    t
                })
                .collect();
            let all: Vec<&String> = headings.iter().flatten().collect();
            for ((_, value), words) in row.cells.iter().zip(&headings) {
                let printed: Vec<String> = tokens(value)
                    .into_iter()
                    .filter(|t| t != "percent")
                    .collect();
                let [figure] = printed.as_slice() else {
                    continue;
                };
                if !is_match(re!(r"^-?\d+(?:\.\d+)?$"), figure)
                    || said.iter().filter(|t| *t == figure).count() != 1
                {
                    continue;
                }
                let distinct: Vec<String> = words
                    .iter()
                    .filter(|t| !neutral(t) && all.iter().filter(|a| *a == t).count() == 1)
                    .cloned()
                    .collect();
                if headings.len() > 1 && (distinct.is_empty() || !within(&distinct, &said)) {
                    continue;
                }
                let percent = value.contains('%');
                let allowed = |t: &String| {
                    t == figure
                        || neutral(t)
                        || context.contains(t)
                        || words.contains(t)
                        || label.contains(t)
                        || group.contains(t)
                        || (percent && t == "percent")
                        || (original && t == "original")
                };
                if said.iter().all(allowed) {
                    return true;
                }
            }
        }
    }
    false
}

/// "Maria Lopez approves laptop loans" for the whole sentence "Loans are approved by Maria Lopez" under the heading "Laptops".
fn active_form(claim: &str, passage: &Support) -> bool {
    let said: Vec<String> = tokens(claim).into_iter().filter(|t| !article(t)).collect();
    let heading = tokens(passage.section.as_deref().unwrap_or(""));
    let passive = re!(
        r"^([A-Za-z][\w '-]*?) (?:is|are) ([a-z]+?)(?:d|ed) by ([A-Z][\w.'-]*(?: [A-Z][\w.'-]*)*)\.?$"
    );
    let found = sentences(passage);
    found.iter().enumerate().any(|(i, sentence)| {
        let Ok(Some(m)) = passive.captures(sentence.trim()) else {
            return false;
        };
        if qualifies(sentence)
            || found.get(i + 1).is_some_and(|n| {
                is_match(
                    re!(r"(?i)^\W*(?:however|but|except|unless|only|provided)"),
                    n,
                )
            })
        {
            return false;
        }
        let who = tokens(&m[3]);
        let what: Vec<String> = tokens(&m[1]).into_iter().filter(|t| !article(t)).collect();
        if said.len() <= who.len() + what.len() || !said.starts_with(&who) || !said.ends_with(&what)
        {
            return false;
        }
        let stem = &m[2];
        let forms = tokens(&format!("{stem}s {stem}es {stem}e"));
        forms.contains(&said[who.len()])
            && said[who.len() + 1..said.len() - what.len()]
                .iter()
                .all(|t| heading.contains(t))
    })
}

fn qualifies(text: &str) -> bool {
    is_match(
        re!(
            r"(?i)\b(?:no|not|never|none|neither|nor|without|unless|except|excluding|only|if|cannot|provided that|subject to)\b|n't\b"
        ),
        text,
    )
}

/// How often something is said to happen.
fn cadence(text: &str) -> Vec<String> {
    let every = re!(
        r"(?i)\b(?:(?:each|per|every)\s+(?:calendar\s+|financial\s+)?(hour|day|week|month|quarter|year)|(hour|dai|week|month|quarter|year|annual)(?:ly))\b"
    );
    every
        .captures_iter(text)
        .filter_map(Result::ok)
        .filter_map(|c| {
            c.get(1)
                .or_else(|| c.get(2))
                .map(|m| m.as_str().to_lowercase())
        })
        .map(|w| match w.as_str() {
            "dai" => "day".to_string(),
            "annual" => "year".to_string(),
            _ => w,
        })
        .collect()
}

fn figure_statement(claim: &str, pool: &[&Support], derived: &[(Decimal, Vec<Decimal>)]) -> bool {
    let mut stated = figures(claim);
    let guarded = re!(
        r"(?i)\b(?:no|not|never|none|neither|nor|without|unless|except|excluding|only|if|(?-i:may)|must|shall|should|cannot|can|might|permit\w*|allow\w*|prohibit\w*|forbid\w*|require[sd]?|waive\w*|because|cause[sd]?|due to|prove[sdn]?)\b|n't\b"
    );
    if stated.is_empty() || is_match(guarded, claim) {
        return false;
    }
    let single = stated.len() == 1;
    let mut printed: Vec<Decimal> = vec![];
    // a computed figure is qualified by whatever qualifies the figures it came from
    for (value, operands) in derived {
        if contains(&stated, value) {
            stated.extend(operands.iter().cloned());
            printed.push(value.clone());
        }
    }
    for p in pool {
        printed.extend(figures(&p.text));
    }
    if !stated.iter().all(|d| contains(&printed, d)) {
        return false;
    }
    let content = |text: &str| {
        tokens(text)
            .into_iter()
            .filter(|t| {
                !neutral(t)
                    && !article(t)
                    && !(single
                        && (UNITS.contains(&format!(" {t} "))
                            || t.starts_with(|c: char| c.is_ascii_digit())))
            })
            .collect::<Vec<_>>()
    };
    let words = content(claim);
    let units: Vec<String> = tokens(claim)
        .into_iter()
        .filter(|t| t != "per" && UNITS.contains(&format!(" {t} ")))
        .collect();
    pool.iter().any(|passage| {
        let around = context(passage);
        sentences(passage).iter().any(|sentence| {
            let held = figures(sentence);
            // a unit may be left out, never changed: what the claim names is the sentence's or its table's and file's
            let printed = tokens(sentence);
            if !units
                .iter()
                .all(|u| printed.contains(u) || around.contains(u))
            {
                return false;
            }
            if !stated.iter().any(|d| contains(&held, d)) || qualifies(sentence) {
                return false;
            }
            let there = content(sentence);
            let how_often = cadence(sentence);
            let claimed = cadence(claim);
            if !claimed
                .iter()
                .all(|c| how_often.is_empty() || how_often.contains(c))
                || !how_often.iter().all(|c| claimed.contains(c))
            {
                return false; // "each year" for what the source gives each week, or the "per day" left out
            }
            // every content word is the sentence's own or its heading's and file name's, and the sentence's keep their order
            let shared: Vec<&String> = words.iter().filter(|w| there.contains(w)).collect();
            let order = |list: &mut dyn Iterator<Item = &String>| {
                let mut out: Vec<String> = vec![];
                for w in list {
                    if shared.contains(&w) && !out.contains(w) {
                        out.push(w.clone());
                    }
                }
                out
            };
            // nothing the sentence says is left out: a dropped word may be the one that limits the figure
            shared.len() >= 2
                && there
                    .iter()
                    .all(|w| words.contains(w) || around.contains(w))
                && words
                    .iter()
                    .all(|w| there.contains(w) || around.contains(w))
                && order(&mut words.iter()) == order(&mut there.iter())
        })
    })
}

/// Words that say figures were added.
const TOTAL: &str = " combined total sum together altogether both all so ";

/// "The combined revenue of the North and South regions is 3,400" over two sentences that say the same thing about two
/// named things ("The North region revenue was 1,100." / "The South region revenue was 2,300."). The claim must name
/// every word that tells those sentences apart, say nothing they do not say beyond that they were added, and state the
/// sum the core recomputed. A part left unnamed, a second figure or a qualified sentence proves nothing.
fn parallel_total(claim: &str, pool: &[&Support], derivations: &[Derivation]) -> bool {
    if qualifies(claim) {
        return false;
    }
    let said: Vec<String> = tokens(claim);
    let stated = figures(claim);
    let words = |text: &str| {
        tokens(text)
            .into_iter()
            .filter(|t| {
                !article(t)
                    && !neutral(t)
                    && !t.starts_with(|c: char| c.is_ascii_digit() || c == '-')
            })
            .collect::<Vec<_>>()
    };
    derivations.iter().any(|d| {
        let (Ok(value), "sum") = (Decimal::parse(&d.value), d.operation.as_str()) else {
            return false;
        };
        let operands: Vec<Decimal> = d
            .operands
            .iter()
            .filter_map(|o| Decimal::parse(&o.value).ok())
            .collect();
        // the sum alone, or the sum with every operand restated next to its own name
        let restated = stated.len() > 1;
        if operands.len() < 2
            || operands.len() != d.operands.len()
            || !contains(&stated, &value)
            || (restated
                && (stated.len() != operands.len() + 1
                    || !operands.iter().all(|o| contains(&stated, o))))
            || !said.iter().any(|t| TOTAL.contains(&format!(" {t} ")))
        {
            return false;
        }
        let mut parts: Vec<Vec<String>> = vec![];
        for operand in &operands {
            let holding: Vec<String> = pool
                .iter()
                .flat_map(|p| sentences(p))
                .filter(|s| figures(s).contains(operand))
                .collect();
            let [sentence] = holding.as_slice() else {
                return false;
            };
            if figures(sentence).len() != 1 || qualifies(sentence) {
                return false;
            }
            parts.push(words(sentence));
        }
        let Some(first) = parts.first() else {
            return false;
        };
        if parts.iter().any(|p| p.len() != first.len()) {
            return false;
        }
        let differs: Vec<usize> = (0..first.len())
            .filter(|&i| parts.iter().any(|p| p[i] != first[i]))
            .collect();
        let named = !differs.is_empty()
            && differs.iter().all(|&i| {
                parts.iter().enumerate().all(|(n, p)| {
                    said.contains(&p[i]) && parts.iter().skip(n + 1).all(|other| other[i] != p[i])
                })
            });
        let bound = !restated
            || operands.iter().enumerate().all(|(n, operand)| {
                find_clause(claim, operand).is_some_and(|clause| {
                    let here = words(clause);
                    differs.iter().all(|&i| {
                        parts
                            .iter()
                            .enumerate()
                            .all(|(other, p)| (other == n) == here.contains(&p[i]))
                    })
                })
            });
        let unit = |w: &String| UNITS.contains(&format!(" {w} ")) || w.starts_with("pound");
        named
            && bound
            && first
                .iter()
                .enumerate()
                .all(|(i, w)| differs.contains(&i) || said.contains(w) || unit(w))
            && words(claim)
                .iter()
                .all(|w| TOTAL.contains(&format!(" {w} ")) || parts.iter().any(|p| p.contains(w)))
    })
}

const MORE: [&str; 4] = ["more", "higher", "larger", "greater"];
const LESS: [&str; 4] = ["less", "lower", "smaller", "fewer"];
/// What a comparison may say beyond the two sentences it compares.
const COMPARING: &str = " than compared had has recorded reported s ";

fn is_figure(token: &str) -> bool {
    token.starts_with(|c: char| c.is_ascii_digit() || c == '-')
}

/// The words that tell one sentence from another of the same make.
fn content_words(text: &str) -> Vec<String> {
    tokens(text)
        .into_iter()
        .filter(|t| !article(t) && !neutral(t) && !is_figure(t))
        .collect()
}

fn unit_word(word: &str) -> bool {
    UNITS.contains(&format!(" {word} ")) || word.starts_with("pound")
}

/// Which of two sentences' words differ, when they are of the same make and differ only in what they name.
fn names_apart(first: &[String], second: &[String]) -> Option<Vec<usize>> {
    if first.len() != second.len() {
        return None;
    }
    let differs: Vec<usize> = (0..first.len())
        .filter(|&i| first[i] != second[i])
        .collect();
    let named = !differs.is_empty()
        && differs.iter().all(|&i| {
            !unit_word(&first[i])
                && !unit_word(&second[i])
                && !second.contains(&first[i])
                && !first.contains(&second[i])
        });
    named.then_some(differs)
}

/// A claim that one of two named things has more or less than the other, over two sentences that say the same thing about
/// each. Either the claim states both figures, each right after its own name ("The South region earned more revenue, with
/// 2,300 pounds compared to the North region's 1,100 pounds"), or it states none and the sentence after it, proven on its
/// own, states them ("The South region earned more revenue. The North region revenue was 1,100 and ..."). One comparison
/// word, the subject named before it, agreement with the figures about which is greater, and no other word. Anything else
/// proves nothing.
fn parallel_comparison(claim: &str, following: Option<&str>, pool: &[&Support]) -> bool {
    let own = figures(claim).len();
    if qualifies(claim) || (own != 0 && own != 2) {
        return false;
    }
    let source = match following {
        _ if own == 2 => claim,
        Some(next) if figures(next).len() == 2 => next,
        _ => return false,
    };
    let said = tokens(claim);
    let all: Vec<String> = pool.iter().flat_map(|p| sentences(p)).collect();
    // each figure, its value, and the words of the one sentence that prints it
    let mut operands: Vec<(Decimal, Vec<String>)> = vec![];
    for token in tokens(source).iter().filter(|t| is_figure(t)) {
        let Ok(value) = Decimal::parse(token) else {
            return false;
        };
        let holding: Vec<&String> = all.iter().filter(|s| figures(s).contains(&value)).collect();
        let [sentence] = holding.as_slice() else {
            return false;
        };
        if figures(sentence).len() != 1 || qualifies(sentence) {
            return false;
        }
        operands.push((value, content_words(sentence)));
    }
    let [(a, first), (b, second)] = operands.as_slice() else {
        return false;
    };
    let Some(differs) = names_apart(first, second) else {
        return false;
    };
    let compared: Vec<(usize, bool)> = said
        .iter()
        .enumerate()
        .filter_map(|(n, t)| {
            let up = MORE.contains(&t.as_str());
            (up || LESS.contains(&t.as_str())).then_some((n, up))
        })
        .collect();
    let [(at, up)] = compared.as_slice() else {
        return false;
    };
    // where one side is named: every one of its words, or none of them
    let places = |side: &[String]| -> Option<Vec<usize>> {
        let found: Vec<Vec<usize>> = differs
            .iter()
            .map(|&i| (0..said.len()).filter(|&n| said[n] == side[i]).collect())
            .collect();
        let none = found.iter().all(Vec::is_empty);
        (none || found.iter().all(|f| !f.is_empty())).then(|| found.concat())
    };
    let (Some(name_a), Some(name_b)) = (places(first), places(second)) else {
        return false;
    };
    let before = |list: &[usize]| !list.is_empty() && list.iter().all(|n| n < at);
    let after = |list: &[usize]| list.iter().all(|n| n > at);
    let (subject_is_first, other) = if before(&name_a) && after(&name_b) {
        (true, &name_b)
    } else if before(&name_b) && after(&name_a) {
        (false, &name_a)
    } else {
        return false;
    };
    if said[..*at].iter().any(|t| t == "than" || t == "compared") {
        return false;
    }
    if own == 2 {
        // name, figure, name, figure
        let figure: Vec<usize> = (0..said.len()).filter(|&n| is_figure(&said[n])).collect();
        let subject = if subject_is_first { &name_a } else { &name_b };
        let bound = matches!(figure.as_slice(), [x, y]
            if subject.iter().all(|n| n < x) && !other.is_empty() && other.iter().all(|n| n > x && n < y));
        // the figures were read in the claim's order, so the first is the first name's
        if !bound || !subject_is_first {
            return false;
        }
    } else {
        // a third thing of the same make would leave "more" open to mean more than it
        let third = all.iter().any(|s| {
            let words = content_words(s);
            words != *first && words != *second && names_apart(first, &words).is_some()
        });
        if third {
            return false;
        }
    }
    let order = if subject_is_first {
        a.compare(b)
    } else {
        b.compare(a)
    };
    let ordered = order
        == if *up {
            std::cmp::Ordering::Greater
        } else {
            std::cmp::Ordering::Less
        };
    let earns = first
        .iter()
        .any(|w| ["revenue", "income", "profit", "sale", "salary", "wage"].contains(&w.as_str()));
    ordered
        && first
            .iter()
            .enumerate()
            .all(|(i, w)| differs.contains(&i) || said.contains(w) || unit_word(w))
        && content_words(claim).iter().all(|w| {
            first.contains(w)
                || second.contains(w)
                || MORE.contains(&w.as_str())
                || LESS.contains(&w.as_str())
                || COMPARING.contains(&format!(" {w} "))
                || (earns && w == "earned")
        })
}

/// The one clause of the claim that states `figure`.
fn find_clause<'a>(claim: &'a str, figure: &Decimal) -> Option<&'a str> {
    let mut at = 0;
    let mut clauses = vec![];
    for cut in re!(r"(?:(?<!\d),|,(?!\d)|;|\s(?:and|while|whereas)\s)")
        .find_iter(claim)
        .filter_map(Result::ok)
    {
        clauses.push(&claim[at..cut.start()]);
        at = cut.end();
    }
    clauses.push(&claim[at..]);
    clauses.retain(|c| contains(&figures(c), figure));
    match clauses.as_slice() {
        [only] => Some(only),
        _ => None,
    }
}

/// Whether the question asks to pick or combine values, which no single restated figure establishes.
fn selects(question: &str) -> bool {
    is_match(
        re!(
            r"(?i)\b(?:highest|lowest|most|least|largest|smallest|biggest|max(?:imum)?|min(?:imum)?|best|worst|latest|earliest|newest|oldest|total|sum|average|mean|combined|altogether|differ\w*|compare[ds]?|comparison|more than|less than|fewer than)\b"
        ),
        question,
    )
}

/// A statement of the draft that says only that something could not be answered.
fn disclaimer(claim: &str) -> bool {
    is_match(
        re!(
            r"(?i)^(?:(?:but|however|and),? )?(?:i (?:do not|don['’]t) know|i (?:could not|couldn['’]t|cannot|can['’]t) (?:find|determine|confirm|tell)|(?:the )?(?:provided |cited |retrieved )?(?:context|passages?) (?:does|do) not (?:say|state|specify|mention|contain|include))\b"
        ),
        claim,
    )
}

/// An offer of more help, which states nothing.
fn closer(claim: &str) -> bool {
    figures(claim).is_empty()
        && is_match(
            re!(
                r"(?i)^(?:let me know|i hope|hope this|feel free|please (?:let me know|feel free)|if you(?:['’]d like| would like| (?:have|need) (?:any )?(?:more |other |further )?(?:questions?|help|details|information))|would you like|is there anything else)\b"
            ),
            claim,
        )
}

/// A heading or the line that introduces a list. It is left out rather than proven: it may say what no passage does.
fn furniture(line: &str) -> bool {
    let line = line.trim();
    let bare = plain(line);
    figures(&bare).is_empty()
        && !limiting(&bare)
        && bare.split_whitespace().count() <= 14
        && (line.starts_with('#')
            || (line.starts_with("**") && line.ends_with("**"))
            || bare.ends_with(':'))
}

/// A sentence that may be about another statement rather than something of its own ("Staff may waive it").
fn bears_on_others(sentence: &str) -> bool {
    limiting(sentence)
        || leans_back(sentence)
        || is_match(
            re!(
                r"(?i)\b(?:it|its|this|that|these|those|they|them|their|such|may|can|could|might|must|should|waiv\w*|depend\w*|optional|discretion\w*|instead|also|still|either|free|chang\w*|longer)\b"
            ),
            sentence,
        )
}

struct Established {
    /// What is published: the draft, or only its proven statements.
    answer: String,
    cited: Vec<String>,
    /// A statement of the draft was left out because no passage establishes it.
    omitted: bool,
    /// The draft said that part of the question is not answered.
    unanswered: bool,
}

/// One statement of the draft judged on its own.
struct Claim {
    line: usize,
    /// As published: without a "Yes" or "No" the passages cannot vouch for.
    text: String,
    /// `None` when no passage establishes it.
    used: Option<Vec<String>>,
}

fn prove(
    claim: &str,
    part: &str,
    following: &str,
    strict: bool,
    cited: &[Support],
    derived: &[(Decimal, Vec<Decimal>)],
    derivations: &[Derivation],
) -> Option<Vec<String>> {
    let tagged: Vec<&str> = find_all(&CITATION_TAG, part).collect();
    let pool: Vec<&Support> = cited
        .iter()
        .filter(|c| tagged.is_empty() || tagged.contains(&c.label.as_str()))
        .collect();
    let english = !foreign(claim);
    let found = pool.iter().find(|c| {
        said_by(claim, c)
            || (english && !strict && (cell_statement(claim, c) || active_form(claim, c)))
    });
    let mut used: Vec<String> = match found {
        Some(c) => vec![c.chunk_id.clone()],
        None => match joined(claim, &pool) {
            Some(parts) => parts.iter().map(|c| c.chunk_id.clone()).collect(),
            None => {
                if !english {
                    return None;
                }
                let calculated = derived.iter().any(|(v, _)| contains(&figures(claim), v));
                if !(calculated && parallel_total(claim, &pool, derivations))
                    && !parallel_comparison(claim, Some(following), &pool)
                    && ((strict && !calculated) || !figure_statement(claim, &pool, derived))
                {
                    return None;
                }
                pool.iter().map(|c| c.chunk_id.clone()).collect()
            }
        },
    };
    used.extend(
        cited
            .iter()
            .filter(|c| tagged.contains(&c.label.as_str()))
            .map(|c| c.chunk_id.clone()),
    );
    Some(used)
}

/// Every statement of the draft is judged on its own. The proven ones are published; an unproven one is left out only
/// when nothing about the rest depends on it, and otherwise nothing of the draft is published (`None`).
fn establish(
    question: &str,
    answer: &str,
    cited: &[Support],
    derived: &[(Decimal, Vec<Decimal>)],
    derivations: &[Derivation],
) -> Option<Established> {
    if find_all(&CITATION_TAG, answer).any(|t| !cited.iter().any(|c| c.label == t)) {
        return None;
    }
    let strict = selects(question);
    let lead_in = re!(
        r"^(?:To |Here |The calculation|Calculation|Thus|In summary|Based on|Using |The following|We )[^.!?0-9]{0,80}:$"
    );
    // the draft line by line, each line as its sentences
    let lines: Vec<Vec<&str>> = answer
        .lines()
        .map(|l| {
            sentence_spans(l)
                .into_iter()
                .map(|(a, b)| &l[a..b])
                .collect()
        })
        .collect();
    let parts: Vec<(usize, &str)> = lines
        .iter()
        .enumerate()
        .flat_map(|(n, l)| l.iter().map(move |p| (n, *p)))
        .collect();
    let mut claims: Vec<Claim> = vec![];
    let mut unanswered = false;
    for (at, (line, part)) in parts.iter().enumerate() {
        let mut said = plain(part);
        let mut shown = part.to_string();
        if !said.chars().any(|c| c.is_alphanumeric()) {
            continue;
        }
        let keep = |text: &str| Claim {
            line: *line,
            text: text.to_string(),
            used: Some(vec![]),
        };
        if is_match(lead_in, &said) {
            claims.push(keep(part));
            continue;
        }
        // the statements after it, up to the two that give the figures compared
        let mut following = String::new();
        for (_, next) in &parts[at + 1..] {
            if figures(&following).len() >= 2 {
                break;
            }
            following.push(' ');
            following.push_str(&plain(next));
        }
        let judged =
            |claim: &str| prove(claim, part, &following, strict, cited, derived, derivations);
        let mut used = judged(&said);
        if used.is_none() {
            // a verdict is not something a passage says: what follows it is judged, and only that is published
            if let Ok(Some(verdict)) =
                re!(r"(?i)^(?:yes|no)\b\s*(?:[,.:;!\u2013\u2014-]+\s*|$)").find(&said)
            {
                let rest = said[verdict.end()..].to_string();
                if rest.is_empty() {
                    continue;
                }
                used = judged(&rest);
                if used.is_some() {
                    let mut letters = rest.chars();
                    let first = letters.next().map(|c| c.to_uppercase().to_string());
                    let tags: Vec<&str> = find_all(&CITATION_TAG, part).collect();
                    shown = format!(
                        "{}{} {}",
                        first.unwrap_or_default(),
                        letters.as_str(),
                        tags.join(" ")
                    )
                    .trim_end()
                    .to_string();
                    said = rest;
                }
            }
        }
        if used.is_none() {
            if disclaimer(&said) {
                unanswered = true;
                continue;
            }
            let whole_line = lines[*line].len() == 1;
            if closer(&said) || (whole_line && furniture(part)) {
                continue;
            }
        }
        claims.push(Claim {
            line: *line,
            text: shown,
            used,
        });
    }
    let asked = topics(question);
    let shared = |c: &Claim| topics(&plain(&c.text)).intersection(&asked).count();
    let proven = |c: &&Claim| c.used.as_ref().is_some_and(|u| !u.is_empty());
    let best = claims.iter().filter(proven).map(shared).max()?;
    let omitted = claims.iter().any(|c| c.used.is_none());
    if omitted {
        // what is left must still be the answer, and nothing left out may limit it
        let needed = strict
            || best == 0
            || claims.iter().enumerate().any(|(i, c)| {
                let text = plain(&c.text);
                if c.used.is_none() {
                    foreign(&text) || bears_on_others(&text) || shared(c) > best
                } else {
                    i > 0 && claims[i - 1].used.is_none() && leans_back(&text)
                }
            });
        if needed {
            return None;
        }
        claims.retain(|c| c.used.is_some());
    }
    // a true sentence about something else is padding
    let everything = is_match(
        re!(r"(?i)\b(?:summar\w*|overview|list|all|every|each|explain|describe|about)\b"),
        question,
    );
    if best > 0 && !everything {
        let mut first = true;
        claims.retain(|c| {
            let text = plain(&c.text);
            std::mem::take(&mut first)
                || !proven(&c)
                || shared(c) > 0
                || !figures(&text).is_empty()
                || limiting(&text)
                || leans_back(&text)
        });
    }
    let mut used: Vec<String> = claims
        .iter()
        .flat_map(|c| c.used.clone())
        .flatten()
        .collect();
    let mut seen = std::collections::BTreeSet::new();
    used.retain(|id| seen.insert(id.clone()));
    // the draft's own lines, each holding what is left of it
    let mut out: Vec<String> = vec![];
    let mut kept = claims.iter().peekable();
    for (n, original) in answer.lines().enumerate() {
        let mut here = vec![];
        while let Some(c) = kept.next_if(|c| c.line == n) {
            here.push(c.text.as_str());
        }
        if original.trim().is_empty() {
            if out.last().is_some_and(|l| !l.is_empty()) {
                out.push(String::new());
            }
        } else if here.len() == lines[n].len() && here.iter().zip(&lines[n]).all(|(a, b)| a == b) {
            out.push(original.to_string());
        } else if !here.is_empty() {
            out.push(here.join(" "));
        }
    }
    while out.last().is_some_and(String::is_empty) {
        out.pop();
    }
    Some(Established {
        answer: out.join("\n"),
        cited: used,
        omitted,
        unanswered,
    })
}

/// A comparison or sum the draft drew, answered from the cited passages' own sentences.
fn concluded(question: &str, answer: &str, cited: &[Support]) -> Option<super::conclusion::Drawn> {
    let claims: Vec<String> = answer
        .lines()
        .flat_map(|l| {
            sentence_spans(l)
                .into_iter()
                .map(move |(a, b)| plain(&l[a..b]))
        })
        .collect();
    let facts: Vec<super::conclusion::Fact> = cited
        .iter()
        .flat_map(|c| {
            let about = context(c).into_iter().collect::<Vec<_>>().join(" ");
            sentences(c)
                .into_iter()
                .map(move |s| super::conclusion::Fact {
                    text: s.to_string(),
                    about: about.clone(),
                    chunk_id: c.chunk_id.clone(),
                    label: c.label.clone(),
                })
        })
        .collect();
    super::conclusion::drawn(question, &claims, &facts)
}

/// The arithmetic the core recomputed over printed figures, written out. It claims the sum, not that these are the right figures.
fn calculations(derivations: &[Derivation]) -> Vec<String> {
    let mut lines = vec![];
    for d in derivations {
        if d.operands.len() != 2 || d.operands.iter().any(|o| o.from != "passage") {
            continue;
        }
        let symbol = match d.operation.as_str() {
            "diff" => "-",
            "product" => "×",
            "ratio" => "÷",
            _ => continue,
        };
        lines.push(format!(
            "- {} {symbol} {} = {}",
            d.operands[0].value, d.operands[1].value, d.value
        ));
    }
    lines.dedup();
    lines
}

/// Words that carry what a sentence or a question is about.
pub(super) fn topics(text: &str) -> BTreeSet<String> {
    const ASKING: &str = " what which who whom when where why how much many long does do did can could will would should i \
my me we our you your they them he she there here if then also get got ";
    tokens(text)
        .into_iter()
        .filter(|t| !article(t) && !neutral(t) && !ASKING.contains(&format!(" {t} ")))
        .collect()
}

/// A sentence that may limit what another says.
fn limiting(sentence: &str) -> bool {
    is_match(
        re!(
            r"(?i)\b(?:except\w*|exclu\w*|unless|only|not|no|never|without|provided|subject to|however|but|draft|proposed|superseded|former\w*|previous\w*|withdrawn|example|cannot)\b|n't\b"
        ),
        sentence,
    )
}

/// A sentence that leans on the one before it.
fn leans_back(sentence: &str) -> bool {
    is_match(
        re!(r"^\W*(?:This|These|That|Those|It|They|Such|Both|However|But|Except|Unless|Only)\b"),
        sentence,
    )
}

/// For each passage, what to quote of it: the sentences that bear on a statement of the draft or on the question, with
/// every sentence that may limit them. `None` when some statement matches no sentence, so that nothing can be left out
/// safely. A table or a spreadsheet record is quoted whole.
fn relevant(question: &str, answer: &str, cited: &[Support]) -> Option<Vec<Vec<String>>> {
    let asked = topics(question);
    let claims: Vec<(BTreeSet<String>, Vec<Decimal>)> = segments(answer)
        .iter()
        .map(|p| plain(p))
        .filter(|c| c.chars().any(char::is_alphanumeric))
        .map(|c| (topics(&c), figures(&c)))
        .collect();
    let found: Vec<Vec<String>> = cited
        .iter()
        .map(|c| read(c).into_iter().map(|s| s.0).collect())
        .collect();
    let words: Vec<Vec<BTreeSet<String>>> = found
        .iter()
        .map(|f| f.iter().map(|s| topics(s)).collect())
        .collect();
    let mut keep: Vec<Vec<bool>> = found.iter().map(|f| vec![false; f.len()]).collect();
    for (claim, stated) in &claims {
        let best = words
            .iter()
            .flatten()
            .map(|w| w.intersection(claim).count())
            .max()?;
        if best == 0 {
            return None;
        }
        for (p, passage) in words.iter().enumerate() {
            for (i, sentence) in passage.iter().enumerate() {
                let shared = sentence.intersection(claim).count();
                let held = figures(&found[p][i]);
                keep[p][i] |=
                    shared == best || shared >= 2 || stated.iter().any(|d| contains(&held, d));
            }
        }
    }
    Some(
        cited
            .iter()
            .enumerate()
            .map(|(p, passage)| {
                let whole = passage.text.lines().any(|l| {
                    l.trim_start().starts_with('|') || is_match(re!(r"^Sheet: .*\| Row: \d+"), l)
                });
                let n = found[p].len();
                for i in 0..n {
                    keep[p][i] |= !words[p][i].is_disjoint(&asked);
                }
                if keep[p].iter().any(|k| *k) {
                    for i in 0..n {
                        keep[p][i] |= limiting(&found[p][i]) || not_in_force(&found[p][i]);
                    }
                    for i in (1..n).rev() {
                        if keep[p][i] && leans_back(&found[p][i]) {
                            keep[p][i - 1] = true;
                        }
                    }
                    for i in 1..n {
                        keep[p][i] |= keep[p][i - 1] && leans_back(&found[p][i]);
                    }
                }
                let chosen: Vec<String> = (0..n)
                    .filter(|&i| keep[p][i])
                    .map(|i| found[p][i].clone())
                    .collect();
                if whole {
                    passage.text.trim().lines().map(str::to_string).collect()
                } else if chosen.is_empty() {
                    chosen
                } else {
                    // the heading the sentences stand under goes with them
                    let mut out: Vec<String> = heading_apart(passage)
                        .lines()
                        .filter(|l| l.starts_with('#'))
                        .map(str::to_string)
                        .collect();
                    out.extend(chosen);
                    out
                }
            })
            .collect(),
    )
}

/// The draft when every line of it is established; else the cited sentences that bear on it, or the full passages when
/// those cannot be told apart. A sentence is never cut.
pub fn prove_or_quote(
    question: &str,
    answer: &str,
    cited: &[Support],
    derivations: &[Derivation],
) -> Option<Proven> {
    let derived: Vec<(Decimal, Vec<Decimal>)> = derivations
        .iter()
        .filter_map(|d| {
            let operands = d
                .operands
                .iter()
                .filter(|o| o.from == "passage")
                .filter_map(|o| Decimal::parse(&o.value).ok())
                .collect();
            Decimal::parse(&d.value).ok().map(|v| (v, operands))
        })
        .collect();
    if answer.trim() != ABSTENTION {
        if let Some(found) = establish(question, answer, cited, &derived, derivations) {
            return Some(Proven {
                answer: found.answer,
                cited: found.cited,
                limited: false,
                omitted: found.omitted,
                unanswered: found.unanswered,
            });
        }
        if let Some(found) = concluded(question, answer, cited) {
            return Some(Proven {
                answer: found.answer,
                cited: found.cited,
                limited: false,
                omitted: false,
                unanswered: false,
            });
        }
    }
    let chosen = relevant(question, answer, cited);
    let whole = chosen.is_none();
    let (mut blocks, mut ids, mut size) = (vec![], vec![], 0);
    for (n, c) in cited.iter().enumerate() {
        let text = c.text.trim();
        if ids.contains(&c.chunk_id)
            || text
                .replace(super::screen::PLACEHOLDER, "")
                .trim()
                .is_empty()
            || is_match(&CITATION_TAG, text)
        {
            continue;
        }
        let lines: Vec<String> = match &chosen {
            Some(chosen) => chosen[n].clone(),
            None => text.lines().map(str::to_string).collect(),
        };
        if lines.is_empty() {
            continue;
        }
        let quoted: Vec<String> = as_rows(lines).iter().map(|l| format!("> {l}")).collect();
        let block = format!("{}\n{}", quoted.join("\n"), c.label);
        if size + block.len() > MAX_QUOTATION_CHARS {
            continue;
        }
        size += block.len();
        blocks.push(block);
        ids.push(c.chunk_id.clone());
        if blocks.len() == 4 {
            break;
        }
    }
    if blocks.is_empty() {
        return None;
    }
    let mut out = format!("The cited passages state:\n\n{}", blocks.join("\n\n"));
    let sums = calculations(derivations);
    if !sums.is_empty() {
        out.push_str("\n\nArithmetic recomputed from figures printed in cited passages (whether they are the figures asked for is not established):\n");
        out.push_str(&sums.join("\n"));
    }
    let quoted = if whole {
        "Full passages are quoted above."
    } else {
        "Only the sentences that bear on the question are quoted above."
    };
    out.push_str(&format!(
        "\n\nNot established: an answer in other words could not be checked against these files, so their own words are shown. {quoted}"
    ));
    Some(Proven {
        answer: out,
        cited: ids,
        limited: true,
        omitted: false,
        unanswered: false,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn passage(text: &str) -> Vec<Support> {
        vec![Support {
            chunk_id: "c1".into(),
            label: "[policy.txt #c1]".into(),
            section: None,
            text: text.into(),
        }]
    }

    fn limited(question: &str, answer: &str, text: &str) -> bool {
        prove_or_quote(question, answer, &passage(text), &[])
            .unwrap()
            .limited
    }

    const TEXT: &str = "Laptops may be borrowed for 14 days. Late returns cost 5 GBP per day.";

    #[test]
    fn a_whole_sentence_and_a_faithful_figure_statement_are_published() {
        let q = "What do late returns cost?";
        assert!(!limited(
            q,
            "Late returns cost 5 GBP per day. [policy.txt #c1]",
            TEXT
        ));
        assert!(!limited(
            q,
            "Late returns cost 5 GBP for each day. [policy.txt #c1]",
            TEXT
        ));
    }

    #[test]
    fn a_changed_figure_relation_or_order_is_quoted_instead() {
        for answer in [
            "Late returns cost 14 GBP per day. [policy.txt #c1]",
            "Late returns do not cost 5 GBP per day. [policy.txt #c1]",
            "Early returns cost 5 GBP per day. [policy.txt #c1]",
            "Late returns cost 5 GBP per week. [policy.txt #c1]",
            "Staff love laptops. [policy.txt #c1]",
        ] {
            assert!(
                limited("What do late returns cost?", answer, TEXT),
                "{answer}"
            );
        }
    }

    #[test]
    fn a_total_of_two_parallel_sentences_must_name_both() {
        use docket_core::derive::Operand;
        let operand = |value: &str| Operand {
            value: value.into(),
            from: "passage".into(),
            evidence: vec!["c1".into()],
        };
        let sum = [Derivation {
            value: "3400".into(),
            operation: "sum".into(),
            operands: vec![operand("1100"), operand("2300")],
            displayed_decimals: 0,
            rounding: "rounded".into(),
        }];
        let text =
            "The North region revenue was 1,100 pounds. The South region revenue was 2,300 pounds.";
        let limited = |answer: &str| {
            prove_or_quote(
                "What is the combined revenue?",
                answer,
                &passage(text),
                &sum,
            )
            .unwrap()
            .limited
        };
        assert!(!limited(
            "The combined revenue of the North and South regions is 3,400. [policy.txt #c1]"
        ));
        for answer in [
            "The total revenue is 3,400. [policy.txt #c1]",
            "The combined revenue of the North and East regions is 3,400. [policy.txt #c1]",
            "The combined profit of the North and South regions is 3,400. [policy.txt #c1]",
            "The revenue of the North and South regions is 3,400. [policy.txt #c1]",
            "The combined revenue of the North and South regions is not 3,400. [policy.txt #c1]",
        ] {
            assert!(limited(answer), "{answer}");
        }
        assert!(!limited(
            "The North region revenue was 1,100 and the South region revenue was 2,300, so the combined revenue is 3,400. [policy.txt #c1]"
        ));
        assert!(limited(
            "The North region revenue was 2,300 and the South region revenue was 1,100, so the combined revenue is 3,400. [policy.txt #c1]"
        ));
    }

    #[test]
    fn a_comparison_of_two_parallel_sentences_is_bound_to_each_name() {
        let text =
            "The North region revenue was 1,100 pounds. The South region revenue was 2,300 pounds.";
        let q = "Which region earned more revenue?";
        let inputs = " The North region revenue was 1,100 pounds [policy.txt #c1], and the South region revenue was 2,300 pounds [policy.txt #c1].";
        for answer in [
            "The South region earned more revenue, with 2,300 pounds compared to the North region's 1,100 pounds. [policy.txt #c1]".to_string(),
            "The North region had lower revenue of 1,100 pounds than the South region's 2,300 pounds. [policy.txt #c1]".to_string(),
            format!("The South region earned more revenue.{inputs}"),
            format!("The North region earned less revenue than the South region.{inputs}"),
        ] {
            assert!(!limited(q, &answer, text), "{answer}");
        }
        // the wrong winner, swapped figures, another measure or name, a figure missing, and the order turned round
        for answer in [
            "The North region earned more revenue, with 1,100 pounds compared to the South region's 2,300 pounds. [policy.txt #c1]".to_string(),
            "The South region earned more revenue, with 1,100 pounds compared to the North region's 2,300 pounds. [policy.txt #c1]".to_string(),
            "The South region earned more profit, with 2,300 pounds compared to the North region's 1,100 pounds. [policy.txt #c1]".to_string(),
            "The South region earned more revenue, with 2,300 pounds compared to the East region's 1,100 pounds. [policy.txt #c1]".to_string(),
            "The South region earned more revenue, with 2,300 dollars compared to the North region's 1,100 dollars. [policy.txt #c1]".to_string(),
            "Compared to the South region's 2,300 pounds, the North region earned more revenue with 1,100 pounds. [policy.txt #c1]".to_string(),
            "The South region earned more revenue than the North region, 1,100 and 2,300 pounds. [policy.txt #c1]".to_string(),
            "The South region did not earn more revenue, with 2,300 pounds compared to the North region's 1,100 pounds. [policy.txt #c1]".to_string(),
            format!("The North region earned more revenue.{inputs}"),
            format!("The East region earned more revenue.{inputs}"),
            format!("The South region earned more profit.{inputs}"),
            "The South region earned more revenue. [policy.txt #c1]".to_string(),
        ] {
            assert!(limited(q, &answer, text), "{answer}");
        }
        let third = format!("{text} The East region revenue was 5,000 pounds.");
        assert!(limited(
            q,
            &format!("The South region earned more revenue.{inputs}"),
            &third
        ));
    }

    #[test]
    fn a_heading_stored_on_the_line_of_its_body_is_set_apart() {
        for section in [
            "Section: Annual leave",
            "Section: Staff > Annual leave (page 2)",
        ] {
            let mut passages =
                passage("## Annual leave The allowance is 25 days. Leave is booked online.");
            passages[0].section = Some(section.into());
            assert_eq!(
                sentences(&passages[0]),
                ["The allowance is 25 days.", "Leave is booked online."]
            );
        }
    }

    #[test]
    fn a_quotation_keeps_the_relevant_sentences_and_what_limits_them() {
        let text = "The office opens at nine. Claims must be submitted within 30 days of return. This excludes \
contractors. Parking is free on Fridays. Visitors may not use the lift.";
        let quote = |answer: &str| {
            prove_or_quote(
                "By when must I submit a claim?",
                answer,
                &passage(text),
                &[],
            )
            .unwrap()
            .answer
        };
        let out = quote("You need to submit claims within 30 days of return. [policy.txt #c1]");
        for held in [
            "within 30 days",
            "> This excludes contractors.",
            "may not use the lift",
        ] {
            assert!(out.contains(held), "{out}");
        }
        assert!(
            !out.contains("opens at nine") && !out.contains("Parking"),
            "{out}"
        );
        // a statement no sentence bears on: nothing may be left out
        let out = quote("Bananas ripen quickly. [policy.txt #c1]");
        assert!(
            out.contains("opens at nine") && out.contains("Full passages"),
            "{out}"
        );
    }

    #[test]
    fn a_selection_question_accepts_only_whole_sentences() {
        let table = "| Month | Sales |\n|---|---|\n| May | 10 |\n| June | 20 |";
        assert!(!limited(
            "What were May sales?",
            "May sales were 10. [policy.txt #c1]",
            table
        ));
        assert!(limited(
            "Which month had the highest sales?",
            "May sales were 10. [policy.txt #c1]",
            table
        ));
    }
}

#[cfg(test)]
mod parity {
    use super::*;

    #[test]
    fn never_publishes_what_python_would_not() {
        #[derive(serde::Deserialize)]
        struct Case {
            text: String,
            section: Option<String>,
            answer: String,
            published: bool,
        }
        let cases: Vec<Case> = serde_json::from_str(include_str!(
            "../../../tests/fixtures/query/support_cases.json"
        ))
        .unwrap();
        let (mut looser, mut stricter) = (vec![], vec![]);
        for case in &cases {
            let cited = [Support {
                chunk_id: "c1".into(),
                label: "[policy.txt #c1]".into(),
                section: case.section.clone(),
                text: case.text.clone(),
            }];
            let published =
                prove_or_quote("?", &case.answer, &cited, &[]).is_some_and(|p| !p.limited);
            if published != case.published {
                if published {
                    &mut looser
                } else {
                    &mut stricter
                }
                .push(&case.answer);
            }
        }
        eprintln!("{} cases; stricter than Python: {stricter:#?}", cases.len());
        assert!(looser.is_empty(), "{looser:#?}");
    }
}
