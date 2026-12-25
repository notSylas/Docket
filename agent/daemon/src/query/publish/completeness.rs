//! Answer-level completeness of a multi-document question (port of `query/completeness.py`). Every document being in the
//! context does not show that the answer used it. For each required document, the question's terms are matched to that
//! document's own sentences; a term is unanswered only when the answer states none of what its best sentences carry.
//! Nothing here writes or adds text: the repair instruction only quotes evidence.

use super::text::{find_all, re, regex, without_tags};
use docket_core::query::Passage;
use fancy_regex::Regex;
use std::collections::BTreeSet;
use std::sync::LazyLock;

pub const INCOMPLETE: &str = "incomplete";
pub const UNVERIFIED: &str = "unverified";
pub const VERIFIED: &str = "verified";
const COMPLETE: &str = "complete";
const MAX_QUOTE: usize = 320;
const MAX_TERMS: usize = 24;

const STOP: &str = " a an the and or but if then than that this these those of in on at to for from by with without into onto over under about as is are was were be been being am do does did done doing has have had having it its itself they them their theirs he she his her we us our you your i me my not no nor so such can could may might must shall should will would what which who whom whose when where why how there here also any all both each every either neither other another some more most less least much many few very just only own same too s t ";
/// Words that describe the task, not a fact to look for in a document.
const FRAMING: &str = " compare compared comparing comparison contrast difference differ differs different differently versus vs between among across which one two three document documents file files agreement agreements contract contracts report reports text paper papers higher lower highest lowest larger smaller greater bigger better worse longer shorter earlier later latest earliest first second third respectively state states stated say says said tell list give given show shows describe describes explain summarize summary please answer question according mention mentioned provide provides include includes included identify specify specified per ";
const UNITS: [&str; 20] = [
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
];
const TENS: [&str; 8] = [
    "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety",
];
const GENERIC_NAME: &str = " report reports annual quarterly monthly results result summary document documents file final draft revised revision original copy version guide manual agreement agreements contract contracts policy policies msa statement statements update updates the and of for pdf docx xlsx csv txt md html ";

fn listed(list: &str, word: &str) -> bool {
    list.contains(&format!(" {word} "))
}

fn stem(word: &str) -> String {
    let lower = word.to_lowercase();
    let mut w = lower.trim_matches(['\'', '-']);
    w = w.strip_suffix("'s").unwrap_or(w);
    for (suffix, with) in [
        ("ies", "y"),
        ("sses", "ss"),
        ("ing", ""),
        ("edly", ""),
        ("ed", ""),
        ("ly", ""),
        ("es", ""),
        ("s", ""),
    ] {
        let Some(rest) = w.strip_suffix(suffix) else {
            continue;
        };
        if rest.len() + with.len() < 3
            || (suffix == "s" && ["ss", "us", "is"].iter().any(|e| w.ends_with(e)))
            || (suffix == "es"
                && !["s", "x", "z", "ch", "sh"]
                    .iter()
                    .any(|e| rest.ends_with(e)))
        {
            continue;
        }
        return format!("{rest}{with}");
    }
    w.to_string()
}

fn content(text: &str) -> BTreeSet<String> {
    find_all(re!(r"[A-Za-z][A-Za-z'-]*"), text)
        .map(str::to_lowercase)
        .filter(|w| {
            w.len() >= 3
                && !listed(STOP, w)
                && !listed(FRAMING, w)
                && !UNITS.contains(&w.as_str())
                && !TENS.contains(&w.as_str())
                && !["hundred", "thousand", "million", "billion"].contains(&w.as_str())
        })
        .map(|w| stem(&w))
        .collect()
}

fn plain_number(value: f64) -> String {
    if value.fract() == 0.0 {
        return format!("{value:.0}");
    }
    let text = format!("{value:.6}");
    text.trim_end_matches('0').trim_end_matches('.').to_string()
}

fn scale(word: &str) -> Option<u64> {
    match word {
        "k" | "thousand" => Some(1_000),
        "m" | "mm" | "million" => Some(1_000_000),
        "b" | "bn" | "billion" => Some(1_000_000_000),
        _ => None,
    }
}

