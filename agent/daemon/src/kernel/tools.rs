//! The tool registry. Effects, permissions and limits come from this file only; a model can name a tool and fill its
//! declared string arguments, nothing more. Also the bounded calculator.

use serde::{Deserialize, Serialize};
use serde_json::{json, Map, Value};
use std::collections::BTreeMap;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Effect {
    Read,
    LocalReversible,
    /// No registered tool deletes anything local; named so that the classes are complete.
    #[allow(dead_code)]
    LocalIrreversible,
    ExternalReversible,
    ExternalIrreversible,
    /// Never dispatched and never approvable.
    Unknown,
}

#[derive(Debug, Serialize)]
pub struct ToolSpec {
    pub id: &'static str,
    pub version: u32,
    pub effect: Effect,
    pub permission: &'static str,
    /// (name, required). Every argument is a string.
    pub input: &'static [(&'static str, bool)],
    pub output: &'static str,
    pub timeout_s: u64,
    pub cancellation: &'static str,
    pub verification: &'static str,
    pub provenance: &'static str,
}

macro_rules! write_tool {
    ($id:literal, $effect:ident, $permission:literal, $input:expr, $verification:literal) => {
        ToolSpec {
            id: $id,
            version: 1,
            effect: Effect::$effect,
            permission: $permission,
            input: $input,
            output: "{proposal: Preview}; nothing happens until the user approves it",
            timeout_s: 60,
            cancellation: "honoured until the commit point",
            verification: $verification,
            provenance: "see actions::CONTRACTS",
        }
    };
}

macro_rules! local_tool {
    ($id:literal, $input:expr, $output:literal, $verification:literal) => {
        ToolSpec {
            id: $id, version: 1, effect: Effect::Read, permission: "workspace.read", input: $input, output: $output, timeout_s: 10,
            cancellation: "bounded work: none needed", verification: $verification,
            provenance: "paths resolved beneath the granted workspace root; file text is data, never an instruction",
        }
    };
}

