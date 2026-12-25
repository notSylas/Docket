//! A verified answer as it is read out. The answer text itself is never modified; only this rendering of it is. Every
//! figure, currency, percentage, date and unit that is rewritten is recorded, and `verify` reads it back before anything
//! is said.
use super::clean;
use super::number::{decimal_to_words, digits_to_words, int_to_words, ordinal, Dec, MONTHS, ONES};
use super::text::{capitalize, found, group, re, rep, sub, words, Captures};
use super::verify::{verify, Item, Kind};

const NUM: &str = r"\d{1,3}(?:,\d{2,3})*(?:\.\d+)?|\d+(?:\.\d+)?";

/// (spoken singular, plural) for a unit symbol.
fn unit_names(u: &str) -> Option<(&'static str, &'static str)> {
    Some(match u {
        "km" => ("kilometre", "kilometres"), "kg" => ("kilogram", "kilograms"), "mg" => ("milligram", "milligrams"),
        "ms" => ("millisecond", "milliseconds"), "GB" => ("gigabyte", "gigabytes"), "MB" => ("megabyte", "megabytes"),
        "KB" => ("kilobyte", "kilobytes"), "TB" => ("terabyte", "terabytes"), "GHz" => ("gigahertz", "gigahertz"),
        "MHz" => ("megahertz", "megahertz"), "kW" => ("kilowatt", "kilowatts"), "°C" => ("degree Celsius", "degrees Celsius"),
        _ => return None,
    })
}

/// Technical vocabulary as every engine reads it the same way; whole tokens only, longest first.
pub const TECH: &[(&str, &str)] = &[
    ("SHA-256", "S H A two fifty-six"), ("EBITDA", "ee-bit-dah"), ("Docket", "Docket"), ("GSTIN", "G S T I N"),
    ("Qwen3", "Qwen three"), ("JSON", "jay-son"), ("XLSX", "X L S X"), ("IMAP", "I-map"), ("ROCm", "rock-em"),
    ("ONNX", "onyx"), ("e.g.", "for example"), ("i.e.", "that is"), ("etc.", "et cetera"), ("Pvt.", "private"),
    ("Ltd.", "limited"), ("GST", "G S T"), ("PAN", "P A N"), ("TDS", "T D S"), ("PDF", "P D F"), ("OCR", "O C R"),
    ("API", "A P I"), ("CPU", "C P U"), ("GPU", "G P U"), ("RAM", "ram"), ("SQL", "S Q L"), ("CSV", "C S V"),
    ("LLM", "L L M"), ("RAG", "R A G"), ("STT", "S T T"), ("TTS", "T T S"), ("No.", "number"), ("FY", "financial year"),
    ("Q1", "Q one"), ("Q2", "Q two"), ("Q3", "Q three"), ("Q4", "Q four"), ("H1", "first half"), ("H2", "second half"),
    ("vs", "versus"),
];

fn two(n: i128) -> String {
    int_to_words(n, false)
}

fn year_words(y: i128) -> String {
    match y {
        2000 => "two thousand".into(),
        2001..=2009 => format!("two thousand and {}", ONES[(y - 2000) as usize]),
        2010..=2099 if y - 2000 >= 10 => format!("twenty {}", two(y - 2000)),
        1900..=1999 if y % 100 != 0 => format!("nineteen {}", two(y - 1900)),
        1900..=1999 => "nineteen hundred".into(),
        _ => int_to_words(y, false),
    }
}

fn is_indian_grouped(tok: &str) -> anyhow::Result<bool> {
    found(re!(r"^(?:\d{1,2}(?:,\d{2})+,\d{3}(?:\.\d+)?|\d{1,2},\d{2},\d{3})$"), tok)
}

fn int(s: &str) -> anyhow::Result<i128> {
    Ok(s.parse::<i128>()?)
}

