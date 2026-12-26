//! "Which notice period is longer?" and "what do these add up to?" have answers that stand in no file, so no source
//! sentence can prove them. When the draft draws such a conclusion, its wording is discarded and the answer is made
//! here: the source sentences holding the figures, word for word, then the conclusion, published only when the figures,
//! their unit, the direction, the sum and which side won are all recomputed from those sentences.

use super::text::re;
use std::collections::BTreeSet;

/// A sentence of a cited passage.
#[derive(Clone, Debug)]
pub struct Fact {
    pub text: String,
    /// Its passage's heading and file name, which say what it is about.
    pub about: String,
    pub chunk_id: String,
    pub label: String,
}

/// The answer made from a conclusion that holds.
#[derive(Debug)]
pub struct Drawn {
    pub answer: String,
    pub cited: Vec<String>,
}

const PLACES: u32 = 10_000; // figures are held as fixed-point integers, four decimal places

/// A figure with its unit. `low`..`high` is what it can stand for: a month is 28 to 31 days.
#[derive(Clone, Debug, PartialEq)]
struct Quantity {
    low: i64,
    high: i64,
    class: String,
}

const NUMBER: &str =
    r"one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|[\d][\d,]*(?:\.\d{1,4})?";
const UNIT: &str =
    r"days?|weeks?|months?|years?|hours?|minutes?|pounds?|dollars?|euros?|gbp|usd|eur|inr|rupees?";

fn number(said: &str) -> Option<i64> {
    let words = [
        "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven",
        "twelve",
    ];
    if let Some(at) = words.iter().position(|w| said.eq_ignore_ascii_case(w)) {
        return Some((at as i64 + 1) * i64::from(PLACES));
    }
    let digits = said.replace(',', "");
    let (whole, part) = digits.split_once('.').unwrap_or((&digits, ""));
    let part: i64 = format!("{part:0<4}").get(..4)?.parse().ok()?;
    whole
        .parse::<i64>()
        .ok()?
        .checked_mul(i64::from(PLACES))?
        .checked_add(part)
}

fn quantities(text: &str) -> Vec<Quantity> {
    let found = fancy_regex::Regex::new(&format!(
        r"(?i)(?<![\w.,])([£$€])?({NUMBER})(?:[ -](?:calendar )?({UNIT}))?(?![\w])"
    ))
    .expect("a fixed pattern");
    found
        .captures_iter(text)
        .filter_map(Result::ok)
        .filter_map(|c| {
            let value = number(c.get(2)?.as_str())?;
            let unit = c.get(3).map(|u| u.as_str().to_lowercase());
            let unit = unit.as_deref().map(|u| u.trim_end_matches('s'));
            let (low, high, class) = match (c.get(1).map(|s| s.as_str()), unit) {
                (Some("£"), None) | (None, Some("pound" | "gbp")) => (1, 1, "gbp"),
                (Some("$"), None) | (None, Some("dollar" | "usd")) => (1, 1, "usd"),
                (Some("€"), None) | (None, Some("euro" | "eur")) => (1, 1, "eur"),
                (None, Some("rupee" | "inr")) => (1, 1, "inr"),
                (None, Some("minute")) => (1, 1, "time"),
                (None, Some("hour")) => (60, 60, "time"),
                (None, Some("day")) => (1440, 1440, "time"),
                (None, Some("week")) => (10_080, 10_080, "time"),
                (None, Some("month")) => (40_320, 44_640, "time"),
                (None, Some("year")) => (525_600, 527_040, "time"),
                _ => return None,
            };
            Some(Quantity {
                low: value.checked_mul(low)?,
                high: value.checked_mul(high)?,
                class: class.to_string(),
            })
        })
        .collect()
}

/// The words that say what a statement is about.
fn subject_words(text: &str) -> BTreeSet<String> {
    const EMPTY: &str = " the a an and or of to in on at is are be it its this that with for from by has have will may \
either both one two which what who how does do longer shorter higher lower more less than cheaper so total period time \
length amount much many their there per ";
    text.to_lowercase()
        .split(|c: char| !c.is_alphabetic())
        .filter(|w| w.len() > 2 && !EMPTY.contains(&format!(" {w} ")))
        .map(|w| w.strip_suffix('s').unwrap_or(w).to_string())
        .collect()
}

/// Whether the word says the first figure is the larger one.
fn larger(word: &str) -> bool {
    matches!(
        word.to_lowercase().as_str(),
        "longer" | "higher" | "more" | "greater" | "larger" | "later" | "bigger"
    )
}

