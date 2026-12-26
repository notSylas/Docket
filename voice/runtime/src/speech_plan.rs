//! What is read aloud for a verified answer. Deterministic; the answer is never rewritten or summarised.
use docket_proto::api::{AskResult, Phase};
use docket_proto::turn::UNVERIFIED_LABEL;

use crate::chunker::Chunker;
use crate::wording::number::Dec;

pub const UNREADABLE: &str = "I cannot read this answer aloud accurately. It is on your screen.";
pub const IS_LIST: &str = "The list is on your screen.";
pub const IS_TABLE: &str = "The answer contains a table. Please read it on your screen.";
pub const INCOMPLETE: &str = "Note: this answer may be incomplete. Please check the screen.";
pub const WARNINGS: &str = "There are verification warnings on your screen.";
pub const CHECK_TRANSCRIPT: &str = "Please check the transcript on your screen.";

/// One short spoken acknowledgment per request, when the answer is not instant. Phase-by-phase narration
/// ("Reading the evidence", "Checking the citations") is internal state and is not spoken.
pub fn acknowledgment(question: &str, turn: u64) -> &'static str {
    let q = question.to_lowercase();
    if ["compare", "difference", "total", "sum of", "how much more", "how much less", "calculate", "add up", "average", "percent"].iter().any(|w| q.contains(w)) {
        return "Sure, I'll work that out.";
    }
    ["Let me check.", "One moment.", "Looking into that."][(turn % 3) as usize]
}

pub fn announcement(p: Phase) -> Option<&'static str> {
    // Only the first phase starts the acknowledgment; the caller chooses its wording.
    matches!(p, Phase::Retrieving).then_some("")
}

pub struct Plan {
    /// Sentences of the engine's answer, to be spoken all or not at all.
    pub answer: Vec<String>,
    /// Fixed notices spoken after it.
    pub notices: Vec<&'static str>,
    pub labels: Vec<String>,
}

/// "Revenue (USD)" -> "revenue".
fn plain_measure(m: &str) -> String {
    m.split('(').next().unwrap_or(m).trim().to_lowercase()
}

fn currency_word(unit: &str) -> Option<&'static str> {
    Some(match unit.to_uppercase().as_str() {
        "USD" => "dollars", "EUR" => "euros", "GBP" => "pounds", "INR" => "rupees", "JPY" => "yen", _ => return None,
    })
}

/// A decimal written the way the engine wrote it, as (negative, digits-as-written, exact value).
fn parse_amount(s: &str) -> Option<(bool, String, Dec)> {
    let s = s.trim().trim_end_matches('.');
    let (neg, body) = match s.strip_prefix('-').or_else(|| s.strip_prefix('\u{2212}')) {
        Some(b) => (true, b),
        None => (false, s.strip_prefix('+').unwrap_or(s)),
    };
    let v = Dec::parse(body).ok().filter(|v| v.mantissa >= 0)?;
    Some((neg, body.to_string(), if neg { Dec { mantissa: -v.mantissa, scale: v.scale } } else { v }))
}

/// The values as integers at one shared number of decimals.
fn aligned<const N: usize>(values: [Dec; N]) -> Option<[i128; N]> {
    let scale = values.iter().map(|v| v.scale).max().unwrap_or(0);
    let mut out = [0; N];
    for (o, v) in out.iter_mut().zip(values) {
        *o = v.mantissa.checked_mul(10i128.checked_pow(scale - v.scale)?)?;
    }
    Some(out)
}

/// Whether `shown` percent is the change from `x` to `y`, within the rounding of one decimal place (0.051).
fn percent_follows(x: Dec, y: Dec, shown: Dec) -> bool {
    let follows = || -> Option<bool> {
        let [x, y] = aligned([x, y])?;
        let base = x.checked_abs().filter(|b| *b != 0)?;
        let unit = 10i128.checked_pow(shown.scale)?;
        // |(y - x) * 100 / base - shown| <= 0.051, multiplied through by base * unit * 1000.
        let exact = y.checked_sub(x)?.checked_mul(100_000)?.checked_mul(unit)?;
        let said = shown.mantissa.checked_mul(base)?.checked_mul(1000)?;
        Some(exact.checked_sub(said)?.checked_abs()? <= base.checked_mul(51)?.checked_mul(unit)?)
    };
    follows().unwrap_or(false)
}

