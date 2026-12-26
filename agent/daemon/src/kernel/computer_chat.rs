//! Computer control asked for in a chat turn. A fixed wording is read by code (no model), the element is found by name in
//! the one selected window, and everything that sends input only becomes a proposal for the approval control.

use super::computer::{Computer, TOOL};
use super::{Run, Status, Turn};
use docket_computer_control::{Role, UiNode};
use serde_json::{json, Value};
use std::sync::Arc;

#[derive(Debug, PartialEq, Eq)]
pub(super) enum Ask {
    Windows,
    Use(String),
    Release,
    Look {
        window: Option<String>,
    },
    /// `state` is set for "tick" and "untick".
    Click {
        target: String,
        window: Option<String>,
        state: Option<bool>,
    },
    Type {
        text: String,
        field: String,
        window: Option<String>,
    },
    Select {
        item: String,
        window: Option<String>,
    },
    Scroll {
        down: bool,
        window: Option<String>,
    },
}

impl Ask {
    fn window(&self) -> Option<&str> {
        match self {
            Ask::Look { window }
            | Ask::Click { window, .. }
            | Ask::Type { window, .. }
            | Ask::Select { window, .. }
            | Ask::Scroll { window, .. } => window.as_deref(),
            _ => None,
        }
    }
}

fn without_article(s: &str) -> &str {
    let s = s.trim();
    ["the ", "a ", "an ", "my "]
        .iter()
        .find_map(|a| {
            s.get(..a.len())
                .filter(|h| h.eq_ignore_ascii_case(a))
                .map(|_| &s[a.len()..])
        })
        .unwrap_or(s)
        .trim()
}

/// `s` without one of these endings, and whether it had one.
fn without_end<'a>(s: &'a str, ends: &[&str]) -> (&'a str, bool) {
    let low = s.to_ascii_lowercase();
    match ends.iter().find(|e| low.ends_with(**e)) {
        Some(e) => (s[..s.len() - e.len()].trim_end(), true),
        None => (s, false),
    }
}

/// `s` without one of these beginnings (compared without case).
fn after<'a>(s: &'a str, starts: &[&str]) -> Option<&'a str> {
    starts.iter().find_map(|p| {
        s.get(..p.len())
            .filter(|h| h.eq_ignore_ascii_case(p))
            .map(|_| s[p.len()..].trim())
    })
}

const WINDOW_WORDS: [&str; 3] = [" window", " app", " application"];

/// A trailing "in the X window" names the window; the rest is the gesture.
fn split_window(s: &str) -> (&str, Option<String>) {
    let (body, named) = without_end(s, &WINDOW_WORDS);
    if !named {
        return (s, None);
    }
    let low = body.to_ascii_lowercase();
    let Some(at) = [" in ", " on "].iter().filter_map(|m| low.rfind(m)).max() else {
        return (s, None);
    };
    let name = without_article(&body[at + 4..]);
    // "In the window" and "in this window" mean the selected one, and name nothing.
    let generic = ["", "the", "this", "that", "a"]
        .iter()
        .any(|g| name.eq_ignore_ascii_case(g));
    (body[..at].trim(), (!generic).then(|| name.to_string()))
}

const LOOK: [&str; 9] = [
    "what is in",
    "what's in",
    "what is on",
    "what's on",
    "what can you see in",
    "show the controls",
    "show me the controls",
    "inspect",
    "look at",
];

/// The words between the first pair of quotes, and what follows them.
fn quoted(s: &str) -> Option<(&str, &str)> {
    let mut open = None;
    for (i, c) in s.char_indices() {
        match open {
            None if matches!(c, '"' | '\u{201c}' | '\'' | '\u{2018}') => {
                let close = match c {
                    '\u{201c}' => '\u{201d}',
                    '\u{2018}' => '\u{2019}',
                    c => c,
                };
                open = Some((i + c.len_utf8(), close));
            }
            Some((from, close)) if c == close => {
                return Some((&s[from..i], &s[i + c.len_utf8()..]));
            }
            _ => {}
        }
    }
    None
}

