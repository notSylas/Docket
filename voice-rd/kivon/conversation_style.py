"""How long and what kind of reply general conversation calls for. The reply itself is always the model's."""
import re

_SIMPLER = re.compile(r"\bsimpl(?:e|er|est|ify|ified)\b|\bplain (?:words|language|english)\b|\beasier\b|\blayman|like i(?:'m| am) (?:five|\d+)", re.I)
_DETAIL = re.compile(r"\bdetail(?:ed|s)?\b|\bin (?:depth|full)\b|\bthorough(?:ly)?\b|\bhistory of\b|\bhow .{0,60}\bevolved?\b|\belaborate\b|\bwalk me through\b|\blong(?:er)? (?:answer|explanation)\b", re.I)
_MORE = re.compile(r"^\W*(?:(?:and|so|okay|ok)\W+)*(?:please\W+)?(?:continue|go on|carry on|keep going|tell me more|more on that|what else)\W*$", re.I)
_CORRECTION = re.compile(r"\bi (?:asked|meant|said|was asking|wanted)\b|\bthat(?:'s| is) not what\b|\bnot what i\b|^\W*no\b", re.I)

# (instruction, output budget in tokens)
STYLES = {
    "brief": ("Answer directly and completely, usually in two to five sentences. Use an example when one is asked for.", 400),
    "detailed": ("The user wants a thorough answer. Explain it properly in three to five short paragraphs, with the main stages, reasons and examples.", 1100),
    "simpler": ("The user wants your earlier explanation again in simpler words. Give the simpler explanation now, in full, in everyday language with "
                "one concrete example. Do not merely promise to be simpler.", 500),
    "more": ("Continue from where your previous answer stopped, adding new material. Do not repeat it.", 900),
    "correction": ("The user is correcting you. Answer what they actually wanted, now and in full. At most a few words of apology.", 700),
}


def style(said: str) -> str:
    if _SIMPLER.search(said):
        return "simpler"
    if _MORE.match(said):
        return "more"
    if _DETAIL.search(said):
        return "detailed"
    return "correction" if _CORRECTION.search(said) else "brief"


def unclear(said: str, has_history: bool) -> str | None:
    """A lone unexplained word in the middle of a conversation is more often a mishearing than a request: ask, don't lecture."""
    found = re.findall(r"[A-Za-z']+", said)
    known = {"continue", "simpler", "more", "why", "how", "example", "thanks", "hello", "hi", "hey", "okay", "ok", "yes", "no", "sure", "again", "explain", "summarise", "summarize", "shorter", "longer", "bye"}
    if has_history and len(found) == 1 and found[0].lower() not in known:
        return f"I heard “{found[0]}”. What would you like to know about it, or did you mean something else?"
    return None