/// A verified two-value difference is spoken as one sentence ("April's revenue was 750 dollars higher than March's.")
/// built only from words and figures already in the engine's answer, and only if the arithmetic checks out.
/// Anything that does not match exactly returns None and the answer is read as before. The screen keeps the detail.
pub fn spoken_difference(answer: &str) -> Option<String> {
    let lines: Vec<&str> = answer.lines().map(str::trim).filter(|l| !l.is_empty()).collect();
    let [a, b, d, rest @ ..] = lines.as_slice() else { return None };
    if rest.len() > 1 || rest.first().is_some_and(|l| !l.starts_with("Computed by")) {
        return None;
    }
    // "- Revenue (USD) where Month is March: 10450"
    let operand = |l: &str| -> Option<(String, String, String)> {
        let l = l.strip_prefix("- ")?;
        let (head, value) = l.rsplit_once(':')?;
        let (measure, entity) = head.split_once(" where ")?;
        let entity = entity.rsplit_once(" is ")?.1.trim();
        let value = value.split_whitespace().next()?;
        (!measure.contains(" where ") && !entity.is_empty() && entity.chars().all(|c| c.is_alphanumeric() || c == ' ')).then(|| (measure.trim().to_string(), entity.to_string(), value.to_string()))
    };
    let ((m1, e1, v1), (m2, e2, v2)) = (operand(a)?, operand(b)?);
    if m1 != m2 || e1 == e2 {
        return None;
    }
    let tail = d.strip_prefix("Difference (first minus second):")?.trim();
    let mut parts = tail.split_whitespace();
    let diff = parts.next()?;
    let unit: Vec<&str> = parts.collect();
    if unit.len() > 1 || unit.first().is_some_and(|u| !u.chars().all(char::is_alphabetic)) {
        return None; // percentages, compound units and anything unusual are read in full
    }
    let ((_, _, x), (_, _, y), (neg, shown, dv)) = (parse_amount(&v1)?, parse_amount(&v2)?, parse_amount(diff)?);
    // The figure spoken must be the engine's own and must follow from its two operands.
    let [x, y, difference] = aligned([x, y, dv])?;
    if x.checked_sub(y)? != difference {
        return None;
    }
    let measure = plain_measure(&m1);
    let amount = match unit.first() {
        Some(u) => format!("{shown} {}", currency_word(u).unwrap_or(u)),
        None => shown.clone(),
    };
    if difference == 0 {
        return Some(format!("{e1}'s and {e2}'s {measure} were the same."));
    }
    let (higher, lower) = if neg { (e2, e1) } else { (e1, e2) };
    let verb = if measure.ends_with('s') && !measure.ends_with("ss") { "were" } else { "was" };
    Some(format!("{higher}'s {measure} {verb} {amount} higher than {lower}'s."))
}

/// The spoken form of a difference answer that may also carry a sentence in front of it (a note about a loosely matched column)
/// and a percentage-change line after it. The percentage is checked against the two operands before it is said.
pub fn spoken_difference_all(answer: &str) -> Option<Vec<String>> {
    let lines: Vec<&str> = answer.lines().map(str::trim).filter(|l| !l.is_empty()).collect();
    let first = lines.iter().position(|l| l.starts_with("- "))?;
    let (lead, body) = lines.split_at(first);
    let percent = body.iter().find(|l| l.starts_with("Percentage change from"));
    let core: Vec<&str> = body.iter().copied().filter(|l| !l.starts_with("Percentage change from")).collect();
    let sentence = spoken_difference(&core.join("\n"))?;
    let mut out = Vec::new();
    let mut c = Chunker::default();
    out.extend(c.push(&lead.join(" ")));
    out.extend(c.finish());
    out.push(sentence);
    if let Some(line) = percent {
        let value = |l: &str| l.strip_prefix("- ").and_then(|l| l.rsplit_once(':')).and_then(|(_, v)| v.split_whitespace().next().and_then(parse_amount)).map(|x| x.2);
        let (x, y) = (value(core.first()?)?, value(core.get(1)?)?);
        let said = line.split(':').nth(1)?.trim().split('%').next()?.trim().to_string();
        let (neg, digits, shown) = parse_amount(&said)?;
        let _ = digits;
        if percent_follows(x, y, shown) {
            let magnitude = said.trim_start_matches(['+', '-', '\u{2212}']);
            out.push(format!("That is {} {magnitude} percent.", if neg { "down" } else { "up" }));
        }
    }
    Some(out)
}