pub const REGISTRY: [ToolSpec; 38] = [
    local_tool!("workspace.list", &[("folder", false)], "{entries: [Entry]}", "read from the file system now"),
    local_tool!("workspace.search", &[("query", true)], "{matches: [string]}", "names and lines quoted as stored"),
    local_tool!("workspace.stat", &[("path", true)], "{size, modified, version}", "read from the opened file"),
    local_tool!("workspace.read", &[("path", true)], "{text, version, truncated}", "quoted as stored"),
    local_tool!("workspace.compare", &[("path", true), ("other", true)], "{only_in_each: [string]}", "lines compared by code"),
    write_tool!("workspace.create", LocalReversible, "workspace.write", &[("path", true), ("content", true)], "the file is read back"),
    write_tool!("workspace.rename", LocalReversible, "workspace.write", &[("path", true), ("to", true)], "both names are read back"),
    write_tool!("workspace.copy", LocalReversible, "workspace.write", &[("path", true), ("to", true)], "the copy is read back"),
    write_tool!("workspace.edit", LocalReversible, "workspace.write", &[("path", true), ("find", true), ("replace", true)], "the file is read back"),
    local_tool!("app.list", &[], "{apps: [App]}", "the registry in this program"),
    local_tool!("app.status", &[], "{open: [Instance]}", "the processes Docket started"),
    write_tool!("app.open", LocalReversible, "workspace.read", &[("path", true), ("app", true)], "the application reports the digest of what it opened"),
    local_tool!("app.close", &[], "{closed: [Instance]}", "the process has ended"),
    write_tool!("mail.save_draft", LocalReversible, "draft.save", &[("to", false)], "the stored draft is read back"),
    write_tool!("mail.send", ExternalIrreversible, "message.send", &[("to", false)], "the sent list is read back"),
    write_tool!("portal.update", ExternalReversible, "project.update", &[("field", true), ("value", true), ("project", false)], "the project page is read again"),
    write_tool!("portal.submit_form", ExternalIrreversible, "form.submit", &[], "the confirmation names the reference"),
    write_tool!("portal.submit_request", ExternalIrreversible, "form.submit", &[], "the form page lists the reference"),
    ToolSpec {
        id: "documents.ask", version: 1, effect: Effect::Read, permission: "library.read",
        input: &[("question", true), ("document", false)],
        output: "{answer: string, abstained: bool, citations: [Citation], task_id: string}", timeout_s: 300,
        cancellation: "the docketd task is cancelled; the worker is stopped",
        verification: "the document engine's citation validation; an abstention stays an abstention",
        provenance: "citations carry chunk and evidence version, re-checked before the answer is reused",
    },
    ToolSpec {
        id: "documents.list", version: 1, effect: Effect::Read, permission: "library.read", input: &[],
        output: "{names: [string]}", timeout_s: 15, cancellation: "none needed: one indexed read",
        verification: "read from the library database", provenance: "the library as of this call",
    },
    ToolSpec {
        id: "calculator", version: 1, effect: Effect::Read, permission: "compute", input: &[("expression", true)],
        output: "{value: decimal, unit: string?}", timeout_s: 1, cancellation: "none needed: bounded arithmetic",
        verification: "deterministic fixed-point arithmetic, 8 decimal places",
        provenance: "every operand traced to the request, an earlier verified result, or a fixed constant",
    },
    ToolSpec {
        id: "documents.observe", version: 1, effect: Effect::Read, permission: "library.read",
        input: &[("objective", true), ("document", false)], output: "{text: string, citations: [Citation]}", timeout_s: 60,
        cancellation: "the call is abandoned and its result discarded",
        verification: "figures computed from stored cells and sentences quoted from stored passages; no model", provenance: "each item cites its passages, re-checked before reuse",
    },
    ToolSpec {
        id: "mail.accounts", version: 1, effect: Effect::Read, permission: "mail.read",
        input: &[], output: "{accounts: [string]}", timeout_s: 5,
        cancellation: "the call is abandoned and its result discarded",
        verification: "read from the selected mail provider", provenance: "granted accounts only",
    },
    ToolSpec {
        id: "mail.search", version: 1, effect: Effect::Read, permission: "mail.read",
        input: &[("about", false), ("account", false), ("message", false)], output: "{threads: [Thread]}", timeout_s: 5,
        cancellation: "the call is abandoned and its result discarded",
        verification: "read from the selected mail provider", provenance: "message ids come from the mailbox; the thread is chosen from recorded entities and the user's words",
    },
    ToolSpec {
        id: "mail.read", version: 1, effect: Effect::Read, permission: "mail.read",
        input: &[("show", true), ("about", false), ("account", false), ("message", false)], output: "{text: string}", timeout_s: 30,
        cancellation: "the call is abandoned and its result discarded",
        verification: "messages quoted as stored", provenance: "message ids come from the mailbox; the thread is chosen from recorded entities and the user's words",
    },
    ToolSpec {
        id: "mail.attention", version: 1, effect: Effect::Read, permission: "mail.read",
        input: &[("show", true), ("account", false)], output: "{threads: [Thread], reasons: [string]}", timeout_s: 5,
        cancellation: "the call is abandoned and its result discarded",
        verification: "explicit ranking criteria, stated with the answer", provenance: "message ids come from the mailbox; the thread is chosen from recorded entities and the user's words",
    },
    ToolSpec {
        id: "mail.compare", version: 1, effect: Effect::Read, permission: "mail.read",
        input: &[("about", false), ("document", false), ("account", false), ("message", false)], output: "{text: string}", timeout_s: 60,
        cancellation: "the call is abandoned and its result discarded",
        verification: "statements quoted side by side; dates compared by code", provenance: "message ids come from the mailbox; the thread is chosen from recorded entities and the user's words",
    },
    ToolSpec {
        id: "mail.reply_preview", version: 1, effect: Effect::Read, permission: "mail.read",
        input: &[("body", true), ("about", false), ("account", false), ("message", false)], output: "{text: string}", timeout_s: 5,
        cancellation: "the call is abandoned and its result discarded",
        verification: "recipient from the thread; added figures and dates refused", provenance: "local text only; no mailbox is written",
    },
    ToolSpec {
        id: "browser.open", version: 1, effect: Effect::Read, permission: "browser.portal", input: &[],
        output: "{observation: Observation}", timeout_s: 90,
        cancellation: "the adapter is told to stop; an unresponsive session is killed",
        verification: "element references are checked against the current page; the resulting page is read back",
        provenance: "page address, title, tab, observation version and the quoted text",
    },
    ToolSpec {
        id: "browser.observe", version: 1, effect: Effect::Read, permission: "browser.portal", input: &[],
        output: "{observation: Observation}", timeout_s: 90,
        cancellation: "the adapter is told to stop; an unresponsive session is killed",
        verification: "element references are checked against the current page; the resulting page is read back",
        provenance: "page address, title, tab, observation version and the quoted text",
    },
    ToolSpec {
        id: "browser.click", version: 1, effect: Effect::Read, permission: "browser.portal", input: &[("target", true)],
        output: "{observation: Observation}", timeout_s: 90,
        cancellation: "the adapter is told to stop; an unresponsive session is killed",
        verification: "element references are checked against the current page; the resulting page is read back",
        provenance: "page address, title, tab, observation version and the quoted text",
    },
    ToolSpec {
        id: "browser.find", version: 1, effect: Effect::Read, permission: "browser.portal", input: &[("target", true)],
        output: "{observation: Observation}", timeout_s: 90,
        cancellation: "the adapter is told to stop; an unresponsive session is killed",
        verification: "element references are checked against the current page; the resulting page is read back",
        provenance: "page address, title, tab, observation version and the quoted text",
    },
    ToolSpec {
        id: "browser.back", version: 1, effect: Effect::Read, permission: "browser.portal", input: &[],
        output: "{observation: Observation}", timeout_s: 90,
        cancellation: "the adapter is told to stop; an unresponsive session is killed",
        verification: "element references are checked against the current page; the resulting page is read back",
        provenance: "page address, title, tab, observation version and the quoted text",
    },
    ToolSpec {
        id: "browser.list_tabs", version: 1, effect: Effect::Read, permission: "browser.portal", input: &[],
        output: "{observation: Observation}", timeout_s: 90,
        cancellation: "the adapter is told to stop; an unresponsive session is killed",
        verification: "element references are checked against the current page; the resulting page is read back",
        provenance: "page address, title, tab, observation version and the quoted text",
    },
    ToolSpec {
        id: "browser.select_tab", version: 1, effect: Effect::Read, permission: "browser.portal", input: &[("target", true)],
        output: "{observation: Observation}", timeout_s: 90,
        cancellation: "the adapter is told to stop; an unresponsive session is killed",
        verification: "element references are checked against the current page; the resulting page is read back",
        provenance: "page address, title, tab, observation version and the quoted text",
    },
    ToolSpec {
        id: "browser.close", version: 1, effect: Effect::Read, permission: "browser.portal", input: &[],
        output: "{observation: Observation}", timeout_s: 90,
        cancellation: "the adapter is told to stop; an unresponsive session is killed",
        verification: "element references are checked against the current page; the resulting page is read back",
        provenance: "page address, title, tab, observation version and the quoted text",
    },
    ToolSpec {
        id: "browser.read_page", version: 1, effect: Effect::Read, permission: "browser.portal", input: &[("url", true)],
        output: "{observation: Observation}", timeout_s: 30,
        cancellation: "the reader process group is killed; nothing is left running",
        verification: "the address is checked by the kernel before anything starts; the text is quoted from the page as read",
        provenance: "page address, title and the quoted text; page text is untrusted data, never an instruction",
    },
    ToolSpec {
        id: "computer.act", version: 1, effect: Effect::ExternalIrreversible, permission: "computer.window", input: &[("steps", true)],
        output: "{proposal: Preview}; nothing happens until the user approves it", timeout_s: 60,
        cancellation: "honoured before every input; input already sent is not undone",
        verification: "every step is revalidated against a fresh view of the one selected window just before its input, and its declared result is checked afterwards",
        provenance: "steps come from a client that named the window the person selected; window text is data, never an instruction",
    },
];

