//! Walking a folder the way `documents/ingestion/ignore.py` does: built-in rules, `.docketignore`, the source's stored
//! `rules_json`, and the signature check. The bounded (budgeted, resumable) walk of the freshness scan is not here.

use std::collections::HashSet;
use std::path::{Path, PathBuf};

use super::filecheck;

const IGNORE_FILE: &str = ".docketignore";
/// `MAX_RECORDED_PER_RUN`.
const MAX_RECORDED: usize = 5000;
const IGNORED_DIRS: &[&str] = &[
    "node_modules",
    "__pycache__",
    "site-packages",
    "dist-packages",
    "venv",
    "__macosx",
    "$recycle.bin",
    ".tox",
];
const NAMED_UNSUPPORTED: &[&str] = &[
    "7z", "bmp", "bz2", "gif", "gz", "heic", "jpeg", "jpg", "key", "msg", "numbers", "odp", "ods",
    "odt", "ost", "pages", "png", "pst", "rar", "tar", "tgz", "tif", "tiff", "webp", "xlsb",
    "xlsm", "zip",
];

#[derive(Debug, Default)]
pub struct Discovery {
    /// Files to ingest, sorted.
    pub files: Vec<PathBuf>,
    pub dirs_skipped: usize,
    pub files_skipped: usize,
    /// Files whose bytes contradict their extension.
    pub invalid: Vec<PathBuf>,
    pub invalid_skipped: usize,
    /// Files of a type people expect to be searchable that is not read.
    pub unsupported: Vec<PathBuf>,
    pub unsupported_other: usize,
}

/// Which rules could not be read.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BadRules {
    /// `.docketignore`: unreadable or not UTF-8.
    IgnoreFile,
    /// The source's stored `rules_json`.
    Stored,
}

struct Pattern {
    text: String,
    dir_only: bool,
    has_slash: bool,
}

#[derive(Default)]
struct Rules {
    patterns: Vec<Pattern>,
    include: Vec<Pattern>,
    ignored_files: HashSet<String>,
}

fn pattern(line: &str) -> Option<Pattern> {
    let line = line.trim();
    if line.is_empty() || line.starts_with('#') || line.starts_with('!') {
        return None;
    }
    let dir_only = line.ends_with('/');
    let anchored = line.starts_with('/');
    let text = line.trim_matches('/');
    (!text.is_empty()).then(|| Pattern {
        text: text.to_string(),
        dir_only,
        has_slash: text.contains('/') || anchored,
    })
}

impl Rules {
    /// Absent rules are no rules; rules that are there but cannot be read stop discovery, so that nothing the user
    /// excluded is indexed by accident.
    fn load(root: &Path, rules_json: Option<&str>) -> Result<Self, BadRules> {
        let mut rules = Rules::default();
        let file = match std::fs::read_to_string(root.join(IGNORE_FILE)) {
            Ok(text) => text,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => String::new(),
            Err(_) => return Err(BadRules::IgnoreFile),
        };
        // The line breaks of Python's `str.splitlines`.
        let breaks = |c: char| {
            matches!(
                c,
                '\n' | '\r' | '\x0b' | '\x0c' | '\x1c'
                    ..='\x1e' | '\u{85}' | '\u{2028}' | '\u{2029}'
            )
        };
        rules
            .patterns
            .extend(file.split(breaks).filter_map(pattern));
        let stored: serde_json::Value = match rules_json.filter(|t| !t.trim().is_empty()) {
            Some(text) => serde_json::from_str(text).map_err(|_| BadRules::Stored)?,
            None => serde_json::Value::Null,
        };
        if !(stored.is_null() || stored.is_object()) {
            return Err(BadRules::Stored);
        }
        for key in ["exclude", "include", "ignored_files"] {
            let value = &stored[key];
            if !(value.is_null()
                || value
                    .as_array()
                    .is_some_and(|list| list.iter().all(serde_json::Value::is_string)))
            {
                return Err(BadRules::Stored);
            }
        }
        let list = |key: &str| -> Vec<String> {
            stored[key]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(|v| v.as_str().map(str::to_string))
                .collect()
        };
        rules
            .patterns
            .extend(list("exclude").iter().filter_map(|l| pattern(l)));
        rules.include = list("include").iter().filter_map(|l| pattern(l)).collect();
        rules.ignored_files = list("ignored_files")
            .iter()
            .map(|f| {
                let parts: Vec<String> = f
                    .replace('\\', "/")
                    .split('/')
                    .filter(|p| !p.is_empty() && *p != ".")
                    .map(str::to_string)
                    .collect();
                parts.join("/")
            })
            .collect();
        Ok(rules)
    }

