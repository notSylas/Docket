"""A retrieved table caption brings in its own table rows (`expand_table_captions`, flag pdf_table_caption_context)."""

from __future__ import annotations

import json

from sqlalchemy import Engine, text

from docket.core.config import Settings
from docket.core.db.models import VersionStatus
from docket.knowledge.index.base import ChunkRecord
from docket.knowledge.retrieval.hybrid import RankedChunk, expand_table_captions

from test_hybrid_retrieval import _insert_metadata

CAPTION = "## QUARTERLY TABLE I-A. Selected Indicators, All FDIC-Insured Institutions*"
BODY = "|  | 2023 | 2022 |\n|---|---|---|\n| Net interest margin (%) | 3.30 | 2.95 |"


def _library(engine: Engine, *, bodies: int = 2, version_status=VersionStatus.READY, context=("TABLE I-A.  Selected Indicators",)):
    """One unit (caption, `bodies` table chunks, a footnote) plus an unrelated unit; ordinals follow the page."""
    texts = [CAPTION] + [BODY.replace("3.30", f"3.3{n}") for n in range(bodies)] + ["* Excludes insured branches."]
    records = [
        ChunkRecord(chunk_id=f"chk_t{i}", source_id="src_1", evidence_version_id="ev_1", evidence_unit_id="eu_t",
                    chunk_recipe_id="rcp_1", ordinal=i, heading="QUARTERLY", text=body, content_hash=f"h_t{i}")
        for i, body in enumerate(texts)
    ] + [
        ChunkRecord(chunk_id=f"chk_o{i}", source_id="src_1", evidence_version_id="ev_1", evidence_unit_id="eu_o",
                    chunk_recipe_id="rcp_1", ordinal=10 + i, heading="OTHER", text=f"other prose {i}", content_hash=f"h_o{i}")
        for i in range(4)
    ]
    _insert_metadata(engine, records, version_status=version_status)
    with engine.begin() as conn:
        conn.execute(text("UPDATE evidence_units SET locator_json = :j WHERE id = 'eu_t'"),
                     {"j": json.dumps({"context": list(context), "heading_path": ["QUARTERLY"]})})
        for i in range(len(texts)):  # chunk text as written (the helper stores it too; make sure of it)
            conn.execute(text("UPDATE chunks SET text = :t WHERE id = :i"), {"t": texts[i], "i": f"chk_t{i}"})
    return [r.chunk_id for r in records]


def _ranked(*ids):
    return [RankedChunk(chunk_id=i, score=1.0 - n / 100) for n, i in enumerate(ids)]


def test_the_table_rows_of_a_retrieved_caption_follow_it_and_the_tail_makes_room(migrated_sqlite_engine):
    _library(migrated_sqlite_engine)
    ranked = _ranked("chk_o0", "chk_t0", "chk_o1", "chk_o2", "chk_o3")
    out = expand_table_captions(migrated_sqlite_engine, ranked, "What was the margin in 2021 according to Table I-A?", 5)
    assert [r.chunk_id for r in out] == ["chk_o0", "chk_t0", "chk_t1", "chk_t2", "chk_o1"]
    assert len(out) == 5 and "chk_t3" not in {r.chunk_id for r in out}  # footnote is not a table chunk


def test_a_caption_ranked_last_still_gets_its_rows(migrated_sqlite_engine):
    _library(migrated_sqlite_engine)
    ranked = _ranked("chk_o0", "chk_o1", "chk_o2", "chk_t0")
    out = expand_table_captions(migrated_sqlite_engine, ranked, "In Table I-A, what was the margin?", 4)
    assert [r.chunk_id for r in out] == ["chk_o0", "chk_o1", "chk_t0", "chk_t1"][:4] or {"chk_t0", "chk_t1"} <= {r.chunk_id for r in out}
    assert len(out) == 4 and "chk_t0" in {r.chunk_id for r in out}


def test_nothing_is_added_when_the_question_does_not_name_the_table(migrated_sqlite_engine):
    _library(migrated_sqlite_engine)
    ranked = _ranked("chk_o0", "chk_t0")
    assert expand_table_captions(migrated_sqlite_engine, ranked, "What was the margin in 2021?", 5) is ranked
    assert expand_table_captions(migrated_sqlite_engine, ranked, "What does Table II-A say?", 5) is ranked


def test_nothing_is_added_when_no_caption_chunk_was_retrieved_or_it_already_holds_rows(migrated_sqlite_engine):
    _library(migrated_sqlite_engine)
    q = "What was the margin according to Table I-A?"
    only_body = _ranked("chk_o0", "chk_t1")
    assert expand_table_captions(migrated_sqlite_engine, only_body, q, 5) is only_body
    footnote = _ranked("chk_t3")
    assert expand_table_captions(migrated_sqlite_engine, footnote, q, 5) is footnote


def test_added_rows_are_capped_and_never_widen_scope_or_status(migrated_sqlite_engine):
    _library(migrated_sqlite_engine, bodies=6)
    q = "According to Table I-A, what was the margin?"
    out = expand_table_captions(migrated_sqlite_engine, _ranked("chk_t0"), q, 12)
    assert [r.chunk_id for r in out] == ["chk_t0", "chk_t1", "chk_t2", "chk_t3"]  # 3 per caption
    ranked = _ranked("chk_t0")
    assert expand_table_captions(migrated_sqlite_engine, ranked, q, 12, scope_version_ids=["ev_other"]) is ranked


def test_a_version_that_is_not_servable_adds_nothing(migrated_sqlite_engine):
    _library(migrated_sqlite_engine, version_status=VersionStatus.FAILED)
    ranked = _ranked("chk_t0")
    assert expand_table_captions(migrated_sqlite_engine, ranked, "According to Table I-A, what was it?", 5) is ranked


def test_service_uses_it_only_with_the_flag():
    assert Settings().pdf_table_caption_context is False
