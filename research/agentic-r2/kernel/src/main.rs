//! One JSON command per line in, one JSON reply per line out.
//!   r2-kernel STATE_DIR TOOLS_JSON GRANTS_JSON [WORLD_JSON]      (omit WORLD_JSON to resume after a stop)
use r2_kernel::Kernel;
use serde_json::Value;
use std::io::{BufRead, Write};

fn load(p: &str) -> Value {
    serde_json::from_str(&std::fs::read_to_string(p).expect("read")).expect("json")
}

fn main() {
    let a: Vec<String> = std::env::args().collect();
    let mut k = Kernel::open(a[1].clone().into(), load(&a[2]), load(&a[3]), a.get(4).map(|p| load(p)));
    for line in std::io::stdin().lock().lines() {
        let reply = serde_json::from_str(&line.expect("line")).map(|c| k.handle(&c)).unwrap_or_else(|e| serde_json::json!({"error": e.to_string()}));
        println!("{reply}");
        std::io::stdout().flush().expect("flush");
    }
}
