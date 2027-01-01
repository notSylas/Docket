//! Experimental TinyASR probe: not part of Docket or KIVON, and nothing depends on it.
//!   tinyasr-probe serve  MODEL VAD LANG THREADS PORT      whisper-server style POST /inference on loopback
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

fn serve(m: &Models, lang: &str, port: u16) -> std::io::Result<()> {
    let listener = TcpListener::bind(("127.0.0.1", port))?;
    for conn in listener.incoming() {
        let Ok(conn) = conn else { continue };
        let _ = conn.set_read_timeout(Some(Duration::from_secs(10)));
        let mut r = BufReader::new(&conn);
        let (mut line, mut len) = (String::new(), 0usize);
        loop {
            line.clear();
            if (&mut r).take(8192).read_line(&mut line).unwrap_or(0) == 0 || line == "\r\n" {
                break;
            }
            if let Some(v) = line.to_ascii_lowercase().strip_prefix("content-length:") {
                len = v.trim().parse().unwrap_or(0);
            }
        }
        let reply = if len == 0 || len > MAX_BODY {
            Err("bad length".to_string())
        } else {
            let mut body = vec![0; len];
            r.read_exact(&mut body).map_err(|e| e.to_string()).and_then(|_| {
                let at = body.windows(4).position(|w| w == b"RIFF").ok_or("no audio")?;
                whole(m, lang, &pcm(&body[at..])?)
            })
        };
        let (status, out) = match reply {
            Ok(text) => ("200 OK", format!("{{\"text\":{}}}", json_str(&text))),
            Err(e) => ("400 Bad Request", format!("{{\"error\":{}}}", json_str(&e))),
        };
        let _ = (&conn).write_all(format!("HTTP/1.1 {status}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{out}", out.len()).as_bytes());
    }
    Ok(())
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
        return Err("usage: serve|stream|lid MODEL VAD LANG THREADS PORT|WAV...".into());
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
    fn replies_are_valid_json_strings() {
        assert_eq!(json_str("a\"b\\c\n"), "\"a\\\"b\\\\c\\u000a\"");
    }
}
