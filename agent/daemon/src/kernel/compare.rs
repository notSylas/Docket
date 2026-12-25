//! Arithmetic follow-ups over the typed facts a conversation resolved ("What is the difference?", "By how much did it
//! change?", "What is the percentage change?") and the deictic period ("in that quarter").
//!
//! Everything here is pure: no model, no engine, no clock. The rules:
//!
//! * Two figures are compared only when they are the same measure of the same entity in the same unit (the words of the
//!   standalone question that produced them, minus period and version words, must match) and differ in exactly one respect:
//!   the period, or the document version.
//! * Direction is never silent. "Change" is counted from the figure resolved first to the one resolved second
//!   (second minus first, the natural reading of "from A to B"). "Difference" states no direction, so it is the size of the
//!   gap with the higher operand named, and the signed second-minus-first value is shown beside it.
//! * Every operand is named by its period (or its document when the versions differ), carries its unit, and brings its citations.
//! * A period word ("that quarter") is read from the one period the thread resolved; several candidates are asked about.

use super::provenance::Value as Figure;
use super::store::Fact;

/// What was asked of two figures.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Op {
    Difference,
    Change,
}

const MONTHS: [&str; 12] = [
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
];
const MONTH_ABBR: [&str; 11] = [
    "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov",
];
const ORDINALS: [&str; 12] = [
    "first", "second", "third", "fourth", "1st", "2nd", "3rd", "4th", "last", "previous", "next",
    "same",
];
const PERIOD_NOUNS: [&str; 8] = [
    "quarter", "quarters", "half", "month", "year", "period", "week", "ytd",
];
const FILLER: [&str; 47] = [
    "what", "which", "when", "where", "who", "how", "much", "many", "is", "are", "was", "were",
    "did", "does", "do", "the", "a", "an", "of", "in", "on", "for", "to", "at", "by", "and",
    "from", "me", "show", "tell", "give", "please", "there", "total", "amount", "figure", "number",
    "report", "reports", "document", "file", "pdf", "docx", "xlsx", "csv", "it", "that",
];
const VERSION_WORDS: [&str; 14] = [
    "original",
    "revised",
    "updated",
    "amended",
    "corrected",
    "final",
    "latest",
    "newest",
    "newer",
    "older",
    "old",
    "earlier",
    "version",
    "revision",
];

fn is_year(w: &str) -> bool {
    w.len() == 4
        && w.bytes().all(|b| b.is_ascii_digit())
        && matches!(w.parse::<u32>(), Ok(1900..=2100))
}

fn is_quarter(w: &str) -> bool {
    w.len() == 2 && w.starts_with('q') && matches!(w.as_bytes()[1], b'1'..=b'4')
}

fn is_fiscal(w: &str) -> bool {
    w.len() > 2 && w.starts_with("fy") && w[2..].bytes().all(|b| b.is_ascii_digit())
}

fn is_month(w: &str) -> bool {
    MONTHS.contains(&w) || MONTH_ABBR.contains(&w)
}

/// A word that names a point in time or a version rather than what is measured.
fn temporal(w: &str, _prev: Option<&str>, next: Option<&str>) -> bool {
    is_year(w)
        || is_quarter(w)
        || is_fiscal(w)
        || is_month(w)
        || matches!(w, "h1" | "h2" | "ytd")
        || PERIOD_NOUNS.contains(&w)
        || (ORDINALS.contains(&w) && next.is_some_and(|n| PERIOD_NOUNS.contains(&n)))
}

