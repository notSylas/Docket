//! A stated direction or version role that the figures contradict (port of `query/direction.py`). Version roles come from
//! the stored version order and role words in the file name or title; when two versions are cited and no role can be told, a role or old-to-new claim is withheld.

use super::text::{captures, figures, find, is_match, re, replace};
use super::{Audit, Draft, DIRECTION, ROLE};
use crate::decimal::Decimal;
use std::collections::{BTreeMap, BTreeSet};

const OLD: &str = r"(?i)\b(?:original|previous|prior|earlier|older|superseded|initial)\b";
const NEW: &str = r"(?i)\b(?:revised|updated|amended|restated|latest|newer|corrected)\b";
const VERSION: &str = r"(?i)\b(?:original|revis\w+|amend\w+|updat\w+|restat\w+|supersed\w+|version|previous|prior|earlier|latest|newer|older|corrected)\b";

#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
enum Age {
    Old,
    New,
}

struct Figure {
    start: usize,
    end: usize,
    value: Decimal,
}

fn value(text: &str) -> Option<Decimal> {
    let digits: String = text
        .chars()
        .filter(|c| c.is_ascii_digit() || *c == '.')
        .collect();
    Decimal::parse(digits.trim_matches('.')).ok()
}

/// Operand-like figures of a sentence; bare years are not operands.
fn operands(sentence: &str) -> Vec<Figure> {
    let number = re!(
        r"(?<![\w.,])([£$€])?\s?(\d{1,2}(?:,\d{2})+,\d{3}(?:\.\d+)?|\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(\s?%)?(?![\w])"
    );
    captures(number, sentence)
        .filter_map(|c| {
            let m = c.get(0)?;
            let raw = c.get(2)?.as_str();
            let year =
                is_match(re!(r"^(?:19|20)\d{2}$"), raw) && c.get(1).is_none() && c.get(3).is_none();
            (!year).then(|| {
                Some(Figure {
                    start: m.start(),
                    end: m.end(),
                    value: value(raw)?,
                })
            })?
        })
        .collect()
}

/// Signed direction words, negation applied.
fn signs(sentence: &str) -> Vec<i8> {
    let scrubbed = replace(
        re!(r"(?i)\bup\s+to\b|\bmore\s+than\s+\d|\bless\s+than\s+\d|\bat\s+least\b"),
        sentence,
        " ",
    );
    let pattern = re!(
        r"(?i)\b(?:(increas\w*|ris(?:e|es|en|ing)|rose|grew|grow(?:s|n|ing|th)?|climb\w*|jump\w*|surg\w*|gain\w*|higher|larger|greater|bigger|went up|up by|upward)|(decreas\w*|declin\w*|fell|fall(?:s|en|ing)?|drop\w*|reduc\w*|shr[au]nk|shrink\w*|dip\w*|lower|smaller|went down|down by|downward|cut))\b"
    );
    captures(pattern, &scrubbed)
        .filter_map(|c| {
            let start = c.get(0)?.start();
            let mut sign = if c.get(1).is_some() { 1 } else { -1 };
            let words: Vec<&str> = find(re!(r"[\w']+"), &scrubbed[..start])
                .map(|m| m.as_str())
                .collect();
            if words
                .iter()
                .rev()
                .take(3)
                .any(|w| is_match(re!(r"(?i)\b(?:not|never|no|neither|nor|hardly)\b|n't\b"), w))
            {
                sign = -sign;
            }
            Some(sign)
        })
        .collect()
}

fn sign(a: &Decimal, b: &Decimal) -> i8 {
    b.compare(a) as i8
}

fn gap(a: &Decimal, b: &Decimal) -> Option<Decimal> {
    b.sub(a, 28).ok().map(|d| d.abs())
}

fn change(actual: i8) -> &'static str {
    if actual > 0 {
        "an increase"
    } else {
        "a decrease"
    }
}

fn from_to<'a>(sentence: &str, figs: &'a [Figure]) -> Vec<(&'a Decimal, &'a Decimal)> {
    let mut out = vec![];
    for m in find(re!(r"(?i)\bfrom\b"), sentence) {
        let after: Vec<&Figure> = figs.iter().filter(|f| f.start >= m.end()).collect();
        let [a, b, ..] = after.as_slice() else {
            continue;
        };
        let lead = &sentence[m.end()..a.start];
        if is_match(re!(r"\d"), lead) || a.start - m.end() > 40 {
            continue;
        }
        let between = &sentence[a.end..b.start];
        if is_match(re!(r"(?i)\b(?:to|into)\b|->|\u2192"), between)
            && between.len() <= 45
            && !between.contains(['.', ';'])
        {
            out.push((&a.value, &b.value));
        }
    }
    out
}

