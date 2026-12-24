//! The typed contracts between the Python specialists and the Rust core. Numbers are decimal strings, never floats.
//! Requests reject unknown fields, so a producer cannot believe a constraint was applied when this build ignores it.

use serde::{Deserialize, Serialize};

pub const CONTRACT_VERSION: u32 = 1;

/// One document version as evidence: what may be read and where it came from.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct DocumentRef {
    pub document_id: String,
    pub version_id: String,
    pub content_hash: String,
}

/// Where one value was read.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct EvidenceRef {
    pub id: String,
    pub version_id: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub table_id: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub row_id: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub column_id: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub page: Option<i64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub section: Option<String>,
    /// The source text exactly as the file prints it.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub text: Option<String>,
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Unit {
    #[serde(default)]
    pub currency: Option<String>,
    #[serde(default)]
    pub scale: Option<String>,
    #[serde(default)]
    pub measure: Option<String>,
    #[serde(default)]
    pub percent: bool,
}

impl Unit {
    /// The power of ten a scale word stands for; `None` for a word this build does not know.
    pub fn scale_power(&self) -> Option<u32> {
        match self.scale.as_deref() {
            None => Some(0),
            Some("thousands") => Some(3),
            Some("lakhs") => Some(5),
            Some("millions") => Some(6),
            Some("crores") => Some(7),
            Some("billions") => Some(9),
            Some("trillions") => Some(12),
            Some(_) => None,
        }
    }

    /// The same text the Python `Unit` prints.
    pub fn label(&self) -> String {
        let parts: Vec<&str> = [
            self.currency.as_deref(),
            self.scale.as_deref(),
            self.measure.as_deref(),
            self.percent.then_some("%"),
        ]
        .into_iter()
        .flatten()
        .filter(|p| !p.is_empty())
        .collect();
        if parts.is_empty() {
            "no stated unit".to_string()
        } else {
            parts.join(" ")
        }
    }
}

/// A verified statement: whose figure, of what, when, in which unit, and the evidence for it.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct SemanticFact {
    pub entity: String,
    pub measure: String,
    #[serde(default)]
    pub period: Option<String>,
    pub unit: Unit,
    /// As printed, e.g. `1,200`.
    pub raw_value: String,
    /// Canonical decimal in `unit`, e.g. `1200`.
    pub value: String,
    pub version_id: String,
    pub evidence: Vec<EvidenceRef>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Operation {
    Lookup,
    Sum,
    Average,
    Min,
    Max,
    Argmin,
    Argmax,
    Count,
    Group,
    Difference,
    Compare,
    Multiply,
    Divide,
    PercentOfTotal,
    PercentChange,
    Convert,
    Round,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Aggregate {
    Sum,
    Average,
    Min,
    Max,
    Count,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Pick {
    All,
    Min,
    Max,
}

/// One value bound to the cell it came from. Order is significant: `difference` is first minus second, `percent_change` is
/// from the first to the second, `divide` and `percent_of_total` are first over second.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BoundOperand {
    /// Unique per source cell.
    pub id: String,
    /// Canonical decimal; absent only for a counted row.
    #[serde(default)]
    pub value: Option<String>,
    #[serde(default)]
    pub unit: Unit,
    #[serde(default)]
    pub version_id: String,
    /// The multiplier that brings the value to the common unit of the operands (scale or physical conversion).
    #[serde(default)]
    pub factor: Option<String>,
    #[serde(default)]
    pub entity: Option<String>,
    #[serde(default)]
    pub measure: Option<String>,
    #[serde(default)]
    pub period: Option<String>,
    /// The group this value belongs to (grouped aggregation).
    #[serde(default)]
    pub group: Option<String>,
    /// Which of the members the question named this operand stands for (e.g. `january`).
    #[serde(default)]
    pub members: Vec<String>,
    /// The source row is a printed total or subtotal.
    #[serde(default)]
    pub total_line: bool,
    /// Where the value was read: the passages, with the document version they belong to.
    #[serde(default)]
    pub evidence: Vec<EvidenceRef>,
}

/// What must hold before a number is computed.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Constraints {
    /// The versions the caller may read. An operand from any other version is refused.
    pub authorized_versions: Vec<String>,
    /// How many operands the selection holds (rows x columns), counted independently of the operand list.
    #[serde(default)]
    pub expected_operands: Option<usize>,
    /// Every member the question named; each needs at least one operand.
    #[serde(default)]
    pub required_members: Vec<String>,
    #[serde(default)]
    pub required_periods: Vec<String>,
    /// The entities the question names. Every operand is one of them and each is covered.
    #[serde(default)]
    pub required_entities: Vec<String>,
    /// The measures the plan reads. Every operand is one of them and each is covered.
    #[serde(default)]
    pub required_measures: Vec<String>,
    #[serde(default)]
    pub same_version: bool,
    #[serde(default)]
    pub same_entity: bool,
    #[serde(default)]
    pub same_measure: bool,
    /// Units are already aligned by `factor`; the common-unit check is replaced by the scale check.
    #[serde(default)]
    pub aligned_by_factor: bool,
    /// A factor that converts between physical units (grams to kilograms), not only between scales.
    #[serde(default)]
    pub physical_conversion: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ExecutionRequest {
    pub v: u32,
    pub operation: Operation,
    pub operands: Vec<BoundOperand>,
    pub constraints: Constraints,
    #[serde(default)]
    pub aggregate: Option<Aggregate>,
    #[serde(default)]
    pub pick: Option<Pick>,
    /// Decimal places for `round`.
    #[serde(default)]
    pub places: Option<u32>,
    /// Significant digits of the arithmetic context (the Python engine uses 60, the combiner 28).
    #[serde(default)]
    pub precision: Option<u32>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum RefusalCode {
    InvalidPlan,
    Unauthorized,
    IncompatibleUnits,
    MissingValues,
    IncompleteCoverage,
    DuplicateOperand,
    SummaryRows,
    VersionMismatch,
    EntityMismatch,
    MeasureMismatch,
    PeriodMismatch,
    AmbiguousRow,
    Unsupported,
    Overflow,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Refusal {
    pub code: RefusalCode,
    pub message: String,
    /// The operands the refusal is about, when it is about particular ones (the rows that tie).
    #[serde(default)]
    pub operands: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct GroupResult {
    pub group: String,
    pub value: String,
    pub rounded: Option<String>,
    pub members: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct VerifiedResult {
    pub operation: Operation,
    /// Exact value (60- or 28-digit context for a non-terminating quotient).
    pub value: Option<String>,
    /// The value as displayed, when rounding was applied.
    pub rounded: Option<String>,
    pub relation: Option<String>,
    pub unit: Unit,
    pub unit_label: String,
    /// Operands holding a minimum, maximum or arg-extreme.
    pub winners: Vec<String>,
    pub groups: Vec<GroupResult>,
    /// Every operand that went in, in operation order.
    pub lineage: Vec<String>,
    /// The evidence behind the operands, each passage once (by document version and id), in operand order.
    pub evidence: Vec<EvidenceRef>,
    pub formula: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "status", rename_all = "snake_case")]
pub enum ExecutionResponse {
    Ok(Box<VerifiedResult>),
    Refused(Refusal),
}
