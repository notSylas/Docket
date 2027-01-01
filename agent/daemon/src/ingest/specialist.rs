//! The boundary to the Python extractors (`documents/specialist.py`): a file in, its units and chunks out, with no
//! access to the library. The child is bounded in time and output, and what it returns is checked before use.

use std::path::Path;
use std::process::Stdio;
use std::time::Duration;

use docket_platform::process::NewGroup;
use ring::digest::{digest, SHA256};
use serde::Deserialize;
use tokio::io::AsyncReadExt;
use tokio::process::Command;

const SCHEMA: u32 = 1;
const MAX_OUTPUT: u64 = 256 * 1024 * 1024;

#[derive(Debug, Deserialize)]
pub struct Unit {
    pub unit_index: u32,
    pub heading: Option<String>,
    pub text: String,
    pub content_hash: String,
    pub page_start: Option<u32>,
    pub page_end: Option<u32>,
    pub unit_kind: String,
    pub locator_json: Option<String>,
}

#[derive(Debug, Deserialize)]
pub struct Chunk {
    pub evidence_unit_index: u32,
    pub ordinal: u32,
    pub heading: Option<String>,
    pub text: String,
    pub content_hash: String,
    pub page_start: Option<u32>,
    pub page_end: Option<u32>,
    pub provenance: String,
}

#[derive(Debug, Deserialize)]
pub struct Parser {
    pub name: String,
    pub version: String,
}

#[derive(Debug, Deserialize)]
pub struct Extraction {
    pub family: String,
    pub parser: Parser,
    pub recipe_id: String,
    pub units: Vec<Unit>,
    pub chunks: Vec<Chunk>,
    /// Entries for the original object's manifest.
    pub manifest: serde_json::Map<String, serde_json::Value>,
    pub formula_regions: Vec<serde_json::Value>,
    /// Page number to base64 PNG.
    pub page_images: std::collections::BTreeMap<String, String>,
}

#[derive(Debug, PartialEq, Eq)]
pub enum SpecialistError {
    Start,
    TimedOut,
    /// The extractor's own reason code (`unsupported_type`, `invalid_file`, ...).
    Refused(String),
    /// No usable answer: it died, said too much or said something inconsistent.
    Protocol,
}

fn hashed(text: &str, hash: &str) -> bool {
    let hex: String = digest(&SHA256, text.as_bytes())
        .as_ref()
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect();
    hex == hash
}

fn parse(output: &[u8]) -> Result<Extraction, SpecialistError> {
    let value: serde_json::Value =
        serde_json::from_slice(output).map_err(|_| SpecialistError::Protocol)?;
    if value["schema"] != SCHEMA {
        return Err(SpecialistError::Protocol);
    }
    if let Some(code) = value["error"].as_str() {
        return Err(SpecialistError::Refused(code.chars().take(64).collect()));
    }
    let extraction: Extraction =
        serde_json::from_value(value).map_err(|_| SpecialistError::Protocol)?;
    let units: std::collections::HashSet<u32> =
        extraction.units.iter().map(|u| u.unit_index).collect();
    let consistent = units.len() == extraction.units.len()
        && extraction
            .units
            .iter()
            .all(|u| hashed(&u.text, &u.content_hash))
        && extraction
            .chunks
            .iter()
            .all(|c| units.contains(&c.evidence_unit_index) && hashed(&c.text, &c.content_hash));
    consistent
        .then_some(extraction)
        .ok_or(SpecialistError::Protocol)
}

/// Run `command FILE` (normally `python -m docket.documents.specialist`). The whole process group is killed when it
/// overruns or the call is dropped.
pub async fn extract(
    command: &[String],
    file: &Path,
    timeout: Duration,
) -> Result<Extraction, SpecialistError> {
    let (program, args) = command.split_first().ok_or(SpecialistError::Start)?;
    let mut child = Command::new(program)
        .args(args)
        .arg(file)
        .new_group()
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .kill_on_drop(true)
        .spawn()
        .map_err(|_| SpecialistError::Start)?;
    if let Some(pid) = child.id() {
        let _ = docket_platform::process::adopt_pid(pid);
    }
    let group = Group(child.id());
    let stdout = child.stdout.take().ok_or(SpecialistError::Start)?;
    let mut output = Vec::new();
    let run = async {
        stdout
            .take(MAX_OUTPUT + 1)
            .read_to_end(&mut output)
            .await
            .map_err(|_| SpecialistError::Protocol)?;
        if output.len() as u64 > MAX_OUTPUT {
            return Err(SpecialistError::Protocol);
        }
        child.wait().await.map_err(|_| SpecialistError::Protocol)
    };
    tokio::time::timeout(timeout, run)
        .await
        .map_err(|_| SpecialistError::TimedOut)??;
    drop(group);
    parse(&output)
}

/// Kills the child's process group (parser workers included) when the call ends.
struct Group(Option<u32>);

impl Drop for Group {
    fn drop(&mut self) {
        if let Some(pid) = self.0.filter(|p| *p > 1) {
            docket_platform::process::kill_group(pid);
        }
    }
}

#[cfg(test)]
mod tests {
    #![cfg_attr(not(unix), allow(unused_imports, dead_code))]
    use super::*;

    async fn run(script: &str, timeout: Duration) -> Result<Extraction, SpecialistError> {
        let command = ["/bin/sh", "-c", script, "sh"].map(str::to_string);
        extract(&command, Path::new("/nowhere"), timeout).await
    }

    fn answer(chunk_text: &str) -> String {
        // sha256("a")
        let hash = "ca978112ca1bbdcafac231b39a23dc4da786eff8147c4e72b9807785afee48bb";
        format!(
            r#"echo '{{"schema":1,"family":"text","parser":{{"name":"n","version":"1"}},"recipe_id":"r","units":[{{"unit_index":0,"heading":null,"text":"a","content_hash":"{hash}","page_start":null,"page_end":null,"unit_kind":"section","locator_json":null}}],"chunks":[{{"evidence_unit_index":0,"ordinal":0,"heading":null,"text":"{chunk_text}","content_hash":"{hash}","page_start":null,"page_end":null,"provenance":"extracted"}}],"manifest":{{}},"formula_regions":[],"page_images":{{}}}}'"#
        )
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn answers_are_typed_and_checked() {
        let long = Duration::from_secs(20);
        assert_eq!(run(&answer("a"), long).await.unwrap().chunks.len(), 1);
        // Text that does not match its hash is not evidence.
        assert_eq!(
            run(&answer("b"), long).await.unwrap_err(),
            SpecialistError::Protocol
        );
        assert_eq!(
            run(
                r#"echo '{"schema":1,"error":"invalid_file"}'; exit 1"#,
                long
            )
            .await
            .unwrap_err(),
            SpecialistError::Refused("invalid_file".into())
        );
        assert_eq!(
            run("exit 3", long).await.unwrap_err(),
            SpecialistError::Protocol
        );
        assert_eq!(
            run("sleep 30", Duration::from_millis(200))
                .await
                .unwrap_err(),
            SpecialistError::TimedOut
        );
    }
}
