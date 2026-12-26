//! A claim said in other words. It is established only when one closed set of meaning-preserving rewrites turns it into a
//! whole sentence of the cited passage: every name, figure, unit, period, qualifier and negation of that sentence is then in
//! the claim, none is added, and who does what to whom is unchanged. There is no similarity score and no free reordering:
//! the rewrites are the ones listed here, and anything else stays unproven.

use super::support::{excepted, sentences, tokens, Support};
use super::text::{is_match, re, regex, replace_all};
use fancy_regex::Regex;
use std::collections::BTreeSet;
use std::sync::LazyLock;

const ARTICLES: [&str; 3] = ["a", "an", "the"];
/// Words that may introduce an attribution besides the cited file's own name and headings.
const SOURCE_WORDS: [&str; 9] = [
    "the", "document", "policy", "report", "file", "passage", "source", "text", "cited",
];

/// Spellings of one thing made one. Nothing here touches a negation, a figure or a name.
static SPELLINGS: LazyLock<Vec<(Regex, &str)>> = LazyLock::new(|| {
    [
        (r"(?i)\bcannot\b", "can not"),
        (r"(?i)\bcan't\b", "can not"),
        (r"(?i)\bwon't\b", "will not"),
        (r"(?i)\b([a-z]+)n't\b", "$1 not"),
        (r"(?i)\bper cent\b", "percent"),
        (r"(?i)\be-mail\b", "email"),
        (r"(?i)\bprior to\b", "before"),
        (r"(?i)\bterminate(s)?\b", "end$1"),
        (r"(?i)\bterminated\b", "ended"),
        (r"(?i)\beither side\b", "either party"),
        (r"(?i)\bpayable (on|within)\b", "due $1"),
        (r"(?i)\bpermitted\b", "allowed"),
        (r"(?i)\bin order to\b", "to"),
        (r"(?i)\bhand(s|ed)? in\b", "submit$1"),
        (r"(?i)\bsubmitsed\b|\bsubmited\b", "submitted"),
        (r"(?i)\bpurchase(s|d)?\b", "buy$1"),
        (r"(?i)\bcommence(s)?\b", "start$1"),
        // "need not" and "do not need to" say the opposite and are left alone
        (r"(?i)(?<!\bnot )\bneeds? to\b", "must"),
        (r"(?i)\bis entitled to\b(?= \d)", "gets"),
        (r"(?i)\bare entitled to\b(?= \d)", "get"),
        (r"(?i)\breceive(s)?\b", "get$1"),
        // lower case only: "May" is a month
        (r"\bmay\b", "can"),
        (r"(?i)\b(?:is|are) (?:allowed|permitted|able) to\b", "can"),
        (
            r"(?i)\b(?:(?:is|are) required to|has to|have to|shall)\b",
            "must",
        ),
        (
            r"(?i)\b(?:approximately|roughly|around)\b(?= [\d£$€₹])",
            "about",
        ),
        (
            r"(?i)\b(?:a maximum of|up to|at most|no more than)\b(?= [\d£$€₹])",
            "upto",
        ),
        (
            r"(?i)\b(?:a minimum of|at least|no less than)\b(?= [\d£$€₹])",
            "atleast",
        ),
        (r"(?i)\bdaily\b", "per day"),
        (r"(?i)\bweekly\b", "per week"),
        (r"(?i)\bmonthly\b", "per month"),
        (r"(?i)\bquarterly\b", "per quarter"),
        (r"(?i)\b(?:yearly|annually)\b", "per year"),
        // "5 GBP a day", "each day"
        (
            r"(?i)(\d[\d.,%]*(?: [A-Za-z]+)?) (?:a|an) (hour|day|week|month|quarter|year)\b",
            "$1 per $2",
        ),
        (
            r"(?i)\b(?:each|every) (hour|day|week|month|quarter|year)\b",
            "per $1",
        ),
    ]
    .into_iter()
    .map(|(pattern, with)| (regex(pattern), with))
    .collect()
});

/// Words for the same people, made one only for a passage that does not use both, since one that does may tell them apart.
fn same_people(text: &str) -> String {
    let text = replace_all(
        re!(r"(?i)\b(?:members of staff|staff members)\b"),
        text,
        "staff",
    );
    let text = replace_all(
        re!(r"(?i)\b(?:member of staff|staff member)\b"),
        &text,
        "staff",
    );
    replace_all(re!(r"(?i)\bemployees?\b"), &text, "staff")
}

fn tells_people_apart(passage: &str) -> bool {
    is_match(re!(r"(?i)\bemployees?\b"), passage) && is_match(re!(r"(?i)\bstaff\b"), passage)
}

