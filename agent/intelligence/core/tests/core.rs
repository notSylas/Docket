//! Boundary and mutation tests of the execution and verification contracts.

use docket_core::contract::*;
use docket_core::decimal::Decimal;
use docket_core::execute::execute;
use docket_core::serve::answer;
use docket_core::verify::{answer_status, judge, Claim, ClaimStatus, Reason, Support};

fn unit(scale: Option<&str>) -> Unit {
    Unit {
        currency: Some("GBP".into()),
        scale: scale.map(String::from),
        ..Unit::default()
    }
}

fn operand(id: &str, value: &str) -> BoundOperand {
    BoundOperand {
        id: id.into(),
        value: Some(value.into()),
        unit: unit(Some("thousands")),
        version_id: "v1".into(),
        ..BoundOperand::default()
    }
}

fn request(operation: Operation, operands: Vec<BoundOperand>) -> ExecutionRequest {
    let constraints = Constraints {
        authorized_versions: vec!["v1".into()],
        ..Constraints::default()
    };
    ExecutionRequest {
        v: 1,
        operation,
        operands,
        constraints,
        aggregate: None,
        pick: None,
        places: None,
        precision: None,
    }
}

fn code(request: &ExecutionRequest) -> RefusalCode {
    execute(request).expect_err("must refuse").code
}

fn value(request: &ExecutionRequest) -> String {
    execute(request)
        .expect("must compute")
        .value
        .expect("a value")
}

#[test]
fn decimals_behave_as_python_decimal() {
    let d = |s: &str| Decimal::parse(s).unwrap();
    assert_eq!(d("1.50").add(&d("1"), 60).unwrap().to_string(), "2.50");
    assert_eq!(d("0.1").add(&d("0.2"), 60).unwrap().to_string(), "0.3");
    assert_eq!(
        d("1").div(&d("3"), 28).unwrap().to_string(),
        "0.3333333333333333333333333333"
    );
    assert_eq!(
        d("2").div(&d("3"), 28).unwrap().to_string(),
        "0.6666666666666666666666666667"
    );
    assert_eq!(d("10.00").div(&d("4"), 60).unwrap().to_string(), "2.50");
    assert_eq!(d("-1.005").quantize(2, true).to_string(), "-1.01");
    assert_eq!(d("1.005").quantize(2, false).to_string(), "1.00");
    assert_eq!(d("1E+3").to_string(), "1000");
    assert_eq!(d("0.000012").to_string(), "0.000012");
    assert!(
        Decimal::parse("NaN").is_err()
            && Decimal::parse("1,000").is_err()
            && Decimal::parse("1e999999").is_err()
    );
}

#[test]
fn scale_is_neither_lost_nor_applied_twice() {
    let mut a = operand("a", "1.5");
    a.unit = unit(Some("millions"));
    a.factor = Some("1000000".into());
    let mut b = operand("b", "500");
    b.factor = Some("1000".into());
    let mut r = request(Operation::Sum, vec![a, b]);
    r.constraints.aligned_by_factor = true;
    assert_eq!(value(&r), "2000000.0");
    assert_eq!(execute(&r).unwrap().unit.scale, None);
    for wrong in [None, Some("1"), Some("1000000")] {
        let mut mutated = r.clone();
        mutated.operands[1].factor = wrong.map(String::from);
        assert_eq!(code(&mutated), RefusalCode::IncompatibleUnits, "{wrong:?}");
    }
}

#[test]
fn a_half_year_is_not_one_month() {
    let months = ["january", "february", "march", "april", "may", "june"];
    let mut april = operand("apr", "40");
    april.members = vec!["april".into()];
    let mut r = request(Operation::Sum, vec![april]);
    r.constraints.required_members = months.iter().map(ToString::to_string).collect();
    assert_eq!(code(&r), RefusalCode::IncompleteCoverage);
}