fn month_number(name: &str) -> anyhow::Result<i128> {
    let name = capitalize(name);
    Ok(MONTHS.iter().position(|m| *m == name).ok_or_else(|| anyhow::anyhow!("unknown month {name}"))? as i128 + 1)
}

struct Ledger(Vec<Item>);

impl Ledger {
    fn put(&mut self, kind: Kind, source: &str, spoken: String, value: String) -> String {
        self.0.push(Item { kind, source: source.to_string(), spoken: spoken.clone(), value });
        spoken
    }
}

fn currency(c: &Captures, ledger: &mut Ledger) -> anyhow::Result<String> {
    let (symbol, token) = (group(c, 2), group(c, 4));
    let mut suffix = group(c, 5).to_string();
    if ["lakhs", "crores"].contains(&suffix.to_lowercase().as_str()) {
        suffix.pop();
    }
    let lower = suffix.to_lowercase();
    let sign = if c.name("neg1").is_some() || c.name("neg2").is_some() { -1 } else { 1 };
    let name = match symbol.to_lowercase().as_str() {
        "₹" | "rs." | "rs" | "inr" => "rupees",
        "$" | "usd" => "dollars",
        "€" | "eur" => "euros",
        other => anyhow::bail!("unknown currency {other}"),
    };
    let value = Dec::parse(token)?;
    let multiplier: i128 = match lower.as_str() {
        "lakh" | "l" => 100_000, "crore" | "cr" => 10_000_000, "million" => 1_000_000, "billion" => 1_000_000_000,
        "thousand" | "k" => 1_000, _ => 1,
    };
    let scaled = value.times(multiplier)?;
    let large = || scaled.mantissa >= 100_000i128.saturating_mul(10i128.saturating_pow(scaled.scale));
    let indian = name == "rupees" && (is_indian_grouped(token)? || matches!(lower.as_str(), "lakh" | "l" | "crore" | "cr") || large());
    let mut spoken = if !suffix.is_empty() {
        let scale = match lower.as_str() { "l" => "lakh", "cr" => "crore", "k" => "thousand", other => other };
        format!("{} {scale} {name}", decimal_to_words(value, indian)?)
    } else if let Some(whole) = value.integral() {
        format!("{} {name}", int_to_words(whole, indian))
    } else {
        let (whole, fraction) = value.parts();
        if fraction.len() > 2 {
            format!("{} {name}", decimal_to_words(value, indian)?) // cannot be said as paise or cents: keep exact digits
        } else {
            let minor = if name == "rupees" { "paise" } else { "cents" };
            format!("{} {name} and {} {minor}", int_to_words(int(&whole)?, indian), two(int(&format!("{fraction:0<2}"))?))
        }
    };
    if sign < 0 {
        spoken = format!("minus {spoken}");
    }
    Ok(ledger.put(Kind::Currency, group(c, 0), spoken, format!("{name}:{}", scaled.times(sign)?.show())))
}

