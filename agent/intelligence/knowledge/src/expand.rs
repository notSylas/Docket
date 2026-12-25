//! The two default-on additions `QueryService` makes to a fused result: the table a question names by its printed
//! identifier (`resolve_explicit_tables`) and the table a retrieved caption names (`expand_table_captions`).
//! Only chunks of READY versions inside the boundary are ever added.

use std::collections::{BTreeSet, HashMap, HashSet};
use std::sync::LazyLock;

use fancy_regex::{escape, Regex};
use rusqlite::{params_from_iter, Connection};

use crate::storage::{placeholders, storage, Result};

const CHUNKS_PER_CAPTION: usize = 3;
const CHUNKS_ADDED: usize = 4;
const TABLE_BUDGET: usize = 8;
const TABLE_BODY_CHUNKS: usize = 3;
const QUERY_STOP: &[&str] = &[
    "what",
    "which",
    "when",
    "does",
    "were",
    "that",
    "this",
    "with",
    "from",
    "according",
    "table",
    "many",
    "much",
    "have",
    "there",
    "their",
    "about",
    "would",
    "report",
    "reported",
];

fn pattern(text: &str) -> Regex {
    Regex::new(text).expect("pattern")
}

static CAPTION_ID: LazyLock<Regex> = LazyLock::new(|| {
    pattern(r"(?i)^\s*(?:Table|Schedule|Exhibit)\s+([A-Za-z0-9]+(?:[-.][A-Za-z0-9]+)*)")
});
static TABLE_REF: LazyLock<Regex> = LazyLock::new(|| {
    pattern(
        r"(?i)(?<![\w-])(Table|Schedule|Exhibit)\s+((?:[IVXLC]+|[A-Z]|\d+)(?:[-.][A-Za-z0-9]+)*)(?![\w-])",
    )
});
static QUERY_WORD: LazyLock<Regex> = LazyLock::new(|| pattern(r"[a-z][a-z0-9]{3,}"));
static COPY_SUFFIX: LazyLock<Regex> =
    LazyLock::new(|| pattern(r"\(\d+\)\s*(?:\.[A-Za-z0-9]{1,5})?$"));

fn matches(regex: &Regex, text: &str) -> bool {
    regex.is_match(text).unwrap_or(false)
}

fn has_table_rows(body: &str) -> bool {
    body.split('\n').any(|line| line.starts_with('|'))
}

/// A ranked chunk id with its fused score.
pub(crate) type Ranked = Vec<(String, f64)>;

struct Chunk {
    id: String,
    body: String,
}

fn unit_chunks(connection: &Connection, unit: &str, version: &str) -> Result<Vec<Chunk>> {
    let mut statement = connection
        .prepare_cached(
            "SELECT id, text FROM chunks WHERE evidence_unit_id = ?1 AND evidence_version_id = ?2 ORDER BY ordinal",
        )
        .map_err(storage)?;
    let rows = statement
        .query_map([unit, version], |r| {
            Ok(Chunk {
                id: r.get(0)?,
                body: r.get(1)?,
            })
        })
        .map_err(storage)?;
    rows.collect::<std::result::Result<_, _>>().map_err(storage)
}

/// Lowest-ranked chunks that are not protected make room.
fn cut(ranked: &mut Ranked, limit: usize, keep: &HashSet<String>) {
    while ranked.len() > limit {
        match ranked.iter().rposition(|(id, _)| !keep.contains(id)) {
            Some(at) => {
                ranked.remove(at);
            }
            None => break,
        }
    }
}