/// The question a figure answers: a pronoun follow-up forwarded with its antecedent ("... (this follows the earlier question: X)")
/// answers X; file names are neither the measure nor the period (the version is compared by its evidence).
fn effective(question: &str) -> String {
    let base = match question.split_once(crate::query::request::FOLLOWS_MARKER) {
        Some((_, rest)) => rest.trim().trim_end_matches(')').to_string(),
        None => question.to_string(),
    };
    base.split_whitespace()
        .filter(|t| {
            let t = t
                .trim_matches(|c: char| !c.is_alphanumeric())
                .to_lowercase();
            !t.rsplit_once('.').is_some_and(|(stem, ext)| {
                !stem.is_empty()
                    && matches!(
                        ext,
                        "csv" | "xlsx" | "xls" | "pdf" | "docx" | "doc" | "txt" | "md" | "eml"
                    )
            })
        })
        .collect::<Vec<_>>()
        .join(" ")
}

fn words(text: &str) -> Vec<String> {
    text.to_lowercase()
        .split(|c: char| !c.is_alphanumeric())
        .filter(|w| !w.is_empty())
        .map(String::from)
        .collect()
}

/// The period words of a question in the order they were written: "March 2025", "second quarter", "Q3 2024".
pub fn period_label(question: &str) -> String {
    let question = &effective(question);
    let w = words(question);
    let originals: Vec<&str> = question
        .split(|c: char| !c.is_alphanumeric())
        .filter(|x| !x.is_empty())
        .collect();
    let mut out = vec![];
    for (i, word) in w.iter().enumerate() {
        let (prev, next) = (
            i.checked_sub(1).map(|p| w[p].as_str()),
            w.get(i + 1).map(String::as_str),
        );
        let noun = PERIOD_NOUNS.contains(&word.as_str());
        // A bare noun ("in the year") is not a period; it only completes an ordinal ("second quarter").
        let completes = noun && prev.is_some_and(|p| ORDINALS.contains(&p));
        if (!noun && temporal(word, prev, next)) || completes {
            out.push(originals.get(i).copied().unwrap_or(word).to_string());
        }
    }
    out.join(" ")
}

/// The sorted period words (lowercase) of a question: two questions about the same period have equal ones.
pub fn period_key(question: &str) -> Vec<String> {
    let mut v: Vec<String> = words(&period_label(question));
    v.sort();
    v.dedup();
    v
}

/// A word reduced to its stem so that "generate", "generated", "generates" and "generating" match, and "libraries" matches
/// "library", while two different words never do (the old five-character prefix made "energy" and "energetic", or "maintain" and
/// "maintenance", equal). Short words and anything with a digit (identifiers such as K-05) are compared exactly.
pub fn stem(w: &str) -> String {
    if w.len() <= 3 || w.bytes().any(|b| b.is_ascii_digit()) {
        return w.to_string();
    }
    let mut s = w.to_string();
    if let Some(base) = s.strip_suffix("ies").filter(|b| b.len() >= 2) {
        s = format!("{base}y");
    } else {
        for suffix in ["ing", "ed", "es", "s"] {
            if let Some(base) = s.strip_suffix(suffix).filter(|b| b.len() >= 3) {
                if suffix == "s" && (base.ends_with('s') || base.ends_with('u')) {
                    break;
                }
                s = base.to_string();
                break;
            }
        }
    }
    if s.len() > 3 && s.ends_with('e') {
        s.pop();
    }
    s
}

/// What is measured and of whom: the question's words without period, version and filler words, reduced to their stems
/// so that "generate" and "generated" match. Equal keys mean the same measure of the same entity.
pub fn measure_key(question: &str) -> Vec<String> {
    let w = words(&effective(question));
    let mut key: Vec<String> = w
        .iter()
        .enumerate()
        .filter(|(i, x)| {
            let (prev, next) = (
                i.checked_sub(1).map(|p| w[p].as_str()),
                w.get(i + 1).map(String::as_str),
            );
            !FILLER.contains(&x.as_str())
                && !VERSION_WORDS.contains(&x.as_str())
                && !temporal(x, prev, next)
                && !ORDINALS.contains(&x.as_str())
        })
        .map(|(_, x)| stem(x))
        .collect();
    key.sort();
    key.dedup();
    key
}

