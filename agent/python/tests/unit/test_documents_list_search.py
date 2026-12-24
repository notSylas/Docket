"""`documents.list` server-side search, pagination and `ids` (synthetic rows, scratch SQLite, no models)."""
from __future__ import annotations

import io
import json
import time
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import insert

from docket.core.db.engine import get_session_factory
from docket.core.db.models import AuthorizedSource, EvidenceVersion, Source, SourceStatus, VersionStatus, Workspace
from docket.interfaces.worker import FEATURES, INVALID_PARAMS, build_methods, serve
from docket.knowledge.sources.documents import available_version_ids, document_id_for, list_documents

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


class Db:
    def __init__(self, engine):
        self.engine = engine
        self.sf = get_session_factory(engine)
        self._sources: set[str] = set()
        self._n = 0
        with self.sf() as s:
            s.add(Workspace(id="ws", name="ws"))
            s.add(AuthorizedSource(id="auth", workspace_id="ws", scope_path="/x"))
            s.commit()

    def source(self, sid, path, name=None, status=SourceStatus.ACTIVE):
        with self.sf() as s:
            s.add(Source(id=sid, workspace_id="ws", authorized_source_id="auth", source_type="local_folder", path=path,
                         status=status, display_name=name))
            s.commit()
        self._sources.add(sid)

    def docs(self, rows):
        """rows: (source_id, file_path, version_status[, vid])"""
        vals = []
        for row in rows:
            sid, path, vstatus = row[:3]
            self._n += 1
            vals.append(dict(id=row[3] if len(row) > 3 else f"ev_{self._n}", source_id=sid, file_path=path,
                             content_hash=f"h{self._n}", byte_size=1, observed_at=T0, parser_name="t",
                             parser_version="1", status=vstatus))
        with self.sf() as s:
            s.execute(insert(EvidenceVersion), vals)
            s.commit()
        return [document_id_for(r[0], r[1]) for r in rows]


@pytest.fixture
def db(migrated_sqlite_engine):
    return Db(migrated_sqlite_engine)


R = VersionStatus.READY


def names(out):
    return [d["name"] for d in out["documents"]]


def small(db):
    db.source("s1", "/data/Contracts", "Contracts")
    db.source("s2", "/data/Invoices", "Invoices")
    db.docs([
        ("s1", "/data/Contracts/Alpha.PDF", R), ("s1", "/data/Contracts/beta.txt", R),
        ("s1", "/data/Contracts/2024/Q1/gamma.docx", R), ("s2", "/data/Invoices/delta.pdf", R),
        ("s2", "/data/Invoices/2024/epsilon.xlsx", VersionStatus.PENDING),
    ])


# ---- shape, counts, ordering ---------------------------------------------------------------------------------------

def test_empty_library(db):
    out = list_documents(db.sf)
    assert out == {"documents": [], "total": 0, "library_total": 0, "has_more": False}
    assert list_documents(db.sf, query="x")["total"] == 0 and list_documents(db.sf, ids=["doc_x"])["documents"] == []


def test_order_is_name_then_folder_then_id_casefolded(db):
    small(db)
    assert names(list_documents(db.sf)) == ["Alpha.PDF", "beta.txt", "delta.pdf", "epsilon.xlsx", "gamma.docx"]
    db.source("s3", "/data/Z", "Z")
    db.docs([("s3", "/data/Z/same.txt", R), ("s3", "/data/Z/sub/same.txt", R), ("s3", "/data/Z/SAME.txt", R)])
    rows = [(d["name"], d["relative_dir"]) for d in list_documents(db.sf, query="same")["documents"]]
    assert [r[1] for r in rows] == ["", "", "sub"]


