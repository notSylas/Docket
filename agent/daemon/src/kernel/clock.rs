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

/// The zone's short name and offset, such as "IST, UTC+05:30".
pub fn zone(ms: u64) -> String {
    let secs = (ms / 1000) as libc::time_t;
    // SAFETY: localtime_r writes only into the zeroed struct; tm_zone points into libc's static zone data.
    let (name, offset) = unsafe {
        let mut tm: libc::tm = std::mem::zeroed();
        libc::localtime_r(&secs, &mut tm);
        let name = if tm.tm_zone.is_null() {
            String::new()
        } else {
            std::ffi::CStr::from_ptr(tm.tm_zone)
                .to_string_lossy()
                .into_owned()
        };
        (name, tm.tm_gmtoff)
    };
    let (sign, o) = (if offset < 0 { '-' } else { '+' }, offset.abs());
    let utc = format!("UTC{sign}{:02}:{:02}", o / 3600, o / 60 % 60);
    // A zone with no abbreviation gives the offset as its name; it is not said twice.
    if name.starts_with(['+', '-']) || name.is_empty() {
        utc
    } else {
        format!("{name}, {utc}")
    }
}

/// "Friday, 25 December 2026".
pub fn day_and_date(ms: u64) -> String {
    let day = [
        "Sunday",
        "Monday",
        "Tuesday",
        "Wednesday",
        "Thursday",
        "Friday",
        "Saturday",
    ][local(ms).weekday as usize % 7];
    format!("{day}, {}", date(ms))
}

/// What a model is told about the present.
pub fn now_line(ms: u64) -> String {
    let t = local(ms);
    format!(
        "The current date and time are {}, {:02}:{:02} ({}).",
        day_and_date(ms),
        t.hour,
        t.minute,
        zone(ms)
    )
}

/// The answer to a whole utterance that only asks for the time, date or day. `None` for anything more.
pub fn answer(said: &str, now: u64) -> Option<String> {
    let low = said.to_lowercase().replace(['\'', '\u{2019}'], "");
    let mut words = low
        .split(|c: char| !c.is_alphanumeric())
        .filter(|w| !w.is_empty())
        .collect::<Vec<_>>()
        .join(" ");
    for lead in [
        "hey kivon ",
        "hey ",
        "so ",
        "ok kivon ",
        "kivon ",
        "please ",
        "can you tell me ",
        "do you know ",
    ] {
        if let Some(rest) = words.strip_prefix(lead) {
            words = rest.to_string();
        }
    }
    for tail in [" please", " right now", " now"] {
        if let Some(rest) = words.strip_suffix(tail) {
            words = rest.to_string();
        }
    }
    let t = local(now);
    match words.as_str() {
        "what time is it"
        | "what time it is"
        | "whats the time"
        | "what is the time"
        | "what is the current time"
        | "whats the current time"
        | "tell me the time"
        | "what the time is" => Some(format!(
            "It's {:02}:{:02} ({}).",
            t.hour,
            t.minute,
            zone(now)
        )),
        "what is the date"
        | "whats the date"
        | "what date is it"
        | "what is todays date"
        | "whats todays date"
        | "what is the date today"
        | "whats the date today"
        | "what date is it today"
        | "todays date"
        | "tell me the date"
        | "what the date is"
        | "what day is it"
        | "what day is today"
        | "what day is it today"
        | "which day is it"
        | "what is today"
        | "whats today"
        | "what day of the week is it" => Some(format!("Today is {}.", day_and_date(now))),
        "what is tomorrows date"
        | "whats tomorrows date"
        | "what is the date tomorrow"
        | "whats the date tomorrow"
        | "what day is tomorrow"
        | "what day is it tomorrow" => Some(format!(
            "Tomorrow is {}.",
            day_and_date(at(t.year, t.month, t.day + 1, 12, 0))
        )),
        "how many days until new year"
        | "how many days until new years"
        | "how many days till new year"
        | "how many days to new year" => Some(days_to(now, t.year + 1, 1, 1, "New Year's Day")),
        "how many days until christmas"
        | "how many days till christmas"
        | "how many days to christmas" => {
            let next = i32::from((t.month, t.day) > (12, 25));
            Some(days_to(now, t.year + next, 12, 25, "Christmas Day"))
        }
        _ => None,
    }
}

fn days_to(now: u64, year: i32, month: u32, day: u32, name: &str) -> String {
    let t = local(now);
    // Noon to noon, rounded, so that a clock change does not lose a day.
    let gap = at(year, month, day, 12, 0).saturating_sub(at(t.year, t.month, t.day, 12, 0));
    match (gap + 43_200_000) / 86_400_000 {
        0 => format!("{name} is today."),
        1 => format!("{name} is tomorrow."),
        n => format!("{n} days until {name}."),
    }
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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_a_bare_clock_question_is_answered() {
        let now = at(2026, 12, 25, 14, 5);
        assert!(answer("What time is it?", now)
            .unwrap()
            .starts_with("It's 14:05 ("));
        for q in [
            "What's the date today?",
            "what day is it",
            "Kivon what\u{2019}s today\u{2019}s date, please",
        ] {
            assert_eq!(
                answer(q, now).unwrap(),
                "Today is Friday, 25 December 2026.",
                "{q}"
            );
        }
        assert!(answer("hey what's the time", now).is_some());
        assert!(answer("so what time is it", now).is_some());
        assert_eq!(
            answer("what is tomorrow's date?", now).unwrap(),
            "Tomorrow is Saturday, 26 December 2026."
        );
        assert_eq!(
            answer("how many days until new year", now).unwrap(),
            "7 days until New Year's Day."
        );
        assert_eq!(
            answer("how many days until christmas", now).unwrap(),
            "Christmas Day is today."
        );
        for q in [
            "what time is it in London",
            "what time is the meeting",
            "what is the date of the invoice",
            "what day is it due",
        ] {
            assert!(answer(q, now).is_none(), "{q}");
        }
        assert!(now_line(now).contains("Friday, 25 December 2026, 14:05 ("));
    }
}
