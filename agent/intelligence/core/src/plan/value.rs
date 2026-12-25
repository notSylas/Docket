//! A printed cell as a number with the unit the file states for it: in the cell, the column heading or a unit column of
//! the same row. Nothing is inferred from the size of a number and nothing is converted.

use std::collections::BTreeSet;

use crate::audit::text::re;
use crate::contract::Unit;
use crate::decimal::Decimal;

use super::text::words;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Amount {
    /// Canonical decimal text.
    pub number: String,
    pub currency: Option<&'static str>,
    pub percent: bool,
}

pub const MISSING: [&str; 13] = [
    "", "-", "–", "—", "n/a", "na", "n.a.", "null", "none", "nil", "tbd", "tba", "?",
];

const CODES: [&str; 20] = [
    "USD", "GBP", "EUR", "INR", "JPY", "CNY", "CHF", "AUD", "CAD", "NZD", "SGD", "HKD", "SEK",
    "NOK", "DKK", "ZAR", "AED", "BRL", "MXN", "KRW",
];
const SYMBOLS: [(char, &str); 5] = [
    ('$', "USD"),
    ('£', "GBP"),
    ('€', "EUR"),
    ('₹', "INR"),
    ('¥', "JPY/CNY"),
];
const MEASURES: &str = "kg g mg t tonne tonnes lb lbs oz km m cm mm mi miles l ml kl litre litres liter liters gal h hr \
    hrs hour hours min mins minutes sec secs seconds day days week weeks month months year years kw mw gw kwh mwh gwh \
    megawatthours megawatthour kilowatthours kilowatthour gigawatthours gigawatthour terawatthours terawatthour kva v a \
    °c °f c f mph kmh sqm m2 m3 ft in pcs fte";
const PAREN_ONLY: &str = "g t m l h v a c f in min";

pub fn is_missing(cell: &str) -> bool {
    MISSING.contains(&cell.trim().to_lowercase().as_str())
}

/// Digits with well-formed thousands separators and an optional fraction; a leading zero marks a code, not a quantity.
fn digits(text: &str) -> Option<String> {
    let (whole, fraction) = match text.split_once('.') {
        Some((w, f)) => (w, Some(f)),
        None => (text, None),
    };
    let numeric = |s: &str| !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit());
    if fraction.is_some_and(|f| !numeric(f)) {
        return None;
    }
    let groups: Vec<&str> = whole.split(',').collect();
    // Indian grouping ("12,34,567"): one or two digits, pairs, then three.
    let indian = groups.len() > 2
        && (1..=2).contains(&groups[0].len())
        && numeric(groups[0])
        && groups[1..groups.len() - 1]
            .iter()
            .all(|g| g.len() == 2 && numeric(g))
        && groups.last().is_some_and(|g| g.len() == 3 && numeric(g));
    let well_formed = indian
        || if groups.len() == 1 {
            numeric(whole) || (whole.is_empty() && fraction.is_some())
        } else {
            (1..=3).contains(&groups[0].len())
                && numeric(groups[0])
                && groups[1..].iter().all(|g| g.len() == 3 && numeric(g))
        };
    let joined = groups.concat();
    if !well_formed || (joined.len() > 1 && joined.starts_with('0')) {
        return None;
    }
    Some(match fraction {
        Some(f) if joined.is_empty() => format!("0.{f}"),
        Some(f) => format!("{joined}.{f}"),
        None => joined,
    })
}

