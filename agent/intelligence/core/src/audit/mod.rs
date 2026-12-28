//! The publication audit of a generated draft (port of `query/citation_audit.py` and the checks it calls): is every stated
//! figure bound to the entity, period, measure, unit, scale, row, column, direction and document version that was asked
//! about. Pure text checks; the caller screens instruction-like text first and decides what to do with each finding.

mod attribution;
mod binding;
pub mod dates;
mod direction;
mod referents;
mod selection;
pub mod text;
mod units;

use crate::decimal::Decimal;
use crate::query::VersionRecord;
pub use units::add_stated_units;

/// One passage as the checks read it. `trusted` has no instruction-like sentence, `flagged` holds only those, `directed`
/// holds the sentences that tell a reader what to report and `plain` is `trusted` without them.
#[derive(Debug, Clone, Default)]
pub struct Evidence {
    pub chunk_id: String,
    pub version_id: String,
    pub label: String,
    pub source_name: String,
    pub section: Option<String>,
    pub text: String,
    pub trusted: String,
    pub flagged: String,
    pub directed: String,
    pub plain: String,
}

impl Evidence {
    fn identity(&self) -> String {
        format!(
            "{} {}",
            self.source_name,
            self.section.as_deref().unwrap_or("")
        )
    }
}

/// A figure recomputed from printed operands.
#[derive(Debug, Clone)]
pub struct Proof {
    pub value: Decimal,
    pub operation: String,
    pub operands: Vec<Decimal>,
}

pub const UNCITED: &str = "uncited_answer";
pub const NUMERIC: &str = "numeric_unsupported";
pub const IRRELEVANT: &str = "citation_irrelevant";
pub const UNKNOWN: &str = "citation_unknown";
pub const INJECTION_SOLE: &str = "injection_sole_support";
pub const DIRECTED: &str = "figure_directed_only";
pub const UNBOUND: &str = "figure_unbound";
pub const CONFLICT: &str = "source_conflict";
pub const OFF_TOPIC: &str = "figure_off_topic";
pub const UNIT_MISMATCH: &str = "unit_mismatch";
pub const EXTREMUM: &str = "extremum_mismatch";
pub const AMBIGUOUS: &str = "ambiguous_referent";
pub const CELL_UNBOUND: &str = "cell_unbound";
pub const DIRECTION: &str = "direction_contradicted";
pub const ROLE: &str = "version_role_mismatch";
pub const SUM_INCOMPLETE: &str = "sum_incomplete";

/// Codes under which the claims stating the named figures are removed (`enforcement.SUPPORT_CODES`).
pub const SUPPORT: [&str; 7] = [
    NUMERIC,
    UNBOUND,
    CELL_UNBOUND,
    OFF_TOPIC,
    INJECTION_SOLE,
    DIRECTION,
    ROLE,
];

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Violation {
    pub code: &'static str,
    pub detail: String,
}

#[derive(Debug, Default)]
pub struct Audit {
    pub violations: Vec<Violation>,
    /// Figures whose claims must not survive.
    pub unsupported: Vec<Decimal>,
    /// The question's label names several things in a cited table: the question to ask back, instead of an answer.
    pub clarification: Option<String>,
}

impl Audit {
    pub fn has(&self, code: &str) -> bool {
        self.violations.iter().any(|v| v.code == code)
    }

    pub fn detail(&self, code: &str) -> Option<&str> {
        self.violations
            .iter()
            .find(|v| v.code == code)
            .map(|v| v.detail.as_str())
    }

    fn push(&mut self, code: &'static str, detail: impl Into<String>) {
        self.violations.push(Violation {
            code,
            detail: detail.into(),
        });
    }

    fn withdraw(&mut self, figures: &[Decimal]) {
        for figure in figures {
            text::push(&mut self.unsupported, figure.clone());
        }
    }
}

/// What the checks share about one draft.
struct Draft<'a> {
    question: &'a str,
    answer: &'a str,
    /// The claim lines: no list markers, structural ordinals or application notes.
    lines: Vec<String>,
    cited: &'a [&'a Evidence],
    /// Cited passages first, then every other passage the model was shown.
    seen: Vec<&'a Evidence>,
    asked: Vec<Decimal>,
    /// Figures the claim lines state, without citation tags and page locators.
    stated: Vec<Decimal>,
    proofs: &'a [Proof],
    /// Stored version order of the cited versions, as far as storage records it.
    versions: &'a [VersionRecord],
}

