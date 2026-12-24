//! Deterministic derivation of a figure an answer states but no passage prints (port of `query/derivation.py`). The caller reads
//! the text (numbers, their units, the operations the question cues, the calculations the answer writes out); this module
//! decides whether a figure recomputes from established operands. A figure that does not is never accepted.

use crate::decimal::{Decimal, DecimalError};
use serde::{Deserialize, Serialize};
use std::collections::BTreeSet;

/// The arithmetic context of the Python module being replaced (the `decimal` default).
const PRECISION: u32 = 28;
const MAX_OPERANDS: usize = 10;
const MAX_STRAY: usize = 200;
const SCALE_SHIFTS: [i64; 5] = [0, 3, -3, 6, -6];

/// One number as the answer or question writes it, with the unit words next to it.
#[derive(Debug, Clone, Default, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Occurrence {
    pub value: String,
    #[serde(default)]
    pub decimals: u32,
    #[serde(default)]
    pub currency: Option<String>,
    #[serde(default)]
    pub scale: Option<i64>,
    #[serde(default)]
    pub quantity: Option<String>,
    #[serde(default)]
    pub percent: bool,
    #[serde(default)]
    pub truncated: bool,
}

/// A calculation written out in the answer, "a ÷ b = t".
#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Equation {
    pub a: String,
    pub b: String,
    pub t: String,
    /// `div`, `mul`, `add` or `sub`.
    pub class: String,
}

/// A cited passage an operand can be read from, with the figures it prints.
#[derive(Debug, Clone, Default, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Source {
    pub id: String,
    pub version_id: String,
    pub figures: Vec<String>,
}

#[derive(Debug, Clone, Default, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct DeriveRequest {
    /// The cited passages. When given, "passage" operands are those a passage prints, and each names its evidence.
    #[serde(default)]
    pub sources: Vec<Source>,
    /// The document versions this question may read; absent means unrestricted. A source outside them verifies nothing.
    #[serde(default)]
    pub authorized_versions: Option<Vec<String>>,
    /// Figures stated by the answer and printed nowhere.
    pub stray: Vec<String>,
    /// Figures the answer states that a cited passage or the question prints.
    pub supported: Vec<String>,
    #[serde(default)]
    pub asked: Vec<String>,
    #[serde(default)]
    pub passage_figures: Vec<String>,
    /// Figures already proved another way (day counts), usable as operands.
    #[serde(default)]
    pub established: Vec<String>,
    /// Occurrences in the answer, then those in the question.
    #[serde(default)]
    pub answer: Vec<Occurrence>,
    #[serde(default)]
    pub question: Vec<Occurrence>,
    /// The operations the question's wording allows; absent when it cues none.
    #[serde(default)]
    pub allowed: Option<Vec<String>>,
    #[serde(default)]
    pub equations: Vec<Equation>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Operand {
    pub value: String,
    pub from: String,
    /// The passages the operand rests on: those printing it, or for a derived operand those of its own operands.
    #[serde(default)]
    pub evidence: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Derivation {
    pub value: String,
    pub operation: String,
    pub operands: Vec<Operand>,
    pub displayed_decimals: u32,
    pub rounding: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Rejection {
    pub value: String,
    pub reason: String,
}

/// Why a derivation request is refused as a whole.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum DeriveError {
    Value(DecimalError),
    /// A source belongs to a version the question may not read (stale or ungranted).
    Unauthorized,
}

impl From<DecimalError> for DeriveError {
    fn from(error: DecimalError) -> Self {
        Self::Value(error)
    }
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct DeriveResult {
    pub verified: Vec<Derivation>,
    pub rejected: Vec<Rejection>,
}

struct Number {
    text: String,
    value: Decimal,
}

struct Found<'a> {
    value: Decimal,
    of: &'a Occurrence,
}

fn found(list: &[Occurrence]) -> Result<Vec<Found<'_>>, DecimalError> {
    list.iter()
        .map(|of| {
            Ok(Found {
                value: Decimal::parse(&of.value)?,
                of,
            })
        })
        .collect()
}

/// Numbers once each by value, smallest magnitude first, as the Python sets are walked.
fn numbers(texts: impl IntoIterator<Item = String>) -> Result<Vec<Number>, DecimalError> {
    let mut out: Vec<Number> = vec![];
    for text in texts {
        let value = Decimal::parse(&text)?;
        if !out.iter().any(|n| n.value == value) {
            out.push(Number { text, value });
        }
    }
    out.sort_by(|a, b| {
        a.value
            .abs()
            .compare(&b.value.abs())
            .then_with(|| a.value.compare(&b.value))
    });
    Ok(out)
}