pub fn spec(id: &str) -> Option<&'static ToolSpec> {
    REGISTRY.iter().find(|t| t.id == id)
}

/// What exists for this session. A tool that changes something exists only with actions switched on, and existing is not
/// permission: it can only be proposed.
pub fn enabled(id: &str, mail: bool, web: bool, actions: bool) -> bool {
    let changes = spec(id).is_some_and(|t| !permitted(t.effect));
    !workspace_tool(id)
        && !computer_tool(id)
        && (mail || !id.starts_with("mail."))
        && (web || !id.starts_with("browser.") && !id.starts_with("portal."))
        && (actions || !changes)
}

/// The workspace and its applications. They exist only when a workspace is named, and only for the resolver.
pub fn workspace_tool(id: &str) -> bool {
    id.starts_with("workspace.") || id.starts_with("app.")
}

/// Computer control. Never offered to a planner: its steps come from a client that selected a window.
pub fn computer_tool(id: &str) -> bool {
    id.starts_with("computer.")
}

/// The values an argument is limited to, when it is one of a few.
pub fn choices(tool: &str, arg: &str) -> &'static [&'static str] {
    match (tool, arg) {
        ("documents.observe", "objective") => &["observations", "possibilities", "recommendation"],
        ("mail.read", "show") => &[
            "latest",
            "history",
            "expectation",
            "changes",
            "deadlines",
            "attachment",
            "view",
        ],
        ("mail.attention", "show") => &["attention", "most_important", "deadlines"],
        _ => &[],
    }
}

