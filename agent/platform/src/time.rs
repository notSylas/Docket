//! Local wall-clock time, with the zone's own rules.

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Civil {
    pub year: i32,
    /// 1 to 12.
    pub month: u32,
    pub day: u32,
    pub hour: u32,
    pub minute: u32,
    /// Days since Sunday.
    pub weekday: u32,
}

/// The local time at `secs` since 1970.
pub fn local(secs: i64) -> Civil {
    imp::local(secs).0
}

/// (seconds east of UTC, the zone's short name or empty) at `secs`.
pub fn zone(secs: i64) -> (i64, String) {
    let (_, offset, name) = imp::local(secs);
    (offset, name)
}

/// The instant of a local wall-clock time, in seconds since 1970. A day or month past its end rolls over.
pub fn from_local(year: i32, month: u32, day: u32, hour: u32, minute: u32) -> i64 {
    imp::from_local(year, month, day, hour, minute)
}

#[cfg(unix)]
mod imp {
    use super::Civil;

    pub fn local(secs: i64) -> (Civil, i64, String) {
        let secs = secs as libc::time_t;
        // SAFETY: localtime_r writes only into the zeroed struct; tm_zone points into libc's static zone data.
        let (tm, name) = unsafe {
            let mut tm: libc::tm = std::mem::zeroed();
            libc::localtime_r(&secs, &mut tm);
            let name = if tm.tm_zone.is_null() {
                String::new()
            } else {
                std::ffi::CStr::from_ptr(tm.tm_zone)
                    .to_string_lossy()
                    .into_owned()
            };
            (tm, name)
        };
        let civil = Civil {
            year: tm.tm_year + 1900,
            month: tm.tm_mon as u32 + 1,
            day: tm.tm_mday as u32,
            hour: tm.tm_hour as u32,
            minute: tm.tm_min as u32,
            weekday: tm.tm_wday as u32,
        };
        (civil, i64::from(tm.tm_gmtoff), name)
    }

    pub fn from_local(year: i32, month: u32, day: u32, hour: u32, minute: u32) -> i64 {
        // SAFETY: mktime reads and normalises the struct passed to it.
        unsafe {
            let mut tm: libc::tm = std::mem::zeroed();
            tm.tm_year = year - 1900;
            tm.tm_mon = month as i32 - 1;
            tm.tm_mday = day as i32;
            tm.tm_hour = hour as i32;
            tm.tm_min = minute as i32;
            tm.tm_isdst = -1;
            libc::mktime(&mut tm) as i64
        }
    }
}

#[cfg(windows)]
mod imp {
    use super::Civil;
    use windows_sys::Win32::Foundation::SYSTEMTIME;
    use windows_sys::Win32::System::Time::{
        SystemTimeToTzSpecificLocalTime, TzSpecificLocalTimeToSystemTime,
    };

    /// Days since 1970-01-01 of a civil date (H. Hinnant's algorithm); days past a month's end carry over.
    fn days(year: i64, month: i64, day: i64) -> i64 {
        let year = year + (month - 1).div_euclid(12);
        let month = (month - 1).rem_euclid(12) + 1;
        let y = year - i64::from(month <= 2);
        let era = y.div_euclid(400);
        let yoe = y - era * 400;
        let doy = (153 * (if month > 2 { month - 3 } else { month + 9 }) + 2) / 5;
        era * 146_097 + yoe * 365 + yoe / 4 - yoe / 100 + doy - 719_468 + day - 1
    }

    fn system_time(secs: i64) -> SYSTEMTIME {
        let (z, t) = (secs.div_euclid(86_400) + 719_468, secs.rem_euclid(86_400));
        let era = z.div_euclid(146_097);
        let doe = z - era * 146_097;
        let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
        let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
        let mp = (5 * doy + 2) / 153;
        let month = if mp < 10 { mp + 3 } else { mp - 9 };
        SYSTEMTIME {
            wYear: (yoe + era * 400 + i64::from(month <= 2)) as u16,
            wMonth: month as u16,
            wDayOfWeek: (secs.div_euclid(86_400) + 4).rem_euclid(7) as u16,
            wDay: (doy - (153 * mp + 2) / 5 + 1) as u16,
            wHour: (t / 3600) as u16,
            wMinute: (t / 60 % 60) as u16,
            wSecond: (t % 60) as u16,
            wMilliseconds: 0,
        }
    }

    fn seconds(t: &SYSTEMTIME) -> i64 {
        days(i64::from(t.wYear), i64::from(t.wMonth), i64::from(t.wDay)) * 86_400
            + i64::from(t.wHour) * 3600
            + i64::from(t.wMinute) * 60
            + i64::from(t.wSecond)
    }

    pub fn local(secs: i64) -> (Civil, i64, String) {
        let utc = system_time(secs);
        let mut here = utc;
        // SAFETY: both structures are local; a null zone means the machine's. On failure `here` stays UTC.
        unsafe { SystemTimeToTzSpecificLocalTime(std::ptr::null(), &utc, &mut here) };
        let local = seconds(&here);
        let civil = Civil {
            year: i32::from(here.wYear),
            month: u32::from(here.wMonth),
            day: u32::from(here.wDay),
            hour: u32::from(here.wHour),
            minute: u32::from(here.wMinute),
            weekday: (local.div_euclid(86_400) + 4).rem_euclid(7) as u32,
        };
        // Windows has long zone names only; the offset says enough.
        (civil, local - secs, String::new())
    }

    pub fn from_local(year: i32, month: u32, day: u32, hour: u32, minute: u32) -> i64 {
        let wall = days(i64::from(year), i64::from(month), i64::from(day)) * 86_400
            + i64::from(hour) * 3600
            + i64::from(minute) * 60;
        let local = system_time(wall);
        let mut utc = local;
        // SAFETY: as above.
        unsafe { TzSpecificLocalTimeToSystemTime(std::ptr::null(), &local, &mut utc) };
        seconds(&utc)
    }
}