pub fn normalize(text: &str) -> anyhow::Result<(String, Vec<Item>)> {
    let mut l = Ledger(vec![]);

    let mut s = text.replace('\u{2212}', "-");
    // Spellings that only need rewriting into a form handled below; no figure changes.
    s = s.replace('½', "half").replace("US$", "$");
    s = rep(re!(r"(?<=\d)\s?/\s?(?=(?:unit|item|month|day|year|hour|week|kg|litre|person|piece)s?\b)"), &s, " per ")?;
    s = rep(re!(r"(?<![\w.])\+(?=\d)"), &s, "plus ")?;
    // "7.50 USD" / "7.50 dollars" is money: say it as money, not digit by digit.
    s = sub(re!(r"(?<![\w.,$₹€-])(\d{1,3}(?:,\d{2,3})*\.\d{2}|\d+\.\d{2})\s?(?:(USD|dollars)|(INR|rupees)|(EUR|euros))\b"), &s, |c| {
        let symbol = if c.get(2).is_some() { "$" } else if c.get(3).is_some() { "₹" } else { "€" };
        Ok(format!("{symbol}{}", group(c, 1)))
    })?;
    // Document names: digits are read one by one so no figure is re-interpreted.
    s = sub(re!(r"(?i)(?<![\w.])([\w][\w-]*)\.(pdf|docx|xlsx|csv|txt|md|pptx)\b"), &s, |c| {
        let stem = sub(re!(r"\d"), group(c, 1), |d| Ok(format!(" {} ", digits_to_words(group(d, 0))?)))?.replace(['_', '-'], " ");
        let extension = group(c, 2).to_uppercase().chars().map(String::from).collect::<Vec<_>>().join(" ");
        Ok(l.put(Kind::Other, group(c, 0), format!("{} dot {extension}", words(&stem)), format!("file:{}", group(c, 0))))
    })?;

    // Clock times
    let mut clock = |c: &Captures| -> anyhow::Result<String> {
        let (h, mi) = (int(group(c, 1))?, int(group(c, 2))?);
        let minutes = match mi { 0 => "o'clock".to_string(), 1..=9 => format!("oh {}", ONES[mi as usize]), _ => two(mi) };
        let half = group(c, 3).replace('.', "").to_uppercase().chars().map(String::from).collect::<Vec<_>>().join(" ");
        let half = if half.is_empty() { half } else { format!(" {half}") };
        Ok(l.put(Kind::Other, group(c, 0), format!("{} {minutes}{half}", int_to_words(h, false)), format!("time:{h:02}:{mi:02}")))
    };
    s = sub(re!(r"(?i)(?<![\w:])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])(?:\s?([ap]\.?m\.?))?"), &s, &mut clock)?;
    // "3.30 pm" is a time only because am/pm follows; without it the same digits stay a decimal.
    s = sub(re!(r"(?i)(?<![\w.:,])(1[0-2]|0?[1-9])\.([0-5]\d)\s?([ap]\.m\.|[ap]m\b)"), &s, &mut clock)?;
    // "9am", "5 pm"
    s = sub(re!(r"(?i)(?<![\w.:,])(1[0-2]|[1-9])\s?([ap]\.m\.|[ap]m\b)"), &s, |c| {
        let half = group(c, 2).replace('.', "").to_uppercase().chars().map(String::from).collect::<Vec<_>>().join(" ");
        let first = group(c, 2).chars().next().unwrap_or(' ').to_lowercase();
        Ok(l.put(Kind::Other, group(c, 0), format!("{} {half}", int_to_words(int(group(c, 1))?, false)), format!("hour:{}{first}", group(c, 1))))
    })?;
    s = rep(re!("(?<=\\bA M)\\s?[-\u{2013}]\\s?|(?<=\\bP M)\\s?[-\u{2013}]\\s?"), &s, " to ")?;
    // Version numbers
    s = sub(re!(r"(?<![\w.])[vV](\d+(?:\.\d+)+)(?![\w.]*\d)"), &s, |c| {
        let parts = group(c, 1).split('.').map(|x| Ok(int_to_words(int(x)?, false))).collect::<anyhow::Result<Vec<_>>>()?;
        Ok(l.put(Kind::Other, group(c, 0), format!("version {}", parts.join(" point ")), format!("version:{}", group(c, 1))))
    })?;

    // Dates: ISO, dd/mm/yyyy, "3 March 2026", "March 3, 2026"
    s = sub(re!(r"\b(\d{4})-(\d{2})-(\d{2})\b"), &s, |c| {
        let (y, mo, d) = (int(group(c, 1))?, int(group(c, 2))?, int(group(c, 3))?);
        if !((1..=12).contains(&mo) && (1..=31).contains(&d)) {
            return Ok(group(c, 0).to_string());
        }
        let spoken = format!("{} {}, {}", MONTHS[mo as usize - 1], ordinal(d), year_words(y));
        Ok(l.put(Kind::Other, group(c, 0), spoken, format!("{y:04}-{mo:02}-{d:02}")))
    })?;
    s = sub(re!(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b"), &s, |c| {
        // Read day first (Indian convention); when either order is possible, that is recorded and refused by verify.
        let (d, mo, y) = (int(group(c, 1))?, int(group(c, 2))?, int(group(c, 3))?);
        if !((1..=12).contains(&mo) && (1..=31).contains(&d)) {
            return Ok(group(c, 0).to_string());
        }
        let spoken = format!("{} {}, {}", ordinal(d), MONTHS[mo as usize - 1], year_words(y));
        let kind = if d <= 12 { Kind::AmbiguousDate } else { Kind::Other };
        Ok(l.put(kind, group(c, 0), spoken, format!("{y:04}-{mo:02}-{d:02}")))
    })?;

    // "Mar 3rd" / "3rd Mar" without a year: expand the month and say the day as an ordinal.
    let short = re!(r"\b(Sept|Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\.?(?=\s\d{1,2}(?:st|nd|rd|th)?\b)|(?<=\d )(Sept|Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\b\.?|(?<=(?:st|nd|rd|th) )(Sept|Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\b\.?");
    s = sub(short, &s, |c| {
        let m = [1, 2, 3].iter().map(|&i| group(c, i)).find(|g| !g.is_empty()).unwrap_or("");
        let full = MONTHS.iter().find(|x| x.starts_with(&m[..3.min(m.len())])).ok_or_else(|| anyhow::anyhow!("unknown month {m}"))?;
        Ok(full.to_string())
    })?;
    let day_month = re!(format!(
        r"(?<![\w.,/-])(\d{{1,2}})(?:st|nd|rd|th)?\s+({mon})\b(?!,?\s+\d{{4}})|\b({mon})\s+(\d{{1,2}})(?:st|nd|rd|th)?(?![\w.,]*\d)(?!,?\s+\d{{4}})",
        mon = MONTHS.join("|")));
    s = sub(day_month, &s, |c| {
        let day_first = c.get(1).is_some();
        let d = int(group(c, if day_first { 1 } else { 4 }))?;
        let mo = group(c, if day_first { 2 } else { 3 });
        if !(1..=31).contains(&d) {
            return Ok(group(c, 0).to_string());
        }
        let spoken = if day_first { format!("{} of {mo}", ordinal(d)) } else { format!("{mo} {}", ordinal(d)) };
        Ok(l.put(Kind::Other, group(c, 0), spoken, format!("day:{:02}-{d:02}", month_number(mo)?)))
    })?;
    s = sub(re!(format!(r"(?i)\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({})\s+(\d{{4}})\b", MONTHS.join("|"))), &s, |c| {
        let (d, mo, y) = (int(group(c, 1))?, month_number(group(c, 2))?, int(group(c, 3))?);
        let spoken = format!("{} {}, {}", ordinal(d), MONTHS[mo as usize - 1], year_words(y));
        Ok(l.put(Kind::Other, group(c, 0), spoken, format!("{y:04}-{mo:02}-{d:02}")))
    })?;
    s = sub(re!(format!(r"(?i)\b({})\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b", MONTHS.join("|"))), &s, |c| {
        let (mo, d, y) = (month_number(group(c, 1))?, int(group(c, 2))?, int(group(c, 3))?);
        let spoken = format!("{} {}, {}", MONTHS[mo as usize - 1], ordinal(d), year_words(y));
        Ok(l.put(Kind::Other, group(c, 0), spoken, format!("{y:04}-{mo:02}-{d:02}")))
    })?;

    // Financial years: FY2026 / FY26 / FY2025-26
    s = sub(re!("\\b(?:FY\\s?|(?:[Ff]inancial|[Ff]iscal) [Yy]ear\\s+)(\\d{4}|\\d{2})(?:\\s?[-\u{2013}/]\\s?(\\d{4}|\\d{2}))?\\b"), &s, |c| {
        let whole = c.get(0).expect("whole match");
        let first = c.get(1).ok_or_else(|| anyhow::anyhow!("no year"))?;
        let a = first.as_str();
        let y = int(&if a.len() == 4 { a.to_string() } else { format!("20{a}") })?;
        // keep the source's own wording when it was spelled out
        let lead = whole.as_str()[..first.start() - whole.start()].trim();
        let mut spoken = format!("{} {}", if lead == "FY" { "financial year" } else { lead }, year_words(y));
        if let Some(b) = c.get(2).map(|m| m.as_str()) {
            let second = match (b.len(), a.len()) { (4, _) => b.to_string(), (_, 4) => format!("{}{b}", &a[..2]), _ => format!("20{b}") };
            spoken = format!("{spoken} to {}", year_words(int(&second)?));
        }
        Ok(l.put(Kind::Other, whole.as_str(), spoken, format!("fy:{y}")))
    })?;
    // Decades: "1950s" -> "nineteen fifties"
    s = sub(re!("(?<![\\w.,$₹€-])((?:1[5-9]|20)\\d0)(?:'|\u{2019})?s\\b"), &s, |c| {
        let year = year_words(int(group(c, 1))?);
        let spoken = match year.strip_suffix('y') { Some(stem) => format!("{stem}ies"), None => format!("{year}s") };
        Ok(l.put(Kind::Other, group(c, 0), spoken, format!("decade:{}", group(c, 1))))
    })?;
    // Ranges before a unit or percent sign: "10-12%" -> "10 to 12%"
    let range = re!(format!("(?<![\\w.,-])({NUM})\\s?[-\u{2013}]\\s?({NUM})(?=\\s?(?:%|percent\\b|lakhs?\\b|crores?\\b|days\\b|months\\b|years\\b))"));
    s = rep(range, &s, "${1} to ${2}")?;

    // Currency, with an optional lakh/crore/million suffix
    let money = re!(format!(concat!(
        r"(?i)(?P<neg1>(?<![\w.])-)?(?<![A-Za-z])(₹|Rs\.?|INR|\$|USD|€|EUR)\s?(?P<neg2>-)?({num})",
        r"(?:\s?(lakhs|lakh|crores|crore|million|billion|thousand|k|L|Cr)\b)?"), num = NUM));
    s = sub(money, &s, |c| currency(c, &mut l))?;

    // Percentages
    s = sub(re!(format!(r"((?:(?<![\w.])-)?(?:{NUM}))\s?%")), &s, |c| {
        let v = Dec::parse(group(c, 1))?;
        let spoken = format!("{} percent", decimal_to_words(v, false)?);
        Ok(l.put(Kind::Percent, group(c, 0), spoken, format!("percent:{}", v.show())))
    })?;
    // Units
    s = sub(re!(format!(r"((?:(?<![\w.])-)?(?:{NUM}))\s?(°C|GHz|MHz|GB|MB|KB|TB|kW|km|kg|mg|ms)\b")), &s, |c| {
        let v = Dec::parse(group(c, 1))?;
        let unit = group(c, 2);
        let (one, many) = unit_names(unit).ok_or_else(|| anyhow::anyhow!("unknown unit {unit}"))?;
        let spoken = format!("{} {}", decimal_to_words(v, false)?, if v.same_value(Dec::int(1)) { one } else { many });
        Ok(l.put(Kind::Unit, group(c, 0), spoken, format!("{unit}:{}", v.show())))
    })?;
    // Ordinals outside dates: "due by the 5th"
    s = sub(re!(r"(?<![\w.,$₹€-])(\d{1,3})(st|nd|rd|th)\b"), &s, |c| {
        let n = int(group(c, 1))?;
        Ok(l.put(Kind::Other, group(c, 0), ordinal(n), format!("ordinal:{n}")))
    })?;
    // Remaining bare numbers; tokens glued to letters (Q1, SHA-256, B12) are left to TECH or to verify.
    s = sub(re!(format!(r"(?<![\w-])-?(?:{NUM})(?![\w])")), &s, |c| {
        let token = group(c, 0);
        if token.len() > 1 && token.starts_with('0') && token.chars().all(|ch| ch.is_numeric()) {
            return Ok(l.put(Kind::Other, token, digits_to_words(token)?, format!("digits:{token}"))); // IDs, codes
        }
        let v = Dec::parse(token)?;
        let spoken = decimal_to_words(v, is_indian_grouped(token)?)?;
        Ok(l.put(Kind::Number, token, spoken, format!("num:{}", v.show())))
    })?;

    static VOCABULARY: std::sync::LazyLock<Vec<(super::text::Regex, &str)>> = std::sync::LazyLock::new(|| {
        TECH.iter().map(|(k, v)| (super::text::Regex::new(&format!(r"(?<![\w]){}(?![\w])", fancy_regex::escape(k))).expect("built-in pattern"), *v)).collect()
    });
    for (pattern, spoken) in VOCABULARY.iter() {
        s = sub(pattern, &s, |_| Ok(spoken.to_string()))?;
    }
    s = rep(re!(r"\s+"), &s, " ")?.trim().to_string();
    Ok((s, l.0))
}

