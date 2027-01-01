//! Experimental TinyASR probe: not part of Docket or KIVON, and nothing depends on it.
//!   tinyasr-probe serve  MODEL VAD LANG THREADS PORT      whisper-server style POST /inference on loopback
//!   tinyasr-probe feed   MODEL VAD LANG THREADS PORT      live preview text, POST /feed?utterance=N (used by --stream-stt tinyasr)
//!   tinyasr-probe stream MODEL VAD LANG THREADS WAV...    pushes 100 ms chunks at real time, one JSON line per file
//!   tinyasr-probe lid    LIDMODEL VAD CANDIDATES 0 WAV... spoken language, one line per file
use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpListener;
use std::time::{Duration, Instant};

use tinyasr::{Event, Models, Options, Session, Transcription, Word};

const MAX_BODY: usize = 4 << 20;

fn pcm(wav: &[u8]) -> Result<Vec<f32>, &'static str> {
    if wav.len() < 12 || &wav[..4] != b"RIFF" || &wav[8..12] != b"WAVE" {
        return Err("not a wav file");
    }
    let mut at = 12;
    let mut format_ok = false;
    while at + 8 <= wav.len() {
        let n = u32::from_le_bytes(wav[at + 4..at + 8].try_into().unwrap()) as usize;
        let body = &wav[at + 8..wav.len().min(at + 8 + n)];
        match &wav[at..at + 4] {
            // PCM, mono, 16 kHz, 16 bit
            b"fmt " => format_ok = body.len() >= 16 && body[0..8] == [1, 0, 1, 0, 0x80, 0x3e, 0, 0] && body[14] == 16,
            b"data" if format_ok => return Ok(body.chunks_exact(2).map(|c| i16::from_le_bytes([c[0], c[1]]) as f32 / 32768.0).collect()),
            _ => {}
        }
        at += 8 + n + (n & 1);
    }
    Err("need 16 kHz mono 16-bit PCM")
}

fn join(words: &[Word]) -> String {
    let mut s = String::new();
    for w in words {
        if !s.is_empty() && !w.join {
            s.push(' ');
        }
        s.push_str(&w.text);
    }
    s
}

fn whole(m: &Models, lang: &str, x: &[f32]) -> Result<String, String> {
    let mut t = Transcription::new(m, lang, 4)?;
    let words = std::env::var("TINYASR_CONTEXT").unwrap_or_default();
    let phrases: Vec<&str> = words.split('|').filter(|p| !p.is_empty()).collect();
    t.set_context_phrases(&phrases, tinyasr::DEFAULT_CONTEXT_SCORE);
    t.push(x);
    t.finish();
    Ok(join(&t.flatten().collect::<Vec<_>>()))
}

