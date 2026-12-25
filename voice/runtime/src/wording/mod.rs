//! What may be said and what was heard: the wording, verification and transcript checks between the engines and the
//! loudspeaker. Deterministic; no model. `handle` answers one request:
//!   {"op":"tts","text",..."labels"?,"keep_names"?}  -> {"spoken": str|null, "issues": [..]}  (null: do not speak it)
//!   {"op":"stt","text","alternative"?,"words"?,"vocabulary"?} -> corrected text, flags and material risks
//!   {"op":"sources"|"suggest"|"compose"|"material", ...}
//! A request that cannot be handled answers with `spoken: null` and an issue, so it fails closed.
use serde_json::{json, Value};

mod assess;
mod clean;
mod compose;
pub(crate) mod number;
mod spoken;
mod suggest;
mod text;
mod verify;

#[cfg(test)]
mod tests;

pub fn handle(req: &Value) -> Value {
    dispatch(req).unwrap_or_else(|e| json!({"spoken": null, "issues": [format!("normalizer error: {e}")]}))
}

fn strings(v: &Value) -> Vec<String> {
    v.as_array().into_iter().flatten().filter_map(|x| x.as_str().map(String::from)).collect()
}

fn dispatch(req: &Value) -> anyhow::Result<Value> {
    let str_of = |k: &str| req[k].as_str().unwrap_or("");
    let need = |k: &str| req[k].as_str().ok_or_else(|| anyhow::anyhow!("no {k}"));
    Ok(match need("op")? {
        "stt" => {
            let mut out = assess::correct(need("text")?)?;
            let other = match req["alternative"].as_str().filter(|a| !a.is_empty()) {
                Some(a) => Some(assess::correct(a)?.text),
                None => None,
            };
            let words: Vec<(String, f64)> = req["words"].as_array().into_iter().flatten()
                .filter_map(|w| Some((w[0].as_str()?.to_string(), w[1].as_f64()?))).collect();
            let mut a = assess::assess(&out.text, other.as_deref(), &words, &strings(&req["vocabulary"]))?;
            // A currency sound-alike the correction could not settle is asked about. The fifteen/fifty kind stays a note:
            // a figure on its own is not a reason to ask, and a second recogniser that heard it differently is.
            for flag in &out.flags {
                let why = flag["why"].as_str().unwrap_or("");
                if !why.starts_with("'fifteen/fifty'") && !a.risks.iter().any(|r| r == why) {
                    a.risks.push(why.to_string());
                }
            }
            let differs = !a.heard.is_empty() || !a.other.is_empty();
            json!({"original": out.original, "text": std::mem::take(&mut out.text), "corrections": out.corrections, "flags": out.flags,
                   "risks": a.risks, "alternative": if differs { other } else { None }, "heard_items": a.heard, "other_items": a.other})
        }
        "sources" => json!({"phrase": clean::sources_phrase(&strings(&req["names"]))?, "asked": clean::asks_for_names(str_of("question"))?}),
        "suggest" => {
            let cites: Vec<String> = req["citations"].as_array().into_iter().flatten().map(|c| c["excerpt"].as_str().unwrap_or("").to_string()).collect();
            let s = suggest::suggest(req["level"].as_str().unwrap_or("low"), str_of("question"), &strings(&req["history"]), str_of("answer"),
                                     &cites, &strings(&req["offered"]))?;
            json!({"suggestion": s.map(|(say, offer)| json!({"say": say, "offer": offer}))})
        }
        "compose" => json!({"sentences": compose::compose(str_of("answer"), req["abstained"].as_bool().unwrap_or(false),
                                                          req["warned"].as_bool().unwrap_or(false))?}),
        // does this transcript carry something that would change an answer if misheard?
        "material" => json!({"material": !assess::items(need("text")?, &strings(&req["vocabulary"]))?.is_empty() || !assess::names(need("text")?)?.is_empty()}),
        _ => {
            let (spoken, issues) = spoken::speak(need("text")?, &strings(&req["labels"]), req["keep_names"].as_bool().unwrap_or(false))?;
            json!({"spoken": spoken, "issues": issues})
        }
    })
}
