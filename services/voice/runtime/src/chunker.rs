//! Cuts a token stream into sentences that can be normalized and spoken on their own.
#[derive(Default)]
pub struct Chunker {
    buf: String,
}

const ABBREV: [&str; 14] = ["rs", "no", "mr", "mrs", "ms", "dr", "prof", "e.g", "i.e", "vs", "etc", "pvt", "ltd", "approx"];

fn boundary(s: &str) -> Option<usize> {
    let b = s.as_bytes();
    for i in 0..b.len() {
        if b[i] == b'\n' {
            return Some(i + 1);
        }
        // A terminator counts only once the following character has arrived and is white space.
        if matches!(b[i], b'.' | b'?' | b'!') && i + 1 < b.len() && b[i + 1].is_ascii_whitespace() {
            if b[i] == b'.' {
                let word = s[..i].rsplit(|c: char| c.is_whitespace() || c == '(').next().unwrap_or("");
                let lone_letter = word.len() == 1 && word.chars().all(|c| c.is_ascii_alphabetic());
                let list_marker = s[..i].trim().chars().all(|c| c.is_ascii_digit());
                if lone_letter || list_marker || ABBREV.contains(&word.to_ascii_lowercase().as_str()) {
                    continue;
                }
            }
            return Some(i + 1);
        }
    }
    None
}

impl Chunker {
    pub fn push(&mut self, token: &str) -> Vec<String> {
        self.buf.push_str(token);
        let mut out = Vec::new();
        while let Some(i) = boundary(&self.buf) {
            let s: String = self.buf.drain(..i).collect();
            if !s.trim().is_empty() {
                out.push(s.trim().to_string());
            }
        }
        out
    }
    pub fn finish(&mut self) -> Option<String> {
        let s = std::mem::take(&mut self.buf).trim().to_string();
        (!s.is_empty()).then_some(s)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn run(text: &str) -> Vec<String> {
        let mut c = Chunker::default();
        let mut out = Vec::new();
        for ch in text.chars() {
            out.extend(c.push(&ch.to_string()));
        }
        out.extend(c.finish());
        out
    }

    #[test]
    fn amounts_abbreviations_and_dates_stay_whole() {
        assert_eq!(run("The fee is Rs. 2.5 lakh. It was due on March 3, 2026! Why?"),
                   ["The fee is Rs. 2.5 lakh.", "It was due on March 3, 2026!", "Why?"]);
        assert_eq!(run("1. First item\n2. Second"), ["1. First item", "2. Second"]);
    }
}
