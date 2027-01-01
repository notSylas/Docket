//! Path handling that matches `os.path` in the Python rules for documents and folder scopes.

use std::path::{Path, PathBuf};

/// `os.path.normpath` for POSIX paths.
pub(crate) fn normpath(path: &str) -> String {
    let absolute = path.starts_with('/');
    let mut parts: Vec<&str> = Vec::new();
    for part in path.split('/') {
        match part {
            "" | "." => {}
            ".." if parts.last().is_some_and(|p| *p != "..") => {
                parts.pop();
            }
            ".." if absolute => {}
            _ => parts.push(part),
        }
    }
    let joined = parts.join("/");
    match (absolute, joined.is_empty()) {
        (true, _) => format!("/{joined}"),
        (false, true) => ".".to_string(),
        (false, false) => joined,
    }
}

/// `Path(path).name`.
pub(crate) fn file_name(path: &str) -> String {
    Path::new(path)
        .file_name()
        .map(|n| n.to_string_lossy().into_owned())
        .unwrap_or_default()
}

fn expand_user(path: &str) -> String {
    let home = docket_platform::places::home(&|name| std::env::var_os(name));
    match (path.strip_prefix('~'), home) {
        (Some(rest), Some(home))
            if rest.is_empty()
                || rest.starts_with('/')
                || rest.starts_with(std::path::MAIN_SEPARATOR) =>
        {
            format!("{}{rest}", home.display())
        }
        _ => path.to_string(),
    }
}

/// `abspath(expanduser(path))`, the form folder containment compares.
pub(crate) fn absolute(path: &str) -> String {
    let expanded = expand_user(path);
    if expanded.starts_with('/') {
        return normpath(&expanded);
    }
    let cwd = std::env::current_dir().unwrap_or_else(|_| PathBuf::from("/"));
    normpath(&format!("{}/{expanded}", cwd.display()))
}

/// `realpath`: symlinks of the longest existing prefix resolved, the rest kept.
pub(crate) fn real(path: &str) -> String {
    let full = absolute(path);
    let mut head = PathBuf::from(&full);
    let mut tail: Vec<std::ffi::OsString> = Vec::new();
    loop {
        if let Ok(mut resolved) = head.canonicalize() {
            resolved.extend(tail.iter().rev());
            return resolved.to_string_lossy().into_owned();
        }
        match (
            head.file_name().map(ToOwned::to_owned),
            head.parent().map(Path::to_path_buf),
        ) {
            (Some(name), Some(parent)) => {
                tail.push(name);
                head = parent;
            }
            _ => return full,
        }
    }
}

/// The folder as typed and with symlinks resolved, so either spelling matches the stored paths.
pub(crate) fn folder_spellings(folder: &str) -> Vec<String> {
    let typed = absolute(folder);
    let resolved = real(folder);
    if resolved == typed {
        vec![typed]
    } else {
        vec![typed, resolved]
    }
}

/// Component-wise containment: `/a/docs` holds `/a/docs/x`, never `/a/docs2/x`.
pub(crate) fn inside(file: &str, folder: &str) -> bool {
    Path::new(&absolute(file)).starts_with(folder)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn normalizes_like_python() {
        assert_eq!(normpath("/a//b/./c/../d/"), "/a/b/d");
        assert_eq!(normpath("a/../../b"), "../b");
        assert_eq!(normpath("/.."), "/");
        assert_eq!(normpath(""), ".");
    }

    #[test]
    fn folder_containment_is_by_component() {
        assert!(inside("/a/docs/x.pdf", "/a/docs"));
        assert!(inside("/a/docs", "/a/docs"));
        assert!(!inside("/a/docs2/x.pdf", "/a/docs"));
    }
}