/// Words that ask how much something moved ("changed", "increase", "grew"), as opposed to a bare "difference".
const CHANGE: [&str; 33] = [
    "change",
    "changed",
    "changes",
    "increase",
    "increased",
    "decrease",
    "decreased",
    "grow",
    "grew",
    "grown",
    "rise",
    "rose",
    "fall",
    "fell",
    "drop",
    "dropped",
    "move",
    "delta",
    "gain",
    "gained",
    "decline",
    "declined",
    "climb",
    "climbed",
    "jump",
    "jumped",
    "shrink",
    "shrank",
    "improve",
    "improved",
    "worsen",
    "worsened",
    "growth",
];
/// Comparatives that, with "percent", ask for a change ("By what percentage is it higher?").
const COMPARATIVE: [&str; 12] = [
    "higher", "lower", "more", "less", "bigger", "smaller", "greater", "larger", "up", "down",
    "above", "below",
];

/// "By how much did it change?", "What is the percentage change?": a change question that names no subject, month, figure or file
/// of its own, so that it leans on the two figures the conversation resolved.
pub fn is_change(said: &str) -> bool {
    let w = words(said);
    if w.is_empty() || w.len() > 11 || !super::provenance::anchors(said).is_empty() {
        return false;
    }
    let percent = w
        .iter()
        .any(|x| matches!(x.as_str(), "percent" | "percentage"));
    let went = w
        .iter()
        .any(|x| matches!(x.as_str(), "go" | "went" | "gone" | "goes"))
        && w.iter().any(|x| matches!(x.as_str(), "up" | "down"));
    if !w.iter().any(|x| CHANGE.contains(&x.as_str()))
        && !went
        && !(percent && w.iter().any(|x| COMPARATIVE.contains(&x.as_str())))
    {
        return false;
    }
    const OPEN: [&str; 26] = [
        "one",
        "ones",
        "percent",
        "percentage",
        "it",
        "that",
        "this",
        "they",
        "them",
        "overall",
        "total",
        "then",
        "now",
        "be",
        "go",
        "went",
        "gone",
        "goes",
        "relative",
        "compared",
        "than",
        "previous",
        "earlier",
        "what",
        "whats",
        "s",
    ];
    !w.iter().enumerate().any(|(i, x)| {
        let (prev, next) = (
            i.checked_sub(1).map(|p| w[p].as_str()),
            w.get(i + 1).map(String::as_str),
        );
        !(FILLER.contains(&x.as_str())
            || CHANGE.contains(&x.as_str())
            || OPEN.contains(&x.as_str())
            || temporal(x, prev, next)
            || (percent && COMPARATIVE.contains(&x.as_str()))
            || matches!(
                x.as_str(),
                "between"
                    | "them"
                    | "two"
                    | "figures"
                    | "numbers"
                    | "values"
                    | "by"
                    | "did"
                    | "has"
                    | "have"
                    | "had"
                    | "will"
                    | "up"
                    | "down"
            ))
    })
}

/// A percentage was asked for.
pub fn wants_percent(said: &str) -> bool {
    said.contains('%')
        || words(said)
            .iter()
            .any(|w| matches!(w.as_str(), "percent" | "percentage"))
}

/// Why two facts are not compared.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Why {
    NoSource,
    Unit(String, String),
    Measure,
    Nothing,
    BothVersionAndPeriod,
    Versions,
}

fn unit_name(u: &Option<String>) -> String {
    u.clone().unwrap_or_else(|| "no unit".into())
}

fn versions(f: &Fact) -> Vec<String> {
    let mut v = f.versions.clone();
    v.sort();
    v.dedup();
    v
}

/// The names of the documents a fact's citations come from.
pub fn sources(f: &Fact) -> Vec<String> {
    let mut v: Vec<String> = f
        .cites
        .iter()
        .map(|c| c.source_display_name.clone())
        .filter(|n| !n.is_empty())
        .collect();
    v.sort();
    v.dedup();
    v
}

