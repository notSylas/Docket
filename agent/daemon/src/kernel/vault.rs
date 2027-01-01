//! Optional encryption of the records the kernel keeps: conversations, memory, reminders, tasks and action records.
//! AES-256-GCM from `ring`, with a fresh random nonce for each write and the key handed in by a command (the desktop
//! keyring in the product). It protects those files against another account, a copied disk or a copied folder. It does
//! not protect against a program running as the same user, which can ask for the key too, and it does not cover the
//! document library, pictures of test applications or the service's memory while it runs.

use docket_platform::fsx::Private;
use ring::aead::{Aad, LessSafeKey, Nonce, UnboundKey, AES_256_GCM, NONCE_LEN};
use ring::rand::{SecureRandom, SystemRandom};
use std::io::{Error, ErrorKind, Write};
use std::path::Path;
use std::sync::Arc;

const MAGIC: &[u8] = b"DKV1";
/// Written when encryption is first used, so that the data is never later opened without a key, or with another one.
const CHECK: &str = "vault.check";
/// The folders under the kernel directory whose `.json` files are sealed.
const SEALED: [&str; 7] = [
    "conversations",
    "memory",
    "memory/records",
    "schedule/jobs",
    "schedule/notices",
    "work",
    "actions",
];

#[derive(Clone, Default)]
pub struct Vault(Option<Arc<LessSafeKey>>);

fn bad(why: &str) -> Error {
    Error::new(ErrorKind::InvalidData, why.to_string())
}

fn key_from_hex(hex: &str) -> std::io::Result<Vault> {
    let hex = hex.trim();
    if hex.len() != 64 || !hex.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err(bad("the key command did not print a 256-bit key"));
    }
    let bytes: Vec<u8> = (0..32)
        .map(|i| u8::from_str_radix(&hex[i * 2..i * 2 + 2], 16).unwrap_or(0))
        .collect();
    let key = UnboundKey::new(&AES_256_GCM, &bytes).map_err(|_| bad("the key is not usable"))?;
    Ok(Vault(Some(Arc::new(LessSafeKey::new(key)))))
}

pub fn write_private(path: &Path, bytes: &[u8]) -> std::io::Result<()> {
    let tmp = path.with_extension("tmp");
    let mut f = std::fs::OpenOptions::new()
        .create(true)
        .write(true)
        .truncate(true)
        .private_mode(0o600)
        .open(&tmp)?;
    f.write_all(bytes)?;
    f.sync_all()?;
    std::fs::rename(&tmp, path)?;
    // The rename itself has to survive a crash before anything is done on the strength of it.
    docket_platform::fsx::sync_dir(path.parent().unwrap_or(Path::new(".")))
}

impl Vault {
    /// Open the records under `dir`. With a command, its output is the key and records not yet sealed are sealed now.
    /// Without one, a directory that has been encrypted is refused rather than half read.
    pub fn open(dir: &Path, key_cmd: Option<&str>) -> std::io::Result<Self> {
        let check = dir.join(CHECK);
        let Some(cmd) = key_cmd else {
            if check.exists() {
                return Err(bad(
                    "this data is encrypted: start Docket with encryption on",
                ));
            }
            return Ok(Self::default());
        };
        let mut words = docket_proto::split_command(cmd).into_iter();
        let program = words
            .next()
            .ok_or_else(|| bad("the key command is empty"))?;
        let out = std::process::Command::new(program)
            .args(words)
            .stderr(std::process::Stdio::inherit())
            .output()?;
        if !out.status.success() {
            return Err(bad("the key could not be read, so the data stays closed"));
        }
        let vault = key_from_hex(&String::from_utf8_lossy(&out.stdout))?;
        std::fs::create_dir_all(dir)?;
        match std::fs::read(&check) {
            Ok(held) => {
                vault
                    .unseal(held)
                    .map_err(|_| bad("this is not the key the data was encrypted with"))?;
            }
            Err(e) if e.kind() == ErrorKind::NotFound => {
                write_private(&check, &vault.seal(b"docket")?)?
            }
            Err(e) => return Err(e),
        }
        // Everything is sealed before anything is read; a folder that cannot be listed stops the start.
        let mut paths = vec![dir.join("pending.json")];
        for sub in SEALED {
            let entries = match std::fs::read_dir(dir.join(sub)) {
                Ok(entries) => entries,
                Err(e) if e.kind() == ErrorKind::NotFound => continue,
                Err(e) => return Err(e),
            };
            for entry in entries {
                paths.push(entry?.path());
            }
        }
        for path in paths
            .into_iter()
            .filter(|p| p.extension().is_some_and(|x| x == "json") && p.is_file())
        {
            let held = std::fs::read(&path)?;
            if !held.starts_with(MAGIC) {
                write_private(&path, &vault.seal(&held)?)?;
            }
        }
        Ok(vault)
    }

