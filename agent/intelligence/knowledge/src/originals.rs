//! What storage knows about a cited version beyond its text: whether the original file is still the indexed one (port of
//! `query/original_notes.py` over `evidence/originals.py`) and which of two versions is recorded as the newer.
//!
//! Both only add a caveat or withhold a claim, so a value that cannot be read is left out, never guessed. The callers pass
//! versions that are already authorized; nothing here widens that set.

use std::io::Read;
use std::path::Path;
use std::time::UNIX_EPOCH;

use docket_core::query::VersionRecord;
use rusqlite::{Connection, OptionalExtension};
use sha2::{Digest, Sha256};

use crate::storage::{storage, Result};

const CHANGED: &str = "This file has changed since it was indexed. The passage shown is from the indexed version, not \
the file as it is now.";

struct Original {
    content_hash: String,
    path: Option<String>,
    size: Option<i64>,
    mtime: Option<f64>,
}

fn sha256(path: &Path) -> std::io::Result<String> {
    let mut file = std::fs::File::open(path)?;
    let mut digest = Sha256::new();
    let mut block = vec![0u8; 1 << 16];
    loop {
        let read = file.read(&mut block)?;
        if read == 0 {
            break;
        }
        digest.update(&block[..read]);
    }
    Ok(digest
        .finalize()
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect())
}

/// The caveat for one original; `None` when a private copy is stored or the referenced file still holds the indexed bytes.
fn caveat(data_dir: &Path, original: &Original) -> Option<String> {
    let hash = &original.content_hash;
    let stored = hash.get(..2).map(|head| {
        data_dir
            .join("evidence_store/objects")
            .join(head)
            .join(hash)
    });
    if stored.is_some_and(|p| p.exists()) {
        return None;
    }
    let Some(path) = original.path.as_deref().filter(|p| !p.is_empty()) else {
        return Some("The original file is not stored and its location was not recorded.".into());
    };
    let unreadable = |e: std::io::Error| Some(format!("The original file cannot be read: {e}."));
    let found = match std::fs::metadata(path) {
        Ok(found) => found,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
            return Some(format!(
                "The original file is no longer at {path}. The indexed text is kept, but the file may have been moved \
                 or deleted."
            ))
        }
        Err(e) => return unreadable(e),
    };
    // a pipe or device put where the file was is never opened
    if !found.is_file() || original.size.is_some_and(|s| s != found.len() as i64) {
        return Some(CHANGED.into());
    }
    let modified = found
        .modified()
        .ok()
        .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
        .map(|t| t.as_secs_f64());
    if let (Some(then), Some(now)) = (original.mtime, modified) {
        if (then - now).abs() < 1e-6 {
            return None;
        }
    }
    match sha256(Path::new(path)) {
        Ok(digest) if digest == *hash => None,
        Ok(_) => Some(CHANGED.into()),
        Err(e) => unreadable(e),
    }
}

