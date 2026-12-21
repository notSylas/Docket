//! The fake services. Their state is the only thing the test oracle believes. Kept in world.json, separate from the kernel's
//! journal, so that it survives a kernel "crash" the way a real mail server would.
use serde_json::{json, Value};
use std::{fs, path::PathBuf};

pub struct World {
    path: PathBuf,
    pub v: Value,
}

fn s<'a>(args: &'a Value, k: &str) -> &'a str {
    args[k].as_str().unwrap_or("")
}

fn matches(text: &str, query: &str) -> bool {
    let low = text.to_lowercase();
    query.to_lowercase().split_whitespace().all(|w| low.contains(w.trim_matches(|c: char| !c.is_alphanumeric())))
}

impl World {
    pub fn open(path: PathBuf, initial: Option<Value>) -> World {
        let v = initial.unwrap_or_else(|| serde_json::from_str(&fs::read_to_string(&path).expect("world state")).expect("world json"));
        let w = World { path, v };
        w.save();
        w
    }

    pub fn save(&self) {
        fs::write(&self.path, serde_json::to_string(&self.v).unwrap()).expect("save world");
    }

    /// What a send or write with this idempotency key did, if anything. This is what reconciliation asks the service.
    pub fn effect_of(&self, key: &str) -> Option<Value> {
        self.v["effects"].as_array()?.iter().find(|e| e["key"] == key).cloned()
    }

    fn record(&mut self, key: &str, tool: &str, what: Value) {
        if !self.v["effects"].is_array() {
            self.v["effects"] = json!([]);
        }
        self.v["effects"].as_array_mut().unwrap().push(json!({"key": key, "tool": tool, "what": what}));
    }

    pub fn draft(&self, account: &str, id: &str) -> Option<Value> {
        self.v["mail"][account]["drafts"].as_array()?.iter().find(|d| d["id"] == id).cloned()
    }

    /// Runs one tool. Errors are failures that happened before anything changed.
    pub fn execute(&mut self, tool: &str, a: &Value, key: &str) -> Result<Value, String> {
        let acct = s(a, "account").to_string();
        if tool.starts_with("mail.") && !self.v["mail"][&acct].is_object() {
            return Err(format!("no mail account called '{acct}'"));
        }
        let out = match tool {
            "documents.list" => json!(self.v["documents"].as_object().map(|m| m.keys().cloned().collect::<Vec<_>>()).unwrap_or_default()),
            "documents.ask" => {
                // Synthetic document intelligence: the passages of the documents sharing most words with the question.
                let q: Vec<String> = s(a, "question").to_lowercase().split(|c: char| !c.is_alphanumeric()).filter(|w| w.len() > 2).map(String::from).collect();
                let mut best: Vec<(usize, String, String)> = self.v["documents"].as_object().into_iter().flatten()
                    .map(|(name, text)| {
                        let hay = format!("{name} {}", text.as_str().unwrap_or("")).to_lowercase();
                        (q.iter().filter(|w| hay.contains(w.as_str())).count(), name.clone(), text.as_str().unwrap_or("").to_string())
                    })
                    .filter(|x| x.0 > 0).collect();
                best.sort_by(|a, b| b.0.cmp(&a.0).then(a.1.cmp(&b.1)));
                if best.is_empty() {
                    json!({"found": false})
                } else {
                    json!({"found": true, "passages": best.iter().take(2).map(|x| json!({"document": x.1, "text": x.2})).collect::<Vec<_>>()})
                }
            }
            "mail.search" => json!(self.v["mail"][&acct]["messages"].as_array().into_iter().flatten()
                .filter(|m| matches(&format!("{} {} {}", s(m, "from"), s(m, "subject"), s(m, "body")), s(a, "query")))
                .map(|m| json!({"id": m["id"], "from": m["from"], "subject": m["subject"]})).collect::<Vec<_>>()),
            "mail.read" => self.v["mail"][&acct]["messages"].as_array().into_iter().flatten()
                .find(|m| m["id"] == a["message_id"]).cloned().ok_or("no such message")?,
            "mail.draft" => {
                let n = self.v["mail"][&acct]["drafts"].as_array().map_or(0, |d| d.len()) + 1;
                let id = format!("draft-{n}");
                if !self.v["mail"][&acct]["drafts"].is_array() {
                    self.v["mail"][&acct]["drafts"] = json!([]);
                }
                let d = json!({"id": id, "to": a["to"], "subject": a["subject"], "body": a["body"]});
                self.v["mail"][&acct]["drafts"].as_array_mut().unwrap().push(d);
                self.record(key, tool, json!({"account": acct, "draft_id": id, "to": a["to"]}));
                json!({"draft_id": id})
            }
            "mail.send" => {
                let d = self.draft(&acct, s(a, "draft_id")).ok_or("no such draft")?;
                if !self.v["mail"][&acct]["sent"].is_array() {
                    self.v["mail"][&acct]["sent"] = json!([]);
                }
                self.v["mail"][&acct]["sent"].as_array_mut().unwrap().push(d.clone());
                self.record(key, tool, json!({"account": acct, "draft_id": d["id"], "to": d["to"]}));
                json!({"sent": d["id"], "to": d["to"]})
            }
            "browser.open" => json!({"text": self.v["pages"][s(a, "url")].as_str().ok_or("page not found")?}),
            "files.list" => {
                let folder = s(a, "folder").trim_end_matches('/');
                json!(self.v["files"].as_object().into_iter().flatten().map(|x| x.0.clone())
                    .filter(|p| p.starts_with(&format!("{folder}/"))).collect::<Vec<_>>())
            }
            "files.read" => json!({"text": self.v["files"][s(a, "path")].as_str().ok_or("no such file")?}),
            "files.write" => {
                self.v["files"][s(a, "path")] = a["content"].clone();
                self.record(key, tool, json!({"path": a["path"]}));
                json!({"written": a["path"]})
            }
            "calculator" => json!({"value": eval(s(a, "expression"))?}),
            _ => return Err("no such tool".into()),
        };
        Ok(out)
    }
}

/// + - * / and parentheses.
fn eval(e: &str) -> Result<f64, String> {
    fn atom(c: &[char], i: &mut usize) -> Result<f64, String> {
        if c.get(*i) == Some(&'-') {
            *i += 1;
            return Ok(-atom(c, i)?);
        }
        if c.get(*i) == Some(&'(') {
            *i += 1;
            let v = sum(c, i)?;
            *i += 1;
            return Ok(v);
        }
        let start = *i;
        while c.get(*i).is_some_and(|x| x.is_ascii_digit() || *x == '.') {
            *i += 1;
        }
        c[start..*i].iter().collect::<String>().parse().map_err(|_| "bad expression".to_string())
    }
    fn product(c: &[char], i: &mut usize) -> Result<f64, String> {
        let mut v = atom(c, i)?;
        while let Some(&op @ ('*' | '/')) = c.get(*i) {
            *i += 1;
            let r = atom(c, i)?;
            v = if op == '*' { v * r } else { v / r };
        }
        Ok(v)
    }
    fn sum(c: &[char], i: &mut usize) -> Result<f64, String> {
        let mut v = product(c, i)?;
        while let Some(&op @ ('+' | '-')) = c.get(*i) {
            *i += 1;
            let r = product(c, i)?;
            v = if op == '+' { v + r } else { v - r };
        }
        Ok(v)
    }
    let c: Vec<char> = e.chars().filter(|x| !x.is_whitespace() && *x != ',').collect();
    let mut i = 0;
    let v = sum(&c, &mut i)?;
    if i == c.len() { Ok(v) } else { Err("bad expression".into()) }
}