fn contains(set: &[Number], value: &Decimal) -> bool {
    set.iter().any(|n| n.value == *value)
}

/// The exact `result` shown as `stated`: rounded half-up or half-even, or truncated only when the answer marks it so.
fn rounds_to(result: &Decimal, stated: &Decimal, decimals: u32, truncated: bool) -> bool {
    let fits = |d: &Decimal| d.significant_digits() <= PRECISION as usize;
    let shown = stated.quantize(decimals, false);
    let (up, even) = (
        result.quantize(decimals, true),
        result.quantize(decimals, false),
    );
    if !fits(&shown) || !fits(&up) || !fits(&even) {
        return false;
    }
    (truncated && result.truncate(decimals) == shown) || up == shown || even == shown
}

/// The result of one operation over operands in order; `None` when it is undefined.
fn apply(operation: &str, values: &[&Decimal]) -> Option<Decimal> {
    let p = PRECISION;
    let hundred = Decimal::from_u64(100);
    let sum = || {
        values
            .iter()
            .try_fold(Decimal::zero(), |t, v| t.add(v, p))
            .ok()
    };
    match operation {
        "sum" => sum(),
        "mean" => sum()?.div(&Decimal::from_u64(values.len() as u64), p).ok(),
        "product" => values
            .iter()
            .try_fold(Decimal::from_u64(1), |t, v| t.mul(v, p))
            .ok(),
        _ => {
            let (a, b) = (values[0], values[1]);
            match operation {
                "diff" => a.sub(b, p).ok(),
                "ratio" => a.div(b, p).ok(),
                "percent" => a.div(b, p).ok()?.mul(&hundred, p).ok(),
                "pct_change" => a.sub(b, p).ok()?.div(b, p).ok()?.mul(&hundred, p).ok(),
                "percent_of" => a.mul(b, p).ok()?.div(&hundred, p).ok(),
                _ => None,
            }
        }
    }
}

struct Candidate {
    operation: &'static str,
    operands: Vec<usize>,
}

fn order(operation: &str) -> usize {
    [
        "diff",
        "sum",
        "product",
        "percent_of",
        "percent",
        "pct_change",
        "mean",
        "ratio",
    ]
    .iter()
    .position(|o| *o == operation)
    .unwrap_or(9)
}

fn combinations(n: usize, size: usize) -> Vec<Vec<usize>> {
    let mut out = vec![];
    let mut pick: Vec<usize> = (0..size).collect();
    if size > n {
        return out;
    }
    loop {
        out.push(pick.clone());
        let Some(i) = (0..size).rev().find(|&i| pick[i] != i + n - size) else {
            return out;
        };
        pick[i] += 1;
        for j in i + 1..size {
            pick[j] = pick[j - 1] + 1;
        }
    }
}

/// Every operation over the pool whose exact result rounds to the target, in pool order.
fn candidates(
    target: &Decimal,
    pool: &[&Decimal],
    decimals: u32,
    truncated: bool,
) -> Vec<Candidate> {
    let fits = |r: Option<Decimal>| {
        r.is_some_and(|r| {
            SCALE_SHIFTS
                .iter()
                .any(|&k| rounds_to(&r.scaleb(k), target, decimals, truncated))
        })
    };
    let mut out = vec![];
    // Operands are distinct values, so a set of pool positions stands for the set of values.
    let mut seen: BTreeSet<(&str, Vec<usize>)> = BTreeSet::new();
    let mut emit = |operation: &'static str, operands: &[usize]| {
        let mut key = operands.to_vec();
        key.sort_unstable();
        if seen.insert((operation, key)) {
            out.push(Candidate {
                operation,
                operands: operands.to_vec(),
            });
        }
    };
    for i in 0..pool.len() {
        for j in (0..pool.len()).filter(|&j| j != i) {
            let (x, y) = (pool[i], pool[j]);
            let pair = [x, y];
            if fits(apply("diff", &pair)) {
                emit("diff", &[i, j]);
            }
            if x.abs() != y.abs() && fits(apply("ratio", &pair)) {
                emit("ratio", &[i, j]);
            }
            for operation in ["percent", "pct_change"] {
                if fits(apply(operation, &pair)) {
                    emit(operation, &[i, j]);
                }
            }
            if !y.is_zero() && fits(apply("percent_of", &pair)) {
                emit("percent_of", &[i, j]);
            }
        }
    }
    for size in 2..=4 {
        for combo in combinations(pool.len(), size) {
            let values: Vec<&Decimal> = combo.iter().map(|&i| pool[i]).collect();
            if fits(apply("sum", &values)) {
                emit("sum", &combo);
            }
            if fits(apply("mean", &values)) {
                emit("mean", &combo);
            }
            if size <= 3 && fits(apply("product", &values)) {
                emit("product", &combo);
            }
        }
    }
    out.sort_by_key(|c| (order(c.operation), c.operands.len()));
    out
}

