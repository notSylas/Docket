//! Does a cited passage hold the figures and named things of the sentence that cites it, is every material sentence cited,
//! and is a total asked of several documents actually stated (port of the attribution part of `citation_audit.py`,
//! `claim_coverage.py` and `multisource.py`).

use super::text::{
    captures, drop_possessive, figures, find, is_match, one_of, re, replace, scale_constants, stem,
    tags, without_tags, words,
};
use super::{Audit, Draft, Evidence, IRRELEVANT, SUM_INCOMPLETE, UNCITED, UNKNOWN};
use crate::decimal::Decimal;

const COMMON: &str = "the this that these those and for from with note table sheet total column columns row rows part values value count sum average highest lowest difference first second computed docket combined result";
const CURRENCY: &str = "gbp usd eur jpy chf cad aud nzd inr cny sek nok dkk zar";
const UNITISH: &str = "mwh kwh gwh co2e ebitda ebit vat gdp fy ytd";
const MONTHS: &str = "january february march april may june july august september october november december sept jan feb mar apr jun jul aug sep oct nov dec";
const SKIP: &str = "what which when where who how why does did total";
const FUNCTION: &str = "based according however therefore thus hence since given although though whereas while also additionally furthermore moreover overall likely probably possibly perhaps apparently seemingly presumably generally typically usually here there this that these those they their then when where which what who why how yes note notes please see per in on at for from with without under over after before during between among across within through into onto if as so but and or not nor all any each both some such other another more most less least many much one two";

/// Tokens of `text` for name matching, with the squashed form of hyphenated and spaced runs.
pub(super) fn entity_tokens(text: &str) -> std::collections::BTreeSet<String> {
    let plain = drop_possessive(&text.to_lowercase()).replace(['\u{2019}', '\''], "");
    let parts = words(&plain);
    let mut out: std::collections::BTreeSet<String> = parts.iter().map(|w| stem(w)).collect();
    let squashed = replace(re!(r"(?<=[a-z0-9])[-_ ]+(?=[a-z0-9])"), &plain, "");
    out.extend(
        words(&squashed)
            .iter()
            .filter(|w| w.len() > 2)
            .map(|w| stem(w)),
    );
    out.extend(parts.windows(2).map(|w| w.concat()));
    out
}

