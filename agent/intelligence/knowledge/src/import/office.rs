//! An Excel or PowerPoint file as `office` reads it, in the shape the writer stores. A refusal there is an [`Unsure`]
//! here, so the whole batch goes to Python before anything of it is stored.

use serde_json::Value;

use super::text::{Prepared, Structure, Unit};
use super::tokens::Counter;
use super::Unsure;
use crate::office::{self, Options, Outcome};

/// The Python settings these two formats are read under.
#[derive(Debug, Clone, Copy)]
pub struct OfficeSettings {
    pub max_tokens: usize,
    pub period_context: bool,
    pub experimental_headings: bool,
}

pub(crate) fn prepare(
    bytes: &[u8],
    file_name: &str,
    counter: &Counter,
    settings: OfficeSettings,
) -> Result<Prepared, Unsure> {
    let options = Options {
        max_tokens: settings.max_tokens,
        counter: counter.office(),
        period_context: settings.period_context,
        experimental_headings: settings.experimental_headings,
    };
    let parsed = match office::parse(file_name, bytes, &options) {
        Outcome::Parsed(parsed) => parsed,
        Outcome::SendToPython(_) => return Err(Unsure("office")),
    };
    // Each chunk is stored as the whole of its unit.
    let paired = parsed.units.len() == parsed.chunks.len()
        && parsed
            .units
            .iter()
            .zip(&parsed.chunks)
            .enumerate()
            .all(|(i, (unit, chunk))| {
                chunk.ordinal == i
                    && unit.unit_index == i
                    && chunk.evidence_unit_index == i
                    && chunk.text == unit.text
                    && chunk.heading == unit.heading
                    && chunk.content_hash == unit.content_hash
                    && chunk.provenance == "extracted"
            });
    if !paired {
        return Err(Unsure("office_chunks"));
    }
    let mut units = Vec::with_capacity(parsed.units.len());
    for unit in parsed.units {
        let locator: Value =
            serde_json::from_str(&unit.locator_json).map_err(|_| Unsure("office_locator"))?;
        let strings = |key: &str| -> Vec<String> {
            locator[key]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(|v| v.as_str().map(str::to_string))
                .collect()
        };
        // `index_text_for_chunk`: the locator's heading path, else the chunk's own heading.
        let mut heading_path = strings("heading_path");
        if heading_path.is_empty() && !unit.heading.is_empty() {
            heading_path.push(unit.heading.clone());
        }
        units.push(Unit {
            context: strings("context"),
            heading: Some(unit.heading),
            heading_path,
            text: unit.text,
            content_hash: unit.content_hash,
            kind: unit.unit_kind,
            locator_json: unit.locator_json,
            cells: None,
        });
    }
    Ok(Prepared {
        units,
        recipe: parsed.recipe,
        decoded: None,
        structure: parsed
            .structure
            .map_or(Structure::None, Structure::Workbook),
    })
}
