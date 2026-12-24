//! The cheap signature check before a parser sees a file (`documents/parsing/filecheck.py`), and the extensions
//! discovery and import accept (`documents/ingestion/pipeline.py`).

use std::fs::File;
use std::io::{self, Read};
use std::path::Path;

/// `DISCOVERABLE_EXTENSIONS`: everything read, plus `xlsm`, which is found only to be refused by name.
pub const DISCOVERABLE_EXTENSIONS: &[&str] = &[
    "csv", "doc", "docx", "eml", "htm", "html", "mbox", "md", "pdf", "ppt", "pptx", "rtf", "txt",
    "xls", "xlsm", "xlsx",
];

const TEXT_EXTENSIONS: &[&str] = &["csv", "htm", "html", "md", "txt"];

/// `Path(name).suffix` without the dot, lowercased; empty for `.profile` and `name.`.
pub fn suffix(name: &str) -> String {
    match name.rfind('.') {
        Some(dot) if dot > 0 && dot + 1 < name.len() => name[dot + 1..].to_lowercase(),
        _ => String::new(),
    }
}

pub fn discoverable(name: &str) -> bool {
    DISCOVERABLE_EXTENSIONS.contains(&suffix(name).as_str())
}

/// Whether the first bytes contradict the extension. Extensions without a known signature are never refused.
pub fn signature_contradicts(path: &Path) -> io::Result<bool> {
    let name = path.file_name().unwrap_or_default().to_string_lossy();
    let suffix = suffix(&name);
    let head = |limit: u64| -> io::Result<Vec<u8>> {
        let mut bytes = Vec::new();
        File::open(path)?.take(limit).read_to_end(&mut bytes)?;
        Ok(bytes)
    };
    Ok(match suffix.as_str() {
        "eml" | "mbox" => {
            let head = head(65_536)?;
            !head.is_empty()
                && (!is_text(&head)
                    || (suffix == "mbox" && !head.starts_with(b"From "))
                    || (suffix == "eml" && !has_mail_header(&head)))
        }
        s if TEXT_EXTENSIONS.contains(&s) => !is_text(&head(65_536)?),
        "pdf" => !head(1024)?.windows(5).any(|w| w == b"%PDF-"),
        "docx" | "xlsx" | "pptx" => {
            let head = head(1024)?;
            ![b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"]
                .iter()
                .any(|sig| head.starts_with(*sig))
        }
        _ => false,
    })
}

fn has_mail_header(head: &[u8]) -> bool {
    const HEADERS: &[&[u8]] = &[
        b"from:",
        b"to:",
        b"subject:",
        b"date:",
        b"mime-version:",
        b"message-id:",
    ];
    head.split(|b| *b == b'\n' || *b == b'\r').any(|line| {
        HEADERS
            .iter()
            .any(|h| line.len() >= h.len() && line[..h.len()].eq_ignore_ascii_case(h))
    })
}

/// `is_text_bytes`: not a known binary, no NUL and under one percent control characters once decoded.
fn is_text(data: &[u8]) -> bool {
    const BINARY: &[&[u8]] = &[
        b"%PDF-",
        b"PK\x03\x04",
        b"\x7fELF",
        b"\x89PNG",
        b"\xff\xd8\xff",
    ];
    if BINARY.iter().any(|magic| data.starts_with(magic)) {
        return false;
    }
    let text = decode(data);
    if text.is_empty() {
        return true;
    }
    let controls = text
        .iter()
        .filter(|c| **c < 32 && !matches!(**c, 9 | 10 | 12 | 13))
        .count();
    !text.contains(&0) && controls * 100 < text.len()
}

/// The code points `decode_text` would produce, as far as the control-character test can tell them apart.
fn decode(data: &[u8]) -> Vec<u32> {
    let utf32 = |body: &[u8], little: bool| -> Vec<u32> {
        body.chunks(4)
            .map(|c| match <[u8; 4]>::try_from(c) {
                Ok(c) if little => u32::from_le_bytes(c),
                Ok(c) => u32::from_be_bytes(c),
                Err(_) => 0xFFFD,
            })
            .collect()
    };
    let utf16 = |body: &[u8], little: bool| -> Vec<u32> {
        let units = body.chunks(2).map(|c| match <[u8; 2]>::try_from(c) {
            Ok(c) if little => u16::from_le_bytes(c),
            Ok(c) => u16::from_be_bytes(c),
            Err(_) => 0xFFFD,
        });
        char::decode_utf16(units)
            .map(|c| c.map_or(0xFFFD, u32::from))
            .collect()
    };
    // Invalid UTF-8 falls back to cp1252, where every byte below 32 keeps its value and nothing else falls below 32.
    let bytes = |body: &[u8]| -> Vec<u32> {
        match std::str::from_utf8(body) {
            Ok(text) => text.chars().map(u32::from).collect(),
            Err(_) => body.iter().map(|b| u32::from(*b)).collect(),
        }
    };
    if let Some(body) = data.strip_prefix(b"\xff\xfe\x00\x00") {
        return utf32(body, true);
    }
    if let Some(body) = data.strip_prefix(b"\x00\x00\xfe\xff") {
        return utf32(body, false);
    }
    if let Some(body) = data.strip_prefix(b"\xef\xbb\xbf") {
        return bytes(body);
    }
    if let Some(body) = data.strip_prefix(b"\xff\xfe") {
        return utf16(body, true);
    }
    if let Some(body) = data.strip_prefix(b"\xfe\xff") {
        return utf16(body, false);
    }
    let sample = &data[..data.len().min(4096)];
    if sample.len() >= 4 && sample.contains(&0) {
        let zeros = |from: usize| {
            let half: Vec<&u8> = sample.iter().skip(from).step_by(2).collect();
            half.iter().filter(|b| ***b == 0).count() as f64 / half.len() as f64
        };
        let (even, odd) = (zeros(0), zeros(1));
        if odd > 0.6 && even < 0.1 {
            return utf16(data, true);
        }
        if even > 0.6 && odd < 0.1 {
            return utf16(data, false);
        }
    }
    bytes(data)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn bytes_that_contradict_the_extension_are_refused() {
        let dir = tempfile::tempdir().unwrap();
        let check = |name: &str, bytes: &[u8]| {
            let path = dir.path().join(name);
            std::fs::write(&path, bytes).unwrap();
            signature_contradicts(&path).unwrap()
        };
        assert!(check("a.pdf", b"just words"));
        assert!(!check("b.pdf", b"junk\n%PDF-1.7"));
        assert!(check("a.docx", b"%PDF-1.7"));
        assert!(!check("b.docx", b"PK\x03\x04rest"));
        assert!(check("a.txt", b"\x00\x01\x02\x03"));
        assert!(!check("b.txt", "caf\u{e9}\n".as_bytes()));
        assert!(!check("c.txt", b"\xff\xfeh\x00i\x00"));
        assert!(!check("d.txt", b"caf\xe9"));
        assert!(!check("e.txt", b""));
        assert!(check("a.mbox", b"Subject: no separator\n"));
        assert!(!check("a.eml", b"X-A: 1\nSubject: hi\n\nbody"));
        assert!(!check("a.doc", b"anything"));
        assert_eq!(suffix(".profile"), "");
        assert_eq!(suffix("A.PDF"), "pdf");
    }
}
