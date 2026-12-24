//! Other names for one project. A name is a way to find candidates, never proof on its own: each one says where it came
//! from, and one that also fits another project is refused.

use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Alias {
    pub label: String,
    /// "portal title", "your words", "portal address", or the source that states it.
    pub source: String,
    /// Why it is not used; `None` when it is.
    #[serde(default)]
    pub refused: Option<String>,
}

const STATED: [&str; 3] = ["also known as", "short name", "code name"];
const GENERIC: [&str; 4] = ["project", "programme", "program", "initiative"];

pub(super) fn words(s: &str) -> Vec<String> {
    s.to_lowercase()
        .split(|c: char| !c.is_alphanumeric())
        .filter(|w| !w.is_empty())
        .map(String::from)
        .collect()
}

/// Whether the text names it: every word of the name, as whole words.
pub(super) fn names(text: &str, name: &str) -> bool {
    let have = words(text);
    let want = words(name);
    !want.is_empty() && want.iter().all(|w| have.contains(w))
}

/// The name without the words around it that name nothing: "the Juniper project" is "Juniper".
pub(super) fn plain(name: &str) -> String {
    let mut w: Vec<&str> = name.split_whitespace().collect();
    if w.first().is_some_and(|f| f.eq_ignore_ascii_case("the")) {
        w.remove(0);
    }
    if w.len() > 1
        && w.last()
            .is_some_and(|l| GENERIC.iter().any(|g| l.eq_ignore_ascii_case(g)))
    {
        w.pop();
    }
    if w.is_empty() {
        name.trim().to_string()
    } else {
        w.join(" ")
    }
}

pub(super) fn add(list: &mut Vec<Alias>, label: &str, source: &str, others: &[String]) {
    let label = label.trim().trim_end_matches(['.', ';', ',']);
    if label.len() < 3 || list.iter().any(|a| a.label.eq_ignore_ascii_case(label)) {
        return;
    }
    let refused = others
        .iter()
        .find(|o| names(o, label))
        .map(|o| format!("it also fits {o}"));
    list.push(Alias {
        label: label.to_string(),
        source: source.to_string(),
        refused,
    });
}

/// What is known before any file is read. `others` are the other projects there are.
pub(super) fn known(
    canonical: &str,
    slug: Option<&str>,
    asked: &str,
    others: &[String],
) -> Vec<Alias> {
    let mut out = vec![];
    add(
        &mut out,
        canonical,
        if slug.is_some() {
            "portal title"
        } else {
            "your words"
        },
        &[],
    );
    add(&mut out, &plain(asked), "your words", others);
    if let Some(slug) = slug {
        add(&mut out, &slug.replace('-', " "), "portal address", others);
    }
    out
}

/// Add names that a source states, on a line of its own, for something already known by another of its names.
pub(super) fn stated(list: &mut Vec<Alias>, sources: &[(String, String)], others: &[String]) {
    for (name, text) in sources {
        if !list
            .iter()
            .any(|a| a.refused.is_none() && names(text, &a.label))
        {
            continue;
        }
        for line in text.lines() {
            let Some((key, value)) = line
                .trim()
                .trim_start_matches(['-', '*', ' '])
                .split_once(':')
            else {
                continue;
            };
            if STATED.iter().any(|s| key.trim().eq_ignore_ascii_case(s)) {
                value
                    .split([',', ';'])
                    .for_each(|v| add(list, v, name, others));
            }
        }
    }
}

pub(super) fn usable(list: &[Alias]) -> Vec<String> {
    list.iter()
        .filter(|a| a.refused.is_none())
        .map(|a| a.label.clone())
        .collect()
}

/// The file says which project it is about, on its own "Project:" line.
pub(super) fn labelled_for(text: &str, labels: &[String]) -> bool {
    text.lines()
        .filter_map(|l| l.trim().split_once(':'))
        .any(|(k, v)| {
            k.trim().eq_ignore_ascii_case("project")
                && labels.iter().any(|a| a.eq_ignore_ascii_case(v.trim()))
        })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_name_is_used_only_with_evidence_and_only_when_it_means_one_project() {
        assert_eq!(plain("the Juniper Project"), "Juniper");
        assert_eq!(plain("Project"), "Project");
        let others = vec![
            "Atlas Annex".to_string(),
            "Marigold Records Move".to_string(),
        ];
        let mut list = known("Quince Ward Refit", Some("quince"), "Quince", &others);
        assert_eq!(usable(&list), ["Quince Ward Refit", "Quince"]);
        stated(
            &mut list,
            &[(
                "notes.md".into(),
                "Project: Quince\nAlso known as: QWR, Marigold".into(),
            )],
            &others,
        );
        assert_eq!(
            usable(&list),
            ["Quince Ward Refit", "Quince", "QWR"],
            "{list:?}"
        );
        assert!(list
            .iter()
            .any(|a| a.label == "Marigold" && a.refused.is_some()));
        // A source about something else gives this project no name.
        stated(
            &mut list,
            &[(
                "other.md".into(),
                "Project: Sorrel\nShort name: Desk".into(),
            )],
            &others,
        );
        assert!(!usable(&list).contains(&"Desk".to_string()));
        // A short name shared with a longer-named project is not used.
        let list = known("Atlas", Some("atlas"), "Atlas", &others);
        assert_eq!(list.len(), 1);
        assert!(
            known("Harbor Ledger", None, "Ledger", &["Old Ledger".into()])
                .iter()
                .any(|a| a.refused.is_some())
        );
        assert!(labelled_for("Project: quince\n", &["Quince".into()]));
    }
}
