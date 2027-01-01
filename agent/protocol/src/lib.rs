//! Wire types shared by `docketd` and `docket-app`.
//!
//! Two protocols live here:
//! * `rpc`: JSON-RPC 2.0, one JSON object per line, between `docketd` and the
//!   Python worker (`docket worker`).
//! * `api`: the local HTTP/JSON API served by `docketd` on a Unix socket.
//!
//! `client` is a tiny blocking HTTP-over-Unix-socket client used by the GUI
//! and by tests, so neither needs an HTTP client dependency.

pub mod api;
pub mod client;
pub mod documents;
pub mod evidence;
pub mod import;
pub mod lifecycle;
pub mod rpc;
pub mod status;
pub mod task;
pub mod turn;

/// A configured helper command as program and arguments. A JSON array keeps paths with spaces whole (as under Windows'
/// user folders or macOS' Application Support); anything else is split on whitespace, as before.
pub fn split_command(command: &str) -> Vec<String> {
    if command.trim_start().starts_with('[') {
        if let Ok(words) = serde_json::from_str(command) {
            return words;
        }
    }
    command.split_whitespace().map(String::from).collect()
}
