//! Exact decimal arithmetic with the semantics of Python's `decimal` module, which is the behaviour being migrated: results
//! keep their exponent (`1.50 + 1` is `2.50`), a context precision rounds half-even, and division follows the same ideal
//! exponent rule. There is no float anywhere.

use num_bigint::BigUint;
use std::cmp::Ordering;
use std::fmt;

/// Exponents beyond this are refused; no document figure needs them and they would let a value allocate without bound.
const MAX_EXPONENT: i64 = 10_000;
const MAX_DIGITS: usize = 1_000;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum DecimalError {
    Invalid,
    Overflow,
    DivisionByZero,
}

#[derive(Debug, Clone)]
pub struct Decimal {
    negative: bool,
    coefficient: BigUint,
    exponent: i64,
}

fn pow10(n: u64) -> BigUint {
    BigUint::from(10u32).pow(n as u32)
}

fn digits(n: &BigUint) -> usize {
    n.to_string().len()
}

fn is_zero(n: &BigUint) -> bool {
    n.bits() == 0
}

/// `n / 10^drop`, rounded half-even or half-up (away from zero on a tie).
fn drop_digits(n: &BigUint, drop: u64, half_up: bool) -> BigUint {
    if drop == 0 {
        return n.clone();
    }
    let unit = pow10(drop);
    let mut q = n / &unit;
    let twice = (n % &unit) * 2u32;
    match twice.cmp(&unit) {
        Ordering::Greater => q += 1u32,
        Ordering::Equal if half_up || q.bit(0) => q += 1u32,
        _ => {}
    }
    q
}

impl Decimal {
    pub fn zero() -> Self {
        Self::from_u64(0)
    }

    pub fn from_u64(n: u64) -> Self {
        Self {
            negative: false,
            coefficient: BigUint::from(n),
            exponent: 0,
        }
    }

    /// 10 to the power `n` (the multiplier of a scale word).
    pub fn power_of_ten(n: u32) -> Self {
        Self {
            negative: false,
            coefficient: pow10(u64::from(n)),
            exponent: 0,
        }
    }

    /// A plain or scientific decimal string. `NaN`, infinities, separators and empty text are invalid.
    pub fn parse(text: &str) -> Result<Self, DecimalError> {
        let text = text.trim();
        let (negative, body) = match text.as_bytes().first() {
            Some(b'-') => (true, &text[1..]),
            Some(b'+') => (false, &text[1..]),
            _ => (false, text),
        };
        let (mantissa, power) = match body.split_once(['e', 'E']) {
            Some((m, p)) => (m, p.parse::<i64>().map_err(|_| DecimalError::Invalid)?),
            None => (body, 0),
        };
        let (whole, fraction) = mantissa.split_once('.').unwrap_or((mantissa, ""));
        let all = format!("{whole}{fraction}");
        if all.is_empty() || !all.bytes().all(|b| b.is_ascii_digit()) {
            return Err(DecimalError::Invalid);
        }
        if all.len() > MAX_DIGITS || power.abs() > MAX_EXPONENT {
            return Err(DecimalError::Overflow);
        }
        let coefficient = BigUint::parse_bytes(all.as_bytes(), 10).ok_or(DecimalError::Invalid)?;
        Ok(Self {
            negative,
            coefficient,
            exponent: power - fraction.len() as i64,
        })
    }

    pub fn is_zero(&self) -> bool {
        is_zero(&self.coefficient)
    }

    pub fn is_negative(&self) -> bool {
        self.negative && !self.is_zero()
    }

    /// Digits after the point, 0 for a whole number (Python `-min(exponent, 0)`).
    pub fn places(&self) -> u32 {
        (-self.exponent.min(0)) as u32
    }

    /// Round to `precision` significant digits, half-even.
    fn fix(mut self, precision: u32) -> Result<Self, DecimalError> {
        let n = digits(&self.coefficient);
        if n > precision as usize {
            let drop = (n - precision as usize) as u64;
            self.coefficient = drop_digits(&self.coefficient, drop, false);
            self.exponent += drop as i64;
            if digits(&self.coefficient) > precision as usize {
                self.coefficient /= 10u32;
                self.exponent += 1;
            }
        }
        if self.exponent.abs() > MAX_EXPONENT {
            return Err(DecimalError::Overflow);
        }
        Ok(self)
    }

    fn scaled_to(&self, exponent: i64) -> BigUint {
        &self.coefficient * pow10((self.exponent - exponent) as u64)
    }

    pub fn add(&self, other: &Self, precision: u32) -> Result<Self, DecimalError> {
        let exponent = self.exponent.min(other.exponent);
        let (a, b) = (self.scaled_to(exponent), other.scaled_to(exponent));
        let (negative, coefficient) = if self.negative == other.negative {
            (self.negative, a + b)
        } else {
            match a.cmp(&b) {
                Ordering::Greater => (self.negative, a - b),
                Ordering::Less => (other.negative, b - a),
                Ordering::Equal => (false, BigUint::from(0u32)),
            }
        };
        Self {
            negative,
            coefficient,
            exponent,
        }
        .fix(precision)
    }