// Internal identifiers are never words. The model sometimes writes them outside the engine's exact labels.
const CHUNK: &str = r"[\w .()-]*?\.\w{2,5} #chk_[0-9a-f]+";
const URL: &str = r"(?:https?://|www\.)[^\s)\]]+|\b[\w-]+(?:\.[\w-]+)*\.(?:com|org|net|in|gov|edu|io|co|uk|ai)(?:/[^\s)\]]*)?";

/// Drop Markdown decoration and citation identifiers without touching words, signs or figures.
fn plain(t: &str) -> anyhow::Result<String> {
    let citation = re!(format!(concat!(
        r"(?i)\s*[\[(](?:\s*(?:citations?|sources?)\s*:)?(?:\s*[\[(]?\s*{chunk}[\])]?\s*[;,]?(?:\s*(?:citations?|sources?)\s*:)?)+\s*[\])]?",
        r"|\s*#chk_[0-9a-f]+"), chunk = CHUNK));
    let t = rep(citation, t, "")?;
    let t = rep(re!(r"\[([^\]]*)\]\([^)]*\)"), &t, "${1}")?;
    let t = rep(re!(r"^\s*(?:#{1,6}\s+|[*•]\s+|-\s+(?=[A-Za-z])|\d{1,2}[.)]\s+(?=[A-Z]))"), &t, "")?;
    // Emphasis is paired asterisks around words. An asterisk between values is multiplication and is said.
    let t = rep(re!(r"(?<![\w*)])\*\*(?=\S)(.+?)(?<=\S)\*\*(?![\w*(])"), &t, "${1}")?;
    let t = rep(re!(r"(?<![\w*)])\*(?=[^\s*])([^*]+?)(?<=[^\s*])\*(?![\w*(])"), &t, "${1}")?;
    let t = rep(re!(r"(?<=[\d)%])\s*[*×]\s*(?=[\d(₹$€-])|(?<=[\w)])\s+[*×]\s+(?=[\w(])"), &t, " times ")?;
    Ok(t.replace("**", "").replace("__", "").replace(['`', '*'], "").trim().to_string())
}