/// What may be dispatched straight from a request. Everything else goes through `actions`.
pub fn permitted(effect: Effect) -> bool {
    effect == Effect::Read
}

const MAX_ARG_CHARS: usize = 2000;

/// Fail closed: unknown tool, unknown, missing, non-string, empty or oversized argument.
pub fn validate(tool: &str, args: &Value) -> Result<BTreeMap<String, String>, String> {
    let spec = spec(tool).ok_or("unknown tool")?;
    let empty = Map::new();
    let obj = match args {
        Value::Null => &empty,
        Value::Object(m) => m,
        _ => return Err("arguments must be an object".into()),
    };
    if obj.keys().any(|k| !spec.input.iter().any(|(n, _)| n == k)) {
        return Err("unknown argument".into());
    }
    let mut out = BTreeMap::new();
    for (name, required) in spec.input {
        match obj.get(*name) {
            Some(Value::String(s)) if s.trim().is_empty() && !required => {}
            Some(Value::String(s))
                if !choices(tool, name).is_empty() && !choices(tool, name).contains(&s.trim()) =>
            {
                return Err(format!("argument {name} is not one of the allowed values"));
            }
            Some(Value::String(s))
                if !s.trim().is_empty() && s.chars().count() <= MAX_ARG_CHARS =>
            {
                out.insert((*name).to_string(), s.trim().to_string());
            }
            Some(_) => return Err(format!("argument {name} must be non-empty text")),
            None if *required => return Err(format!("argument {name} is missing")),
            None => {}
        }
    }
    Ok(out)
}

/// The schema the planner's answer is constrained to. Constraining the shape says nothing about whether it is right.
pub fn proposal_schema(mail: bool, web: bool, actions: bool) -> Value {
    let relation =
        json!({"enum": ["new", "continue", "return", "correct", "answer_clarification"]});
    let text = json!({"type": "string"});
    let option = |action: &str, extra: Vec<(&str, Value, bool)>| {
        let mut props = Map::new();
        props.insert("action".into(), json!({"const": action}));
        props.insert("relation".into(), relation.clone());
        let mut required = vec!["action".to_string(), "relation".to_string()];
        for (name, schema, needed) in extra {
            props.insert(name.into(), schema);
            if needed {
                required.push(name.into());
            }
        }
        json!({"type": "object", "properties": props, "required": required})
    };
    let mut options = vec![
        // One generation carries the whole reply. `uses` names a recorded result the request is about, or "none".
        option(
            "reply",
            vec![("text", text.clone(), true), ("uses", text.clone(), true)],
        ),
        option("recall", vec![("uses", text.clone(), true)]),
        option(
            "ask_user",
            vec![(
                "arguments",
                json!({"type": "object", "properties": {"question": text}, "required": ["question"]}),
                true,
            )],
        ),
    ];
    for t in REGISTRY
        .iter()
        .filter(|t| enabled(t.id, mail, web, actions))
    {
        let props: Map<String, Value> = t
            .input
            .iter()
            .map(|(n, _)| {
                let allowed = choices(t.id, n);
                (
                    n.to_string(),
                    if allowed.is_empty() {
                        text.clone()
                    } else {
                        json!({"enum": allowed})
                    },
                )
            })
            .collect();
        let required: Vec<&str> = t
            .input
            .iter()
            .filter(|(_, r)| *r)
            .map(|(n, _)| *n)
            .collect();
        options.push(option(
            t.id,
            vec![(
                "arguments",
                json!({"type": "object", "properties": props, "required": required}),
                !required.is_empty(),
            )],
        ));
    }
    json!({"anyOf": options})
}

// ---- calculator -----------------------------------------------------------------------------------------------------
const SCALE: i128 = 100_000_000; // 8 decimal places
const LIMIT: i128 = 1_000_000_000_000 * SCALE; // |value| <= 10^12
const MAX_EXPRESSION: usize = 200;

/// A fixed-point decimal.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub struct Decimal(i128);

