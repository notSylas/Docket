//! What a person would not say aloud, removed or put in words. The screen keeps the complete answer; speech drops file
//! names and extensions, sheet and row references, internal identifiers, links and paths, and names a source the way a
//! person would. Figures, signs, dates, units and qualifications pass through unchanged.
use super::text::{found, group, re, rep, split, sub, Regex};

const EXT: &str = r"(?:xlsx|xlsm|xls|csv|tsv|pdf|docx|doc|pptx|ppt|txt|md|html?|eml|json|xml|png|jpe?g)";
const ARTICLE_NOUNS: [&str; 18] = ["agreement", "handbook", "report", "memo", "policy", "contract", "invoice", "statement", "plan",
    "summary", "letter", "proposal", "guide", "manual", "schedule", "minutes", "notes", "brief"];
const NOISE: [&str; 9] = ["final", "copy", "draft", "v1", "v2", "v3", "new", "old", "export"];
const LEADING: [&str; 33] = ["see", "check", "open", "read", "in", "from", "this", "that", "per", "using", "use", "show", "find", "also",
    "and", "or", "but", "if", "so", "it", "its", "by", "on", "at", "for", "with", "according", "based", "refer", "look", "the", "a", "an"];

/// "Harbor-Sales-2026.xlsx" -> "the Harbor Sales spreadsheet"; "Supplier-Agreement.docx" -> "the Supplier Agreement".
pub fn source_phrase(file_name: &str) -> anyhow::Result<String> {
    phrase(file_name, false)
}

/// `all_parts`: keep the years, quarters, numbers and "draft"/"final" that set this file apart from another.
fn phrase(file_name: &str, all_parts: bool) -> anyhow::Result<String> {
    let (stem, extension) = match file_name.rsplit_once('.') {
        Some((stem, ext)) if !stem.is_empty() => (stem, ext),
        _ => (file_name, ""),
    };
    let separators = re!(r"[-_\s]+");
    let parts: Vec<&str> = split(separators, stem)?.into_iter().filter(|w| !w.is_empty()).collect();
    let mut kept = vec![];
    for w in &parts {
        if !found(re!(r"(?i)^(?:(?:19|20)\d\d|fy\d{2,4}|q[1-4]|\d+)$"), w)? && !NOISE.contains(&w.to_lowercase().as_str()) {
            kept.push(*w);
        }
    }
    if kept.is_empty() || all_parts {
        kept = parts;
    }
    let mut name = kept.join(" ");
    let extension = extension.to_lowercase();
    if kept.last().is_some_and(|w| { let w = w.to_lowercase(); w != "terms" && !ARTICLE_NOUNS.contains(&w.as_str()) }) || (all_parts && !kept.iter().any(|w| ARTICLE_NOUNS.contains(&w.to_lowercase().as_str()))) {
        name += match extension.as_str() { "xlsx" | "xlsm" | "xls" | "csv" | "tsv" => " spreadsheet", "pptx" | "ppt" => " presentation", _ => " document" };
    }
    Ok(format!("the {name}"))
}

/// Each file as it is named aloud. Files whose short names would collide are named with what tells them apart, so that
/// two versions are never announced as one document.
pub fn distinct_phrases(file_names: &[String]) -> anyhow::Result<Vec<String>> {
    // One phrase per name given; a name listed twice is one file and does not collide with itself.
    let mut files: Vec<&String> = vec![];
    for n in file_names {
        if !files.contains(&n) {
            files.push(n);
        }
    }
    let short = files.iter().map(|n| phrase(n, false)).collect::<anyhow::Result<Vec<_>>>()?;
    file_names.iter().map(|n| {
        let p = phrase(n, false)?;
        if short.iter().filter(|x| **x == p).count() > 1 { phrase(n, true) } else { Ok(p) }
    }).collect()
}

pub fn sources_phrase(file_names: &[String]) -> anyhow::Result<String> {
    let mut names: Vec<String> = vec![];
    for p in distinct_phrases(file_names)? {
        if !names.contains(&p) {
            names.push(p);
        }
    }
    Ok(match names.split_last() {
        None => String::new(),
        Some((only, [])) => only.clone(),
        Some((last, rest)) => format!("{} and {last}", rest.join(", ")),
    })
}

/// A capitalised word before a file name belongs to the sentence, not to the name.
fn say_file(matched: &str) -> anyhow::Result<String> {
    let mut words: Vec<&str> = matched.split_whitespace().collect();
    let mut lead: Vec<&str> = vec![];
    while words.len() > 1 && LEADING.contains(&words[0].to_lowercase().trim_matches([',', '.'])) {
        let w = words.remove(0);
        if w.to_lowercase() != "the" {
            lead.push(w);
        }
    }
    Ok(format!("{} {}", lead.join(" "), source_phrase(&words.join(" "))?).trim().to_string())
}

