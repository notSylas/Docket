//! Lines from a child process, read without letting it decide how much memory they take.

use tokio::io::{AsyncBufRead, AsyncBufReadExt};

#[derive(Debug, PartialEq, Eq)]
pub enum Line {
    End,
    Whole,
    /// Longer than allowed: `line` holds the first `max` bytes and the rest was thrown away.
    Cut,
}

/// The next line, without its newline, into `line`.
pub async fn read_line(
    reader: &mut (impl AsyncBufRead + Unpin),
    line: &mut Vec<u8>,
    max: usize,
) -> std::io::Result<Line> {
    line.clear();
    let (mut seen, mut cut) = (false, false);
    loop {
        let chunk = reader.fill_buf().await?;
        if chunk.is_empty() {
            return Ok(match (seen, cut) {
                (false, _) => Line::End,
                (true, false) => Line::Whole,
                (true, true) => Line::Cut,
            });
        }
        seen = true;
        let newline = chunk.iter().position(|b| *b == b'\n');
        let body = &chunk[..newline.unwrap_or(chunk.len())];
        let keep = body.len().min(max - line.len());
        cut |= keep < body.len();
        line.extend_from_slice(&body[..keep]);
        let used = newline.map_or(chunk.len(), |at| at + 1);
        reader.consume(used);
        if newline.is_some() {
            return Ok(if cut { Line::Cut } else { Line::Whole });
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn a_long_line_is_cut_and_the_next_one_is_still_read() {
        let text = format!("{}\nshort\nlast", "x".repeat(100));
        let mut reader = tokio::io::BufReader::with_capacity(7, text.as_bytes());
        let mut line = Vec::new();
        let mut next = Vec::new();
        for _ in 0..4 {
            let kind = read_line(&mut reader, &mut line, 10).await.unwrap();
            next.push((kind, line.len()));
        }
        assert_eq!(
            next,
            [
                (Line::Cut, 10),
                (Line::Whole, 5),
                (Line::Whole, 4),
                (Line::End, 0)
            ]
        );
    }
}
