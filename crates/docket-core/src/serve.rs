//! Line protocol for the Python specialists: one `ExecutionRequest` per line in, one `ExecutionResponse` per line out.

use crate::contract::{ExecutionRequest, ExecutionResponse, Refusal, RefusalCode};
use std::io::{self, BufRead, Read, Write};

const MAX_LINE: u64 = 64 * 1024 * 1024;

/// A line that is not a valid request is answered with a refusal, never skipped.
pub fn answer(line: &str) -> ExecutionResponse {
    match serde_json::from_str::<ExecutionRequest>(line) {
        Ok(request) => crate::execute::respond(&request),
        Err(error) => ExecutionResponse::Refused(Refusal {
            code: RefusalCode::InvalidPlan,
            message: format!("invalid request: {error}"),
            operands: vec![],
        }),
    }
}

pub fn run(input: impl BufRead, mut output: impl Write) -> io::Result<()> {
    let mut input = input;
    loop {
        let mut line = String::new();
        if (&mut input).take(MAX_LINE).read_line(&mut line)? == 0 {
            return Ok(());
        }
        if !line.ends_with('\n') && line.len() as u64 >= MAX_LINE {
            return Err(io::Error::other("request line too long"));
        }
        if line.trim().is_empty() {
            continue;
        }
        serde_json::to_writer(&mut output, &answer(&line))?;
        output.write_all(b"\n")?;
        output.flush()?;
    }
}
