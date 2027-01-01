//! Chunk sizes counted as the Python package counts them: with the embedding model's own tokenizer
//! (`documents/parsing/tokens.py`), read from the Hugging Face cache Python uses. Nothing is ever downloaded; when the
//! file is not there the loader answers `None` and the caller decides what that means.

use std::ffi::OsString;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};

/// The default of the Python setting `embed_tokenizer` (`DOCKET_EMBED_TOKENIZER`).
pub const DEFAULT_EMBED_TOKENIZER: &str = "Qwen/Qwen3-Embedding-0.6B";

pub struct EmbeddingTokenizer(tokenizers::Tokenizer);

/// The last tokenizer loaded, by file: reading one takes a noticeable part of a second.
static LOADED: Mutex<Option<(PathBuf, Arc<EmbeddingTokenizer>)>> = Mutex::new(None);

impl EmbeddingTokenizer {
    /// Reads a `tokenizer.json`.
    pub fn from_file(path: &Path) -> Option<Self> {
        let mut tokenizer = tokenizers::Tokenizer::from_file(path).ok()?;
        // Counting is of the whole text, whatever the file says about model inputs.
        tokenizer.with_padding(None);
        tokenizer.with_truncation(None).ok()?;
        Some(Self(tokenizer))
    }

    /// The tokenizer of `model` (a hub name such as [`DEFAULT_EMBED_TOKENIZER`], or a folder), from the local cache.
    pub fn cached(model: &str) -> Option<Arc<Self>> {
        let path = tokenizer_file(model, |name| std::env::var_os(name))?;
        let mut loaded = LOADED.lock().unwrap_or_else(|held| held.into_inner());
        if let Some((known, tokenizer)) = loaded.as_ref() {
            if *known == path {
                return Some(tokenizer.clone());
            }
        }
        let tokenizer = Arc::new(Self::from_file(&path)?);
        *loaded = Some((path, tokenizer.clone()));
        Some(tokenizer)
    }

    /// `len(tokenizer.encode(text, add_special_tokens=False))`; `None` if the text cannot be encoded.
    pub fn count(&self, text: &str) -> Option<usize> {
        self.0.encode_fast(text, false).ok().map(|e| e.len())
    }
}

/// Where `huggingface_hub` keeps the `tokenizer.json` of `model`'s `main` revision.
fn tokenizer_file(model: &str, env: impl Fn(&str) -> Option<OsString>) -> Option<PathBuf> {
    let folder = Path::new(model).join("tokenizer.json");
    if folder.is_file() {
        return Some(folder);
    }
    let plain =
        |part: &str| !part.is_empty() && part != "." && part != ".." && !part.contains('\\');
    if model.split('/').count() > 2 || !model.split('/').all(plain) {
        return None;
    }
    let set = |name: &str| env(name).filter(|v| !v.is_empty()).map(PathBuf::from);
    let hub = set("HF_HUB_CACHE")
        .or_else(|| set("HUGGINGFACE_HUB_CACHE"))
        .or_else(|| set("HF_HOME").map(|home| home.join("hub")))
        .or_else(|| set("XDG_CACHE_HOME").map(|cache| cache.join("huggingface/hub")))
        .or_else(|| {
            let var = |name: &str| env(name).map(Into::into);
            docket_platform::places::home(&var).map(|home| home.join(".cache/huggingface/hub"))
        })?;
    let repository = hub.join(format!("models--{}", model.replace('/', "--")));
    let revision = std::fs::read_to_string(repository.join("refs/main")).ok()?;
    let revision = revision.trim();
    if !plain(revision) || revision.contains('/') {
        return None;
    }
    let file = repository
        .join("snapshots")
        .join(revision)
        .join("tokenizer.json");
    file.is_file().then_some(file)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn finds_the_cached_main_revision_and_nothing_else() {
        let root = std::env::temp_dir().join(format!("docket-tokens-{}", std::process::id()));
        let repository = root.join("hub/models--org--model");
        std::fs::create_dir_all(repository.join("refs")).unwrap();
        std::fs::create_dir_all(repository.join("snapshots/abc")).unwrap();
        std::fs::write(repository.join("refs/main"), "abc").unwrap();
        let env = |name: &str| (name == "HF_HOME").then(|| root.clone().into_os_string());
        assert_eq!(tokenizer_file("org/model", env), None);
        let file = repository.join("snapshots/abc/tokenizer.json");
        std::fs::write(&file, "{}").unwrap();
        assert_eq!(tokenizer_file("org/model", env), Some(file.clone()));
        assert_eq!(tokenizer_file("org/other", env), None);
        assert_eq!(tokenizer_file("../model", env), None);
        assert!(EmbeddingTokenizer::from_file(&file).is_none());
        std::fs::remove_dir_all(root).unwrap();
    }
}
