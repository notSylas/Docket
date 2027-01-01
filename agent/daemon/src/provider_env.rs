//! The one configuration file, `<config>/docket/provider.env` (`<config>` is `$XDG_CONFIG_HOME` or `~/.config`):
//! `KEY=VALUE` lines, read as data and never executed. Only the names in [`ALLOWED`] are taken, and a variable already
//! set to something in the environment wins. `DOCKET_CONFIG_FILE` names another file; with `DOCKET_ISOLATED=1` no
//! other file is read.
//!
//! The service loads it once, before it starts any thread, so that everything in it and the worker it starts see the
//! same values.

use std::ffi::OsString;
use std::path::PathBuf;

/// The names the packaged launchers read, and those of the model settings.
const ALLOWED: [&str; 20] = [
    "OLLAMA_HOST",
    "DOCKET_INFERENCE_HOST",
    "DOCKET_INFERENCE_PROVIDER",
    "DOCKET_INFERENCE_AUTH_ENV",
    "DOCKET_INFERENCE_AUTH_FILE",
    "DOCKET_ALLOW_REMOTE_INFERENCE",
    "DOCKET_ALLOW_INSECURE_REMOTE_INFERENCE",
    "DOCKET_ALLOW_REMOTE_PLANNER",
    "DOCKET_GEN_MODEL",
    "DOCKET_EMBED_MODEL",
    "DOCKET_REASONING",
    "DOCKET_QUERY_EXECUTION",
    "DOCKET_WORKER_LIFECYCLE",
    "DOCKET_KERNEL_MODEL",
    "DOCKET_KERNEL_MODEL_ADDR",
    "DOCKET_KERNEL_EMBED",
    "DOCKET_KERNEL_PAGEREAD",
    "DOCKET_PROFILE",
    "DOCKET_ENCRYPT",
    "DOCKET_MODEL_KEEP_ALIVE",
];

fn path(var: &impl Fn(&str) -> Option<OsString>) -> Option<PathBuf> {
    let set = |name: &str| var(name).filter(|v| !v.is_empty()).map(PathBuf::from);
    if let Some(named) = set("DOCKET_CONFIG_FILE") {
        return Some(named);
    }
    if var("DOCKET_ISOLATED").is_some_and(|v| v == "1") {
        return None;
    }
    Some(docket_platform::places::config_dir(var)?.join("provider.env"))
}

/// The settings of the file that the environment does not already hold. A later line wins over an earlier one.
fn pending(text: &str, var: &impl Fn(&str) -> Option<OsString>) -> Vec<(&'static str, String)> {
    let mut found: Vec<(&'static str, String)> = Vec::new();
    for line in text.lines() {
        let Some((name, value)) = line.split_once('=') else {
            continue;
        };
        let Some(name) = ALLOWED.iter().find(|a| **a == name.trim()) else {
            continue;
        };
        let value = value.trim();
        let value = value.strip_prefix('"').unwrap_or(value);
        let value = value.strip_suffix('"').unwrap_or(value);
        if value.contains('\0') || var(name).is_some_and(|v| !v.is_empty()) {
            continue;
        }
        found.retain(|(n, _)| n != name);
        if !value.is_empty() {
            found.push((name, value.to_string()));
        }
    }
    found
}

/// Put the file's settings into the environment. Call only while this process has a single thread.
pub fn load() {
    let var = |name: &str| std::env::var_os(name);
    let Some(file) = path(&var) else { return };
    // No file is the usual case; one that cannot be read leaves the defaults, which are the careful ones.
    let text = match std::fs::read_to_string(&file) {
        Ok(text) => text,
        Err(e) => {
            if e.kind() != std::io::ErrorKind::NotFound {
                eprintln!("docketd: the settings file could not be read: {}", e.kind());
            }
            return;
        }
    };
    for (name, value) in pending(&text, &var) {
        std::env::set_var(name, value);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn env<'a>(pairs: &'a [(&'a str, &'a str)]) -> impl Fn(&str) -> Option<OsString> + 'a {
        move |name| {
            pairs
                .iter()
                .find(|(n, _)| *n == name)
                .map(|(_, v)| OsString::from(v))
        }
    }

    #[test]
    fn only_allowed_names_are_read_and_the_environment_wins() {
        let text =
            "# a comment\nDOCKET_GEN_MODEL=\"m:1\"\nOLLAMA_HOST=http://127.0.0.1:1\nPATH=/x\n\
                    LD_PRELOAD=/x.so\nDOCKET_REASONING=$(touch /x)\nDOCKET_EMBED_MODEL=\n";
        let got = pending(text, &env(&[("OLLAMA_HOST", "http://127.0.0.1:2")]));
        assert_eq!(
            got,
            [
                ("DOCKET_GEN_MODEL", "m:1".to_string()),
                ("DOCKET_REASONING", "$(touch /x)".to_string())
            ]
        );
        // Set but empty in the environment does not count.
        assert_eq!(
            pending("OLLAMA_HOST=a", &env(&[("OLLAMA_HOST", "")])).len(),
            1
        );
    }

    #[test]
    fn an_isolated_run_reads_no_file_it_was_not_given() {
        let home = [("HOME", "/h"), ("DOCKET_ISOLATED", "1")];
        assert_eq!(path(&env(&home)), None);
        let named = [("DOCKET_ISOLATED", "1"), ("DOCKET_CONFIG_FILE", "/t/p.env")];
        assert_eq!(path(&env(&named)), Some("/t/p.env".into()));
        // The default locations of the other systems are tested where they are defined.
        #[cfg(target_os = "linux")]
        assert_eq!(
            path(&env(&[("HOME", "/h")])),
            Some("/h/.config/docket/provider.env".into())
        );
        #[cfg(target_os = "linux")]
        assert_eq!(
            path(&env(&[("HOME", "/h"), ("XDG_CONFIG_HOME", "/c")])),
            Some("/c/docket/provider.env".into())
        );
    }
}