pub(crate) fn table_captions(
    connection: &Connection,
    ranked: Ranked,
    question: &str,
    limit: usize,
    ready: &BTreeSet<&str>,
) -> Result<Ranked> {
    if ranked.is_empty() || question.is_empty() {
        return Ok(ranked);
    }
    let sql = format!(
        "SELECT c.id, c.evidence_unit_id, c.evidence_version_id, c.text, u.locator_json FROM chunks c \
         JOIN evidence_units u ON u.id = c.evidence_unit_id WHERE c.id IN ({})",
        placeholders(ranked.len())
    );
    let mut statement = connection.prepare(&sql).map_err(storage)?;
    let mut rows = statement
        .query(params_from_iter(ranked.iter().map(|r| &r.0)))
        .map_err(storage)?;
    let mut info: HashMap<String, (String, String, String, Option<String>)> = HashMap::new();
    while let Some(row) = rows.next().map_err(storage)? {
        let version: String = row.get(2).map_err(storage)?;
        if ready.contains(version.as_str()) {
            info.insert(
                row.get(0).map_err(storage)?,
                (
                    row.get(1).map_err(storage)?,
                    version,
                    row.get(3).map_err(storage)?,
                    row.get(4).map_err(storage)?,
                ),
            );
        }
    }
    let mut present: HashSet<String> = ranked.iter().map(|r| r.0.clone()).collect();
    let mut out = Ranked::new();
    let mut keep = HashSet::new();
    let mut added = 0;
    for (id, score) in &ranked {
        out.push((id.clone(), *score));
        let Some((unit, version, body, locator)) = info.get(id) else {
            continue;
        };
        if added >= CHUNKS_ADDED || has_table_rows(body) {
            continue;
        }
        let locator: serde_json::Value = locator
            .as_deref()
            .and_then(|t| serde_json::from_str(t).ok())
            .unwrap_or(serde_json::Value::Null);
        let identifier = locator["context"]
            .as_array()
            .into_iter()
            .flatten()
            .find_map(|line| {
                let line = line.as_str()?;
                CAPTION_ID
                    .captures(line)
                    .ok()
                    .flatten()
                    .and_then(|c| c.get(1))
                    .map(|m| m.as_str().to_string())
            });
        let Some(identifier) = identifier else {
            continue;
        };
        let named = pattern(&format!(
            r"(?i)(?<![\w-])(?:Table|Schedule|Exhibit)\s+{}(?![\w-])",
            escape(&identifier)
        ));
        if !matches(&named, question) || !matches(&named, body) {
            continue;
        }
        let wanted: Vec<String> = unit_chunks(connection, unit, version)?
            .into_iter()
            .filter(|c| !present.contains(&c.id) && has_table_rows(&c.body))
            .take(CHUNKS_PER_CAPTION)
            .map(|c| c.id)
            .collect();
        for chunk in wanted.into_iter().take(CHUNKS_ADDED - added) {
            out.push((chunk.clone(), *score));
            present.insert(chunk.clone());
            keep.insert(chunk);
            keep.insert(id.clone());
            added += 1;
        }
    }
    if added == 0 {
        return Ok(ranked);
    }
    cut(&mut out, limit, &keep);
    Ok(out)
}

/// (kind, identifier) of every table the question names, once each, in order.
fn named_tables(question: &str) -> Vec<(String, String)> {
    let mut seen: Vec<(String, String)> = Vec::new();
    for found in TABLE_REF.captures_iter(question).filter_map(|c| c.ok()) {
        let (Some(kind), Some(identifier)) = (found.get(1), found.get(2)) else {
            continue;
        };
        let identifier = identifier.as_str();
        if identifier.chars().count() == 1 && identifier.chars().all(char::is_lowercase) {
            continue; // "table a" in prose
        }
        let kind = kind.as_str().to_lowercase();
        let title = format!("{}{}", kind[..1].to_uppercase(), &kind[1..]);
        let entry = (title, identifier.to_uppercase());
        if !seen.contains(&entry) {
            seen.push(entry);
        }
    }
    seen
}

/// The order among byte-identical copies: no copy suffix, then the shorter name, then the name, then the version id.
type CopyKey<'a> = (u8, usize, String, &'a str);

struct Unit {
    id: String,
    version: String,
    captions: Vec<String>,
}

fn units_naming(
    connection: &Connection,
    identifier: &str,
    ready: &BTreeSet<&str>,
) -> Result<Vec<Unit>> {
    let mut statement = connection
        .prepare_cached(
            "SELECT id, evidence_version_id, heading, locator_json FROM evidence_units \
             WHERE evidence_version_id IN (SELECT value FROM json_each(?2)) \
             AND (locator_json LIKE ?1 OR heading LIKE ?1)",
        )
        .map_err(storage)?;
    let mut rows = statement
        .query([
            format!("%{identifier}%"),
            serde_json::to_string(ready).map_err(storage)?,
        ])
        .map_err(storage)?;
    let mut units = Vec::new();
    while let Some(row) = rows.next().map_err(storage)? {
        let version: String = row.get(1).map_err(storage)?;
        if !ready.contains(version.as_str()) {
            continue;
        }
        let heading: Option<String> = row.get(2).map_err(storage)?;
        let locator: Option<String> = row.get(3).map_err(storage)?;
        let mut captions: Vec<String> = heading.into_iter().filter(|h| !h.is_empty()).collect();
        if let Some(value) =
            locator.and_then(|t| serde_json::from_str::<serde_json::Value>(&t).ok())
        {
            for key in ["context", "heading_path"] {
                captions.extend(
                    value[key]
                        .as_array()
                        .into_iter()
                        .flatten()
                        .filter_map(|v| v.as_str().map(str::to_string)),
                );
            }
        }
        units.push(Unit {
            id: row.get(0).map_err(storage)?,
            version,
            captions,
        });
    }
    // Python reads them through the index on the version column.
    units.sort_by(|a, b| a.version.cmp(&b.version));
    Ok(units)
}