/// Quoted strings and runs of capitalised words that the sentence asserts.
fn entities(claim: &str) -> Vec<String> {
    let mut found: Vec<String> = captures(re!(r#"["“]([^"”]{3,60})["”]"#), claim)
        .map(|c| c[1].to_string())
        .collect();
    for m in find(
        re!(r"[A-Z][A-Za-z0-9&'-]{2,}(?:\s+[A-Z][A-Za-z0-9&'-]{2,})*"),
        claim,
    ) {
        let before = claim[..m.start()].trim_end();
        let opened =
            before.trim_end_matches(['"', '\'', '“', '”', '‘', '’', ')', ']', '*', '_', ' ']);
        let sentence_end =
            |s: &str, extra: &str| s.chars().last().is_some_and(|c| extra.contains(c));
        let mut initial = before.is_empty()
            || sentence_end(before, ".!?:-*•")
            || (opened != before && (opened.is_empty() || sentence_end(opened, ".!?:")));
        let mut run: Vec<&str> = m.as_str().split_whitespace().collect();
        while run.len() > 1 && one_of(&run[0].to_lowercase(), FUNCTION) {
            run.remove(0);
        }
        if run.len() == 1
            && one_of(
                &drop_possessive(run[0])
                    .trim_end_matches(['\'', '’'])
                    .to_lowercase(),
                FUNCTION,
            )
        {
            continue;
        }
        let mut tokens: Vec<String> = vec![];
        for token in run {
            let possessive = is_match(re!(r"(?i)['\u2019]s?$"), token);
            tokens.push(replace(re!(r"(?i)['\u2019]s?$"), token, ""));
            if possessive {
                let name = tokens.join(" ");
                if name.contains(' ') || !initial {
                    found.push(name);
                }
                tokens.clear();
                initial = false;
            }
        }
        let name = tokens.join(" ");
        if !name.is_empty() && (name.contains(' ') || !initial) {
            found.push(name);
        }
    }
    found.retain(|e| !e.trim().is_empty());
    found.sort();
    found.dedup();
    found
}

/// Every distinctive token of the name is in the cited passage or its identity.
fn entity_held(
    entity: &str,
    held: &std::collections::BTreeSet<String>,
    question: &std::collections::BTreeSet<String>,
    attested: &str,
) -> bool {
    let raw = drop_possessive(&entity.to_lowercase()).replace(['\u{2019}', '\''], "");
    let all = words(&raw);
    let always = [COMMON, CURRENCY, MONTHS, UNITISH, SKIP].join(" ");
    if all.is_empty() || all.iter().all(|w| one_of(w, &always)) {
        return true;
    }
    let kept: Vec<String> = all
        .into_iter()
        .filter(|w| !one_of(w, COMMON) && !one_of(w, CURRENCY) && !one_of(w, SKIP))
        .collect();
    let stems: Vec<String> = kept.iter().map(|w| stem(w)).collect();
    let joined = kept.concat();
    if stems.iter().all(|s| held.contains(s))
        || held.contains(&joined)
        || held.contains(&stem(&joined))
    {
        return true;
    }
    let Some(first) = stems.first().filter(|f| f.len() >= 4) else {
        return false;
    };
    (stems.iter().all(|s| question.contains(s)) && held.contains(first))
        || (question.contains(first) && attested.contains(&format!(" {} ", kept.join(" "))))
}

/// Sentences of one line, trailing citation tags kept with their sentence.
fn sentences(line: &str) -> Vec<&str> {
    let mut out = vec![];
    let mut at = 0;
    for cut in find(re!(r"(?<=[.!?\]])\s+(?!\[[^\[\]]*#)(?=\S)"), line) {
        if line[..cut.start()].trim_end().ends_with(['.', '!', '?'])
            || is_match(
                re!(r"[.!?](?:\s*\[[^\[\]]*#[^\[\]]*\])+$"),
                &line[..cut.start()],
            )
        {
            out.push(&line[at..cut.start()]);
            at = cut.end();
        }
    }
    out.push(&line[at..]);
    out.retain(|s| !s.trim().is_empty());
    out
}

fn material(text: &str) -> bool {
    let body = without_tags(text);
    is_match(re!(r"[A-Za-z0-9]"), &body)
        && !(body.trim_end().ends_with(':') && !is_match(re!(r"[.!?]"), &body))
}

/// Material sentences that no citation tag covers.
fn uncovered<'a>(answer: &'a str, cited: &[&Evidence]) -> Vec<&'a str> {
    let mut pending = vec![];
    for line in answer.lines() {
        let mut here = vec![];
        for part in sentences(line) {
            if cited.iter().any(|c| part.contains(&c.label)) {
                here.clear();
                if !material(part) {
                    pending.clear();
                }
            } else if material(part) && !is_match(re!(r"^\s*Cited source:"), part) {
                here.push(part);
            }
        }
        pending.append(&mut here);
    }
    pending
}

pub(super) fn check(draft: &Draft, out: &mut Audit) {
    let claims = without_tags(&draft.lines.join(" "));
    let has_claim =
        !figures(&claims).is_empty() || find(re!(r"[A-Za-z]{3,}"), &claims).count() >= 5;
    if has_claim && draft.cited.is_empty() {
        out.push(UNCITED, "the answer states facts and cites no passage");
    }
    if draft
        .lines
        .iter()
        .flat_map(|l| tags(l))
        .any(|t| !draft.cited.iter().any(|c| c.label == t))
    {
        out.push(UNKNOWN, "a citation tag matches no cited passage");
    }
    let question = entity_tokens(draft.question);
    let attested = format!(
        " {} ",
        draft
            .seen
            .iter()
            .map(|p| words(&p.text).join(" "))
            .collect::<Vec<_>>()
            .join(" ")
    );
    let proven: Vec<&Decimal> = draft.proofs.iter().map(|p| &p.value).collect();
    let boundary = super::dates::boundary_days(&draft.lines, draft.question, draft.cited);
    for line in &draft.lines {
        let named: Vec<&&Evidence> = draft
            .cited
            .iter()
            .filter(|c| tags(line).any(|t| t == c.label))
            .collect();
        if named.is_empty() {
            continue;
        }
        let claim = without_tags(line);
        let held = named
            .iter()
            .map(|p| p.text.as_str())
            .collect::<Vec<_>>()
            .join(" ");
        let identity = named
            .iter()
            .map(|p| p.identity())
            .collect::<Vec<_>>()
            .join(" ");
        let tokens = entity_tokens(&format!("{held} {identity}"));
        let printed = figures(&held);
        let constants = scale_constants(std::slice::from_ref(&claim));
        let mut missing: Vec<String> = figures(&claim)
            .into_iter()
            .filter(|d| {
                !printed.contains(d)
                    && !draft.asked.contains(d)
                    && !proven.contains(&d)
                    && !constants.contains(d)
                    && !boundary.contains(d)
            })
            .map(|d| d.to_string())
            .collect();
        missing.extend(
            entities(&claim)
                .into_iter()
                .filter(|e| !entity_held(e, &tokens, &question, &attested)),
        );
        if !missing.is_empty() {
            missing.truncate(4);
            out.push(
                IRRELEVANT,
                format!("cited passage does not contain: {}", missing.join(", ")),
            );
        }
    }
    let mut computed: Vec<&Decimal> = vec![];
    for proof in draft.proofs {
        computed.push(&proof.value);
        computed.extend(&proof.operands);
    }
    let loose = uncovered(draft.answer, draft.cited)
        .into_iter()
        .any(|part| {
            let held = figures(part);
            !is_match(
                re!(r"(?i)^\s*(?:Note:|Not established:|Cited source)"),
                part,
            ) && !(!held.is_empty() && held.iter().all(|d| computed.contains(&d)))
        });
    if loose && !out.has(UNCITED) {
        out.push(UNCITED, "material claim(s) have no citation coverage");
    }
}

