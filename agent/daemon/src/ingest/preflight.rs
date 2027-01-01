//! What `importer.validate` refuses, decided before anything is launched. Only the case where every chosen file is
//! refused for a reason that depends on no setting is decided here; anything else is the import process's to report.

use std::path::{Component, Path, PathBuf};

use docket_proto::import::{ImportFile, ImportFileState};

use super::filecheck;

fn refusal(path: &Path) -> Option<&'static str> {
    // `Path(p)` drops trailing slashes and `.` segments, which `canonicalize` would otherwise refuse.
    let path: PathBuf = path
        .components()
        .filter(|c| *c != Component::CurDir)
        .collect();
    let Ok(resolved) = path.canonicalize() else {
        return Some("not_found");
    };
    let Ok(metadata) = resolved.metadata() else {
        return Some("not_found");
    };
    if !metadata.is_file() {
        return Some("not_a_file");
    }
    if std::fs::File::open(&resolved).is_err() {
        return None; // Readability is the import process's to judge.
    }
    if metadata.len() == 0 {
        return Some("empty_file");
    }
    let suffix = |p: &Path| filecheck::suffix(&p.file_name().unwrap_or_default().to_string_lossy());
    let chosen = suffix(&path);
    (!filecheck::DISCOVERABLE_EXTENSIONS.contains(&chosen.as_str()) || suffix(&resolved) != chosen)
        .then_some("unsupported_type")
}

fn message(reason: &str) -> &'static str {
    match reason {
        "not_found" => "The file was not found",
        "not_a_file" => "Not a regular file",
        "empty_file" => "The file is empty",
        _ => "Unsupported file type",
    }
}

/// The per-file report of an import none of whose files can be accepted, or `None` when there is work for the import
/// process.
pub fn all_refused(paths: &[String]) -> Option<Vec<ImportFile>> {
    paths
        .iter()
        .map(|path| {
            let path = Path::new(path);
            let reason = refusal(path)?;
            Some(ImportFile {
                name: path.file_name()?.to_string_lossy().into_owned(),
                state: ImportFileState::Rejected,
                reason: Some(reason.to_string()),
                message: Some(message(reason).to_string()),
                chunks: 0,
            })
        })
        .collect()
}

#[cfg(test)]
mod tests {
    #![cfg_attr(not(unix), allow(unused_imports, dead_code))]
    use super::*;

    #[cfg(unix)]
    #[test]
    fn only_a_wholly_refused_import_is_decided_here() {
        let dir = tempfile::tempdir().unwrap();
        let path = |name: &str, bytes: &[u8]| {
            let path = dir.path().join(name);
            std::fs::write(&path, bytes).unwrap();
            path.to_string_lossy().into_owned()
        };
        let (empty, binary, good) = (
            path("empty.txt", b""),
            path("a.zip", b"PK"),
            path("a.txt", b"words"),
        );
        let link = dir.path().join("link.txt");
        std::os::unix::fs::symlink(&binary, &link).unwrap();
        let refused = [
            empty.clone(),
            binary,
            link.to_string_lossy().into_owned(),
            dir.path().to_string_lossy().into_owned(),
            dir.path().join("gone.txt").to_string_lossy().into_owned(),
        ];
        let reasons: Vec<String> = all_refused(&refused)
            .unwrap()
            .into_iter()
            .map(|f| f.reason.unwrap())
            .collect();
        assert_eq!(
            reasons,
            [
                "empty_file",
                "unsupported_type",
                "unsupported_type",
                "not_a_file",
                "not_found"
            ]
        );
        assert!(all_refused(&[empty, good]).is_none());
    }
}
