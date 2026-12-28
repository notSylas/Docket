// Application commands are allowed to every window unless listed here; see capabilities/main.json.
const COMMANDS: &[&str] = &[
    "status", "conversations", "conversation_open", "conversation_read", "conversation_new", "conversation_delete", "conversation_scope", "ask", "cancel", "evidence",
    "documents", "activity", "work_cancel", "notice_dismiss", "action_reject", "action_review", "consent_review", "consent_discard",
    "endpoint", "endpoint_save", "lookup", "models", "model_save", "restart",
    "document_remove", "import_choose", "import_folder", "drop_watch", "library_info", "library_open", "shell_settings", "shell_settings_save", "import_status", "import_cancel", "voice_state", "voice_command", "readiness",
    "mail_status", "mail_connect", "mail_cancel", "mail_disconnect",
    "voice_diagnose", "voice_devices_save", "voice_scope", "voice_start", "voice_stop", "voice_test", "voice_test_stop",
    #[cfg(feature = "shots")]
    "shot",
];

fn main() {
    let manifest = tauri_build::AppManifest::new().commands(COMMANDS);
    tauri_build::try_build(tauri_build::Attributes::new().app_manifest(manifest)).expect("tauri build");
}
