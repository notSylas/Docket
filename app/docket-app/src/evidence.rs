//! Bounded, single-flight evidence reads. Document content is data, never instructions.
use crate::backend::Event;
use docket_proto::{
    client,
    evidence::{EvidenceRequest, EvidenceResponse},
};
use eframe::egui;
use std::{
    io::{self, Read},
    path::{Path, PathBuf},
    sync::{
        atomic::{AtomicU64, Ordering},
        mpsc::{channel, Sender},
        Arc,
    },
    time::Duration,
};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ReadError {
    ServiceUnavailable,
    Timeout,
    InvalidResponse,
    InvalidRequest,
}
pub type ReadResult = Result<EvidenceResponse, ReadError>;

pub fn fetch(socket: &Path, req: &EvidenceRequest) -> ReadResult {
    let body = serde_json::to_string(req).map_err(|_| ReadError::InvalidRequest)?;
    let response = client::post_json(
        socket,
        "/v1/evidence/get",
        &body,
        None,
        Duration::from_secs(4),
    )
    .map_err(io_error)?;
    match response.status {
        200 => {}
        404 => return Ok(EvidenceResponse::Unsupported),
        400 => return Err(ReadError::InvalidRequest),
        _ => return Err(ReadError::ServiceUnavailable),
    }
    let mut bytes = Vec::new();
    response
        .body
        .take(128 * 1024 + 1)
        .read_to_end(&mut bytes)
        .map_err(io_error)?;
    if bytes.len() > 128 * 1024 {
        return Err(ReadError::InvalidResponse);
    }
    let result: EvidenceResponse =
        serde_json::from_slice(&bytes).map_err(|_| ReadError::InvalidResponse)?;
    if let EvidenceResponse::Ok(ok) = &result {
        let p = &ok.passage;
        let neighbours = ok.context_before.iter().chain(&ok.context_after);
        if p.text.chars().count() > 4000
            || ok.context_before.len() > usize::from(req.before.unwrap_or(1))
            || ok.context_after.len() > usize::from(req.after.unwrap_or(1))
            || neighbours.clone().any(|n| {
                n.text.chars().count() > 2000
                    || n.source_id != p.source_id
                    || n.evidence_version_id != p.evidence_version_id
            })
            || p.text.chars().count() + neighbours.map(|n| n.text.chars().count()).sum::<usize>()
                > 16000
        {
            return Err(ReadError::InvalidResponse);
        }
    }
    Ok(result)
}
fn io_error(e: io::Error) -> ReadError {
    // Transport timeout remains distinct from the daemon's typed timeout.
    if matches!(
        e.kind(),
        io::ErrorKind::TimedOut | io::ErrorKind::WouldBlock
    ) {
        ReadError::Timeout
    } else {
        ReadError::ServiceUnavailable
    }
}