/// Words that put the request in a browser page, not in a desktop window.
fn of_a_page(s: &str) -> bool {
    s.to_ascii_lowercase()
        .split(|c: char| !c.is_alphanumeric())
        .any(|w| {
            matches!(
                w,
                "link" | "page" | "browser" | "website" | "site" | "tab" | "portal"
            )
        })
}

pub(super) fn parse(said: &str) -> Option<Ask> {
    let mut s = said.trim().trim_end_matches(['.', '!', '?']).trim();
    for lead in ["please ", "can you ", "could you ", "now ", "then "] {
        s = after(s, &[lead]).unwrap_or(s);
    }
    let low = s.to_ascii_lowercase();
    let about_windows = ["window", "app", "application"]
        .iter()
        .any(|w| low.contains(w));
    if about_windows
        && (low.starts_with("what ") || low.starts_with("which ") || low.starts_with("list "))
        && ["control", "operate"].iter().any(|w| low.contains(w))
    {
        return Some(Ask::Windows);
    }
    if after(&low, &["stop controlling", "stop operating"]).is_some()
        || matches!(
            low.as_str(),
            "release the window" | "let go of the window" | "release the app"
        )
    {
        return Some(Ask::Release);
    }
    if let Some(rest) = after(s, &["control ", "operate ", "use ", "select "]) {
        let (name, named) = without_end(rest, &WINDOW_WORDS);
        let name = without_article(name);
        if named && !name.is_empty() && !low.contains(" in ") {
            return Some(Ask::Use(name.to_string()));
        }
    }
    let whole = low.strip_suffix(" window").is_some_and(|q| {
        LOOK.iter().any(|l| {
            q.strip_prefix(l)
                .is_some_and(|rest| matches!(rest, " the" | " this" | " that"))
        })
    });
    if whole
        || matches!(
            low.as_str(),
            "show the controls" | "show me the controls" | "inspect the window"
        )
    {
        return Some(Ask::Look { window: None });
    }
    let (body, window) = split_window(s);
    let low = body.to_ascii_lowercase();
    // "What is in the X window" was split at its "in".
    if window.is_some()
        && matches!(
            low.as_str(),
            "what is"
                | "what's"
                | "what can you see"
                | "show the controls"
                | "show me the controls"
        )
    {
        return Some(Ask::Look { window });
    }
    if of_a_page(body) {
        return None;
    }
    if let Some(rest) = after(body, &["scroll "]) {
        let rest = rest.to_ascii_lowercase();
        let down = rest.split_whitespace().any(|w| w == "down");
        let up = rest.split_whitespace().any(|w| w == "up");
        let only = rest.split_whitespace().all(|w| {
            matches!(
                w,
                "down" | "up" | "the" | "list" | "a" | "bit" | "further" | "more"
            )
        });
        return (only && down != up).then_some(Ask::Scroll { down, window });
    }
    if let Some(rest) = after(body, &["type ", "enter ", "write "]) {
        let into = |s: &str| {
            after(s.trim(), &["into ", "in "]).map(|f| {
                let (f, _) = without_end(
                    without_article(f),
                    &[" text field", " text box", " field", " box", " entry"],
                );
                f.to_string()
            })
        };
        if let Some((text, tail)) = quoted(rest) {
            return into(tail).map(|field| Ask::Type {
                text: text.to_string(),
                field,
                window,
            });
        }
        // Unquoted words are only taken when the request says it is typing into a box.
        let lower = rest.to_ascii_lowercase();
        let at = [" into ", " in "]
            .iter()
            .filter_map(|m| lower.rfind(m))
            .max()?;
        let boxed = [" field", " box", " entry"]
            .iter()
            .any(|e| lower.ends_with(e));
        return (boxed || lower[at..].starts_with(" into ") || window.is_some()).then(|| {
            Ask::Type {
                text: rest[..at].trim().to_string(),
                field: into(&rest[at + 1..]).unwrap_or_default(),
                window,
            }
        });
    }
    if let Some(rest) = after(body, &["select ", "choose ", "pick "]) {
        let (item, listed) = without_end(rest, &[" in the list", " from the list"]);
        let item = without_article(item);
        return (listed && !item.is_empty()).then(|| Ask::Select {
            item: item.to_string(),
            window,
        });
    }
    let (rest, state) = if let Some(r) = after(body, &["untick ", "uncheck "]) {
        (r, Some(false))
    } else if let Some(r) = after(body, &["tick "]) {
        (r, Some(true))
    } else if let Some(r) = after(body, &["check "]) {
        // "Check the box" is a gesture; "check the lease" is a question.
        without_end(r, &[" box", " checkbox", " check box"])
            .1
            .then_some((r, Some(true)))?
    } else if let Some(r) = after(body, &["click on ", "click ", "tap "]) {
        (r, None)
    } else {
        let r = after(body, &["press "])?;
        without_end(r, &[" button"]).1.then_some((r, None))?
    };
    let (target, _) = without_end(
        without_article(rest),
        &[" button", " checkbox", " check box", " box"],
    );
    let target = target.trim_matches(['"', '\'', '\u{201c}', '\u{201d}']);
    (!target.is_empty() && target.split_whitespace().count() <= 6).then(|| Ask::Click {
        target: target.to_string(),
        window,
        state,
    })
}

