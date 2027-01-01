//! A sentence the file prints about the unit of a table's figures ("All amounts are in GBP thousands."). Only sentences
//! made entirely of words this reader knows are read; anything with another word in it may limit or negate the statement,
//! so it is not read at all.

use std::collections::BTreeSet;

use docket_core::plan::{currency_word, measure_word};

#[derive(Debug, Default, Clone, PartialEq, Eq)]
pub(crate) struct Stated {
    pub currencies: BTreeSet<String>,
    pub scales: BTreeSet<String>,
    pub measures: BTreeSet<String>,
}

const FILLER: &str = "all the these this amounts amount figures figure values value money monetary financial data \
    numbers are is be in of as stated expressed given shown reported presented denominated unless otherwise noted \
    indicated currency units unit table below above following and";
const PREFIXED: [(&str, &str); 7] = [
    ("u.s. $", " usd "),
    ("u.s.$", " usd "),
    ("us$", " usd "),
    ("a$", " aud "),
    ("c$", " cad "),
    ("hk$", " hkd "),
    ("s$", " sgd "),
];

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

fn currency(word: &str) -> Option<&'static str> {
    Some(match word {
        "$" => "USD",
        "£" => "GBP",
        "€" => "EUR",
        "₹" | "rs" => "INR",
        "¥" => "JPY/CNY",
        "yen" => "JPY",
        "yuan" | "renminbi" | "rmb" => "CNY",
        "sterling" => "GBP",
        other => return currency_word(other),
    })
}

fn tokens(sentence: &str) -> Vec<String> {
    let mut text = sentence.to_lowercase();
    for (from, to) in PREFIXED {
        // "us$" only as written, never the end of another word
        if let Some(at) = text.find(from) {
            if !text[..at].ends_with(char::is_alphanumeric) {
                text = text.replace(from, to);
            }
        }
    }
    let mut out = vec![];
    let mut word = String::new();
    for c in text.chars() {
        if c.is_alphanumeric() {
            word.push(c);
            continue;
        }
        if !word.is_empty() {
            out.push(std::mem::take(&mut word));
        }
        if !c.is_whitespace() && !".,;:()[]'’\"*-–—".contains(c) {
            out.push(c.to_string());
        }
    }
    if !word.is_empty() {
        out.push(word);
    }
    out
}

/// Whether the line says anything about a currency, a scale or a bracketed unit at all.
pub(crate) fn mentions(line: &str) -> bool {
    let bracketed = line
        .split(['(', '['])
        .skip(1)
        .filter_map(|part| part.split_once([')', ']']))
        .any(|(inside, _)| {
            tokens(inside)
                .iter()
                .any(|w| w.len() > 1 && measure_word(w))
        });
    bracketed
        || tokens(line)
            .iter()
            .any(|w| scale(w).is_some() || currency(w).is_some() || w == "percent" || w == "%")
}

/// What the sentence states; `None` when it cannot be read one way.
pub(crate) fn read(sentence: &str) -> Option<Stated> {
    let mut stated = Stated::default();
    let mut previous = String::new();
    for word in tokens(sentence) {
        // "₹ in Cr", "USD mn": an abbreviation counts only straight after a currency.
        let beside_currency =
            currency(&previous).is_some() || previous == "in" && !stated.currencies.is_empty();
        previous.clone_from(&word);
        if let Some(found) = docket_core::plan::abbreviation(&word).filter(|_| beside_currency) {
            stated.scales.insert(found.into());
        } else if let Some(found) = scale(&word) {
            stated.scales.insert(found.into());
        } else if let Some(found) = currency(&word) {
            stated.currencies.insert(found.into());
        } else if FILLER.split_whitespace().any(|f| f == word) {
        } else if word.len() > 1 && measure_word(&word) {
            stated.measures.insert(word);
        } else {
            return None;
        }
    }
    (stated != Stated::default()).then_some(stated)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_an_abbreviated_scale_only_beside_a_currency() {
        for (line, scale) in [
            ("All amounts are in ₹ Cr", "crores"),
            ("Figures in USD mn", "millions"),
            ("Rs. in Lacs", "lakhs"),
        ] {
            let stated = read(line).unwrap_or_else(|| panic!("{line}"));
            assert!(stated.scales.contains(scale), "{line}");
        }
        assert!(read("All figures are in Cr").is_none());
    }

    #[test]
    fn reads_plain_statements_and_nothing_that_limits_or_negates_them() {
        for (line, currency, scale) in [
            ("All amounts are in USD thousands.", "USD", "thousands"),
            ("Amounts in INR lakhs", "INR", "lakhs"),
            ("(US$ million)", "USD", "millions"),
            ("(in thousands of dollars)", "USD", "thousands"),
        ] {
            let found = read(line).unwrap_or_else(|| panic!("{line}"));
            assert_eq!(found.currencies.iter().next().unwrap(), currency, "{line}");
            assert_eq!(found.scales.iter().next().unwrap(), scale, "{line}");
        }
        for line in [
            "Prices in GBP, volumes in thousands of litres.",
            "Figures are not in thousands.",
            "All amounts are in thousands except per share data.",
            "Amounts are in EUR for Rome only.",
        ] {
            assert!(mentions(line) && read(line).is_none(), "{line}");
        }
        assert!(!mentions("Departmental budget"));
    }
}
