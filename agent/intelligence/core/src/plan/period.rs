//! Months, quarters, half years and years, as a cell or a question prints them. Nothing relative and no fiscal calendar.

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Part {
    Month(u8),
    Quarter(u8),
    Half(u8),
    Year,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Period {
    pub year: Option<u16>,
    pub part: Part,
}

impl Period {
    /// The same spelling the Python operand facts use; `None` without a year.
    pub fn key(&self) -> Option<String> {
        let year = self.year?;
        Some(match self.part {
            Part::Month(m) => format!("{year}-{m:02}"),
            Part::Quarter(q) => format!("{year}-Q{q}"),
            Part::Half(h) => format!("{year}-H{h}"),
            Part::Year => format!("{year}"),
        })
    }

    /// Where it falls in time, among periods of one kind.
    pub fn order(&self) -> Option<(u16, u8)> {
        let ordinal = match self.part {
            Part::Month(n) | Part::Quarter(n) | Part::Half(n) => n,
            Part::Year => 0,
        };
        Some((self.year?, ordinal))
    }

    pub fn same_kind(&self, other: &Period) -> bool {
        std::mem::discriminant(&self.part) == std::mem::discriminant(&other.part)
    }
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

pub fn month_number(word: &str) -> Option<u8> {
    if word == "sept" {
        return Some(9);
    }
    MONTHS
        .iter()
        .position(|m| word == *m || (word.len() == 3 && m.starts_with(word)))
        .map(|i| i as u8 + 1)
}

pub fn year(word: &str) -> Option<u16> {
    let ok = word.len() == 4 && (word.starts_with("19") || word.starts_with("20"));
    ok.then(|| word.parse().ok()).flatten()
}

fn numbered(word: &str) -> Option<Part> {
    match word.as_bytes() {
        [b'q', n @ b'1'..=b'4'] => Some(Part::Quarter(n - b'0')),
        [b'h', n @ b'1'..=b'2'] => Some(Part::Half(n - b'0')),
        _ => None,
    }
}

/// "first half", "second quarter", with or without "of 2025", and the words taken. A financial or fiscal one is left
/// unread: no fiscal calendar is known here.
fn spelled(words: &[String], at: usize) -> Option<(Period, usize)> {
    let ordinal = match words.get(at)?.as_str() {
        "first" | "1st" => 1,
        "second" | "2nd" => 2,
        "third" | "3rd" => 3,
        "fourth" | "4th" => 4,
        _ => return None,
    };
    let part = match words.get(at + 1)?.as_str() {
        "half" if ordinal <= 2 => Part::Half(ordinal),
        "quarter" => Part::Quarter(ordinal),
        _ => return None,
    };
    let around = words[at.saturating_sub(1)..].iter().take(7);
    if around
        .into_iter()
        .any(|w| w == "financial" || w == "fiscal")
    {
        return None;
    }
    let dated = |skip: usize| words.get(at + 2 + skip).and_then(|w| year(w));
    let of = words.get(at + 2).is_some_and(|w| w == "of");
    let (year, used) = match (dated(0), dated(1).filter(|_| of)) {
        (Some(y), _) => (Some(y), 3),
        (None, Some(y)) => (Some(y), 4),
        _ => (None, 2),
    };
    Some((Period { year, part }, used))
}

fn iso_month(word: &str) -> Option<Period> {
    let (y, m) = word.split_once('-')?;
    let month: u8 = (m.len() == 2).then(|| m.parse().ok()).flatten()?;
    (1..=12).contains(&month).then_some(Period {
        year: Some(year(y)?),
        part: Part::Month(month),
    })
}

/// The period starting at `words[at]` and how many words it takes. A bare month `may` is read only where the words
/// around it show a month.
pub fn at(words: &[String], at: usize) -> Option<(Period, usize)> {
    let word = words.get(at)?;
    let next_year = words.get(at + 1).and_then(|w| year(w));
    if let Some(found) = spelled(words, at) {
        return Some(found);
    }
    if let Some(period) = iso_month(word) {
        return Some((period, 1));
    }
    if let Some(part) = month_number(word)
        .map(Part::Month)
        .or_else(|| numbered(word))
    {
        if let Some(y) = next_year {
            return Some((
                Period {
                    year: Some(y),
                    part,
                },
                2,
            ));
        }
        let dated = word != "may"
            || words.len() == 1
            || at.checked_sub(1).is_some_and(|i| {
                ["in", "of", "for", "and", "to", "from", "between", "than"]
                    .contains(&words[i].as_str())
            });
        return dated.then_some((Period { year: None, part }, 1));
    }
    let y = year(word)?;
    if let Some(part) = words
        .get(at + 1)
        .and_then(|w| numbered(w).or_else(|| month_number(w).map(Part::Month)))
    {
        return Some((
            Period {
                year: Some(y),
                part,
            },
            2,
        ));
    }
    Some((
        Period {
            year: Some(y),
            part: Part::Year,
        },
        1,
    ))
}

/// A cell (or heading) that is one period and nothing else. A bare year counts only when `years` says the column holds them.
pub fn whole(words: &[String], years: bool) -> Option<Period> {
    // a bare "may" is a month when it is the whole cell
    let (period, used) = at(words, 0)?;
    (used == words.len() && (years || period.part != Part::Year)).then_some(period)
}
