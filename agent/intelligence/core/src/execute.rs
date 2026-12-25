//! Deterministic execution of one typed operation over bound operands. Every semantic check runs before any arithmetic, and
//! anything that cannot be established is a refusal. No generated code, no query language.

use crate::contract::*;
use crate::decimal::{Decimal, DecimalError};
use std::cmp::Ordering;
use std::collections::{BTreeMap, BTreeSet};

const DEFAULT_PRECISION: u32 = 60;
const MAX_PRECISION: u32 = 60;
const MAX_PLACES: u32 = 60;
pub const MAX_OPERANDS: usize = 200_000;

fn refuse<T>(code: RefusalCode, message: impl Into<String>) -> Result<T, Refusal> {
    Err(Refusal {
        code,
        message: message.into(),
        operands: vec![],
    })
}

impl From<DecimalError> for Refusal {
    fn from(error: DecimalError) -> Self {
        let (code, message) = match error {
            DecimalError::Invalid => (RefusalCode::InvalidPlan, "a value is not a decimal number"),
            DecimalError::Overflow => (RefusalCode::Overflow, "a value is out of range"),
            DecimalError::DivisionByZero => {
                (RefusalCode::Unsupported, "division by zero is undefined")
            }
        };
        Refusal {
            code,
            message: message.into(),
            operands: vec![],
        }
    }
}

pub fn respond(request: &ExecutionRequest) -> ExecutionResponse {
    match execute(request) {
        Ok(result) => ExecutionResponse::Ok(Box::new(result)),
        Err(refusal) => ExecutionResponse::Refused(refusal),
    }
}

fn arity(operation: Operation) -> Option<usize> {
    use Operation::*;
    match operation {
        Difference | Compare | Divide | PercentOfTotal | PercentChange => Some(2),
        Convert | Round => Some(1),
        _ => None,
    }
}

/// A share of a total: the operands marked `part` over all of them.
fn summed_share(request: &ExecutionRequest) -> bool {
    request.operation == Operation::PercentOfTotal && request.aggregate == Some(Aggregate::Sum)
}

/// Operations whose operands all feed one figure, so a printed total among them would be counted twice.
fn combines_rows(request: &ExecutionRequest) -> bool {
    use Operation::*;
    summed_share(request)
        || matches!(
            request.operation,
            Sum | Average | Min | Max | Argmin | Argmax | Group | Count
        )
}

