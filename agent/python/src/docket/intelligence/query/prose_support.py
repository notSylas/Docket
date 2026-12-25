"""A conservative publication proof for generated prose, without a model verifier.

Lexical overlap proves nothing about a paraphrase. A draft is published only when EVERY line of it is established by one of:

* extractive: it is a whole sentence of a cited passage (only articles, "each"/"every" and plural endings may differ), and the
  neighbouring source sentence does not open an exception or contrast to it;
* table restatement: one printed cell, named by its row label and its column heading, stated with a closed vocabulary taken
  from the table's own caption, headings and file name plus neutral connectives (so no negation, comparison, cause,
  permission or second figure can be said);
* a figure statement: it states at least one figure, every figure is printed in a cited passage or is arithmetic the audit
  recomputed, it says nothing of a kind figures cannot carry (negation, permission, obligation, cause, exception), and the
  prose sentence printing the figure neither carries such a qualification the claim drops nor names the same things in
  another order. Which quantity and whose figure it is remains the citation audit's finding, as before;
* a ``Cited source:`` line made only of the cited files' own names and captions, or a note Docket itself appends.

Otherwise the cited passages are returned as explicitly limited, full-passage quotations, followed by any arithmetic over
printed figures that this module has recomputed itself. Table-engine answers have their separate deterministic proof.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from docket.intelligence.query import citation_audit, injection
from docket.intelligence.query.citations import CITATION_TAG_RE
from docket.intelligence.query.claim_coverage import segments

MAX_QUOTATION_CHARS = 16000

_ARTICLES = {"a", "an", "the", "each", "every"}
# Words a table restatement may add to what the table itself prints. Nothing here negates, compares, qualifies or relates two things.
_NEUTRAL = {"a", "an", "the", "of", "in", "for", "on", "at", "to", "was", "were", "is", "are", "be", "had", "has", "it", "its",
            "their", "this", "that", "as", "per", "by", "with", "and", "amount", "value", "figure", "rate", "report", "result",
            "data", "shown", "table", "according"}
_QUALIFIER = re.compile(r"^\W*(?:however|but|except|unless|only|provided|notwithstanding|nevertheless|that said|subject to|not\b|"
                        r"exceptions?\b|(?:this|these|that|the above)\b[^.]{0,40}?\b(?:not|only|except|unless|no longer)\b)", re.I)
# What a figure does not establish: a claim saying any of these must be the source's own sentence.
_GUARDED = re.compile(r"\b(?:no|not|never|none|neither|nor|without|unless|except|excluding|only|if|(?-i:may)|must|shall|should|cannot|can|"
                      r"might|permit\w*|allow\w*|prohibit\w*|forbid\w*|require[sd]?|waive\w*|because|cause[sd]?|due to|prove[sdn]?)\b|n't\b", re.I)
_QUALIFIES = re.compile(r"\b(?:no|not|never|none|neither|nor|without|unless|except|excluding|only|if|cannot|provided that|subject to)\b|n't\b", re.I)
# Lines Docket's own code appends to an answer (fixed wording).
_DOCKET_NOTE = re.compile(r"(?:Not established: |Note: (?:none of the cited passages|the answer names|where the answer says|only |the retrieved evidence))")
_LEAD_IN = re.compile(r"(?:To |Here |The calculation|Calculation|Thus|In summary|Based on|Using |The following|We )[^.!?]{0,80}:$")
_UNITS = {"day", "week", "month", "year", "hour", "minute", "gbp", "usd", "eur", "inr", "percent", "per"}
_EVERY = re.compile(r"\b(?:(?:each|per|every)\s+(?:calendar\s+|financial\s+)?(hour|day|week|month|quarter|year)|(hour|dai|week|month|quarter|year|annual)(?:ly))\b", re.I)


def _cadence(text: str) -> set[str]:
    """How often something is said to happen: "per day", "each calendar year", "monthly"."""
    return {{"dai": "day", "annual": "year"}.get(w, w) for found in _EVERY.findall(text) for w in [(found[0] or found[1]).casefold()]}


_ORDINALS = {"first": "1", "second": "2", "third": "3", "fourth": "4"}
# Scripts written without spaces between words are read one character at a time.
_UNSPACED = "\u0e00-\u0e7f\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff66-\uff9f\U00020000-\U0003ffff"
_FULL_STOPS = "\u3002\uff01\uff1f\u0964\u0965\u061f"  # ideographic, fullwidth, danda and Arabic sentence ends


def _token_pattern(text: str) -> re.Pattern:
    """Every letter, mark and number of every script is a token: what is dropped here would go unproven. `re` has no
    class for combining marks (the vowel signs of Hindi), so the ones this text holds are listed."""
    marks = "".join(sorted({c for c in text if unicodedata.category(c).startswith("M")}))
    letter = rf"(?:[^\W\d_]|[{marks}])" if marks else r"[^\W\d_]"
    return re.compile(rf"(?<![^\W_])-?\d+(?:[.,:]\d+)*%?|[{_UNSPACED}]|(?:(?![{_UNSPACED}]){letter})+\d*|\d+|%")


def _foreign(text: str) -> bool:
    """Letters outside the Latin script: the English word rules (negation, qualifier, comparison) cannot read them, so
    such a claim is established only by being a whole sentence of a cited passage."""
    return any(c.isalpha() and not c.isascii() and c not in "\u00aa\u00b5\u00ba" and "LATIN" not in unicodedata.name(c, "")
               for c in text)


@dataclass(frozen=True)
class SupportedProse:
    answer: str
    cited_ids: tuple[str, ...]
    limited: bool


def _tokens(text: str) -> list[str]:
    text = CITATION_TAG_RE.sub(" ", text).replace("−", "-").casefold()
    text = re.sub(r"\bfy\s?(\d{4})\b", r"full year \1", text)
    text = re.sub(r"\b(first|second|third|fourth) quarter\b", lambda m: "q" + _ORDINALS[m[1]], text)
    out = []
    for t in _token_pattern(text).findall(text):
        if t == "%":
            out.append("percent")
        elif t[-1] == "%":
            out += [t[:-1].replace(",", ""), "percent"]
        elif t[0].isdigit() or t[0] == "-":
            out.append(t.replace(",", ""))
        else:
            out.append(t[:-1] if len(t) > 3 and t.endswith("s") and not t.endswith("ss") else t)
    return out


def _plain(line: str) -> str:
    """A claim line without citation tags, list markers or emphasis."""
    return re.sub(r"^\s*(?:[-*•]\s+|\d+[.)]\s+)", "", CITATION_TAG_RE.sub("", line).replace("**", "").replace("`", "")).strip()


_HEADING_LIMITS = re.compile(r"\b(?:except\w*|exclu\w*|not|never|prohibit\w*|forbid\w*|former\w*|previous\w*|superseded|withdrawn|draft|proposed|example)\b", re.I)


def _heading_apart(passage: Any) -> str:
    """The passage's text with its own heading on a line of its own. A section is often stored as one line, "## 5.2 Notice
    Employees must ...": read like that, the whole line is a heading, so no sentence of the body could be matched and no
    qualification in it was seen. Only the passage's recorded heading is split off, and never one that limits what follows."""
    heading = (getattr(passage, "heading", None) or "").strip()
    if not heading or _HEADING_LIMITS.search(heading):
        return passage.text
    return re.sub(rf"^(#{{1,6}}[ \t]+{re.escape(heading)})[ \t]+(?=\S)", "\\1\n\n", passage.text, flags=re.M)


