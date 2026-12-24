//! Regular expressions with look-around, and the few string helpers the wording rules share.
pub use fancy_regex::{Captures, Regex};

/// A built-in pattern, compiled once.
macro_rules! re {
    ($pattern:expr) => {{
        static R: std::sync::LazyLock<$crate::wording::text::Regex> =
            std::sync::LazyLock::new(|| $crate::wording::text::Regex::new(&$pattern).expect("built-in pattern"));
        &*R
    }};
}
pub(crate) use re;

pub fn sub(r: &Regex, text: &str, mut with: impl FnMut(&Captures) -> anyhow::Result<String>) -> anyhow::Result<String> {
    let (mut out, mut last) = (String::new(), 0);
    for c in r.captures_iter(text) {
        let c = c?;
        let m = c.get(0).expect("whole match");
        out.push_str(&text[last..m.start()]);
        out.push_str(&with(&c)?);
        last = m.end();
    }
    out.push_str(&text[last..]);
    Ok(out)
}

/// Replacement text may refer to groups as `${1}`.
pub fn rep(r: &Regex, text: &str, with: &str) -> anyhow::Result<String> {
    sub(r, text, |c| {
        let mut out = String::new();
        c.expand(with, &mut out);
        Ok(out)
    })
}

pub fn found(r: &Regex, text: &str) -> anyhow::Result<bool> {
    Ok(r.is_match(text)?)
}

pub fn all<'a>(r: &Regex, text: &'a str) -> anyhow::Result<Vec<&'a str>> {
    r.find_iter(text).map(|m| Ok(m?.as_str())).collect()
}

pub fn split<'a>(r: &Regex, text: &'a str) -> anyhow::Result<Vec<&'a str>> {
    let (mut out, mut last) = (vec![], 0);
    for m in r.find_iter(text) {
        let m = m?;
        out.push(&text[last..m.start()]);
        last = m.end();
    }
    out.push(&text[last..]);
    Ok(out)
}

pub fn group<'a>(c: &Captures<'a>, i: usize) -> &'a str {
    c.get(i).map_or("", |m| m.as_str())
}

pub fn words(t: &str) -> String {
    t.split_whitespace().collect::<Vec<_>>().join(" ")
}

pub fn capitalize(s: &str) -> String {
    let mut chars = s.chars();
    match chars.next() {
        Some(f) => f.to_uppercase().chain(chars.flat_map(char::to_lowercase)).collect(),
        None => String::new(),
    }
}