fn age_of(word: &str) -> Age {
    if is_match(re!(OLD), word) {
        Age::Old
    } else {
        Age::New
    }
}

/// (value, role, whether it is the figure's own label rather than where it is printed)
fn roles_in(sentence: &str, figs: &[Figure]) -> Vec<(Decimal, Age, bool)> {
    let mut out = vec![];
    let mut previous = 0;
    for f in figs {
        let back = replace(re!(r"^\s*\([^)]*\)"), &sentence[previous..f.start], "");
        previous = f.end;
        let back = find_last_part(&back);
        let words: Vec<&str> = find(re!(r"[\w']+"), back).map(|m| m.as_str()).collect();
        let mut label = words
            .iter()
            .rev()
            .take(4)
            .find(|w| is_match(re!(OLD), w) || is_match(re!(NEW), w))
            .map(|w| age_of(w));
        let forward: String = sentence[f.end..].chars().take(60).collect();
        let bracket = re!(
            r"(?i)^\s*\(\s*(?:the\s+)?(?:\w+\s+){0,2}?(original|previous|prior|earlier|older|superseded|initial|revised|updated|amended|restated|latest|newer|corrected)\b"
        );
        if let Some(c) = captures(bracket, &forward).next() {
            label = Some(age_of(&c[1]));
        }
        if let Some(age) = label {
            out.push((f.value.clone(), age, true));
        }
        let place = re!(
            r"(?i)^\s*\w*\s*(?:in|from|per|of|on)\s+(?:the\s+|its\s+)?(original|previous|prior|earlier|older|superseded|initial|revised|updated|amended|restated|latest|newer|corrected)\b"
        );
        let placed = captures(place, &forward).next().map(|c| age_of(&c[1]));
        if let Some(age) = placed {
            out.push((f.value.clone(), age, false));
        }
    }
    out
}

fn find_last_part(back: &str) -> &str {
    let cut = find(re!(r"[;,.()]|\b(?:to|and|versus|vs)\b"), back)
        .last()
        .map_or(0, |m| m.end());
    &back[cut..]
}

/// version id -> role: a superseded status or a recorded replacement, then role words in the file name or title.
fn version_roles(draft: &Draft) -> BTreeMap<String, Age> {
    let mut marks: BTreeMap<String, BTreeSet<Age>> = BTreeMap::new();
    for p in draft.cited {
        let name = replace(re!(r"[_\-.]+"), &p.source_name, " ");
        let mark = marks.entry(p.version_id.clone()).or_default();
        let record = draft.versions.iter().find(|r| r.version_id == p.version_id);
        let name = match record {
            Some(r) => format!("{name} {}", replace(re!(r"[_\-.]+"), &r.titles, " ")),
            None => name,
        };
        if is_match(re!(NEW), &name) {
            mark.insert(Age::New);
        }
        if is_match(re!(OLD), &name) {
            mark.insert(Age::Old);
        }
    }
    for record in draft.versions {
        if record.superseded {
            if let Some(mark) = marks.get_mut(&record.version_id) {
                mark.insert(Age::Old);
            }
        }
        for older in &record.replaces {
            // only an order between two cited versions says which of them a figure belongs to
            if marks.contains_key(older) && marks.contains_key(&record.version_id) {
                marks.entry(older.clone()).or_default().insert(Age::Old);
                marks
                    .entry(record.version_id.clone())
                    .or_default()
                    .insert(Age::New);
            }
        }
    }
    if marks.len() < 2 {
        return BTreeMap::new();
    }
    let mut decided: BTreeMap<String, Age> = marks
        .iter()
        .filter(|(_, m)| m.len() == 1)
        .filter_map(|(v, m)| Some((v.clone(), *m.iter().next()?)))
        .collect();
    if marks.len() == 2 && decided.len() == 1 {
        if let Some((_, age)) = decided.iter().next().map(|(v, a)| (v.clone(), *a)) {
            if let Some((other, _)) = marks
                .iter()
                .find(|(v, m)| !decided.contains_key(*v) && m.is_empty())
            {
                decided.insert(
                    other.clone(),
                    if age == Age::Old { Age::New } else { Age::Old },
                );
            }
        }
    }
    if decided.values().collect::<BTreeSet<_>>().len() < 2 {
        return BTreeMap::new();
    }
    decided
}

/// Roles of the cited versions that print `value`; `None` when one of them has no known role.
fn printed_in(
    value: &Decimal,
    draft: &Draft,
    roles: &BTreeMap<String, Age>,
) -> Option<BTreeSet<Age>> {
    draft
        .cited
        .iter()
        .filter(|c| figures(&c.text).contains(value))
        .map(|c| roles.get(&c.version_id).copied())
        .collect()
}

struct Flags<'a> {
    out: &'a mut Audit,
}

