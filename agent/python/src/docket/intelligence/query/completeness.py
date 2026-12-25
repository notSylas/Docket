"""Answer-level completeness check for explicit multi-document questions.

Required-document coverage (`QueryService._represent_groups`) proves every selected document is in the context the
model saw. It does not prove the ANSWER used each one: a model can cite both documents and still leave out one
document's figure. This module is the deterministic, conservative second half.

For each required document it derives, from that document's own evidence only, the "question-relevant facts":

- every content term of the question (stop-words and question-framing words removed, light stemming) is mapped to
  the sentence(s) of the document that match it best (most question terms, then fewest unrelated words);
- a sentence is eligible only when it carries checkable content: a number (thousands separators, decimals, percent,
  currency, dates, word numbers, "3.2 million") or, for prose, at least two question terms plus a distinctive
  content word. Terms matching no eligible sentence create no obligation.

A term's obligation is satisfied when the answer states a checkable token of ANY of its best sentences (so a tie with
an unrelated sentence can never force an omission verdict). A number that two required documents share must be
stated in an answer segment that cites the document it belongs to; a number unique to one document counts wherever
it appears. A citation on its own is never proof.

Status per document: "incomplete" only with deterministic evidence of omission (an obligation whose tokens are all
absent from the answer); "unverified" when no relevant fact could be identified; else "complete". Nothing here
writes, infers or adds text: the repair instruction only quotes evidence sentences.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from docket.intelligence.query.citations import CITATION_TAG_RE

# --- vocabulary --------------------------------------------------------------------------------------------------

_STOP = frozenset("""a an the and or but if then than that this these those of in on at to for from by with without
into onto over under about as is are was were be been being am do does did done doing has have had having it its
itself they them their theirs he she his her we us our you your i me my not no nor so such can could may might must
shall should will would what which who whom whose when where why how there here also any all both each every either
neither other another some more most less least much many few very just only own same too s t""".split())

# question-framing words: they describe the task, not a fact to look for in a document
_FRAMING = frozenset("""compare compared comparing comparison contrast difference differ differs different differently
versus vs between among across which one two three document documents file files agreement agreements contract
contracts report reports text paper papers higher lower highest lowest larger smaller greater bigger better worse
longer shorter earlier later latest earliest first second third respectively state states stated say says said tell
list give given show shows describe describes explain summarize summary please answer question according mention
mentioned provide provides include includes included identify specify specified per""".split())

_UNITS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
          "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
          "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
_SCALES = {"hundred": 100, "thousand": 1_000, "million": 1_000_000, "billion": 1_000_000_000}
_SUFFIX_SCALE = {"k": 1_000, "thousand": 1_000, "m": 1_000_000, "mm": 1_000_000, "million": 1_000_000,
                 "bn": 1_000_000_000, "b": 1_000_000_000, "billion": 1_000_000_000}

_WORD = re.compile(r"[A-Za-z][A-Za-z'-]*")
_NUM = re.compile(r"(?<![\w.])(\d{1,2}(?:,\d{2})+,\d{3}(?:\.\d+)?|\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?:\s*(k|mm|m|bn|b|thousand|million|billion)\b)?",
                  re.IGNORECASE)
_SENT_SPLIT = re.compile(r"(?<=[.!?;])\s+(?=[A-Z0-9\[(\"'])|\n+")
_SEGMENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\[(\"'*-])|\n+")
_MAX_QUOTE = 320
_MAX_TERMS = 24


def _stem(w: str) -> str:
    w = w.lower().strip("'-")
    if w.endswith("'s"):
        w = w[:-2]
    for suf, rep in (("ies", "y"), ("sses", "ss"), ("ing", ""), ("edly", ""), ("ed", ""), ("ly", ""), ("es", ""), ("s", "")):
        if w.endswith(suf) and len(w) - len(suf) + len(rep) >= 3:
            if suf == "s" and w.endswith(("ss", "us", "is")):
                continue
            if suf == "es" and not w[:-2].endswith(("s", "x", "z", "ch", "sh")):
                continue
            return w[: len(w) - len(suf)] + rep
    return w


def _content_stems(text: str) -> set[str]:
    out: set[str] = set()
    for m in _WORD.finditer(text):
        w = m.group(0).lower()
        if w in _STOP or w in _FRAMING or w in _UNITS or w in _TENS or w in _SCALES or len(w) < 3:
            continue
        out.add(_stem(w))
    return out


def _fmt(value: float) -> str:
    if value == int(value):
        return str(int(value))
    return f"{value:.6f}".rstrip("0").rstrip(".")


def _number_tokens(text: str, *, answer_side: bool) -> set[str]:
    """Normalised numeric tokens of `text`: digits (thousands separators removed, trailing zeros trimmed), scaled
    forms ("3.2 million" gives 3.2 and 3200000), and word numbers ("sixty" gives 60). A bare "one" is ignored in
    evidence (a pronoun far more often than a figure) and accepted in an answer."""
    toks: set[str] = set()
    for m in _NUM.finditer(text):
        raw = m.group(1).replace(",", "")
        try:
            val = float(raw)
        except ValueError:
            continue
        toks.add(_fmt(val))
        suf = (m.group(2) or "").lower()
        if suf in _SUFFIX_SCALE:
            toks.add(_fmt(val * _SUFFIX_SCALE[suf]))
    words = [w.lower() for w in re.findall(r"[A-Za-z]+", text)]
    i = 0
    while i < len(words):
        total, cur, used, j = 0, 0, False, i
        while j < len(words):
            w = words[j]
            if w in _UNITS:
                cur += _UNITS[w]
            elif w in _TENS:
                cur += _TENS[w]
            elif w == "hundred" and (cur or used):
                cur = (cur or 1) * 100
            elif w in ("thousand", "million", "billion") and (cur or used):
                total += (cur or 1) * _SCALES[w]
                cur = 0
            elif w == "and" and used and j + 1 < len(words) and (words[j + 1] in _UNITS or words[j + 1] in _TENS):
                j += 1
                continue
            else:
                break
            used = True
            j += 1
        if used:
            val = total + cur
            if not (j - i == 1 and words[i] == "one" and not answer_side):
                toks.add(str(val))
            i = j
        else:
            i += 1
    return toks


# --- report types ------------------------------------------------------------------------------------------------

@dataclass
class _Obligation:
    sentences: list[str]
    tokens: list[set[str]]          # per sentence checkable number tokens ("" prose sentences have an empty set)
    stems: list[set[str]]           # per sentence distinctive content stems (used for prose sentences only)


@dataclass
class DocumentCompleteness:
    name: str
    status: str                      # "complete" | "incomplete" | "unverified"
    missing: list[str] = field(default_factory=list)   # evidence sentences (quoted from evidence), never shown


@dataclass
class CompletenessReport:
    status: str                      # "verified" | "incomplete" | "unverified"
    documents: list[DocumentCompleteness]

    @property
    def incomplete(self) -> bool:
        return self.status == "incomplete"

    def metadata(self) -> dict:
        return {"status": self.status, "documents": [{"name": d.name, "status": d.status} for d in self.documents]}

    def weight(self) -> int:
        return sum(len(d.missing) for d in self.documents)


# --- core --------------------------------------------------------------------------------------------------------

def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT_SPLIT.split(text) if s and s.strip()]


def _question_terms(question: str) -> list[str]:
    seen: list[str] = []
    for st in sorted(_content_stems(question)):
        if st not in seen:
            seen.append(st)
    return seen[:_MAX_TERMS]


_CAPTION = re.compile(r"^\W*(?:table|figure|fig\.|chart|appendix|exhibit|source|note|notes|page)\s*[\dA-Z]{0,4}\s*[:.\-\u2013)]", re.I)
_HEADING_MARK = re.compile(r"^\s*(?:#{1,6}\s|\*\*[^*]+\*\*\s*$)")


def _is_caption_or_header(sentence: str) -> bool:
    """A table caption, a heading or a table row fragment is not a statement the answer owes the reader: it names what follows."""
    s = sentence.strip()
    if _CAPTION.match(s) or _HEADING_MARK.match(s):
        return True
    if s.startswith("|"):  # a table line none of whose cells is a figure is the column heading, not a fact
        cells = [c.strip().strip("*") for c in s.strip("|").split("|")]
        residue = [re.sub(r"(?i)\b(?:19|20)\d{2}(?:/\d{2})?\b|\b[qh][1-4]\b|\bfy\s?\d{2,4}\b", "", c) for c in cells]
        return not any(re.search(r"\d", c) for c in residue)
    words = re.findall(r"[A-Za-z0-9'-]+", s)
    return len(words) <= 12 and not re.search(r"[.!?]\s*$", s) and not any(ch.isdigit() for ch in s) and s[:1].isupper() and not re.search(r"\b(?:is|are|was|were|has|have|had|will|shall|must|may)\b", s, re.I)


_REFERENCE = re.compile(r"(?i)\b(?:table|figure|fig\.|section|page|pages|chart|appendix|note)\s+[A-Z]?\d+(?:[.-]\d+)*\b")
_DATELIKE = re.compile(r"(?i)\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(?:\d{1,2},?\s+)?(?:19|20)\d{2}\b|\b(?:published|dated|issued|effective|released|supersedes?)\b")


_MONTHS = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_DATE_SPAN = re.compile(
    rf"(?i)\b\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTHS}\.?,?\s+(?:19|20)\d{{2}}\b|\b{_MONTHS}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+(?:19|20)\d{{2}}\b|"
    rf"\b{_MONTHS}\.?\s+(?:19|20)\d{{2}}\b|\b(?:19|20)\d{{2}}/\d{{2,4}}\b|\b(?:19|20)\d{{2}}-\d{{2}}-\d{{2}}\b")
_ASKS_DATE = re.compile(r"(?i)\b(?:when|what\s+date|which\s+date|on\s+what\s+date|what\s+day|which\s+day|how\s+many\s+days|deadline|due|dated?|approved|published|effective|issued)\b")


def _non_year(tokens: set[str]) -> set[str]:
    """A bare year is a locator ("published in 2024"), not a fact the answer owes; the other numeric tokens stay."""
    return {t for t in tokens if not (len(t) == 4 and t.isdigit() and 1900 <= int(t) <= 2100)}


_AGGREGATE_ROW = re.compile(r"(?i)^\s*\|?\s*\**\s*(?:grand\s+total|sub-?total|total|overall)\b")
_ASKS_AGGREGATE = re.compile(r"(?i)\b(?:total|totals|sub-?total|overall|aggregate|combined|altogether|in all|sum|entire|whole)\b")


def _obligations(terms: list[str], doc_text_chunks: list[str], names: frozenset[str] = frozenset(), asks_date: bool = False,
                asks_total: bool = True) -> list[_Obligation]:
    sents: list[str] = []
    for chunk in doc_text_chunks:
        sents.extend(x for x in _sentences(chunk) if not _is_caption_or_header(x))
    if not sents:
        return []
    info = []
    for s in sents:
        stems = _content_stems(s if asks_date else _DATE_SPAN.sub(" ", s))  # a month matched only inside a date is no topical match
        scan = _REFERENCE.sub(" ", s)
        if not asks_date:
            scan = _DATE_SPAN.sub(" ", scan)  # a calendar date or a fiscal-year label ("6 March 2024", "2024/25") is a locator, not a fact owed
        toks = _number_tokens(scan, answer_side=False)
        # Excluded sentences still compete for a question term (so that a weaker sentence does not inherit it) but are never owed:
        # a "Total council" row for a question about one line of the table, a pointer to another table ("analysed in Table 1").
        excluded = (not asks_total and bool(_AGGREGATE_ROW.match(s))) or (bool(_REFERENCE.search(s)) and not toks)
        info.append((s, stems, _non_year(toks) if _DATELIKE.search(s) else toks, excluded))
    sents = [x[0] for x in info]
    # terms that match most of a longer document say nothing about which sentence matters
    use = [t for t in terms if not (len(sents) >= 4 and sum(t in i[1] for i in info) * 10 >= 6 * len(sents))]
    tset = set(use)
    elig: list[tuple[int, int, int]] = []        # (sentence index, overlap, extra)
    for idx, (s, stems, nums, _excluded) in enumerate(info):
        overlap = len(stems & tset)
        extra = len(stems - tset)
        if nums and overlap >= 1:
            elig.append((idx, overlap, extra))
        elif not nums and len(stems & (tset - names)) >= 2 and extra >= 1:  # prose: two question terms that are not just the project's name
            elig.append((idx, overlap, extra))
    out: dict[frozenset[int], _Obligation] = {}
    for t in use:
        cands = [(idx, ov, ex) for idx, ov, ex in elig if t in info[idx][1]]
        if not cands:
            continue
        best = max((ov, -ex) for _, ov, ex in cands)
        pick = frozenset(idx for idx, ov, ex in cands if (ov, -ex) == best)
        if all(info[i][3] for i in pick):
            continue
        if pick not in out:
            order = sorted(pick)
            out[pick] = _Obligation(
                sentences=[info[i][0][:_MAX_QUOTE] for i in order],
                tokens=[info[i][2] for i in order],
                stems=[info[i][1] - tset for i in order],
            )
    return list(out.values())


def _segments_by_doc(answer: str, labels_by_doc: list[list[str]]) -> list[str]:
    """Answer segments (sentences/lines) joined per document: all text of segments citing that document."""
    segs = [s for s in _SEGMENT_SPLIT.split(answer) if s and s.strip()]
    out = []
    for labels in labels_by_doc:
        out.append("\n".join(s for s in segs if any(lbl in s for lbl in labels)))
    return out


_GENERIC_NAME = frozenset("""report reports annual quarterly monthly results result summary document documents file final draft revised
revision original copy version guide manual agreement agreements contract contracts policy policies msa statement statements
update updates the and of for pdf docx xlsx csv txt md html""".split())


def _name_tokens(display_name: str) -> list[str]:
    stem = re.sub(r"\.[A-Za-z0-9]{2,4}$", "", display_name)
    return [t for t in re.findall(r"[a-z]+", stem.casefold()) if len(t) >= 3 and t not in _GENERIC_NAME]


_COMPARATIVE = re.compile(r"(?i)\b(?:compar\w*|each|both|between|versus|vs\.?|respectively|differ\w*|than|gap|how\s+much\s+(?:more|less)|all (?:of )?the|every|list|across|and)\b")


def _relevant_groups(question: str, answer: str, resolved: list, groups: list[tuple[str, ...]]) -> list[tuple[str, ...]]:
    """Completeness is owed for the documents the question names or the answer cites, not for every look-alike or unrelated file
    that happened to be in scope. A question that names no document keeps every group (the original behaviour)."""
    q_tokens = {_stem(w) for w in re.findall(r"[A-Za-z]+", question.casefold())}
    answer_labels = answer
    named: set[int] = set()
    cited: set[int] = set()
    any_name = False
    for gi, g in enumerate(groups):
        evs = [ev for ev in resolved if ev.evidence_version_id in g]
        for ev in evs:
            lead = _name_tokens(ev.source_display_name or "")
            if lead and _stem(lead[0]) in q_tokens:
                named.add(gi)
            if ev.citation_label and ev.citation_label in answer_labels:
                cited.add(gi)
    comparative = bool(_COMPARATIVE.search(question))
    if not comparative and cited:
        return [g for gi, g in enumerate(groups) if gi in cited]  # a question that does not compare owes nothing for a document the answer does not use
    any_name = bool(named)
    if not any_name:
        return list(groups)
    keep = named | cited
    return [g for gi, g in enumerate(groups) if gi in keep]


def check_completeness(question: str, answer: str, resolved: list, groups: list[tuple[str, ...]]) -> CompletenessReport | None:
    """None when the check does not apply (fewer than two required documents)."""
    if len(groups) < 2:
        return None
    groups = _relevant_groups(question, answer, resolved, groups)
    if len(groups) < 2:
        return None
    group_of = {v: gi for gi, g in enumerate(groups) for v in g}
    texts: list[list[str]] = [[] for _ in groups]
    labels: list[list[str]] = [[] for _ in groups]
    names: list[str] = ["" for _ in groups]
    for ev in resolved:
        gi = group_of.get(ev.evidence_version_id)
        if gi is None:
            continue
        texts[gi].append(ev.text)
        labels[gi].append(ev.citation_label)
        names[gi] = names[gi] or ev.source_display_name
    terms = _question_terms(question)
    q_names = frozenset(_stem(m.group(0).lower()) for m in re.finditer(r"(?<![.!?]\s)(?<!^)\b[A-Z][A-Za-z0-9'-]{2,}\b", question))
    asks_date = bool(_ASKS_DATE.search(question))
    asks_total = bool(_ASKS_AGGREGATE.search(question))
    obligations = [_obligations(terms, t, q_names, asks_date, asks_total) for t in texts]
    stripped = CITATION_TAG_RE.sub(" ", answer)
    ans_tokens = _number_tokens(stripped, answer_side=True)
    ans_stems = {_stem(m.group(0).lower()) for m in _WORD.finditer(stripped)}
    per_doc_text = _segments_by_doc(answer, labels)
    per_doc_tokens = [_number_tokens(CITATION_TAG_RE.sub(" ", t), answer_side=True) for t in per_doc_text]
    relevant_tokens = [set().union(*(s for ob in obs for s in ob.tokens)) if obs else set() for obs in obligations]

    docs: list[DocumentCompleteness] = []
    for gi, obs in enumerate(obligations):
        name = names[gi] or f"Document {gi + 1}"
        if not obs:
            # nothing in this document was identified as owed: "complete" only when the answer demonstrably used it, i.e. it states a
            # figure that this document's own cited passages print and that no other required document prints
            own = {t for ev in resolved if group_of.get(ev.evidence_version_id) == gi and ev.citation_label and ev.citation_label in answer
                   for t in _non_year(_number_tokens(ev.text, answer_side=False))}
            other_docs = set().union(*(_non_year(_number_tokens(ev.text, answer_side=False)) for ev in resolved
                                       if group_of.get(ev.evidence_version_id) not in (None, gi)))
            used = (own - other_docs) & _non_year(ans_tokens) - set(_number_tokens(question, answer_side=True))
            docs.append(DocumentCompleteness(name, "complete" if used else "unverified"))
            continue
        others = set().union(*(relevant_tokens[j] for j in range(len(groups)) if j != gi))
        missing: list[str] = []
        for ob in obs:
            satisfied = False
            for sent_tokens, sent_stems in zip(ob.tokens, ob.stems):
                if sent_tokens:
                    shared = sent_tokens & others
                    unique = sent_tokens - shared
                    if unique & ans_tokens or shared & per_doc_tokens[gi]:
                        satisfied = True
                elif sent_stems & ans_stems:
                    satisfied = True
                if satisfied:
                    break
            if not satisfied:
                missing.extend(ob.sentences)
        if missing:
            uniq = list(dict.fromkeys(missing))
            docs.append(DocumentCompleteness(name, "incomplete", uniq))
        else:
            docs.append(DocumentCompleteness(name, "complete"))
    if any(d.status == "incomplete" for d in docs):
        status = "incomplete"
    elif all(d.status == "complete" for d in docs):
        status = "verified"
    else:
        status = "unverified"
    return CompletenessReport(status, docs)


def repair_instruction(report: CompletenessReport) -> str:
    """One bounded instruction for the single repair generation: the evidence sentences (quoted verbatim from the
    authorized context) the answer must address, by document display name. Invents nothing."""
    lines = [
        "\n\nYour previous answer left out information that the context contains for some of the documents. "
        "Answer again, using only the supplied context and citation tags, and make sure the answer states the "
        "relevant facts from each of these passages:"
    ]
    for d in report.documents:
        if d.status != "incomplete":
            continue
        lines.append(f'Document "{d.name}":')
        lines.extend(f'- "{s}"' for s in d.missing)
    return "\n".join(lines)