/// Whether `a` (resolved first) and `b` may be compared. Different versions are accepted only for a change of one and the
/// same measure and period (`across_versions`); a difference between versions is asked about, as before.
pub fn comparable(a: &Fact, b: &Fact, across_versions: bool) -> Result<(), Why> {
    let (Some(x), Some(y)) = (&a.value, &b.value) else {
        return Err(Why::NoSource);
    };
    if a.cites.is_empty() || b.cites.is_empty() {
        return Err(Why::NoSource);
    }
    if x.unit != y.unit {
        return Err(Why::Unit(unit_name(&x.unit), unit_name(&y.unit)));
    }
    if measure_key(&a.question) != measure_key(&b.question) {
        return Err(Why::Measure);
    }
    let (va, vb) = (versions(a), versions(b));
    let versions_differ = !va.is_empty() && !vb.is_empty() && va != vb;
    let periods_differ = period_key(&a.question) != period_key(&b.question);
    match (versions_differ, periods_differ) {
        (false, true) => Ok(()),
        (false, false) => Err(Why::Nothing),
        (true, false) if across_versions => Ok(()),
        (true, false) => Err(Why::Versions),
        (true, true) => Err(Why::BothVersionAndPeriod),
    }
}

/// How an operand is named in the answer: its period, or its document when the versions differ.
pub fn label(f: &Fact, other: &Fact) -> String {
    let period = period_label(&f.question);
    let by_version =
        !versions(f).is_empty() && !versions(other).is_empty() && versions(f) != versions(other);
    let doc = sources(f).join(", ");
    match (period.is_empty(), by_version, doc.is_empty()) {
        (_, true, false) if period.is_empty() => doc,
        (false, true, false) => format!("{period} in {doc}"),
        (false, _, _) => period,
        (true, _, false) => doc,
        (true, _, true) => super::clip(&f.question, 60),
    }
}

/// The numbers of a comparison, ready to say.
pub struct Said {
    pub expression: String,
    pub text: String,
    pub values: Vec<Figure>,
}

fn with_unit(n: &str, unit: &Option<String>) -> String {
    match unit {
        Some(u) => format!("{n} {u}"),
        None => n.to_string(),
    }
}

fn evaluate(expression: &str) -> Option<super::tools::Decimal> {
    super::tools::evaluate(expression).ok()
}

/// The answer for `first` (resolved earlier) and `second`. `None` when the arithmetic cannot be done.
pub fn render(op: Op, percent: bool, first: &Fact, second: &Fact) -> Option<Said> {
    let (a, b) = (first.value.as_ref()?, second.value.as_ref()?);
    let unit = a.unit.clone();
    let (la, lb) = (label(first, second), label(second, first));
    let signed_expr = format!("{} - {}", b.number, a.number);
    let signed = evaluate(&signed_expr)?;
    let (x, y) = (evaluate(&a.number)?, evaluate(&b.number)?);
    let zero = evaluate("0")?;
    let operands = format!(
        "{la}: {}; {lb}: {}",
        with_unit(&a.number, &unit),
        with_unit(&b.number, &unit)
    );
    let mut docs: Vec<String> = sources(first).into_iter().chain(sources(second)).collect();
    docs.sort();
    docs.dedup();
    let src = if docs.is_empty() {
        String::new()
    } else {
        format!(" Sources: {}.", docs.join(", "))
    };
    match op {
        Op::Change => {
            let words = if y > x {
                "an increase"
            } else if y < x {
                "a decrease"
            } else {
                "no change"
            };
            let mut text = format!("Change from {la} to {lb}: {signed_expr} = {} ({words}). Direction: {lb} minus {la}. {operands}.", with_unit(&signed.show(), &unit));
            let mut values = vec![Figure {
                number: signed.show(),
                unit: unit.clone(),
            }];
            if percent {
                if x == zero {
                    text.push_str(&format!(
                        " The percentage change is not defined because {la} is zero."
                    ));
                } else if x < zero {
                    text.push_str(&format!(" The percentage change is not given because {la} is negative, so a percentage of it would point the wrong way."));
                } else if let Some(p) = evaluate(&format!("({signed_expr}) / {} * 100", a.number)) {
                    text.push_str(&format!(
                        " Percentage change relative to {la}: {}.",
                        super::percent(&p.show())
                    ));
                    values.push(Figure {
                        number: p.show(),
                        unit: Some("percent".into()),
                    });
                }
            }
            text.push_str(&src);
            Some(Said {
                expression: signed_expr,
                text,
                values,
            })
        }
        Op::Difference => {
            let (hi, lo, big, small) = if y >= x {
                (&lb, &la, b, a)
            } else {
                (&la, &lb, a, b)
            };
            let expression = format!("{} - {}", big.number, small.number);
            let gap = evaluate(&expression)?;
            let text = if x == y {
                format!(
                    "There is no difference between {la} and {lb}: both are {}.{src}",
                    with_unit(&a.number, &unit)
                )
            } else {
                format!("The difference between {la} and {lb} is {expression} = {}: {hi} is higher than {lo}. No direction was stated, so this is the size of the gap; counted as {lb} minus {la} it is {}. {operands}.{src}",
                        with_unit(&gap.show(), &unit), with_unit(&signed.show(), &unit))
            };
            Some(Said {
                expression,
                text,
                values: vec![Figure {
                    number: gap.show(),
                    unit,
                }],
            })
        }
    }
}