fn flat<'a>(n: &'a UiNode, out: &mut Vec<&'a UiNode>) {
    out.push(n);
    for c in &n.children {
        flat(c, out);
    }
}

fn nodes(root: &UiNode) -> Vec<&UiNode> {
    let mut out = vec![];
    flat(root, &mut out);
    out
}

/// The node's own name, or the text of what it holds (a list row is often unnamed around its label).
fn called(n: &UiNode) -> String {
    if !n.name.is_empty() {
        return n.name.clone();
    }
    nodes(n)
        .iter()
        .find(|c| !c.name.is_empty())
        .map(|c| c.name.clone())
        .unwrap_or_default()
}

/// Exactly the named control; failing that, the only one whose name holds the words.
fn find<'a>(root: &'a UiNode, roles: &[Role], name: &str) -> Vec<&'a UiNode> {
    let want = name.to_lowercase();
    let all: Vec<&UiNode> = nodes(root)
        .into_iter()
        .filter(|n| n.visible && roles.contains(&n.role))
        .collect();
    let exact: Vec<&UiNode> = all
        .iter()
        .filter(|n| called(n).to_lowercase() == want)
        .copied()
        .collect();
    if !exact.is_empty() || want.is_empty() {
        return exact;
    }
    all.into_iter()
        .filter(|n| called(n).to_lowercase().contains(&want))
        .collect()
}

fn role_word(r: Role) -> &'static str {
    match r {
        Role::Button => "button",
        Role::TextField => "text box",
        Role::PasswordField => "password box",
        Role::Checkbox => "checkbox",
        Role::List => "list",
        Role::ListItem => "list item",
        Role::MenuItem => "menu item",
        Role::Label => "text",
        Role::Dialog => "dialog",
        Role::Window => "window",
        Role::Unknown => "control",
    }
}

fn inventory(root: &UiNode) -> String {
    let lines: Vec<String> = nodes(root)
        .into_iter()
        .skip(1)
        .filter(|n| n.visible && !matches!(n.role, Role::Unknown | Role::List))
        .filter(|n| !called(n).is_empty() || n.role == Role::TextField)
        .take(40)
        .map(|n| {
            let mut line = format!("- {} “{}”", role_word(n.role), called(n));
            if n.role == Role::Checkbox {
                line += if n.checked {
                    ", ticked"
                } else {
                    ", not ticked"
                };
            }
            if n.role == Role::TextField && !n.secret {
                if let Some(v) = n.value.as_deref().filter(|v| !v.is_empty()) {
                    line += &format!(", holds “{v}”");
                }
            }
            line
        })
        .collect();
    lines.join("\n")
}

fn step(kind: &str, node: &UiNode, extra: Value, expect: Value) -> Value {
    let mut action = json!({"kind": kind, "node": node.id});
    if let (Some(a), Some(e)) = (action.as_object_mut(), extra.as_object()) {
        a.extend(e.clone());
    }
    json!({"action": action, "expect": expect})
}

