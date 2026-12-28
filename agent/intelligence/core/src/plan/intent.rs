//! The operation a question's words ask for, read only from words that name nothing in the table.

use crate::contract::Operation;

#[derive(Debug, Clone, Copy, Default)]
pub struct Cues {
    pub average: bool,
    pub sum: bool,
    pub count: bool,
    pub max: bool,
    pub min: bool,
    pub difference: bool,
    pub change: bool,
    pub percent: bool,
    pub compare: bool,
    /// Asks for the row, not the figure ("which month").
    pub which: bool,
    /// "from A to B", "between A and B".
    pub from: bool,
    pub between: bool,
    pub to: bool,
    pub how_much: bool,
}

impl Cues {
    pub fn any(&self) -> bool {
        self.average
            || self.sum
            || self.count
            || self.max
            || self.min
            || self.difference
            || self.change
            || self.percent
            || self.compare
    }

    /// The one operation asked for. `rows` says the question asks for a row. `Err` when two are asked at once.
    pub fn operation(&self, figure_named: bool) -> Result<Operation, &'static str> {
        use Operation::*;
        if self.percent {
            return if self.change {
                Ok(PercentChange)
            } else {
                Err("a share or percentage of a total is not supported")
            };
        }
        if self.change || self.difference {
            return Ok(Difference);
        }
        // "how many units" over a stored quantity adds it up; "total number of" is the same request
        let sum = self.sum || (self.count && figure_named);
        let asked: Vec<Operation> = [
            (self.average, Average),
            (sum, Sum),
            (self.count && !figure_named, Count),
            (self.max, if self.which { Argmax } else { Max }),
            (self.min, if self.which { Argmin } else { Min }),
        ]
        .into_iter()
        .filter_map(|(found, op)| found.then_some(op))
        .collect();
        match asked[..] {
            [] if self.compare => Ok(Compare),
            [] => Ok(Lookup),
            [Sum, Count] | [Count] => Ok(Count),
            [one] => Ok(one),
            _ => Err("the question asks for more than one calculation at once"),
        }
    }
}

/// Words that name a calculation or a condition no plan here can express.
pub fn unsupported(word: &str) -> Option<&'static str> {
    Some(match word {
        "median" | "ratio" | "variance" | "deviation" | "correlation" | "forecast" | "predict" => {
            "that calculation is not supported"
        }
        "share" | "proportion" | "fraction" => "a share of a total is not supported",
        "not" | "except" | "excluding" | "exclude" | "excluded" | "without" | "neither" | "nor"
        | "besides" | "ignoring" | "omitting" | "leaving" => {
            "a condition that excludes rows is not supported"
        }
        "top" | "bottom" | "rank" | "ranking" | "second" | "third" => {
            "ranking more than the first is not supported"
        }
        "each" | "every" | "per" | "grouped" | "breakdown" => "grouping is not supported",
        "last" | "latest" | "previous" | "prior" | "current" | "recent" | "next" | "since"
        | "before" | "after" | "until" | "ytd" => "a relative period is not supported",
        "cumulative" | "running" | "annualised" | "annualized" => {
            "that calculation is not supported"
        }
        _ => return None,
    })
}

/// The question asks for something worked out from several figures: a total, average, count, extreme or comparison.
pub fn calculates(question: &str) -> bool {
    let words: Vec<String> = question
        .to_lowercase()
        .split(|c: char| !c.is_alphanumeric())
        .filter(|w| !w.is_empty())
        .map(str::to_string)
        .collect();
    cues(&words, &mut vec![false; words.len()]).any()
        || words
            .iter()
            .any(|w| unsupported(w) == Some("that calculation is not supported"))
}

/// Words that ask for text rather than a figure.
pub fn prose(word: &str) -> bool {
    matches!(
        word,
        "why"
            | "explain"
            | "describe"
            | "summarise"
            | "summarize"
            | "summary"
            | "say"
            | "says"
            | "said"
            | "mention"
            | "mentions"
            | "policy"
            | "reason"
            | "who"
            | "where"
            | "when"
    )
}

