"""Line-protocol sidecar for the Rust runtime: one JSON request per stdin line, one JSON reply per stdout line.
{"op":"tts","text":...,"labels":[...]} -> {"spoken":str|null,"issues":[...]}   spoken is null when verification fails (fail closed)
{"op":"stt","text":...,"alternative"?,"words"?,"vocabulary"?} -> {"original","text","corrections","flags","risks","alternative",...}"""
import json, pathlib, re, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from speech_norm import normalize, verify
from stt_correct import correct
from assess import assess, items as material_items
from suggest import suggest
from speech_compose import compose
from spoken_clean import spoken_clean, sources_phrase, asks_for_names


# Internal identifiers are never words. The model sometimes writes them outside the engine's exact labels.
_CHUNK = r"[\w .()-]*?\.\w{2,5} #chk_[0-9a-f]+"
_CITATION = re.compile(rf"\s*[\[(](?:\s*(?:citations?|sources?)\s*:)?(?:\s*[\[(]?\s*{_CHUNK}[\])]?\s*[;,]?(?:\s*(?:citations?|sources?)\s*:)?)+\s*[\])]?"
                       rf"|\s*#chk_[0-9a-f]+", re.I)


def plain(t: str) -> str:
    """Drop Markdown decoration and citation identifiers without touching words, signs or figures."""
    t = _CITATION.sub("", t)
    t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"^\s*(?:#{1,6}\s+|[*•]\s+|-\s+(?=[A-Za-z])|\d{1,2}[.)]\s+(?=[A-Z]))", "", t)
    return t.replace("**", "").replace("__", "").replace("`", "").replace("*", "").strip()


_PROVENANCE = re.compile(r"(?:^|(?<=[.!?])\s+)Computed by Docket\b[^\n]*?(?:\.(?=\s|$)|$)", re.I)
_PATH_SENTENCE = re.compile(r"(?:^|(?<=[.!?])\s+)See\s+(?:/|~/|[A-Za-z]:\\)\S+(?:\s+for [a-z ]+)?\.?", re.I)
_INTERNAL = re.compile(r"\bchunk\s+(?:chk_\w+|id\b)\s*|\bchk_[0-9a-f]+\b|\b(?:evidence_store|chunk_id|source_id|doc_id|request_id|task_id|abstention_reason|warning_codes)\b")
_FAILURE = re.compile(r"^\s*(?:error|exception|traceback)\b|validation (?:failed|error)|not in evidence", re.I)


_URL = r"(?:https?://|www\.)[^\s)\]]+|\b[\w-]+(?:\.[\w-]+)*\.(?:com|org|net|in|gov|edu|io|co|uk|ai)(?:/[^\s)\]]*)?"
_SOURCE_LEAD = re.compile(rf"(?:(?<=[.!?])\s+|^)(?:Sources?|Read more(?: at)?|More (?:at|info(?:rmation)? at)|Via|Link)\s*:?\s*(?:(?:{_URL})(?:\s*(?:,|and|;)?\s*)?)+\.?", re.I)


def _web(text: str) -> tuple[str, bool]:
    """Links and numbered source markers are for the screen. Returns the text without them and whether a link was removed."""
    found = bool(re.search(_URL, text)) or bool(re.search(r"\[\d{1,2}\]", text))
    text = re.sub(r"\[\d{1,2}\]", "", text)
    text = _SOURCE_LEAD.sub("", text)
    text = re.sub(rf"\b(According to|Per|From|Via|Source:)\s+(?:{_URL})", lambda m: "According to a web source" if m[1].lower() in ("according to", "per", "from") else "", text, flags=re.I)
    text = re.sub(rf"\s*\((?:{_URL})\)", "", text)
    text = re.sub(_URL, "the link on your screen", text)
    text = re.sub(r"\s*\((?:retrieved|found|taken) from the web\)", "", text, flags=re.I)
    text = re.sub(r"\s*<[^<>\s]+@[^<>\s]+>", "", text)  # a name is read, not the address beside it
    text = re.sub(r"\.{2,}(?!\.)", ".", re.sub(r"\s+([,.;:])", r"\1", re.sub(r"\s{2,}", " ", text))).strip(" ,;")
    return text, found


def tidy(text: str) -> str | None:
    """What is never read aloud however it arrives: provenance footers, bare file paths, internal identifiers, raw failure text.
    Returns None when the text is a failure message (the caller says something plain instead; the screen has the detail)."""
    if _FAILURE.search(text):
        return None
    text, web = _web(text)
    if web and text and "on your screen" not in text:
        text = text.rstrip() + (" " if text.endswith((".", "!", "?")) else ". ") + "The sources are on your screen."
    text = _PROVENANCE.sub("", text)
    text = _PATH_SENTENCE.sub("", text)
    return re.sub(r"\s{2,}", " ", _INTERNAL.sub("", text)).strip()


def handle(req: dict) -> dict:
    if req["op"] == "stt":
        out = correct(req["text"])
        alt = req.get("alternative")
        other = correct(alt)["text"] if alt else None
        a = assess(out["text"], other, req.get("words"), req.get("vocabulary") or [])
        out.update(risks=a["risks"], alternative=other if a["heard"] or a["other"] else None, heard_items=a["heard"], other_items=a["other"])
        return out
    if req["op"] == "sources":
        return {"phrase": sources_phrase(req.get("names") or []), "asked": asks_for_names(req.get("question", ""))}
    if req["op"] == "suggest":
        return {"suggestion": suggest(req.get("level", "low"), req.get("question", ""), req.get("history") or [], req.get("answer", ""),
                                      req.get("citations") or [], req.get("offered") or [])}
    if req["op"] == "compose":
        return {"sentences": compose(req.get("question", ""), req.get("answer", ""), bool(req.get("abstained")), req.get("citations"),
                                     warned=bool(req.get("warned")))}
    if req["op"] == "material":
        # does this transcript carry something that would change an answer if misheard?
        return {"material": bool(material_items(req["text"], req.get("vocabulary") or []))}
    text = req["text"]
    # Citation labels are shown on screen, not read out. Only the exact labels the engine returned are removed.
    for label in req.get("labels", []):
        text = text.replace(label, "")
    cleaned = tidy(plain(text))
    if cleaned is None:
        return {"spoken": "Something went wrong while checking that. The details are on your screen.", "issues": []}
    src = re.sub(r"\s+([.,;:!?])", r"\1", cleaned)
    src = spoken_clean(src, keep_names=bool(req.get("keep_names")))
    if not re.search(r"\w", src):
        return {"spoken": "", "issues": []}
    spoken, ledger = normalize(src)
    issues = verify(src, spoken, ledger)
    return {"spoken": None if issues else spoken, "issues": issues}


if __name__ == "__main__":
    for line in sys.stdin:
        try:
            out = handle(json.loads(line))
        except Exception as e:  # fail closed, keep serving
            out = {"spoken": None, "issues": [f"normalizer error: {type(e).__name__}"]}
        print(json.dumps(out, ensure_ascii=False), flush=True)
