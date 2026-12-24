"""Direction and version-role verification (`query.direction`): a comparison answer whose figures are all printed but whose DIRECTION or
VERSION ROLES contradict the cited passages is withheld. Invented synthetic fixtures (an imaginary borough budget), scripted model only."""

from __future__ import annotations

from types import SimpleNamespace as NS

import pytest
from sqlalchemy import text
from test_hybrid_retrieval import _insert_metadata

from docket.core.config import Settings
from docket.core.db.engine import get_session_factory
from docket.knowledge.index.base import ChunkRecord
from docket.knowledge.index.fts_index import FtsIndexWriter
from docket.knowledge.index.vector_index import LanceIndexWriter
from docket.inference.providers.gateway import FakeInferenceGateway
from docket.knowledge.retrieval.resolver import EvidenceResolver
from docket.intelligence.query import citation_audit as ca
from docket.intelligence.query import direction, enforcement
from docket.intelligence.query.service import QueryService

OLD_TXT = "Marlow Borough monitoring table\n| Service | Feb 2025 | Mar 2025 |\n|---|---|---|\n| Parks | 120 | 150 |\n| Harbour | 410 | 96 |\n"
NEW_TXT = "Marlow Borough monitoring table (restated)\n| Service | Feb 2025 | Mar 2025 |\n|---|---|---|\n| Parks | 120 | 150 |\n| Harbour | 410 | 301 |\n"
Q = "How does the revised monitoring report change the March 2025 Harbour figure compared with the original report?"


def chunk(cid, body, name, vid):
    return NS(chunk_id=cid, text=body, citation_label=f"[{name} #{cid}]", evidence_version_id=vid, source_display_name=name,
              location="page 1", heading=None, title=None)


OLD, NEW = chunk("co", OLD_TXT, "marlow_monitoring.pdf", "v_old"), chunk("cn", NEW_TXT, "marlow_monitoring_revised.docx", "v_new")
ROLES = {"v_old": "old", "v_new": "new"}


def audit(answer, question=Q, roles=ROLES, cited=(OLD, NEW)):
    tagged = answer
    return ca.audit(tagged, list(cited), allowed_version_ids={"v_old", "v_new"}, question=question,
                    retrieved=[(c.chunk_id, c.text) for c in cited], version_roles=roles)


def codes(rec):
    return {v["code"] for v in rec["violations"]}


T_OLD, T_NEW = f" {OLD.citation_label}", f" {NEW.citation_label}"

# the regression-3 style answer and its correct twin
WRONG = (f"The revised report changes the March 2025 Harbour figure by reducing it from 301 (original) to 96 (revised), a decrease of 205. "
         f"The original figure of 301 is in the revised report's table{T_NEW} and the revised figure of 96 is in the original report's table{T_OLD}. "
         f"The difference is 301 - 96 = 205.")
RIGHT = (f"The revised report changes the March 2025 Harbour figure by increasing it from 96 (original) to 301 (revised), an increase of 205. "
         f"The original figure of 96 is in the original report's table{T_OLD} and the revised figure of 301 is in the revised report's table{T_NEW}.")


def test_regression3_style_answer_is_flagged_and_enforcement_withdraws_it():
    rec = audit(WRONG)
    assert {"direction_contradicted", "version_role_mismatch"} & codes(rec)
    assert {"301", "96"} <= set(rec["checked"]["unsupported_figures"])
    out = enforcement.withhold(WRONG, rec, Q)
    assert out is not None and out.withdrawn and not any(ch.isdigit() for ch in out.text)


def test_the_correct_twin_is_accepted_untouched():
    rec = audit(RIGHT)
    assert not ({"direction_contradicted", "version_role_mismatch"} & codes(rec)), rec["violations"]
    assert enforcement.withhold(RIGHT, rec, Q) is None


def test_flipped_direction_alone_is_rejected_even_with_correct_roles():
    ans = f"The original figure of 96{T_OLD} became 301{T_NEW} in the revised report, a decrease from 96 to 301."
    assert "direction_contradicted" in codes(audit(ans))
    assert "direction_contradicted" not in codes(audit(ans.replace("a decrease", "an increase")))


def test_swapped_roles_alone_are_rejected_and_correct_roles_accepted():
    bad = f"The original figure is 301{T_NEW} and the revised figure is 96{T_OLD}."
    good = f"The original figure is 96{T_OLD} and the revised figure is 301{T_NEW}."
    assert "version_role_mismatch" in codes(audit(bad))
    assert "version_role_mismatch" not in codes(audit(good))