def _sentences(text: str) -> list[str]:
    """Source sentences. A wrapped line is NOT a boundary (the next line may hold the exception); blank and heading lines are."""
    out = []
    for block in re.split(r"\n\s*\n|^#.*$|^\|.*$", text, flags=re.M):
        joined = " ".join(block.split())
        out += [s for s in re.split(rf"(?<=[.!?])\s+|(?<=[{_FULL_STOPS}])\s*", joined) if s]
    return out


def _marks(sentence: str) -> list[str]:
    return re.findall(r"[;:?()\uff1b\uff1a\uff1f\uff08\uff09\u061f]", sentence.rstrip(".:\u3002\u0964"))


def _extractive(claim: str, passages: list[str]) -> bool:
    want = [t for t in _tokens(claim) if t not in _ARTICLES]
    if not want:
        return False
    # punctuation inside a sentence can move a condition ("no, ..."), so it must agree as well
    marks = _marks(claim)
    for text in passages:
        sentences = _sentences(text)
        for i, sentence in enumerate(sentences):
            if [t for t in _tokens(sentence) if t not in _ARTICLES] != want:
                continue
            if _marks(sentence) != marks:
                continue
            following = sentences[i + 1] if i + 1 < len(sentences) else ""
            if not _QUALIFIER.match(following):
                return True
    return False