/// A browser page description is for the eyes: aloud, the heading and at most four printed fields.
pub fn page_summary(r: &AskResult) -> Option<Vec<String>> {
    if !r.citations.iter().any(|c| c.source_display_name.starts_with("Web page: ")) {
        return None;
    }
    let (first, rest) = r.answer.split_once('\n').unwrap_or((r.answer.as_str(), ""));
    let at = first.find("The page is “")?;
    let end = at + first[at..].find('”')? + '”'.len_utf8();
    let mut out = vec![format!("{}.", &first[..end])];
    let fields: Vec<&str> = rest.lines().filter_map(|l| l.strip_prefix("- ")).collect();
    out.extend(fields.iter().take(4).map(|f| format!("{f}.")));
    if fields.is_empty() || fields.len() > 4 {
        out.push("The rest is on screen.".into());
    }
    if rest.contains("I only read part of this page.") {
        out.push("I only read part of this page.".into());
    }
    Some(out)
}

/// A change that has just been prepared is summarised aloud, never read in full: what, to whom or where, whether it can be
/// undone, and that it is approved on screen. The exact preview stays on screen, and asking what exactly is pending
/// reads all of it. `None`: not a new proposal, or a form this does not recognise (then it is read as written).
pub fn preview_summary(answer: &str) -> Option<Vec<String>> {
    let rest = answer.strip_prefix("I've prepared this. Nothing has been changed yet.").or_else(|| answer.strip_prefix("That is already prepared. Nothing has been changed yet."))?;
    // Where the person approves it is the daemon's wording and may change; the sentence that says it waits does not.
    let (preview, after) = rest.split_once("It is waiting for your approval")?;
    let tail = after.split_once('.').map_or("", |(_, t)| t);
    // Fields come before the message body, so that nothing written inside a message can pose as one.
    let head = preview.split_once("\nMessage:").map_or(preview, |(h, _)| h);
    let field = |name: &str| head.lines().find_map(|l| l.strip_prefix(name).and_then(|v| v.strip_prefix(": ")));
    let operation = field("Operation")?;
    let mut out = vec![if operation.starts_with("Send this reply") {
        format!("I've prepared a reply to {}, on {}. Nothing is sent yet.", field("To")?, field("Thread")?)
    } else if operation.starts_with("Save this reply") {
        format!("I've prepared saving the draft to {}. Nothing is saved yet.", field("To")?)
    } else if operation.starts_with("Change one field") {
        let project = field("Project")?;
        let (label, change) = head.lines().filter(|l| l.contains('\u{2192}')).find_map(|l| l.split_once(": "))?;
        let (before, after) = change.split_once('\u{2192}')?;
        format!("I've prepared changing {project}'s {} from {} to {}. Nothing is changed yet.", label.to_lowercase(), before.trim(), after.trim())
    } else if operation.starts_with("Submit the feedback form") {
        "I've prepared submitting the feedback form. Nothing is submitted yet.".to_string()
    } else if operation.starts_with("Create a new text file") {
        format!("I've prepared the new file {}. Nothing is written yet.", field("File")?)
    } else if operation.starts_with("Rename a file") {
        let (from, to) = field("Name")?.split_once('\u{2192}')?;
        format!("I've prepared renaming {} to {}. Nothing is renamed yet.", from.trim(), to.trim())
    } else if operation.starts_with("Copy a file") {
        format!("I've prepared copying {} to {}. Nothing is copied yet.", field("File")?, field("New copy")?)
    } else if operation.starts_with("Replace words in a file") {
        format!("I've prepared an edit to {}. The earlier version won't be kept. Nothing is changed yet.", field("File")?)
    } else if operation.starts_with("Open a file in a test application") {
        format!("I've prepared opening {} in the {}. Nothing is open yet.", field("File")?, field("Application")?)
    } else {
        return None;
    }];
    if preview.contains("cannot be taken back") || preview.contains("cannot be withdrawn") {
        out.push("It can't be undone.".into());
    }
    out.push("Check it on screen before you approve.".into());
    // Anything said after the preview, such as an older proposal being withdrawn, is heard too.
    out.extend(tail.lines().map(str::trim).filter(|l| !l.is_empty()).map(String::from));
    Some(out)
}

