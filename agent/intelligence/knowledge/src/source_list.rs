//! The connected sources with their readiness and counts (`sources.list`). Mirrors `interfaces/worker.py`,
//! `knowledge/sources/readiness.py` and the source reports of `operations/status.py`: counts and closed codes only.

use std::collections::{BTreeMap, HashMap};
use std::path::Path;
use std::time::{SystemTime, UNIX_EPOCH};

use rusqlite::{Connection, OptionalExtension};
use serde_json::{json, Value};

use crate::failure_text::{failure_code, skip_code};
use crate::pyfmt::{display_names, Named};
use crate::storage::{connect, storage, Result};

const OUTCOMES: [&str; 9] = [
    "ingested",
    "unchanged",
    "skipped",
    "failed",
    "pending",
    "running",
    "interrupted",
    "cancelled",
    "deleted",
];
const JOB_STATUSES: [&str; 5] = ["PENDING", "RUNNING", "SUCCEEDED", "FAILED", "PARTIAL"];

fn count(connection: &Connection, sql: &str, source: &str) -> Result<i64> {
    connection
        .query_row(sql, [source], |r| r.get(0))
        .map_err(storage)
}

/// `free`, `held` or `unknown`: a shared lock taken and dropped at once, never waiting and never writing.
fn writer_lock(data_dir: &Path) -> &'static str {
    let path = data_dir.join("library-writer.lock");
    match std::fs::symlink_metadata(&path) {
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return "free",
        Ok(m) if !m.file_type().is_symlink() => {}
        _ => return "unknown",
    }
    match std::fs::File::open(&path) {
        Ok(file) => match file.try_lock_shared() {
            Ok(()) => "free",
            Err(std::fs::TryLockError::WouldBlock) => "held",
            Err(std::fs::TryLockError::Error(_)) => "unknown",
        },
        Err(_) => "unknown",
    }
}

struct Versions {
    counts: BTreeMap<&'static str, i64>,
    total: i64,
}

impl Versions {
    fn of(&self, key: &str) -> i64 {
        self.counts.get(key).copied().unwrap_or(0)
    }

    fn json(&self) -> Value {
        let sum: i64 = self.counts.values().sum();
        let mut out = json!({"known": true, "unit": "current_version_per_file", "total": self.total,
            "reconciles": self.total == sum && self.of("other") == 0});
        for (name, n) in &self.counts {
            out[*name] = json!(n);
        }
        out
    }
}

fn versions(connection: &Connection, source: &str) -> Result<Versions> {
    let mut counts: BTreeMap<&'static str, i64> = [
        "ready",
        "keyword_only",
        "empty_ready",
        "pending",
        "failed",
        "other",
    ]
    .map(|k| (k, 0))
    .into();
    let mut statement = connection
        .prepare(
            "SELECT v.status, EXISTS(SELECT 1 FROM chunks c WHERE c.evidence_version_id = v.id), COUNT(*) \
             FROM evidence_versions v JOIN sources s ON s.id = v.source_id \
             WHERE s.status = 'ACTIVE' AND v.status != 'SUPERSEDED' AND v.source_id = ?1 GROUP BY 1, 2",
        )
        .map_err(storage)?;
    let mut rows = statement.query([source]).map_err(storage)?;
    while let Some(row) = rows.next().map_err(storage)? {
        let status: String = row.get(0).map_err(storage)?;
        let chunks: bool = row.get(1).map_err(storage)?;
        let n: i64 = row.get(2).map_err(storage)?;
        let key = match status.as_str() {
            "READY" | "TEXT_READY" if !chunks => "empty_ready",
            "READY" => "ready",
            "TEXT_READY" => "keyword_only",
            "PENDING" => "pending",
            "FAILED" => "failed",
            _ => "other",
        };
        *counts.entry(key).or_default() += n;
    }
    let total = count(
        connection,
        "SELECT COUNT(*) FROM evidence_versions v JOIN sources s ON s.id = v.source_id \
         WHERE s.status = 'ACTIVE' AND v.status != 'SUPERSEDED' AND v.source_id = ?1",
        source,
    )?;
    Ok(Versions { counts, total })
}

struct Queue {
    queued: i64,
    running: i64,
    dead: i64,
}

fn queue(connection: &Connection, source: &str) -> Result<Queue> {
    let of = |state: &str| {
        count(
            connection,
            &format!(
                "SELECT COUNT(*) FROM ingest_queue WHERE source_id = ?1 AND state = '{state}'"
            ),
            source,
        )
    };
    Ok(Queue {
        queued: of("queued")?,
        running: of("running")?,
        dead: of("dead")?,
    })
}

