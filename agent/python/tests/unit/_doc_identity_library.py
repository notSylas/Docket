"""Synthetic library for the M-B1b service-path tests and the flag-off comparison script.

Deliberately imports nothing from the M-B1 modules, so it also runs against commits that predate them."""
from __future__ import annotations

from pathlib import Path

from sqlalchemy import text

from docket.core.db.engine import get_session_factory
from docket.core.db.models import SourceStatus, VersionStatus
from docket.knowledge.index.base import ChunkRecord
from docket.knowledge.index.fts_index import FtsIndexWriter
from docket.knowledge.index.vector_index import LanceIndexWriter
from docket.inference.providers.gateway import FakeInferenceGateway
from docket.knowledge.documents import builder
from docket.intelligence.query import service as service_module
from test_hybrid_retrieval import _insert_metadata

HEAD = ("{title}\nThis {title_c} is made and entered into as of {date} by and between {a}, a Delaware corporation, "
        "and {b} LLC.")
BODY = "Termination and governing law. Either party may terminate on notice. Governing law is Ohio. Marker {m}."


def _doc(title, date, a, b, marker, body=None):
    return [HEAD.format(title=title.upper(), title_c=title, date=date, a=a, b=b),
            body or BODY.format(m=marker)]


ORION = _doc("Supply Agreement", "March 3, 2019", "Orion Works, Inc.", "Birch Holdings", "zqorionplain")
ORION_V2 = [ORION[0].replace("Delaware", "Nevada"), BODY.format(m="zqorionnear")]       # near duplicate: other bytes

# name -> (version id, source id, source status, version status, folder, chunks)
SPEC = {
    "ORION_03_03_2019-EX-1-SUPPLY AGREEMENT.txt": ("ev_o", "src_a", "ACTIVE", "READY", "/lib", ORION),
    "ORION_03_03_2019-EX-1-SUPPLY AGREEMENT(1).txt": ("ev_o1", "src_a", "ACTIVE", "READY", "/lib", ORION),
    "ORION_03_03_2019-EX-1-SUPPLY AGREEMENT-v2.txt": ("ev_ov2", "src_a", "ACTIVE", "READY", "/lib", ORION_V2),
    "TAMARIND_07_01_2016-EX-6-SERVICES AGREEMENT.txt": ("ev_s1", "src_a", "ACTIVE", "READY", "/lib",
                                                       _doc("Services Agreement", "July 1, 2016", "Tamarind Ltd.", "Ulmo", "zqsone")),
    "VETCH_07_02_2016-EX-7-SERVICES AGREEMENT.txt": ("ev_s2", "src_a", "ACTIVE", "READY", "/lib",
                                                    _doc("Services Agreement", "July 2, 2016", "Vetch Ltd.", "Wren", "zqstwo")),
    "YARROW_07_03_2016-EX-8-SERVICES AGREEMENT.txt": ("ev_s3", "src_a", "ACTIVE", "READY", "/lib",
                                                     _doc("Services Agreement", "July 3, 2016", "Yarrow Ltd.", "Zinnia", "zqsthree")),
    "HAZELNUT_01_10_2020-EX-1-SERVICES AGREEMENT.txt": ("ev_h1", "src_b", "ACTIVE", "READY", "/lib/sub",
                                                       _doc("Services Agreement", "January 10, 2020", "Hazelnut Systems, Inc.", "Quill", "zqhazone")),
    "HAZELNUT_02_11_2021-EX-2-LICENSE AGREEMENT.txt": ("ev_h2", "src_b", "ACTIVE", "READY", "/lib/sub",
                                                      _doc("Master License Agreement", "February 11, 2021", "Hazelnut Systems, Inc.", "Reed", "zqhaztwo")),
    "ASHWORTH_05_01_2018-(D)-PROMOTION AGREEMENT AND NANTZ COMMUNICATIONS, INC..txt": (
        "ev_p", "src_a", "ACTIVE", "READY", "/lib",
        _doc("Promotion Agreement", "May 1, 2018", "Ashworth Brands, Inc.", "Nantz Communications", "zqashworth")),
    "QUINCE_08_08_2012-EX-9-DISTRIBUTION AGREEMENT.txt": ("ev_rev", "src_r", "REVOKED", "READY", "/lib",
                                                         _doc("Distribution Agreement", "August 8, 2012", "Quince Co.", "Rowan", "zqquince")),
    "QUINCE_COPY_08_08_2012-EX-9-DISTRIBUTION AGREEMENT.txt": ("ev_twin", "src_a", "ACTIVE", "READY", "/lib",
                                                              _doc("Distribution Agreement", "August 8, 2012", "Quince Co.", "Rowan", "zqquince")),
    "ROWAN_01_01_2011-EX-10-DISTRIBUTION AGREEMENT.txt": ("ev_sup", "src_a", "ACTIVE", "SUPERSEDED", "/lib",
                                                         _doc("Distribution Agreement", "January 1, 2011", "Rowan Holdings", "Sedge", "zqrowan")),
    "GARNET_01_02_2013-EX-11-LICENSE AGREEMENT.txt": ("ev_gnew", "src_a", "ACTIVE", "READY", "/lib",
                                                      _doc("License Agreement", "January 2, 2013", "Garnet Media Ltd.", "Heath", "zqgarnetnew")),
}
OLD_GARNET = ("ev_gold", "src_a", "ACTIVE", "SUPERSEDED", "/lib",
              _doc("License Agreement", "January 2, 2013", "Garnet Media Ltd.", "Heath", "zqgarnetold"))