fn same_words(text: &str) -> String {
    SPELLINGS
        .iter()
        .fold(text.replace('’', "'"), |text, (pattern, with)| {
            replace_all(pattern, &text, with)
        })
}

/// The compared form: words and figures in order, with the punctuation that can move a condition.
fn canonical(text: &str) -> Vec<String> {
    let text = text.trim().trim_end_matches(['.', ':']).trim_end();
    let mut out: Vec<String> = vec![];
    let mut at = 0;
    let words = |part: &str, out: &mut Vec<String>| {
        out.extend(
            tokens(part)
                .into_iter()
                .filter(|t| !ARTICLES.contains(&t.as_str()))
                .map(|t| match t.as_str() {
                    "dollar" => "dollarsign".to_string(),
                    "euro" => "eur".to_string(),
                    _ => t,
                }),
        );
    };
    for mark in re!(r"[;:?!()]|,(?!\d)|(?<!\d),")
        .find_iter(text)
        .filter_map(Result::ok)
    {
        words(&text[at..mark.start()], &mut out);
        out.push(mark.as_str().to_string());
        at = mark.end();
    }
    words(&text[at..], &mut out);
    // "GBP 5" and "£5" are "5 GBP"
    for i in 1..out.len() {
        if ["gbp", "usd", "eur", "inr", "dollarsign"].contains(&out[i - 1].as_str())
            && out[i].starts_with(|c: char| c.is_ascii_digit())
        {
            out.swap(i - 1, i);
        }
    }
    out
}

/// A plain noun phrase: a subject holding a clause of its own cannot be moved as one thing.
fn simple(phrase: &str) -> bool {
    !is_match(
        re!(
            r"(?i)\b(?:if|when|whenever|that|which|who|where|after|before|unless|because|although|while)\b"
        ),
        phrase,
    )
}

/// One rewrite of a whole sentence. Each keeps the meaning; none applies to what it does not fully match.
fn rewrites(text: &str) -> Vec<String> {
    let mut out = vec![];
    let text = text.trim().trim_end_matches('.');
    // "In 2024, revenue was 5" = "In 2024 revenue was 5" = "Revenue was 5 in 2024": one clause, nothing qualified
    if let Ok(Some(m)) =
        re!(r"(?i)^((?:in|for|during|on|under|as of|from|at|per)\b[^,;:]{1,60}), ([^;:]+)$")
            .captures(text)
    {
        if !is_match(
            re!(
                r"(?i)\b(?:no|not|never|only|if|unless|except|but|and|or|nor|which|who|that)\b|,(?!\d)"
            ),
            &format!("{} {}", &m[1], &m[2]),
        ) {
            out.push(format!("{} {}", &m[1], &m[2]));
            out.push(format!("{} {}", &m[2], &m[1]));
        }
    }
    // "No pets are allowed except ..." = "Pets are not allowed except ..."
    if let Ok(Some(m)) = re!(r"(?i)^no ([a-z]+(?: [a-z]+)?) (is|are) allowed\b(.*)$").captures(text)
    {
        out.push(format!("{} {} not allowed{}", &m[1], &m[2], &m[3]));
    }
    // "Either party may end this contract with ..." = "This contract can be ended by either party with ..."
    if let Ok(Some(m)) = re!(
        r"(?i)^either party (can|must) end ((?:this|the) [a-z]+)((?: (?:with|by|on|after) .*)?)$"
    )
    .captures(text)
    {
        out.push(format!(
            "{} {} be ended by either party{}",
            &m[2], &m[1], &m[3]
        ));
    }
    // "Loans are approved by Maria Lopez" = "Maria Lopez approves loans"
    if let Ok(Some(m)) = re!(
        r"^([A-Za-z][\w '-]*?) (is|are|was|were) ([a-z]+?)(d|ed) by ((?!(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day|January|February|March|April|May|June|July|August|September|October|November|December)[A-Z][\w.'-]*(?: [A-Z][\w.'-]*)*|[Tt]he (?:[a-z]+ )?(?:manager|officer|team|director|committee|board|lead|head|department|supervisor))((?: (?:in|for|within|on|at|per|before|after|upto) .*)?)$"
    )
    .captures(text)
    {
        let (what, who, stem, tail) = (&m[1], &m[5], &m[3], &m[6]);
        if !simple(what) {
        } else if matches!(&m[2], "was" | "were") {
            out.push(format!("{who} {stem}{} {what}{tail}", &m[4]));
        } else {
            out.push(format!("{who} {stem}s {what}{tail}"));
            out.push(format!("{who} {stem}es {what}{tail}"));
            out.push(format!("{who} {stem} {what}{tail}"));
        }
    }
    // "Laptops can be borrowed for 14 days" = "You can borrow laptops for 14 days". Only for what the reader does: "refunds
    // can be issued" does not say that the reader can issue them.
    if let Ok(Some(m)) = re!(
        r"^([A-Za-z][\w '-]*?) (can|must) (not )?be (borrow|return|request|submit|claim|book|cancel|renew)(?:ed)((?: (?:in|for|within|on|at|per|before|after|until|upto) .*)?)$"
    )
    .captures(text)
    .map(|m| m.filter(|m| simple(&m[1])))
    {
        let not = m.get(3).map_or("", |g| g.as_str());
        out.push(format!("you {} {not}{} {}{}", &m[2], &m[4], &m[1], &m[5]));
    }
    // "Late returns cost 5 GBP" = "Late returns cost is 5 GBP" (and, with the next rule, "the cost of late returns is")
    if let Ok(Some(m)) = re!(r"^([A-Za-z][\w '-]*?) costs? ((?:about |upto |atleast )?[\d£$€₹].*)$")
        .captures(text)
        .map(|m| m.filter(|m| simple(&m[1])))
    {
        out.push(format!("{} cost is {}", &m[1], &m[2]));
    }
    // "the borrowing period for laptops is" = "laptop borrowing period is"
    if let Ok(Some(m)) = re!(
        r"(?i)^(?:the )?((?!(?:no|not|only|all|some|one|most|each|any)\b)[a-z]+(?: (?!(?:of|for|and|or|not|in|on|to)\b)[a-z]+)?) (?:of|for) (?:an? |the )?((?:(?!(?:of|for|and|or|not|no|in|on|to|per)\b)[\w'-]+ ){0,2}(?!(?:of|for|and|or|not|no|in|on|to|per)\b)[\w'-]+) (is|are|was|were) (.+)$"
    )
    .captures(text)
    {
        out.push(format!("{} {} {} {}", &m[2], &m[1], &m[3], &m[4]));
    }
    // "Maria Lopez is the approver" = "The approver is Maria Lopez"
    if let Ok(Some(m)) =
        re!(r"^([A-Z][\w.'-]+(?: [A-Z][\w.'-]+)+) (is|was) ([Tt]he [a-z]+(?: [a-z]+){0,3})$")
            .captures(text)
    {
        out.push(format!("{} {} {}", &m[3], &m[2], &m[1]));
    }
    out
}