struct Job {
    json: Value,
    id: Option<String>,
    status: String,
    interrupted: bool,
}

fn bump(map: &mut BTreeMap<String, i64>, key: &str) {
    *map.entry(key.to_string()).or_default() += 1;
}

fn number(value: Option<&Value>) -> i64 {
    match value {
        Some(Value::Number(n)) => n
            .as_i64()
            .or_else(|| n.as_f64().map(|f| f as i64))
            .unwrap_or(0),
        Some(Value::String(s)) => s.trim().parse().unwrap_or(0),
        Some(Value::Bool(b)) => i64::from(*b),
        _ => 0,
    }
}

/// The latest whole-source job (the newest whose stats carry `skipped_counts`).
fn job(connection: &Connection, source: &str, lock: &str) -> Result<Job> {
    let mut statement = connection
        .prepare(
            "SELECT id, status, stats_json FROM ingestion_jobs WHERE source_id = ?1 ORDER BY started_at DESC LIMIT 25",
        )
        .map_err(storage)?;
    let mut rows = statement.query([source]).map_err(storage)?;
    let mut chosen = None;
    while let Some(row) = rows.next().map_err(storage)? {
        let raw: Option<String> = row.get(2).map_err(storage)?;
        let parsed: Value = raw
            .and_then(|r| serde_json::from_str(&r).ok())
            .unwrap_or(Value::Null);
        if parsed.get("skipped_counts").is_some() {
            let id: String = row.get(0).map_err(storage)?;
            let status: String = row.get(1).map_err(storage)?;
            chosen = Some((id, status, parsed));
            break;
        }
    }
    let Some((id, status, stats)) = chosen else {
        return Ok(Job {
            json: json!({"known": false, "reason": "no_whole_source_job"}),
            id: None,
            status: String::new(),
            interrupted: false,
        });
    };
    let (mut outcomes, mut skipped, mut failed) =
        (BTreeMap::new(), BTreeMap::new(), BTreeMap::new());
    let mut files = 0i64;
    let mut statement = connection
        .prepare("SELECT outcome, failure_reason FROM ingestion_file_results WHERE job_id = ?1")
        .map_err(storage)?;
    let mut rows = statement.query([&id]).map_err(storage)?;
    while let Some(row) = rows.next().map_err(storage)? {
        let outcome: String = row.get(0).map_err(storage)?;
        let reason: Option<String> = row.get(1).map_err(storage)?;
        let reason = reason.unwrap_or_default();
        files += 1;
        let key = OUTCOMES
            .iter()
            .copied()
            .find(|o| *o == outcome)
            .unwrap_or("other");
        bump(&mut outcomes, key);
        match outcome.as_str() {
            "skipped" => bump(&mut skipped, skip_code(&reason)),
            "failed" => bump(&mut failed, failure_code(&reason)),
            _ => {}
        }
    }
    let mut counted: BTreeMap<String, i64> = BTreeMap::new();
    for code in ["unsupported_other", "ignored"] {
        let n = number(stats["skipped_counts"].get(code));
        if n > 0 {
            counted.insert(code.into(), n);
        }
    }
    let status = if JOB_STATUSES.contains(&status.as_str()) {
        status
    } else {
        "UNKNOWN".into()
    };
    let interrupted = match (status.as_str(), lock) {
        ("RUNNING", "free") => Some(true),
        ("RUNNING", "held") => Some(false),
        _ => None,
    };
    let reconciles = files == outcomes.values().sum::<i64>() && !outcomes.contains_key("other");
    Ok(Job {
        json: json!({"known": true, "unit": "ingestion_file_result_of_one_job", "job_id": id, "status": status,
            "interrupted": interrupted, "files": files, "outcomes": outcomes, "skipped_by_code": skipped,
            "failed_by_code": failed, "counted_only": counted, "reconciles": reconciles}),
        id: Some(id),
        status,
        interrupted: interrupted == Some(true),
    })
}

