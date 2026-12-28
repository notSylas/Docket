//! Gmail, as the service holds it. The sign-in happens in the person's own browser: the service gives an address, this
//! process opens it only if it is Google's sign-in page, and the web page is never handed the address or a way to open one.
use crate::{daemon, App};
use serde_json::Value;
use std::path::Path;

const CONSENT: &str = "https://accounts.google.com/";

/// Only Google's sign-in page, as one plain argument: no spaces or control characters.
fn consent_url(value: &str) -> Option<&str> {
    (value.starts_with(CONSENT) && value.len() <= 4096 && value.chars().all(|c| c.is_ascii_graphic())).then_some(value)
}

fn open(url: &str) -> Result<(), String> {
    let program = ["/usr/bin/xdg-open", "/bin/xdg-open"].into_iter().find(|p| Path::new(p).is_file()).ok_or("This computer has no program to open a browser with.")?;
    let mut child = std::process::Command::new(program).arg(url).spawn().map_err(|_| "The browser could not be opened.".to_string())?;
    std::thread::spawn(move || child.wait());
    Ok(())
}

#[tauri::command]
pub async fn mail_status(app: tauri::State<'_, App>) -> Result<Value, String> {
    crate::request(app, "GET", "/v1/kernel/mail".into(), None).await
}

#[tauri::command]
pub async fn mail_connect(app: tauri::State<'_, App>) -> Result<(), String> {
    let answer = crate::request(app, "POST", "/v1/kernel/mail/connect".into(), None).await?;
    let url = answer["open"].as_str().and_then(consent_url).ok_or("The service did not give a Google sign-in address, so nothing was opened.")?;
    open(url)
}

/// Stops the sign-in open in the browser; a connected or saved account is not touched.
#[tauri::command]
pub async fn mail_cancel(app: tauri::State<'_, App>) -> Result<Value, String> {
    crate::request(app, "POST", "/v1/kernel/mail/cancel".into(), None).await
}

#[tauri::command]
pub async fn mail_disconnect(app: tauri::State<'_, App>) -> Result<Value, String> {
    let socket = app.socket.clone();
    // Withdrawing access asks Google, which can take longer than a local request.
    crate::work(move || daemon::call_within(&socket, "POST", "/v1/kernel/mail/disconnect", None, std::time::Duration::from_secs(60))).await
}

#[cfg(test)]
mod tests {
    use super::consent_url;

    #[test]
    fn only_googles_sign_in_page_is_opened() {
        assert!(consent_url("https://accounts.google.com/o/oauth2/v2/auth?client_id=a&state=b").is_some());
        for bad in [
            "http://accounts.google.com/x", "https://accounts.google.com.evil.test/x", "https://accounts.google.com@evil.test/",
            "https://evil.test/?https://accounts.google.com/", "file:///etc/passwd", "https://accounts.google.com/a b", "https://accounts.google.com/\nx", "",
        ] {
            assert!(consent_url(bad).is_none(), "{bad}");
        }
    }
}