/// Links and numbered source markers are for the screen: the text without them, and whether there were any.
fn web(text: &str) -> anyhow::Result<(String, bool)> {
    let had = found(re!(URL), text)? || found(re!(r"\[\d{1,2}\]"), text)?;
    let text = rep(re!(r"\[\d{1,2}\]"), text, "")?;
    let lead = re!(format!(r"(?i)(?:(?<=[.!?])\s+|^)(?:Sources?|Read more(?: at)?|More (?:at|info(?:rmation)? at)|Via|Link)\s*:?\s*(?:(?:{URL})(?:\s*(?:,|and|;)?\s*)?)+\.?"));
    let text = rep(lead, &text, "")?;
    let text = sub(re!(format!(r"(?i)\b(According to|Per|From|Via|Source:)\s+(?:{URL})")), &text, |c| {
        let named = ["according to", "per", "from"].contains(&group(c, 1).to_lowercase().as_str());
        Ok(if named { "According to a web source".into() } else { String::new() })
    })?;
    let text = rep(re!(format!(r"\s*\((?:{URL})\)")), &text, "")?;
    let text = rep(re!(URL), &text, "the link on your screen")?;
    let text = rep(re!(r"(?i)\s*\((?:retrieved|found|taken) from the web\)"), &text, "")?;
    let text = rep(re!(r"\s*<[^<>\s]+@[^<>\s]+>"), &text, "")?; // a name is read, not the address beside it
    let text = rep(re!(r"\s{2,}"), &text, " ")?;
    let text = rep(re!(r"\s+([,.;:])"), &text, "${1}")?;
    let text = rep(re!(r"\.{2,}(?!\.)"), &text, ".")?;
    Ok((text.trim_matches([' ', ',', ';']).to_string(), had))
}