/// What a deictic period word ("that quarter") refers to.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Period {
    /// Exactly one period of that kind, with the words it was written in ("Q3 2024").
    One(String),
    /// Several different periods of that kind (the labels).
    Several(Vec<String>),
    /// The thread resolved no period of that kind.
    None,
}

/// The kind of period a deictic phrase names ("that quarter" -> "quarter"), when the question has one.
pub fn deictic_period(said: &str) -> Option<&'static str> {
    let w = words(said);
    const KINDS: [(&str, &str); 4] = [
        ("quarter", "quarter"),
        ("month", "month"),
        ("year", "year"),
        ("half", "half"),
    ];
    w.windows(2).find_map(|p| {
        let deictic = matches!(
            p[0].as_str(),
            "that" | "this" | "the same" | "said" | "same"
        );
        deictic
            .then(|| KINDS.iter().find(|(n, _)| p[1] == *n).map(|(_, k)| *k))
            .flatten()
    })
}

fn kind_label(question: &str, kind: &str) -> Option<String> {
    // Years last: "Q3 2024", "second quarter FY2023".
    let all: Vec<String> = period_label(question)
        .split(' ')
        .filter(|x| !x.is_empty())
        .map(String::from)
        .collect();
    let (years, rest): (Vec<String>, Vec<String>) = all.into_iter().partition(|x| {
        let l = x.to_lowercase();
        is_year(&l) || is_fiscal(&l)
    });
    let label = rest.into_iter().chain(years).collect::<Vec<_>>().join(" ");
    let w = words(&label);
    let has = match kind {
        "quarter" => w.iter().any(|x| is_quarter(x) || x == "quarter"),
        "month" => w.iter().any(|x| is_month(x)),
        "year" => w.iter().any(|x| is_year(x) || is_fiscal(x)),
        _ => w.iter().any(|x| x == "half" || x == "h1" || x == "h2"),
    };
    has.then_some(label)
}

/// The period of `kind` that the thread's questions (newest last) resolved.
pub fn period_of(questions: &[String], kind: &str) -> Period {
    let mut seen: Vec<(Vec<String>, String)> = vec![];
    for q in questions {
        if let Some(l) = kind_label(q, kind) {
            let key = {
                let mut k = words(&l);
                k.sort();
                k
            };
            if !seen.iter().any(|(k, _)| *k == key) {
                seen.push((key, l));
            }
        }
    }
    match seen.len() {
        0 => Period::None,
        1 => Period::One(seen.remove(0).1),
        _ => Period::Several(seen.into_iter().map(|(_, l)| l).collect()),
    }
}

