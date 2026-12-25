//! The keyboard shortcut, as written in the settings.

/// X11's modifier bits.
pub const SHIFT: u16 = 1;
pub const CONTROL: u16 = 4;
pub const ALT: u16 = 8;
pub const SUPER: u16 = 64;

/// `ctrl+alt+space` and the like: at least one of ctrl, alt or super, then a letter, a digit, a function key or space.
pub fn parse(text: &str) -> Option<(u16, u32)> {
    let mut parts: Vec<&str> = text.split('+').collect();
    let key = parts.pop()?;
    let mut held = 0u16;
    for part in parts {
        let bit = match part {
            "shift" => SHIFT,
            "ctrl" => CONTROL,
            "alt" => ALT,
            "super" => SUPER,
            _ => return None,
        };
        if held & bit != 0 {
            return None;
        }
        held |= bit;
    }
    let keysym = match key.as_bytes() {
        b"space" => 0x20,
        [c @ (b'a'..=b'z' | b'0'..=b'9')] => u32::from(*c),
        [b'f', rest @ ..] => match std::str::from_utf8(rest).ok()?.parse::<u32>().ok()? {
            n @ 1..=12 => 0xffbe + n - 1,
            _ => return None,
        },
        _ => return None,
    };
    (held & (CONTROL | ALT | SUPER) != 0).then_some((held, keysym))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_shortcut_needs_a_modifier_and_one_plain_key() {
        assert_eq!(parse("ctrl+alt+space"), Some((CONTROL | ALT, 0x20)));
        assert_eq!(parse("super+k"), Some((SUPER, u32::from(b'k'))));
        assert_eq!(parse("ctrl+shift+f12"), Some((CONTROL | SHIFT, 0xffc9)));
        for bad in ["", "space", "a", "shift+a", "ctrl+", "ctrl+ctrl+a", "ctrl+f13", "ctrl+enter", "meta+a", "ctrl+ab"] {
            assert_eq!(parse(bad), None, "{bad:?}");
        }
    }
}