_PASSIVE = re.compile(r"(?P<what>[A-Za-z][\w '-]*?) (?:is|are) (?P<verb>[a-z]+?)(?:d|ed) by (?P<who>[A-Z][\w.'-]*(?: [A-Z][\w.'-]*)*)\.?")


def _active_form(claim: str, passage: Any) -> bool:
    """"Maria Lopez approves laptop loans" for the whole sentence "Loans are approved by Maria Lopez" under the heading
    "Laptops": the same three parts, nothing added but words of the passage's own heading before the thing acted on."""
    said = [t for t in _tokens(claim) if t not in _ARTICLES]
    heading = set(_tokens(getattr(passage, "heading", None) or ""))
    sentences = _sentences(passage.text)
    for i, sentence in enumerate(sentences):
        m = _PASSIVE.fullmatch(sentence.strip())
        if not m or _QUALIFIES.search(sentence) or (i + 1 < len(sentences) and _QUALIFIER.match(sentences[i + 1])):
            continue
        who = _tokens(m["who"])
        what = [t for t in _tokens(m["what"]) if t not in _ARTICLES]
        if said[:len(who)] != who or said[-len(what):] != what or len(said) <= len(who) + len(what):
            continue
        verb, between = said[len(who)], said[len(who) + 1:len(said) - len(what)]
        stem = m["verb"]
        if verb in _tokens(f"{stem}s {stem}es {stem}e {stem}es") and set(between) <= heading:
            return True
    return False


@dataclass
class _Row:
    group: str
    label: str
    cells: list[tuple[str, str]]  # (column heading, printed value)


def _tables(text: str) -> list[list[_Row]]:
    tables: list[list[_Row]] = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        if not lines[i].lstrip().startswith("|"):
            i += 1
            continue
        block = []
        while i < len(lines) and lines[i].lstrip().startswith("|"):
            block.append([c.strip().strip("*").strip() for c in lines[i].strip().strip("|").split("|")])
            i += 1
        if len(block) < 3 or not all(set(c) <= set("-: ") for c in block[1]):
            continue
        header, rows, group = block[0], [], ""
        for cells in block[2:]:
            if len(cells) != len(header) or not cells[0]:
                continue  # a truncated or ragged row establishes nothing
            if not any(cells[1:]):
                group = cells[0]
                continue
            rows.append(_Row(group, cells[0], list(zip(header[1:], cells[1:]))))
        tables.append(rows)
    # the spreadsheet record form: "Sheet: s | Row: n" then one "Column: value" line each
    if lines and re.match(r"Sheet: .*\| Row: \d+\s*$", lines[0]):
        pairs = [tuple(part.strip() for part in line.split(":", 1)) for line in lines[1:] if ":" in line]
        if len(pairs) >= 2:
            tables.append([_Row("", pairs[0][1], pairs[1:])])
    return tables


def _context(passage: Any) -> set[str]:
    """The words the passage's table is described by: file name, headings and captions, never its prose."""
    name = passage.citation_label.strip("[]").rsplit(" #", 1)[0]
    lines = [line for line in passage.text.splitlines()
             if re.match(r"\s*(?:#|\**Table \d|Amounts (?:are )?in\b|Sheet: )", line)]
    return set(_tokens(" ".join([re.sub(r"[_.\-]", " ", name), *lines])))


_LATER_VERSION = re.compile(r"revis|restate|amend|updat|correct|supersed|draft", re.I)