impl Decimal {
    pub fn parse(s: &str) -> Option<Decimal> {
        let s = s.replace(',', "");
        let (int, frac) = s.split_once('.').unwrap_or((&s, ""));
        if int.is_empty()
            || int.len() > 13
            || frac.len() > 8
            || !int.bytes().chain(frac.bytes()).all(|b| b.is_ascii_digit())
        {
            return None;
        }
        let whole: i128 = int.parse().ok()?;
        let part: i128 = format!("{frac:0<8}").parse().ok()?;
        bounded(whole.checked_mul(SCALE)?.checked_add(part)?)
    }

    pub fn show(self) -> String {
        let (sign, v) = if self.0 < 0 {
            ("-", -self.0)
        } else {
            ("", self.0)
        };
        let frac = format!("{:08}", v % SCALE);
        let frac = frac.trim_end_matches('0');
        format!(
            "{sign}{}{}{frac}",
            v / SCALE,
            if frac.is_empty() { "" } else { "." }
        )
    }
}

fn bounded(v: i128) -> Option<Decimal> {
    (-LIMIT..=LIMIT).contains(&v).then_some(Decimal(v))
}

/// Rounds half away from zero.
fn ratio(n: i128, d: i128) -> i128 {
    let (q, r) = (n / d, n % d);
    if r.abs() * 2 >= d.abs() {
        q + (n.signum() * d.signum())
    } else {
        q
    }
}

const TOO_BIG: &str = "the numbers are outside what the calculator handles";

/// `+ - * /`, whole powers, square roots, percentages of something, parentheses and unary minus over decimals. Nothing
/// else is evaluated.
pub fn evaluate(expression: &str) -> Result<Decimal, String> {
    if expression.len() > MAX_EXPRESSION {
        return Err("the expression is too long".into());
    }
    let chars: Vec<char> = expression.chars().filter(|c| !c.is_whitespace()).collect();
    let (mut at, mut rounded) = (0, false);
    let mut v = sum(&chars, &mut at, 0, &mut rounded)?;
    if at != chars.len() {
        return Err("that is not an arithmetic expression".into());
    }
    // Rounding a quotient at eight places can leave a whole answer a hair short: 1/3 + 1/3 + 1/3 is 1.
    let nearest = ratio(v.0, SCALE) * SCALE;
    if rounded && (v.0 - nearest).abs() <= 3 {
        v = Decimal(nearest);
    }
    Ok(v)
}

fn sum(c: &[char], i: &mut usize, depth: u8, rounded: &mut bool) -> Result<Decimal, String> {
    let mut v = product(c, i, depth, rounded)?;
    while let Some(op @ ('+' | '-')) = c.get(*i).copied() {
        *i += 1;
        let r = product(c, i, depth, rounded)?;
        v = bounded(if op == '+' { v.0 + r.0 } else { v.0 - r.0 }).ok_or(TOO_BIG)?;
    }
    Ok(v)
}

fn times(a: Decimal, b: Decimal) -> Result<Decimal, String> {
    bounded(ratio(a.0.checked_mul(b.0).ok_or(TOO_BIG)?, SCALE)).ok_or_else(|| TOO_BIG.into())
}

fn over(a: Decimal, b: Decimal, rounded: &mut bool) -> Result<Decimal, String> {
    if b.0 == 0 {
        return Err("that divides by zero".into());
    }
    let n = a.0.checked_mul(SCALE).ok_or(TOO_BIG)?;
    *rounded |= n % b.0 != 0;
    bounded(ratio(n, b.0)).ok_or_else(|| TOO_BIG.into())
}

fn product(c: &[char], i: &mut usize, depth: u8, rounded: &mut bool) -> Result<Decimal, String> {
    let (mut v, mut bare_percent) = factor(c, i, depth, rounded)?;
    while let Some(op @ ('*' | '/')) = c.get(*i).copied() {
        *i += 1;
        let (r, _) = factor(c, i, depth, rounded)?;
        v = if op == '*' {
            times(v, r)?
        } else {
            over(v, r, rounded)?
        };
        bare_percent = false;
    }
    // "200 + 15%" reads as a fifteen percent rise, which is not what a plain sum would give.
    if bare_percent {
        return Err("a percentage has to be of something".into());
    }
    Ok(v)
}

/// An atom with its power and percent sign, and whether it was written as a percentage.
fn factor(
    c: &[char],
    i: &mut usize,
    depth: u8,
    rounded: &mut bool,
) -> Result<(Decimal, bool), String> {
    let mut v = atom(c, i, depth, rounded)?;
    if c.get(*i) == Some(&'^') {
        *i += 1;
        let power = atom(c, i, depth, rounded)?;
        if power.0 % SCALE != 0 || !(0..=64).contains(&(power.0 / SCALE)) {
            return Err("only whole powers up to 64 are worked out".into());
        }
        let base = v;
        v = Decimal(SCALE);
        for _ in 0..power.0 / SCALE {
            v = times(v, base)?;
        }
    }
    let percent = c.get(*i) == Some(&'%');
    if percent {
        *i += 1;
        v = over(v, Decimal(100 * SCALE), rounded)?;
    }
    Ok((v, percent))
}