/// Every form of one sentence: itself and what two rounds of rewrites make of it. Plurals are folded by `canonical`.
fn forms(text: &str) -> BTreeSet<Vec<String>> {
    let mut texts = vec![same_words(text)];
    let mut from = 0;
    for _ in 0..2 {
        let to = texts.len();
        for i in from..to {
            let next = rewrites(&texts[i]);
            texts.extend(next);
        }
        from = to;
    }
    texts.iter().map(|t| canonical(t)).collect()
}

/// The claim without a leading connective, and without an attribution that names only the cited document itself.
fn unattributed(claim: &str, around: &[String]) -> String {
    let claim = replace_all(
        re!(
            r"(?i)^(?:also|additionally|in addition|furthermore|moreover|specifically|in short|in summary),\s+"
        ),
        claim.trim(),
        "",
    );
    let claim = claim.as_str();
    let own = |words: &str| {
        tokens(words)
            .iter()
            .all(|t| SOURCE_WORDS.contains(&t.as_str()) || around.contains(t))
    };
    for pattern in [
        re!(r"(?i)^(?:according to|as stated in|as per|based on) ([^,;:]{1,60}), (.+)$"),
        re!(r"(?i)^(the [\w' -]{1,50}?) (?:states|says|notes|specifies|confirms) that (.+)$"),
    ] {
        if let Ok(Some(m)) = pattern.captures(claim) {
            if own(&m[1]) {
                return m[2].to_string();
            }
        }
    }
    let trailing = re!(r"(?i)^(.+?),? (?:according to|as stated in|as per) ([^,;:]{1,60}?)\.?$");
    if let Ok(Some(m)) = trailing.captures(claim) {
        if own(&m[2]) {
            return m[1].to_string();
        }
    }
    claim.to_string()
}