fn currency(code: &str) -> &'static str {
    match code { "USD" => "dollars", "EUR" => "euros", "GBP" => "pounds", _ => "rupees" }
}

/// One sentence in, the same sentence as it should be spoken ("" when it exists only for the screen).
pub fn spoken_clean(text: &str, keep_names: bool) -> anyhow::Result<String> {
    // "Based on the table in X, revenue was 5." says something after its preamble; only the preamble is for the screen.
    let text = rep(re!(r"(?i)^\s*based on the table in [^,]+,\s*(?=\S)"), text, "")?;
    let text = text.as_str();
    if found(re!(r"(?i)^\s*(?:computed by docket\b|source[s]?\s*:|citations?\s*:|derived from\b|evidence\s*:|based on the table in [^,]*$)"), text)? {
        return Ok(String::new());
    }
    let t = rep(re!(r"(?i)\b(?:doc|ev|src|chk|imp|task)_[0-9a-f]{6,}\b|#chk_[0-9a-f]+"), text, "")?;
    let t = rep(re!(r"(?i)\b(?:https?://|www\.)\S+"), &t, "a link, which is on your screen")?;
    let t = rep(re!(r"(?<![\w.])(?:~|/(?:home|usr|var|tmp|mnt|opt|etc|Users)|[A-Za-z]:\\)[\w./\\~ -]*[\w/\\]"), &t, "a file on your computer")?;
    // "Staff Handbook.pdf" (capitalised words may contain spaces) or "Harbor-Sales-2026.xlsx"; a leading "the" is absorbed.
    let file = re!(format!(r"(?i)(?:\bthe\s+)?(?-i:(?:\b[A-Z][\w&'-]*\s+){{0,4}})[\w&'()-]+\.{EXT}\b"));
    let t = if keep_names {
        // the user asked which file: the name, never its extension spelled out
        let extension = Regex::new(&format!(r"(?i)\.{EXT}$"))?;
        sub(file, &t, |c| rep(&extension, &rep(re!(r"[-_]+"), group(c, 0), " ")?, ""))?
    } else {
        let t = sub(file, &t, |c| say_file(group(c, 0)))?;
        rep(re!(r"(?i)\b(the\s+)(?=the\s)"), &t, "")?
    };
    // A sheet or row given as an aside is for the screen. One the sentence is about ("on sheet Budget it was 6") is said.
    let t = rep(re!(r"(?i)\s*\((?:on\s+)?(?:the\s+)?(?:sheet|tab|worksheet)\s+[\w ]{1,30}\)|,\s*(?:sheet|tab|worksheet)\s+[\w ]{1,30}(?=[.;!?]?$)"), &t, "")?;
    let t = sub(re!(r"(\d)\s*(USD|EUR|GBP|INR)\b"), &t, |c| Ok(format!("{} {}", group(c, 1), currency(group(c, 2)))))?;
    let t = sub(re!(r"\s*\((USD|EUR|GBP|INR)\)"), &t, |c| Ok(format!(" (in {})", currency(group(c, 1)))))?;
    let t = rep(re!(r"(?i)\s*\(rows?\s+\d+(?:\s*(?:,|and|to|-)\s*\d+)*\)|,\s*rows?\s+\d+(?:\s*(?:,|and|to|-)\s*\d+)*(?=[.;!?]?$)"), &t, "")?;
    // An identifier written LIKE_THIS may be the answer itself: its words are said.
    let t = sub(re!(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b"), &t, |c| Ok(group(c, 0).replace('_', " ")))?;
    let t = rep(re!(r"\b\w+(?:\.\w+)*\(\)"), &t, "")?;
    let t = rep(re!(r"\(\s*\)|\[\s*\]"), &t, "")?;
    let t = rep(re!(r"\s+([.,;:!?])"), &t, "${1}")?;
    let t = rep(re!(r"([,;:])\s*([.!?])"), &t, "${2}")?;
    let t = rep(re!(r"\s{2,}"), &t, " ")?;
    Ok(t.trim_matches([' ', ',', ';', ':']).to_string())
}

/// The user wants to know which file, or where it came from.
pub fn asks_for_names(question: &str) -> anyhow::Result<bool> {
    let asks = re!(concat!(
        r"(?i)\b(?:which|what)\s+(?:file|document|source|spreadsheet|sheet|pdf)\b|\bwhere (?:is|was|did)\b.*\b(?:from|come|found)\b|",
        r"\bfile ?names?\b|\bwhich\s+(?:one|report)\b|\bsource of\b|\bwhat.s the source\b"));
    found(asks, question)
}