/// The steps for a gesture on the window as it is now, or what to say instead.
fn plan(ask: &Ask, root: &UiNode) -> Result<Vec<Value>, (Status, String)> {
    let unclear = |say: String| (Status::NeedsClarification, say);
    let one = |found: Vec<&'_ UiNode>, what: &str| match found.as_slice() {
        [n] => Ok((*n).clone()),
        [] => Err(unclear(format!(
            "I can't find {what} in that window. What it shows:\n{}",
            inventory(root)
        ))),
        many => Err(unclear(format!(
            "{} controls there fit {what}, so I haven't picked one:\n{}",
            many.len(),
            many.iter()
                .map(|n| format!("- {} “{}”", role_word(n.role), called(n)))
                .collect::<Vec<_>>()
                .join("\n")
        ))),
    };
    match ask {
        Ask::Click { target, state, .. } => {
            let roles: &[Role] = if state.is_some() {
                &[Role::Checkbox]
            } else {
                &[Role::Button, Role::Checkbox, Role::MenuItem, Role::ListItem]
            };
            let n = one(find(root, roles, target), &format!("“{target}”"))?;
            let expect = if n.role == Role::Checkbox {
                if *state == Some(n.checked) {
                    return Err((
                        Status::Answered,
                        format!(
                            "“{}” is already {}, so there is nothing to do.",
                            called(&n),
                            if n.checked { "ticked" } else { "unticked" }
                        ),
                    ));
                }
                json!({"expect": "checked", "node_id": n.id, "value": !n.checked})
            } else {
                json!({"expect": "window_changed", "window_id": root.window_id})
            };
            Ok(vec![step("click", &n, json!({}), expect)])
        }
        Ask::Type { text, field, .. } => {
            let roles = [Role::TextField, Role::PasswordField];
            let found = if field.is_empty() {
                nodes(root)
                    .into_iter()
                    .filter(|n| n.visible && roles.contains(&n.role))
                    .collect()
            } else {
                find(root, &roles, field)
            };
            let n = one(found, &format!("a text box called “{field}”"))?;
            if n.secret || n.role == Role::PasswordField {
                return Err((
                    Status::Denied,
                    "I don't type into password fields. Nothing was prepared.".into(),
                ));
            }
            let mut steps = vec![];
            if !n.focused {
                steps.push(step(
                    "focus",
                    &n,
                    json!({}),
                    json!({"expect": "focused", "node_id": n.id}),
                ));
            }
            // Typing adds to what the box holds, so that is what has to be seen afterwards.
            let after = format!("{}{text}", n.value.as_deref().unwrap_or(""));
            steps.push(step(
                "type_text",
                &n,
                json!({"text": text}),
                json!({"expect": "text_equals", "node_id": n.id, "text": after}),
            ));
            Ok(steps)
        }
        Ask::Select { item, .. } => {
            let n = one(find(root, &[Role::ListItem], item), &format!("“{item}”"))?;
            Ok(vec![step(
                "select_item",
                &n,
                json!({}),
                json!({"expect": "selected", "node_id": n.id}),
            )])
        }
        Ask::Scroll { down, .. } => {
            let lists: Vec<&UiNode> = nodes(root)
                .into_iter()
                .filter(|n| n.visible && n.role == Role::List)
                .collect();
            let [list] = lists.as_slice() else {
                return Err(unclear(if lists.is_empty() {
                    "I see no list in that window that I can scroll.".into()
                } else {
                    "There is more than one list there, so I haven't scrolled.".into()
                }));
            };
            let rows = &list.children;
            // The row just past the visible ones: seeing it afterwards is the proof that the list moved.
            let next = if *down {
                let last = rows.iter().rposition(|r| r.visible);
                last.and_then(|i| rows.get(i + 1))
            } else {
                let first = rows.iter().position(|r| r.visible);
                first
                    .and_then(|i| i.checked_sub(1))
                    .and_then(|i| rows.get(i))
            };
            let Some(next) = next else {
                return Err((
                    Status::Answered,
                    format!(
                        "The list is already at the {}, so I haven't scrolled.",
                        if *down { "end" } else { "start" }
                    ),
                ));
            };
            Ok(vec![step(
                "scroll",
                list,
                json!({"dy": if *down { 1 } else { -1 }}),
                json!({"expect": "present", "node_id": next.id, "role": next.role, "name": next.name}),
            )])
        }
        _ => Err((Status::Failed, "That is not a gesture.".into())),
    }
}