fn check(request: &ExecutionRequest) -> Result<(), Refusal> {
    let (operands, constraints) = (&request.operands, &request.constraints);
    if request.v != CONTRACT_VERSION {
        return refuse(RefusalCode::InvalidPlan, "unknown contract version");
    }
    if operands.len() > MAX_OPERANDS {
        return refuse(RefusalCode::Overflow, "too many operands");
    }
    if operands.is_empty() && request.operation != Operation::Count {
        return refuse(
            RefusalCode::MissingValues,
            "there is nothing to compute over",
        );
    }
    if !summed_share(request) && arity(request.operation).is_some_and(|n| n != operands.len()) {
        return refuse(
            RefusalCode::InvalidPlan,
            "the operation takes a different number of operands",
        );
    }
    let authorized: BTreeSet<&str> = constraints
        .authorized_versions
        .iter()
        .map(String::as_str)
        .collect();
    if let Some(o) = operands
        .iter()
        .find(|o| !authorized.contains(o.version_id.as_str()))
    {
        return refuse(
            RefusalCode::Unauthorized,
            format!(
                "operand {} is not from an authorized document version",
                o.id
            ),
        );
    }
    let mut seen = BTreeSet::new();
    if let Some(o) = operands.iter().find(|o| !seen.insert(o.id.as_str())) {
        return refuse(
            RefusalCode::DuplicateOperand,
            format!("operand {} is used twice", o.id),
        );
    }
    if constraints
        .expected_operands
        .is_some_and(|n| n != operands.len())
    {
        return refuse(
            RefusalCode::IncompleteCoverage,
            "not every selected value is among the operands",
        );
    }
    for member in &constraints.required_members {
        if !operands.iter().any(|o| o.members.contains(member)) {
            return refuse(
                RefusalCode::IncompleteCoverage,
                format!("nothing stands for {member:?}, which was asked about"),
            );
        }
    }
    for period in &constraints.required_periods {
        if !operands.iter().any(|o| o.period.as_deref() == Some(period)) {
            return refuse(
                RefusalCode::PeriodMismatch,
                format!("no value covers the period {period:?}"),
            );
        }
    }
    if !constraints.required_periods.is_empty()
        && operands.iter().any(|o| {
            !o.period
                .as_ref()
                .is_some_and(|p| constraints.required_periods.contains(p))
        })
    {
        return refuse(
            RefusalCode::PeriodMismatch,
            "a value belongs to a period that was not asked about",
        );
    }
    type Field = fn(&BoundOperand) -> Option<&str>;
    let named: [(&[String], Field, RefusalCode, &str); 2] = [
        (
            &constraints.required_entities,
            |o| o.entity.as_deref(),
            RefusalCode::EntityMismatch,
            "entity",
        ),
        (
            &constraints.required_measures,
            |o| o.measure.as_deref(),
            RefusalCode::MeasureMismatch,
            "measure",
        ),
    ];
    for (required, value, code, what) in named {
        if required.is_empty() {
            continue;
        }
        if let Some(o) = operands
            .iter()
            .find(|o| !value(o).is_some_and(|v| required.iter().any(|r| r == v)))
        {
            return refuse(
                code,
                format!(
                    "operand {} is not for the {what} that was asked about",
                    o.id
                ),
            );
        }
        if let Some(missing) = required
            .iter()
            .find(|r| !operands.iter().any(|o| value(o) == Some(r.as_str())))
        {
            return refuse(code, format!("no value covers the {what} {missing:?}"));
        }
    }
    if operands
        .iter()
        .any(|o| o.evidence.iter().any(|e| e.version_id != o.version_id))
    {
        return refuse(
            RefusalCode::VersionMismatch,
            "a value is cited to another document version than the one it was read from",
        );
    }
    let one = |value: fn(&BoundOperand) -> Option<&str>| {
        operands.iter().map(value).collect::<BTreeSet<_>>().len() <= 1
    };
    if constraints.same_version && !one(|o| Some(&o.version_id)) {
        return refuse(
            RefusalCode::VersionMismatch,
            "the values come from different document versions",
        );
    }
    if constraints.same_entity && !one(|o| o.entity.as_deref()) {
        return refuse(
            RefusalCode::EntityMismatch,
            "the values describe different entities",
        );
    }
    if constraints.same_measure && !one(|o| o.measure.as_deref()) {
        return refuse(
            RefusalCode::MeasureMismatch,
            "the values are different measures",
        );
    }
    if combines_rows(request) && operands.iter().any(|o| o.total_line) {
        return refuse(
            RefusalCode::SummaryRows,
            "a total line would be counted with the lines it totals",
        );
    }
    Ok(())
}

/// A scale factor is either 1 (the scales agree) or exactly the ratio of the two scale words; anything else would lose a
/// scale or apply it twice.
fn check_alignment(request: &ExecutionRequest, factors: &[Decimal]) -> Result<(), Refusal> {
    let one = Decimal::from_u64(1);
    let units: Vec<&Unit> = request.operands.iter().map(|o| &o.unit).collect();
    if units.windows(2).any(|w| w[0].percent != w[1].percent) {
        return refuse(
            RefusalCode::IncompatibleUnits,
            "one figure is a percentage and the other is not",
        );
    }
    if request.constraints.physical_conversion {
        return Ok(());
    }
    if units.windows(2).any(|w| w[0].currency != w[1].currency) {
        return refuse(
            RefusalCode::IncompatibleUnits,
            "the figures are not in the same currency",
        );
    }
    if units
        .windows(2)
        .any(|w| w[0].scale.is_some() != w[1].scale.is_some())
    {
        return refuse(
            RefusalCode::IncompatibleUnits,
            "one figure states a scale and the other does not",
        );
    }
    let differ = units.windows(2).any(|w| w[0].scale != w[1].scale);
    for (operand, factor) in request.operands.iter().zip(factors) {
        let expected = match operand.unit.scale_power() {
            Some(power) if differ => Decimal::power_of_ten(power),
            Some(_) => one.clone(),
            // "M" as printed means thousand or million: figures that all carry it need no conversion.
            None if !differ && matches!(operand.unit.scale.as_deref(), Some("M" | "m")) => {
                one.clone()
            }
            None => {
                return refuse(
                    RefusalCode::IncompatibleUnits,
                    "an unknown scale cannot be converted",
                )
            }
        };
        if *factor != expected {
            return refuse(
                RefusalCode::IncompatibleUnits,
                "the scale factor does not match the stated scales",
            );
        }
    }
    Ok(())
}

