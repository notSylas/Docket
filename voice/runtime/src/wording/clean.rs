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
    if kept.is_empty() {
        kept = parts;
    }
    let mut name = kept.join(" ");
    let extension = extension.to_lowercase();
    if kept.last().is_some_and(|w| { let w = w.to_lowercase(); w != "terms" && !ARTICLE_NOUNS.contains(&w.as_str()) }) {
        name += match extension.as_str() { "xlsx" | "xlsm" | "xls" | "csv" | "tsv" => " spreadsheet", "pptx" | "ppt" => " presentation", _ => " document" };
    }
    Ok(format!("the {name}"))
}

pub fn sources_phrase(file_names: &[String]) -> anyhow::Result<String> {
    let mut names: Vec<String> = vec![];
    for n in file_names {
        let p = source_phrase(n)?;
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
    if found(re!(r"(?i)^\s*(?:computed by docket\b|source[s]?\s*:|citations?\s*:|derived from\b|evidence\s*:|based on the table in\b)"), text)? {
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
    let t = rep(re!(r"(?i),?\s*\(?\b(?:on\s+)?(?:the\s+)?(?:sheet|tab|worksheet)\s+[\w ]{1,30}?\)?(?=[.,;:!?]|$|\s+(?:and|where|in|for)\b)"), &t, "")?;
    let t = sub(re!(r"(\d)\s*(USD|EUR|GBP|INR)\b"), &t, |c| Ok(format!("{} {}", group(c, 1), currency(group(c, 2)))))?;
    let t = sub(re!(r"\s*\((USD|EUR|GBP|INR)\)"), &t, |c| Ok(format!(" (in {})", currency(group(c, 1)))))?;
    let t = rep(re!(r"(?i),?\s*\(?\brows?\s+\d+(?:\s*(?:,|and|to|-)\s*\d+)*\)?"), &t, "")?;
    let t = rep(re!(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b"), &t, "")?;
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
