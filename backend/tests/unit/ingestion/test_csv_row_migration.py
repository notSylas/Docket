"""RR-CSV-1 migration and compatibility: a library indexed with cell-level CSV chunks, the upgrade to row-level
evidence, the explicit re-chunk, the rollback, and the provenance of a row chunk.

`_legacy_csv_blocks` is the cell-level parser exactly as it shipped before (`c06ad66`), used to build a "before" library.
"""
from __future__ import annotations

import csv
import io
import json
import re

import pytest
from sqlalchemy import select

from docket.core.db.models import Chunk, EvidenceUnit, EvidenceVersion, VersionStatus
from docket.infra.parsing import text_family
from docket.infra.parsing.recipes import FAMILY_TEXT, ChunkRecipe
from docket.infra.parsing.text_family import TextBlock
from docket.infra.retrieval.resolver import ChunkNotFoundError, EvidenceResolver
from docket.services.sources.scan import scan_folder

CSV = "region,month,units\nNorth,March,455\nSouth,\"Ma,rch\",310\n"
TXT = "Shipping reserve is 420 rupees.\n"


def _legacy_csv_blocks(text: str, *, has_header: bool | None = None) -> list[TextBlock]:
    try:
        dialect = csv.Sniffer().sniff(text[:65536], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.reader(io.StringIO(text, newline=""), dialect, strict=True))
    if not rows:
        return []
    if has_header is None:
        try:
            has_header = csv.Sniffer().has_header(text[:65536])
        except csv.Error:
            has_header = False
        # All-text, rectangular CSV is ambiguous: use named first-row
        # columns, recording the decision. Callers can explicitly opt out.
        if not has_header and len(rows) > 1:
            has_header = all(c.strip() and not re.fullmatch(r"[+\-\d., ]+", c) for c in rows[0])
    headers = rows[0] if has_header else []
    blocks = []
    for record, row in enumerate(rows, 1):
        for column, value in enumerate(row, 1):
            if not value.strip():
                continue
            name = headers[column - 1] if column <= len(headers) and headers[column - 1] else f"Column {column}"
            blocks.append(TextBlock(value, {
                "record": record, "column": column, "column_name": name,
                "delimiter": dialect.delimiter, "has_header": bool(has_header),
                "is_header": bool(has_header and record == 1),
                "heading_path": [f"Record {record}", name],
            }, "csv_cell"))
    return blocks


def _set_recipe(env, version: str) -> None:
    r = env.pipeline._recipes[FAMILY_TEXT]
    env.pipeline._recipes[FAMILY_TEXT] = ChunkRecipe(r.chunk_size, r.overlap, r.splitter, r.parser_name, version)


@pytest.fixture
def lib(env, monkeypatch):
    """A library indexed the OLD way (cell chunks, recipe parser_version 1), then 'upgraded' to the current code."""
    current_blocks = text_family._csv_blocks
    current_version = env.pipeline._recipes[FAMILY_TEXT].parser_version
    monkeypatch.setattr(text_family, "_csv_blocks", _legacy_csv_blocks)
    _set_recipe(env, "1")
    (env.folder / "sales.csv").write_text(CSV)
    (env.folder / "note.txt").write_text(TXT)
    scan_folder(env.folder)
    env.pipeline.run_ingestion_for_source(env.source.id)
    env.legacy = snapshot(env)
    monkeypatch.setattr(text_family, "_csv_blocks", current_blocks)
    _set_recipe(env, current_version)
    env.current_blocks, env.legacy_blocks, env.current_version = current_blocks, _legacy_csv_blocks, current_version
    return env


def snapshot(env):
    with env.session_factory() as s:
        rows = s.execute(select(Chunk.id, Chunk.text, Chunk.evidence_version_id, Chunk.source_id, EvidenceVersion.file_path)
                         .join(EvidenceVersion, EvidenceVersion.id == Chunk.evidence_version_id)).all()
        versions = {v.file_path.rsplit("/", 1)[-1]: (v.id, v.content_hash, v.status) for v in s.execute(select(EvidenceVersion)).scalars()}
    by_file: dict[str, dict[str, str]] = {}
    for cid, txt, _vid, _sid, fp in rows:
        by_file.setdefault(fp.rsplit("/", 1)[-1], {})[cid] = txt
    return {"chunks": by_file, "versions": versions}


def test_legacy_library_is_cell_level_and_stays_untouched_by_the_upgrade(lib):
    leg = lib.legacy
    assert sorted(leg["chunks"]["sales.csv"].values()) == sorted(["region", "month", "units", "North", "March", "455",
                                                                  "South", "Ma,rch", "310"])
    # Upgrading the code changes nothing by itself: a normal ingest of the same bytes is a no-op ...
    lib.pipeline.run_ingestion_for_source(lib.source.id)
    assert snapshot(lib)["chunks"] == leg["chunks"]
    # ... and the old chunks still resolve with their cell-level location.
    resolver = EvidenceResolver(lib.session_factory)
    cell = next(c for c, t in leg["chunks"]["sales.csv"].items() if t == "455")
    assert "Record 2, column units" in resolver.resolve(cell).location