/// A written value that can only mean one number; `None` otherwise.
pub fn amount(text: &str) -> Option<Amount> {
    let mut text = text.trim();
    let mut currency = None;
    for code in CODES {
        let rest = text.strip_prefix(code).or_else(|| text.strip_suffix(code));
        if let Some(rest) = rest {
            currency = Some(code);
            text = rest.trim();
            break;
        }
    }
    let mut percent = false;
    let mut negative = false;
    if let Some(inner) = text.strip_prefix('(') {
        text = inner.strip_suffix(')')?.trim();
        negative = true;
    }
    if let Some(rest) = text.strip_suffix('%') {
        text = rest.trim_end();
        percent = true;
    }
    let mut signed = false;
    let mut sign = |text: &mut &str| {
        for (mark, minus) in [('-', true), ('−', true), ('+', false)] {
            if let Some(rest) = text.strip_prefix(mark) {
                if signed || negative {
                    return false;
                }
                signed = true;
                negative = minus;
                *text = rest.trim_start();
            }
        }
        true
    };
    if !sign(&mut text) {
        return None;
    }
    if let Some((symbol, code)) = SYMBOLS.iter().find(|(s, _)| text.starts_with(*s)) {
        if currency.is_some_and(|c| c != *code) {
            return None;
        }
        currency = Some(*code);
        text = text[symbol.len_utf8()..].trim_start();
        if !sign(&mut text) {
            return None;
        }
    }
    let number = digits(text)?;
    let signed_number = if negative {
        format!("-{number}")
    } else {
        number
    };
    Some(Amount {
        number: Decimal::parse(&signed_number).ok()?.to_string(),
        currency,
        percent,
    })
}

/// What a column heading states about the unit of the values below it.
#[derive(Debug, Clone, Default)]
pub struct HeadingUnit {
    pub currencies: BTreeSet<String>,
    pub scales: BTreeSet<String>,
    pub measures: BTreeSet<String>,
    pub percent: bool,
}

fn scale(word: &str) -> Option<&'static str> {
    Some(match word {
        "thousand" | "thousands" | "000" | "000s" => "thousands",
        "million" | "millions" => "millions",
        "billion" | "billions" => "billions",
        "trillion" | "trillions" => "trillions",
        "lakh" | "lakhs" => "lakhs",
        "crore" | "crores" => "crores",
        _ => return None,
    })
}

/// A scale abbreviated next to a currency ("$bn", "USD mn", "₹ in Cr"): the scale, and the abbreviation as printed.
/// Only next to a currency: alone, "m" is metres and "Cr" may mean credit. "M" is kept as printed, because finance
/// files use it for both thousand and million.
pub fn abbreviated_scales(text: &str) -> Vec<(String, String)> {
    let pattern = re!(
        r"(?i)(?:(?<![A-Za-z])(?:USD|GBP|EUR|INR|JPY|CNY|CHF|AUD|CAD|NZD|SGD|HKD|SEK|NOK|DKK|ZAR|AED|BRL|MXN|KRW|Rs\.?)(?![A-Za-z])|[$£€₹¥])\s*(?:in\s+)?(bn|mn|mm|m|k|crs?|lacs?|000s?|'000s?)(?![A-Za-z0-9])(?!\s*[&/-])"
    );
    pattern
        .captures_iter(text)
        .filter_map(std::result::Result::ok)
        .filter_map(|c| c.get(1))
        .map(|found| {
            let printed = found.as_str();
            let lower = printed.to_lowercase();
            (abbreviation(&lower).unwrap_or(printed).to_string(), lower)
        })
        .collect()
}

/// The scale an abbreviation stands for; `None` for "m", which is ambiguous.
pub fn abbreviation(word: &str) -> Option<&'static str> {
    Some(match word {
        "bn" => "billions",
        "mn" | "mm" => "millions",
        "k" | "000" | "000s" | "'000" | "'000s" => "thousands",
        "cr" | "crs" => "crores",
        "lac" | "lacs" => "lakhs",
        _ => return None,
    })
}

pub fn currency_word(word: &str) -> Option<&'static str> {
    CODES
        .iter()
        .find(|c| c.eq_ignore_ascii_case(word))
        .copied()
        .or(match word {
            "dollar" | "dollars" => Some("USD"),
            "euro" | "euros" => Some("EUR"),
            "pound" | "pounds" => Some("GBP"),
            "rupee" | "rupees" => Some("INR"),
            _ => None,
        })
}

