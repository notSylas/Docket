//! Exact numbers between digits and words. Indian (lakh, crore) and international scales; a value never passes through
//! floating point, and anything too large to hold is an error (so it is not spoken).
pub const ONES: [&str; 20] = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven",
    "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"];
pub const TENS: [&str; 10] = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"];
pub const MONTHS: [&str; 12] = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
    "November", "December"];

/// `mantissa / 10^scale`; the scale is the number of decimals written, which is also how many are read out.
#[derive(Clone, Copy, Debug)]
pub struct Dec {
    pub mantissa: i128,
    pub scale: u32,
}

impl Dec {
    pub fn int(v: i128) -> Dec {
        Dec { mantissa: v, scale: 0 }
    }
    /// Digits with optional grouping commas, one decimal point and a leading minus.
    pub fn parse(s: &str) -> anyhow::Result<Dec> {
        let plain = s.replace(',', "");
        let (negative, plain) = match plain.strip_prefix('-') {
            Some(rest) => (true, rest),
            None => (false, plain.as_str()),
        };
        let (whole, fraction) = plain.split_once('.').unwrap_or((plain, ""));
        let digits = format!("{whole}{fraction}");
        anyhow::ensure!(!digits.is_empty() && digits.bytes().all(|b| b.is_ascii_digit()), "not a number: {s:?}");
        let mantissa: i128 = digits.parse()?;
        Ok(Dec { mantissa: if negative { -mantissa } else { mantissa }, scale: u32::try_from(fraction.len())? })
    }
    pub fn times(self, v: i128) -> anyhow::Result<Dec> {
        Ok(Dec { mantissa: self.mantissa.checked_mul(v).ok_or_else(too_large)?, scale: self.scale })
    }
    fn unit(self) -> Option<i128> {
        10i128.checked_pow(self.scale)
    }
    /// The whole-number value, when there is no fraction.
    pub fn integral(self) -> Option<i128> {
        let u = self.unit()?;
        (self.mantissa % u == 0).then(|| self.mantissa / u)
    }
    /// Without trailing zeros, so that equal values compare equal.
    fn reduced(mut self) -> (i128, u32) {
        while self.scale > 0 && self.mantissa % 10 == 0 {
            self.mantissa /= 10;
            self.scale -= 1;
        }
        (self.mantissa, self.scale)
    }
    pub fn same_value(self, other: Dec) -> bool {
        self.reduced() == other.reduced()
    }
    /// (whole digits, decimals) of the absolute value, as written.
    pub fn parts(self) -> (String, String) {
        let s = format!("{:0>width$}", self.mantissa.unsigned_abs(), width = self.scale as usize + 1);
        let (w, f) = s.split_at(s.len() - self.scale as usize);
        (w.to_string(), f.to_string())
    }
    pub fn show(self) -> String {
        let (w, f) = self.parts();
        let sign = if self.mantissa < 0 { "-" } else { "" };
        if f.is_empty() { format!("{sign}{w}") } else { format!("{sign}{w}.{f}") }
    }
}

pub fn too_large() -> anyhow::Error {
    anyhow::anyhow!("a number is too large to say exactly")
}

fn two(n: i128) -> String {
    if n < 20 {
        return ONES[n as usize].into();
    }
    let (t, o) = (n / 10, n % 10);
    match o {
        0 => TENS[t as usize].into(),
        _ => format!("{}-{}", TENS[t as usize], ONES[o as usize]),
    }
}

fn three(n: i128) -> String {
    let (h, r) = (n / 100, n % 100);
    let mut parts = vec![];
    if h > 0 {
        parts.push(format!("{} hundred", ONES[h as usize]));
    }
    if r > 0 {
        parts.push(two(r));
    }
    parts.join(" ")
}

pub fn int_to_words(n: i128, indian: bool) -> String {
    if n < 0 {
        return format!("minus {}", int_to_words(-n, indian));
    }
    if n == 0 {
        return "zero".into();
    }
    let scales: &[(i128, &str)] = if indian {
        &[(10_000_000, "crore"), (100_000, "lakh"), (1_000, "thousand")]
    } else {
        &[(1_000_000_000_000, "trillion"), (1_000_000_000, "billion"), (1_000_000, "million"), (1_000, "thousand")]
    };
    let (mut n, mut parts) = (n, vec![]);
    for &(v, name) in scales {
        let (q, r) = (n / v, n % v);
        n = r;
        if q > 0 {
            parts.push(format!("{} {name}", int_to_words(q, indian)));
        }
    }
    if n > 0 {
        parts.push(three(n));
    }
    parts.join(" ")
}

