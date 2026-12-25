//! One window per assistant. Starting it again shows the window that is already there (it may be hidden in the tray)
//! instead of opening a second one. `--show` asks for just that; `--talk` also starts listening, so a desktop shortcut
//! can be bound to it. The other window is reached over a socket beside the service's own, in its owner-only folder;
//! nothing said over it approves, reads or changes anything.
//!
//! The one exception to handing over: a window the service has just started holds the approval channel, and the service
//! starts one only when it has no other. A window already there can then approve nothing, so it is asked to leave.
use crate::{approval, background, voice, App};
use std::io::{Read, Write};
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::{Path, PathBuf};
use std::time::Duration;
use tauri::Manager;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Ask {
    Show,
    Talk,
    Replace,
}

impl Ask {
    fn word(self) -> &'static str {
        match self {
            Ask::Show => "show",
            Ask::Talk => "talk",
            Ask::Replace => "replace",
        }
    }

    fn read(text: &str) -> Option<Ask> {
        [Ask::Show, Ask::Talk, Ask::Replace].into_iter().find(|a| a.word() == text.trim_end())
    }
}

pub fn path(service: &Path) -> PathBuf {
    service.with_file_name("kivon-window.sock")
}

pub enum Claim {
    /// This is the window; listen here for later launches (not possible if there is no place for the socket).
    Mine(Option<UnixListener>),
    /// Another window was told what was wanted; this launch is over.
    Handed,
}

/// `approving`: this launch holds the approval channel.
pub fn claim(at: &Path, approving: bool, wanted: Ask) -> Claim {
    if let Ok(mut other) = UnixStream::connect(at) {
        let ask = if approving { Ask::Replace } else { wanted };
        let told = writeln!(other, "{}", ask.word()).is_ok();
        if !approving && told {
            return Claim::Handed;
        }
        // Wait for it to leave, which closes the connection; after a moment this window takes the place regardless.
        let _ = other.set_read_timeout(Some(Duration::from_secs(8)));
        let _ = other.read(&mut [0u8; 1]);
    }
    // Nobody answers, so a socket left there is a dead one.
    if std::fs::symlink_metadata(at).is_ok_and(|m| std::os::unix::fs::FileTypeExt::is_socket(&m.file_type())) {
        let _ = std::fs::remove_file(at);
    }
    Claim::Mine(UnixListener::bind(at).ok())
}

/// What this launch asks of a window already open, and whether to start listening once its own window is up.
pub fn wanted() -> Ask {
    if std::env::args().skip(1).any(|a| a == "--talk") { Ask::Talk } else { Ask::Show }
}

/// Called before anything else is set up: ends this process if a window that can stay is already open.
pub fn hand_over(service: &Path) -> Option<UnixListener> {
    match claim(&path(service), approval::available(), wanted()) {
        Claim::Mine(listener) => listener,
        Claim::Handed => std::process::exit(0),
    }
}

pub fn listen(handle: tauri::AppHandle, listener: UnixListener) {
    std::thread::spawn(move || {
        // Kept open until this process ends, so that the replacing window knows when it has gone.
        let mut leaving = Vec::new();
        for mut stream in listener.incoming().flatten() {
            let _ = stream.set_read_timeout(Some(Duration::from_secs(1)));
            let mut text = [0u8; 16];
            let n = stream.read(&mut text).unwrap_or(0);
            match std::str::from_utf8(&text[..n]).ok().and_then(Ask::read) {
                Some(Ask::Show) => background::show(&handle),
                Some(Ask::Talk) => {
                    background::show(&handle);
                    voice::talk(handle.state::<App>().socket.clone());
                }
                Some(Ask::Replace) => {
                    leaving.push(stream);
                    background::quit(&handle);
                }
                None => {}
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    fn said(listener: &UnixListener) -> Option<Ask> {
        let (mut stream, _) = listener.accept().unwrap();
        let mut text = [0u8; 16];
        let n = stream.read(&mut text).unwrap();
        Ask::read(std::str::from_utf8(&text[..n]).unwrap())
    }

    #[test]
    fn a_second_launch_shows_the_first_window_unless_it_holds_the_approval_channel() {
        let dir = std::env::temp_dir().join(format!("kivon-single-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let at = path(&dir.join("d.sock"));
        let _ = std::fs::remove_file(&at);
        let Claim::Mine(Some(first)) = claim(&at, false, Ask::Show) else { panic!("the first launch is the window") };
        assert!(matches!(claim(&at, false, Ask::Talk), Claim::Handed));
        assert_eq!(said(&first), Some(Ask::Talk));
        let old = std::thread::spawn(move || said(&first)); // hearing it, the old window goes
        assert!(matches!(claim(&at, true, Ask::Show), Claim::Mine(Some(_))));
        assert_eq!(old.join().unwrap(), Some(Ask::Replace));
        // A socket nobody listens on any more is taken over.
        assert!(matches!(claim(&at, false, Ask::Show), Claim::Mine(Some(_))));
        assert_eq!(Ask::read("approve a1"), None);
        let _ = std::fs::remove_dir_all(&dir);
    }
}