def test_stale_notice_lists_the_csv_and_the_text_files_but_nothing_is_changed_by_a_dry_run(lib):
    stale = lib.pipeline.find_stale_versions(lib.source.id)
    assert sorted(c.path.name for c in stale) == ["note.txt", "sales.csv"]   # blast radius: the whole text family
    report = lib.pipeline.rechunk_source(lib.source.id, dry_run=True)
    assert len(report.candidates) == 2 and report.results == []
    assert snapshot(lib)["chunks"] == lib.legacy["chunks"]


def test_explicit_rechunk_keeps_identities_and_replaces_only_chunk_ids(lib):
    leg = lib.legacy
    report = lib.pipeline.rechunk_source(lib.source.id)
    assert [r.status for r in report.results] == ["ingested", "ingested"]
    now = snapshot(lib)
    assert now["versions"] == {k: (v[0], v[1], VersionStatus.READY) for k, v in leg["versions"].items()}  # same version ids/hashes
    rows = sorted(now["chunks"]["sales.csv"].values())
    assert rows == ["region,month,units\nNorth,March,455", 'region,month,units\nSouth,"Ma,rch",310']
    assert set(now["chunks"]["sales.csv"]) .isdisjoint(leg["chunks"]["sales.csv"])      # new chunk ids
    # the text file: identical text, but ALSO new chunk ids (documented cost of the family-wide recipe bump)
    assert sorted(now["chunks"]["note.txt"].values()) == sorted(leg["chunks"]["note.txt"].values())
    assert set(now["chunks"]["note.txt"]).isdisjoint(leg["chunks"]["note.txt"])
    resolver = EvidenceResolver(lib.session_factory)
    with pytest.raises(ChunkNotFoundError):
        resolver.resolve(next(iter(leg["chunks"]["sales.csv"])))                          # an old citation no longer resolves
    with lib.session_factory() as s:
        assert {c.evidence_version_id for c in s.execute(select(Chunk)).scalars()} == {v[0] for v in leg["versions"].values()}


def test_rollback_restores_the_original_cell_chunks_byte_for_byte_and_ids(lib, monkeypatch):
    lib.pipeline.rechunk_source(lib.source.id)
    monkeypatch.setattr(text_family, "_csv_blocks", lib.legacy_blocks)         # revert the code ...
    _set_recipe(lib, "1")                                                       # ... and its recipe version
    assert len(lib.pipeline.find_stale_versions(lib.source.id)) == 2
    lib.pipeline.rechunk_source(lib.source.id)
    assert snapshot(lib)["chunks"] == lib.legacy["chunks"]                      # same ids, same texts


def test_row_chunk_provenance_alignment_and_verbatim_text(lib):
    lib.pipeline.rechunk_source(lib.source.id)
    raw = (lib.folder / "sales.csv").read_text()
    resolver = EvidenceResolver(lib.session_factory)
    with lib.session_factory() as s:
        units = {u.id: json.loads(u.locator_json) for u in s.execute(select(EvidenceUnit)).scalars() if "record" in json.loads(u.locator_json)}
        chunks = [c for c in s.execute(select(Chunk)).scalars() if c.evidence_unit_id in units]
    assert sorted(units[c.evidence_unit_id]["record"] for c in chunks) == [2, 3]          # header is record 1
    for c in chunks:
        loc = units[c.evidence_unit_id]
        header, record = c.text.split("\n", 1)
        assert header in raw and record in raw                                             # verbatim substrings
        names = loc["column_names"]
        values = next(csv.reader(io.StringIO(record)))
        assert names == ["region", "month", "units"] == next(csv.reader(io.StringIO(header)))
        assert len(values) == len(names)                                                    # column-to-value alignment
        assert raw.splitlines()[loc["record"] - 1] == record                                 # record number = file record
        assert resolver.resolve(c.id).location.endswith(f"> Record {loc['record']}")
        assert resolver.resolve(c.id).source_display_name.endswith("sales.csv")


def test_evidence_inspector_read_for_row_and_legacy_cell_chunks_and_authorization(lib):
    """What the native Evidence Inspector receives (`evidence.get`): same fields as for any chunk, opaque `location`."""
    from docket.infra.retrieval.evidence_read import EvidenceReader

    reader = EvidenceReader(lib.session_factory)
    vid = lib.legacy["versions"]["sales.csv"][0]
    legacy_cell = next(c for c, t in lib.legacy["chunks"]["sales.csv"].items() if t == "455")
    before = reader.read(legacy_cell, [vid])                       # legacy library, before any re-chunk
    assert before["outcome"] == "ok" and before["passage"]["location"].endswith("Record 2, column units")

    lib.pipeline.rechunk_source(lib.source.id)
    assert reader.read(legacy_cell, [vid]) == {"outcome": "not_found"}   # old cell citation: no alias is recorded
    row_id = next(c for c, t in snapshot(lib)["chunks"]["sales.csv"].items() if t.endswith("North,March,455"))
    got = reader.read(row_id, [vid])
    assert got["outcome"] == "ok"
    p = got["passage"]
    assert p["location"].endswith("> Record 2") and p["heading"] == "Record 2" and p["evidence_version_id"] == vid
    assert p["text"] == "region,month,units\nNorth,March,455"
    assert [i["text"] for i in got["context_after"]] == ['region,month,units\nSouth,"Ma,rch",310']   # neighbour = next row
    assert reader.read(row_id, ["some-other-version"]) == {"outcome": "not_found"}                   # grant still enforced