fn numbers(text: &str) -> Vec<Decimal> {
    find(
        re!(r"(?<![\w.])(?:\d{1,2}(?:,\d{2})+,\d{3}(?:\.\d+)?|\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?![\w])"),
        text,
    )
    .filter_map(|m| Decimal::parse(&m.as_str().replace(',', "")).ok())
    .collect()
}

/// `multisource.check`: a sum across sources states the sum, or says what is missing.
pub(super) fn total(draft: &Draft, out: &mut Audit) {
    let question = draft.question;
    let cue = re!(
        r"(?i)\b(in total|total of|totals?|combined|together|altogether|sum of|in all|overall|add(?:ed)? up|aggregate)\b"
    );
    let explicit = re!(
        r"(?i)\b(in total|total of|combined|together|altogether|sum of|add(?:ed)? up|aggregate)\b"
    );
    let compares = re!(
        r"(?i)\b(?:differences?|differ\w*|than|compared?\s+(?:to|with)|versus|vs\.?|(?:how much|by how much)\s+(?:more|less|larger|smaller|higher|lower|greater|bigger|fewer)|(?:larger|smaller|higher|lower|greater|bigger)\s+than|change[sd]?|increase[sd]?|decrease[sd]?)\b"
    );
    if !is_match(cue, question) || (!is_match(explicit, question) && is_match(compares, question)) {
        return;
    }
    let cited: Vec<String> = draft
        .cited
        .iter()
        .map(|p| p.source_name.to_lowercase())
        .collect();
    let mut named: Vec<String> = find(
        re!(r"(?i)[\w\-]+\.(?:csv|xlsx|xls|pdf|docx|doc|txt|md|eml)\b"),
        question,
    )
    .map(|m| m.as_str().to_lowercase())
    .collect();
    named.dedup();
    if named.len() >= 2 {
        let missing: Vec<&str> = named
            .iter()
            .filter(|f| !cited.contains(f))
            .map(String::as_str)
            .collect();
        if !missing.is_empty() {
            out.push(
                SUM_INCOMPLETE,
                format!(
                    "no figure was found in {}, so the total across {} cannot be established",
                    missing.join(", "),
                    named.join(", ")
                ),
            );
            return;
        }
    }
    let mut documents: Vec<&str> = draft.cited.iter().map(|p| p.source_name.as_str()).collect();
    documents.sort_unstable();
    documents.dedup();
    if documents.len() < 2 {
        return;
    }
    let mut stated = numbers(draft.answer);
    stated.retain(|v| !super::text::is_year(v));
    // a stated figure that exactly one cited document prints is that document's operand
    let mut operands: Vec<(&str, Decimal)> = vec![];
    for value in &stated {
        let owners: Vec<&str> = documents
            .iter()
            .filter(|d| {
                draft
                    .cited
                    .iter()
                    .any(|p| p.source_name == **d && numbers(&p.text).contains(value))
            })
            .copied()
            .collect();
        if let [owner] = owners.as_slice() {
            if !operands.iter().any(|o| o.0 == *owner) {
                operands.push((owner, value.clone()));
            }
        }
    }
    if operands.len() < 2 {
        return;
    }
    operands.truncate(5);
    let summed = (0u32..1 << operands.len())
        .filter(|m| m.count_ones() >= 2)
        .any(|mask| {
            operands
                .iter()
                .enumerate()
                .filter(|(i, _)| mask & (1 << i) != 0)
                .try_fold(Decimal::zero(), |t, (_, o)| t.add(&o.1, 28))
                .is_ok_and(|sum| stated.contains(&sum))
        });
    if !summed {
        let shown = operands
            .iter()
            .map(|(d, v)| format!("{v} ({d})"))
            .collect::<Vec<_>>()
            .join("; ");
        out.push(
            SUM_INCOMPLETE,
            format!("the answer gives {shown} but states no total of them"),
        );
    }
}