/// The indexed bytes of one version (`read_original_bytes`): the stored copy, else the referenced file while it still
/// holds them. `None` when neither does.
pub(crate) fn bytes(
    connection: &Connection,
    data_dir: &Path,
    version: &str,
) -> Result<Option<Vec<u8>>> {
    let found: Option<(String, Option<String>)> = connection
        .query_row(
            "SELECT content_hash, file_path FROM evidence_versions WHERE id = ?1",
            [version],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()
        .map_err(storage)?;
    let Some((hash, path)) = found else {
        return Ok(None);
    };
    let stored = hash.get(..2).map(|head| {
        data_dir
            .join("evidence_store/objects")
            .join(head)
            .join(&hash)
    });
    let indexed = |path: &Path| {
        let file = std::fs::metadata(path).ok().filter(|m| m.is_file())?;
        let bytes = (file.len() <= MAX_ORIGINAL).then(|| std::fs::read(path).ok())??;
        let digest: String = Sha256::digest(&bytes)
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect();
        (digest == hash).then_some(bytes)
    };
    Ok(stored
        .as_deref()
        .and_then(indexed)
        .or_else(|| indexed(Path::new(path.as_deref().filter(|p| !p.is_empty())?))))
}

/// The largest original a table check reads.
const MAX_ORIGINAL: u64 = 256 * 1024 * 1024;

pub(crate) fn notes(
    connection: &Connection,
    data_dir: &Path,
    version_ids: &[String],
) -> Result<Vec<(String, String)>> {
    let mut statement = connection
        .prepare(
            "SELECT content_hash, file_path, byte_size, source_mtime FROM evidence_versions WHERE id = ?1",
        )
        .map_err(storage)?;
    let mut out = vec![];
    for id in version_ids {
        let original = statement
            .query_row([id], |r| {
                Ok(Original {
                    content_hash: r.get(0)?,
                    path: r.get(1)?,
                    size: r.get(2)?,
                    mtime: r.get(3)?,
                })
            })
            .optional()
            .map_err(storage)?;
        if let Some(note) = original.and_then(|o| caveat(data_dir, &o)) {
            out.push((id.clone(), note));
        }
    }
    Ok(out)
}

/// `(amending, amended)`. A library that records no kind of link records no amendment.
pub(crate) fn amendments(
    connection: &Connection,
    version_ids: &[String],
) -> Result<Vec<(String, String)>> {
    let Ok(mut statement) = connection.prepare(
        "SELECT o.evidence_version_id FROM documents d JOIN documents o ON o.id = d.supersedes_document_id \
         WHERE d.evidence_version_id = ?1 AND d.supersedes_kind = 'amends'",
    ) else {
        return Ok(vec![]);
    };
    let mut out = vec![];
    for id in version_ids {
        let older: Option<String> = statement
            .query_row([id], |r| r.get(0))
            .optional()
            .map_err(storage)?
            .flatten();
        out.extend(older.map(|o| (id.clone(), o)));
    }
    Ok(out)
}

pub(crate) fn versions(
    connection: &Connection,
    version_ids: &[String],
) -> Result<Vec<VersionRecord>> {
    let mut status = connection
        .prepare("SELECT status FROM evidence_versions WHERE id = ?1")
        .map_err(storage)?;
    // a library indexed before documents were described has no such table: then only the status speaks
    let mut described = connection
        .prepare(
            "SELECT coalesce(d.title, ''), coalesce(d.file_name, ''), o.evidence_version_id FROM documents d \
             LEFT JOIN documents o ON o.id = d.supersedes_document_id WHERE d.evidence_version_id = ?1",
        )
        .ok();
    let mut out = vec![];
    for id in version_ids {
        let superseded: Option<String> = status
            .query_row([id], |r| r.get(0))
            .optional()
            .map_err(storage)?;
        let mut record = VersionRecord {
            version_id: id.clone(),
            superseded: superseded.as_deref() == Some("SUPERSEDED"),
            ..VersionRecord::default()
        };
        if let Some(statement) = described.as_mut() {
            let row = statement
                .query_row([id], |r| {
                    Ok((
                        r.get::<_, String>(0)?,
                        r.get::<_, String>(1)?,
                        r.get::<_, Option<String>>(2)?,
                    ))
                })
                .optional()
                .map_err(storage)?;
            if let Some((title, name, older)) = row {
                record.titles = format!("{title} {name}").trim().to_string();
                record.replaces.extend(older);
            }
        }
        out.push(record);
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_moved_or_edited_original_is_said_and_an_unchanged_one_is_not() {
        let dir = std::env::temp_dir().join(format!("docket-originals-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let file = dir.join("policy.txt");
        std::fs::write(&file, "14 days").unwrap();
        let original = Original {
            content_hash: sha256(&file).unwrap(),
            path: Some(file.to_string_lossy().into_owned()),
            size: Some(7),
            mtime: None,
        };
        assert_eq!(caveat(&dir, &original), None);
        std::fs::write(&file, "15 days").unwrap();
        assert_eq!(caveat(&dir, &original).as_deref(), Some(CHANGED));
        std::fs::remove_file(&file).unwrap();
        assert!(caveat(&dir, &original).unwrap().contains("no longer at"));
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