#[test]
fn every_mutation_of_a_sound_sum_refuses() {
    let sound = request(Operation::Sum, vec![operand("a", "10"), operand("b", "20")]);
    assert_eq!(value(&sound), "30");
    let mutate = |f: fn(&mut ExecutionRequest)| {
        let mut r = sound.clone();
        f(&mut r);
        code(&r)
    };
    assert_eq!(
        mutate(|r| r.operands[1].id = "a".into()),
        RefusalCode::DuplicateOperand
    );
    assert_eq!(
        mutate(|r| r.operands[1].version_id = "other".into()),
        RefusalCode::Unauthorized
    );
    assert_eq!(
        mutate(|r| r.operands[1].unit = unit(Some("millions"))),
        RefusalCode::IncompatibleUnits
    );
    assert_eq!(
        mutate(|r| r.operands[1].value = None),
        RefusalCode::MissingValues
    );
    assert_eq!(
        mutate(|r| r.operands[1].total_line = true),
        RefusalCode::SummaryRows
    );
    assert_eq!(
        mutate(|r| r.constraints.expected_operands = Some(3)),
        RefusalCode::IncompleteCoverage
    );
    assert_eq!(
        mutate(|r| r.constraints.required_periods = vec!["april".into()]),
        RefusalCode::PeriodMismatch
    );
    assert_eq!(
        mutate(|r| {
            r.constraints.same_measure = true;
            r.operands[0].measure = Some("revenue".into());
            r.operands[1].measure = Some("cost".into());
        }),
        RefusalCode::MeasureMismatch
    );
    assert_eq!(
        mutate(|r| r.operands.iter_mut().for_each(|o| o.unit = Unit {
            percent: true,
            ..Unit::default()
        })),
        RefusalCode::IncompatibleUnits
    );
}

#[test]
fn percent_change_keeps_its_direction() {
    let up = request(
        Operation::PercentChange,
        vec![operand("a", "100"), operand("b", "125")],
    );
    let down = request(
        Operation::PercentChange,
        vec![operand("b", "125"), operand("a", "100")],
    );
    assert_eq!(value(&up), "25.00");
    assert_eq!(value(&down), "-20.0");
    assert_eq!(
        code(&request(
            Operation::PercentChange,
            vec![operand("a", "0"), operand("b", "1")]
        )),
        RefusalCode::Unsupported
    );
    assert_eq!(
        code(&request(
            Operation::Divide,
            vec![operand("a", "1"), operand("b", "0")]
        )),
        RefusalCode::Unsupported
    );
}

#[test]
fn a_tie_is_never_picked() {
    let tie = request(
        Operation::Argmax,
        vec![operand("a", "5"), operand("b", "5.0")],
    );
    assert_eq!(code(&tie), RefusalCode::AmbiguousRow);
    assert_eq!(execute(&tie).unwrap_err().operands, ["a", "b"]);
    let clear = execute(&request(
        Operation::Argmin,
        vec![operand("a", "-0.9"), operand("b", "0.4")],
    ))
    .unwrap();
    assert_eq!(clear.winners, ["a"]);
}

#[test]
fn an_unreadable_request_is_refused_not_guessed() {
    for line in [
        "",
        "{}",
        r#"{"v":1,"operation":"eval","operands":[],"constraints":{"authorized_versions":[]}}"#,
        r#"{"v":1,"operation":"sum","operands":[],"constraints":{"authorized_versions":[],"unknown":1}}"#,
    ] {
        assert!(
            matches!(answer(line), ExecutionResponse::Refused(_)),
            "{line}"
        );
    }
}

#[test]
fn march_evidence_does_not_support_an_april_claim() {
    let fact = SemanticFact {
        entity: "North".into(),
        measure: "revenue".into(),
        period: Some("March 2025".into()),
        unit: unit(None),
        raw_value: "500".into(),
        value: "500".into(),
        version_id: "v1".into(),
        evidence: vec![EvidenceRef {
            id: "c1".into(),
            version_id: "v1".into(),
            ..EvidenceRef::default()
        }],
    };
    let claim = Claim {
        entity: "north".into(),
        measure: "Revenue".into(),
        period: Some("March 2025".into()),
        unit: unit(None),
        value: "500.0".into(),
        version_id: "v1".into(),
        citations: vec!["c1".into()],
    };
    let scope = vec!["v1".to_string()];
    let judged = |f: fn(&mut Claim)| {
        let mut c = claim.clone();
        f(&mut c);
        judge(&c, std::slice::from_ref(&fact), &scope)
    };
    let not = |reason| Support::Unsupported { reason };
    assert_eq!(judged(|_| {}), Support::Supported);
    assert_eq!(
        judged(|c| c.period = Some("April 2025".into())),
        not(Reason::Period)
    );
    assert_eq!(judged(|c| c.period = None), not(Reason::Period));
    assert_eq!(judged(|c| c.entity = "South".into()), not(Reason::Entity));
    assert_eq!(judged(|c| c.measure = "cost".into()), not(Reason::Measure));
    assert_eq!(
        judged(|c| c.unit.currency = Some("USD".into())),
        not(Reason::Unit)
    );
    assert_eq!(
        judged(|c| c.unit.scale = Some("thousands".into())),
        not(Reason::Scale)
    );
    assert_eq!(
        judged(|c| c.version_id = "v2".into()),
        not(Reason::Unauthorized)
    );
    assert_eq!(judged(|c| c.citations.clear()), not(Reason::NoCitation));
    assert_eq!(
        judged(|c| c.citations.push("c9".into())),
        not(Reason::UnknownCitation)
    );
    assert_eq!(judged(|c| c.value = "600".into()), Support::Contradicted);
    assert_eq!(
        answer_status(&[Support::Supported, not(Reason::Period)]),
        ClaimStatus::Partial
    );
    assert_eq!(answer_status(&[]), ClaimStatus::Withheld);
}