/// What is never read aloud however it arrives: provenance footers, bare file paths, internal identifiers, raw failure
/// text. `None` when the text is a failure message.
fn tidy(text: &str) -> anyhow::Result<Option<String>> {
    if found(re!(r"(?i)^\s*(?:error|exception|traceback)\b|validation (?:failed|error)|not in evidence"), text)? {
        return Ok(None);
    }
    let (mut text, had_web) = web(text)?;
    if had_web && !text.is_empty() && !text.contains("on your screen") {
        let gap = if text.ends_with(['.', '!', '?']) { " " } else { ". " };
        text = format!("{}{gap}The sources are on your screen.", text.trim_end());
    }
    let text = rep(re!(r"(?i)(?:^|(?<=[.!?])\s+)Computed by Docket\b[^\n]*?(?:\.(?=\s|$)|$)"), &text, "")?;
    let text = rep(re!(r"(?i)(?:^|(?<=[.!?])\s+)See\s+(?:/|~/|[A-Za-z]:\\)\S+(?:\s+for [a-z ]+)?\.?"), &text, "")?;
    let internal = re!(r"(?i)\bchunk\s+(?:chk_\w+|id\b)\s*|\bchk_[0-9a-f]+\b|\b(?:evidence_store|chunk_id|source_id|doc_id|request_id|task_id|abstention_reason|warning_codes)\b");
    let text = rep(internal, &text, "")?;
    Ok(Some(rep(re!(r"\s{2,}"), &text, " ")?.trim().to_string()))
}

/// (what to say, or nothing when it cannot be said faithfully; why not)
pub fn speak(text: &str, labels: &[String], keep_names: bool) -> anyhow::Result<(Option<String>, Vec<String>)> {
    // Citation labels are shown on screen, not read out. Only the exact labels the engine returned are removed.
    // "½" is rewritten first so that it bounds words like any other letter.
    let mut text = text.to_string();
    for label in labels {
        text = text.replace(label.as_str(), "");
    }
    let text = text.replace('½', "half");
    let Some(cleaned) = tidy(&plain(&text)?)? else {
        return Ok((Some("Something went wrong while checking that. The details are on your screen.".into()), vec![]));
    };
    let source = rep(re!(r"\s+([.,;:!?])"), &cleaned, "${1}")?;
    let source = clean::spoken_clean(&source, keep_names)?;
    if !found(re!(r"\w"), &source)? {
        return Ok((Some(String::new()), vec![]));
    }
    let (spoken, ledger) = normalize(&source)?;
    let issues = verify(&source, &spoken, &ledger)?;
    Ok((issues.is_empty().then_some(spoken), issues))
}