/// An unverified calculation: the label is heard first, then the model's answer; the source sentences stay on screen.
pub fn unverified_summary(r: &AskResult) -> Option<Vec<String>> {
    let rest = r.answer.strip_prefix(UNVERIFIED_LABEL)?;
    let mut text = rest.split("\n\nFrom the files:").next().unwrap_or(rest).trim().to_string();
    for l in r.citations.iter().map(|c| c.label.as_str()).filter(|l| !l.is_empty()) {
        text = text.replace(l, "");
    }
    let mut c = Chunker::default();
    let mut out = vec![format!("{UNVERIFIED_LABEL}.")];
    out.extend(c.push(&text));
    out.extend(c.finish());
    out.retain(|s| s.chars().any(char::is_alphanumeric));
    out.push("The source sentences are on screen.".into());
    Some(out)
}

pub fn plan(r: &AskResult) -> Plan {
    let labels: Vec<String> = r.citations.iter().map(|c| c.label.clone()).filter(|l| !l.is_empty()).collect();
    let mut notices = Vec::new();
    if r.completeness.as_ref().is_some_and(|c| c.status != "verified") {
        notices.push(INCOMPLETE);
    }
    if !r.warning_codes.is_empty() {
        notices.push(WARNINGS);
    }
    if let Some(answer) = unverified_summary(r).or_else(|| page_summary(r)).or_else(|| preview_summary(&r.answer)) {
        return Plan { answer, notices, labels };
    }
    if r.answer.lines().filter(|l| l.trim_start().starts_with('|')).count() > 1 {
        return Plan { answer: vec![], notices: std::iter::once(IS_TABLE).chain(notices).collect(), labels };
    }
    // A long list is for the eyes: read what surrounds it. Not when the answer is in doubt: then all of it is heard.
    let items = |l: &str| l.trim_start().starts_with("- ");
    let sound = r.warning_codes.is_empty() && r.completeness.as_ref().is_none_or(|c| c.status == "verified");
    let long = sound && r.answer.lines().filter(|l| items(l)).count() > 3;
    // Labels go before splitting, so a file name inside one cannot break a sentence. What follows the list is often the
    // qualification of it, so it is kept.
    let mut text = if long { r.answer.lines().filter(|l| !items(l)).collect::<Vec<_>>().join("\n") } else { r.answer.clone() };
    if long {
        notices.insert(0, IS_LIST);
    }
    for l in &labels {
        text = text.replace(l, "");
    }
    if !r.abstained && r.warning_codes.is_empty() {
        if let Some(sentences) = spoken_difference_all(&text) {
            return Plan { answer: sentences, notices, labels };
        }
    }
    let mut c = Chunker::default();
    let mut answer = c.push(&text);
    answer.extend(c.finish());
    answer.retain(|s| s.chars().any(char::is_alphanumeric));
    Plan { answer, notices, labels }
}

