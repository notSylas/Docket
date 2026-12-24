"""A retrieved statement heading brings in its table body (`expand_heading_bodies`, flag table_heading_body_expansion)."""

from __future__ import annotations

from docket.core.config import Settings
from docket.core.db.models import VersionStatus
from docket.knowledge.index.base import ChunkRecord
from docket.knowledge.retrieval.hybrid import RankedChunk, expand_heading_bodies

from test_hybrid_retrieval import _insert_metadata

HEAD = "## ACME, INC. Consolidated Statements of Activities Years ended June 30, 2024 and 2023"
ROW = "|  | 2024 | 2023 |\n|---|---|---|\n| Other income, net | 5,629,77{n} | 3,824,240 |"


def _library(engine, *, bodies=4, status=VersionStatus.READY):
    texts = [HEAD] + [ROW.format(n=n) for n in range(bodies)] + ["See accompanying notes."]
    recs = [ChunkRecord(chunk_id=f"chk_t{i}", source_id="src_1", evidence_version_id="ev_1", evidence_unit_id="eu_t",
                        chunk_recipe_id="rcp_1", ordinal=i, heading="ACME", text=t, content_hash=f"h{i}")
            for i, t in enumerate(texts)]
    recs += [ChunkRecord(chunk_id=f"chk_o{i}", source_id="src_1", evidence_version_id="ev_1", evidence_unit_id="eu_o",
                         chunk_recipe_id="rcp_1", ordinal=20 + i, heading="OTHER", text=f"prose {i}", content_hash=f"o{i}")
             for i in range(4)]
    _insert_metadata(engine, recs, version_status=status)


def _ranked(*ids):
    return [RankedChunk(chunk_id=i, score=1.0 - n / 100) for n, i in enumerate(ids)]


def test_heading_only_chunk_gets_its_body_bounded_and_audited(migrated_sqlite_engine):
    _library(migrated_sqlite_engine)
    audit = {}
    out = expand_heading_bodies(migrated_sqlite_engine, _ranked("chk_o0", "chk_t0", "chk_o1", "chk_o2", "chk_o3"), 5, audit=audit)
    assert [r.chunk_id for r in out] == ["chk_o0", "chk_t0", "chk_t1", "chk_t2", "chk_o1"]  # 2 per heading, tail makes room
    assert audit == {"chk_t0": ["chk_t1", "chk_t2"]}


def test_total_is_bounded_and_present_bodies_count(migrated_sqlite_engine):
    _library(migrated_sqlite_engine)
    out = expand_heading_bodies(migrated_sqlite_engine, _ranked("chk_t0", "chk_t1"), 12)
    assert [r.chunk_id for r in out] == ["chk_t0", "chk_t2", "chk_t1"]  # chk_t1 already there: only one more
    assert len(out) <= 2 + 4


def test_out_of_scope_or_unservable_version_is_never_added(migrated_sqlite_engine):
    _library(migrated_sqlite_engine)
    ranked = _ranked("chk_t0")
    assert expand_heading_bodies(migrated_sqlite_engine, ranked, 12, scope_version_ids=["ev_other"]) is ranked


def test_unservable_version_adds_nothing(migrated_sqlite_engine):
    _library(migrated_sqlite_engine, status=VersionStatus.FAILED)
    ranked = _ranked("chk_t0")
    assert expand_heading_bodies(migrated_sqlite_engine, ranked, 12) is ranked


def test_non_heading_chunks_add_nothing(migrated_sqlite_engine):
    _library(migrated_sqlite_engine)
    for ids in (("chk_t1",), ("chk_o0",), ("chk_t5",)):
        ranked = _ranked(*ids)
        assert expand_heading_bodies(migrated_sqlite_engine, ranked, 12) is ranked


def test_flag_default_off():
    assert Settings().table_heading_body_expansion is False
