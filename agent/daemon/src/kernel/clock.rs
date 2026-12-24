//! The time, in the user's zone, and a way for tests to move it. The offset file is read only if it is there, inside
//! the service's private folder, where whoever can write it could rewrite the records anyway.

use std::path::{Path, PathBuf};

pub struct Clock {
    offset: PathBuf,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Local {
    pub year: i32,
    pub month: u32,
    pub day: u32,
    pub hour: u32,
    pub minute: u32,
    /// 0 is Sunday.
    pub weekday: u32,
}

pub const MONTHS: [&str; 12] = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
];

impl Clock {
    pub fn new(dir: &Path) -> Self {
        Clock {
            offset: dir.join("clock-offset-ms"),
        }
    }

    pub fn now(&self) -> u64 {
        let by: i64 = std::fs::read_to_string(&self.offset)
            .ok()
            .and_then(|s| s.trim().parse().ok())
            .unwrap_or(0);
        super::store::now_ms().saturating_add_signed(by)
    }
}

pub fn local(ms: u64) -> Local {
    let secs = (ms / 1000) as libc::time_t;
    // SAFETY: localtime_r writes only into the zeroed struct passed to it.
    let tm = unsafe {
        let mut tm: libc::tm = std::mem::zeroed();
        libc::localtime_r(&secs, &mut tm);
        tm
    };
    Local {
        year: tm.tm_year + 1900,
        month: tm.tm_mon as u32 + 1,
        day: tm.tm_mday as u32,
        hour: tm.tm_hour as u32,
        minute: tm.tm_min as u32,
        weekday: tm.tm_wday as u32,
    }
}

/// A local wall-clock time as an instant. A day or month past the end rolls over, and the zone's clock changes are applied.
pub fn at(year: i32, month: u32, day: u32, hour: u32, minute: u32) -> u64 {
    // SAFETY: mktime reads and normalises the struct passed to it.
    let secs = unsafe {
        let mut tm: libc::tm = std::mem::zeroed();
        (
            tm.tm_year,
            tm.tm_mon,
            tm.tm_mday,
            tm.tm_hour,
            tm.tm_min,
            tm.tm_isdst,
        ) = (
            year - 1900,
            month as i32 - 1,
            day as i32,
            hour as i32,
            minute as i32,
            -1,
        );
        libc::mktime(&mut tm)
    };
    u64::try_from(secs).map_or(0, |s| s * 1000)
}

pub fn date(ms: u64) -> String {
    let t = local(ms);
    format!("{} {} {}", t.day, MONTHS[t.month as usize - 1], t.year)
}

pub fn date_time(ms: u64) -> String {
    let t = local(ms);
    format!("{} at {:02}:{:02}", date(ms), t.hour, t.minute)
}

/// "January 15" or "15 January", with a year if one is written; otherwise the year of `now`.
pub fn read_date(text: &str, now: u64) -> Option<(i32, u32, u32)> {
    let words: Vec<String> = text
        .to_lowercase()
        .split(|c: char| !c.is_alphanumeric())
        .filter(|w| !w.is_empty())
        .map(String::from)
        .collect();
    let number = |i: usize| {
        words.get(i).and_then(|w| {
            w.trim_end_matches(|c: char| c.is_alphabetic())
                .parse::<u32>()
                .ok()
        })
    };
    for (i, w) in words.iter().enumerate() {
        let Some(month) = MONTHS.iter().position(|m| {
            m.to_lowercase() == *w || (w.len() == 3 && m.to_lowercase().starts_with(w.as_str()))
        }) else {
            continue;
        };
        let Some((day, after)) = number(i + 1)
            .filter(|d| (1..=31).contains(d))
            .map(|d| (d, i + 2))
            .or_else(|| {
                i.checked_sub(1)
                    .and_then(number)
                    .filter(|d| (1..=31).contains(d))
                    .map(|d| (d, i + 1))
            })
        else {
            continue;
        };
        let month = month as u32 + 1;
        // Without a year, a date long gone means next year's: "January 15", said in December.
        let year = number(after)
            .filter(|y| (2000..=2100).contains(y))
            .map_or_else(
                || {
                    let y = local(now).year;
                    y + i32::from(at(y, month, day, 0, 0) + 60 * 86_400_000 < now)
                },
                |y| y as i32,
            );
        return Some((year, month, day));
    }
    None
}