/// Figures of `text` in one form: digits, their scaled value, and number words.
fn numbers(text: &str, answer_side: bool) -> BTreeSet<String> {
    let mut out = BTreeSet::new();
    let digits = re!(
        r"(?i)(?<![\w.])(\d{1,2}(?:,\d{2})+,\d{3}(?:\.\d+)?|\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?:\s*(k|mm|m|bn|b|thousand|million|billion)\b)?"
    );
    for m in digits.captures_iter(text).filter_map(Result::ok) {
        let Ok(value) = m[1].replace(',', "").parse::<f64>() else {
            continue;
        };
        out.insert(plain_number(value));
        if let Some(times) = m.get(2).and_then(|s| scale(&s.as_str().to_lowercase())) {
            out.insert(plain_number(value * times as f64));
        }
    }
    let words: Vec<String> = find_all(re!(r"[A-Za-z]+"), text)
        .map(str::to_lowercase)
        .collect();
    let small = |w: &str| {
        UNITS
            .iter()
            .position(|u| *u == w)
            .map(|n| n as u64)
            .or_else(|| {
                TENS.iter()
                    .position(|t| *t == w)
                    .map(|n| (n as u64 + 2) * 10)
            })
    };
    let mut i = 0;
    while i < words.len() {
        let (mut total, mut current, mut used, mut j) = (0u64, 0u64, false, i);
        while j < words.len() {
            let w = words[j].as_str();
            if let Some(n) = small(w) {
                current = current.saturating_add(n);
            } else if w == "hundred" && (current > 0 || used) {
                current = current.max(1).saturating_mul(100);
            } else if ["thousand", "million", "billion"].contains(&w) && (current > 0 || used) {
                total = total.saturating_add(current.max(1).saturating_mul(scale(w).unwrap_or(1)));
                current = 0;
            } else if w == "and" && used && words.get(j + 1).is_some_and(|n| small(n).is_some()) {
                j += 1;
                continue;
            } else {
                break;
            }
            used = true;
            j += 1;
        }
        if !used {
            i += 1;
            continue;
        }
        // a lone "one" is a pronoun far more often than a figure of the evidence
        if j - i != 1 || words[i] != "one" || answer_side {
            out.insert(total.saturating_add(current).to_string());
        }
        i = j;
    }
    out
}

fn not_years(tokens: BTreeSet<String>) -> BTreeSet<String> {
    tokens
        .into_iter()
        .filter(|t| !(t.len() == 4 && (t.starts_with("19") || t.starts_with("20"))))
        .collect()
}

fn split<'a>(cuts: &fancy_regex::Regex, text: &'a str) -> Vec<&'a str> {
    let mut at = 0;
    let mut out = vec![];
    for cut in cuts.find_iter(text).filter_map(Result::ok) {
        out.push(&text[at..cut.start()]);
        at = cut.end();
    }
    out.push(&text[at..]);
    out.into_iter()
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .collect()
}

fn matches(pattern: &fancy_regex::Regex, text: &str) -> bool {
    pattern.is_match(text).unwrap_or(false)
}

/// A caption, heading or column-heading row names what follows; it is no statement the answer owes.
fn caption(sentence: &str) -> bool {
    let s = sentence.trim();
    if matches(
        re!(
            r"(?i)^\W*(?:table|figure|fig\.|chart|appendix|exhibit|source|note|notes|page)\s*[\dA-Z]{0,4}\s*[:.\-\x{2013})]"
        ),
        s,
    ) || matches(re!(r"^\s*(?:#{1,6}\s|\*\*[^*]+\*\*\s*$)"), s)
    {
        return true;
    }
    if s.starts_with('|') {
        let years = re!(r"(?i)\b(?:19|20)\d{2}(?:/\d{2})?\b|\b[qh][1-4]\b|\bfy\s?\d{2,4}\b");
        return !s.trim_matches('|').split('|').any(|cell| {
            years
                .replace_all(cell, "")
                .chars()
                .any(|c| c.is_ascii_digit())
        });
    }
    find_all(re!(r"[A-Za-z0-9'-]+"), s).count() <= 12
        && !s.ends_with(['.', '!', '?'])
        && !s.chars().any(|c| c.is_ascii_digit())
        && s.starts_with(char::is_uppercase)
        && !matches(
            re!(r"(?i)\b(?:is|are|was|were|has|have|had|will|shall|must|may)\b"),
            s,
        )
}

/// The sentences that best answer one or more of the question's terms: (quote, figures, other content words).
type Obligation = Vec<(String, BTreeSet<String>, BTreeSet<String>)>;

struct Asked {
    terms: Vec<String>,
    names: BTreeSet<String>,
    date: bool,
    total: bool,
}