fn common_unit(request: &ExecutionRequest) -> Result<Unit, Refusal> {
    let Some(first) = request.operands.first() else {
        return Ok(Unit::default());
    };
    if let Some(other) = request.operands.iter().find(|o| o.unit != first.unit) {
        return refuse(
            RefusalCode::IncompatibleUnits,
            format!(
                "the values are not stated in the same unit: {}; {}",
                first.unit.label(),
                other.unit.label()
            ),
        );
    }
    Ok(first.unit.clone())
}

/// A passage is one piece of evidence however many values were read from it.
fn unique_evidence(operands: &[BoundOperand]) -> Vec<EvidenceRef> {
    let mut seen = BTreeSet::new();
    operands
        .iter()
        .flat_map(|o| &o.evidence)
        .filter(|e| seen.insert((e.version_id.as_str(), e.id.as_str())))
        .cloned()
        .collect()
}

fn sum(values: &[&Decimal], precision: u32) -> Result<Decimal, Refusal> {
    values
        .iter()
        .try_fold(Decimal::zero(), |total, v| total.add(v, precision))
        .map_err(Refusal::from)
}

/// The aggregate and, when an average does not end within the source's places, the figure as shown.
fn reduce(
    aggregate: Aggregate,
    values: &[&Decimal],
    precision: u32,
) -> Result<(Decimal, Option<String>), Refusal> {
    let count = Decimal::from_u64(values.len() as u64);
    if aggregate == Aggregate::Count {
        return Ok((count, None));
    }
    if values.is_empty() {
        return refuse(
            RefusalCode::MissingValues,
            "there is nothing to compute over",
        );
    }
    Ok(match aggregate {
        Aggregate::Sum => (sum(values, precision)?, None),
        Aggregate::Average => {
            let result = sum(values, precision)?.div(&count, precision)?;
            let places = values.iter().map(|v| v.places()).max().unwrap_or(0).max(2);
            let short = result.quantize(places, true);
            let rounded = (short != result).then(|| short.to_string());
            (result, rounded)
        }
        Aggregate::Min | Aggregate::Max => {
            let wanted = if aggregate == Aggregate::Min {
                Ordering::Less
            } else {
                Ordering::Greater
            };
            // the first extreme in order keeps its representation, as Python's min and max do
            let mut best = values[0];
            for v in &values[1..] {
                if v.compare(best) == wanted {
                    best = v;
                }
            }
            (best.clone(), None)
        }
        Aggregate::Count => unreachable!("handled above"),
    })
}

fn aggregate_of(operation: Operation) -> Option<Aggregate> {
    Some(match operation {
        Operation::Sum => Aggregate::Sum,
        Operation::Average => Aggregate::Average,
        Operation::Min | Operation::Argmin => Aggregate::Min,
        Operation::Max | Operation::Argmax => Aggregate::Max,
        _ => return None,
    })
}