    pub fn on(&self) -> bool {
        self.0.is_some()
    }

    pub fn seal(&self, plain: &[u8]) -> std::io::Result<Vec<u8>> {
        let Some(key) = &self.0 else {
            return Ok(plain.to_vec());
        };
        let mut nonce = [0u8; NONCE_LEN];
        SystemRandom::new()
            .fill(&mut nonce)
            .map_err(|_| bad("no randomness"))?;
        let mut body = plain.to_vec();
        key.seal_in_place_append_tag(
            Nonce::assume_unique_for_key(nonce),
            Aad::from(MAGIC),
            &mut body,
        )
        .map_err(|_| bad("it could not be sealed"))?;
        Ok([MAGIC, &nonce, &body].concat())
    }

    /// Without a key the records are plain. With one, everything was sealed at the start, so a plain record now was put
    /// there by something else and is refused.
    pub fn unseal(&self, held: Vec<u8>) -> std::io::Result<Vec<u8>> {
        if !held.starts_with(MAGIC) {
            return if self.0.is_some() {
                Err(bad("not sealed, in a store that is encrypted"))
            } else {
                Ok(held)
            };
        }
        let key = self
            .0
            .as_ref()
            .ok_or_else(|| bad("sealed, and there is no key"))?;
        let rest = &held[MAGIC.len()..];
        if rest.len() < NONCE_LEN {
            return Err(bad("damaged"));
        }
        let (nonce, body) = rest.split_at(NONCE_LEN);
        let mut body = body.to_vec();
        let nonce = Nonce::try_assume_unique_for_key(nonce).map_err(|_| bad("damaged"))?;
        let plain = key
            .open_in_place(nonce, Aad::from(MAGIC), &mut body)
            .map_err(|_| bad("damaged, or sealed with another key"))?
            .len();
        body.truncate(plain);
        Ok(body)
    }

    pub fn read(&self, path: &Path) -> std::io::Result<Vec<u8>> {
        self.unseal(std::fs::read(path)?)
    }

    pub fn write(&self, path: &Path, plain: &[u8]) -> std::io::Result<()> {
        write_private(path, &self.seal(plain)?)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn records_are_sealed_and_nothing_opens_them_without_the_key() {
        let dir = tempfile::tempdir().unwrap();
        std::fs::create_dir_all(dir.path().join("memory/records")).unwrap();
        let old = dir.path().join("memory/records/m1.json");
        std::fs::write(&old, "the Atlas deadline is Friday").unwrap();
        let key = dir.path().join("key");
        std::fs::write(&key, "11".repeat(32)).unwrap();
        let cat = if cfg!(windows) { "cmd /c type" } else { "cat" };
        let cmd = format!("{cat} {}", key.display());
        let v = Vault::open(dir.path(), Some(&cmd)).unwrap();
        // What was there is sealed, and reads back.
        let held = std::fs::read(&old).unwrap();
        assert!(held.starts_with(MAGIC) && !held.windows(5).any(|w| w == b"Atlas"));
        assert_eq!(v.read(&old).unwrap(), b"the Atlas deadline is Friday");
        // A plain file slipped in afterwards is not taken for a record.
        let slipped = dir.path().join("memory/records/m2.json");
        std::fs::write(&slipped, "planted").unwrap();
        assert!(v.read(&slipped).is_err());
        // Two writes of the same words differ.
        assert_ne!(v.seal(b"same").unwrap(), v.seal(b"same").unwrap());
        // A changed byte is noticed.
        let mut bent = held.clone();
        *bent.last_mut().unwrap() ^= 1;
        assert!(v.unseal(bent).is_err());
        assert!(Vault::open(dir.path(), None).is_err());
        std::fs::write(&key, "22".repeat(32)).unwrap();
        assert!(Vault::open(dir.path(), Some(&cmd)).is_err());
        assert!(Vault::open(dir.path(), Some("false")).is_err());
    }
}
