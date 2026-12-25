//! The chunk-size token counter (`documents/parsing/tokens.py`): the character heuristic, or the embedding model's own
//! byte-pair tokenizer read from the Hugging Face cache, never fetched. Only counts are produced.

use std::collections::HashMap;
use std::path::{Path, PathBuf};

use fancy_regex::Regex;
use serde_json::Value;
use unicode_normalization::UnicodeNormalization;

use super::Unsure;

const MODEL: &str = "Qwen/Qwen3-Embedding-0.6B";
/// The pre-tokenizer pattern this port was checked against.
const PATTERN: &str = r"(?i:'s|'t|'re|'ve|'m|'ll|'d)|[^\r\n\p{L}\p{N}]?\p{L}+|\p{N}| ?[^\s\p{L}\p{N}]+[\r\n]*|\s*[\r\n]+|\s+(?!\S)|\s+";

pub enum Counter {
    Heuristic,
    Bpe(Box<Bpe>),
}

pub struct Bpe {
    split: Regex,
    ranks: HashMap<String, HashMap<String, usize>>,
    added: Vec<String>,
    byte_chars: [char; 256],
    cache: HashMap<String, usize>,
}

impl Counter {
    /// The counter `DOCKET_EMBED_TOKENIZER` names (`setting`), as Python would load it.
    pub fn load(setting: &str) -> Result<Self, Unsure> {
        match setting {
            "heuristic" => Ok(Self::Heuristic),
            MODEL => Bpe::read(&snapshot().ok_or(Unsure("tokenizer_not_cached"))?)
                .map(|bpe| Self::Bpe(Box::new(bpe))),
            _ => Err(Unsure("tokenizer")),
        }
    }

    /// As the index manifest records it.
    pub fn name(&self) -> String {
        match self {
            Self::Heuristic => "heuristic:chars/3".into(),
            Self::Bpe(_) => format!("hf:{MODEL}"),
        }
    }

    pub(crate) fn count(&mut self, text: &str) -> Result<usize, Unsure> {
        match self {
            Self::Heuristic => Ok(text.chars().count().div_ceil(3)),
            Self::Bpe(bpe) => bpe.count(text),
        }
    }
}

/// `tokenizer.json` of the cached `main` revision.
fn snapshot() -> Option<PathBuf> {
    let var = |name: &str| {
        std::env::var_os(name)
            .filter(|v| !v.is_empty())
            .map(PathBuf::from)
    };
    let hub = var("HF_HUB_CACHE")
        .or_else(|| var("HF_HOME").map(|h| h.join("hub")))
        .or_else(|| var("XDG_CACHE_HOME").map(|c| c.join("huggingface/hub")))
        .or_else(|| var("HOME").map(|h| h.join(".cache/huggingface/hub")))?;
    let model = hub.join(format!("models--{}", MODEL.replace('/', "--")));
    let revision = std::fs::read_to_string(model.join("refs/main")).ok()?;
    let file = model
        .join("snapshots")
        .join(revision.trim())
        .join("tokenizer.json");
    file.is_file().then_some(file)
}

/// The printable stand-in of every byte (`bytes_to_unicode` of GPT-2).
fn byte_chars() -> [char; 256] {
    let mut table = ['\0'; 256];
    let mut extra = 0u32;
    for byte in 0..=255u8 {
        table[usize::from(byte)] = if matches!(byte, 33..=126 | 161..=172 | 174..=255) {
            char::from(byte)
        } else {
            extra += 1;
            char::from_u32(255 + extra).unwrap_or('\0')
        };
    }
    table
}

impl Bpe {
    fn read(path: &Path) -> Result<Self, Unsure> {
        let bad = || Unsure("tokenizer_format");
        let bytes = std::fs::read(path).map_err(|_| bad())?;
        let file: Value = serde_json::from_slice(&bytes).map_err(|_| bad())?;
        let pattern = &file["pre_tokenizer"]["pretokenizers"][0]["pattern"]["Regex"];
        if file["normalizer"]["type"] != "NFC"
            || file["model"]["type"] != "BPE"
            || file["pre_tokenizer"]["pretokenizers"][1]["type"] != "ByteLevel"
            || pattern.as_str() != Some(PATTERN)
        {
            return Err(bad());
        }
        let mut ranks: HashMap<String, HashMap<String, usize>> = HashMap::new();
        let merges = file["model"]["merges"].as_array().ok_or_else(bad)?;
        for (rank, merge) in merges.iter().enumerate() {
            let pair = match merge {
                Value::String(line) => line.split_once(' '),
                other => other[0].as_str().zip(other[1].as_str()),
            };
            let (left, right) = pair.ok_or_else(bad)?;
            ranks
                .entry(left.into())
                .or_default()
                .insert(right.into(), rank);
        }
        let added = file["added_tokens"]
            .as_array()
            .ok_or_else(bad)?
            .iter()
            .filter_map(|t| t["content"].as_str().map(String::from))
            .collect();
        Ok(Self {
            split: Regex::new(PATTERN).map_err(|_| bad())?,
            ranks,
            added,
            byte_chars: byte_chars(),
            cache: HashMap::new(),
        })
    }

    fn count(&mut self, text: &str) -> Result<usize, Unsure> {
        let text: String = text.nfc().collect();
        // A special token written out in a document is one token there; not worth porting.
        if self.added.iter().any(|t| text.contains(t.as_str())) {
            return Err(Unsure("special_token"));
        }
        let (mut total, mut end) = (0, 0);
        for found in self.split.find_iter(&text) {
            let found = found.map_err(|_| Unsure("tokenizer_backtracking"))?;
            if found.start() != end {
                return Err(Unsure("tokenizer_gap"));
            }
            end = found.end();
            let piece = found.as_str();
            total += match self.cache.get(piece) {
                Some(n) => *n,
                None => {
                    let n = merged(&self.ranks, &self.byte_chars, piece);
                    self.cache.insert(piece.to_string(), n);
                    n
                }
            };
        }
        if end != text.len() {
            return Err(Unsure("tokenizer_gap"));
        }
        Ok(total)
    }
}

fn merged(
    ranks: &HashMap<String, HashMap<String, usize>>,
    byte_chars: &[char; 256],
    piece: &str,
) -> usize {
    let mut parts: Vec<String> = piece
        .bytes()
        .map(|b| byte_chars[usize::from(b)].to_string())
        .collect();
    loop {
        let best = parts
            .windows(2)
            .filter_map(|w| ranks.get(&w[0])?.get(&w[1]).map(|r| (*r, &w[0], &w[1])))
            .min_by_key(|m| m.0);
        let Some((_, left, right)) = best else {
            return parts.len();
        };
        let (left, right) = (left.clone(), right.clone());
        let mut next = Vec::with_capacity(parts.len());
        let mut i = 0;
        while i < parts.len() {
            if i + 1 < parts.len() && parts[i] == left && parts[i + 1] == right {
                next.push(format!("{left}{right}"));
                i += 2;
            } else {
                next.push(std::mem::take(&mut parts[i]));
                i += 1;
            }
        }
        parts = next;
    }
}