/// Words that carry no condition.
pub fn filler(word: &str) -> bool {
    matches!(
        word,
        "a" | "an"
            | "the"
            | "is"
            | "was"
            | "were"
            | "are"
            | "be"
            | "been"
            | "of"
            | "in"
            | "for"
            | "on"
            | "at"
            | "by"
            | "to"
            | "from"
            | "with"
            | "and"
            | "or"
            | "as"
            | "during"
            | "across"
            | "over"
            | "what"
            | "which"
            | "how"
            | "much"
            | "many"
            | "did"
            | "do"
            | "does"
            | "we"
            | "our"
            | "us"
            | "i"
            | "me"
            | "my"
            | "it"
            | "its"
            | "that"
            | "this"
            | "these"
            | "those"
            | "there"
            | "their"
            | "they"
            | "show"
            | "tell"
            | "give"
            | "list"
            | "please"
            | "kindly"
            | "hey"
            | "hi"
            | "hello"
            | "could"
            | "would"
            | "whats"
            | "came"
            | "come"
            | "comes"
            | "can"
            | "you"
            | "find"
            | "get"
            | "value"
            | "values"
            | "figure"
            | "figures"
            | "amount"
            | "has"
            | "have"
            | "had"
            | "file"
            | "table"
            | "sheet"
            | "data"
            | "report"
            | "according"
            | "recorded"
            | "listed"
            | "reported"
            | "shown"
            | "than"
            | "all"
            | "whole"
            | "entire"
            | "month"
            | "months"
            | "year"
            | "quarter"
            | "row"
            | "rows"
            | "between"
            | "through"
    )
}

/// A word after which an unknown word is a condition on the rows.
pub fn introduces_condition(word: &str) -> bool {
    matches!(
        word,
        "in" | "for" | "at" | "of" | "from" | "during" | "by" | "with" | "to" | "on" | "and" | "or"
    )
}

/// Reads the cues from the words no column or row claimed.
pub fn cues(words: &[String], claimed: &mut [bool]) -> Cues {
    let mut found = Cues::default();
    for i in 0..words.len() {
        if claimed[i] {
            continue;
        }
        let word = words[i].as_str();
        let next = words.get(i + 1).map(String::as_str).unwrap_or("");
        let mut used = true;
        match word {
            "average" | "averaged" | "mean" | "avg" => found.average = true,
            "total" | "totals" | "sum" | "combined" | "altogether" | "overall" | "aggregate"
            | "together" | "plus" => found.sum = true,
            "add" | "adds" if next == "up" => found.sum = true,
            // "sum up", "add up": elsewhere "up" is a condition ("up to March")
            "up" if i > 0 && matches!(words[i - 1].as_str(), "sum" | "add" | "adds" | "total") => {}
            "count" | "number" => found.count = true,
            "many" if i > 0 && words[i - 1] == "how" => found.count = true,
            "highest" | "largest" | "greatest" | "biggest" | "maximum" | "max" | "peak"
            | "most" => found.max = true,
            "lowest" | "smallest" | "minimum" | "min" | "least" | "fewest" => found.min = true,
            "higher" | "greater" | "larger" | "bigger" => found.max = true,
            "lower" | "smaller" => found.min = true,
            "more" | "fewer" | "less" if i >= 2 && words[i - 1] == "much" => {
                found.difference = true
            }
            "difference" => found.difference = true,
            "change" | "changed" | "increase" | "increased" | "decrease" | "decreased" | "grow"
            | "grew" | "growth" | "rise" | "rose" | "fall" | "fell" | "drop" | "dropped" => {
                found.change = true
            }
            "percent" | "percentage" => found.percent = true,
            "compare" | "compared" | "comparison" | "versus" | "vs" => found.compare = true,
            "which" => found.which = true,
            "from" => found.from = true,
            "between" => found.between = true,
            "to" | "through" => found.to = true,
            "much" if next != "more" => found.how_much = true,
            _ => used = false,
        }
        claimed[i] = used && !matches!(word, "which" | "from" | "between" | "to" | "through");
    }
    // "how much higher was A than B" asks for the difference, not the larger one
    if found.how_much || words.windows(2).any(|w| w[0] == "much") {
        let comparative = words.iter().any(|w| {
            matches!(
                w.as_str(),
                "higher" | "greater" | "larger" | "bigger" | "lower" | "smaller"
            )
        });
        if comparative {
            found.difference = true;
            found.max = false;
            found.min = false;
        }
    }
    // "which was higher, A or B" names the row; "is A higher than B" compares
    if (found.max || found.min) && words.iter().any(|w| w == "than") {
        found.max = false;
        found.min = false;
        found.compare = true;
    }
    found
}