fn cadence(text: &str) -> BTreeSet<&'static str> {
    let text = text.to_lowercase();
    [
        ("day", ["daily", "per day", "a day"]),
        ("week", ["weekly", "per week", "a week"]),
        ("month", ["monthly", "per month", "a month"]),
        ("year", ["annual", "per year", "a year"]),
    ]
    .into_iter()
    .filter(|(_, ways)| ways.iter().any(|w| text.contains(w)))
    .map(|(name, _)| name)
    .collect()
}

/// The one sentence that gives `wanted` as its only figure of that kind. A sentence that denies or dates its figure
/// gives none.
fn holder<'a>(facts: &'a [Fact], wanted: &Quantity) -> Option<&'a Fact> {
    let mut found = facts.iter().filter(|f| {
        let same: Vec<Quantity> = quantities(&f.text)
            .into_iter()
            .filter(|q| q.class == wanted.class)
            .collect();
        same.len() == 1
            && same[0] == *wanted
            && !re!(r"(?i)\b(?:not|no|never|previously|formerly|was|were|used to)\b|n't\b")
                .is_match(&f.text)
                .unwrap_or(true)
    });
    let one = found.next()?;
    found.next().is_none().then_some(one)
}

fn made(used: &[&Fact], conclusion: &str) -> Drawn {
    let mut lines: Vec<String> = vec![];
    let mut cited: Vec<String> = vec![];
    for fact in used {
        let line = format!("{} {}", fact.text.trim(), fact.label);
        if !lines.contains(&line) {
            lines.push(line);
        }
        if !cited.contains(&fact.chunk_id) {
            cited.push(fact.chunk_id.clone());
        }
    }
    let mut labels: Vec<&str> = vec![];
    for fact in used {
        if !labels.contains(&fact.label.as_str()) {
            labels.push(&fact.label);
        }
    }
    Drawn {
        answer: format!("{}\n\n{conclusion} {}", lines.join("\n"), labels.join(" ")),
        cited,
    }
}

/// What a sentence and its heading are about.
fn about(fact: &Fact) -> BTreeSet<String> {
    subject_words(&format!("{} {}", fact.text, fact.about))
}

fn comparison(question: &str, claim: &str, facts: &[Fact]) -> Option<Drawn> {
    const WORD: &str =
        "longer|shorter|higher|lower|more|less|greater|larger|smaller|bigger|later|earlier|cheaper";
    let form = fancy_regex::Regex::new(&format!(
        r"(?i)^(?:(?:since|as|because)\s+)?(?P<left>(?:[£$€])?(?:{NUMBER})(?: (?:{UNIT}))?) is (?P<word>{WORD}) than (?P<right>(?:[£$€])?(?:{NUMBER})(?: (?:{UNIT}))?)(?:,(?: so| therefore)? (?P<side>[^,.;]+?) (?:has|is) (?:the )?(?P<won>{WORD})(?: (?P<measure>[^,.;]+))?)?\.?$"
    ))
    .expect("a fixed pattern");
    let found = form.captures(claim).ok().flatten()?;
    let one = |name: &str| {
        let all = quantities(found.name(name)?.as_str());
        (all.len() == 1).then(|| all[0].clone())
    };
    let (left, right) = (one("left")?, one("right")?);
    if left.class != right.class {
        return None;
    }
    let word = &found["word"];
    let (big, small) = if larger(word) {
        (&left, &right)
    } else {
        (&right, &left)
    };
    if big.low <= small.high {
        return None;
    }
    let (first, second) = (holder(facts, &left)?, holder(facts, &right)?);
    let asked = subject_words(question);
    let (a, b) = (about(first), about(second));
    // "the longer notice period", "is the notice for the lease longer": what is measured, not merely what is mentioned
    let measured = [
        re!(r"(?i)\b(?:longer|shorter|higher|lower|larger|smaller|bigger|greater|cheaper)\s+(?!than\b)([a-z]+)"),
        re!(r"(?i)^(?:is|are|does|do)\s+the\s+([a-z]+)"),
    ]
    .iter()
    .find_map(|r| Some(r.captures(question).ok().flatten()?[1].to_string()))
    .map(|w| subject_words(&w))?;
    // the two figures must measure the thing asked about, for the same period
    if first.text == second.text
        || measured.is_empty()
        || !measured.iter().all(|w| a.contains(w) && b.contains(w))
        || cadence(&first.text) != cadence(&second.text)
    {
        return None;
    }
    if let Some(side) = found.name("side") {
        // the side named must be the one whose figure fits the word used of it
        let (winner, loser) = if larger(&found["won"]) == larger(word) {
            (&a, &b)
        } else {
            (&b, &a)
        };
        let side = subject_words(side.as_str());
        if side.is_empty() || !side.is_subset(winner) || side.is_subset(loser) {
            return None;
        }
        if let Some(measure) = found.name("measure") {
            if !subject_words(measure.as_str()).is_subset(&asked) {
                return None;
            }
        }
    }
    let conclusion = format!("{}.", claim.trim_end_matches(['.', ' ']));
    Some(made(&[first, second], &conclusion))
}