type Set<'a> = BTreeSet<&'a str>;

fn units_of<'a>(
    occurrences: &[Found<'a>],
    value: &Decimal,
) -> (Set<'a>, BTreeSet<i64>, Set<'a>, bool) {
    let mine = || occurrences.iter().filter(|o| o.value == *value);
    (
        mine().filter_map(|o| o.of.currency.as_deref()).collect(),
        mine().filter_map(|o| o.of.scale).collect(),
        mine().filter_map(|o| o.of.quantity.as_deref()).collect(),
        mine().any(|o| o.of.percent),
    )
}

/// Unit agreement of a derivation: the permitted scale shifts, or `None` when the units disagree.
fn unit_shifts(
    operation: &str,
    operands: &[&Decimal],
    target: &Decimal,
    occurrences: &[Found],
) -> Option<Vec<i64>> {
    let (mut currencies, mut scales, mut quantities) = (Set::new(), BTreeSet::new(), Set::new());
    for value in operands {
        let (c, s, q, _) = units_of(occurrences, value);
        currencies.extend(c);
        scales.extend(s);
        quantities.extend(q);
    }
    let (currency, scale, quantity, percent) = units_of(occurrences, target);
    let additive = matches!(operation, "sum" | "diff" | "mean");
    if percent && (additive || operation == "product") {
        return None;
    }
    if additive || matches!(operation, "pct_change" | "percent" | "ratio") {
        if currencies.len() > 1 || quantities.len() > 1 {
            return None;
        }
        if additive
            && (scales.len() > 1
                || (!currencies.is_empty() && !currency.is_empty() && currencies != currency)
                || (!quantities.is_empty() && !quantity.is_empty() && quantities != quantity))
        {
            return None;
        }
    }
    if additive && !scales.is_empty() && !scale.is_empty() && scales != scale {
        let shifts: BTreeSet<i64> = scales
            .iter()
            .flat_map(|a| scale.iter().map(move |b| a - b))
            .collect();
        return Some(shifts.into_iter().collect());
    }
    if additive && !scales.is_empty() && scale.is_empty() && !operands.contains(&target) {
        return Some(std::iter::once(0).chain(scales).collect());
    }
    Some(vec![0])
}

/// A calculation the answer writes over exactly these operands and this result must write the same kind of operator.
fn operator_agrees(
    equations: &[(Decimal, Decimal, Decimal, &str)],
    operation: &str,
    operands: &[&Decimal],
    target: &Decimal,
) -> bool {
    let [x, y] = operands else { return true };
    equations
        .iter()
        .filter(|(a, b, t, _)| t == target && ((a == *x && b == *y) || (a == *y && b == *x)))
        .all(|(_, _, _, class)| match *class {
            "div" => matches!(operation, "ratio" | "percent"),
            "mul" => matches!(operation, "product" | "percent_of"),
            "add" => operation == "sum",
            "sub" => matches!(operation, "diff" | "pct_change"),
            _ => true,
        })
}