impl Asked {
    fn of(question: &str) -> Self {
        let names = find_all(
            re!(r"(?<![.!?]\s)(?<!^)\b[A-Z][A-Za-z0-9'-]{2,}\b"),
            question,
        )
        .map(stem)
        .collect();
        Self {
            terms: content(question).into_iter().take(MAX_TERMS).collect(),
            names,
            date: matches(
                re!(
                    r"(?i)\b(?:when|what\s+date|which\s+date|on\s+what\s+date|what\s+day|which\s+day|how\s+many\s+days|deadline|due|dated?|approved|published|effective|issued)\b"
                ),
                question,
            ),
            total: matches(
                re!(
                    r"(?i)\b(?:total|totals|sub-?total|overall|aggregate|combined|altogether|in all|sum|entire|whole)\b"
                ),
                question,
            ),
        }
    }
}

/// A calendar date, a month with its year, or a fiscal-year label.
static DATE: LazyLock<Regex> = LazyLock::new(|| {
    let month = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)";
    regex(&format!(
        r"(?i)\b\d{{1,2}}(?:st|nd|rd|th)?\s+{month}\.?,?\s+(?:19|20)\d{{2}}\b|\b{month}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+(?:19|20)\d{{2}}\b|\b{month}\.?\s+(?:19|20)\d{{2}}\b|\b(?:19|20)\d{{2}}/\d{{2,4}}\b|\b(?:19|20)\d{{2}}-\d{{2}}-\d{{2}}\b"
    ))
});