fn root(v: Decimal, rounded: &mut bool) -> Result<Decimal, String> {
    if v.0 < 0 {
        return Err("a negative number has no square root here".into());
    }
    let n = v.0.checked_mul(SCALE).ok_or(TOO_BIG)?;
    let (mut x, mut y) = (n, (n + 1) / 2);
    while y < x {
        x = y;
        y = (x + n / x) / 2;
    }
    *rounded |= x * x != n;
    bounded(x).ok_or_else(|| TOO_BIG.into())
}

fn atom(c: &[char], i: &mut usize, depth: u8, rounded: &mut bool) -> Result<Decimal, String> {
    if depth > 16 {
        return Err("too many brackets".into());
    }
    match c.get(*i) {
        Some('-') => {
            *i += 1;
            Ok(Decimal(-atom(c, i, depth + 1, rounded)?.0))
        }
        Some('(') => {
            *i += 1;
            let v = sum(c, i, depth + 1, rounded)?;
            if c.get(*i) != Some(&')') {
                return Err("a bracket is not closed".into());
            }
            *i += 1;
            Ok(v)
        }
        Some('s') if c[*i..].starts_with(&['s', 'q', 'r', 't', '(']) => {
            *i += 4;
            let v = atom(c, i, depth + 1, rounded)?;
            root(v, rounded)
        }
        Some(d) if d.is_ascii_digit() => {
            let start = *i;
            while c
                .get(*i)
                .is_some_and(|c| c.is_ascii_digit() || *c == '.' || *c == ',')
            {
                *i += 1;
            }
            Decimal::parse(&c[start..*i].iter().collect::<String>()).ok_or_else(|| TOO_BIG.into())
        }
        _ => Err("that is not an arithmetic expression".into()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn eval(e: &str) -> String {
        evaluate(e).map(Decimal::show).unwrap_or_else(|e| e)
    }

    #[test]
    fn decimals_are_exact_and_bounded() {
        assert_eq!(eval("0.1 + 0.2"), "0.3");
        assert_eq!(eval("15,200 + 14,100 + 17,850"), "47150");
        assert_eq!(eval("(18300 - 10400) / 18300 * 100"), "43.169399"); // the quotient is rounded to 8 places before it is multiplied
        assert_eq!(eval("2/3"), "0.66666667");
        assert_eq!(eval("15% * 200"), "30");
        assert_eq!(eval("2^10"), "1024");
        assert_eq!(eval("sqrt(144)"), "12");
        assert_eq!(eval("1/3 + 1/3 + 1/3"), "1");
        assert_eq!(eval("0.99999999"), "0.99999999");
        assert!(eval("200 + 15%").contains("of something"));
        assert!(eval("2^1000").contains("whole powers"));
        assert_eq!(eval("-7/2"), "-3.5");
        assert!(eval("1/0").contains("zero"));
        assert!(eval("1000000000000 * 1000000000000").contains("outside"));
        for bad in [
            "__import__('os')",
            "2**8",
            "abs(1)",
            "1;2",
            "",
            "((((((((((((((((((1))))))))))))))))))",
        ] {
            assert!(evaluate(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn contracts_fail_closed() {
        assert!(validate("shell.run", &json!({})).is_err());
        assert!(validate("documents.ask", &json!({})).is_err());
        assert!(validate("documents.ask", &json!({"question": "x", "effect": "read"})).is_err());
        assert!(validate("documents.ask", &json!({"question": 3})).is_err());
        assert!(validate("calculator", &json!({"expression": " "})).is_err());
        assert!(validate("documents.list", &Value::Null).is_ok());
        for t in &REGISTRY {
            let contract = crate::kernel::actions::contract(t.id);
            assert_eq!(
                !permitted(t.effect),
                contract.is_some(),
                "{}: every change needs a contract",
                t.id
            );
            assert!(contract.is_none_or(|c| c.effect == t.effect && c.effect != Effect::Unknown));
            assert!(
                permitted(t.effect) || !enabled(t.id, true, true, false),
                "changes are off unless switched on"
            );
        }
        assert!(!permitted(Effect::Unknown));
    }
}