/// Shorter statements a sentence also makes: it without a closing remark on payment or coverage ("..., due on the first
/// of each month"), and each of its two predicates on its own. Applied to the source only, never to a claim. Nothing is
/// dropped from a sentence that denies, limits or conditions anything, or if what is dropped gives the period.
fn entailed(sentence: &str) -> Vec<String> {
    let sentence = sentence.trim().trim_end_matches('.');
    if is_match(
        re!(
            r"(?i)\b(?:no|not|never|none|nor|only|if|unless|except|but|or|subject|provided|without|when|until|where|while|up to|at least|at most|may|can|might|would|could)\b|n't\b"
        ),
        sentence,
    ) {
        return vec![];
    }
    let period = |text: &str| -> BTreeSet<String> {
        same_words(text)
            .to_lowercase()
            .split("per ")
            .skip(1)
            .filter_map(|p| p.split(|c: char| !c.is_alphabetic()).next())
            .map(str::to_string)
            .chain(
                ["monthly", "annual", "weekly", "daily"]
                    .iter()
                    .filter(|w| text.to_lowercase().contains(*w))
                    .map(|w| {
                        match *w {
                            "monthly" => "month",
                            "annual" => "year",
                            "weekly" => "week",
                            _ => "day",
                        }
                        .to_string()
                    }),
            )
            .collect()
    };
    let keeps = |head: &str, tail: &str| period(tail).is_subset(&period(head));
    let mut out = vec![];
    if let Ok(Some(m)) =
        re!(r"(?i)^(.+?), ((?:due|payable|paid|invoiced|including)\b.*)$").captures(sentence)
    {
        if keeps(&m[1], &m[2]) {
            out.push(m[1].to_string());
        }
    }
    if let Ok(Some(m)) = re!(
        r"(?i)^((.+?) (?:is|are) .+?) and ((?:is|are) (?:returned|refunded|payable|due|paid)\b.*)$"
    )
    .captures(sentence)
    {
        if keeps(&m[1], &m[3]) && simple(&m[2]) {
            out.push(m[1].to_string());
            out.push(format!("{} {}", &m[2], &m[3]));
        }
    }
    out
}

/// "The rent for 12 Quay Street is ..." of a passage headed "Lease: 12 Quay Street": the place is the passage's own, when
/// it has one heading and that heading names it.
fn unplaced(claim: &str, passage: &Support) -> String {
    let mut headings = passage.text.lines().filter(|l| l.starts_with('#'));
    let (Some(heading), None) = (headings.next(), headings.next()) else {
        return claim.to_string();
    };
    // a heading run together with its section's text names too much to go by
    if heading.len() > 80 {
        return claim.to_string();
    }
    let named = tokens(heading);
    let place = re!(
        r" (?:for|at|of) (?:the )?((?:\d+[a-z]?|[A-Z][\w']*)(?: [A-Z][\w']*)+)(?: (?:property|lease|contract|agreement))?"
    );
    match place.captures(claim) {
        Ok(Some(m)) if tokens(&m[1]).iter().all(|t| named.contains(t)) => {
            let whole = m.get(0).map_or("", |g| g.as_str());
            claim.replacen(whole, "", 1)
        }
        _ => claim.to_string(),
    }
}

/// `claim` is a whole sentence of the passage in other words, and the sentence after it does not take it back.
pub fn restated(claim: &str, passage: &Support, around: &[String]) -> bool {
    let people = |text: &str| {
        if tells_people_apart(&passage.text) {
            text.to_string()
        } else {
            same_people(text)
        }
    };
    // ", and it is due" says what ", due" says
    let claim = replace_all(
        re!(r"(?i),? and (?:it|which) is (?=(?:due|payable|paid)\b)"),
        &unattributed(claim, around),
        ", ",
    );
    let mut want = forms(&people(&claim));
    want.extend(forms(&people(&unplaced(&claim, passage))));
    if want.iter().all(|f| f.len() < 3) {
        return false;
    }
    let found = sentences(passage);
    found.iter().enumerate().any(|(i, sentence)| {
        !excepted(found.get(i + 1).map_or("", String::as_str))
            && std::iter::once(sentence.clone())
                .chain(entailed(sentence))
                .any(|s| forms(&people(&s)).iter().any(|f| want.contains(f)))
    })
}

/// The statements a compound claim joins. Each must then be established whole, so a split never drops a condition.
pub fn parts(claim: &str) -> Option<Vec<String>> {
    let mut out = vec![];
    let mut at = 0;
    for cut in re!(r"(?:;|,? and\b|, while\b|, whereas\b)\s+")
        .find_iter(claim)
        .filter_map(Result::ok)
    {
        out.push(claim[at..cut.start()].to_string());
        at = cut.end();
    }
    out.push(claim[at..].to_string());
    (out.len() > 1 && out.iter().all(|p| p.split_whitespace().count() >= 4)).then_some(out)
}