/// `question` with the deictic phrase ("that quarter") replaced by the resolved period, or the period appended when the
/// planner had already dropped the phrase.
pub fn substitute(question: &str, kind: &str, period: &str) -> String {
    let lower = question.to_lowercase();
    for lead in ["that", "this", "the same", "said"] {
        let needle = format!("{lead} {kind}");
        if let Some(at) = lower.find(&needle) {
            let end = at + needle.len();
            if question.is_char_boundary(at) && question.is_char_boundary(end) {
                return format!("{}{}{}", &question[..at], period, &question[end..]);
            }
        }
    }
    format!("{question} (the {kind} meant is {period})")
}

#[cfg(test)]
mod tests {
    use super::*;
    use docket_proto::api::Citation;

    fn cite(name: &str) -> Vec<Citation> {
        vec![Citation {
            label: "[x]".into(),
            source_display_name: name.into(),
            chunk_id: "c".into(),
            evidence_version_id: Some("v".into()),
            ..Default::default()
        }]
    }

    fn fact(q: &str, n: &str, unit: Option<&str>, version: &str) -> Fact {
        Fact {
            question: q.into(),
            value: Some(Figure {
                number: n.into(),
                unit: unit.map(String::from),
            }),
            versions: vec![version.into()],
            cites: cite("R.pdf"),
        }
    }

    #[test]
    fn exact_decimals_drive_both_comparison_narration_and_values() {
        for (a, b, word, gap) in [
            (
                "100000000000.00000001",
                "100000000000.00000002",
                "an increase",
                "0.00000001",
            ),
            (
                "100000000000.00000002",
                "100000000000.00000001",
                "a decrease",
                "-0.00000001",
            ),
            ("-2.00000001", "-2.00000002", "a decrease", "-0.00000001"),
            ("0", "0", "no change", "0"),
        ] {
            let first = fact("March revenue", a, Some("USD"), "v1");
            let second = fact("April revenue", b, Some("USD"), "v1");
            let change = render(Op::Change, true, &first, &second).unwrap();
            assert!(change.text.contains(word), "{}", change.text);
            assert_eq!(change.values[0].number, gap);
            let difference = render(Op::Difference, false, &first, &second).unwrap();
            assert_eq!(difference.values[0].number, gap.trim_start_matches('-'));
            assert_eq!(
                difference.text.contains("no difference"),
                gap == "0",
                "{}",
                difference.text
            );
        }
    }

    #[test]
    fn change_questions_are_told_from_questions_that_name_their_own_subject() {
        for said in [
            "By how much did it change?",
            "What is the percentage change?",
            "How much did it increase?",
            "What was the change?",
            "How much did they change by?",
        ] {
            assert!(is_change(said), "{said}");
        }
        for said in [
            "How much did revenue change?",
            "By how much did revenue change in May?",
            "Did the lease change?",
            "What changed in the contract?",
            "How did it change from 2023 to 2024?",
        ] {
            assert!(!is_change(said), "{said}");
        }
    }