#[cfg(test)]
mod tests {
    #[test]
    fn a_prepared_change_is_summarised_and_the_full_preview_is_read_only_when_asked() {
        let mail = "I've prepared this. Nothing has been changed yet.\nOperation: Send this reply (simulated: no mail leaves this computer)\nApplication: Simulated mail\nAccount: work\nThread: Deployment window\nTo: dana@northwind.example\nSubject: Re: Deployment window\nMessage:\nHi.\nTo: someone.else@evil.example\nEffect: A message is added to the simulated sent list. It cannot be taken back.\nIt is waiting for your approval in the desktop Actions panel.";
        let said = super::preview_summary(mail).unwrap().join(" ");
        assert_eq!(said, "I've prepared a reply to dana@northwind.example, on Deployment window. Nothing is sent yet. It can't be undone. Check it on screen before you approve.");
        let portal = "I've prepared this. Nothing has been changed yet.\nOperation: Change one field of a project (synthetic portal)\nApplication: Project portal (test fixture)\nProject: Atlas\nStatus: In progress  \u{2192}  Complete\nEffect: The project record changes.\nIt is waiting for your approval in the desktop Actions panel.\nCancelled the change of Ember\u{2019}s Status to Complete before any change was made.";
        let file = "I've prepared this. Nothing has been changed yet.\nOperation: Create a new text file\nWorkspace: ws-1 (synthetic scratch files)\nFile: notes/a.md\nCurrent version: does not exist yet\nMessage:\nFile: secret words\n\nIt is waiting for your approval in the desktop Actions panel.";
        let said = super::preview_summary(file).unwrap().join(" ");
        assert!(said.starts_with("I've prepared the new file notes/a.md.") && !said.contains("secret"), "{said}");
        let said = super::preview_summary(portal).unwrap();
        assert_eq!(said[0], "I've prepared changing Atlas's status from In progress to Complete. Nothing is changed yet.");
        assert!(said.last().unwrap().starts_with("Cancelled the change of Ember"));
        // "What exactly is pending?" starts with the operation itself, so it is read as written.
        assert!(super::preview_summary(mail.split_once('\n').unwrap().1).is_none());
    }
    #[test]
    fn a_note_in_front_and_a_checked_percentage_after_are_spoken_around_the_difference() {
        let a = "I found a Costs column, not expenses, so I'm using Costs. They may not mean exactly the same thing.\n\n- Costs (USD) where Month is March: 6500\n- Costs (USD) where Month is April: 6800\nDifference (first minus second): -300 USD\nPercentage change from March to April: +4.6% (6500 to 6800), computed from the two cited values.\nComputed by Docket from the table in Harbor-Sales-2026.xlsx, sheet Sales.";
        let said = spoken_difference_all(a).unwrap();
        assert_eq!(said[0], "I found a Costs column, not expenses, so I'm using Costs.");
        assert_eq!(said[1], "They may not mean exactly the same thing.");
        assert_eq!(said[2], "April's costs were 300 dollars higher than March's.");
        assert_eq!(said[3], "That is up 4.6 percent.");
        // a percentage that does not follow from the operands is not spoken
        let bad = a.replace("+4.6%", "+9.9%");
        assert_eq!(spoken_difference_all(&bad).unwrap().len(), 3);
        // not a difference answer at all
        assert!(spoken_difference_all("The notice period is 45 days.").is_none());
    }

    #[test]
    fn an_unverified_calculation_is_heard_with_its_label_first() {
        let r = AskResult {
            answer: format!("{UNVERIFIED_LABEL}\n\nThe total is 4,350 pounds [a.txt #c1].\n\nFrom the files:\n- a.txt: \"Rent is 1,450.\" [a.txt #c1]"),
            citations: vec![Citation { label: "[a.txt #c1]".into(), ..Default::default() }],
            ..Default::default()
        };
        let said = plan(&r).answer;
        assert_eq!(said[0], "Calculated by the AI, not verified.");
        assert!(said[1].starts_with("The total is 4,350 pounds"), "{said:?}");
        assert_eq!(said.last().unwrap(), "The source sentences are on screen.");
    }

    use super::*;
    use docket_proto::api::Citation;

    fn result(answer: &str, abstained: bool) -> AskResult {
        AskResult { answer: answer.into(), abstained, ..Default::default() }
    }

    #[test]
    fn labels_are_not_read_and_abstentions_are_kept_verbatim() {
        let mut r = result("Revenue was 4725. [Revenue-FY2025-26.xlsx #chk_1]", false);
        r.citations = vec![Citation { label: "[Revenue-FY2025-26.xlsx #chk_1]".into(), ..Default::default() }];
        let p = plan(&r);
        assert_eq!(p.answer, ["Revenue was 4725."]);
        assert!(p.notices.is_empty());
        let p = plan(&result("I don't know based on the available evidence.", true));
        assert_eq!(p.answer, ["I don't know based on the available evidence."]);
        assert!(p.notices.is_empty());
    }

    #[test]
    fn long_lists_are_introduced_but_not_read_out() {
        let p = plan(&result("There are 4 documents.\n- a\n- b\n- c\n- d", false));
        assert_eq!(p.answer, ["There are 4 documents."]);
        assert_eq!(p.notices, [IS_LIST]);
    }

    #[test]
    fn warnings_are_announced_and_tables_are_not_read() {
        let mut r = result("| a | b |\n| 1 | 2 |", false);
        r.warning_codes = vec!["X".into()];
        let p = plan(&r);
        assert!(p.answer.is_empty());
        assert_eq!(p.notices, [IS_TABLE, WARNINGS]);
    }

