use super::support::{prove_or_quote, Support};

fn published(text: &str, answer: &str) -> bool {
    let passage = Support {
        chunk_id: "c1".into(),
        label: "[policy.txt #c1]".into(),
        section: None,
        text: text.into(),
    };
    !prove_or_quote(
        "What does it say?",
        &format!("{answer} [policy.txt #c1]"),
        &[passage],
        &[],
    )
    .unwrap()
    .limited
}

const POLICY: &str = "Laptops may be borrowed for 14 days. Late returns cost 5 GBP per day. Loans are approved by Maria Lopez. In 2024, the library lent 310 laptops.";

#[test]
fn a_supported_sentence_in_other_words_is_published() {
    for answer in [
        "Laptops can be borrowed for 14 days.",
        "You can borrow laptops for 14 days.",
        "Late returns cost £5 a day.",
        "The cost of late returns is 5 GBP per day.",
        "Maria Lopez approves loans.",
        "The library lent 310 laptops in 2024.",
        "According to the policy, late returns cost 5 GBP per day.",
        "Laptops can be borrowed for 14 days, and late returns cost 5 GBP per day.",
    ] {
        assert!(published(POLICY, answer), "{answer}");
    }
}

#[test]
fn a_changed_entity_figure_period_unit_or_polarity_is_refused() {
    for answer in [
        "Tablets can be borrowed for 14 days.",
        "Laptops can be borrowed for 5 days.",
        "Laptops can be borrowed for 14 weeks.",
        "Laptops can not be borrowed for 14 days.",
        "Laptops must be borrowed for 14 days.",
        "Late returns cost $5 per day.",
        "Late returns cost 5 USD per day.",
        "Late returns cost 5 GBP per week.",
        "John Smith approves loans.",
        "Loans approve Maria Lopez.",
        "The library lent 310 laptops in 2023.",
        "According to the 2023 report, late returns cost 5 GBP per day.",
        "Laptops can be borrowed for 14 days, and late returns cost 14 GBP per day.",
    ] {
        assert!(!published(POLICY, answer), "{answer}");
    }
}

#[test]
fn an_omitted_qualifier_or_side_of_a_comparison_is_refused() {
    for (text, answer) in [
        (
            "Staff may borrow laptops only with approval.",
            "Staff can borrow laptops.",
        ),
        (
            "Laptops may be borrowed for up to 14 days.",
            "Laptops can be borrowed for 14 days.",
        ),
        (
            "In 2024, fees were waived for students only.",
            "Fees were waived for students.",
        ),
        (
            "North revenue was higher than South revenue.",
            "North revenue was higher.",
        ),
        (
            "North revenue was higher than South revenue.",
            "South revenue was higher than North revenue.",
        ),
        (
            "Fees are waived for students. However, this applies to first years.",
            "Students have fees waived for them.",
        ),
        ("The fee is 5 GBP. Except on Sundays.", "The fee is £5."),
        (
            "Refunds can be issued within 14 days.",
            "You can issue refunds within 14 days.",
        ),
        ("Plan A costs 5 GBP per month.", "Plan costs £5 a month."),
        ("The fee for students is 5 GBP.", "The fee is 5 GBP."),
        (
            "Late returns cost 5 GBP per day.",
            "Late returns cost 5 GBP.",
        ),
        (
            "No, contractors may borrow laptops.",
            "No contractors can borrow laptops.",
        ),
    ] {
        assert!(!published(text, answer), "{answer}");
    }
}

/// A01: a tokeniser that dropped non-Latin letters published any text around the right figure.
#[test]
fn a_fabrication_in_another_script_is_refused() {
    for (source, fabricated) in [
        (
            "कर्मचारियों को हर साल 25 दिन की छुट्टी मिलती है।",
            "कर्मचारियों को 25 दिन का वेतन जुर्माना देना होगा।",
        ),
        ("社員は毎年25日の休暇を取得できます。", "社員は25日以内に退職しなければなりません。"),
        (
            "Сотрудники получают 25 дней отпуска в год.",
            "Сотрудники должны отработать 25 дней без оплаты.",
        ),
        ("Employees get 25 days of leave each year.", "Сотрудники должны отработать 25 дней."),
        ("社員は25日の休暇を取得できます。", "社員は25日の休暇を取得できません。"),
    ] {
        assert!(!published(source, fabricated), "{fabricated}");
        assert!(published(source, source), "{source}");
    }
    // one sentence of an unspaced text is still found and published on its own
    assert!(published(
        "社員は毎年25日の休暇を取得できます。事務所は土曜日に閉まります。",
        "事務所は土曜日に閉まります。"
    ));
    assert!(!published("The café opens at 9.", "The caf opens at 9."));
}

/// A03: an abbreviation, an initial or a list number is not the end of a sentence.
#[test]
fn abbreviations_and_list_markers_do_not_split_sentences() {
    use super::text::segments;
    for one in [
        "Loans need approval by Dr. Maria Lopez.",
        "Claim travel, e.g. rail and bus fares.",
        "The form is signed by J. Smith.",
        "1. Switch off the mains.",
        "Fees are approx. 5 GBP.",
    ] {
        assert_eq!(segments(one), [one]);
    }
    assert_eq!(segments("No. The office is closed.").len(), 2);
    assert_eq!(segments("Choose Plan A. The fee is 5 GBP.").len(), 2);
    let source = "Loans need approval by Dr. Maria Lopez. Claim travel, e.g. rail and bus fares.";
    assert!(published(source, "Loans need approval by Dr. Maria Lopez."));
    assert!(published("1. Switch off the mains. 2. Open the panel.", "Open the panel."));
}

/// A05: how a number or a date is written decides nothing; its value still does.
#[test]
fn a_number_or_date_written_another_way_is_the_same_one() {
    for (source, same, other) in [
        (
            "The notice period is three months.",
            "The notice period is 3 months.",
            "The notice period is 4 months.",
        ),
        (
            "The contract ends on 2027-03-01.",
            "The contract ends on 1 March 2027.",
            "The contract ends on 2 March 2027.",
        ),
        (
            "The budget is £1.5 million.",
            "The budget is £1,500,000.",
            "The budget is £1,500.",
        ),
    ] {
        let passage = crate::query::fakes::passage("c1", "v1", source);
        let boundary = docket_core::query::Boundary {
            version_ids: vec!["v1".into()],
        };
        let out = |draft: &str| {
            let draft = format!("{draft} [policy.txt #c1]");
            let passages = std::slice::from_ref(&passage);
            super::publish("What does it say?", &draft, passages, &boundary, &[])
        };
        let good = out(same);
        assert!(!good.abstained && good.violations.is_empty(), "{good:?}");
        assert!(good.answer.starts_with(same), "{good:?}");
        let bad = out(other);
        assert!(bad.abstained || !bad.answer.starts_with(other), "{bad:?}");
    }
}
