use crate::query::fakes::passage;
use crate::query::publish::{publish, Published};
use docket_core::query::Boundary;

const LEASE: &str = "# Lease: 12 Quay Street\nThe tenant is Harbor Bakery Ltd. The landlord is M. Osei.\nThe monthly rent is 1,450 pounds, due on the first of each month.\nThe deposit is 2,900 pounds and is returned within 30 days of the lease ending.\nEither side may end the lease with three months' written notice after the first year.\nThe lease began on 1 April 2026.\nNo pets are allowed except assistance animals.";
const COLD: &str = "# Cold store service contract\nThe contractor is Northwind Refrigeration.\nThe annual fee is 3,200 pounds, payable in two halves in January and July.\nEither party may end this contract with 60 days of written notice.\nEmergency call-outs are answered within 4 hours, including weekends.";
const SUPPLIER: &str = "# Supplier Agreement\nInvoices are payable within 21 days of delivery.\nEither party may end this agreement with 45 days of written notice.";

fn ask(question: &str, texts: &[&str]) -> Published {
    let passages: Vec<_> = texts
        .iter()
        .enumerate()
        .map(|(n, t)| passage(&format!("c{n}"), &format!("v{n}"), t))
        .collect();
    let boundary = Boundary {
        version_ids: (0..texts.len()).map(|n| format!("v{n}")).collect(),
    };
    // the draft says nothing the answer could be taken from
    publish(
        question,
        "They differ. [policy.txt #c0]",
        &passages,
        &boundary,
        &[],
    )
}

fn concludes(question: &str, texts: &[&str], conclusion: &str) {
    let out = ask(question, texts);
    assert!(
        !out.abstained && out.violations.is_empty() && out.answer.starts_with(conclusion),
        "{question}\n{}",
        out.answer
    );
}

fn declines(question: &str, texts: &[&str]) {
    let out = ask(question, texts);
    assert!(!out.answer.contains("From your files:"), "{}", out.answer);
}

/// The questions of the real-model journeys that were quoted back or refused.
#[test]
fn the_journey_questions_are_computed_from_the_files() {
    let files = [LEASE, COLD, SUPPLIER];
    for (question, conclusion) in [
        (
            "Which is cheaper, the deposit on Quay Street or the annual cold store fee?",
            "The deposit on Quay Street is cheaper: 2,900 pounds, against 3,200 pounds for the annual cold store fee. The difference is 300 pounds. Note that the annual cold store fee is per year; the deposit on Quay Street is not stated as recurring.",
        ),
        (
            "Which has the longer notice period, the lease or the cold store contract?",
            "The lease has the longer notice period: three months, against 60 days for the cold store contract.",
        ),
        (
            "Is the notice for the lease longer than for the cold store contract?",
            "Yes. The notice for the lease (three months) is longer than for the cold store contract (60 days).",
        ),
        (
            "What is the total of the deposit and one month of rent on Quay Street?",
            "Together that is 4,350 pounds. That is 2,900 pounds for the deposit plus 1,450 pounds for one month of rent on Quay Street.",
        ),
        (
            "What do the annual cold store fee and the deposit add up to?",
            "Together that is 6,100 pounds.",
        ),
    ] {
        concludes(question, &files, conclusion);
    }
}

