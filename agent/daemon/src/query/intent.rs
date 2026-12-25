//! What kind of answering a question asks for, read from its wording without a model call. Mirrors
//! `intelligence/query/classifier.py` (`HeuristicQueryClassifier`).

use super::publish::text::{is_match, re};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Intent {
    /// One retrieval pass can answer it.
    Lookup,
    /// It asks to gather and relate several pieces of evidence (comparison, change over time, cause, impact,
    /// enumeration, breadth). Python sends such a question to its investigation agent; this build has none.
    Investigation,
}

pub fn classify(question: &str) -> Intent {
    let investigative = re!(concat!(
        r"(?i)\bcompare\b|\bcomparison\b|\bdifferences? between\b|\bversus\b|\bvs\.?\b",
        r"|\bwhich (?:is|are) (?:better|worse|more|less|preferred|recommended)\b",
        r"|\bhistory of\b|\bevolv(?:ed|ing|e)\b|\bchanged? over time\b|\bover the years\b|\btimeline of\b",
        r"|\bwhy did\b|\bwhy does\b|\bwhy is\b|\bwhat led to\b|\bwhat caused\b|\broot cause\b",
        r"|\bimpact of\b|\beffect(?:s)? of\b|\bhow does .+ affect\b|\brelationship between\b",
        r"|\btrace\b|\bdownstream of\b|\ball instances of\b|\bevery time\b|\beach place where\b|\blist all\b",
        r"|\bacross\b|\bthroughout\b|\bin every document\b|\bwhich sources\b",
        r"|\bdiffers? from\b|^is\s+.+?\s+or\s+.+?\s+(?:better|worse|cheaper|longer|shorter|higher|lower|preferable)\b",
        r"|\bwhich\s+(?:\w+\s+){0,3}(?:more|less|better|worse|longer|shorter|higher|lower)\b[^,:]*[,:].+\bor\b",
        r"|\bwhat are all\b|\b(?:list|give me|show me)\s+(?:all|every)\b",
    ));
    // one quantity measured between or across two points, or a named law: a single fact, not a comparison
    let single_quantity = re!(concat!(
        r"(?i)\b(?:potential|temperature|pressure|phase|voltage|energy|concentration|density|ph|emf|current|field",
        r"|force|charge|resistance|capacitance)\s+difference between\b",
        r"|\brelationship between\b.{0,100}\baccording to\b.{0,60}\blaw\b",
        r"|\b(?:potential|temperature|pressure|phase|voltage|energy|concentration|density|ph|emf|current|field",
        r"|force|charge|resistance|capacitance|difference)\s+across\b",
    ));
    if is_match(investigative, question) && !is_match(single_quantity, question) {
        Intent::Investigation
    } else {
        Intent::Lookup
    }
}