    fn ignored(&self, relative: &str, name: &str, is_dir: bool) -> bool {
        if is_dir {
            if ignored_dir_name(name) {
                return true;
            }
        } else if name.starts_with('.')
            || name.starts_with("~$")
            || self.ignored_files.contains(relative)
        {
            return true;
        }
        let custom = self.patterns.iter().any(|p| {
            (is_dir || !p.dir_only) && matches(if p.has_slash { relative } else { name }, &p.text)
        });
        custom || !self.included(relative, is_dir)
    }

    /// Include rules drop files no pattern covers, and only the directories that provably hold none.
    fn included(&self, relative: &str, is_dir: bool) -> bool {
        if self.include.is_empty() {
            return true;
        }
        let parts: Vec<&str> = relative.split('/').collect();
        self.include.iter().any(|p| {
            let covered = (1..=parts.len()).any(|i| {
                let target = if p.has_slash {
                    parts[..i].join("/")
                } else {
                    parts[i - 1].to_string()
                };
                matches(&target, &p.text)
            });
            covered
                || (is_dir
                    && (!p.has_slash
                        || p.text.starts_with(&format!("{relative}/"))
                        || p.text.contains(['*', '?', '['])))
        })
    }
}

fn ignored_dir_name(name: &str) -> bool {
    let name = name.to_lowercase();
    name.starts_with('.')
        || IGNORED_DIRS.contains(&name.as_str())
        || name.ends_with(".egg-info")
        || name.ends_with("-venv")
        || name.ends_with("_venv")
        || name
            .strip_prefix("venv")
            .is_some_and(|rest| rest.chars().next().is_none_or(|c| !c.is_alphabetic()))
}

/// `fnmatch.fnmatchcase`: `*` and `?` also match `/`; an unclosed `[` is literal.
fn matches(text: &str, glob: &str) -> bool {
    let text: Vec<char> = text.chars().collect();
    let glob: Vec<char> = glob.chars().collect();
    let (mut t, mut g) = (0, 0);
    let mut star: Option<(usize, usize)> = None;
    while t < text.len() {
        let step = match glob.get(g) {
            Some('*') => {
                star = Some((g + 1, t));
                g += 1;
                continue;
            }
            Some('?') => Some(g + 1),
            Some('[') => match class(&glob, g, text[t]) {
                Some((hit, next)) => hit.then_some(next),
                None => (text[t] == '[').then_some(g + 1),
            },
            Some(c) => (*c == text[t]).then_some(g + 1),
            None => None,
        };
        match (step, star) {
            (Some(next), _) => {
                g = next;
                t += 1;
            }
            (None, Some((after, from))) => {
                g = after;
                t = from + 1;
                star = Some((after, from + 1));
            }
            (None, None) => return false,
        }
    }
    glob[g..].iter().all(|c| *c == '*')
}

/// The `[...]` starting at `open`: whether `c` is in it and where it ends; `None` when it never closes.
fn class(glob: &[char], open: usize, c: char) -> Option<(bool, usize)> {
    let mut i = open + 1;
    let negated = glob.get(i) == Some(&'!');
    i += usize::from(negated);
    let start = i;
    // A `]` right at the start is a member, not the end.
    i += usize::from(glob.get(i) == Some(&']'));
    while i < glob.len() && glob[i] != ']' {
        i += 1;
    }
    if i >= glob.len() {
        return None;
    }
    let body = &glob[start..i];
    let mut hit = false;
    let mut k = 0;
    while k < body.len() {
        if k + 2 < body.len() && body[k + 1] == '-' {
            hit |= body[k] <= c && c <= body[k + 2];
            k += 3;
        } else {
            hit |= body[k] == c;
            k += 1;
        }
    }
    Some((hit != negated, i + 1))
}

/// Walk `root`. `enabled = false` ignores nothing (`DOCKET_INGEST_IGNORE_ENABLED=false`).
pub fn discover(
    root: &Path,
    rules_json: Option<&str>,
    enabled: bool,
) -> Result<Discovery, BadRules> {
    let rules = if enabled {
        Rules::load(root, rules_json)?
    } else {
        Rules::default()
    };
    let mut found = Discovery::default();
    walk(root, "", &rules, enabled, &mut found);
    found.files.sort();
    Ok(found)
}

