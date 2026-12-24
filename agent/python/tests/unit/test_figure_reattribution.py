"""A figure the cited passages omit but a retrieved passage of the cited document prints is cited there (never trusted)."""
from types import SimpleNamespace as NS

from docket.intelligence.query import citation_audit
from docket.intelligence.query.reattribution import reattribute


def ev(cid, version, doc, text):
    return NS(chunk_id=cid, text=text, evidence_version_id=version, source_display_name=doc, citation_label=f"[{doc} #{cid[:8]}]")


ORIG_A = ev("chk_aaaaaaaa11", "v1", "orig.pdf", "Libraries budget summary for the original report.")
ORIG_B = ev("chk_bbbbbbbb22", "v1", "orig.pdf", "| Service | March 2025 |\n|---|---|\n| Libraries | 208 |")
REV_A = ev("chk_cccccccc33", "v2", "rev.docx", "| Service | March 2025 |\n|---|---|\n| Libraries | 310 |")
OTHER = ev("chk_dddddddd44", "v3", "other.pdf", "| Service | March 2025 |\n|---|---|\n| Libraries | 999 |")
Q = "By how much does the revised report change the March 2025 Libraries figure compared with the original?"
ANSWER = (f"The revised figure is 310 against 208 originally, a change of 102.\n\n{REV_A.citation_label}\n{ORIG_A.citation_label}")


def test_the_operand_is_cited_to_the_chunk_that_prints_it_and_the_audit_then_supports_it():
    answer, added = reattribute(ANSWER, [REV_A, ORIG_A], [REV_A, ORIG_A, ORIG_B, OTHER], Q)
    assert [a.chunk_id for a in added] == [ORIG_B.chunk_id]
    assert ORIG_B.citation_label in answer
    cited = [REV_A, ORIG_A, *added]
    rec = citation_audit.audit(answer, cited, allowed_version_ids={"v1", "v2"}, question=Q,
                               retrieved=[(e.chunk_id, e.text) for e in [REV_A, ORIG_A, ORIG_B, OTHER]])
    assert "numeric_unsupported" not in {v["code"] for v in rec["violations"]}


def test_without_reattribution_the_same_answer_is_unsupported():
    rec = citation_audit.audit(ANSWER, [REV_A, ORIG_A], allowed_version_ids={"v1", "v2"}, question=Q,
                               retrieved=[(e.chunk_id, e.text) for e in [REV_A, ORIG_A, ORIG_B]])
    assert "numeric_unsupported" in {v["code"] for v in rec["violations"]}


def test_a_figure_printed_only_in_a_document_the_answer_does_not_cite_is_not_attributed():
    answer = ANSWER.replace("208", "999").replace("102", "689")
    _, added = reattribute(answer, [REV_A, ORIG_A], [REV_A, ORIG_A, OTHER], Q)
    assert added == []


def test_a_figure_printed_nowhere_is_not_attributed_and_stays_unsupported():
    answer = ANSWER.replace("208", "777")
    out, added = reattribute(answer, [REV_A, ORIG_A], [REV_A, ORIG_A, ORIG_B, OTHER], Q)
    assert added == [] and out == answer
    rec = citation_audit.audit(out, [REV_A, ORIG_A], allowed_version_ids={"v1", "v2"}, question=Q,
                               retrieved=[(e.chunk_id, e.text) for e in [REV_A, ORIG_A, ORIG_B]])
    assert "numeric_unsupported" in {v["code"] for v in rec["violations"]}


def test_nothing_is_added_when_every_figure_is_already_printed_in_a_cited_passage():
    answer = f"The figure is 208.\n\n{ORIG_B.citation_label}"
    assert reattribute(answer, [ORIG_B], [ORIG_B, ORIG_A], Q) == (answer, [])