@pytest.mark.parametrize("order,word,flagged", [
    ("from 96 to 301", "increased", False), ("from 96 to 301", "decreased", True),
    ("from 301 to 96", "decreased", False), ("from 301 to 96", "rose", True),
    ("from 301 to 96", "fell", False), ("from 96 to 301", "fell", True),
])
def test_from_a_to_b_sign_both_orders(order, word, flagged):
    rec = audit(f"The Harbour figure {word} {order}{T_NEW}.", question="What was the Harbour figure in March 2025?", roles=None)
    assert ("direction_contradicted" in codes(rec)) is flagged


@pytest.mark.parametrize("claim,flagged", [
    ("301 is higher than 96", False), ("96 is higher than 301", True), ("96 is lower than 301", False), ("301 is lower than 96", True),
    ("301 is not higher than 96", True), ("96 is not higher than 301", False), ("301 exceeds 96", False), ("96 exceeds 301", True),
    ("301 is more than 96", False), ("96 is less than 301", False), ("96 is more than 301", True),
])
def test_comparatives_and_negation(claim, flagged):
    rec = audit(f"The Harbour March figures differ: {claim}{T_NEW}.", question="Compare the Harbour March figures.", roles=None)
    assert ("direction_contradicted" in codes(rec)) is flagged


def test_percent_change_sign():
    q = "What is the percent change in the Harbour figure?"
    assert "direction_contradicted" in codes(audit(f"It fell by 213.5% from 96 to 301{T_NEW}.", question=q, roles=None))
    assert "direction_contradicted" not in codes(audit(f"It rose by 213.5% from 96 to 301{T_NEW}.", question=q, roles=None))
    assert "direction_contradicted" in codes(audit(f"A 68.1% increase from 301 to 96{T_NEW}.", question=q, roles=None))


def test_answers_without_comparison_words_or_with_unrelated_uses_are_untouched():
    for ans in (f"The Harbour figure for March 2025 is 301{T_NEW}.",
                f"Harbour reports up to 301 in March 2025 and the lower bound of the Parks line is 150{T_NEW}.",
                f"Parks is 150{T_NEW}; the revised report restates Harbour as 301{T_NEW}.",
                f"More than 96 of the entries are in the original report{T_OLD}."):
        assert not ({"direction_contradicted", "version_role_mismatch"} & codes(audit(ans, question="What is Harbour in March 2025?"))), ans


def test_roles_unknown_means_no_role_checks():
    assert "version_role_mismatch" not in codes(audit(WRONG, roles={}))
    assert "version_role_mismatch" not in codes(audit(WRONG, roles=None))


def test_a_figure_printed_in_both_versions_is_not_a_role_mismatch():
    ans = f"The original figure of 150 and the revised figure of 150 for Parks agree{T_NEW}{T_OLD}."
    assert "version_role_mismatch" not in codes(audit(ans, question="Does Parks differ between original and revised?"))


# ------------------------------------------------------------------ through the real QueryService with a scripted model
@pytest.fixture()
def svc(migrated_sqlite_engine, tmp_path):
    eng = migrated_sqlite_engine
    gw = FakeInferenceGateway()
    records = []
    for vid, sid, cid, body, name in (("v_old", "src_m", "chk_old0000000000", OLD_TXT, "marlow_monitoring.pdf"),
                                     ("v_new", "src_m", "chk_new0000000000", NEW_TXT, "marlow_monitoring_revised.docx")):
        rec = ChunkRecord(chunk_id=cid, source_id=sid, evidence_version_id=vid, evidence_unit_id=f"eu_{vid}", chunk_recipe_id="rcp_1",
                          ordinal=0, heading=None, text=body, content_hash=f"h_{cid}")
        _insert_metadata(eng, [rec])
        with eng.begin() as c:
            c.execute(text("UPDATE evidence_versions SET file_path=:p WHERE id=:i"), {"p": f"/lib/{name}", "i": vid})
        records.append(rec)
    FtsIndexWriter(eng).upsert(records, embeddings=None)
    w = LanceIndexWriter(tmp_path / "lancedb")
    w.upsert(records, embeddings=[gw.embed(r.text) for r in records])
    sf = get_session_factory(eng)
    service = QueryService(engine=eng, table=w._open_table(), gateway=gw, resolver=EvidenceResolver(sf), top_k=8, settings=Settings())
    labels = {r.chunk_id: EvidenceResolver(sf).resolve(r.chunk_id).citation_label for r in records}
    return NS(service=service, gw=gw, old=labels["chk_old0000000000"], new=labels["chk_new0000000000"], sf=sf, engine=eng)