def test_pagination_stable_no_duplicates_no_gaps_and_offset_past_end(db):
    db.source("s1", "/d", "d")
    db.docs([("s1", f"/d/{'f' if i % 2 else 'F'}{i % 7}-{i}.txt", R) for i in range(100)])
    full = list_documents(db.sf, limit=500)
    assert full["total"] == 100 and not full["has_more"]
    for step in (1, 7, 10, 33, 100):
        seen, off = [], 0
        while True:
            p = list_documents(db.sf, limit=step, offset=off)
            assert p["total"] == 100 and p["library_total"] == 100
            seen += [d["document_id"] for d in p["documents"]]
            if not p["has_more"]:
                break
            off += step
        assert seen == [d["document_id"] for d in full["documents"]] and len(set(seen)) == 100
    past = list_documents(db.sf, limit=10, offset=1000)
    assert past["documents"] == [] and past["total"] == 100 and past["library_total"] == 100 and not past["has_more"]
    past = list_documents(db.sf, query="f", limit=10, offset=1000)
    assert past["documents"] == [] and past["total"] == 100 and not past["has_more"]


# ---- search ----------------------------------------------------------------------------------------------------------

def test_search_matches_name_folder_source_and_type_case_insensitively(db):
    small(db)
    assert names(list_documents(db.sf, query="alpha")) == ["Alpha.PDF"]
    assert names(list_documents(db.sf, query="  ALPHA  ")) == ["Alpha.PDF"]
    assert names(list_documents(db.sf, query="q1")) == ["gamma.docx"]                     # relative_dir
    assert names(list_documents(db.sf, query="2024")) == ["epsilon.xlsx", "gamma.docx"]
    assert names(list_documents(db.sf, query="invoices")) == ["delta.pdf", "epsilon.xlsx"]  # source name
    assert names(list_documents(db.sf, query="pdf")) == ["Alpha.PDF", "delta.pdf"]          # file type
    assert names(list_documents(db.sf, query="XLSX")) == ["epsilon.xlsx"]
    assert list_documents(db.sf, query="nothing-like-this")["documents"] == []


def test_the_source_root_directory_does_not_match_unless_it_is_the_source_name(db):
    db.source("s1", "/home/alice/vault", "Reports")
    db.docs([("s1", "/home/alice/vault/a.txt", R)])
    assert list_documents(db.sf, query="alice")["total"] == 0 and list_documents(db.sf, query="home")["total"] == 0
    assert list_documents(db.sf, query="reports")["total"] == 1 and list_documents(db.sf, query="vault")["total"] == 0


def test_totals_library_total_and_has_more(db):
    small(db)
    out = list_documents(db.sf, query="pdf", limit=1)
    assert (out["total"], out["library_total"], len(out["documents"]), out["has_more"]) == (2, 5, 1, True)
    out = list_documents(db.sf, query="pdf", limit=1, offset=1)
    assert (out["total"], out["library_total"], len(out["documents"]), out["has_more"]) == (2, 5, 1, False)
    assert list_documents(db.sf, query="", limit=2)["total"] == 5
    assert list_documents(db.sf, query="   ")["total"] == 5
    s1 = list_documents(db.sf, source_id="s1", query="pdf")
    assert (s1["total"], s1["library_total"]) == (1, 3)
    assert list_documents(db.sf, source_id="nope")["library_total"] == 0


def test_search_finds_a_document_beyond_the_first_page(db):
    db.source("s1", "/d", "d")
    db.docs([("s1", f"/d/doc{i:04d}.txt", R) for i in range(300)] + [("s1", "/d/zzz-needle.txt", R)])
    first = list_documents(db.sf, limit=50)
    assert "zzz-needle.txt" not in names(first)
    hit = list_documents(db.sf, query="needle", limit=50)
    assert names(hit) == ["zzz-needle.txt"] and hit["total"] == 1 and hit["library_total"] == 301


def test_unicode_and_case_folding(db):
    db.source("s1", "/d", "Café Büro")
    db.docs([("s1", "/d/Straße.txt", R), ("s1", "/d/ÉCOLE.txt", R), ("s1", "/d/日本語.pdf", R), ("s1", "/d/plain.txt", R)])
    assert names(list_documents(db.sf, query="école")) == ["ÉCOLE.txt"]
    assert names(list_documents(db.sf, query="ÉCOLE")) == ["ÉCOLE.txt"]
    assert names(list_documents(db.sf, query="strasse")) == ["Straße.txt"]       # ß folds to ss
    assert names(list_documents(db.sf, query="日本")) == ["日本語.pdf"]
    assert list_documents(db.sf, query="büro")["total"] == 4                      # source name
    assert list_documents(db.sf, query="BÜRO")["total"] == 4


