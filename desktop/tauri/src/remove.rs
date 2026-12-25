//! Removing a document from the library. The page names only a document id; the confirmation is native and shows the name
//! the service holds, so nothing drawn in the web view can remove a document by itself. Files on disk are never deleted.
use crate::daemon;
use gtk::prelude::*;
use serde_json::{json, Value};
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc;
use std::time::Duration;

/// One confirmation at a time.
static ASKING: AtomicBool = AtomicBool::new(false);
/// Longer than the daemon waits for the running question and for the removal itself.
const REMOVAL: Duration = Duration::from_secs(150);

/// The listed name of one document.
fn name_of(list: &Value, id: &str) -> Option<String> {
    let found = list["documents"].as_array()?.iter().find(|d| d["document_id"] == id)?;
    found["name"].as_str().map(String::from)
}

fn ask(parent: Option<&gtk::ApplicationWindow>, name: &str, answer: mpsc::Sender<bool>) {
    let dialog = gtk::MessageDialog::new(parent, gtk::DialogFlags::MODAL, gtk::MessageType::Question, gtk::ButtonsType::None, "Remove this document from Kivon?");
    // Plain text: a file name is never read as markup.
    dialog.set_secondary_text(Some(&format!(
        "{name}\n\nKivon forgets what it indexed, and answers that cited it are withdrawn. Your file is not deleted."
    )));
    dialog.add_button("Keep it", gtk::ResponseType::Cancel);
    dialog.add_button("Remove", gtk::ResponseType::Accept);
    dialog.set_default_response(gtk::ResponseType::Cancel);
    dialog.connect_response(move |d, response| {
        let _ = answer.send(response == gtk::ResponseType::Accept);
        // SAFETY: the dialog is owned here and used no further.
        unsafe { d.destroy() };
    });
    dialog.show_all();
    #[cfg(feature = "shots")]
    crate::shots::dialog(dialog.upcast_ref());
}

fn run(handle: &tauri::AppHandle, socket: &Path, id: String) -> Result<Value, String> {
    use tauri::Manager;
    let list = daemon::call(socket, "GET", &format!("/v1/documents?ids={id}&limit=1"), None)?;
    let name = name_of(&list, &id).ok_or("That document is no longer in the library.")?;
    let (tx, rx) = mpsc::channel();
    let open = handle.clone();
    handle
        .run_on_main_thread(move || ask(open.get_webview_window("main").and_then(|w| w.gtk_window().ok()).as_ref(), &name, tx))
        .map_err(|_| "The confirmation could not be opened.".to_string())?;
    if !rx.recv().unwrap_or(false) {
        return Ok(json!({"removed": false}));
    }
    daemon::call_within(socket, "POST", "/v1/documents/remove", Some(&json!({"document_id": id})), REMOVAL)?;
    Ok(json!({"removed": true}))
}

#[tauri::command]
pub async fn document_remove(handle: tauri::AppHandle, app: tauri::State<'_, crate::App>, id: String) -> Result<Value, String> {
    let id = daemon::id(&id)?.to_string();
    if ASKING.swap(true, Ordering::SeqCst) {
        return Err("A removal is already being confirmed.".into());
    }
    let socket = app.socket.clone();
    let out = crate::work(move || run(&handle, &socket, id)).await;
    ASKING.store(false, Ordering::SeqCst);
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_name_shown_is_the_listed_one_and_an_unknown_document_is_not_offered() {
        let list = json!({"documents": [{"document_id": "d1", "name": "a.pdf"}], "total": 1});
        assert_eq!(name_of(&list, "d1").as_deref(), Some("a.pdf"));
        assert_eq!(name_of(&list, "d2"), None);
        assert_eq!(name_of(&json!({}), "d1"), None);
    }
}
