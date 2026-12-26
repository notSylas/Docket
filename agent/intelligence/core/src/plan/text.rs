//! Words of a question or a heading, compared without case, punctuation or plural.

/// Lowercase words. `1,200`, `12.5` and `2025-03` stay one word; `%` is the word `percent`.
pub fn words(text: &str) -> Vec<String> {
    let chars: Vec<char> = text.to_lowercase().chars().collect();
    let mut out = Vec::new();
    let mut word = String::new();
    for (i, &c) in chars.iter().enumerate() {
        // the "s" of a possessive, already dropped with its apostrophe
        if c == 's'
            && i > 0
            && matches!(chars[i - 1], '\'' | '’')
            && word.is_empty()
            && !chars.get(i + 1).is_some_and(|n| n.is_alphanumeric())
        {
            continue;
        }
        let joins_digits = matches!(c, ',' | '.' | '-')
            && i > 0
            && chars[i - 1].is_ascii_digit()
            && chars.get(i + 1).is_some_and(char::is_ascii_digit);
        if c.is_alphanumeric() || joins_digits {
            word.push(c);
            continue;
        }
        // "store's" is "store"
        if matches!(c, '\'' | '’')
            && chars.get(i + 1) == Some(&'s')
            && !chars.get(i + 2).is_some_and(|n| n.is_alphanumeric())
        {
            flush(&mut out, &mut word);
            continue;
        }
        flush(&mut out, &mut word);
        if c == '%' {
            out.push("percent".into());
        }
    }
    flush(&mut out, &mut word);
    out
}

fn flush(out: &mut Vec<String>, word: &mut String) {
    if !word.is_empty() {
        out.push(std::mem::take(word));
    }
}

pub fn same(a: &str, b: &str) -> bool {
    a == b || singular(a) == singular(b)
}

pub fn singular(word: &str) -> &str {
    if word.len() > 4 {
        for ending in ["ches", "shes", "sses", "xes"] {
            if word.ends_with(ending) {
                return &word[..word.len() - 2];
            }
        }
    }
    if word.len() > 3 && !word.ends_with("ss") {
        return word.strip_suffix('s').unwrap_or(word);
    }
    word
}

/// One line with nothing that could pass for a citation tag.
pub fn clean(text: &str) -> String {
    text.replace('[', "(")
        .replace(']', ")")
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
}

/// Case and spacing folded, for comparing two printed texts.
pub fn fold(text: &str) -> String {
    text.to_lowercase()
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
}
