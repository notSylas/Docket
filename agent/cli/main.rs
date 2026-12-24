//! `docket-cli`: the terminal client of the service and the launcher's helper. It talks to `docketd` over its Unix socket.
//!
//!     docket-cli chat --socket PATH                  interactive: /new, /why, /quit; Ctrl-C cancels the question in progress
//!     docket-cli chat --socket PATH "q1" "q2" ...    one conversation, then exit
//!     docket-cli chat --socket PATH --json "q" ...   the same, one JSON reply per line
//!     docket-cli status --socket PATH                the service's capabilities
//!     docket-cli import --socket PATH FOLDER ...     import what the library does not already hold by name
//!     docket-cli config --socket PATH [--all]        the running service's effective configuration (read only)
//!     docket-cli env SETTINGS.json                   the settings file as `export DOCKET_...` lines

mod render;
mod service;
mod settings;

use std::process::ExitCode;

const USAGE: &str = "usage: docket-cli chat|status|import|config --socket PATH [...]\n       docket-cli env SETTINGS.json";

fn main() -> ExitCode {
    let mut args = std::env::args().skip(1);
    let command = args.next().unwrap_or_default();
    let (mut socket, mut json, mut all, mut rest) = (None, false, false, Vec::new());
    while let Some(arg) = args.next() {
        match arg.as_str() {
            "--socket" => socket = args.next(),
            "--json" => json = true,
            "--all" => all = true,
            _ => rest.push(arg),
        }
    }
    let outcome = match (command.as_str(), socket) {
        ("env", _) => match rest.first() {
            Some(file) => settings::exports(file).map(|text| print!("{text}")),
            None => Err(USAGE.into()),
        },
        ("chat", Some(s)) => service::chat(s.as_ref(), &rest, json),
        ("status", Some(s)) => service::status(s.as_ref()),
        ("import", Some(s)) if !rest.is_empty() => service::import(s.as_ref(), &rest),
        ("config", Some(s)) => service::config(s.as_ref(), all),
        _ => Err(USAGE.into()),
    };
    match outcome {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("docket-cli: {e}");
            ExitCode::FAILURE
        }
    }
}
