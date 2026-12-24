//! The few Python string and path behaviours the library listings depend on.

use std::collections::HashMap;

/// `str.casefold`, from the standard case mappings. Upper-then-lower gives the full folding (ß, ligatures, final sigma,
/// long s, micro); the dotless i keeps itself.
pub(crate) fn casefold(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    for c in text.chars() {
        match c {
            'ı' => out.push(c),
            'ẞ' => out.push_str("ss"),
            _ => out.extend(c.to_uppercase().flat_map(char::to_lowercase)),
        }
    }
    out
}

/// `str.isspace` for one character (Python also counts the four information separators).
pub(crate) fn is_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// `" ".join(text.split())`.
pub(crate) fn one_line(text: &str) -> String {
    text.split(is_space)
        .filter(|w| !w.is_empty())
        .collect::<Vec<_>>()
        .join(" ")
}

pub(crate) fn chars(text: &str, limit: usize) -> String {
    text.chars().take(limit).collect()
}

/// `os.path.basename`.
pub(crate) fn basename(path: &str) -> &str {
    path.rsplit('/').next().unwrap_or(path)
}

/// The extension of `os.path.splitext`, without the dot: leading dots do not start one.
pub(crate) fn extension(name: &str) -> &str {
    let rest = name.trim_start_matches('.');
    rest.rfind('.').map_or("", |dot| &rest[dot + 1..])
}

pub(crate) struct Named {
    pub id: String,
    pub path: String,
    pub display_name: Option<String>,
}

fn base_name(source: &Named) -> String {
    let stored = source
        .display_name
        .as_deref()
        .unwrap_or("")
        .trim_matches(is_space);
    if !stored.is_empty() {
        return stored.to_string();
    }
    let name = source.path.split('/').rfind(|p| !p.is_empty() && *p != ".");
    name.unwrap_or(&source.path).to_string()
}

fn parent_parts(path: &str) -> Vec<&str> {
    let mut parts: Vec<&str> = path
        .split('/')
        .filter(|p| !p.is_empty() && *p != ".")
        .collect();
    parts.pop();
    parts.retain(|p| *p != "\\" && !p.ends_with(":\\"));
    parts
}

/// Source id to display name: two sources with one name get the shortest parent suffix that tells them apart
/// (`display_names` in `knowledge/sources/resolve.py`).
pub(crate) fn display_names(sources: &[Named]) -> HashMap<String, String> {
    let mut groups: HashMap<String, Vec<&Named>> = HashMap::new();
    for source in sources {
        groups.entry(base_name(source)).or_default().push(source);
    }
    let mut out = HashMap::new();
    for (name, members) in groups {
        if let [only] = members[..] {
            out.insert(only.id.clone(), name);
            continue;
        }
        let parents: Vec<Vec<&str>> = members.iter().map(|m| parent_parts(&m.path)).collect();
        let deepest = parents.iter().map(Vec::len).max().unwrap_or(0);
        let mut chosen = Vec::new();
        for depth in 1..=deepest.max(1) {
            chosen = parents
                .iter()
                .map(|p| match p.len() {
                    0 => name.clone(),
                    n => format!("{name} ({})", p[n.saturating_sub(depth)..].join("/")),
                })
                .collect::<Vec<_>>();
            let mut unique = chosen.clone();
            unique.sort();
            unique.dedup();
            if unique.len() == chosen.len() {
                break;
            }
        }
        for (member, label) in members.iter().zip(chosen) {
            out.insert(member.id.clone(), label);
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn folds_and_splits_like_python() {
        assert_eq!(casefold("Straße ﬁle Σίσυφος ı"), "strasse file σίσυφοσ ı");
        assert_eq!(extension("a.tar.GZ"), "GZ");
        assert_eq!(extension(".bashrc"), "");
        assert_eq!(extension("..x.y"), "y");
        assert_eq!(extension("a."), "");
    }

    #[test]
    fn equal_folder_names_get_the_shortest_telling_suffix() {
        let source = |id: &str, path: &str| Named {
            id: id.into(),
            path: path.into(),
            display_name: None,
        };
        let names = display_names(&[
            source("a", "/x/work/docs"),
            source("b", "/y/home/docs"),
            source("c", "/z/other"),
        ]);
        assert_eq!(names["a"], "docs (work)");
        assert_eq!(names["b"], "docs (home)");
        assert_eq!(names["c"], "other");
    }
}