/// Names in `directory`, split into directories (links to them included) and the rest, each sorted.
fn entries(directory: &Path) -> (Vec<std::ffi::OsString>, Vec<std::ffi::OsString>) {
    let (mut dirs, mut files) = (Vec::new(), Vec::new());
    for entry in std::fs::read_dir(directory).into_iter().flatten().flatten() {
        if entry.path().is_dir() {
            dirs.push(entry.file_name());
        } else {
            files.push(entry.file_name());
        }
    }
    dirs.sort();
    files.sort();
    (dirs, files)
}

fn is_link(path: &Path) -> bool {
    path.symlink_metadata()
        .is_ok_and(|m| m.file_type().is_symlink())
}

fn walk(directory: &Path, prefix: &str, rules: &Rules, enabled: bool, found: &mut Discovery) {
    let (dirs, files) = entries(directory);
    let mut kept = Vec::new();
    for dir in dirs {
        let name = dir.to_string_lossy().into_owned();
        let relative = format!("{prefix}{name}");
        if enabled && rules.ignored(&relative, &name, true) {
            found.dirs_skipped += 1;
            found.files_skipped += count_discoverable(&directory.join(&dir));
        } else {
            kept.push((dir, relative));
        }
    }
    for file in files {
        let name = file.to_string_lossy().into_owned();
        let relative = format!("{prefix}{name}");
        let path = directory.join(&file);
        if !filecheck::discoverable(&name) {
            let suffix = filecheck::suffix(&name);
            if suffix.is_empty() || (enabled && rules.ignored(&relative, &name, false)) {
                continue;
            }
            if NAMED_UNSUPPORTED.contains(&suffix.as_str())
                && found.unsupported.len() < MAX_RECORDED
            {
                found.unsupported.push(path);
            } else {
                found.unsupported_other += 1;
            }
            continue;
        }
        if enabled && rules.ignored(&relative, &name, false) {
            found.files_skipped += 1;
            continue;
        }
        if !path.is_file() {
            continue;
        }
        // An unreadable file stays: the parser reports it by name.
        if filecheck::signature_contradicts(&path).unwrap_or(false) {
            found.invalid_skipped += 1;
            if found.invalid.len() < MAX_RECORDED {
                found.invalid.push(path);
            }
            continue;
        }
        found.files.push(path);
    }
    for (dir, relative) in kept {
        let path = directory.join(&dir);
        // Linked directories are listed but never entered.
        if !is_link(&path) {
            walk(&path, &format!("{relative}/"), rules, enabled, found);
        }
    }
}

fn count_discoverable(directory: &Path) -> usize {
    let (dirs, files) = entries(directory);
    let here = files
        .iter()
        .filter(|f| filecheck::discoverable(&f.to_string_lossy()))
        .count();
    let below: usize = dirs
        .iter()
        .map(|d| directory.join(d))
        .filter(|d| !is_link(d))
        .map(|d| count_discoverable(&d))
        .sum();
    here + below
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rules_that_cannot_be_read_stop_discovery() {
        let dir = tempfile::tempdir().unwrap();
        std::fs::write(dir.path().join("secret.txt"), "words").unwrap();
        assert_eq!(discover(dir.path(), None, true).unwrap().files.len(), 1);
        for stored in ["{", "[1]", r#"{"exclude": "secret.txt"}"#] {
            assert_eq!(
                discover(dir.path(), Some(stored), true).unwrap_err(),
                BadRules::Stored
            );
        }
        std::fs::write(dir.path().join(IGNORE_FILE), b"\xffsecret.txt\n").unwrap();
        assert_eq!(
            discover(dir.path(), None, true).unwrap_err(),
            BadRules::IgnoreFile
        );
        // With ignoring switched off the rules are not read at all.
        assert!(discover(dir.path(), None, false).is_ok());
    }

    #[test]
    fn globs_follow_fnmatch() {
        for (text, glob, expected) in [
            ("a/b/c.txt", "a*.txt", true),
            ("draft.txt", "dr?ft.*", true),
            ("b1", "b[0-9]", true),
            ("bx", "b[!0-9]", true),
            ("[x", "[x", true),
            ("]", "[]]", true),
            ("A.txt", "a.txt", false),
            ("abc", "a*b", false),
        ] {
            assert_eq!(matches(text, glob), expected, "{text} {glob}");
        }
    }

    #[test]
    fn virtualenv_like_names_are_ignored() {
        for name in [".git", "venv3", "my_venv", "Node_Modules", "x.egg-info"] {
            assert!(ignored_dir_name(name), "{name}");
        }
        for name in ["venvironment", "tests", "build", "docs"] {
            assert!(!ignored_dir_name(name), "{name}");
        }
    }
}
