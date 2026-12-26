//! Deterministic planning over stored tables: what a question asks for, which recorded figures could answer it, and the
//! binding of one typed plan to the operands `execute` verifies.
//!
//! The rule throughout: every word of the question must be accounted for (a column, a row, a period, the operation or
//! filler). A word that is not is a condition this build would drop, so the result is a clarification or unsupported,
//! never a figure. A model may only choose among plans enumerated here (`Selection`), never write one.
//!
//! When the tables cannot account for a question, [`text_need`] says what retrieved text would have to hold.
//! Three calls: [`decide`], [`accept`] (only after `Decision::Choose`), [`bind`]; then `execute::execute` and [`phrase`].

mod bind;
mod candidates;
mod elsewhere;
mod group;
mod intent;
mod one_row;
mod period;
mod phrase;
mod refine;
mod reshape;
mod select;
mod text;
mod threshold;
mod value;
mod view;

use serde::{Deserialize, Serialize};

use crate::contract::{Aggregate, Operation, Pick};

pub use bind::bind;
pub use candidates::{decide, headerless_scope, narrow, shortlist, Narrowed, LOAD_LIMIT};
pub use elsewhere::{faithful, text_need, TextNeed};
pub use intent::calculates;
pub use one_row::one_row;
pub use phrase::{phrase, Line, Phrased};
pub use select::{accept, Selection};
pub use text::{clean, singular, words};
pub use value::{
    abbreviation, amount, currency_word, heading, is_missing, measure_word, unit_of, Amount,
    HeadingUnit,
};
pub use view::is_unit_column;

/// One figure the plan reads: a row and a column (by position) of its table.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Cell {
    pub row_id: String,
    pub column: usize,
}

/// A validated selection over one stored table. It holds positions and ids only: no value and nothing executable.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Plan {
    pub table_id: String,
    pub version_id: String,
    pub operation: Operation,
    /// In operation order: `difference` is first minus second, `percent_change` is from the first to the second.
    pub cells: Vec<Cell>,
    /// The column that names a row in words, when the table has one.
    pub label_column: Option<usize>,
    /// The row conditions, in words, as the answer states them ("Month is March").
    pub conditions: Vec<String>,
    /// Printed total lines left out of an aggregate over every row.
    pub excluded_totals: Vec<String>,
    /// The periods the question names one by one, when every operand has a period of the same kind.
    pub periods: Vec<String>,
    /// For `group`: the column whose values make the groups, what is computed per group and whether one is picked.
    #[serde(default)]
    pub grouping: Option<(usize, Aggregate, Pick)>,
    /// The rows that met a condition are listed, not only counted.
    #[serde(default)]
    pub listed: bool,
    /// The passages that print the headings of the columns read, for the answer to cite.
    #[serde(default)]
    pub heading_chunk_ids: Vec<(usize, String)>,
    /// The groups are ordered and only these positions are listed.
    #[serde(default)]
    pub rank: Option<Rank>,
    /// For a share of a total: the rows of the part. `cells` hold the whole.
    #[serde(default)]
    pub part: Vec<String>,
}

/// Positions `from` to `to` (both counted from 1) of the groups ordered by their figure.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub struct Rank {
    pub from: usize,
    pub to: usize,
    pub descending: bool,
}

// one decision is made per question and moved once: its size does not matter
#[allow(clippy::large_enum_variant)]
#[derive(Debug, Clone, PartialEq)]
pub enum Decision {
    /// Unambiguous: bind and execute it.
    Plan(Plan),
    /// The wording does not name the figure; a model may pick one of these or none.
    Choose(Box<Selection>),
    /// More than one reading, or a condition that matches nothing: ask, do not pick.
    Clarify(String),
    /// A calculation this build cannot do. It is not to be answered from prose instead.
    Unsupported(String),
    /// Not a question about figures in these tables; the ordinary retrieval path may answer.
    NotApplicable,
}
