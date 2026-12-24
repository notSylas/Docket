"""REG5 MT10: model-written LaTeX display math ($$ .. $$, \\[ .. \\], \\( .. \\)) is rewritten to one plain line before any check reads
the answer, and a withheld formula never leaves an empty block behind. Invented fixtures; no model."""

from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from docket.intelligence.query import citation_audit as ca
from docket.intelligence.query import enforcement
from docket.intelligence.query.latex import normalize_latex

TAG = "[sales.pdf #c1]"
PASSAGE = "| Region | Q3 |\n|---|---|\n| Bay | 65.0 |\n| Group | 664.3 |\n"
Q = "What share of group sales in Q3 does Bay represent?"


@pytest.mark.parametrize("raw", [
    "$$\n\\frac{65.0}{664.3} \\times 100 = 9.8\\%\n$$",
    "\\[ \\dfrac{65.0}{664.3} \\times 100 = 9.8\\% \\]",
    "\\( \\frac{65.0}{664.3} \\times 100 = 9.8\\% \\)",
    "$ \\frac{65.0}{664.3} \\times 100 = 9.8\\% $",
])
def test_every_math_delimiter_form_becomes_one_plain_line(raw):
    out = normalize_latex(f"The calculation is:\n{raw}\nDone {TAG}")
    assert "65.0/664.3 × 100 = 9.8%" in out
    assert not any(t in out for t in ("$", "\\[", "\\(", "\\frac", "\\%")) and TAG in out


def test_currency_and_citations_are_not_math():
    text = f"Costs rose from $5 to $6 {TAG} and a file named price$list.pdf"
    assert normalize_latex(text) == text


def test_a_formula_the_passages_support_passes_the_audit_after_normalisation():
    chunk = NS(chunk_id="c1", text=PASSAGE, citation_label=TAG, evidence_version_id="v1", source_display_name="sales.pdf",
               location="page 1", heading=None, title=None)
    answer = normalize_latex(f"Bay is 65.0 {TAG} of 664.3 {TAG}.\n$$\n\\frac{{65.0}}{{664.3}} \\times 100 = 9.8\\%\n$$")
    rec = ca.audit(answer, [chunk], allowed_version_ids={"v1"}, question=Q, retrieved=[("c1", PASSAGE)])
    assert "9.8" not in set(map(str, rec["checked"].get("unsupported_figures") or [])), rec["checked"]
    assert enforcement.withhold(answer, rec, Q) is None


def test_a_withheld_formula_leaves_no_empty_block_and_the_supported_sentence_stays():
    chunk = NS(chunk_id="c1", text=PASSAGE, citation_label=TAG, evidence_version_id="v1", source_display_name="sales.pdf",
               location="page 1", heading=None, title=None)
    raw = f"Bay is 65.0 {TAG} of 664.3 {TAG}.\n$$\n\\frac{{65.0}}{{664.3}} \\times 100 = 41.7\\%\n$$"
    rec = ca.audit(raw, [chunk], allowed_version_ids={"v1"}, question=Q, retrieved=[("c1", PASSAGE)])
    out = enforcement.withhold(raw, rec, Q)  # un-normalised on purpose: defence in depth
    assert out is not None and "41.7" not in out.text and "$$" not in out.text
    assert "65.0" in out.text
    out2 = enforcement.withhold(normalize_latex(raw), ca.audit(normalize_latex(raw), [chunk], allowed_version_ids={"v1"}, question=Q,
                                                                   retrieved=[("c1", PASSAGE)]), Q)
    assert out2 is not None and "41.7" not in out2.text and "$" not in out2.text and "65.0" in out2.text