fn json_str(s: &str) -> String {
    let mut out = String::from("\"");
    for c in s.chars() {
        match c {
            '"' | '\\' => {
                out.push('\\');
                out.push(c);
            }
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

/// The same rules as voice/tools/local_server.py: when the runtime gives this run a credential, every POST must carry it.
fn allowed(expected: Option<&str>, sent: &str) -> bool {
    match expected {
        None => true,
        Some(t) => t.len() == sent.len() && t.bytes().zip(sent.bytes()).fold(0, |d, (a, b)| d | (a ^ b)) == 0,
    }
}

struct Request {
    method: String,
    path: String,
    body: Vec<u8>,
}

/// One bounded request, or the status that refuses it.
fn read_request(conn: impl Read, token: Option<&str>) -> Result<Request, &'static str> {
    let mut r = BufReader::new(conn).take(16 * 1024); // bounds the headers
    let (mut line, mut len, mut sent) = (String::new(), None, String::new());
    r.read_line(&mut line).map_err(|_| "400 Bad Request")?;
    let mut first = line.split_whitespace().map(str::to_string);
    let (method, path) = (first.next().ok_or("400 Bad Request")?, first.next().ok_or("400 Bad Request")?);
    loop {
        line.clear();
        if r.read_line(&mut line).map_err(|_| "400 Bad Request")? == 0 {
            return Err("400 Bad Request");
        }
        if line == "\r\n" {
            break;
        }
        if let Some((name, value)) = line.split_once(':') {
            if name.eq_ignore_ascii_case("content-length") {
                len = value.trim().parse::<usize>().ok();
            } else if name.eq_ignore_ascii_case("x-docket-token") {
                sent = value.trim().to_string();
            }
        }
    }
    if method == "GET" {
        return Ok(Request { method, path, body: Vec::new() });
    }
    if !allowed(token, &sent) {
        return Err("403 Forbidden");
    }
    let len = len.ok_or("411 Length Required")?;
    if len > MAX_BODY {
        return Err("413 Payload Too Large");
    }
    r.set_limit(len as u64);
    let mut body = vec![0; len];
    r.read_exact(&mut body).map_err(|_| "400 Bad Request")?;
    Ok(Request { method, path, body })
}

/// Loopback only. `answer` gets a POST's path and body and returns the text heard.
fn http(port: u16, mut answer: impl FnMut(&str, &[u8]) -> Result<String, String>) -> std::io::Result<()> {
    let token = std::env::var("DOCKET_VOICE_TOKEN").ok().filter(|t| !t.is_empty());
    for conn in TcpListener::bind(("127.0.0.1", port))?.incoming() {
        let Ok(conn) = conn else { continue };
        let _ = conn.set_read_timeout(Some(Duration::from_secs(10)));
        let _ = conn.set_write_timeout(Some(Duration::from_secs(10)));
        let (status, out) = match read_request(&conn, token.as_deref()) {
            Ok(q) if q.method == "GET" => ("200 OK", String::new()),
            Ok(q) => match answer(&q.path, &q.body) {
                Ok(text) => ("200 OK", format!("{{\"text\":{}}}", json_str(&text))),
                Err(e) => ("400 Bad Request", format!("{{\"error\":{}}}", json_str(&e))),
            },
            Err(status) => (status, String::new()),
        };
        let _ = (&conn).write_all(format!("HTTP/1.1 {status}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{out}", out.len()).as_bytes());
    }
    Ok(())
}

fn serve(m: &Models, lang: &str, port: u16) -> std::io::Result<()> {
    http(port, |_, body| {
        let at = body.windows(4).position(|w| w == b"RIFF").ok_or("no audio")?;
        whole(m, lang, &pcm(&body[at..])?)
    })
}

/// voice/tools/stream_server.py's protocol: POST /feed?utterance=N with the newly captured 16 kHz PCM16; the reply is all that
/// has been heard of utterance N. A new N drops the previous one. The text is for showing only.
fn feed(m: &Models, lang: &str, port: u16) -> std::io::Result<()> {
    let mut live: Option<(String, Session, Vec<Word>, Vec<Word>)> = None; // utterance, session, final words, provisional words
    http(port, |path, body| {
        let n = path.strip_prefix("/feed?utterance=").ok_or("unknown path")?;
        if live.as_ref().is_none_or(|l| l.0 != n) {
            live = Some((n.to_string(), Session::new(m, lang, Options::default())?, Vec::new(), Vec::new()));
        }
        let (_, session, done, open) = live.as_mut().expect("set above");
        let x: Vec<f32> = body.chunks_exact(2).map(|c| i16::from_le_bytes([c[0], c[1]]) as f32 / 32768.0).collect();
        for e in session.push(&x) {
            match e {
                Event::Commit(w) => {
                    done.extend(w);
                    open.clear();
                }
                Event::Replace(w) => *done = w,
                Event::Partial { open: a, tail } => *open = a.into_iter().chain(tail).collect(),
                Event::Eou { .. } => {}
            }
        }
        Ok(join(&done.iter().chain(open.iter()).cloned().collect::<Vec<_>>()))
    })
}

/// Pushes the audio (with 2 s of silence after it) at the speed it was spoken.
fn stream(m: &Models, lang: &str, path: &str) -> Result<String, String> {
    let mut x = pcm(&std::fs::read(path).map_err(|e| e.to_string())?)?;
    let speech_s = x.len() as f64 / 16000.0;
    x.extend(std::iter::repeat_n(0.0, 32000));
    let mut s = Session::new(m, lang, Options::default())?;
    let (mut committed, mut partials, mut first, mut eou, mut last_commit) = (Vec::new(), 0, None, Vec::new(), None);
    let (start, mut busy, mut worst) = (Instant::now(), 0.0f64, 0.0f64);
    for (i, chunk) in x.chunks(1600).enumerate() {
        // a chunk can only be pushed once it has been spoken
        let due = Duration::from_millis(100 * (i as u64 + 1));
        if let Some(wait) = due.checked_sub(start.elapsed()) {
            std::thread::sleep(wait);
        }
        let t = Instant::now();
        let events = s.push(chunk);
        let took = t.elapsed().as_secs_f64();
        busy += took;
        worst = worst.max(took);
        for e in events {
            let now = start.elapsed().as_secs_f64();
            match e {
                Event::Partial { open, tail } if !(open.is_empty() && tail.is_empty()) => {
                    partials += 1;
                    first.get_or_insert(now);
                }
                Event::Commit(w) => {
                    committed.extend(w);
                    last_commit = Some(now);
                }
                Event::Replace(w) => committed = w,
                Event::Eou { p, .. } => eou.push((now, p)),
                Event::Partial { .. } => {}
            }
        }
    }
    for e in s.finish() {
        match e {
            Event::Commit(w) => committed.extend(w),
            Event::Replace(w) => committed = w,
            _ => {}
        }
    }
    let eou = eou.iter().map(|(t, p)| format!("[{t:.3},{p:.3}]")).collect::<Vec<_>>().join(",");
    let ends = committed.iter().map(|w| format!("{:.3}", w.end)).collect::<Vec<_>>().join(",");
    let opt = |v: Option<f64>| v.map_or("null".into(), |v| format!("{v:.3}"));
    Ok(format!(
        "{{\"file\":{},\"speech_s\":{speech_s:.3},\"first_partial_s\":{},\"last_commit_s\":{},\"partials\":{partials},\"eou\":[{eou}],\"busy_s\":{busy:.3},\"ends\":[{ends}],\"worst_push_ms\":{:.0},\"text\":{}}}",
        json_str(path), opt(first), opt(last_commit), worst * 1000.0, json_str(&join(&committed))
    ))
}

fn rss_mb() -> String {
    std::fs::read_to_string("/proc/self/status").unwrap_or_default().lines().filter(|l| l.starts_with("VmRSS") || l.starts_with("VmHWM")).collect::<Vec<_>>().join("; ")
}

fn main() -> Result<(), String> {
    let a: Vec<String> = std::env::args().skip(1).collect();
    if a.len() < 6 {
        return Err("usage: serve|feed|stream|lid MODEL VAD LANG THREADS PORT|WAV...".into());
    }
    if a[0] == "lid" {
        // lid MODEL VAD CANDIDATES 0 WAV...
        let mut lid = tinyasr::lid::Model::from_bytes(&std::fs::read(&a[1]).map_err(|e| e.to_string())?)?;
        lid.set_vad(&std::fs::read(&a[2]).map_err(|e| e.to_string())?)?;
        let candidates: Vec<&str> = a[3].split(',').collect();
        for f in &a[5..] {
            let x = pcm(&std::fs::read(f).map_err(|e| e.to_string())?)?;
            let t = Instant::now();
            let found = lid.detect(&x, &candidates);
            let (lang, p) = found.map_or(("none".to_string(), 0.0), |(l, p)| (l.to_string(), p));
            println!("{f}\t{lang}\t{p:.3}\t{:.0}", t.elapsed().as_secs_f64() * 1000.0);
        }
        eprintln!("{}", rss_mb());
        return Ok(());
    }
    let t = Instant::now();
    let mut m = Models::load_file(&a[1], &a[2])?;
    m.set_threads(a[4].parse().map_err(|_| "threads")?);
    eprintln!("loaded in {:.3} s; {}; languages {:?}", t.elapsed().as_secs_f64(), rss_mb(), m.langs());
    match a[0].as_str() {
        "serve" => serve(&m, &a[3], a[5].parse().map_err(|_| "port")?).map_err(|e| e.to_string()),
        "feed" => feed(&m, &a[3], a[5].parse().map_err(|_| "port")?).map_err(|e| e.to_string()),
        "stream" => {
            for f in &a[5..] {
                println!("{}", stream(&m, &a[3], f)?);
            }
            eprintln!("after: {}", rss_mb());
            Ok(())
        }
        _ => Err("unknown mode".into()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn wav(rate: u32, samples: &[i16]) -> Vec<u8> {
        let mut w = b"RIFF\0\0\0\0WAVEfmt \x10\0\0\0\x01\0\x01\0".to_vec();
        w.extend(rate.to_le_bytes());
        w.extend((rate * 2).to_le_bytes());
        w.extend([2, 0, 16, 0]);
        w.extend(b"data");
        w.extend((samples.len() as u32 * 2).to_le_bytes());
        w.extend(samples.iter().flat_map(|s| s.to_le_bytes()));
        w
    }

    #[test]
    fn reads_only_the_format_the_models_take() {
        assert_eq!(pcm(&wav(16000, &[0, 16384, -32768])).unwrap(), vec![0.0, 0.5, -1.0]);
        assert!(pcm(&wav(48000, &[0])).is_err());
        assert!(pcm(b"RIFF").is_err());
        assert!(pcm(&wav(16000, &[1, 2])[..20]).is_err());
    }

    #[test]
    fn a_post_needs_this_runs_credential() {
        let post = |extra: &str| format!("POST /feed?utterance=1 HTTP/1.1\r\n{extra}Content-Length: 2\r\n\r\nab");
        let read = |q: String| read_request(q.as_bytes(), Some("secret")).map(|q| q.body);
        assert_eq!(read(post("X-Docket-Token: secret\r\n")), Ok(b"ab".to_vec()));
        assert_eq!(read(post("")), Err("403 Forbidden"));
        assert_eq!(read(post("X-Docket-Token: wrong!\r\n")), Err("403 Forbidden"));
        assert!(read("GET / HTTP/1.1\r\n\r\n".into()).is_ok());
        assert_eq!(read_request("POST / HTTP/1.1\r\nContent-Length: 99999999\r\n\r\n".as_bytes(), None).map(|q| q.body), Err("413 Payload Too Large"));
    }

    #[test]
    fn replies_are_valid_json_strings() {
        assert_eq!(json_str("a\"b\\c\n"), "\"a\\\"b\\\\c\\u000a\"");
    }
}