fn identity(connection: &Connection, version: &str) -> Result<(String, Option<String>)> {
    connection
        .query_row(
            "SELECT content_hash, file_path FROM evidence_versions WHERE id = ?1",
            [version],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .map_err(storage)
}

pub(crate) fn explicit_tables(
    connection: &Connection,
    ranked: Ranked,
    question: &str,
    limit: usize,
    ready: &BTreeSet<&str>,
) -> Result<Ranked> {
    let references = named_tables(question);
    if references.is_empty() {
        return Ok(ranked);
    }
    let per_table = 2.max(TABLE_BUDGET / references.len());
    let lowered = question.to_lowercase();
    let words: HashSet<&str> = QUERY_WORD
        .find_iter(&lowered)
        .filter_map(|m| m.ok().map(|m| m.as_str()))
        .filter(|w| !QUERY_STOP.contains(w))
        .collect();
    let mut front: Vec<String> = Vec::new();
    for (kind, identifier) in &references {
        let starts = pattern(&format!(
            r"(?i)^\W*{kind}\s+{}(?![\w-])",
            escape(identifier)
        ));
        let printed = pattern(&format!(
            r"(?i)(?<![\w-]){kind}\s+{}(?![\w-])",
            escape(identifier)
        ));
        let hits: Vec<Unit> = units_naming(connection, identifier, ready)?
            .into_iter()
            .filter(|u| u.captions.iter().any(|c| matches(&starts, c)))
            .collect();
        if hits.is_empty() {
            continue;
        }
        // Byte-identical copies are one document and the canonical copy is searched; different content is ambiguous.
        let versions: BTreeSet<&str> = hits.iter().map(|u| u.version.as_str()).collect();
        let mut contents = HashSet::new();
        let mut canonical: Option<CopyKey> = None;
        for version in versions {
            let (content, path) = identity(connection, version)?;
            contents.insert(content);
            let name = path.unwrap_or_default();
            let key = (
                u8::from(matches(&COPY_SUFFIX, &name)),
                name.chars().count(),
                name.to_lowercase(),
                version,
            );
            if canonical.as_ref().is_none_or(|best| key < *best) {
                canonical = Some(key);
            }
        }
        if contents.len() != 1 {
            continue;
        }
        let Some((_, _, _, canonical)) = canonical else {
            continue;
        };
        let mut picked: Vec<String> = Vec::new();
        for unit in hits.iter().filter(|u| u.version == canonical) {
            let chunks = unit_chunks(connection, &unit.id, &unit.version)?;
            let rows: Vec<bool> = chunks.iter().map(|c| has_table_rows(&c.body)).collect();
            let mut bodies: Vec<(usize, usize)> = (0..chunks.len())
                .filter(|&i| rows[i])
                .map(|i| {
                    let body = chunks[i].body.to_lowercase();
                    (words.iter().filter(|w| body.contains(**w)).count(), i)
                })
                .collect();
            bodies.sort_by(|a, b| b.0.cmp(&a.0).then(a.1.cmp(&b.1)));
            let mut chosen: BTreeSet<usize> =
                bodies.iter().take(TABLE_BODY_CHUNKS).map(|b| b.1).collect();
            chosen.extend(
                (0..chunks.len()).find(|&i| !rows[i] && matches(&printed, &chunks[i].body)),
            );
            if let Some(last) = rows.iter().rposition(|r| *r) {
                if last + 1 < chunks.len() && !rows[last + 1] {
                    chosen.insert(last + 1);
                }
            }
            picked.extend(chosen.into_iter().map(|i| chunks[i].id.clone()));
        }
        let mut seen = HashSet::new();
        picked.retain(|id| seen.insert(id.clone()));
        picked.truncate(per_table);
        front.extend(picked);
    }
    let mut seen = HashSet::new();
    front.retain(|id| seen.insert(id.clone()));
    if front.is_empty() {
        return Ok(ranked);
    }
    let top = ranked.first().map_or(1.0, |r| r.1);
    let head = front.len();
    let mut out: Ranked = front.into_iter().map(|id| (id, top)).collect();
    out.extend(ranked.into_iter().filter(|r| !seen.contains(&r.0)));
    out.truncate(limit.max(head));
    Ok(out)
}