fn obligations(asked: &Asked, texts: &[String]) -> Vec<Obligation> {
    let date = &*DATE;
    let reference = re!(
        r"(?i)\b(?:table|figure|fig\.|section|page|pages|chart|appendix|note)\s+[A-Z]?\d+(?:[.-]\d+)*\b"
    );
    let datelike = re!(
        r"(?i)\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(?:\d{1,2},?\s+)?(?:19|20)\d{2}\b|\b(?:published|dated|issued|effective|released|supersedes?)\b"
    );
    let mut sentences = vec![];
    for text in texts {
        let cut = split(re!(r#"(?<=[.!?;])\s+(?=[A-Z0-9\[("'])|\n+"#), text);
        sentences.extend(cut.into_iter().filter(|s| !caption(s)));
    }
    // (stems, figures, competes for a term but is never owed)
    let info: Vec<(BTreeSet<String>, BTreeSet<String>, bool)> = sentences
        .iter()
        .map(|s| {
            let topical = if asked.date {
                s.to_string()
            } else {
                date.replace_all(s, " ").into_owned()
            };
            let mut scan = reference.replace_all(s, " ").into_owned();
            if !asked.date {
                scan = date.replace_all(&scan, " ").into_owned();
            }
            let mut figures = numbers(&scan, false);
            let total_row = !asked.total
                && matches(
                    re!(r"(?i)^\s*\|?\s*\**\s*(?:grand\s+total|sub-?total|total|overall)\b"),
                    s,
                );
            let excluded = total_row || (matches(reference, s) && figures.is_empty());
            if matches(datelike, s) {
                figures = not_years(figures);
            }
            (content(&topical), figures, excluded)
        })
        .collect();
    // a term found in most of a longer document says nothing about which sentence matters
    let used: Vec<&String> = asked
        .terms
        .iter()
        .filter(|t| {
            info.len() < 4 || info.iter().filter(|i| i.0.contains(*t)).count() * 10 < 6 * info.len()
        })
        .collect();
    let terms: BTreeSet<&String> = used.iter().copied().collect();
    let eligible: Vec<(usize, usize, usize)> = info
        .iter()
        .enumerate()
        .filter_map(|(i, (stems, figures, _))| {
            let overlap = stems.iter().filter(|s| terms.contains(s)).count();
            let extra = stems.len() - overlap;
            let topical = stems
                .iter()
                .filter(|s| terms.contains(s) && !asked.names.contains(*s))
                .count();
            let fits = if figures.is_empty() {
                topical >= 2 && extra >= 1
            } else {
                overlap >= 1
            };
            fits.then_some((i, overlap, extra))
        })
        .collect();
    let mut picked: Vec<Vec<usize>> = vec![];
    for term in used {
        let candidates = || eligible.iter().filter(|c| info[c.0].0.contains(term));
        let Some(best) = candidates().map(|c| (c.1, std::cmp::Reverse(c.2))).max() else {
            continue;
        };
        let pick: Vec<usize> = candidates()
            .filter(|c| (c.1, std::cmp::Reverse(c.2)) == best)
            .map(|c| c.0)
            .collect();
        if !pick.iter().all(|&i| info[i].2) && !picked.contains(&pick) {
            picked.push(pick);
        }
    }
    picked
        .into_iter()
        .map(|pick| {
            pick.into_iter()
                .map(|i| {
                    let quote: String = sentences[i].chars().take(MAX_QUOTE).collect();
                    let other = info[i]
                        .0
                        .iter()
                        .filter(|s| !terms.contains(s))
                        .cloned()
                        .collect();
                    (quote, info[i].1.clone(), other)
                })
                .collect()
        })
        .collect()
}

pub struct Document {
    pub name: String,
    pub status: &'static str,
    /// Evidence sentences the answer says nothing of; for the repair request, never shown.
    missing: Vec<String>,
}

pub struct Report {
    pub status: &'static str,
    pub documents: Vec<Document>,
}

impl Report {
    pub fn weight(&self) -> usize {
        self.documents.iter().map(|d| d.missing.len()).sum()
    }

    pub fn metadata(&self) -> serde_json::Value {
        let documents: Vec<serde_json::Value> = self
            .documents
            .iter()
            .map(|d| serde_json::json!({"name": d.name.chars().take(200).collect::<String>(), "status": d.status}))
            .collect();
        serde_json::json!({"status": self.status, "documents": documents})
    }

    /// The single repair request: the evidence sentences the answer must address, by document name.
    pub fn repair_instruction(&self) -> String {
        let mut lines = vec![
            "\n\nYour previous answer left out information that the context contains for some of the documents. Answer again, using only the supplied context and citation tags, and make sure the answer states the relevant facts from each of these passages:".to_string(),
        ];
        for d in self.documents.iter().filter(|d| d.status == INCOMPLETE) {
            lines.push(format!("Document \"{}\":", d.name));
            lines.extend(d.missing.iter().map(|s| format!("- \"{s}\"")));
        }
        lines.join("\n")
    }
}

fn name_tokens(name: &str) -> Vec<String> {
    let stem = re!(r"\.[A-Za-z0-9]{2,4}$")
        .replace_all(name, "")
        .to_lowercase();
    find_all(re!(r"[a-z]+"), &stem)
        .filter(|t| t.len() >= 3 && !listed(GENERIC_NAME, t))
        .map(str::to_string)
        .collect()
}

/// Completeness is owed for the documents the question names or the answer cites, not for every file in scope.
fn relevant<'a>(
    question: &str,
    answer: &str,
    passages: &[Passage],
    groups: &'a [Vec<String>],
) -> Vec<&'a Vec<String>> {
    let asked: BTreeSet<String> = find_all(re!(r"[A-Za-z]+"), &question.to_lowercase())
        .map(stem)
        .collect();
    let holds = |group: &Vec<String>, test: &dyn Fn(&Passage) -> bool| {
        passages
            .iter()
            .any(|p| group.contains(&p.version_id) && test(p))
    };
    let named: Vec<bool> = groups
        .iter()
        .map(|g| {
            holds(g, &|p| {
                name_tokens(&p.source_name)
                    .first()
                    .is_some_and(|t| asked.contains(&stem(t)))
            })
        })
        .collect();
    let cited: Vec<bool> = groups
        .iter()
        .map(|g| holds(g, &|p| answer.contains(&p.citation_label)))
        .collect();
    let comparative = matches(
        re!(
            r"(?i)\b(?:compar\w*|each|both|between|versus|vs\.?|respectively|differ\w*|than|gap|how\s+much\s+(?:more|less)|all (?:of )?the|every|list|across|and)\b"
        ),
        question,
    );
    let keep = |i: usize| {
        if !comparative && cited.contains(&true) {
            cited[i]
        } else {
            !named.contains(&true) || named[i] || cited[i]
        }
    };
    groups
        .iter()
        .enumerate()
        .filter(|(i, _)| keep(*i))
        .map(|(_, g)| g)
        .collect()
}

