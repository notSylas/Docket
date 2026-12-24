"""Context-block formatting and citation validation for `QueryService`.

Moved from `query/prompts.py` (`build_context_block`, `_CITATION_SHAPED_RE`,
`ValidationResult`, `validate_citations`). This is prompt-*adjacent* logic
-- no LLM ever sees this code, only its output/input -- so it lives here
rather than in `docket.prompts`, which is reserved for actual model-facing
text. `query/prompts.py` is now a thin re-export shim for the prompts
package; `query/service.py` imports the names below from this module
directly.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from docket.prompts.shared import ABSTENTION_PHRASE
from docket.knowledge.retrieval.resolver import ResolvedEvidence
from docket.intelligence.query import hardening, injection
from docket.intelligence.tables import executor
from docket.knowledge.retrieval.authorization import restrict_versions


def build_context_block(resolved_chunks: list[ResolvedEvidence], *, typed: bool = False) -> str:
    """Formats resolved evidence into the context block the model sees.

    Each chunk is rendered as its citation_label on its own line, immediately
    followed by its text -- e.g.::

        [report.pdf #a1b2c3d4e5f6]
        This is the chunk's text.

    When the chunk has a location (`ResolvedEvidence.location`, e.g.
    ``Section: 3. Core > 3.1 Rules (pages 4-5)``), that line sits between the
    label and the text. It is metadata, never evidence to quote or cite.

    Chunks are separated by a blank line, so it's unambiguous to the model
    (and to a human reading the prompt) which label pairs with which text
    block. Same shape as the spike's `context_blocks` construction in
    `archive/spike/query.py`, just built from `ResolvedEvidence` instead of raw DB rows.
    """
    blocks = []
    for chunk in resolved_chunks:
        text = injection.screen(chunk.chunk_id, chunk.text)  # INT-07: instruction-like sentences never reach the model
        body = f"{chunk.citation_label}\n{chunk.location}\n{text}" if chunk.location else f"{chunk.citation_label}\n{text}"
        blocks.append(hardening.render_channel(hardening.Channel.DOCUMENT, body) if typed else body)  # SEC-1: typed, fenced channel (default off)
    return "\n\n".join(blocks)


# Matches a bracketed substring that "looks like" a citation tag in this
# codebase's format -- i.e. it contains a "#" somewhere inside the brackets,
# the one structural feature every real `citation_label` has (see
# `docket.knowledge.retrieval.resolver._citation_label`). Restricting to "contains a
# hash" (rather than matching any `[...]`) avoids flagging ordinary bracketed
# asides in the model's prose (e.g. "[roughly]" or "[1]") as fabricated
# citations. The accepted false-positive risk: a bracketed aside that happens
# to contain a literal "#" character (uncommon in prose) would still be
# flagged as an unknown citation.
#
# Single source of truth for this pattern: `eval.scoring` imports the
# compiled `CITATION_TAG_RE` below directly; `query.latex` imports the raw
# `CITATION_TAG_PATTERN` string to build its own capture-group-wrapped
# version for `re.split`.
CITATION_TAG_PATTERN = r"\[[^\[\]]*#[^\[\]]*\]"
CITATION_TAG_RE = re.compile(CITATION_TAG_PATTERN)


@dataclass(frozen=True)
class ValidationResult:
    is_abstention: bool
    cited_labels: list[str]
    uncited: bool
    unknown_citations: list[str]


def validate_citations(answer: str, resolved_chunks: list[ResolvedEvidence]) -> ValidationResult:
    """Checks a generated answer against the citation_labels that were
    actually available in the retrieved context.

    Rules (exact, so behavior is predictable/testable):
    - `is_abstention`: True iff `answer.strip() == ABSTENTION_PHRASE` exactly
      (no fuzzy/startswith matching -- the system prompt asks for the phrase
      verbatim and nothing else, so an exact match is the correct check; a
      near-miss should NOT be silently treated as abstention).
    - `cited_labels`: the subset of `resolved_chunks`' citation_labels that
      appear as an exact substring of `answer`, in the order the chunks were
      given (not the order they appear in `answer`).
    - `uncited`: True iff the answer is not an abstention, has non-trivial
      content (non-empty after stripping), and `cited_labels` is empty --
      i.e. the model made claims but attributed none of them.
    - `unknown_citations`: bracket-shaped substrings of `answer` (see
      `CITATION_TAG_RE`) that do not exactly match any of
      `resolved_chunks`'s citation_labels -- a sign the model fabricated or
      mangled a citation instead of reusing a real one verbatim.
    """
    def request() -> dict:
        return {"answer": answer, "abstention_phrase": ABSTENTION_PHRASE, "authorized_versions": restrict_versions(None), "offered": [
            {"id": c.chunk_id, "version_id": c.evidence_version_id, "label": c.citation_label} for c in resolved_chunks]}

    def read(reply: dict) -> ValidationResult:
        labels = {c.chunk_id: c.citation_label for c in resolved_chunks}
        return ValidationResult(reply["is_abstention"], [labels[i] for i in reply["cited"]], reply["uncited"], reply["unknown"])

    stripped = answer.strip()
    closed = ValidationResult(stripped == ABSTENTION_PHRASE, [], bool(stripped) and stripped != ABSTENTION_PHRASE, [])
    return executor.verify_task("citations", lambda: _validate(answer, resolved_chunks), request, read, closed)


def _validate(answer: str, resolved_chunks: list[ResolvedEvidence]) -> ValidationResult:
    stripped = answer.strip()
    is_abstention = stripped == ABSTENTION_PHRASE

    # one entry per passage, however many times it was offered
    valid_labels = {chunk.citation_label for chunk in resolved_chunks}
    cited_labels = list(dict.fromkeys(
        chunk.citation_label for chunk in resolved_chunks if chunk.citation_label in answer
    ))

    # Answer-wide on purpose: this verdict abstains (and may regenerate) on the draft. Coverage of each claim is the final
    # audit's finding, and no line is published without its own proof (`prose_support`).
    uncited = not is_abstention and bool(stripped) and not cited_labels

    found_tags = set(CITATION_TAG_RE.findall(answer))
    unknown_citations = sorted(found_tags - valid_labels)

    return ValidationResult(
        is_abstention=is_abstention,
        cited_labels=cited_labels,
        uncited=uncited,
        unknown_citations=unknown_citations,
    )


def repair_bare_citations(answer: str, resolved_chunks: list[ResolvedEvidence]) -> str:
    """Re-bracket a real citation label the model copied without its brackets.

    Small models often write prose such as "per the memo.docx #chk_ab12" instead
    of "[memo.docx #chk_ab12]". The label text is exact, only the brackets are
    missing, so wrapping it is lossless and cannot invent a citation: only
    labels of chunks that were in the prompt are touched.
    """
    for chunk in resolved_chunks:
        label = chunk.citation_label
        if not (label.startswith("[") and label.endswith("]")) or label in answer:
            continue
        bare = label[1:-1]
        answer = re.sub(rf"(?<!\[){re.escape(bare)}(?!\w|\])", label, answer)
    return answer


# ---------------------------------------------------------------- deterministic citation compilation

_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9*#\-])|\n+")
_WORD = re.compile(r"[A-Za-z][A-Za-z'-]{3,}")
_STOP = frozenset("this that with from have were which their there about what when also than into been such".split())
_MIN_SHARE = 0.5


def _claim_numbers(text: str) -> set[str]:
    return {m.group(0).replace(",", "").rstrip(".") for m in re.finditer(r"(?<![\w.,])\d[\d,]*(?:\.\d+)?(?![\w])", text)}


def compile_citations(answer: str, resolved: list[ResolvedEvidence]) -> tuple[str, list[str]]:
    """Make the answer's attributions come from the application, not the model.

    A bracketed tag that is not the label of a chunk that was in the prompt is removed (a mangled or invented
    filename or chunk id never reaches the user). When no real tag is left, each sentence that states something
    is attributed to the one supplied chunk that holds ALL of its figures and most of its content words; a sentence
    no chunk supports stays uncited, so the answer is refused rather than regenerated. Returns ``(answer, removed)``.
    """
    valid = {c.citation_label for c in resolved}
    removed = sorted({t for t in CITATION_TAG_RE.findall(answer) if t not in valid})
    for tag in removed:
        answer = answer.replace(tag, "")
    answer = re.sub(r"[ \t]+([.,;:])", r"\1", re.sub(r"[ \t]{2,}", " ", answer))
    if answer.strip() == ABSTENTION_PHRASE or not answer.strip():
        return answer, removed
    from docket.intelligence.query.claim_coverage import segments

    pieces = []
    for sentence in segments(answer):
        if any(label in sentence for label in valid):
            pieces.append(sentence)
            continue
        stripped = sentence.strip()
        words = {w.casefold() for w in _WORD.findall(stripped)} - _STOP
        numbers = _claim_numbers(stripped)
        best, best_share = None, 0.0
        if stripped and (numbers or len(words) >= 3):
            for chunk in resolved:
                text = chunk.text.replace(",", "")
                if numbers and not all(n in text for n in numbers):
                    continue
                share = len([w for w in words if w in text.casefold()]) / max(len(words), 1)
                if share > best_share:
                    best, best_share = chunk, share
        pieces.append(f"{stripped} {best.citation_label}" if best is not None and best_share >= _MIN_SHARE else stripped)
    return "\n".join(pieces), removed


# ---------------------------------------------------------------- source check (flag explicit_source_resolution)

_NUMBER = re.compile(r"(?<![\w.,])\d[\d,]*(?:\.\d+)?(?![\w])")
_TABLE_NAME = re.compile(
    r"(?<![\w-])(?:Table|Schedule|Exhibit)\s+((?:[IVXLC]+|[A-Z]|\d+)(?:[-.][A-Za-z0-9]+)*)(?![\w-])", re.IGNORECASE
)
_LIST_MARKER = re.compile(r"(?m)^\s*\d+[.)]\s")
_PAGES = re.compile(r"\((pages? [\d–-]+)\)")
# Answers the table-row guard wrote itself: they quote the stored row and need no further check.
_GUARD_PREFIXES = ("I can't give reliable values for", "I could not give a reliable answer from this table")


def _figures(text: str) -> set[str]:
    return {m.group(0).replace(",", "").rstrip(".") for m in _NUMBER.finditer(text)}


def _plain(text: str) -> str:
    """Passage text with number spacing undone ("28 . 4" -> "28.4") and thousands commas removed."""
    return re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", re.sub(r"(?<=\d)\s*\.\s*(?=\d)", ".", text))


def table_caption(chunk: ResolvedEvidence) -> str | None:
    """The table caption the application stored for the chunk's unit (None for most chunks)."""
    from docket.knowledge.retrieval.resolver import printed_table_caption

    return None if chunk.sheet else printed_table_caption({"context": chunk.context})


def source_check(question: str, answer: str, cited: list[ResolvedEvidence]) -> dict | None:
    """Compare an answer's own figures and table names with the passages it cites. Deterministic; it NEVER swaps a
    citation and never rewrites a claim. Returns None when there is nothing to check, else a record:

    * ``unsupported``: the answer states figures, and no cited passage contains any of them (figures that appear in
      the question do not count). The answer is left as written and the record says so.
    * ``misattributed``: the answer names a table identifier that none of the cited passages' stored captions carries.
    * ``sources``: for cited passages that DO contain a stated figure and whose table caption the application stored,
      the verified source description (file, caption, pages), built from evidence metadata and not from the answer.
    """
    body = _LIST_MARKER.sub(" ", CITATION_TAG_RE.sub(" ", answer))
    if not body.strip() or not cited or body.lstrip().startswith(_GUARD_PREFIXES):
        return None
    named = {m.group(1).upper() for m in _TABLE_NAME.finditer(body)}
    body_no_names = _TABLE_NAME.sub(" ", body)
    figures = _figures(re.sub(r"(?i)\bpages?\s+\d+", " ", body_no_names)) - _figures(question)
    plain = [(chunk, _plain(chunk.text)) for chunk in cited]
    holding = [
        chunk for chunk, text in plain
        if any(re.search(rf"(?<![\w.,]){re.escape(f)}(?![\w])", text) for f in figures)
    ]
    record: dict = {}
    if figures and not holding:
        record["unsupported"] = sorted(figures)
    captions = {chunk.chunk_id: table_caption(chunk) for chunk in cited}
    verified_ids = {
        m.group(1).upper() for caption in captions.values() if caption for m in [_TABLE_NAME.search(caption)] if m
    }
    if verified_ids and named - verified_ids:
        record["misattributed"] = {"named": sorted(named - verified_ids), "cited_tables": sorted(verified_ids)}
    sources = []
    for chunk in holding:
        caption = captions.get(chunk.chunk_id)
        if caption:
            pages = _PAGES.search(chunk.location or "")
            line = f"{chunk.source_display_name}, {caption}" + (f" ({pages.group(1)})" if pages else "")
            if line not in sources:
                sources.append(line)
    if sources:
        record["sources"] = sources
    return record or None


def source_note(record: dict) -> str:
    """The application's own text for a `source_check` record: what it verified, or what it could not."""
    lines = []
    if "unsupported" in record:
        lines.append(
            "Note: none of the cited passages contains the figure(s) stated above "
            f"({', '.join(record['unsupported'])}); check the source before relying on them."
        )
    if "misattributed" in record:
        m = record["misattributed"]
        lines.append(
            f"Note: the answer names {', '.join('Table ' + n for n in m['named'])}, but the cited passages are from "
            f"{', '.join('Table ' + n for n in m['cited_tables'])}."
        )
    for source in record.get("sources", []):
        lines.append(f"Cited source: {source}")
    return "\n\n" + "\n".join(lines) if lines else ""


#: Added to the context of a question that asks for several documents.
MULTI_DOCUMENT_NOTE = (
    "Several documents are asked about. Passages of each are above. If the passages of one document do not show a "
    "requested fact, say that the retrieved passages do not show it; do not say the document lacks it.\n\n"
)

SOURCE_CONFLICT_NOTE = (
    "The passages above come from more than one document. If different documents state different values for the same "
    "fact (for example an earlier and a later edition), give each value with its own document's citation and say that the "
    "documents differ; do not choose one, average them or merge them, and never write a range such as \"X to Y\" "
    "across documents. If one document itself shows a value changed to another, say which is the earlier and which the later "
    "figure only as that document states it. Where only one document answers, answer from it.\n\n"
)

CROSSED_OUT_NOTE = (
    "Some passages carry the note [crossed out on the page] right after a figure or phrase. It means that text is crossed "
    "out in the document's own rendering. Quote such a figure together with that fact and the figure written beside it "
    "exactly as the passage gives them; the passage does not say which one is in force, so do not call either the current, "
    "effective, old or new one unless the passage itself says so. If the question needs the effective value and the "
    "passages do not state it, say that the document shows the figure crossed out and what stands next to it. Never "
    "give a figure that is not in the passages.\n\n"
)

_ABSENCE = re.compile(
    r"\b(?:does|do|did) not (?:specify|state|mention|provide|contain|include|give|list|say|show)\b"
    r"|\bnot (?:specified|stated|mentioned|provided|included|given|listed|available)\b|\bno (?:information|mention|data)\b"
    r"|\bnot explicitly\b|\bno [a-z ]{1,40}? (?:is|are|was|were) (?:explicitly )?(?:outlined|specified|stated|mentioned|provided|listed|described)\b",
    re.I,
)


ABSENCE_NOTE = (
    "Note: where the answer says something is not specified or provided, that describes the passages retrieved "
    "for this question; it does not establish that the document lacks the information."
)


def absence_note(answer: str) -> str:
    """The retrieval-limit note alone, for any answer (one document or several) that says something is not shown."""
    return "\n\n" + ABSENCE_NOTE if _ABSENCE.search(answer) else ""


def multi_document_note(answer: str, partial_name: str | None) -> str:
    """The application's own limitations for an answer about several documents: that "not shown" is about the passages
    retrieved and does not prove a document lacks the information, and, when only one document could be identified from
    the question, that the others were looked for among the other allowed documents."""
    lines = []
    if partial_name:
        lines.append(
            f"Note: only {partial_name} could be identified from the question; the other document(s) it asks about were "
            "not identified, so they were looked for among the other documents you may search."
        )
    if _ABSENCE.search(answer):
        lines.append(ABSENCE_NOTE)
    return "\n\n" + "\n".join(lines) if lines else ""