def ask(s, answer):
    s.gw.canned_response = answer
    return s.service.ask(Q)


def test_service_withholds_the_scripted_regression3_answer(svc):
    wrong = (f"The revised report changes the March 2025 Harbour figure by reducing it from 301 (original) to 96 (revised), a decrease of 205. "
             f"The original figure of 301 is in the revised report {svc.new} and the revised figure of 96 is in the original report {svc.old}. "
             f"The difference is 301 - 96 = 205.")
    r = ask(svc, wrong)
    assert r.abstained or not any(n in r.answer for n in ("301", "205", "decrease")), r.answer
    assert {"direction_contradicted", "version_role_mismatch"} & {v["code"] for v in r.answer_checks["violations"]}
    assert "205" not in r.answer


def test_service_keeps_the_correct_twin(svc):
    right = (f"The revised report increases the March 2025 Harbour figure from 96 (original) to 301 (revised), an increase of 205. "
             f"The original figure of 96 is in the original report {svc.old} and the revised figure of 301 is in the revised report {svc.new}.")
    r = ask(svc, right)
    assert not r.abstained and "301" in r.answer and "increase" in r.answer
    assert not ({"direction_contradicted", "version_role_mismatch"} & {v["code"] for v in r.answer_checks["violations"]})


def test_version_roles_from_stored_metadata(svc):
    cited = [NS(evidence_version_id="v_old", source_display_name="marlow_monitoring.pdf"),
             NS(evidence_version_id="v_new", source_display_name="marlow_monitoring_revised.docx")]
    assert direction.version_roles(svc.sf, cited) == {"v_new": "new", "v_old": "old"}
    plain_pair = [NS(evidence_version_id="v_old", source_display_name="a.pdf"), NS(evidence_version_id="v_new", source_display_name="b.pdf")]
    assert direction.version_roles(svc.sf, plain_pair) == {}          # nothing establishes an order: no guess
    with svc.engine.begin() as c:
        c.execute(text("UPDATE evidence_versions SET status='SUPERSEDED' WHERE id='v_old'"))
    assert direction.version_roles(svc.sf, plain_pair) == {"v_old": "old", "v_new": "new"}


def test_round_figures_are_reported_plainly_and_a_reversed_roles_answer_with_them_is_still_rejected():
    """REG5 TV04: a figure ending in zero (310) was printed as 3.1E+2 in the violation detail. Not a verdict change: the reversed
    roles answer is a legitimate rejection, the correct twin is accepted."""
    old = chunk("co", OLD_TXT.replace("96", "208"), "marlow_monitoring.pdf", "v_old")
    new = chunk("cn", NEW_TXT.replace("301", "310"), "marlow_monitoring_revised.docx", "v_new")
    to, tn = f" {old.citation_label}", f" {new.citation_label}"
    wrong = (f"The revised report reduces the March 2025 Harbour figure from 310 (original) to 208 (revised), a decrease of 102. "
             f"310 is in the revised table{tn} and 208 in the original table{to}.")
    right = (f"The revised report raises the March 2025 Harbour figure from 208 (original) to 310 (revised), an increase of 102. "
             f"208 is in the original table{to} and 310 in the revised table{tn}.")
    rec = audit(wrong, cited=(old, new))
    assert {"direction_contradicted", "version_role_mismatch"} & codes(rec)
    assert all("E+" not in v.get("detail", "") for v in rec["violations"])
    assert not ({"direction_contradicted", "version_role_mismatch"} & codes(audit(right, cited=(old, new))))


def test_a_wrong_direction_about_the_difference_alone_is_withheld_after_swapped_labels():
    """The observed shape: one sentence swaps the version labels, the next states only a direction and the difference. The
    versions that print each figure fix old -> new, so withdrawing the first sentence must not leave the second standing."""
    lead = f"The figure was 301{T_OLD} in the original and 96{T_NEW} in the revised report. "
    wrong = f"{lead}The revised report reduces this figure by 205 compared with the original.{T_NEW}{T_OLD}"
    rec = audit(wrong)
    assert "direction_contradicted" in codes(rec), rec
    out = enforcement.withhold(wrong, rec, Q)
    assert out is not None and "205" not in out.text
    right = f"The revised report increases this figure by 205 compared with the original.{T_NEW}{T_OLD}"
    assert "direction_contradicted" not in codes(audit(f"{lead}{right}"))