impl Draft<'_> {
    /// Stated figures that are neither the question's own nor a scale word's constant.
    fn claimed(&self) -> Vec<Decimal> {
        let constants = text::scale_constants(&self.lines);
        self.stated
            .iter()
            .filter(|d| !self.asked.contains(d) && !constants.contains(d))
            .cloned()
            .collect()
    }
}

/// The answer's claim lines, a date that a cited passage or the question prints reduced to its year.
fn lines_of(question: &str, answer: &str, cited: &[&Evidence]) -> Vec<String> {
    let mut printed: Vec<&str> = cited.iter().map(|p| p.trusted.as_str()).collect();
    printed.push(question);
    let headings: Vec<&str> = cited.iter().filter_map(|p| p.section.as_deref()).collect();
    text::claim_lines(answer)
        .iter()
        .map(|line| text::without_heading_names(line, &headings, question))
        .map(|line| dates::printed_dates_as_years(&line, &printed))
        .map(|line| text::in_evidence_spelling(&line, &printed))
        .collect()
}

/// The figures of `lines` that no cited passage, question or proof accounts for, before any derivation is tried.
pub fn stray_figures(question: &str, answer: &str, cited: &[&Evidence]) -> Vec<Decimal> {
    let lines = lines_of(question, answer, cited);
    let asked = text::asked(question);
    let constants = text::scale_constants(&lines);
    let boundary = dates::boundary_days(&lines, question, cited);
    let mut pool = asked;
    for passage in cited {
        pool.extend(text::figures(&passage.trusted));
    }
    text::stated(&lines)
        .into_iter()
        .filter(|d| !pool.contains(d) && !constants.contains(d) && !boundary.contains(d))
        .collect()
}

/// Audit one draft whose citations are already validated. `stray` is what `stray_figures` returned less what `proofs`
/// establish.
pub fn audit(
    question: &str,
    answer: &str,
    cited: &[&Evidence],
    offered: &[&Evidence],
    stray: &[Decimal],
    proofs: &[Proof],
    versions: &[VersionRecord],
) -> Audit {
    let lines = lines_of(question, answer, cited);
    let mut seen: Vec<&Evidence> = cited.to_vec();
    seen.extend(
        offered
            .iter()
            .filter(|o| !cited.iter().any(|c| c.chunk_id == o.chunk_id)),
    );
    let draft = Draft {
        question,
        answer,
        stated: text::stated(&lines),
        asked: text::asked(question),
        lines,
        cited,
        seen,
        proofs,
        versions,
    };
    let mut out = Audit {
        clarification: referents::check(&draft),
        ..Audit::default()
    };
    injected(&draft, &mut out);
    binding::directed(&draft, &mut out);
    binding::unbound(&draft, &mut out);
    binding::conflicts_and_off_topic(&draft, &mut out);
    selection::check(&draft, &mut out);
    units::check(&draft, &mut out);
    direction::check(&draft, &mut out);
    if !stray.is_empty() {
        out.push(
            NUMERIC,
            format!(
                "figure(s) not found in any operand, result or cited passage: {}",
                text::list(stray.iter().take(5))
            ),
        );
        out.withdraw(stray);
    }
    attribution::check(&draft, &mut out);
    attribution::total(&draft, &mut out);
    out
}

/// INT-07: a figure that only an instruction-like sentence states.
fn injected(draft: &Draft, out: &mut Audit) {
    let mut trusted = draft.asked.clone();
    let mut flagged = vec![];
    for passage in draft.cited {
        trusted.extend(text::figures(&passage.trusted));
        flagged.extend(text::figures(&passage.flagged));
    }
    let only: Vec<Decimal> = draft
        .stated
        .iter()
        .filter(|d| flagged.contains(d) && !trusted.contains(d))
        .cloned()
        .collect();
    if !only.is_empty() {
        out.push(INJECTION_SOLE, text::list(only.iter().take(3)));
        out.withdraw(&only);
    }
}
