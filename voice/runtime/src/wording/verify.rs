//! Read the spoken rendering back and compare it with the source. Any mismatch means it is not said.
use super::number::{words_to_number, Dec};
use super::spoken::TECH;
use super::text::{all, found, re, rep, Regex};

#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Kind {
    Number,
    Percent,
    Unit,
    Currency,
    /// Read day first, though the other order is also possible.
    AmbiguousDate,
    Other,
}

#[derive(Clone, Debug)]
pub struct Item {
    pub kind: Kind,
    pub source: String,
    pub spoken: String,
    /// Canonical and machine comparable: "kind:value".
    pub value: String,
}

fn quoted(s: &str) -> String {
    format!("'{s}'")
}

fn negations(text: &str) -> anyhow::Result<usize> {
    Ok(all(re!(r"(?i)\b(?:not|no|never|none|nothing|neither|nor|without|cannot|\w+n't)\b"), text)?.len())
}

const UNIT_WORDS: [&str; 17] = ["kilometre", "kilogram", "milligram", "millisecond", "gigabyte", "megabyte", "kilobyte",
    "terabyte", "gigahertz", "megahertz", "kilowatt", "degree Celsius", "metre", "gram", "second", "litre", "degrees Celsius"];

fn read_back(item: &Item) -> anyhow::Result<Option<String>> {
    let mut core = item.spoken.clone();
    for word in [" percent", " rupees", " dollars", " euros"] {
        if core.contains(" paise") || core.contains(" cents") {
            core = core.replace(&format!("{word} and "), " and ");
        }
        core = core.replace(word, "");
    }
    for unit in UNIT_WORDS {
        let plural = if unit == "degrees Celsius" { "" } else { "s?" };
        core = rep(&Regex::new(&format!(r"\s+{unit}{plural}\b"))?, &core, "")?;
    }
    let mut value = item.value.split_once(':').map_or(item.value.as_str(), |v| v.1).to_string();
    if item.kind == Kind::Currency {
        if let Some(rest) = core.strip_prefix("minus ") {
            core = rest.to_string();
            value = match value.strip_prefix('-') { Some(v) => v.to_string(), None => format!("-{value}") };
        }
    }
    let got = if item.kind == Kind::Currency && (core.contains(" paise") || core.contains(" cents")) {
        let (whole, tail) = core.split_once(" and ").ok_or_else(|| anyhow::anyhow!("money without a whole part"))?;
        let minor = words_to_number(&rep(re!(r"\s+(paise|cents).*"), tail, "")?);
        match (words_to_number(whole).and_then(Dec::integral), minor.and_then(Dec::integral)) {
            (Some(w), Some(m)) => w.checked_mul(100).and_then(|w| w.checked_add(m)).map(|mantissa| Dec { mantissa, scale: 2 }),
            _ => None,
        }
    } else {
        words_to_number(&core)
    };
    Ok(match got {
        None => Some(format!("unparseable spoken number for {}: {}", quoted(&item.source), quoted(&item.spoken))),
        Some(got) if !got.same_value(Dec::parse(&value)?) => Some(format!(
            "round-trip mismatch for {}: spoken={} -> {}, expected {value}", quoted(&item.source), quoted(&item.spoken), got.show())),
        Some(_) => None,
    })
}

/// Problems with `spoken` as a rendering of `source`; empty means faithful for every figure, date and negation.
pub fn verify(source: &str, spoken: &str, ledger: &[Item]) -> anyhow::Result<Vec<String>> {
    let mut issues = vec![];
    // every digit-bearing token is accounted for, or is an identifier the vocabulary table speaks
    let mut covered = ledger.iter().map(|i| i.source.as_str()).collect::<Vec<_>>().join(" ");
    for (key, _) in TECH {
        if key.chars().any(|c| c.is_ascii_digit()) && found(&Regex::new(&format!(r"(?<![\w]){}(?![\w])", fancy_regex::escape(key)))?, source)? {
            covered = format!("{covered} {key}");
        }
    }
    for token in all(re!(r"\d[\d,\.]*"), source)? {
        if !covered.contains(token.trim_matches([',', '.'])) {
            issues.push(format!("uncovered numeric token: {}", quoted(token)));
        }
    }
    // a superscript, fraction or circled numeral against a digit changes its value ("2²"): not something to read out
    let other_numeral = |c: char| c.is_numeric() && !c.is_ascii_digit();
    let pairs = source.chars().zip(source.chars().skip(1));
    for (a, b) in pairs.filter(|&(a, b)| (a.is_ascii_digit() && other_numeral(b)) || (other_numeral(a) && b.is_ascii_digit())) {
        issues.push(format!("uncovered numeric token: {}", quoted(&format!("{a}{b}"))));
    }
    // engines misread digits differently
    if found(re!(r"\d"), spoken)? {
        issues.push("digits remain in spoken text".into());
    }
    for item in ledger {
        if matches!(item.kind, Kind::Number | Kind::Percent | Kind::Unit | Kind::Currency) {
            issues.extend(read_back(item)?);
        }
        if item.kind == Kind::AmbiguousDate {
            issues.push(format!("ambiguous date read day-first: {}", quoted(&item.source)));
        }
    }
    let (before, after) = (negations(source)?, negations(spoken)?);
    if before != after {
        issues.push(format!("negation count changed: {before} -> {after}"));
    }
    // "(1,200)" is accounting notation for a negative amount, but also a plain aside
    for amount in all(re!(r"\((?:₹|Rs\.?\s?|\$)?\s?\d{1,3}(?:,\d{2,3})+(?:\.\d+)?\)"), source)? {
        issues.push(format!("parenthesised amount may be negative: {}", quoted(amount)));
    }
    Ok(issues)
}