/// A02: "annual" or "monthly" beside the asked year does not make it another period.
#[test]
fn a_cadence_word_beside_the_asked_year_is_not_another_period() {
    use docket_core::audit::{audit, Evidence, UNBOUND};
    let unbound = |question: &str, text: &str| {
        let held = Evidence {
            chunk_id: "c1".into(),
            version_id: "v1".into(),
            label: "[policy.txt #c1]".into(),
            source_name: "policy.txt".into(),
            text: text.into(),
            trusted: text.into(),
            plain: text.into(),
            ..Evidence::default()
        };
        let draft = format!("{text} [policy.txt #c1]");
        audit(question, &draft, &[&held], &[&held], &[], &[], &[]).has(UNBOUND)
    };
    for text in [
        "The annual membership fee in 2024 was 5 GBP.",
        "The monthly membership fee in 2024 was 5 GBP.",
        "In 2024 the weekly membership fee was 5 GBP.",
    ] {
        assert!(
            !unbound("What was the membership fee in 2024?", text),
            "{text}"
        );
    }
    // another year, or another frequency than the one asked, is still another period
    assert!(unbound(
        "What was the membership fee in 2024?",
        "The annual membership fee in 2023 was 5 GBP."
    ));
    assert!(unbound(
        "What was the annual membership fee in 2024?",
        "The monthly membership fee in 2024 was 5 GBP."
    ));
}

/// Only a heading's whole name is a name and not a figure: a number with one word of it is a claim.
#[test]
fn part_of_a_heading_name_does_not_excuse_a_figure() {
    use docket_core::audit::{stray_figures, Evidence};
    let stray = |section: &str, text: &str, question: &str, draft: &str| {
        let held = Evidence {
            section: Some(section.into()),
            text: text.into(),
            trusted: text.into(),
            plain: text.into(),
            ..Evidence::default()
        };
        !stray_figures(question, draft, &[&held]).is_empty()
    };
    let crane = "Crane Hire Agreement - 25 Tonne Mobile Crane > Charges";
    let text = "The maximum load is 20 tonne. The Hirer pays GBP 1,940 per month.";
    for draft in [
        "The maximum load is 25 tonne.",
        "The maximum load is 25 tonne mobile.",
        "It lifts 25 tonne safely.",
    ] {
        assert!(
            stray(crane, text, "What is the maximum load?", draft),
            "{draft}"
        );
    }
    let named = "The monthly charge for the 25 tonne mobile crane is GBP 1,940.";
    assert!(!stray(
        crane,
        text,
        "What is the monthly charge for the mobile crane?",
        named
    ));
    assert!(!stray(
        crane,
        text,
        "What does the 25 tonne mobile crane cost a month?",
        named
    ));
    // the question asks for that very quantity
    for question in [
        "How many tonnes can the crane lift?",
        "What is the tonnage of the crane?",
    ] {
        assert!(
            stray(crane, text, question, "It is a 25 tonne mobile crane."),
            "{question}"
        );
    }
    let visits = "Service Plan > 3 Visits";
    assert!(stray(
        visits,
        "The plan is billed yearly.",
        "What does the plan include?",
        "It includes 3 visits."
    ));
    let two = "Service Plan > 3 Site Visits";
    assert!(stray(
        two,
        "The plan is billed yearly.",
        "How many visits are there?",
        "There are 3 site visits."
    ));
}