#[test]
fn differences_superlatives_multiples_and_averages() {
    let files = [LEASE, COLD, SUPPLIER];
    for (question, conclusion) in [
        (
            "What is the difference between the deposit and the annual cold store fee?",
            "The difference is 300 pounds: the annual cold store fee (3,200 pounds) is more than the deposit (2,900 pounds).",
        ),
        (
            "Compare the deposit with the annual cold store fee and explain the difference",
            "The difference is 300 pounds:",
        ),
        (
            "How much more is the annual cold store fee than the deposit?",
            "The difference is 300 pounds:",
        ),
        (
            "How much cheaper is the annual cold store fee than the deposit?",
            "The annual cold store fee is not cheaper than the deposit. The difference is 300 pounds:",
        ),
        (
            "Which has the longest notice period, the lease, the cold store contract or the supplier agreement?",
            "The lease has the longest notice period: three months, against 60 days for the cold store contract and 45 days for the supplier agreement.",
        ),
        (
            "Which is the cheapest of the deposit, the rent or the annual cold store fee?",
            "These cannot be compared or combined as they stand:",
        ),
        (
            "What is the total of the deposit and three months of rent?",
            "Together that is 7,250 pounds. That is 2,900 pounds for the deposit plus 3 × 1,450 pounds for three months of rent.",
        ),
        (
            "What is the average of the deposit and the annual cold store fee?",
            "The average is 3,050 pounds",
        ),
        (
            "Is the supplier notice longer than the cold store notice?",
            "No. The supplier notice (45 days) is not longer than the cold store notice (60 days).",
        ),
    ] {
        concludes(question, &files, conclusion);
    }
}

#[test]
fn figures_that_do_not_agree_are_explained_not_compared() {
    let dollars = "# Storage agreement\nThe storage fee is $3,000.";
    let out = ask(
        "Which is cheaper, the deposit or the storage fee?",
        &[LEASE, dollars],
    );
    assert!(
        out.answer.contains("different currencies") && !out.answer.contains("is cheaper:"),
        "{}",
        out.answer
    );
    let out = ask(
        "Which is higher, the rent or the annual cold store fee?",
        &[LEASE, COLD],
    );
    assert!(
        out.answer
            .contains("the rent is given per month and the annual cold store fee per year"),
        "{}",
        out.answer
    );
    // a month may be 28 days
    let month = "# Lease\nEither side may end the lease with one month of notice.";
    let days = "# Cold store contract\nThe cold store contract needs 30 days of notice.";
    let out = ask(
        "Which has the longer notice period, the lease or the cold store contract?",
        &[month, days],
    );
    assert!(
        out.answer.contains("28 to 31 days") && !out.answer.contains("has the longer"),
        "{}",
        out.answer
    );
}

#[test]
fn nothing_is_computed_from_a_figure_that_is_not_surely_the_one_asked_for() {
    let q = "Which is cheaper, the deposit or the annual cold store fee?";
    for lease in [
        "# Lease\nThe deposit is not 2,900 pounds.",
        "# Lease\nThe deposit was 2,900 pounds.",
        "# Lease\nThe deposit is up to 2,900 pounds.",
        "# Lease\nThe deposit is 2,900 pounds. However, students pay nothing.",
        "# Lease\nThe deposit is 2,900 pounds if the tenant is a company.",
        "# Lease\nA surcharge of 40 pounds applies to the deposit.",
        "# Lease\nThe surcharge on the deposit is 40 pounds.",
        // two figures for one thing
        "# Lease\nThe deposit is 2,900 pounds. The deposit for parking is 100 pounds.",
        "# Lease\nThe bond is 2,900 pounds.",
    ] {
        declines(q, &[lease, COLD]);
    }
    for question in [
        "Which is not cheaper, the deposit or the annual cold store fee?",
        "Which is better, the deposit or the annual cold store fee?",
        "Which is cheaper, the deposit or the parking fee?",
        "Which is longer, the lease or the cold store contract?",
        "Which is cheaper?",
    ] {
        declines(question, &[LEASE, COLD]);
    }
    // names that differ by a letter or a year are not merged
    let plans = "Plan A costs 5 GBP per month. Plan B costs 8 GBP per month.";
    concludes(
        "Which is cheaper, Plan A or Plan B?",
        &[plans],
        "Plan A is cheaper: 5 GBP, against 8 GBP for Plan B.",
    );
    let years = "The 2023 membership fee is 50 pounds. The 2024 membership fee is 60 pounds.";
    concludes(
        "Which is higher, the 2023 membership fee or the 2024 membership fee?",
        &[years],
        "The 2024 membership fee is higher: 60 pounds, against 50 pounds for the 2023 membership fee.",
    );
}