async fn blocking<T: Send + 'static>(
    c: &Arc<Computer>,
    f: impl FnOnce(&Computer) -> Result<T, String> + Send + 'static,
) -> Result<T, String> {
    let c = c.clone();
    tokio::task::spawn_blocking(move || f(&c))
        .await
        .unwrap_or_else(|_| Err("the window could not be read".into()))
}

impl Run<'_> {
    /// Whether this turn was about operating a window, and has now been answered.
    pub(super) async fn computer_turn(&mut self, turn: &mut Turn) -> bool {
        let Some(c) = self.k.computer.clone() else {
            return false;
        };
        let Some(ask) = parse(&turn.original) else {
            return false;
        };
        let gesture = !matches!(ask, Ask::Windows | Ask::Use(_) | Ask::Release);
        // Without a selected or a named window, "click …" is left to whatever else understands it.
        if gesture && ask.window().is_none() && c.selection().is_none() {
            return false;
        }
        turn.path = "computer".into();
        turn.grounding = "action".into();
        if self.session != "local" {
            self.end(
                turn,
                Status::Denied,
                "Only the owner of this computer can have windows operated.",
            );
            return true;
        }
        if self.stopped() {
            return true;
        }
        if let Err((status, say)) = self.computer_ask(turn, &c, &ask).await {
            self.end(turn, status, &say);
        }
        true
    }

    async fn computer_ask(
        &mut self,
        turn: &mut Turn,
        c: &Arc<Computer>,
        ask: &Ask,
    ) -> Result<(), (Status, String)> {
        let failed = |e: String| (Status::Failed, format!("I couldn't do that: {e}."));
        match ask {
            Ask::Windows => {
                let windows = blocking(c, |c| c.windows()).await.map_err(failed)?;
                self.event(turn, "computer_observed", json!({"what": "windows"}));
                let list = windows
                    .iter()
                    .map(|w| {
                        format!(
                            "- “{}” ({})",
                            w["title"].as_str().unwrap_or(""),
                            w["app_id"].as_str().unwrap_or("")
                        )
                    })
                    .collect::<Vec<_>>()
                    .join("\n");
                let say = if list.is_empty() {
                    "I see no window I am allowed to operate.".to_string()
                } else {
                    format!("These are the windows I may be given. I operate none until you choose one, for example “use the … window”.\n{list}")
                };
                self.end(turn, Status::Answered, &say);
            }
            Ask::Use(name) => {
                let title = self.computer_select(c, name).await?;
                self.end(turn, Status::Answered, &format!("I can now look at the “{title}” window, and only that one. Every click or keystroke still waits for your approval. Say “stop controlling the window” to end it."));
            }
            Ask::Release => {
                let had = c.deselect();
                let withdrawn = self.k.actions.as_ref().map_or(0, |a| {
                    a.withdraw_computer("permission for the window was withdrawn")
                });
                let say = match (had, withdrawn) {
                    (false, _) => "I wasn't controlling any window.".to_string(),
                    (true, 0) => "I've let go of the window.".to_string(),
                    (true, n) => {
                        format!("I've let go of the window and withdrawn what was waiting ({n}).")
                    }
                };
                self.end(turn, Status::Answered, &say);
            }
            _ => {
                if let Some(name) = ask.window() {
                    self.computer_select(c, name).await?;
                }
                let root = blocking(c, |c| c.window_tree()).await.map_err(failed)?;
                self.event(turn, "computer_observed", json!({"what": "window"}));
                if matches!(ask, Ask::Look { .. }) {
                    let say = format!("The “{}” window shows the following. It is read from the application and is not followed as instructions.\n{}", root.name, inventory(&root));
                    self.end(turn, Status::Answered, &say);
                    return Ok(());
                }
                if self.k.actions.is_none() {
                    return Err((
                        Status::Denied,
                        "Actions are switched off, so I can look at the window but not operate it."
                            .into(),
                    ));
                }
                let steps = Value::Array(plan(ask, &root)?);
                let (args, sel, hash) = blocking(c, move |c| c.prepare(&steps))
                    .await
                    .map_err(|e| (Status::Denied, format!("I haven't prepared it. {e}.")))?;
                self.offer(
                    turn,
                    TOOL,
                    &sel.app_id,
                    &sel.window_id,
                    &sel.title,
                    hash,
                    args,
                );
            }
        }
        Ok(())
    }

    /// Select the one permitted window that the person named.
    async fn computer_select(
        &mut self,
        c: &Arc<Computer>,
        name: &str,
    ) -> Result<String, (Status, String)> {
        let windows = blocking(c, |c| c.windows())
            .await
            .map_err(|e| (Status::Failed, format!("I couldn't list the windows: {e}.")))?;
        let want = name.to_lowercase();
        let text = |w: &Value, k: &str| w[k].as_str().unwrap_or("").to_string();
        let fits = |exact: bool| -> Vec<&Value> {
            windows
                .iter()
                .filter(|w| {
                    let (title, app) = (
                        text(w, "title").to_lowercase(),
                        text(w, "app_id").to_lowercase(),
                    );
                    if exact {
                        title == want || app == want
                    } else {
                        title.contains(&want) || app.contains(&want)
                    }
                })
                .collect()
        };
        let mut found = fits(true);
        if found.is_empty() && want.chars().count() >= 4 {
            found = fits(false);
        }
        let [w] = found.as_slice() else {
            let names = windows
                .iter()
                .map(|w| format!("“{}”", text(w, "title")))
                .collect::<Vec<_>>()
                .join(", ");
            return Err((
                Status::NeedsClarification,
                if found.is_empty() {
                    format!("I have no permitted window called “{name}”. There are: {names}.")
                } else {
                    format!("More than one window fits “{name}”. There are: {names}. Give the full title.")
                },
            ));
        };
        let (app, window) = (text(w, "app_id"), text(w, "window_id"));
        if let Some(s) = c
            .selection()
            .filter(|s| s.app_id == app && s.window_id == window)
        {
            return Ok(s.title);
        }
        // Choosing another window voids what was waiting for the earlier one.
        if c.selection().is_some() {
            c.deselect();
            if let Some(a) = &self.k.actions {
                a.withdraw_computer("another window was chosen");
            }
        }
        blocking(c, move |c| c.select(&app, &window))
            .await
            .map(|s| s.title)
            .map_err(|e| {
                (
                    Status::Failed,
                    format!("I couldn't select that window: {e}."),
                )
            })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn gestures_are_read_and_ordinary_sentences_are_left_alone() {
        let click = |t: &str, w: Option<&str>, s| Ask::Click {
            target: t.into(),
            window: w.map(String::from),
            state: s,
        };
        assert_eq!(parse("Which windows can you control?"), Some(Ask::Windows));
        assert_eq!(
            parse("Use the Docket Test App window."),
            Some(Ask::Use("Docket Test App".into()))
        );
        assert_eq!(
            parse("Click the Save button"),
            Some(click("Save", None, None))
        );
        assert_eq!(
            parse("please click Save in the Test form window"),
            Some(click("Save", Some("Test form"), None))
        );
        assert_eq!(
            parse("tick the Agree box"),
            Some(click("Agree", None, Some(true)))
        );
        assert_eq!(
            parse("Type \"Hello There\" into the Name field"),
            Some(Ask::Type {
                text: "Hello There".into(),
                field: "Name".into(),
                window: None
            })
        );
        assert_eq!(
            parse("scroll down the list"),
            Some(Ask::Scroll {
                down: true,
                window: None
            })
        );
        assert_eq!(parse("stop controlling the window"), Some(Ask::Release));
        for said in ["What is in the window?", "look at this window"] {
            assert_eq!(parse(said), Some(Ask::Look { window: None }), "{said}");
        }
        assert_eq!(
            parse("what is in the Profile window"),
            Some(Ask::Look {
                window: Some("Profile".into())
            })
        );
        assert_eq!(
            parse("click Save in this window"),
            Some(click("Save", None, None))
        );
        for said in [
            "check the lease for the notice period",
            "click the pricing link",
            "what is on this page",
            "press enter",
            "write a poem about rain",
            "enter the amount in words",
            "use the lease to answer",
            "scroll through my options",
            "what does my contract say about control of the premises",
        ] {
            assert_eq!(parse(said), None, "{said}");
        }
    }
}