/// `None` when fewer than two documents are required. `passages` carry trusted text only.
pub fn check(
    question: &str,
    answer: &str,
    passages: &[Passage],
    groups: &[Vec<String>],
) -> Option<Report> {
    if groups.len() < 2 {
        return None;
    }
    let groups = relevant(question, answer, passages, groups);
    if groups.len() < 2 {
        return None;
    }
    let held: Vec<Vec<&Passage>> = groups
        .iter()
        .map(|g| {
            passages
                .iter()
                .filter(|p| g.contains(&p.version_id))
                .collect()
        })
        .collect();
    let asked = Asked::of(question);
    let owed: Vec<Vec<Obligation>> = held
        .iter()
        .map(|d| {
            let texts: Vec<String> = d.iter().map(|p| p.text.clone()).collect();
            obligations(&asked, &texts)
        })
        .collect();
    let stripped = without_tags(answer);
    let said = numbers(&stripped, true);
    let words: BTreeSet<String> = find_all(re!(r"[A-Za-z][A-Za-z'-]*"), &stripped)
        .map(stem)
        .collect();
    let segments = split(re!(r#"(?<=[.!?])\s+(?=[A-Z0-9\[("'*-])|\n+"#), answer);
    let relevant_figures: Vec<BTreeSet<&String>> = owed
        .iter()
        .map(|obs| obs.iter().flatten().flat_map(|s| s.1.iter()).collect())
        .collect();
    let evidence_figures = |i: usize, only_cited: bool| -> BTreeSet<String> {
        held[i]
            .iter()
            .filter(|p| !only_cited || answer.contains(&p.citation_label))
            .flat_map(|p| not_years(numbers(&p.text, false)))
            .collect()
    };
    let mut documents = vec![];
    for (i, obs) in owed.iter().enumerate() {
        let name = held[i]
            .iter()
            .map(|p| p.source_name.clone())
            .find(|n| !n.is_empty())
            .unwrap_or_else(|| format!("Document {}", i + 1));
        let mut missing: Vec<String> = vec![];
        let status = if obs.is_empty() {
            // used only when the answer states a figure that this document's cited passages alone print
            let elsewhere: BTreeSet<String> = (0..owed.len())
                .filter(|&j| j != i)
                .flat_map(|j| evidence_figures(j, false))
                .collect();
            let asked_figures = numbers(question, true);
            let used = evidence_figures(i, true).into_iter().any(|t| {
                !elsewhere.contains(&t) && said.contains(&t) && !asked_figures.contains(&t)
            });
            if used {
                COMPLETE
            } else {
                UNVERIFIED
            }
        } else {
            let own: String = segments
                .iter()
                .filter(|s| held[i].iter().any(|p| s.contains(&p.citation_label)))
                .copied()
                .collect::<Vec<_>>()
                .join("\n");
            let own = numbers(&without_tags(&own), true);
            let others: BTreeSet<&String> = (0..owed.len())
                .filter(|&j| j != i)
                .flat_map(|j| relevant_figures[j].iter().copied())
                .collect();
            for obligation in obs {
                let answered = obligation.iter().any(|(_, figures, other)| {
                    if figures.is_empty() {
                        return other.iter().any(|w| words.contains(w));
                    }
                    // a figure two documents share counts only where this one is cited
                    figures.iter().any(|f| {
                        if others.contains(f) {
                            own.contains(f)
                        } else {
                            said.contains(f)
                        }
                    })
                });
                if !answered {
                    for (quote, ..) in obligation {
                        if !missing.contains(quote) {
                            missing.push(quote.clone());
                        }
                    }
                }
            }
            if missing.is_empty() {
                COMPLETE
            } else {
                INCOMPLETE
            }
        };
        documents.push(Document {
            name,
            status,
            missing,
        });
    }
    let status = if documents.iter().any(|d| d.status == INCOMPLETE) {
        INCOMPLETE
    } else if documents.iter().all(|d| d.status == COMPLETE) {
        VERIFIED
    } else {
        UNVERIFIED
    };
    Some(Report { status, documents })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn document(version: &str, name: &str, text: &str) -> Passage {
        Passage {
            chunk_id: version.into(),
            source_id: "s".into(),
            version_id: version.into(),
            document_id: None,
            source_name: name.into(),
            citation_label: format!("[{name} #{version}]"),
            text: text.into(),
            score: 1.0,
            page: None,
            section: None,
        }
    }

    #[test]
    fn a_document_whose_figure_the_answer_leaves_out_is_incomplete() {
        let passages = [
            document("v1", "acme.txt", "The Acme notice period is 30 days."),
            document("v2", "zenith.txt", "The Zenith notice period is 45 days."),
        ];
        let groups = vec![vec!["v1".to_string()], vec!["v2".to_string()]];
        let question = "Compare the notice period of Acme and Zenith.";
        let status = |answer: &str| check(question, answer, &passages, &groups).unwrap().status;
        assert_eq!(
            status("Acme's notice period is 30 days [acme.txt #v1]. Zenith's notice period is 45 days [zenith.txt #v2]."),
            VERIFIED
        );
        let report = check(
            question,
            "Acme's notice period is 30 days [acme.txt #v1]. Zenith also has one [zenith.txt #v2].",
            &passages,
            &groups,
        )
        .unwrap();
        assert_eq!(report.status, INCOMPLETE);
        assert_eq!(report.weight(), 1);
        assert!(report
            .repair_instruction()
            .contains("The Zenith notice period is 45 days."));
        assert!(check(question, "30 days.", &passages, &groups[..1]).is_none());
    }
}