fn readiness(versions: &Versions, queue: &Queue, job: &Job) -> (&'static str, Vec<&'static str>) {
    let usable = versions.of("ready") + versions.of("keyword_only");
    let live = job.status == "RUNNING" && !job.interrupted;
    let mut flags = Vec::new();
    if versions.of("empty_ready") > 0 {
        flags.push("empty_ready");
    }
    if job.interrupted {
        flags.push("interrupted_job");
    }
    if queue.dead > 0 {
        flags.push("dead_letters");
    }
    if versions.of("failed") > 0 {
        flags.push("failed_versions");
    }
    if job.status == "PARTIAL" {
        flags.push("job_partial");
    }
    if versions.of("pending") > 0 || queue.queued > 0 || queue.running > 0 || live {
        return ("indexing", flags);
    }
    if versions.of("keyword_only") > 0 {
        flags.push("keyword_only_idle");
    }
    let word = if usable == 0
        && versions.of("empty_ready") == 0
        && flags.is_empty()
        && versions.total == 0
    {
        "empty"
    } else if usable > 0 && flags.is_empty() {
        "ready"
    } else if usable > 0 || versions.of("empty_ready") > 0 {
        "partial"
    } else if !flags.is_empty() {
        "failed"
    } else {
        "empty"
    };
    (word, flags)
}

fn report(
    connection: &Connection,
    source: &str,
    active: bool,
    lock: &str,
    now: u64,
) -> Result<Value> {
    let history = json!({"known": true, "unit": "superseded_evidence_version", "superseded": count(
        connection,
        "SELECT COUNT(*) FROM evidence_versions WHERE status = 'SUPERSEDED' AND source_id = ?1",
        source,
    )?});
    if !active {
        return Ok(
            json!({"readiness": "unavailable", "anomalies": [], "counts": {
            "snapshot_ms": now, "versions": {"known": false, "reason": "source_inactive"}, "history": history}}),
        );
    }
    let versions = versions(connection, source)?;
    let queue = queue(connection, source)?;
    let job = job(connection, source, lock)?;
    let (word, flags) = readiness(&versions, &queue, &job);
    Ok(json!({"readiness": word, "anomalies": flags, "counts": {
        "snapshot_ms": now,
        "versions": versions.json(),
        "queue": {"known": true, "unit": "ingest_queue_row", "queued": queue.queued, "running": queue.running,
                  "dead": queue.dead},
        "job": job.json,
        "history": history,
        "basis": {"versions": "snapshot", "job_id": job.id,
                  "skipped_by_code": if job.id.is_some() { "latest_whole_source_job" } else { "unknown" },
                  "writer_lock": lock},
    }}))
}

/// The `sources.list` result. A library with no database has no sources.
pub fn list_sources(data_dir: &Path) -> Result<Value> {
    let database = data_dir.join("docket.sqlite3");
    if !database.exists() {
        return Ok(json!({"sources": []}));
    }
    let lock = writer_lock(data_dir);
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis() as u64)
        .unwrap_or(0);
    let connection = connect(&database)?;
    connection.execute_batch("BEGIN").map_err(storage)?;
    let mut statement = connection
        .prepare("SELECT id, path, display_name, status FROM sources WHERE status != 'DELETED' ORDER BY rowid")
        .map_err(storage)?;
    let mut rows = statement.query([]).map_err(storage)?;
    let mut sources = Vec::new();
    let mut statuses = Vec::new();
    while let Some(row) = rows.next().map_err(storage)? {
        sources.push(Named {
            id: row.get(0).map_err(storage)?,
            path: row.get(1).map_err(storage)?,
            display_name: row.get(2).map_err(storage)?,
        });
        statuses.push(row.get::<_, String>(3).map_err(storage)?);
    }
    let names = display_names(&sources);
    let mut files = HashMap::new();
    for source in &sources {
        let n: Option<i64> = connection
            .query_row(
                "SELECT COUNT(DISTINCT v.id) FROM chunks c JOIN sources s ON c.source_id = s.id \
                 JOIN evidence_versions v ON c.evidence_version_id = v.id \
                 WHERE s.status = 'ACTIVE' AND v.status IN ('READY', 'TEXT_READY') AND s.id = ?1",
                [&source.id],
                |r| r.get(0),
            )
            .optional()
            .map_err(storage)?;
        files.insert(source.id.clone(), n.unwrap_or(0));
    }
    let listed = sources
        .iter()
        .zip(&statuses)
        .map(|(source, status)| {
            let mut out = report(&connection, &source.id, status == "ACTIVE", lock, now)?;
            out["id"] = json!(source.id);
            out["display_name"] = json!(names.get(&source.id));
            out["path"] = json!(source.path);
            out["status"] = json!(status.to_lowercase());
            out["files"] = json!(files.get(&source.id).copied().unwrap_or(0));
            Ok(out)
        })
        .collect::<Result<Vec<_>>>()?;
    Ok(json!({"sources": listed}))
}