struct Job {
    generation: u64,
    request: EvidenceRequest,
}
/// One background reader per Backend. Switching invalidates both queued work
/// and replies; an already-started blocking read is bounded by the socket timeout.
pub struct Reader {
    tx: Sender<Job>,
    epoch: Arc<AtomicU64>,
}
impl Reader {
    pub fn new(socket: PathBuf, events: Sender<Event>, ctx: egui::Context) -> Self {
        let (tx, rx) = channel::<Job>();
        let epoch = Arc::new(AtomicU64::new(0));
        let current = epoch.clone();
        std::thread::spawn(move || {
            while let Ok(mut job) = rx.recv() {
                while let Ok(newer) = rx.try_recv() {
                    job = newer;
                }
                for attempt in 0..=3 {
                    if current.load(Ordering::Acquire) != job.generation {
                        break;
                    }
                    let result = fetch(&socket, &job.request);
                    if current.load(Ordering::Acquire) != job.generation {
                        break;
                    }
                    if matches!(result, Ok(EvidenceResponse::Busy)) && attempt < 3 {
                        for _ in 0..6 {
                            if current.load(Ordering::Acquire) != job.generation {
                                break;
                            }
                            std::thread::sleep(Duration::from_millis(50));
                        }
                        continue;
                    }
                    if events
                        .send(Event::Evidence {
                            generation: job.generation,
                            result,
                        })
                        .is_err()
                    {
                        return;
                    }
                    ctx.request_repaint();
                    break;
                }
            }
        });
        Self { tx, epoch }
    }
    pub fn invalidate(&self) -> u64 {
        self.epoch.fetch_add(1, Ordering::AcqRel) + 1
    }
    pub fn request(&self, request: EvidenceRequest) -> u64 {
        let generation = self.invalidate();
        let _ = self.tx.send(Job {
            generation,
            request,
        });
        generation
    }
}
impl Drop for Reader {
    fn drop(&mut self) {
        self.invalidate();
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::{json, Value};
    use std::{io::Write, os::unix::net::UnixListener, sync::Mutex, time::Instant};
    static NEXT: AtomicU64 = AtomicU64::new(0);
    struct Server {
        dir: PathBuf,
        path: PathBuf,
        records: Arc<Mutex<Vec<(Instant, Value)>>>,
        join: Option<std::thread::JoinHandle<()>>,
    }
    impl Server {
        fn new(replies: Vec<(String, u64)>) -> Self {
            let dir = std::env::temp_dir().join(format!(
                "docket-c4-{}-{}",
                std::process::id(),
                NEXT.fetch_add(1, Ordering::Relaxed)
            ));
            std::fs::create_dir(&dir).unwrap();
            let path = dir.join("s");
            let listener = UnixListener::bind(&path).unwrap();
            listener.set_nonblocking(true).unwrap();
            let records = Arc::new(Mutex::new(Vec::new()));
            let seen = records.clone();
            let join = std::thread::spawn(move || {
                for (body, delay) in replies {
                    let until = Instant::now() + Duration::from_secs(5);
                    let mut stream = loop {
                        match listener.accept() {
                            Ok((s, _)) => break s,
                            Err(e) if e.kind() == io::ErrorKind::WouldBlock => {
                                assert!(Instant::now() < until, "request never arrived");
                                std::thread::sleep(Duration::from_millis(5));
                            }
                            Err(e) => panic!("{e}"),
                        }
                    };
                    stream
                        .set_read_timeout(Some(Duration::from_secs(2)))
                        .unwrap();
                    let mut header = Vec::new();
                    while !header.ends_with(b"\r\n\r\n") {
                        let mut b = [0];
                        stream.read_exact(&mut b).unwrap();
                        header.push(b[0]);
                        assert!(header.len() < 8192);
                    }
                    let header = String::from_utf8(header).unwrap();
                    assert!(header.starts_with("POST /v1/evidence/get "));
                    let len: usize = header
                        .lines()
                        .find_map(|l| l.strip_prefix("Content-Length: "))
                        .unwrap()
                        .parse()
                        .unwrap();
                    let mut request = vec![0; len];
                    stream.read_exact(&mut request).unwrap();
                    seen.lock()
                        .unwrap()
                        .push((Instant::now(), serde_json::from_slice(&request).unwrap()));
                    std::thread::sleep(Duration::from_millis(delay));
                    let _ = write!(
                        stream,
                        "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
                        body.len(),
                        body
                    );
                }
            });
            Self {
                dir,
                path,
                records,
                join: Some(join),
            }
        }
    }
    impl Drop for Server {
        fn drop(&mut self) {
            if let Some(j) = self.join.take() {
                j.join().unwrap();
            }
            let _ = std::fs::remove_file(&self.path);
            let _ = std::fs::remove_dir(&self.dir);
        }
    }
    fn req(chunk: &str) -> EvidenceRequest {
        EvidenceRequest {
            task_id: "completed-task".into(),
            chunk_id: chunk.into(),
            before: Some(1),
            after: Some(1),
        }
    }
    fn ok() -> Value {
        json!({"outcome":"ok","untrusted_content":true,"passage":{"chunk_id":"c","source_id":"s","evidence_version_id":"v","ordinal":1,"source_display_name":"file.txt","text":"text"},"context_before":[],"context_after":[]})
    }
    #[test]
    fn request_contains_only_task_chunk_and_fixed_bounds() {
        let s = Server::new(vec![(ok().to_string(), 0)]);
        assert!(fetch(&s.path, &req("c")).unwrap().is_ok());
        assert_eq!(
            s.records.lock().unwrap()[0].1,
            json!({"task_id":"completed-task","chunk_id":"c","before":1,"after":1})
        );
    }
    #[test]
    fn busy_retries_are_bounded_spaced_and_manual_after_exhaustion() {
        let s = Server::new(vec![(json!({"outcome":"busy"}).to_string(), 0); 4]);
        let (tx, rx) = channel();
        let reader = Reader::new(s.path.clone(), tx, egui::Context::default());
        let generation = reader.request(req("c"));
        assert!(
            matches!(rx.recv_timeout(Duration::from_secs(3)).unwrap(),Event::Evidence{generation:g,result:Ok(EvidenceResponse::Busy)} if g==generation)
        );
        let records = s.records.lock().unwrap();
        assert_eq!(records.len(), 4);
        for pair in records.windows(2) {
            assert!(pair[1].0.duration_since(pair[0].0) >= Duration::from_millis(250));
        }
    }
    #[test]
    fn busy_can_recover_without_parallel_reads() {
        let s = Server::new(vec![
            (json!({"outcome":"busy"}).to_string(), 0),
            (ok().to_string(), 0),
        ]);
        let (tx, rx) = channel();
        let r = Reader::new(s.path.clone(), tx, egui::Context::default());
        r.request(req("c"));
        assert!(matches!(
            rx.recv_timeout(Duration::from_secs(3)).unwrap(),
            Event::Evidence {
                result: Ok(EvidenceResponse::Ok(_)),
                ..
            }
        ));
        assert_eq!(s.records.lock().unwrap().len(), 2);
    }
    #[test]
    fn switching_discards_obsolete_response_and_sends_only_latest_selection() {
        let s = Server::new(vec![(ok().to_string(), 180), (ok().to_string(), 0)]);
        let (tx, rx) = channel();
        let r = Reader::new(s.path.clone(), tx, egui::Context::default());
        r.request(req("old"));
        let until = Instant::now() + Duration::from_secs(2);
        while s.records.lock().unwrap().is_empty() {
            assert!(Instant::now() < until);
            std::thread::sleep(Duration::from_millis(5));
        }
        r.request(req("skipped"));
        let current = r.request(req("current"));
        assert!(
            matches!(rx.recv_timeout(Duration::from_secs(3)).unwrap(),Event::Evidence{generation:g,..} if g==current)
        );
        assert!(rx.try_recv().is_err());
        let records = s.records.lock().unwrap();
        assert_eq!(records[1].1["chunk_id"], "current");
        assert_eq!(records.len(), 2);
    }
    #[test]
    fn closed_selection_drops_reply_and_stops_busy_retry() {
        let s = Server::new(vec![(json!({"outcome":"busy"}).to_string(), 100)]);
        let (tx, rx) = channel();
        let r = Reader::new(s.path.clone(), tx, egui::Context::default());
        r.request(req("old"));
        let until = Instant::now() + Duration::from_secs(2);
        while s.records.lock().unwrap().is_empty() {
            assert!(Instant::now() < until);
            std::thread::sleep(Duration::from_millis(5));
        }
        r.invalidate();
        assert!(rx.recv_timeout(Duration::from_millis(450)).is_err());
        assert_eq!(s.records.lock().unwrap().len(), 1);
    }
    #[test]
    fn reject_oversized_invalid_and_cross_version_responses() {
        let mut wrong = ok();
        wrong["context_before"] = json!([{"chunk_id":"foreign","source_id":"s","evidence_version_id":"OTHER","ordinal":0,"source_display_name":"secret","text":"foreign text"}]);
        for body in [
            "bad json".into(),
            "x".repeat(128 * 1024 + 1),
            wrong.to_string(),
        ] {
            let s = Server::new(vec![(body, 0)]);
            assert_eq!(fetch(&s.path, &req("c")), Err(ReadError::InvalidResponse));
        }
    }
    #[test]
    fn all_typed_failures_and_unknown_outcomes_remain_non_success() {
        for outcome in [
            "not_cited",
            "not_found",
            "source_unavailable",
            "superseded",
            "busy",
            "timeout",
            "unsupported",
            "worker_unavailable",
            "future",
        ] {
            let s = Server::new(vec![(json!({"outcome":outcome}).to_string(), 0)]);
            assert!(!fetch(&s.path, &req("c")).unwrap().is_ok());
        }
    }
}