NAME = {v[0]: n for n, v in SPEC.items()}
NAME["ev_gold"] = "GARNET_01_02_2013-EX-11-LICENSE AGREEMENT.txt"      # same path as ev_gnew (a re-ingested file)
TWIN_PAIRS = (("ev_o", "ev_o1"), ("ev_rev", "ev_twin"))


def build_library(engine, tmp_path: Path, gateway: FakeInferenceGateway):
    """Real chunks + FTS5 + LanceDB + document layer for SPEC (plus the superseded Garnet predecessor)."""
    items = list(SPEC.items()) + [(NAME["ev_gold"], OLD_GARNET)]
    records: list[ChunkRecord] = []
    for name, (vid, sid, sstat, vstat, folder, chunks) in items:
        recs = [ChunkRecord(chunk_id=f"{vid}_{i}", source_id=sid, evidence_version_id=vid, evidence_unit_id=f"eu_{vid}_{i}",
                            chunk_recipe_id="rcp_1", ordinal=i, heading=None, text=t, content_hash=f"h_{vid}_{i}")
                for i, t in enumerate(chunks)]
        _insert_metadata(engine, recs, status=SourceStatus[sstat], version_status=VersionStatus[vstat])
        with engine.begin() as c:
            c.execute(text("UPDATE evidence_versions SET file_path=:p, source_mtime=100.0 WHERE id=:i"),
                      {"p": f"{folder}/{name}", "i": vid})
        records += recs
    with engine.begin() as c:                                 # byte-identical twins: same file hash, same chunk hashes
        for a, b in TWIN_PAIRS:
            c.execute(text("UPDATE evidence_versions SET content_hash='H_' || :a WHERE id IN (:a,:b)"), {"a": a, "b": b})
            for ordinal in (0, 1):
                c.execute(text("UPDATE chunks SET content_hash=:h WHERE evidence_version_id IN (:a,:b) AND ordinal=:o"),
                          {"h": f"C{ordinal}_{a}", "a": a, "b": b, "o": ordinal})
    FtsIndexWriter(engine).upsert(records, embeddings=None)
    writer = LanceIndexWriter(tmp_path / "lancedb")
    writer.upsert(records, embeddings=[gateway.embed(r.text) for r in records])
    builder.build_all(get_session_factory(engine))
    return writer._open_table()


class Spy:
    """Records every `hybrid_search` call of the service while delegating to the real one."""

    def __init__(self, monkeypatch):
        self.calls: list[dict] = []
        real = service_module.hybrid_search

        def spy(**kw):
            self.calls.append(kw)
            return real(**kw)

        monkeypatch.setattr(service_module, "hybrid_search", spy)

    def scopes(self):
        return [None if c.get("scope_version_ids") is None else list(c["scope_version_ids"]) for c in self.calls]


