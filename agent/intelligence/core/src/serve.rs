//! Line protocol for the Python specialists: one request per line in, one response per line out. A line without `task` is an
//! `ExecutionRequest`; `"task": "derive"` and `"task": "citations"` are the verification requests.

use crate::contract::{ExecutionRequest, ExecutionResponse, Refusal, RefusalCode};
use serde_json::{json, Value};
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

fn verification(mut request: Value) -> Option<Value> {
    let task = request.as_object_mut()?.remove("task")?;
    let answered = match task.as_str() {
        Some("derive") => serde_json::from_value(request)
            .map_err(|e| e.to_string())
            .and_then(|r| crate::derive::derive(&r).map_err(|e| format!("{e:?}")))
            .map(|r| json!(r)),
        Some("citations") => serde_json::from_value(request)
            .map_err(|e| e.to_string())
            .map(|r| json!(crate::citations::validate(&r))),
        _ => Err("unknown task".to_string()),
    };
    Some(match answered {
        Ok(mut result) => {
            result["status"] = json!("ok");
            result
        }
        Err(message) => {
            json!({"status": "refused", "code": RefusalCode::InvalidPlan, "message": message})
        }
    })
}

fn reply(line: &str) -> serde_json::Result<String> {
    match serde_json::from_str::<Value>(line)
        .ok()
        .and_then(verification)
    {
        Some(value) => serde_json::to_string(&value),
        None => serde_json::to_string(&answer(line)),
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
        output.write_all(reply(&line)?.as_bytes())?;
        output.write_all(b"\n")?;
        output.flush()?;
    }
}
