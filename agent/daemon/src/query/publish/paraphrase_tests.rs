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