impl Flags<'_> {
    fn flag(&mut self, code: &'static str, detail: String, figs: &[Figure], extra: &[Decimal]) {
        let mut values: Vec<Decimal> = figs
            .iter()
            .map(|f| f.value.clone())
            .filter(|v| !super::text::is_year(v))
            .collect();
        values.extend_from_slice(extra);
        self.out.withdraw(&values);
        self.out.push(code, detail);
    }
}

pub(super) fn check(draft: &Draft, out: &mut Audit) {
    let roles = version_roles(draft);
    let versions: BTreeSet<&str> = draft.cited.iter().map(|c| c.version_id.as_str()).collect();
    // only where a document version is spoken of: "the previous year" of two unrelated files needs no order between them
    let revision = re!(
        r"(?i)\b(?:original|revis\w+|amend\w+|restat\w+|supersed\w+|updated|version|corrected)\b"
    );
    let unknown_order =
        roles.is_empty() && versions.len() > 1 && is_match(revision, draft.question);
    let version_question = is_match(re!(VERSION), draft.question);
    let mut flags = Flags { out };
    let mut sentences = vec![];
    for line in &draft.lines {
        let clean = replace(re!(r"\*+|`"), &super::text::without_tags(line), "");
        let mut at = 0;
        for cut in find(re!(r"(?<=[.!?])\s+(?=[A-Z\[(*])"), &clean) {
            sentences.push(clean[at..cut.start()].to_string());
            at = cut.end();
        }
        sentences.push(clean[at..].to_string());
    }
    let parsed: Vec<(&String, Vec<Figure>)> = sentences.iter().map(|s| (s, operands(s))).collect();
    let mut labelled = vec![];
    for (s, figs) in &parsed {
        if figs.is_empty() {
            continue;
        }
        let said = signs(s);
        let in_version = version_question || is_match(re!(VERSION), s);
        let unchanged = is_match(
            re!(
                r"(?i)\b(?:unchanged|no\s+change|did\s+not\s+change|didn't\s+change|remained\s+(?:the\s+same|flat|unchanged)|stayed\s+the\s+same|the\s+same)\b"
            ),
            s,
        );
        let ranges = from_to(s, figs);
        for (a, b) in &ranges {
            if a == b {
                if !said.is_empty() && !unchanged {
                    flags.flag(DIRECTION, format!("{a} to {b} is no change"), figs, &[]);
                }
                continue;
            }
            let actual = sign(a, b);
            let extra: Vec<Decimal> = gap(a, b).into_iter().collect();
            if !said.is_empty() && said.iter().all(|x| *x != actual) {
                flags.flag(
                    DIRECTION,
                    format!("from {a} to {b} is {}", change(actual)),
                    figs,
                    &extra,
                );
            } else if said.is_empty() && unchanged {
                flags.flag(DIRECTION, format!("from {a} to {b} is a change"), figs, &[]);
            }
            if in_version {
                if !roles.is_empty()
                    && printed_in(a, draft, &roles) == Some(BTreeSet::from([Age::New]))
                    && printed_in(b, draft, &roles) == Some(BTreeSet::from([Age::Old]))
                {
                    flags.flag(
                        ROLE,
                        format!("the change runs from the newer {a} to the older {b}"),
                        figs,
                        &extra,
                    );
                } else if unknown_order {
                    flags.flag(
                        ROLE,
                        format!("which of {a} and {b} is the earlier version is not established"),
                        figs,
                        &extra,
                    );
                }
            }
        }
        compare(s, figs, &mut flags);
        let marks = roles_in(s, figs);
        for (v, age, _) in &marks {
            let other = if *age == Age::Old { Age::New } else { Age::Old };
            if !roles.is_empty() && printed_in(v, draft, &roles) == Some(BTreeSet::from([other])) {
                flags.flag(
                    ROLE,
                    format!("{v} is labelled with the other version than the one that prints it"),
                    figs,
                    &[],
                );
            } else if unknown_order {
                flags.flag(
                    ROLE,
                    format!("which version {v} belongs to is not established"),
                    figs,
                    &[],
                );
            }
        }
        if !said.is_empty() && in_version && ranges.is_empty() {
            if unknown_order {
                flags.flag(
                    ROLE,
                    "the order of the cited versions is not established".into(),
                    figs,
                    &[],
                );
            }
            let only = |age| {
                let found: BTreeSet<String> = figs
                    .iter()
                    .filter(|f| {
                        !roles.is_empty()
                            && printed_in(&f.value, draft, &roles) == Some(BTreeSet::from([age]))
                    })
                    .map(|f| f.value.to_string())
                    .collect();
                (found.len() == 1)
                    .then(|| {
                        found
                            .into_iter()
                            .next()
                            .and_then(|v| Decimal::parse(&v).ok())
                    })
                    .flatten()
            };
            if let (Some(a), Some(b)) = (only(Age::Old), only(Age::New)) {
                let actual = sign(&a, &b);
                if a != b && said.iter().all(|x| *x != actual) {
                    let extra: Vec<Decimal> = gap(&a, &b).into_iter().collect();
                    flags.flag(
                        DIRECTION,
                        format!("old {a} to new {b} is {}", change(actual)),
                        figs,
                        &extra,
                    );
                }
            }
        }
        let labels = |age| -> Vec<&Decimal> {
            let mut out: Vec<&Decimal> = marks
                .iter()
                .filter(|m| m.1 == age && m.2)
                .map(|m| &m.0)
                .collect();
            out.dedup();
            out
        };
        if let ([old], [new]) = (labels(Age::Old).as_slice(), labels(Age::New).as_slice()) {
            if old != new {
                labelled.push(((*old).clone(), (*new).clone()));
            }
        }
    }
    // the versions themselves fix the direction of a stated difference, whatever the labels say
    if !roles.is_empty() {
        let mut stated = vec![];
        for (_, figs) in &parsed {
            stated.extend(figs.iter().map(|f| f.value.clone()));
        }
        let mut pairs: Vec<(Decimal, Decimal)> = draft
            .proofs
            .iter()
            .filter(|p| p.operation == "diff" && p.operands.len() == 2)
            .flat_map(|p| {
                let (a, b) = (p.operands[0].clone(), p.operands[1].clone());
                [(a.clone(), b.clone()), (b, a)]
            })
            .collect();
        pairs.extend(
            stated
                .iter()
                .flat_map(|a| stated.iter().map(move |b| (a.clone(), b.clone()))),
        );
        labelled.extend(pairs.into_iter().filter(|(a, b)| {
            a != b
                && printed_in(a, draft, &roles) == Some(BTreeSet::from([Age::Old]))
                && printed_in(b, draft, &roles) == Some(BTreeSet::from([Age::New]))
        }));
    }
    for (old, new) in labelled {
        let actual = sign(&old, &new);
        let Some(between) = gap(&old, &new) else {
            continue;
        };
        for (s, figs) in &parsed {
            let said = signs(s);
            if figs.iter().any(|f| f.value == between)
                && !said.is_empty()
                && said.iter().all(|x| *x != actual)
            {
                flags.flag(
                    DIRECTION,
                    format!("old {old} to new {new} is {}", change(actual)),
                    figs,
                    &[old.clone(), new.clone()],
                );
            }
        }
    }
}