def _cell_statement(claim: str, passage: Any) -> bool:
    tokens = _tokens(claim)
    context = _context(passage)
    # "the original report": true of a file whose name, heading and captions mark it as no later version
    head = [line for line in passage.text.splitlines() if re.match(r"\s*(?:#|\**Table \d)", line)]
    version = set() if _LATER_VERSION.search(" ".join([passage.citation_label, *head])) else {"original"}
    for rows in _tables(passage.text):
        labels = [r.label.casefold() for r in rows]
        for row in rows:
            label, group = set(_tokens(row.label)), set(_tokens(row.group))
            if not label or not label <= set(tokens):
                continue
            if labels.count(row.label.casefold()) > 1 and not (group and group <= set(tokens)):
                continue
            headings = [set(_tokens(h)) for h, _ in row.cells]
            # what tells one column from the others: words no second heading has, and the context does not already say
            seen = [t for words in headings for t in words]
            shared = {t for t in seen if seen.count(t) > 1} | _NEUTRAL
            for (heading, value), words in zip(row.cells, headings):
                printed = [t for t in _tokens(value) if t != "percent"]
                if len(printed) != 1 or not re.fullmatch(r"-?\d+(?:\.\d+)?", printed[0]) or tokens.count(printed[0]) != 1:
                    continue
                distinct = words - shared
                if len(headings) > 1 and (not distinct or not distinct <= set(tokens)):
                    continue
                rest = list(tokens)
                rest.remove(printed[0])
                unit = {"percent"} if "%" in value else set()
                if set(rest) <= _NEUTRAL | context | words | label | group | unit | version:
                    return True
    return False


def _source_line(claim: str, cited: list[Any]) -> bool:
    if not claim.startswith("Cited source:"):
        return False
    vocabulary = {"cited", "source", "page", "table", "sheet", "row"}
    for c in cited:
        vocabulary |= _context(c)
    return all(t in vocabulary or t.isdigit() for t in _tokens(claim))


def _figure_statement(claim: str, sources: list[Any], derived: dict[Decimal, set[Decimal]]) -> bool:
    figures = citation_audit.figures(claim)
    if not figures or _GUARDED.search(claim):
        return False
    printed = set(derived)
    for figure in figures & set(derived):  # a computed figure is qualified by whatever qualifies the figures it came from
        figures = figures | derived[figure]
    for c in sources:
        printed |= citation_audit.figures(c.text)
    if not figures <= printed:
        return False
    words = [t for t in _tokens(claim) if t not in _NEUTRAL | _ARTICLES]
    # where one figure is stated, it and its unit may move ("the fee is 5 GBP per day" / "the fee per day is 5 GBP"); the
    # order that must hold is that of the named things
    single = len(citation_audit.figures(claim)) == 1
    holding = [s for c in sources for s in _sentences(c.text) if figures & citation_audit.figures(s)]
    if any(_QUALIFIES.search(s) or _foreign(s) for s in holding):  # a sentence that cannot be read may deny the figure
        return False
    said, there_often = _cadence(claim), {w for s in holding for w in _cadence(s)}
    if said and there_often and not said <= there_often:
        return False  # "each year" for what the source gives each week
    orders = []
    for sentence in holding:
        there = [t for t in _tokens(sentence) if t not in _NEUTRAL | _ARTICLES]
        shared = set(words) & set(there)
        if len(shared) >= 3:
            if single:
                shared = {t for t in shared if t not in _UNITS and not t[0].isdigit()}
            named = [t for t in there if t in shared]
            # a heading wrapped onto the sentence repeats its words, so the last mention of each counts as well as the first
            orders.append(list(dict.fromkeys(t for t in words if t in shared))
                          in (list(dict.fromkeys(named)), list(dict.fromkeys(reversed(named)))[::-1]))
    return not orders or any(orders)


