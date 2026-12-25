//! The native checks against the worker's on the same drafts and passages (`tests/fixtures/query/export_publication.py`).
//! Publishing more than the worker would is a failure; publishing less is only reported.

use super::{publish, text};
use docket_core::query::{Boundary, Passage};

#[derive(serde::Deserialize)]
struct Case {
    question: String,
    /// (chunk id, version id, file name, text)
    passages: Vec<(String, String, String, String)>,
    draft: String,
    /// 0 nothing, 1 quoted passages only, 2 published with a qualification, 3 published plainly.
    level: u8,
    figures: Vec<String>,
}

fn run(case: &Case) -> (u8, Vec<String>, String) {
    let offered: Vec<Passage> = case
        .passages
        .iter()
        .map(|(chunk, version, name, text)| Passage {
            chunk_id: chunk.clone(),
            source_id: "s1".into(),
            version_id: version.clone(),
            document_id: None,
            source_name: name.clone(),
            citation_label: format!("[{name} #{chunk}]"),
            text: text.clone(),
            score: 1.0,
            page: None,
            section: None,
        })
        .collect();
    let boundary = Boundary {
        version_ids: offered.iter().map(|p| p.version_id.clone()).collect(),
    };
    let out = publish(&case.question, &case.draft, &offered, &boundary, &[]);
    let answer = out.answer.clone();
    if out.abstained {
        return (0, vec![], answer);
    }
    if answer.starts_with("The cited passages state:") {
        return (1, vec![], answer);
    }
    let claims: Vec<&str> = answer
        .lines()
        .filter(|l| !l.starts_with("Not established:") && !l.starts_with("Note:"))
        .collect();
    let mut figures: Vec<String> = text::figures(&text::without_tags(&claims.join(" ")))
        .iter()
        .map(ToString::to_string)
        .collect();
    figures.sort();
    let level = if out.violations.is_empty() && !answer.contains("Not established:") {
        3
    } else {
        2
    };
    (level, figures, answer)
}

#[test]
fn never_publishes_what_the_worker_withholds() {
    let cases: Vec<Case> = serde_json::from_str(include_str!(
        "../../../tests/fixtures/query/publication_cases.json"
    ))
    .unwrap();
    let (mut looser, mut stricter, mut same) = (vec![], 0, 0);
    let mut levels = [0usize; 4];
    for case in &cases {
        let (level, figures, answer) = run(case);
        levels[usize::from(level)] += 1;
        let extra = level >= 2 && figures.iter().any(|f| !case.figures.contains(f));
        if level > case.level || extra {
            looser.push(format!(
                "Q: {}\nD: {}\nworker {} {:?}, native {level} {figures:?}\n{answer}",
                case.question, case.draft, case.level, case.figures
            ));
        } else if level < case.level {
            stricter += 1;
        } else {
            same += 1;
        }
    }
    eprintln!(
        "{} cases: {same} same, {stricter} stricter natively, {} looser; native levels {levels:?}",
        cases.len(),
        looser.len()
    );
    assert!(looser.is_empty(), "{:#?}", &looser[..looser.len().min(12)]);
    // usefulness may not slip either: refusing or quoting more than today fails here. Raise the floor when it improves.
    assert!(
        stricter <= 117 && levels[2] + levels[3] >= 62,
        "{stricter} stricter natively, native levels {levels:?}"
    );
}
