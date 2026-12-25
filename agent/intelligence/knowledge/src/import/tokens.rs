//! The chunk-size token counter an import runs with (`documents/parsing/tokens.py`): the character heuristic, or the
//! embedding model's own tokenizer read from the Hugging Face cache, never fetched.

use std::sync::Arc;

use super::Unsure;
use crate::tokens::{EmbeddingTokenizer, DEFAULT_EMBED_TOKENIZER};

pub enum Counter {
    Heuristic,
    Exact(Arc<EmbeddingTokenizer>),
}

impl Counter {
    /// The counter `DOCKET_EMBED_TOKENIZER` names (`setting`), as Python would load it.
    pub fn load(setting: &str) -> Result<Self, Unsure> {
        match setting {
            "heuristic" => Ok(Self::Heuristic),
            DEFAULT_EMBED_TOKENIZER => EmbeddingTokenizer::cached(setting)
                .map(Self::Exact)
                .ok_or(Unsure("tokenizer_not_cached")),
            _ => Err(Unsure("tokenizer")),
        }
    }

    /// As the index manifest records it.
    pub fn name(&self) -> String {
        match self {
            Self::Heuristic => "heuristic:chars/3,symbols/2,bytes/2".into(),
            Self::Exact(_) => format!("hf:{DEFAULT_EMBED_TOKENIZER}"),
        }
    }

    pub(crate) fn count(&self, text: &str) -> Result<usize, Unsure> {
        match self {
            Self::Heuristic => Ok(crate::office::heuristic(text)),
            Self::Exact(tokenizer) => tokenizer.count(text).ok_or(Unsure("tokenizer_count")),
        }
    }

    /// The same counter for the Excel and PowerPoint readers.
    pub(crate) fn office(&self) -> crate::office::Counter<'_> {
        match self {
            Self::Heuristic => crate::office::Counter::Heuristic,
            Self::Exact(tokenizer) => crate::office::Counter::Exact(tokenizer),
        }
    }
}
