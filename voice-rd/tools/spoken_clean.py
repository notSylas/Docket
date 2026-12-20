"""What a person would not say aloud, removed or put in words, before text is read out.

The desktop keeps the complete answer. Speech drops file names and extensions, sheet and row references, internal
identifiers, links and paths, and names a source the way a person would ("the Supplier Agreement"). It never touches a
figure, a sign, a date, a unit or a qualification: those pass through to the number normalizer unchanged, which then
verifies them against this text. Deterministic; no model."""
from __future__ import annotations
import re

_EXT = r"(?:xlsx|xlsm|xls|csv|tsv|pdf|docx|doc|pptx|ppt|txt|md|html?|eml|json|xml|png|jpe?g)"
# "Staff Handbook.pdf" (capitalised words may contain spaces) or "Harbor-Sales-2026.xlsx"; a leading "the" is absorbed.
_FILE = re.compile(rf"(?:\bthe\s+)?(?-i:(?:\b[A-Z][\w&'-]*\s+){{0,4}})[\w&'()-]+\.{_EXT}\b", re.I)
_URL = re.compile(r"\b(?:https?://|www\.)\S+", re.I)
_PATH = re.compile(r"(?<![\w.])(?:~|/(?:home|usr|var|tmp|mnt|opt|etc|Users)|[A-Za-z]:\\)[\w./\\~ -]*[\w/\\]")
_ID = re.compile(r"\b(?:doc|ev|src|chk|imp|task)_[0-9a-f]{6,}\b|#chk_[0-9a-f]+", re.I)
_SHEET = re.compile(r",?\s*\(?\b(?:on\s+)?(?:the\s+)?(?:sheet|tab|worksheet)\s+[\w ]{1,30}?\)?(?=[.,;:!?]|$|\s+(?:and|where|in|for)\b)", re.I)
_ROWS = re.compile(r",?\s*\(?\brows?\s+\d+(?:\s*(?:,|and|to|-)\s*\d+)*\)?", re.I)
_CONSTANT = re.compile(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b")
_CALL = re.compile(r"\b\w+(?:\.\w+)*\(\)")
# A sentence that is only provenance for the screen.
_PROVENANCE = re.compile(r"^\s*(?:computed by docket\b|source[s]?\s*:|citations?\s*:|derived from\b|evidence\s*:|based on the table in\b)", re.I)
_ARTICLE_NOUN = ("agreement", "handbook", "report", "memo", "policy", "contract", "invoice", "statement", "plan", "summary", "letter",
                 "proposal", "guide", "manual", "schedule", "minutes", "notes", "brief", "terms")
_SHEETS = {"xlsx", "xlsm", "xls", "csv", "tsv"}
_CURRENCY = {"USD": "dollars", "EUR": "euros", "GBP": "pounds", "INR": "rupees"}
_NOISE = {"final", "copy", "draft", "v1", "v2", "v3", "new", "old", "export"}


def source_phrase(file_name: str, *, with_extension_word: bool = True) -> str:
    """"Harbor-Sales-2026.xlsx" -> "the Harbor Sales spreadsheet"; "Supplier-Agreement.docx" -> "the Supplier Agreement"."""
    stem, _, ext = file_name.rpartition(".")
    if not stem:
        stem, ext = file_name, ""
    words = [w for w in re.split(r"[-_\s]+", stem) if w and not re.fullmatch(r"(?:19|20)\d\d|fy\d{2,4}|q[1-4]|\d+", w, re.I) and w.lower() not in _NOISE]
    words = words or [w for w in re.split(r"[-_\s]+", stem) if w]
    name = " ".join(words)
    ext = ext.lower()
    if with_extension_word and words and words[-1].lower() not in _ARTICLE_NOUN:
        name += " spreadsheet" if ext in _SHEETS else " presentation" if ext in ("pptx", "ppt") else " document"
    return f"the {name}"


def sources_phrase(file_names: list[str]) -> str:
    names = list(dict.fromkeys(source_phrase(n) for n in file_names))
    if len(names) <= 1:
        return names[0] if names else ""
    return ", ".join(names[:-1]) + f" and {names[-1]}"


_LEADING = {"see", "check", "open", "read", "in", "from", "this", "that", "per", "using", "use", "show", "find", "per", "also", "and", "or",
            "but", "if", "so", "it", "its", "also", "by", "on", "at", "for", "with", "according", "based", "refer", "look"}


def _say_file(m: re.Match) -> str:
    """A capitalised word before a file name belongs to the sentence, not to the name."""
    words = m[0].split()
    keep = []
    while len(words) > 1 and words[0].lower().strip(",.") in _LEADING | {"the"} | ({"a", "an"}):
        keep.append(words.pop(0))
    lead = " ".join(w for w in keep if w.lower() != "the")
    phrase = source_phrase(" ".join(words))
    return f"{lead} {phrase}".strip()


def spoken_clean(text: str, *, keep_names: bool = False) -> str:
    """One sentence in, the same sentence as it should be spoken out ("" when it exists only for the screen)."""
    if _PROVENANCE.match(text):
        return ""
    t = _ID.sub("", text)
    t = _URL.sub("a link, which is on your screen", t)
    t = _PATH.sub("a file on your computer", t)
    if keep_names:   # the user asked which file: the name, never its extension spelled out
        t = _FILE.sub(lambda m: re.sub(rf"\.{_EXT}$", "", re.sub(r"[-_]+", " ", m[0]), flags=re.I), t)
    else:
        t = _FILE.sub(_say_file, t)
        t = re.sub(r"\b(the\s+)(?=the\s)", "", t, flags=re.I)
    t = _SHEET.sub("", t)
    t = re.sub(r"(\d)\s*(USD|EUR|GBP|INR)\b", lambda m: f"{m[1]} {_CURRENCY[m[2]]}", t)
    t = re.sub(r"\s*\((?:USD|EUR|GBP|INR)\)", lambda m: " (in " + _CURRENCY[m[0].strip(" ()")] + ")", t)
    t = _ROWS.sub("", t)
    t = _CONSTANT.sub("", t)
    t = _CALL.sub("", t)
    t = re.sub(r"\(\s*\)|\[\s*\]", "", t)
    t = re.sub(r"\s+([.,;:!?])", r"\1", t)
    t = re.sub(r"([,;:])\s*([.!?])", r"\2", t)
    return re.sub(r"\s{2,}", " ", t).strip(" ,;:")


def asks_for_names(question: str) -> bool:
    """The user wants to know which file or where it came from."""
    return bool(re.search(r"\b(?:which|what)\s+(?:file|document|source|spreadsheet|sheet|pdf)\b|\bwhere (?:is|was|did)\b.*\b(?:from|come|found)\b|"
                          r"\bfile ?names?\b|\bwhich\s+(?:one|report)\b|\bsource of\b|\bwhat.s the source\b", question, re.I))