    #[test]
    fn two_figures_compare_only_as_the_same_measure_of_the_same_thing_in_one_unit() {
        let (a, b) = (
            fact(
                "How much did turbine K-05 generate in March 2025?",
                "1090",
                Some("mwh"),
                "v1",
            ),
            fact(
                "How much did turbine K-05 generate in April 2025?",
                "951",
                Some("mwh"),
                "v1",
            ),
        );
        assert_eq!(comparable(&a, &b, false), Ok(()));
        // mutation: another entity
        let other = fact(
            "How much did turbine K-06 generate in April 2025?",
            "951",
            Some("mwh"),
            "v1",
        );
        assert_eq!(comparable(&a, &other, false), Err(Why::Measure));
        // mutation: another unit or scale
        assert_eq!(
            comparable(
                &a,
                &fact(
                    "How much did turbine K-05 generate in April 2025?",
                    "951",
                    Some("kwh"),
                    "v1"
                ),
                false
            ),
            Err(Why::Unit("mwh".into(), "kwh".into()))
        );
        assert!(matches!(
            comparable(
                &a,
                &fact(
                    "How much did turbine K-05 generate in April 2025?",
                    "951",
                    None,
                    "v1"
                ),
                false
            ),
            Err(Why::Unit(..))
        ));
        // mutation: a missing citation, a missing value
        let mut uncited = b.clone();
        uncited.cites.clear();
        assert_eq!(comparable(&a, &uncited, false), Err(Why::NoSource));
        let mut valueless = b.clone();
        valueless.value = None;
        assert_eq!(comparable(&a, &valueless, false), Err(Why::NoSource));
        // the same period and version is nothing to compare
        assert_eq!(comparable(&a, &a.clone(), false), Err(Why::Nothing));
    }

    #[test]
    fn versions_compare_for_a_change_of_one_period_only() {
        let q = "In the original FY2023 report, what was Customs brokerage revenue in the second quarter?";
        let (a, b) = (
            fact(q, "5018", Some("USD"), "v1"),
            fact(q, "3015", Some("USD"), "v2"),
        );
        assert_eq!(comparable(&a, &b, true), Ok(()));
        assert_eq!(comparable(&a, &b, false), Err(Why::Versions));
        // a different period AND a different version mixes two things
        let c = fact("In the original FY2023 report, what was Customs brokerage revenue in the third quarter?", "3015", Some("USD"), "v2");
        assert_eq!(comparable(&a, &c, true), Err(Why::BothVersionAndPeriod));
    }

    #[test]
    fn the_direction_is_stated_and_a_zero_base_has_no_percentage() {
        let (a, b) = (
            fact("What was expenditure in March?", "8000", Some("INR"), "v"),
            fact("What was expenditure in April?", "6500", Some("INR"), "v"),
        );
        let c = render(Op::Change, true, &a, &b).unwrap();
        assert!(
            c.text.contains("April minus March")
                && c.text.contains("-1500 INR")
                && c.text.contains("a decrease")
                && c.text.contains("-18.75%"),
            "{}",
            c.text
        );
        assert_eq!(c.expression, "6500 - 8000");
        let d = render(Op::Difference, false, &a, &b).unwrap();
        assert!(
            d.text.contains("March is higher than April")
                && d.text.contains("April minus March it is -1500 INR")
                && d.text.contains("R.pdf"),
            "{}",
            d.text
        );
        // reversing the order reverses the sign and the named direction, never the labels' meaning
        let r = render(Op::Change, false, &b, &a).unwrap();
        assert!(
            r.text
                .contains("Change from April to March: 8000 - 6500 = 1500 INR (an increase)"),
            "{}",
            r.text
        );
        let zero = fact("What was expenditure in May?", "0", Some("INR"), "v");
        let p = render(Op::Change, true, &zero, &a).unwrap();
        assert!(
            p.text.contains("not defined") && !p.text.contains('%'),
            "{}",
            p.text
        );
        let same = render(
            Op::Difference,
            false,
            &a,
            &fact("What was expenditure in June?", "8000", Some("INR"), "v"),
        )
        .unwrap();
        assert!(same.text.contains("no difference"), "{}", same.text);
    }

