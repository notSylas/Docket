"""Direction and version-role verification of comparison claims.

The figure audit proves that every NUMBER of an answer is printed in a cited passage. It cannot see two other things an answer
asserts about those numbers:

* a DIRECTION ("rose from 208 to 310", "310 is higher than 208", "decreased by 102");
* a VERSION ROLE ("the original figure of 310", "the revised report prints 208").

A model can print both operands correctly and still invert the direction or attach the figures to the wrong versions (the
exposed TV04 failure: original 208, revised 310, answered "reducing it from 310 (original) to 208 (revised)"). This module
checks both deterministically and records a contradiction as a figure-support violation, so that
`enforcement.withhold` removes the claim like any other unsupported figure.

Mechanisms (all conservative: an unclear sentence is left alone, only a positive contradiction is flagged):

1. ``from A to B`` plus a direction word: the word's sign must equal sign(B - A).
2. ``A is higher/lower/more/less... than B`` and ``A exceeds B``: the comparison must hold between the two figures (negation honoured).
3. Role claims: a figure labelled original/previous/... or revised/updated/... (or placed "in the revised report") must not be
   printed ONLY in a cited passage whose version role is the opposite one.
4. Chronology: in a version-change sentence, "from A to B" must run old -> new according to which cited version prints each
   figure, and a direction word about a change between an old-only figure a and a new-only figure b must equal sign(b - a).
5. A figure labelled old=a / new=b inside the answer fixes the orientation of the answer's direction words about a change of |a-b|.

Version roles come from stored metadata (`version_roles`): the version status (SUPERSEDED), the document layer's supersession link,
and role words in the stored document title / file name; with exactly two cited versions, one marked new and none old, the other is old.
The file name is used only because the ingest does not record an old/new order of two files of one source; an unmarked pair gets no roles.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from docket.intelligence.query.citations import CITATION_TAG_RE

DIRECTION, ROLE = "direction_contradicted", "version_role_mismatch"
CODES = frozenset({DIRECTION, ROLE})

_OLD = r"original|previous|prior|earlier|older|superseded|initial"
_NEW = r"revised|updated|amended|restated|latest|newer|corrected"
_OLD_RE = re.compile(rf"\b(?:{_OLD})\b", re.I)
_NEW_RE = re.compile(rf"\b(?:{_NEW})\b", re.I)
_ROLE_RE = re.compile(rf"\b(?P<old>{_OLD})\b|\b(?P<new>{_NEW})\b", re.I)
_VERSION_CONTEXT = re.compile(r"(?i)\b(?:original|revis\w+|amend\w+|updat\w+|restat\w+|supersed\w+|version|previous|prior|earlier|latest|newer|older|corrected)\b")

_NUM = re.compile(r"(?<![\w.,])(?P<cur>[£$€])?\s?(?P<n>\d{1,2}(?:,\d{2})+,\d{3}(?:\.\d+)?|\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?P<pct>\s?%)?(?![\w])")
_UP = r"increas\w*|ris(?:e|es|en|ing)|rose|grew|grow(?:s|n|ing|th)?|climb\w*|jump\w*|surg\w*|gain\w*|higher|larger|greater|bigger|went up|up by|upward"
_DOWN = r"decreas\w*|declin\w*|fell|fall(?:s|en|ing)?|drop\w*|reduc\w*|shr[au]nk|shrink\w*|dip\w*|lower|smaller|went down|down by|downward|cut"
_DIR = re.compile(rf"\b(?P<up>{_UP})\b|\b(?P<down>{_DOWN})\b", re.I)
_NEGATION = re.compile(r"(?i)\b(?:not|never|no|neither|nor|hardly)\b|n't\b")
_NO_CHANGE = re.compile(r"(?i)\b(?:unchanged|no\s+change|did\s+not\s+change|didn't\s+change|remained\s+(?:the\s+same|flat|unchanged)|stayed\s+the\s+same|the\s+same)\b")
_COMPARATIVE = re.compile(
    r"(?P<a>(?P<acur>[£$€])?\s?\d[\d,]*(?:\.\d+)?\s?%?)(?P<mid>[^.;\d]{0,40}?)\b(?:is|was|are|were|being)\s+(?P<neg>not\s+|no\s+)?"
    r"(?:(?:\w+)\s+){0,1}?(?:(?:by\s+)?(?P<amt>[£$€]?\d[\d,]*(?:\.\d+)?\s?%?)\s+(?:\w+\s+){0,2}?)?"
    r"(?P<cmp>higher|lower|greater|larger|smaller|more|less|bigger|fewer|above|below)\b[^.;\d]{0,15}?\bthan\b"
    r"(?P<mid2>[^.;\d]{0,40}?)(?P<b>[£$€]?\s?\d[\d,]*(?:\.\d+)?\s?%?)", re.I)
_EXCEEDS = re.compile(r"(?P<a>[£$€]?\s?\d[\d,]*(?:\.\d+)?\s?%?)(?P<mid>[^.;\d]{0,30}?)\b(?P<neg>(?:does\s+not|doesn't|did\s+not|didn't)\s+)?"
                      r"(?P<v>exceed(?:s|ed)?|surpass(?:es|ed)?|outgrew)\b(?P<mid2>[^.;\d]{0,30}?)(?P<b>[£$€]?\s?\d[\d,]*(?:\.\d+)?\s?%?)", re.I)
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z\[(*])|\n+")
_YEAR = re.compile(r"^(?:19|20)\d{2}$")
_UP_WORDS = frozenset(("higher", "larger", "greater", "more", "bigger", "above"))
_STRONG_BAD = re.compile(r"(?i)\bup\s+to\b|\bmore\s+than\s+\d|\bless\s+than\s+\d|\bat\s+least\b")


def _val(text: str) -> Decimal | None:
    try:
        value = Decimal(re.sub(r"[^\d.]", "", text)).normalize()
        return value.quantize(Decimal(1)) if value.as_tuple().exponent > 0 else value  # 310 stays 310, never 3.1E+2 in a detail
    except InvalidOperation:
        return None


def _clean(line: str) -> str:
    return re.sub(r"\*+|`", "", CITATION_TAG_RE.sub(" ", line))


def _sentences(lines) -> list[str]:
    out: list[str] = []
    for ln in lines:
        out.extend(s for s in _SENTENCE.split(_clean(ln)) if s and s.strip())
    return out


def _figs(sentence: str) -> list[tuple[int, int, Decimal, str]]:
    """(start, end, value, raw) of each operand-like figure; bare years are not operands."""
    out = []
    for m in _NUM.finditer(sentence):
        raw = m.group("n")
        if _YEAR.match(raw) and not m.group("cur") and not m.group("pct"):
            continue
        v = _val(raw)
        if v is not None:
            out.append((m.start(), m.end(), v, m.group(0).strip()))
    return out


def _direction_words(sentence: str) -> list[int]:
    """Signed direction words of a sentence (+1 up, -1 down), negation applied. Idioms such as "up to" are not directions."""
    scrubbed = _STRONG_BAD.sub(lambda m: " " * len(m.group(0)), sentence)
    signs: list[int] = []
    for m in _DIR.finditer(scrubbed):
        sign = 1 if m.group("up") else -1
        before = re.findall(r"[\w']+", scrubbed[max(0, m.start() - 24):m.start()])[-3:]
        if any(_NEGATION.search(w) for w in before):
            sign = -sign
        signs.append(sign)
    return signs


def _sign(x: Decimal) -> int:
    return (x > 0) - (x < 0)


def _from_to(sentence: str, figs) -> list[tuple[Decimal, Decimal]]:
    out = []
    for m in re.finditer(r"(?i)\bfrom\b", sentence):
        after = [f for f in figs if f[0] >= m.end()]
        if len(after) < 2:
            continue
        a, b = after[0], after[1]
        if re.search(r"\d", sentence[m.end():a[0]]) or a[0] - m.end() > 40:
            continue
        gap = sentence[a[1]:b[0]]
        if re.search(r"(?i)\b(?:to|into)\b|->|\u2192", gap) and len(gap) <= 45 and not re.search(r"[.;]", gap):
            out.append((a[2], b[2]))
    return out


def _roles_in(sentence: str, figs) -> list[tuple[Decimal, str, str]]:
    """(value, role, kind): role "old"/"new" attached to a figure; kind "label" (the figure's own role) or "place" (printed in that version)."""
    out = []
    for i, (s, e, v, _raw) in enumerate(figs):
        prev_end = figs[i - 1][1] if i else 0
        back = sentence[prev_end:s]
        back = re.sub(r"^\s*\([^)]*\)", "", back)             # "310 (original) to 208": the bracket belongs to the figure before
        back = re.split(r"[;,.()]|\b(?:to|and|versus|vs)\b", back)[-1]
        words = re.findall(r"[\w']+", back)[-4:]
        label = None
        for w in reversed(words):
            if _OLD_RE.fullmatch(w):
                label = "old"
                break
            if _NEW_RE.fullmatch(w):
                label = "new"
                break
        fwd = sentence[e:e + 60]
        paren = re.match(r"\s*\(\s*(?:the\s+)?(?:\w+\s+){0,2}?(" + _OLD + "|" + _NEW + r")\b", fwd, re.I)
        place = re.match(r"\s*\w*\s*(?:in|from|per|of|on)\s+(?:the\s+|its\s+)?(" + _OLD + "|" + _NEW + r")\b", fwd, re.I)
        if paren:
            label = "old" if _OLD_RE.fullmatch(paren.group(1)) else "new"
        if label:
            out.append((v, label, "label"))
        if place:
            out.append((v, "old" if _OLD_RE.fullmatch(place.group(1)) else "new", "place"))
    return out


def _provenance(value: Decimal, cited, roles: dict[str, str]) -> set[str] | None:
    """Roles of the cited versions that print ``value``; None when a printing passage has no known role (not decidable)."""
    from docket.intelligence.query.citation_audit import figures

    found: set[str] = set()
    for c in cited:
        if value in figures(c.text):
            role = roles.get(c.chunk_id) or roles.get(c.evidence_version_id)
            if role is None:
                return None
            found.add(role)
    return found


def check(lines, question: str, cited, roles: dict[str, str] | None, operands=()) -> list[dict]:
    """Contradictions of the answer's direction and version-role claims. Each: {code, detail, figures: [Decimal]}. Never raises."""
    try:
        return _check(list(lines), question or "", list(cited), roles or {}, [tuple(o) for o in operands])
    except Exception:  # noqa: BLE001 -- a fault leaves the answer as the other checks found it
        return []


def _flag(found: list[dict], code: str, detail: str, sentence_figs, extra=()) -> None:
    vals = {v for _s, _e, v, _r in sentence_figs if not (v == v.to_integral_value() and _YEAR.match(str(int(v))))} | set(extra)
    found.append({"code": code, "detail": detail, "figures": sorted(vals)})


def _check(lines, question, cited, roles, operands=()) -> list[dict]:
    found: list[dict] = []
    sentences = _sentences(lines)
    labelled: list[tuple[Decimal, Decimal]] = []           # (old, new) fixed by the answer's own labels
    version_q = bool(_VERSION_CONTEXT.search(question))
    parsed = []
    for s in sentences:
        figs = _figs(s)
        parsed.append((s, figs))
        if len(figs) < 1:
            continue
        signs = _direction_words(s)
        # 1. from A to B
        for a, b in _from_to(s, figs):
            if a == b:
                if signs and not _NO_CHANGE.search(s):
                    _flag(found, DIRECTION, f"{a} to {b} is no change", figs)
                continue
            actual = _sign(b - a)
            if signs and all(x != actual for x in signs):
                _flag(found, DIRECTION, f"from {a} to {b} is {'an increase' if actual > 0 else 'a decrease'}", figs, [abs(b - a)])
            elif not signs and _NO_CHANGE.search(s):
                _flag(found, DIRECTION, f"from {a} to {b} is a change", figs)
            # 4a. chronology: a change "from A to B" in a version sentence runs old -> new
            if roles and (version_q or _VERSION_CONTEXT.search(s)):
                pa, pb = _provenance(a, cited, roles), _provenance(b, cited, roles)
                if pa == {"new"} and pb == {"old"}:
                    _flag(found, ROLE, f"{a} is printed only in the newer version and {b} only in the older, yet the change runs from {a} to {b}", figs, [abs(b - a)])
        # 2. comparatives
        for m in [*_COMPARATIVE.finditer(s), *_EXCEEDS.finditer(s)]:
            a, b = _val(m.group("a")), _val(m.group("b"))
            if a is None or b is None:
                continue
            if "cmp" in m.groupdict() and m.group("cmp"):
                up = m.group("cmp").lower() in _UP_WORDS
            else:
                up = True
            negated = bool(m.group("neg"))
            holds = (a > b) if up else (a < b)          # equal figures: neither is higher nor lower
            if negated:
                holds = not holds
            if not holds:
                word = (m.groupdict().get("cmp") or "exceeds")
                _flag(found, DIRECTION, f"{a} is {'not ' if negated else ''}{word} {b} is false", figs, [abs(a - b)])
        # 3. role claims against the printing version
        if roles:
            for v, role, kind in _roles_in(s, figs):
                prov = _provenance(v, cited, roles)
                if prov and prov == {"new" if role == "old" else "old"}:
                    _flag(found, ROLE, f"{v} is labelled {role} ({kind}) but is printed only in the {'new' if role == 'old' else 'old'} version", figs)
        # 4b. direction between an old-only and a new-only figure
        if roles and signs and (version_q or _VERSION_CONTEXT.search(s)) and not _from_to(s, figs):
            olds = [f[2] for f in figs if _provenance(f[2], cited, roles) == {"old"}]
            news = [f[2] for f in figs if _provenance(f[2], cited, roles) == {"new"}]
            if len(set(olds)) == 1 and len(set(news)) == 1 and olds[0] != news[0]:
                actual = _sign(news[0] - olds[0])
                if all(x != actual for x in signs):
                    _flag(found, DIRECTION, f"old {olds[0]} to new {news[0]} is {'an increase' if actual > 0 else 'a decrease'}", figs, [abs(news[0] - olds[0])])
        # 5. labels fix an orientation
        marks = _roles_in(s, figs)
        olds = {v for v, r, k in marks if r == "old" and k == "label"}
        news = {v for v, r, k in marks if r == "new" and k == "label"}
        if len(olds) == 1 and len(news) == 1 and olds != news:
            labelled.append((next(iter(olds)), next(iter(news))))
    # 6. the versions themselves fix it, whatever the labels say: a stated difference whose two figures are each printed in one
    #    version only (from the proven derivation, or printed elsewhere in the answer) runs old -> new
    if roles:
        stated = {f[2] for _s, figs in parsed for f in figs}
        for pair in [*operands, *((a, b) for a in stated for b in stated if a != b)]:
            if len(pair) == 2 and _provenance(pair[0], cited, roles) == {"old"} and _provenance(pair[1], cited, roles) == {"new"}:
                for s, figs in parsed:
                    signs = _direction_words(s)
                    gap = abs(pair[1] - pair[0])
                    if (not gap or not signs or not (version_q or _VERSION_CONTEXT.search(s)) or _from_to(s, figs)
                            or not any(f[2] == gap for f in figs)):
                        continue
                    if all(x != _sign(pair[1] - pair[0]) for x in signs):
                        _flag(found, DIRECTION, f"old {pair[0]} to new {pair[1]} is {'an increase' if pair[1] > pair[0] else 'a decrease'}", figs, pair)
    for old, new in labelled:
        actual = _sign(new - old)
        gap = abs(new - old)
        for s, figs in parsed:
            if not any(f[2] == gap for f in figs):
                continue
            signs = _direction_words(s)
            if signs and all(x != actual for x in signs):
                _flag(found, DIRECTION, f"old {old} to new {new} is {'an increase' if actual > 0 else 'a decrease'}", figs, [old, new])
    return found


def version_roles(session_factory, cited) -> dict[str, str]:
    """evidence_version_id -> "old" | "new" for the cited versions, from stored metadata only; {} when nothing establishes an order.

    Evidence, in order: the version status SUPERSEDED (old); the document layer's supersession link (the superseding version is new,
    the superseded one old); a role word in the stored title or file name (revised/amended/updated/restated/corrected -> new;
    original/superseded -> old). With exactly two cited versions, one marked new and none old (or the reverse), the other takes
    the opposite role. Two versions given the same role, or no marks at all, yield no roles."""
    try:
        from sqlalchemy import select

        from docket.core.db.models import Document, EvidenceVersion, VersionStatus

        if session_factory is None:
            return {}
        versions = sorted({c.evidence_version_id for c in cited})
        if len(versions) < 2:
            return {}
        marks: dict[str, set[str]] = {v: set() for v in versions}
        with session_factory() as session:
            ev = {e.id: e for e in session.execute(select(EvidenceVersion).where(EvidenceVersion.id.in_(versions))).scalars()}
            docs = {d.evidence_version_id: d for d in session.execute(select(Document).where(Document.evidence_version_id.in_(versions))).scalars()}
            by_doc_id = {d.id: d.evidence_version_id for d in docs.values()}
            for v in versions:
                e, d = ev.get(v), docs.get(v)
                if e is not None and e.status == VersionStatus.SUPERSEDED:
                    marks[v].add("old")
                if d is not None and d.supersedes_document_id is not None:
                    marks[v].add("new")
                    target = by_doc_id.get(d.supersedes_document_id)
                    if target in marks:
                        marks[target].add("old")
        names = {c.evidence_version_id: c.source_display_name or "" for c in cited}
        for v in versions:
            d = docs.get(v)
            text = " ".join([names.get(v, ""), (d.title or "") if d else "", (d.file_name or "") if d else ""])
            text = re.sub(r"[_\-.]+", " ", text)
            if _NEW_RE.search(text):
                marks[v].add("new")
            if _OLD_RE.search(text):
                marks[v].add("old")
        decided = {v: next(iter(m)) for v, m in marks.items() if len(m) == 1}
        if len(versions) == 2 and len(decided) == 1:
            (known, role), = decided.items()
            other = next(v for v in versions if v != known)
            if not marks[other]:
                decided[other] = "new" if role == "old" else "old"
        if len({*decided.values()}) < 2:
            return {}
        return decided
    except Exception:  # noqa: BLE001 -- no metadata, no roles: the role checks then simply do not run
        return {}
