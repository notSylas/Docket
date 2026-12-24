//! Bounded conversational initiative: an offer is made only when everything it offers is already in the user's own
//! questions or the rows just cited, and nothing runs unless they say yes. `low` offers a comparison once when two
//! lookups of one measure sit side by side; `balanced` also offers another figure from the cited rows; `high` offers every
//! time. Used only by answerers that do not keep the conversation themselves.
use super::text::{capitalize, found, group, re, rep, words, Regex};

const MONTH: &str = r"(?:january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec)";

#[derive(Clone)]
pub struct Lookup {
    measure: String,
    period: String,
    year: Option<String>,
}

/// For each user question, the single-period lookup it amounts to. "And April?" continues the lookup before it. Only the
/// user's questions are read, never an answer.
pub fn lookups(questions: &[String]) -> anyhow::Result<Vec<Option<Lookup>>> {
    let full = re!(format!(r"(?i)^\s*(?:and\s+)?(?:what|how much)\s+(?:was|is|were|are)\s+(?:the\s+)?(?P<measure>[a-z][a-z0-9 ()%/&-]*?)\s+(?:in|for|of|during)\s+(?P<period>{MONTH})\b(?:\s+(?P<year>(?:19|20)\d\d))?\s*[?.!]*\s*$"));
    let short = re!(format!(r"(?i)^\s*(?:(?:and|what about|how about|what of)\s+)?(?P<period>{MONTH})\b(?:\s+(?P<year>(?:19|20)\d\d))?\s*[?.!]*\s*$"));
    // "Actually, I meant March." / "Sorry, make that March 2025": the previous lookup with its period replaced.
    let corrects = re!(format!(r"(?i)^\s*(?:(?:actually|no|sorry|wait|oh|hold on|um|uh)[,.]?\s+)*(?:(?:i\s+)?(?:meant|mean|said)\s+|make that\s+|i was asking (?:about|for)\s+)?(?:the\s+)?(?P<period>{MONTH})\b(?:\s+(?P<year>(?:19|20)\d\d))?\s*[?.!]*\s*$"));
    let cue = re!(r"(?i)^\s*(?:(?:actually|no|sorry|wait|oh|hold on)\b|.*\b(?:meant|mean|said|make that|i was asking)\b)");
    let mut last: Option<Lookup> = None;
    let mut out = vec![];
    for q in questions {
        last = if let Some(m) = full.captures(q)? {
            Some(Lookup {
                measure: words(&m["measure"]).to_lowercase(),
                period: capitalize(&m["period"]),
                year: m.name("year").map(|y| y.as_str().to_string()),
            })
        } else {
            let correction = match &last {
                Some(_) if found(cue, q)? => corrects.captures(q)?,
                _ => None,
            };
            let replaced = match correction {
                Some(c) => Some(c),
                None => short.captures(q)?,
            };
            match (replaced, last) {
                (Some(c), Some(l)) => Some(Lookup {
                    measure: l.measure,
                    period: capitalize(&c["period"]),
                    year: c.name("year").map(|y| y.as_str().to_string()).or(l.year),
                }),
                _ => None,
            }
        };
        out.push(last.clone());
    }
    Ok(out)
}

/// Numeric columns that appear in the very rows the answer cited, apart from the one just asked about.
fn other_measures(excerpts: &[String], measure: &str) -> anyhow::Result<Vec<String>> {
    let row = re!(r"(?m)^\s*([A-Za-z][\w ()%/&.-]*?):\s*(-?[\d,]+(?:\.\d+)?)\s*$");
    let skip = re!(r"(?i)^(?:row|sheet|month|period|date|year|quarter|id|name)\b");
    let mut seen: Vec<String> = vec![];
    for e in excerpts {
        for c in row.captures_iter(e) {
            let plain = rep(re!(r"\s*\(.*?\)"), group(&c?, 1), "")?.trim().to_lowercase();
            if !plain.is_empty() && !found(skip, &plain)? && !plain.contains(measure) && !measure.contains(&plain) && !seen.contains(&plain) {
                seen.push(plain);
            }
        }
    }
    Ok(seen)
}

/// (what to say, the explicit question a "yes" would ask)
pub fn suggest(level: &str, question: &str, history: &[String], answer: &str, excerpts: &[String], offered: &[String])
    -> anyhow::Result<Option<(String, String)>> {
    if !["low", "balanced", "high"].contains(&level) || answer.is_empty() {
        return Ok(None);
    }
    let mut asked = history.to_vec();
    asked.push(question.to_string());
    let seen = lookups(&asked)?;
    let always = level == "high";
    let fresh = |offer: &String| always || !offered.contains(offer);
    if found(re!(r"(?m)^Difference \(first minus second\):"), answer)? {
        // A difference was just given: offer another figure from those same rows.
        if level == "low" {
            return Ok(None);
        }
        let by_period = Regex::new(r"where \w+ is ([A-Za-z]+(?: (?:19|20)\d\d)?):")?;
        let periods = by_period.captures_iter(answer).map(|c| Ok(group(&c?, 1).to_string())).collect::<anyhow::Result<Vec<_>>>()?;
        let measure = match re!(r"(?m)^- (.+?) where ").captures(answer)? {
            Some(c) => rep(re!(r"\s*\(.*?\)"), group(&c, 1), "")?.trim().to_lowercase(),
            None => String::new(),
        };
        if periods.len() == 2 && !measure.is_empty() {
            if let Some(other) = other_measures(excerpts, &measure)?.first() {
                let offer = format!("What is the difference between {} and {} {other}?", periods[0], periods[1]);
                if fresh(&offer) {
                    return Ok(Some((format!("I can also compare {other} for those months."), offer)));
                }
            }
        }
        return Ok(None);
    }
    if let [.., Some(a), Some(b)] = seen.as_slice() {
        if a.measure == b.measure && a.period != b.period && a.year.as_deref().unwrap_or("") == b.year.as_deref().unwrap_or("") {
            let with_year = |l: &Lookup| l.year.as_ref().map_or_else(|| l.period.clone(), |y| format!("{} {y}", l.period));
            let offer = format!("What is the difference between {} and {} {}?", with_year(a), with_year(b), a.measure);
            if fresh(&offer) {
                return Ok(Some((format!("I can also compare it with {}.", a.period), offer)));
            }
        }
    }
    Ok(None)
}
