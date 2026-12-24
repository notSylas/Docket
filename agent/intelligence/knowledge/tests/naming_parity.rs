//! File names, identifiers and front matter against Python's answers on the same inputs (`naming/generate.py`).

use docket_knowledge::naming::named_files;
use docket_knowledge::references::{asks_document_metadata, front_matter, identifiers};
use serde_json::Value;

fn strings(value: &Value) -> Vec<String> {
    serde_json::from_value(value.clone()).unwrap()
}

#[test]
fn the_same_files_identifiers_and_front_matter_as_python() {
    let cases: Value = serde_json::from_str(include_str!("naming/cases.json")).unwrap();
    let (eligible, ineligible) = (strings(&cases["eligible"]), strings(&cases["ineligible"]));
    let eligible: Vec<&str> = eligible.iter().map(String::as_str).collect();
    let ineligible: Vec<&str> = ineligible.iter().map(String::as_str).collect();
    for case in cases["names"].as_array().unwrap() {
        let question = case["question"].as_str().unwrap();
        let named = named_files(question, &eligible, &ineligible);
        assert_eq!(
            named.single.as_deref(),
            case["single"].as_str(),
            "{question}"
        );
        assert_eq!(named.available, strings(&case["available"]), "{question}");
        assert_eq!(
            named.unavailable,
            strings(&case["unavailable"]),
            "{question}"
        );
        assert_eq!(named.unknown, strings(&case["unknown"]), "{question}");
    }
    for case in cases["identifiers"].as_array().unwrap() {
        let question = case[0].as_str().unwrap();
        assert_eq!(identifiers(question), strings(&case[1]), "{question}");
    }
    for case in cases["metadata"].as_array().unwrap() {
        let question = case[0].as_str().unwrap();
        assert_eq!(
            asks_document_metadata(question),
            case[1] == true,
            "{question}"
        );
    }
    for case in cases["front"].as_array().unwrap() {
        let openings: Vec<(String, String)> = serde_json::from_value(case[0].clone()).unwrap();
        let openings: Vec<(&str, &str)> = openings
            .iter()
            .map(|(id, body)| (id.as_str(), body.as_str()))
            .collect();
        assert_eq!(front_matter(&openings, 2), strings(&case[1]));
    }
}