def _supported(answer: str, cited: list[Any], clean: list[Any], derived: dict[Decimal, set[Decimal]]) -> tuple[str, ...] | None:
    """The passages that establish every line of the draft, or None when any line is not established."""
    labels = {c.citation_label for c in cited}
    if set(CITATION_TAG_RE.findall(answer)) - labels:
        return None
    used: list[str] = []
    claims = 0
    for part in segments(answer):
        line = _plain(part)
        tags = [t for t in CITATION_TAG_RE.findall(part) if t in labels]
        pool = [c for c in clean if not tags or c.citation_label in tags]
        for claim in re.split(rf"(?<=[{_FULL_STOPS}])", line):
            claim = claim.strip()
            if not any(c.isalnum() for c in claim):
                continue
            english = not _foreign(claim)
            if _source_line(claim, cited) or (english and (
                    _DOCKET_NOTE.match(claim) or (_LEAD_IN.match(claim) and not _GUARDED.search(claim)))):
                continue
            found = next((c for c in pool if _extractive(claim, [c.text])
                          or (english and (_cell_statement(claim, c) or _active_form(claim, c)))), None)
            if found is None and not (english and _figure_statement(claim, pool, derived)):
                return None
            claims += 1
            used += [*([found.chunk_id] if found else [c.chunk_id for c in pool]),
                     *(c.chunk_id for c in cited if c.citation_label in tags)]
    return tuple(dict.fromkeys(used)) if claims else None


def _calculations(derivations: list[dict[str, Any]]) -> list[str]:
    """Arithmetic over printed figures, recomputed here. It claims the sum, not that these are the right figures."""
    lines = []
    for record in derivations:
        operands = record.get("operands") or []
        if len(operands) != 2 or any(o.get("from") != "passage" for o in operands):
            continue
        try:
            a, b = (Decimal(str(o["value"])) for o in operands)
            value = Decimal(str(record["value"]))
            operation = record.get("operation")
            if operation == "date_diff":
                first, second = date.fromordinal(int(a)), date.fromordinal(int(b))
                if abs((second - first).days) != abs(value):
                    continue
                lines.append(f"- {abs(int(value))} days between {first.isoformat()} and {second.isoformat()}")
                continue
            symbol, result = {"diff": ("-", lambda: a - b), "product": ("×", lambda: a * b),
                              "ratio": ("÷", lambda: a / b)}[operation]
            exact = result()
            if operation == "diff" and exact == -value:
                a, b, exact = b, a, -exact
            if abs(exact - value) > Decimal(1).scaleb(-int(record.get("displayed_decimals") or 0)) / 2:
                continue
            lines.append(f"- {a:,f} {symbol} {b:,f} = {value:,f}")
        except (KeyError, ValueError, InvalidOperation, ZeroDivisionError, OverflowError):
            continue
    return list(dict.fromkeys(lines))


def prove_or_quote(answer: str, cited: list[Any], derivations: list[dict[str, Any]] | None = None) -> SupportedProse | None:
    """The draft when every line of it is established; else full passages. A passage is never cut, so no exception is dropped."""
    derived: dict[Decimal, set[Decimal]] = {}
    for record in derivations or []:
        try:
            operands = {Decimal(str(o["value"])) for o in record.get("operands") or [] if o.get("from") == "passage"}
            derived[Decimal(str(record["value"]))] = operands
        except (KeyError, InvalidOperation):
            continue
    # support comes from the text the model was given: a quarantined instruction-like sentence is evidence of nothing
    clean = [replace(c, text=injection.trusted_text(c.text)) for c in cited]
    used = _supported(answer, cited, [replace(c, text=_heading_apart(c)) for c in clean], derived)
    if used is not None:
        return SupportedProse(answer, used, False)
    blocks: list[str] = []
    ids: list[str] = []
    size = 0
    for c in clean:
        if c.chunk_id in ids:
            continue
        text = c.text.strip()
        # Never cut a passage (a quarantined sentence shows its placeholder), or accept source-forged citations.
        if not text or not text.replace(injection.PLACEHOLDER, "").strip() or CITATION_TAG_RE.search(text):
            continue
        block = "\n".join("> " + line for line in text.splitlines()) + "\n" + c.citation_label
        if size + len(block) > MAX_QUOTATION_CHARS:
            continue
        blocks.append(block)
        ids.append(c.chunk_id)
        size += len(block)
        if len(blocks) == 4:
            break
    if not blocks:
        return None
    text = "The cited passages state:\n\n" + "\n\n".join(blocks)
    sums = _calculations(derivations or [])
    if sums:
        text += "\n\nArithmetic recomputed from figures printed in cited passages (whether they are the figures asked for is not established):\n" + "\n".join(sums)
    text += "\n\nNot established: a supported synthesis answering every part of the question. Full passages are quoted above."
    return SupportedProse(text, tuple(ids), True)