/// "A is higher than B", "A exceeds B": the comparison must hold between the two figures.
fn compare(sentence: &str, figs: &[Figure], flags: &mut Flags) {
    let than = re!(
        r"(?i)([£$€]?\s?\d[\d,]*(?:\.\d+)?\s?%?)[^.;\d]{0,40}?\b(?:is|was|are|were|being)\s+(not\s+|no\s+)?(?:(?:\w+)\s+){0,1}?(?:(?:by\s+)?[£$€]?\d[\d,]*(?:\.\d+)?\s?%?\s+(?:\w+\s+){0,2}?)?(higher|lower|greater|larger|smaller|more|less|bigger|fewer|above|below)\b[^.;\d]{0,15}?\bthan\b[^.;\d]{0,40}?([£$€]?\s?\d[\d,]*(?:\.\d+)?\s?%?)"
    );
    let exceeds = re!(
        r"(?i)([£$€]?\s?\d[\d,]*(?:\.\d+)?\s?%?)[^.;\d]{0,30}?\b((?:does\s+not|doesn't|did\s+not|didn't)\s+)?(exceed(?:s|ed)?|surpass(?:es|ed)?|outgrew)\b[^.;\d]{0,30}?([£$€]?\s?\d[\d,]*(?:\.\d+)?\s?%?)"
    );
    let found: Vec<_> = captures(than, sentence)
        .chain(captures(exceeds, sentence))
        .collect();
    for c in found {
        let (Some(a), Some(b)) = (
            c.get(1).and_then(|m| value(m.as_str())),
            c.get(4).and_then(|m| value(m.as_str())),
        ) else {
            continue;
        };
        let word = c.get(3).map_or("", |m| m.as_str()).to_lowercase();
        let up = !super::text::one_of(&word, "lower smaller less fewer below");
        let negated = c.get(2).is_some();
        let mut holds = if up {
            a.compare(&b).is_gt()
        } else {
            a.compare(&b).is_lt()
        };
        if negated {
            holds = !holds;
        }
        if !holds {
            let extra: Vec<Decimal> = gap(&a, &b).into_iter().collect();
            flags.flag(
                DIRECTION,
                format!(
                    "{a} is {}{word} {b} is false",
                    if negated { "not " } else { "" }
                ),
                figs,
                &extra,
            );
        }
    }
}