pub fn derive(request: &DeriveRequest) -> Result<DeriveResult, DeriveError> {
    if request.stray.len() > MAX_STRAY {
        return Err(DecimalError::Overflow.into());
    }
    if let Some(authorized) = &request.authorized_versions {
        if request
            .sources
            .iter()
            .any(|s| !authorized.contains(&s.version_id))
        {
            return Err(DeriveError::Unauthorized);
        }
    }
    let sources = request
        .sources
        .iter()
        .map(|s| Ok((s.id.as_str(), numbers(s.figures.iter().cloned())?)))
        .collect::<Result<Vec<_>, DecimalError>>()?;
    let parse_all = |texts: &[String]| numbers(texts.iter().cloned());
    let supported = parse_all(&request.supported)?;
    let asked = parse_all(&request.asked)?;
    let passage = parse_all(&request.passage_figures)?;
    let printed_in = |value: &Decimal| -> Vec<String> {
        sources
            .iter()
            .filter(|(_, figures)| contains(figures, value))
            .map(|(id, _)| id.to_string())
            .collect()
    };
    let mut derived = parse_all(&request.established)?;
    let answer = found(&request.answer)?;
    let mut everywhere = found(&request.answer)?;
    everywhere.extend(found(&request.question)?);
    let equations = request
        .equations
        .iter()
        .map(|e| {
            Ok((
                Decimal::parse(&e.a)?,
                Decimal::parse(&e.b)?,
                Decimal::parse(&e.t)?,
                e.class.as_str(),
            ))
        })
        .collect::<Result<Vec<_>, DecimalError>>()?;

    let mut out = DeriveResult::default();
    let mut pending = parse_all(&request.stray)?;
    pending.retain(|n| !contains(&derived, &n.value));
    let mut rejected: Vec<(Decimal, Rejection)> = vec![];
    let mut progress = true;
    while progress && !pending.is_empty() {
        progress = false;
        let mut i = 0;
        while i < pending.len() {
            let target = &pending[i].value;
            let decimals = answer
                .iter()
                .filter(|o| o.value == *target)
                .map(|o| o.of.decimals)
                .max()
                .unwrap_or(0)
                .min(PRECISION);
            let truncated = answer
                .iter()
                .any(|o| o.value == *target && o.of.truncated && o.of.decimals == decimals);
            let pool = numbers(
                supported
                    .iter()
                    .chain(&derived)
                    .filter(|n| n.value != *target)
                    .map(|n| n.text.clone()),
            )?;
            let pool = &pool[..pool.len().min(MAX_OPERANDS)];
            let provenance: Vec<&str> = pool
                .iter()
                .map(|n| {
                    if contains(&derived, &n.value) {
                        "derived"
                    } else if contains(&asked, &n.value) {
                        "question"
                    } else if contains(&passage, &n.value) || !printed_in(&n.value).is_empty() {
                        "passage"
                    } else {
                        "answer"
                    }
                })
                .collect();
            let values: Vec<&Decimal> = pool.iter().map(|n| &n.value).collect();
            let mut hit = None;
            let possible = if pool.len() < 2 {
                vec![]
            } else {
                candidates(target, &values, decimals, truncated)
            };
            for candidate in possible {
                let operation = candidate.operation;
                // at least one operand must be established and not itself derived
                if !candidate
                    .operands
                    .iter()
                    .any(|&k| matches!(provenance[k], "passage" | "question"))
                {
                    continue;
                }
                let mut reject = |reason: String| {
                    if !rejected.iter().any(|(v, _)| v == target) {
                        rejected.push((
                            target.clone(),
                            Rejection {
                                value: pending[i].text.clone(),
                                reason,
                            },
                        ));
                    }
                };
                if request
                    .allowed
                    .as_ref()
                    .is_some_and(|a| !a.iter().any(|o| o == operation))
                {
                    reject(format!(
                        "operation {operation} does not match what the question asks"
                    ));
                    continue;
                }
                let xs: Vec<&Decimal> = candidate.operands.iter().map(|&k| values[k]).collect();
                if !operator_agrees(&equations, operation, &xs, target) {
                    reject(format!(
                        "the written calculation contradicts operation {operation}"
                    ));
                    continue;
                }
                let Some(shifts) = unit_shifts(operation, &xs, target, &everywhere) else {
                    reject("operand and result units disagree".to_string());
                    continue;
                };
                let fitting = |cut: bool| {
                    apply(operation, &xs).is_some_and(|exact| {
                        shifts
                            .iter()
                            .any(|&k| rounds_to(&exact.scaleb(k), target, decimals, cut))
                    })
                };
                if !fitting(truncated) {
                    continue;
                }
                let rounding = if truncated && !fitting(false) {
                    "truncated"
                } else {
                    "rounded"
                };
                hit = Some(Derivation {
                    value: pending[i].text.clone(),
                    operation: operation.to_string(),
                    operands: candidate
                        .operands
                        .iter()
                        .map(|&k| Operand {
                            value: pool[k].text.clone(),
                            from: provenance[k].to_string(),
                            evidence: {
                                let mut ids = printed_in(values[k]);
                                let earlier = out.verified.iter().filter(|d| {
                                    provenance[k] == "derived"
                                        && Decimal::parse(&d.value).is_ok_and(|v| v == *values[k])
                                });
                                ids.extend(
                                    earlier
                                        .flat_map(|d| &d.operands)
                                        .flat_map(|o| o.evidence.clone()),
                                );
                                let mut seen = BTreeSet::new();
                                ids.retain(|id| seen.insert(id.clone()));
                                ids
                            },
                        })
                        .collect(),
                    displayed_decimals: decimals,
                    rounding: rounding.to_string(),
                });
                break;
            }
            match hit {
                Some(derivation) => {
                    out.verified.push(derivation);
                    derived.push(pending.remove(i));
                    progress = true;
                }
                None => i += 1,
            }
        }
    }
    out.rejected = rejected.into_iter().map(|(_, r)| r).collect();
    Ok(out)
}