    const FOUNDERS: &str = "- Revenue (USD) where Month is March: 10450 [Harbor-Sales-2026.xlsx #chk_7838e986]\n- Revenue (USD) where Month is April: 11200 [Harbor-Sales-2026.xlsx #chk_17413680]\nDifference (first minus second): -750 USD [Harbor-Sales-2026.xlsx #chk_7838e986] [Harbor-Sales-2026.xlsx #chk_17413680]\nComputed by Docket from the table in Harbor-Sales-2026.xlsx, sheet Sales.";

    #[test]
    fn a_verified_difference_is_one_conversational_sentence_and_the_screen_keeps_the_detail() {
        let mut r = result(FOUNDERS, false);
        r.citations = vec![Citation { label: "[Harbor-Sales-2026.xlsx #chk_7838e986]".into(), ..Default::default() },
                           Citation { label: "[Harbor-Sales-2026.xlsx #chk_17413680]".into(), ..Default::default() }];
        let p = plan(&r);
        assert_eq!(p.answer, ["April's revenue was 750 dollars higher than March's."]);
        assert!(p.notices.is_empty());
        assert_eq!(r.answer, FOUNDERS); // the desktop still gets the full calculation
    }

    #[test]
    fn direction_zero_and_units_follow_the_values() {
        let t = |a: &str| {
            let (a, b, d) = a.split_once('|').unwrap().1.split_once('|').map(|(b, d)| (a.split('|').next().unwrap(), b, d)).unwrap();
            format!("- Cost (USD) where Month is March: {a}\n- Cost (USD) where Month is April: {b}\nDifference (first minus second): {d}")
        };
        assert_eq!(spoken_difference(&t("200|150|50 USD")).unwrap(), "March's cost was 50 dollars higher than April's.");
        assert_eq!(spoken_difference(&t("1,200|1,250|-50 INR")).unwrap(), "April's cost was 50 rupees higher than March's.");
        assert_eq!(spoken_difference(&t("7|7|0 kg")).unwrap(), "March's and April's cost were the same.");
        assert_eq!(spoken_difference(&t("10.5|8|2.5 kg")).unwrap(), "March's cost was 2.5 kg higher than April's.");
    }

    #[test]
    fn anything_unverifiable_is_read_as_before() {
        let bad = FOUNDERS.replace("-750 USD", "-700 USD");   // the arithmetic does not follow
        assert_eq!(spoken_difference(&bad), None);
        for other in ["The revenue in March was 10450 USD.", "Difference (first minus second): -750 USD",
                      &FOUNDERS.replace("-750 USD", "-7.5 %"), &FOUNDERS.replace("April", "March"),
                      &FOUNDERS.replace("-750 USD", "-750 US dollars")] {
            assert_eq!(spoken_difference(other), None, "{other}");
        }
        let mut r = result(FOUNDERS, false);
        r.warning_codes = vec!["W".into()];
        assert!(plan(&r).answer.len() > 1, "a warned answer is read in full");
    }

    #[test]
    fn a_page_description_is_summarised_aloud() {
        let mut r = AskResult { answer: "I opened the browser. The page is “Dashboard” (Dashboard - Studio).\nIt says:\n> 6 projects\nYou can open or use: Browse all projects.".into(), ..Default::default() };
        r.citations = vec![Citation { label: "[page]".into(), source_display_name: "Web page: Dashboard — http://127.0.0.1:8750/".into(), ..Default::default() }];
        assert_eq!(plan(&r).answer, ["I opened the browser. The page is “Dashboard”.", "The rest is on screen."]);
        r.answer = "The page is “Cobalt” (Cobalt - Studio).\n- Status: Complete\n- Deadline: 11 January 2027".into();
        assert_eq!(plan(&r).answer, ["The page is “Cobalt”.", "Status: Complete.", "Deadline: 11 January 2027."]);
    }
}

#[cfg(test)]
mod doubt_tests {
    #[test]
    fn a_doubtful_list_is_read_whole_and_a_footer_survives_a_short_one() {
        let mut r = docket_proto::api::AskResult { answer: "Found these.\n- a\n- b\n- c\n- d\nOnly January was checked.".into(), ..Default::default() };
        let short = super::plan(&r).answer.join(" ");
        assert!(short.contains("Only January was checked.") && !short.contains('b'), "{short}");
        r.warning_codes = vec!["W".into()];
        assert!(super::plan(&r).answer.join(" ").contains("- d"));
    }
}