@pytest.mark.parametrize("needle,expected", [("%", ["50%_off.txt"]), ("_", ["50%_off.txt", "a_b.txt"]),
                                             ("\\", ["back\\slash.txt"]), ("a_b", ["a_b.txt"]), ("a%b", []),
                                             ("50%_", ["50%_off.txt"]), ("x\\", [])])
def test_sql_wildcards_are_literal(db, needle, expected):
    db.source("s1", "/d", "d")
    db.docs([("s1", "/d/50%_off.txt", R), ("s1", "/d/a_b.txt", R), ("s1", "/d/axb.txt", R), ("s1", "/d/aab.txt", R),
             ("s1", "/d/back\\slash.txt", R), ("s1", "/d/plain.txt", R)])
    assert sorted(names(list_documents(db.sf, query=needle))) == sorted(expected)


# ---- ids -------------------------------------------------------------------------------------------------------------

def test_ids_returns_exactly_those_in_request_order_ignoring_paging_and_query(db):
    small(db)
    all_docs = list_documents(db.sf)["documents"]
    pick = [all_docs[3]["document_id"], "doc_" + "0" * 32, all_docs[0]["document_id"], all_docs[3]["document_id"]]
    out = list_documents(db.sf, ids=pick, query="zzz", limit=1, offset=5)
    assert [d["document_id"] for d in out["documents"]] == [all_docs[3]["document_id"], all_docs[0]["document_id"]]
    assert (out["total"], out["library_total"], out["has_more"]) == (2, 5, False)
    assert out["documents"][0] == all_docs[3]
    assert list_documents(db.sf, ids=["doc_" + "1" * 32])["documents"] == []


def test_non_servable_and_removed_documents_follow_the_old_rules(db):
    small(db)
    db.source("s9", "/gone", "Gone", SourceStatus.DELETED)
    db.docs([("s9", "/gone/x.txt", R), ("s1", "/data/Contracts/old.txt", VersionStatus.SUPERSEDED)])
    out = list_documents(db.sf)
    assert out["total"] == out["library_total"] == 5 and "x.txt" not in names(out) and "old.txt" not in names(out)
    assert list_documents(db.sf, query="gone")["total"] == 0


def test_latest_non_superseded_version_wins_and_totals_count_documents_not_versions(db):
    db.source("s1", "/d", "d")
    db.docs([("s1", "/d/a.txt", VersionStatus.SUPERSEDED, "ev_old"), ("s1", "/d/a.txt", R, "ev_new")])
    out = list_documents(db.sf, query="a.txt")
    assert out["total"] == out["library_total"] == 1 and out["documents"][0]["version_status"] == "ready"


# ---- worker protocol ---------------------------------------------------------------------------------------------

def rpc(db, params_list):
    ctx = SimpleNamespace(settings=SimpleNamespace(gen_model="m", embed_model="e"), session_factory=db.sf,
                          vector_writer=SimpleNamespace(table="T"), resolver=SimpleNamespace(resolve=lambda c: None),
                          engine=db.engine)
    methods = build_methods(ctx, lambda c, t: None)
    lines = [json.dumps({"jsonrpc": "2.0", "id": i, "method": "documents.list", "params": p})
             for i, p in enumerate(params_list)]
    out = io.StringIO()
    serve(methods, io.StringIO("\n".join(lines) + "\n"), out)
    return [m for m in map(json.loads, out.getvalue().splitlines()) if m.get("method") != "progress"]


def test_feature_flag_advertised():
    assert "documents.search.v1" in FEATURES and "documents.v1" in FEATURES


