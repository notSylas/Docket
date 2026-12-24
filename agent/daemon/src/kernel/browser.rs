//! A bounded browser demonstration over pages this module writes itself from the simulated mailbox. A headless browser
//! with a fresh, throwaway profile loads a local file and returns its DOM; no profile, cookie, login or network of the
//! user's is involved, and only files under the view directory can be opened.

use super::mail::{person, Thread};
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::time::Duration;

#[derive(Debug, Clone)]
pub struct Browser {
    pub program: PathBuf,
}

fn escape(s: &str) -> String {
    s.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
}

const HEAD: &str = "<!doctype html><meta charset=\"utf-8\"><meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'\">";

/// The inbox page and one page per thread. Message text is escaped: it is content, not markup.
pub fn write_pages(dir: &Path, threads: &[Thread]) -> std::io::Result<PathBuf> {
    std::fs::create_dir_all(dir)?;
    let mut inbox = format!("{HEAD}<title>Simulated mailbox</title><ul>");
    for (i, t) in threads.iter().enumerate() {
        inbox.push_str(&format!(
            "<li><a data-thread=\"{}\" href=\"thread-{i}.html\">{}</a></li>",
            escape(&t.key()),
            escape(t.subject())
        ));
        let mut page = format!(
            "{HEAD}<title>{}</title><h1 data-thread=\"{}\">{}</h1>",
            escape(t.subject()),
            escape(&t.key()),
            escape(t.subject())
        );
        for m in &t.messages {
            page.push_str(&format!(
                "<article data-message=\"{}\"><h2>{} — {}</h2><p>{}</p></article>",
                escape(&m.id),
                escape(person(&m.from)),
                escape(&m.date),
                escape(&m.body)
            ));
        }
        std::fs::write(dir.join(format!("thread-{i}.html")), page)?;
    }
    inbox.push_str("</ul>");
    let path = dir.join("inbox.html");
    std::fs::write(&path, inbox)?;
    Ok(path)
}

/// The `href` of the inbox link for this thread, only if it is a plain page name in the same directory.
pub fn link_for(dom: &str, key: &str) -> Option<String> {
    let at = dom.find(&format!("data-thread=\"{}\"", escape(key)))?;
    let href = dom[at..].split("href=\"").nth(1)?.split('"').next()?;
    (href.starts_with("thread-")
        && href.ends_with(".html")
        && href[7..href.len() - 5].bytes().all(|b| b.is_ascii_digit()))
    .then(|| href.to_string())
}

impl Browser {
    /// Load one local page and return its DOM. Dropping the future kills the browser.
    pub async fn dom(&self, page: &Path, profile: &Path) -> Result<String, &'static str> {
        let child = tokio::process::Command::new(&self.program)
            .args([
                "--headless=new",
                "--disable-gpu",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-background-networking",
                "--disable-component-update",
                "--disable-sync",
                "--disable-extensions",
                "--host-resolver-rules=MAP * ~NOTFOUND",
                "--dump-dom",
            ])
            .arg(format!("--user-data-dir={}", profile.display()))
            .arg(format!("file://{}", page.display()))
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .kill_on_drop(true)
            .spawn()
            .map_err(|_| "the browser could not be started")?;
        let out = tokio::time::timeout(Duration::from_secs(20), child.wait_with_output())
            .await
            .map_err(|_| "the page did not load in time")?
            .map_err(|_| "the browser failed")?;
        let text = String::from_utf8_lossy(&out.stdout).into_owned();
        if !out.status.success() || text.is_empty() {
            Err("the page could not be read")
        } else {
            Ok(text)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_a_sibling_thread_page_is_followed() {
        let dom = "<a data-thread=\"mail:work:t1\" href=\"thread-3.html\">x</a><a data-thread=\"mail:work:t2\" href=\"https://evil.example/\">y</a>";
        assert_eq!(
            link_for(dom, "mail:work:t1").as_deref(),
            Some("thread-3.html")
        );
        assert_eq!(link_for(dom, "mail:work:t2"), None);
        assert_eq!(link_for(dom, "mail:work:t9"), None);
    }
}