/// A word that names a physical unit or a period of measurement.
pub fn measure_word(word: &str) -> bool {
    MEASURES.split_whitespace().any(|m| m == word)
}

/// The unit words of a heading, and the heading without them (the name of the measure).
pub fn heading(name: &str) -> (HeadingUnit, Vec<String>) {
    let mut unit = HeadingUnit {
        percent: name.contains('%') || name.to_lowercase().contains("percent"),
        ..HeadingUnit::default()
    };
    for (symbol, code) in SYMBOLS {
        if name.contains(symbol) {
            unit.currencies.insert(code.into());
        }
    }
    let mut outside = String::new();
    let mut inside = Vec::new();
    let mut open: Option<String> = None;
    for c in name.chars() {
        match (c, open.as_mut()) {
            ('(' | '[', None) => open = Some(String::new()),
            (')' | ']', Some(_)) => inside.extend(open.take()),
            (_, Some(part)) => part.push(c),
            (_, None) => outside.push(c),
        }
    }
    let mut named: Vec<String> = Vec::new();
    for part in &inside {
        let tokens: Vec<String> = part
            .to_lowercase()
            .split(|c: char| !(c.is_alphanumeric() || c == '°'))
            .filter(|w| !w.is_empty())
            .map(str::to_string)
            .collect();
        for token in &tokens {
            if let Some(found) = scale(token) {
                unit.scales.insert(found.into());
            } else if let Some(found) = currency_word(token) {
                unit.currencies.insert(found.into());
            } else if MEASURES.split_whitespace().any(|m| m == token)
                && (tokens.len() == 1 || !PAREN_ONLY.split_whitespace().any(|m| m == token))
            {
                unit.measures.insert(token.clone());
            }
        }
        // "(FY2024)" or "(net)" is not a unit: its words stay part of the name
        if unit.scales.is_empty() && unit.currencies.is_empty() && unit.measures.is_empty() {
            named.extend(words(part));
        }
    }
    for word in words(&outside) {
        if let Some(found) = scale(&word) {
            unit.scales.insert(found.into());
        } else if let Some(found) = CODES.iter().find(|c| c.eq_ignore_ascii_case(&word)) {
            unit.currencies.insert((*found).into());
        } else if word != "percent" {
            if MEASURES.split_whitespace().any(|m| m == word)
                && !PAREN_ONLY.split_whitespace().any(|m| m == word)
                && !["year", "month", "week", "day"].contains(&word.trim_end_matches('s'))
            {
                unit.measures.insert(word.clone());
            }
            named.push(word);
        }
    }
    for (scale, printed) in abbreviated_scales(name) {
        unit.measures.remove(&printed); // the "m" of "($m)" is not metres
        unit.scales.insert(scale);
    }
    (unit, named)
}

/// The one unit of a cell, or why it has none that can be trusted.
pub fn unit_of(
    heading: &HeadingUnit,
    cell: &Amount,
    qualifiers: &[(&str, &str)],
) -> Result<Unit, String> {
    let mut currencies = heading.currencies.clone();
    let mut measures = heading.measures.clone();
    currencies.extend(cell.currency.map(str::to_string));
    for (column, word) in qualifiers {
        let word = word.trim();
        if is_missing(word) {
            return Err(format!("the row does not state its {column}"));
        }
        match currency_word(&word.to_lowercase()) {
            Some(code) => currencies.insert(code.into()),
            None => measures.insert(word.to_lowercase()),
        };
    }
    let one = |set: &BTreeSet<String>, what: &str| {
        if set.len() > 1 {
            Err(format!("a value is given more than one {what}"))
        } else {
            Ok(set.iter().next().cloned())
        }
    };
    Ok(Unit {
        currency: one(&currencies, "currency")?,
        scale: one(&heading.scales, "scale")?,
        measure: one(&measures, "unit")?,
        percent: heading.percent || cell.percent,
    })
}
