//! The verification policy for claims over verified facts. A claim is supported only when the whole binding
//! (entity, measure, period, unit, scale, document version, evidence, value) is the fact's binding; a figure that appears
//! somewhere in the evidence is not support. Fails closed: anything not established is unsupported.

use crate::contract::{SemanticFact, Unit};
use crate::decimal::Decimal;
use serde::{Deserialize, Serialize};
use std::collections::BTreeSet;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Claim {
    pub entity: String,
    pub measure: String,
    #[serde(default)]
    pub period: Option<String>,
    pub unit: Unit,
    pub value: String,
    pub version_id: String,
    /// Ids of the evidence the claim cites.
    pub citations: Vec<String>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Reason {
    Unauthorized,
    NoCitation,
    UnknownCitation,
    Entity,
    Measure,
    Period,
    Unit,
    Scale,
    Version,
    Value,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "support", rename_all = "snake_case")]
pub enum Support {
    Supported,
    /// A fact with this exact binding states another value.
    Contradicted,
    /// The first part of the binding that no cited fact shares.
    Unsupported {
        reason: Reason,
    },
}

fn same(a: &str, b: &str) -> bool {
    let fold = |s: &str| {
        s.split_whitespace()
            .collect::<Vec<_>>()
            .join(" ")
            .to_lowercase()
    };
    fold(a) == fold(b)
}

pub fn judge(claim: &Claim, facts: &[SemanticFact], authorized_versions: &[String]) -> Support {
    let unsupported = |reason| Support::Unsupported { reason };
    if !authorized_versions.contains(&claim.version_id) {
        return unsupported(Reason::Unauthorized);
    }
    if claim.citations.is_empty() {
        return unsupported(Reason::NoCitation);
    }
    let cited: BTreeSet<&str> = claim.citations.iter().map(String::as_str).collect();
    let known: BTreeSet<&str> = facts
        .iter()
        .flat_map(|f| f.evidence.iter().map(|e| e.id.as_str()))
        .collect();
    if !cited.is_subset(&known) {
        return unsupported(Reason::UnknownCitation);
    }
    let mut candidates: Vec<&SemanticFact> = facts
        .iter()
        .filter(|f| f.evidence.iter().any(|e| cited.contains(e.id.as_str())))
        .collect();
    type Test = fn(&Claim, &SemanticFact) -> bool;
    let binding: [(Test, Reason); 6] = [
        (
            |c, f| {
                c.version_id == f.version_id
                    && f.evidence.iter().all(|e| e.version_id == f.version_id)
            },
            Reason::Version,
        ),
        (|c, f| same(&c.entity, &f.entity), Reason::Entity),
        (|c, f| same(&c.measure, &f.measure), Reason::Measure),
        (
            |c, f| match (&c.period, &f.period) {
                (Some(a), Some(b)) => same(a, b),
                (a, b) => a.is_none() && b.is_none(),
            },
            Reason::Period,
        ),
        (
            |c, f| {
                c.unit.currency == f.unit.currency
                    && c.unit.measure == f.unit.measure
                    && c.unit.percent == f.unit.percent
            },
            Reason::Unit,
        ),
        (|c, f| c.unit.scale == f.unit.scale, Reason::Scale),
    ];
    for (test, reason) in binding {
        candidates.retain(|f| test(claim, f));
        if candidates.is_empty() {
            return unsupported(reason);
        }
    }
    let Ok(value) = Decimal::parse(&claim.value) else {
        return unsupported(Reason::Value);
    };
    let stated: Vec<bool> = candidates
        .iter()
        .map(|f| Decimal::parse(&f.value).is_ok_and(|v| v == value))
        .collect();
    if stated.iter().all(|&ok| ok) {
        Support::Supported
    } else if stated.iter().any(|&ok| ok) {
        // the cited evidence states two values for one binding: neither is chosen
        unsupported(Reason::Value)
    } else {
        Support::Contradicted
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ClaimStatus {
    Complete,
    Partial,
    Withheld,
}

/// The status an answer may carry: complete only when every claim is supported, withheld when none is.
pub fn answer_status(supports: &[Support]) -> ClaimStatus {
    let supported = supports
        .iter()
        .filter(|s| **s == Support::Supported)
        .count();
    match supported {
        0 => ClaimStatus::Withheld,
        n if n == supports.len() => ClaimStatus::Complete,
        _ => ClaimStatus::Partial,
    }
}