/// `before` is what the draft said ahead of this sentence, where the parts may have been named.
fn total(question: &str, claim: &str, before: &str, facts: &[Fact]) -> Option<Drawn> {
    let asks = re!(r"(?i)\b(?:total|sum|combined|altogether|in all|add(?:ed)? (?:up|together))\b");
    // "three months of rent" is not the printed figure
    let multiplied = re!(
        r"(?i)\b(?:two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|[2-9]|\d\d+)\s+(?:days?|weeks?|months?|years?)\s*(?:of\b|'|\u2019)"
    );
    if !asks.is_match(question).unwrap_or(false) || multiplied.is_match(question).unwrap_or(true) {
        return None;
    }
    let form = re!(
        r"(?i)^(?:(?P<parts>.+?),? (?:so|making|for) )?(?:so |therefore )?(?:adding [^,;.]+? (?:gives|makes) )?(?:the |a |that )?(?:combined |overall )?total(?: of [^,;]+?)?(?: is| comes to| would be| of)?:? (?P<sum>(?:[£$€])?\d[\d,]*(?:\.\d{1,4})?(?: (?:pounds?|dollars?|euros?|gbp|usd|eur|inr|rupees?))?)\s*\.?$"
    );
    let found = form.captures(claim).ok().flatten()?;
    let printed = found.name("sum")?.as_str().trim();
    let sum = quantities(printed);
    let [sum] = sum.as_slice() else { return None };
    if sum.class == "time" {
        return None;
    }
    let said = found.name("parts").map_or(before, |p| p.as_str());
    let asked = subject_words(question);
    let (mut added, mut used, mut named) = (0i64, vec![], vec![]);
    for part in re!(r"(?i),? and |(?<=[a-z])\s*\.\s+")
        .split(said)
        .filter_map(Result::ok)
    {
        let amounts: Vec<Quantity> = quantities(part)
            .into_iter()
            .filter(|q| q.class == sum.class)
            .collect();
        if amounts.is_empty() {
            continue;
        }
        let [amount] = amounts.as_slice() else {
            return None;
        };
        let fact = holder(facts, amount)?;
        // the draft's name for the figure must be the source's, something the question named, and not one already added
        let name: BTreeSet<String> = subject_words(part).intersection(&asked).cloned().collect();
        if name.is_empty() || !name.is_subset(&about(fact)) || named.contains(&name) {
            return None;
        }
        named.push(name);
        added = added.checked_add(amount.low)?;
        used.push(fact);
    }
    (used.len() >= 2 && added == sum.low)
        .then(|| made(&used, &format!("Together that is {printed}.")))
}