pub fn execute(request: &ExecutionRequest) -> Result<VerifiedResult, Refusal> {
    use Operation::*;
    check(request)?;
    let operation = request.operation;
    let precision = request
        .precision
        .unwrap_or(DEFAULT_PRECISION)
        .clamp(1, MAX_PRECISION);
    let ids: Vec<String> = request.operands.iter().map(|o| o.id.clone()).collect();
    let mut out = VerifiedResult {
        operation,
        value: None,
        rounded: None,
        relation: None,
        unit: Unit::default(),
        unit_label: String::new(),
        winners: vec![],
        groups: vec![],
        lineage: ids.clone(),
        evidence: unique_evidence(&request.operands),
        formula: String::new(),
    };
    // A count is not in the unit of what was counted, and needs no values.
    let counting =
        operation == Count || (operation == Group && request.aggregate == Some(Aggregate::Count));
    let values: Vec<Decimal> = if counting {
        vec![Decimal::from_u64(1); request.operands.len()]
    } else {
        request
            .operands
            .iter()
            .map(|o| match &o.value {
                Some(v) => Decimal::parse(v).map_err(Refusal::from),
                None => refuse(
                    RefusalCode::MissingValues,
                    format!("operand {} has no value; that is not zero", o.id),
                ),
            })
            .collect::<Result<_, _>>()?
    };
    let factors: Vec<Decimal> = request
        .operands
        .iter()
        .map(|o| {
            o.factor
                .as_deref()
                .map_or_else(|| Ok(Decimal::from_u64(1)), Decimal::parse)
        })
        .collect::<Result<_, _>>()?;
    let unit = if counting {
        Unit::default()
    } else if request.constraints.aligned_by_factor {
        check_alignment(request, &factors)?;
        let mut unit = request
            .operands
            .first()
            .map(|o| o.unit.clone())
            .unwrap_or_default();
        if factors.iter().any(|f| *f != Decimal::from_u64(1)) {
            // the figures are now in base units (or converted physical units): the source's scale word no longer applies
            unit.scale = None;
        }
        unit
    } else {
        if operation != Convert && factors.iter().any(|f| *f != Decimal::from_u64(1)) {
            return refuse(
                RefusalCode::InvalidPlan,
                "a conversion factor was given without alignment",
            );
        }
        common_unit(request)?
    };
    let values: Vec<Decimal> = if request.constraints.aligned_by_factor {
        values
            .iter()
            .zip(&factors)
            .map(|(v, f)| v.mul(f, precision))
            .collect::<Result<_, _>>()?
    } else {
        values
    };
    let refs: Vec<&Decimal> = values.iter().collect();
    if matches!(operation, Sum | Group)
        && unit.percent
        && request.aggregate.unwrap_or(Aggregate::Sum) == Aggregate::Sum
    {
        return refuse(
            RefusalCode::IncompatibleUnits,
            "percentages are not added together",
        );
    }
    let hundred = Decimal::from_u64(100);
    let mut result_unit = unit.clone();
    match operation {
        Lookup => {
            out.value = (values.len() == 1).then(|| values[0].to_string());
        }
        Count => out.value = Some(values.len().to_string()),
        Sum | Average | Min | Max | Argmin | Argmax => {
            let Some(aggregate) = aggregate_of(operation) else {
                return refuse(RefusalCode::Unsupported, "not an aggregate");
            };
            let (value, rounded) = reduce(aggregate, &refs, precision)?;
            if matches!(aggregate, Aggregate::Min | Aggregate::Max) {
                out.winners = ids
                    .iter()
                    .zip(&values)
                    .filter(|(_, v)| **v == value)
                    .map(|(id, _)| id.clone())
                    .collect();
            }
            if matches!(operation, Argmin | Argmax) {
                if values.len() < 2 {
                    return refuse(
                        RefusalCode::MissingValues,
                        "fewer than two rows compete for the extreme",
                    );
                }
                if out.winners.len() > 1 {
                    let message = "several rows tie for the extreme".to_string();
                    return Err(Refusal {
                        code: RefusalCode::AmbiguousRow,
                        message,
                        operands: out.winners,
                    });
                }
            }
            out.value = Some(value.to_string());
            out.rounded = rounded;
        }
        Group => {
            let (Some(aggregate), pick) = (request.aggregate, request.pick.unwrap_or(Pick::All))
            else {
                return refuse(
                    RefusalCode::InvalidPlan,
                    "a grouped operation names its aggregate",
                );
            };
            let mut order: Vec<&str> = vec![];
            let mut members: BTreeMap<&str, Vec<usize>> = BTreeMap::new();
            for (i, operand) in request.operands.iter().enumerate() {
                let Some(group) = operand.group.as_deref() else {
                    return refuse(RefusalCode::MissingValues, "a row names no group");
                };
                if !members.contains_key(group) {
                    order.push(group);
                }
                members.entry(group).or_default().push(i);
            }
            let mut scored = vec![];
            for group in order {
                let indexes = &members[group];
                let part: Vec<&Decimal> = indexes.iter().map(|&i| &values[i]).collect();
                let (value, rounded) = reduce(aggregate, &part, precision)?;
                let members = indexes.iter().map(|&i| ids[i].clone()).collect();
                scored.push((
                    value.clone(),
                    GroupResult {
                        group: group.to_string(),
                        value: value.to_string(),
                        rounded,
                        members,
                    },
                ));
            }
            if pick == Pick::All {
                out.groups = scored.into_iter().map(|(_, g)| g).collect();
            } else {
                let wanted = if pick == Pick::Min {
                    Ordering::Less
                } else {
                    Ordering::Greater
                };
                let mut best = scored[0].0.clone();
                for (value, _) in &scored[1..] {
                    if value.compare(&best) == wanted {
                        best = value.clone();
                    }
                }
                out.value = Some(best.to_string());
                out.groups = scored
                    .into_iter()
                    .filter(|(v, _)| *v == best)
                    .map(|(_, g)| g)
                    .collect();
                out.rounded = out.groups.first().and_then(|g| g.rounded.clone());
                out.winners = out.groups.iter().flat_map(|g| g.members.clone()).collect();
            }
        }
        Difference | Compare => {
            let value = values[0].sub(&values[1], precision)?;
            if operation == Compare {
                out.relation = Some(
                    match values[0].compare(&values[1]) {
                        Ordering::Greater => "greater",
                        Ordering::Less => "less",
                        Ordering::Equal => "equal",
                    }
                    .to_string(),
                );
            }
            out.value = Some(value.to_string());
        }
        Multiply => {
            let product = refs[1..]
                .iter()
                .try_fold(values[0].clone(), |total, v| total.mul(v, precision))?;
            out.value = Some(product.to_string());
        }
        Divide => {
            out.value = Some(values[0].div(&values[1], precision)?.to_string());
            result_unit = Unit::default();
        }
        PercentOfTotal => {
            let (part, whole) = if summed_share(request) {
                let part: Vec<&Decimal> = request
                    .operands
                    .iter()
                    .zip(&values)
                    .filter(|(o, _)| o.group.as_deref() == Some("part"))
                    .map(|(_, v)| v)
                    .collect();
                if part.is_empty() || unit.percent {
                    return refuse(
                        RefusalCode::Unsupported,
                        "there is no part to take, or percentages would be added",
                    );
                }
                // a negative figure would make "a share of the total" mean nothing
                if values.iter().any(Decimal::is_negative) {
                    return refuse(
                        RefusalCode::Unsupported,
                        "the total includes negative figures",
                    );
                }
                (sum(&part, precision)?, sum(&refs, precision)?)
            } else {
                (values[0].clone(), values[1].clone())
            };
            let (part, whole) = (&part, &whole);
            if whole.is_negative()
                || whole.is_zero()
                || part.is_negative()
                || part.compare(whole) == Ordering::Greater
            {
                return refuse(
                    RefusalCode::Unsupported,
                    "the first figure is not a part of the second",
                );
            }
            out.value = Some(
                part.div(whole, precision)?
                    .mul(&hundred, precision)?
                    .to_string(),
            );
            result_unit = Unit {
                percent: true,
                ..Unit::default()
            };
        }
        PercentChange => {
            let (base, new) = (&values[0], &values[1]);
            if base.is_negative() || base.is_zero() {
                return refuse(
                    RefusalCode::Unsupported,
                    "a percentage change from zero or a negative figure is not defined",
                );
            }
            out.value = Some(
                new.sub(base, precision)?
                    .div(base, precision)?
                    .mul(&hundred, precision)?
                    .to_string(),
            );
            result_unit = Unit {
                percent: true,
                ..Unit::default()
            };
        }
        Convert => {
            out.value = Some(values[0].mul(&factors[0], precision)?.to_string());
            // Only a scale is converted here: the factor must be exactly the scale the value carries, and it is consumed once.
            let Some(power) = unit.scale_power() else {
                return refuse(RefusalCode::IncompatibleUnits, "unknown scale");
            };
            if factors[0] != Decimal::power_of_ten(power) {
                return refuse(
                    RefusalCode::IncompatibleUnits,
                    "the factor is not the stated scale",
                );
            }
            result_unit.scale = None;
        }
        Round => {
            let Some(places) = request.places.filter(|p| *p <= MAX_PLACES) else {
                return refuse(
                    RefusalCode::InvalidPlan,
                    "rounding names its decimal places",
                );
            };
            out.value = Some(values[0].to_string());
            if values[0].places() > places {
                out.rounded = Some(values[0].quantize(places, true).to_string());
            }
        }
    }
    out.unit_label = result_unit.label();
    out.unit = result_unit;
    out.formula = format!(
        "{operation:?}({})",
        values
            .iter()
            .map(ToString::to_string)
            .collect::<Vec<_>>()
            .join(", ")
    )
    .to_lowercase();
    Ok(out)
}