    pub fn neg(&self) -> Self {
        Self {
            negative: !self.negative && !self.is_zero(),
            ..self.clone()
        }
    }

    pub fn abs(&self) -> Self {
        Self {
            negative: false,
            ..self.clone()
        }
    }

    pub fn sub(&self, other: &Self, precision: u32) -> Result<Self, DecimalError> {
        self.add(
            &Self {
                negative: !other.negative,
                ..other.clone()
            },
            precision,
        )
    }

    pub fn mul(&self, other: &Self, precision: u32) -> Result<Self, DecimalError> {
        Self {
            negative: self.negative != other.negative,
            coefficient: &self.coefficient * &other.coefficient,
            exponent: self.exponent + other.exponent,
        }
        .fix(precision)
    }

    pub fn div(&self, other: &Self, precision: u32) -> Result<Self, DecimalError> {
        if other.is_zero() {
            return Err(DecimalError::DivisionByZero);
        }
        let negative = self.negative != other.negative;
        let ideal = self.exponent - other.exponent;
        if self.is_zero() {
            return Self {
                negative,
                coefficient: BigUint::from(0u32),
                exponent: ideal,
            }
            .fix(precision);
        }
        let shift = digits(&other.coefficient) as i64 - digits(&self.coefficient) as i64
            + i64::from(precision)
            + 1;
        let mut exponent = ideal - shift;
        let (mut q, r) = if shift >= 0 {
            let n = &self.coefficient * pow10(shift as u64);
            (&n / &other.coefficient, &n % &other.coefficient)
        } else {
            let d = &other.coefficient * pow10((-shift) as u64);
            (&self.coefficient / &d, &self.coefficient % &d)
        };
        if !is_zero(&r) {
            if is_zero(&(&q % 5u32)) {
                q += 1u32;
            }
        } else {
            while exponent < ideal && is_zero(&(&q % 10u32)) {
                q /= 10u32;
                exponent += 1;
            }
        }
        Self {
            negative,
            coefficient: q,
            exponent,
        }
        .fix(precision)
    }

    /// Exactly `places` digits after the point.
    pub fn quantize(&self, places: u32, half_up: bool) -> Self {
        let target = -i64::from(places);
        let coefficient = if self.exponent >= target {
            self.scaled_to(target)
        } else {
            drop_digits(&self.coefficient, (target - self.exponent) as u64, half_up)
        };
        Self {
            negative: self.negative,
            coefficient,
            exponent: target,
        }
    }

    /// Python's `quantize` with `ROUND_DOWN`: the digits past `places` are cut off.
    pub fn truncate(&self, places: u32) -> Self {
        let target = -i64::from(places);
        let coefficient = if self.exponent >= target {
            self.scaled_to(target)
        } else {
            &self.coefficient / pow10((target - self.exponent) as u64)
        };
        Self {
            negative: self.negative,
            coefficient,
            exponent: target,
        }
    }

    /// Multiply by ten to the power `n`, keeping every digit.
    pub fn scaleb(&self, n: i64) -> Self {
        Self {
            exponent: self.exponent + n,
            ..self.clone()
        }
    }

    /// Significant digits of the coefficient.
    pub fn significant_digits(&self) -> usize {
        digits(&self.coefficient)
    }

    pub fn compare(&self, other: &Self) -> Ordering {
        let exponent = self.exponent.min(other.exponent);
        let (a, b) = (self.scaled_to(exponent), other.scaled_to(exponent));
        let sign = |negative: bool, n: &BigUint| {
            if is_zero(n) {
                0
            } else if negative {
                -1
            } else {
                1
            }
        };
        let (sa, sb) = (sign(self.negative, &a), sign(other.negative, &b));
        match sa.cmp(&sb) {
            Ordering::Equal if sa < 0 => b.cmp(&a),
            Ordering::Equal => a.cmp(&b),
            unequal => unequal,
        }
    }
}

/// Numeric equality (`1.50 == 1.5`); compare the text for representation equality.
impl PartialEq for Decimal {
    fn eq(&self, other: &Self) -> bool {
        self.compare(other) == Ordering::Equal
    }
}

impl Eq for Decimal {}

/// Python's `format(value, "f")`.
impl fmt::Display for Decimal {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let mut text = self.coefficient.to_string();
        if self.exponent > 0 {
            if !self.is_zero() {
                text.push_str(&"0".repeat(self.exponent as usize));
            }
        } else if self.exponent < 0 {
            let places = (-self.exponent) as usize;
            if text.len() <= places {
                text = format!("{}{text}", "0".repeat(places + 1 - text.len()));
            }
            text.insert(text.len() - places, '.');
        }
        write!(f, "{}{text}", if self.negative { "-" } else { "" })
    }
}