pub fn digits_to_words(s: &str) -> anyhow::Result<String> {
    let words = s.chars().map(|c| c.to_digit(10).map(|d| ONES[d as usize]).ok_or_else(|| anyhow::anyhow!("not a digit: {c:?}")));
    Ok(words.collect::<anyhow::Result<Vec<_>>>()?.join(" "))
}

pub fn decimal_to_words(d: Dec, indian: bool) -> anyhow::Result<String> {
    let (whole, fraction) = d.parts();
    let mut out = int_to_words(whole.parse()?, indian);
    if !fraction.is_empty() {
        out = format!("{out} point {}", digits_to_words(&fraction)?);
    }
    Ok(if d.mantissa < 0 { format!("minus {out}") } else { out })
}

pub fn ordinal(n: i128) -> String {
    let special = |n: i128| match n {
        1 => Some("first"), 2 => Some("second"), 3 => Some("third"), 5 => Some("fifth"), 8 => Some("eighth"),
        9 => Some("ninth"), 12 => Some("twelfth"), _ => None,
    };
    if let Some(w) = special(n) {
        return w.into();
    }
    let w = int_to_words(n, false);
    if n % 10 == 0 && n < 100 {
        return format!("{}ieth", &w[..w.len() - 1]);
    }
    if 20 < n && n < 100 && n % 10 != 0 {
        let (t, o) = (n / 10, n % 10);
        let last = special(o).map_or_else(|| format!("{}th", ONES[o as usize]), str::to_string);
        return format!("{}-{last}", TENS[t as usize]);
    }
    format!("{w}th")
}

fn scale_of(t: &str) -> Option<i128> {
    Some(match t {
        "hundred" => 100, "thousand" => 1_000, "lakh" => 100_000, "million" => 1_000_000, "crore" => 10_000_000,
        "billion" => 1_000_000_000, "trillion" => 1_000_000_000_000, _ => return None,
    })
}

fn small(t: &str) -> Option<i128> {
    ONES.iter().position(|w| *w == t).map(|i| i as i128)
        .or_else(|| TENS.iter().position(|w| !w.is_empty() && *w == t).map(|i| i as i128 * 10))
}

fn whole(tokens: &[&str]) -> Option<i128> {
    // (scale, value); a scale also multiplies any earlier group no larger than itself
    let (mut groups, mut current): (Vec<(i128, i128)>, i128) = (vec![], 0);
    for t in tokens {
        if *t == "and" {
            continue;
        }
        if let Some(v) = small(t) {
            current = current.checked_add(v)?;
        } else if *t == "hundred" {
            current = current.max(1).checked_mul(100)?;
        } else {
            let k = scale_of(t)?;
            let inner = groups.iter().filter(|(g, _)| *g <= k).try_fold(current, |a, (_, v)| a.checked_add(*v))?;
            groups.retain(|(g, _)| *g > k);
            groups.push((k, inner.max(1).checked_mul(k)?));
            current = 0;
        }
    }
    groups.iter().try_fold(current, |a, (_, v)| a.checked_add(*v))
}

/// The inverse of `decimal_to_words`, used to check what is about to be said. `None` when it cannot be read back.
pub fn words_to_number(text: &str) -> Option<Dec> {
    let lower = text.to_lowercase();
    let mut tokens: Vec<&str> = lower.split(|c: char| c.is_whitespace() || c == '-').filter(|t| !t.is_empty()).collect();
    let negative = tokens.first() == Some(&"minus");
    if negative {
        tokens.remove(0);
    }
    let value = match tokens.iter().position(|t| *t == "point") {
        Some(i) => {
            let rest = &tokens[i + 1..];
            let digits: Vec<usize> = rest.iter().map_while(|t| ONES[..10].iter().position(|w| w == t)).collect();
            let tail = &rest[digits.len()..];
            if digits.is_empty() {
                return None;
            }
            let mut mantissa = whole(&tokens[..i])?;
            for d in &digits {
                mantissa = mantissa.checked_mul(10)?.checked_add(*d as i128)?;
            }
            for t in tail {
                if *t == "hundred" {
                    return None;
                }
                mantissa = mantissa.checked_mul(scale_of(t)?)?;
            }
            Dec { mantissa, scale: u32::try_from(digits.len()).ok()? }
        }
        None => Dec::int(whole(&tokens)?),
    };
    Some(if negative { Dec { mantissa: -value.mantissa, scale: value.scale } } else { value })
}
