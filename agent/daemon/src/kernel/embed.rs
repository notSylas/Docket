//! Meaning-based candidates for memory, from the embedding model the document library already uses, on loopback. A vector
//! is a hint about which saved facts to look at: it never decides who something is about or what may be done. Vectors
//! are held in memory only, so nothing new reaches the disk.

use std::net::SocketAddr;
use std::time::Duration;
use tokio::io::{AsyncReadExt, AsyncWriteExt};

/// qwen3-embedding is trained to have the question, and only the question, introduced like this.
const ASK: &str =
    "Instruct: Given a question or remark, retrieve the saved note that answers it\nQuery: ";

#[derive(Debug, Clone)]
pub struct Embedder {
    pub addr: SocketAddr,
    pub name: String,
}

impl Embedder {
    pub async fn question(&self, text: &str) -> Option<Vec<f32>> {
        self.embed(&[format!("{ASK}{text}")]).await?.pop()
    }

    /// Unit vectors, one per text. `None` when the model is not there: the caller carries on with words alone.
    pub async fn embed(&self, texts: &[String]) -> Option<Vec<Vec<f32>>> {
        let body = serde_json::json!({"model": self.name, "input": texts, "keep_alive": crate::inference::embed_keep_alive()})
            .to_string();
        let head = format!("POST /api/embed HTTP/1.1\r\nHost: {}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n", self.addr, body.len());
        let call = async {
            let mut s = tokio::net::TcpStream::connect(self.addr).await.ok()?;
            s.write_all(head.as_bytes()).await.ok()?;
            s.write_all(body.as_bytes()).await.ok()?;
            let mut raw = Vec::new();
            s.take(64 << 20).read_to_end(&mut raw).await.ok()?;
            Self::vectors(&raw, texts.len())
        };
        tokio::time::timeout(Duration::from_secs(20), call)
            .await
            .ok()?
    }

    /// The `count` unit vectors of a raw HTTP reply to `/api/embed`.
    pub(crate) fn vectors(raw: &[u8], count: usize) -> Option<Vec<Vec<f32>>> {
        let v: serde_json::Value = serde_json::from_slice(&super::model::body_of(raw)?).ok()?;
        v["embeddings"]
            .as_array()?
            .iter()
            .map(|e| {
                let v: Vec<f32> = e
                    .as_array()?
                    .iter()
                    .map(|x| x.as_f64().map(|x| x as f32))
                    .collect::<Option<_>>()?;
                let n = v.iter().map(|x| x * x).sum::<f32>().sqrt();
                (n > 0.0).then(|| v.iter().map(|x| x / n).collect())
            })
            .collect::<Option<Vec<Vec<f32>>>>()
            .filter(|v| v.len() == count)
    }
}