def test_worker_params_and_validation(db):
    small(db)
    ids = [document_id_for("s1", "/data/Contracts/beta.txt")]
    ok = rpc(db, [{"query": "pdf"}, {"query": None, "ids": None}, {"ids": ids}, {"query": "x" * 200}, {"query": ""},
                  {"query": "pdf", "limit": 1, "offset": 1}, {"ids": ids + ids}, {"ids": ["d%d" % i for i in range(50)]}])
    assert all("result" in m for m in ok), ok
    assert ok[0]["result"]["total"] == 2 and ok[0]["result"]["library_total"] == 5
    assert ok[1]["result"]["total"] == 5 and ok[2]["result"]["documents"][0]["name"] == "beta.txt"
    assert ok[5]["result"]["documents"][0]["name"] == "delta.pdf" and ok[5]["result"]["has_more"] is False
    bad = [{"query": 5}, {"query": ["a"]}, {"query": "x" * 201}, {"query": "a\0b"}, {"ids": []}, {"ids": "doc_x"},
           {"ids": [1]}, {"ids": [""]}, {"ids": ["a\0"]}, {"ids": ["x" * 201]}, {"ids": ["d%d" % i for i in range(51)]},
           {"ids": {"a": 1}}, {"limit": 0}, {"limit": 501}, {"limit": "5"}, {"offset": -1}, {"offset": 1.5},
           {"limit": True}, {"source_id": ""}, {"source_id": 3}]
    msgs = rpc(db, bad)
    assert [m["error"]["code"] for m in msgs] == [INVALID_PARAMS] * len(bad), msgs


def test_old_calls_still_work_and_gain_library_total(db):
    small(db)
    m = rpc(db, [{}, {"limit": 2, "offset": 1}, {"source_id": "s2"}])
    assert m[0]["result"]["total"] == 5 and m[0]["result"]["library_total"] == 5
    assert m[1]["result"]["has_more"] is True and len(m[1]["result"]["documents"]) == 2
    assert m[2]["result"]["total"] == 2


# ---- scale -----------------------------------------------------------------------------------------------------------

def _big(db, n):
    for k in range(5):
        db.source(f"b{k}", f"/data/big{k}", f"Big{k}")
    rows = []
    for i in range(n):
        k = i % 5
        sub = f"y{2000 + i % 25}/m{i % 12}"
        rows.append((f"b{k}", f"/data/big{k}/{sub}/file-{i:06d}-{uuid.uuid5(uuid.NAMESPACE_DNS, str(i)).hex[:6]}.{('pdf','txt','docx')[i % 3]}",
                     R if i % 11 else VersionStatus.FAILED))
    return db.docs(rows)


def _timed(fn):
    t = time.perf_counter()
    out = fn()
    return out, time.perf_counter() - t


def test_five_thousand_documents_list_search_page_and_ids_are_fast_and_correct(db):
    ids = _big(db, 5000)
    limit_s = 3.0
    out, t_list = _timed(lambda: list_documents(db.sf))
    assert out["total"] == out["library_total"] == 5000 and len(out["documents"]) == 200 and out["has_more"]
    out, t_deep = _timed(lambda: list_documents(db.sf, limit=100, offset=4950))
    assert len(out["documents"]) == 50 and not out["has_more"]
    out, t_q = _timed(lambda: list_documents(db.sf, query="file-004999", limit=10))
    assert out["total"] == 1 and out["library_total"] == 5000
    out, t_ext = _timed(lambda: list_documents(db.sf, query="docx"))
    assert out["total"] == len([i for i in range(5000) if i % 3 == 2]) and out["library_total"] == 5000
    out, t_src = _timed(lambda: list_documents(db.sf, query="big3", limit=500))
    assert out["total"] == 1000 and out["library_total"] == 5000
    pick = [ids[i] for i in (4999, 0, 2500, 17)]
    out, t_ids = _timed(lambda: list_documents(db.sf, ids=pick))
    assert [d["document_id"] for d in out["documents"]] == pick and out["library_total"] == 5000
    (groups, n), t_avail = _timed(lambda: available_version_ids(db.sf, pick + ["doc_" + "0" * 32]))
    assert n == len([i for i in (4999, 0, 2500, 17) if i % 11]) and len(groups) == 5
    seen = set()
    for off in range(0, 5000, 500):
        seen |= {d["document_id"] for d in list_documents(db.sf, limit=500, offset=off)["documents"]}
    assert seen == set(ids)
    for t in (t_list, t_deep, t_q, t_ext, t_src, t_ids, t_avail):
        assert t < limit_s, dict(list=t_list, deep=t_deep, q=t_q, ext=t_ext, src=t_src, ids=t_ids, avail=t_avail)