/// The answer behind the first conclusion among `claims` (the draft's sentences, without citation tags) that `facts`
/// bear out.
pub fn drawn(question: &str, claims: &[String], facts: &[Fact]) -> Option<Drawn> {
    // a second question would be left unanswered
    if question.matches('?').count() > 1 {
        return None;
    }
    claims.iter().enumerate().find_map(|(n, claim)| {
        let claim = claim.trim().replace(" .", ".");
        let claim = re!(r"(?i)^(?:so|therefore|thus|overall|hence),? ").replace(&claim, "");
        // "Three months is about 90 days, which is longer than 60 days": the aside is dropped, not believed
        let claim = re!(r"(?i) is (?:approximately|about|roughly|around) [\d,]+ days, which is ")
            .replace(&claim, " is ");
        comparison(question, &claim, facts)
            .or_else(|| total(question, &claim, &claims[..n].join(" "), facts))
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    const LEASE: &str =
        "Either side may end the lease with three months' written notice after the first year.";
    const COLD: &str = "Either party may end this contract with 60 days of written notice.";
    const DEPOSIT: &str =
        "The deposit is 2,900 pounds and is returned within 30 days of the lease ending.";
    const RENT: &str = "The monthly rent is 1,450 pounds, due on the first of each month.";
    const NOTICE: &str =
        "Which has the longer notice period, the lease or the cold store contract?";
    const BOTH: &str = "What is the total of the deposit and one month of rent on Quay Street?";

    fn facts(texts: &[&str]) -> Vec<Fact> {
        texts
            .iter()
            .enumerate()
            .map(|(n, text)| Fact {
                text: text.to_string(),
                about: if *text == COLD {
                    "# Cold store service contract".into()
                } else {
                    String::new()
                },
                chunk_id: format!("c{n}"),
                label: format!("[policy.txt #c{n}]"),
            })
            .collect()
    }

    fn holds(question: &str, claim: &str, texts: &[&str]) -> bool {
        drawn(question, &[claim.to_string()], &facts(texts)).is_some()
    }

    #[test]
    fn a_comparison_is_borne_out_only_in_the_right_direction_about_the_right_side() {
        for claim in [
            "Three months is longer than 60 days, so the lease has the longer notice period.",
            "Therefore, 60 days is shorter than three months.",
            "Since three months is longer than 60 days, the cold store contract has the shorter notice period.",
        ] {
            assert!(holds(NOTICE, claim, &[LEASE, COLD]), "{claim}");
        }
        for claim in [
            "Three months is shorter than 60 days.",
            "Three months is longer than 60 days, so the cold store contract has the longer notice period.",
            "Three months is longer than 90 days.",
            "Three months is longer than 60 days, so the lease has the longer notice period and is better.",
        ] {
            assert!(!holds(NOTICE, claim, &[LEASE, COLD]), "{claim}");
        }
        // a month may be 28 days, so nothing is said about one month against 30 days
        let month = "Either side may end the lease with one month of notice.";
        let days = "The contract needs 30 days of notice.";
        assert!(!holds(
            NOTICE,
            "One month is longer than 30 days.",
            &[month, days]
        ));
        // the other figure is about something else than what was asked
        let other = "The deposit is returned within 60 days of the lease ending.";
        assert!(!holds(
            NOTICE,
            "Three months is longer than 60 days.",
            &[LEASE, other]
        ));
    }

    #[test]
    fn the_real_models_other_wordings_are_checked_the_same_way() {
        let asked = "Is the notice for the lease longer than for the cold store contract?";
        let aside = "Three months is approximately 90 days, which is longer than 60 days.";
        assert!(holds(asked, aside, &[LEASE, COLD]));
        let wrong = "Three months is approximately 30 days, which is shorter than 60 days.";
        assert!(!holds(asked, wrong, &[LEASE, COLD]));

        let fee = "The annual fee is 3,200 pounds, payable in two halves in January and July.";
        let sources = facts_under("# Cold store service contract", &[fee, DEPOSIT]);
        let drawn = drawn(
            "What do the annual cold store fee and the deposit add up to?",
            &[
                "The annual cold store fee is 3,200 pounds and the deposit is 2,900 pounds ."
                    .to_string(),
                "Adding these two values gives a total of 6,100 pounds.".to_string(),
            ],
            &sources,
        )
        .expect("the sum of two printed figures");
        assert!(
            drawn.answer.contains("Together that is 6,100 pounds."),
            "{}",
            drawn.answer
        );
    }

    fn facts_under(heading: &str, texts: &[&str]) -> Vec<Fact> {
        let mut all = facts(texts);
        all[0].about = heading.into();
        all
    }

    #[test]
    fn a_total_is_borne_out_only_when_it_adds_the_parts_asked_for() {
        let parts = "The deposit is 2,900 pounds and the monthly rent is 1,450 pounds";
        let source = [DEPOSIT, RENT];
        let out = drawn(
            BOTH,
            &[format!("{parts}, so the total is 4,350 pounds .")],
            &facts(&source),
        )
        .expect("the sum of two printed figures");
        assert_eq!(
            out.answer,
            format!("{DEPOSIT} [policy.txt #c0]\n{RENT} [policy.txt #c1]\n\nTogether that is 4,350 pounds. [policy.txt #c0] [policy.txt #c1]")
        );
        assert!(!holds(
            BOTH,
            &format!("{parts}, so the total is 4,450 pounds."),
            &source
        ));
        assert!(!holds(
            BOTH,
            &format!("{parts}, so the total is 4,350 dollars."),
            &source
        ));
        // the figures swapped between their names
        let swapped = "The deposit is 1,450 pounds and the monthly rent is 2,900 pounds, so the total is 4,350 pounds.";
        assert!(!holds(BOTH, swapped, &source));
        let thrice = "What is the total of the deposit and three months of rent?";
        assert!(!holds(
            thrice,
            &format!("{parts}, so the total is 4,350 pounds."),
            &source
        ));
        assert!(!holds(
            "What is the deposit?",
            &format!("{parts}, so the total is 4,350 pounds."),
            &source
        ));
    }
}
