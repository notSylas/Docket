//! Converts an AT-SPI-shaped JSON dump into a `Snapshot`. Tested on handwritten fixtures only.
//!
//! NOT a real backend: no D-Bus, no `atspi`/`zbus`, no connection to any desktop. A real AT-SPI backend is the next step.
//! Expected shape: `{"app": "<id>", "windows": [node, ...]}` where a node is
//! `{"path", "role", "name", "states": [..], "text"?, "extents"?: {x,y,width,height}, "children": [..]}`.
//! Missing or unknown states mean "not enabled / not visible": fail closed.
use crate::contract::*;
use serde_json::Value;

#[derive(Debug, PartialEq, Eq)]
pub struct ShapeError(pub String);

pub fn map_role(r: &str) -> Role {
    match r {
        "frame" | "window" => Role::Window,
        "dialog" | "alert" | "file chooser" => Role::Dialog,
        "push button" | "button" => Role::Button,
        "text" | "entry" => Role::TextField,
        "password text" => Role::PasswordField,
        "label" => Role::Label,
        "check box" => Role::Checkbox,
        "list" | "list box" => Role::List,
        "list item" => Role::ListItem,
        "menu item" => Role::MenuItem,
        _ => Role::Unknown,
    }
}

fn convert(v: &Value, app: &str, window: &str) -> Result<UiNode, ShapeError> {
    let path = v["path"]
        .as_str()
        .ok_or_else(|| ShapeError("node without path".into()))?;
    let role_s = v["role"].as_str().unwrap_or("");
    let states: Vec<&str> = v["states"]
        .as_array()
        .map(|a| a.iter().filter_map(|s| s.as_str()).collect())
        .unwrap_or_default();
    let has = |s: &str| states.contains(&s);
    let role = map_role(role_s);
    let ext = &v["extents"];
    let g = |k: &str| ext[k].as_i64().unwrap_or(0) as i32;
    let mut children = Vec::new();
    for c in v["children"]
        .as_array()
        .map(|a| a.as_slice())
        .unwrap_or(&[])
    {
        children.push(convert(c, app, window)?);
    }
    Ok(UiNode {
        id: path.into(),
        role,
        name: v["name"].as_str().unwrap_or("").into(),
        value: v["text"].as_str().map(|s| s.to_string()),
        focused: has("focused"),
        enabled: has("enabled") && has("sensitive"),
        visible: has("showing") && has("visible"),
        modal: has("modal"),
        checked: has("checked"),
        selected: has("selected"),
        secret: role_s == "password text",
        bounds: Rect {
            x: g("x"),
            y: g("y"),
            w: g("width"),
            h: g("height"),
        },
        app_id: app.into(),
        window_id: window.into(),
        children,
    })
}

pub fn from_atspi_json(snapshot_id: &str, json: &str) -> Result<Snapshot, ShapeError> {
    let v: Value = serde_json::from_str(json).map_err(|e| ShapeError(e.to_string()))?;
    let app = v["app"]
        .as_str()
        .filter(|s| !s.is_empty())
        .ok_or_else(|| ShapeError("missing app".into()))?;
    let wins = v["windows"]
        .as_array()
        .ok_or_else(|| ShapeError("missing windows".into()))?;
    let mut roots = Vec::new();
    for w in wins {
        let wid = w["path"]
            .as_str()
            .ok_or_else(|| ShapeError("window without path".into()))?;
        roots.push(convert(w, app, wid)?);
    }
    Ok(Snapshot::new(snapshot_id, roots))
}