    #[test]
    fn a_deictic_period_resolves_to_one_period_or_is_asked_about() {
        assert_eq!(
            deictic_period(
                "What share of the group net sales in that quarter does that represent?"
            ),
            Some("quarter")
        );
        assert_eq!(deictic_period("And in this year?"), Some("year"));
        assert_eq!(
            deictic_period("What was revenue in the last quarter?"),
            None
        );
        let q3 = "In Tessellate Foods' 2024 results, what were Beverages net sales in Central Europe in Q3?".to_string();
        assert_eq!(
            period_of(std::slice::from_ref(&q3), "quarter"),
            Period::One("Q3 2024".into())
        );
        // the same quarter asked about twice is one candidate; two quarters are two
        let again = "And the group net sales in Q3 2024?".to_string();
        assert_eq!(
            period_of(&[q3.clone(), again], "quarter"),
            Period::One("Q3 2024".into())
        );
        assert!(
            matches!(period_of(&[q3.clone(), "And Q4 2024?".to_string()], "quarter"), Period::Several(l) if l.len() == 2)
        );
        assert_eq!(period_of(&[q3], "month"), Period::None);
        assert_eq!(
            substitute("What share in that quarter?", "quarter", "Q3 2024"),
            "What share in Q3 2024?"
        );
        assert!(substitute("What share?", "quarter", "Q3 2024")
            .contains("the quarter meant is Q3 2024"));
    }

    #[test]
    fn change_paraphrases_are_recognised_and_questions_with_a_subject_are_not() {
        for said in [
            "What's the delta?",
            "How much did it go up?",
            "How much did it go down?",
            "What was the increase?",
            "By what percentage is it higher?",
            "By what percent did it increase?",
            "How much did it change compared to the previous?",
            "What is the percentage growth?",
            "How much did it drop relative to the earlier one?",
        ] {
            assert!(is_change(said), "{said}");
        }
        for said in [
            "What is the delta in headcount?",
            "How much did the budget go up in the lease?",
            "By what percentage is revenue higher?",
            "Is it higher in Q3?",
            "How much higher is the Libraries figure?",
        ] {
            assert!(!is_change(said), "{said}");
        }
    }

    #[test]
    fn the_measure_key_compares_words_not_five_letter_prefixes() {
        // inflections of one word match
        assert_eq!(
            measure_key("How much did Libraries generate?"),
            measure_key("How much did the library generated?")
        );
        assert_eq!(
            measure_key("What were the revenues in March?"),
            measure_key("What was revenue in April?")
        );
        // different words that share a prefix, and different identifiers, never match
        assert_ne!(
            measure_key("What was the energy cost?"),
            measure_key("What was the energetic cost?")
        );
        assert_ne!(
            measure_key("What was the maintenance cost?"),
            measure_key("What was the maintain cost?")
        );
        assert_ne!(
            measure_key("What did turbine K-05 generate?"),
            measure_key("What did turbine K-06 generate?")
        );
        assert_ne!(
            measure_key("What was net sales?"),
            measure_key("What was gross sales?")
        );
        assert_ne!(
            measure_key("What was revenue per customer?"),
            measure_key("What was revenue?")
        );
        // a filler word does not make two questions different
        assert_eq!(
            measure_key("What was the total revenue of Libraries in March?"),
            measure_key("What was the revenue for Libraries in April?")
        );
    }

    #[test]
    fn negative_bases_and_zero_bases_never_give_a_percentage_pointing_the_wrong_way() {
        let (a, b) = (
            fact(
                "What was the net result in March?",
                "-200",
                Some("USD"),
                "v",
            ),
            fact("What was the net result in April?", "100", Some("USD"), "v"),
        );
        let c = render(Op::Change, true, &a, &b).unwrap();
        assert!(
            c.text.contains("100 - -200 = 300 USD (an increase)")
                && c.text.contains("negative")
                && !c.text.contains('%'),
            "{}",
            c.text
        );
        let d = render(Op::Difference, false, &b, &a).unwrap();
        assert!(
            d.text.contains("April is higher than March") || d.text.contains("higher"),
            "{}",
            d.text
        );
        // a unit written in different scale words is a different unit, never silently equal
        let thousand = fact(
            "What was the net result in May?",
            "1",
            Some("USD thousand"),
            "v",
        );
        assert!(matches!(
            comparable(&a, &thousand, false),
            Err(Why::Unit(..))
        ));
    }
}
