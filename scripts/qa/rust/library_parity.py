#!/usr/bin/env python3
"""`documents.list`, `sources.list` and `evidence.get`: the Python worker and the Rust reader over one synthetic library.

The library is built in a scratch folder with awkward cases (equal folder names, non-ASCII names, failed files, jobs,
queue rows, long text, aliases, every version and source state), then both sides answer the same requests and the JSON
must be equal. Also checks when start-up recovery is judged needed. No model, no daemon.

    cargo build -p docket-knowledge --example library_read
    PYTHONPATH=agent/python/src agent/python/.venv/bin/python scripts/qa/rust/library_parity.py BUILD/examples/library_read
"""
import datetime as dt, json, pathlib, random, shutil, subprocess, sys, tempfile, types

from sqlalchemy import text

from docket.core.db.engine import get_engine, get_session_factory
from docket.core.db import models as m
from docket.interfaces.cli.context import ensure_schema
from docket.interfaces.worker import build_methods
from docket.knowledge.sources.documents import document_id_for
from docket.knowledge.sources.manager import SourceManager
from docket.knowledge.sources.readiness import ReadinessService

WHEN = dt.datetime(2026, 11, 20, 9, 30, 0)
REASONS = [
    None, "", "Password-protected", "file is encrypted", "failed to parse /a/b/c.pdf for source src_1: bad xref table",
    "Traceback (most recent call last):\n  x", "Unsupported file format: .doc", "No text content in file", "timed out",
    "MemoryError: out of memory", "Permission denied: /home/x/y/z.txt", "No such file or directory", "File too large",
    "LibreOffice conversion timed out", "boom ev_0123abc while reading C:\\Users\\x\\y.docx", "  spaced \n\n  out  ",
    "x" * 300, "Could not be read", "Other file types Docket does not read", "odd reason",
]
NAMES = ["a.txt", "B.TXT", "Straße.pdf", "straße2.PDF", "ﬁle.docx", ".hidden", "no_extension", "old.doc", "x y.tar.gz",
         "Σίσυφος.csv", "100%_done.md", "under_score.md", "İstanbul.txt", "[bracket]#.txt"]


def build(data: pathlib.Path):
    data.mkdir(parents=True)
    ensure_schema(data / "docket.sqlite3")
    engine = get_engine(data / "docket.sqlite3")
    factory = get_session_factory(engine)
    rng = random.Random(7)
    S, V = m.SourceStatus, m.VersionStatus
    with factory() as db:
        db.add_all([m.Workspace(id="ws", name="w"), m.ChunkRecipe(
            id="r", chunk_size=1, overlap=0, splitter="s", parser_name="p", parser_version="1")])
        db.add(m.AuthorizedSource(id="auth", workspace_id="ws", scope_path="/lib"))
        sources = [("s1", "/lib/work/docs", S.ACTIVE, None), ("s2", "/lib/home/docs", S.ACTIVE, None),
                   ("s3", "/lib/other", S.ACTIVE, "  Named  "), ("s4", "/lib/gone", S.MISSING, None),
                   ("s5", "/lib/revoked", S.REVOKED, None), ("s6", "/lib/deleted", S.DELETED, None),
                   ("s7", "/lib/tomb", S.TOMBSTONED, None), ("s8", "/lib/empty", S.ACTIVE, None)]
        for sid, path, status, label in sources:
            db.add(m.Source(id=sid, workspace_id="ws", authorized_source_id="auth", source_type="local_folder",
                            path=path, status=status, display_name=label))
        db.flush()
        chunks = []
        n = 0
        for sid, path, *_ in sources[:-1]:
            for i, name in enumerate(NAMES):
                sub = ["", "sub/", "sub/deeper/"][i % 3]
                file_path = None if (sid, i) == ("s3", 0) else f"{path}/{sub}{name}"
                for age in range(1 + (i % 2)):
                    n += 1
                    vid = f"ev_{n:04d}"
                    status = V.SUPERSEDED if age else rng.choice([V.READY, V.READY, V.TEXT_READY, V.PENDING, V.FAILED])
                    db.add(m.EvidenceVersion(
                        id=vid, source_id=sid, file_path=file_path, content_hash=vid, byte_size=1, parser_name="p",
                        parser_version="1", status=status, failure_reason=REASONS[n % len(REASONS)],
                        observed_at=WHEN + dt.timedelta(seconds=n, microseconds=0 if n % 3 else 5)))
                    kind, locator = rng.choice([
                        ("section", {"heading_path": ["One [1]", "Two"], "context": ["Table 3: sums"]}),
                        ("table_row", {"sheet": "S 1", "range": "A1:B2"}), ("record", {"record": 4, "column_name": "c"}),
                        ("section", {"line_start": 1, "line_end": 9, "part": 1, "of": 2}),
                        ("notes", {"slide": 2, "shape_name": "n"}),
                        ("mail_message", {"message_index": 1, "byte_offset": 0, "chunks": []}), ("section", None)])
                    db.add(m.EvidenceUnit(id=f"eu_{n}", evidence_version_id=vid, unit_index=0, content_hash="h",
                                          unit_kind=kind, locator_json=json.dumps(locator) if locator else None))
                    for k in range(0 if n % 11 == 0 else rng.randint(1, 9)):
                        size = rng.choice([10, 1999, 2001, 3999, 4001, 9000])
                        body = " ".join(rng.choice(["alpha", "béta", "γ", "\n", "  ", "d" * 30])
                                        for _ in range(size // 5))[:size]
                        cid = f"c_{n}_{k}"
                        db.add(m.Chunk(id=cid, source_id=sid, evidence_version_id=vid, evidence_unit_id=f"eu_{n}",
                                       chunk_recipe_id="r", ordinal=k, heading=rng.choice([None, "", "H [x]", "h" * 600]),
                                       text=body, content_hash=cid, page_start=rng.choice([None, 2]),
                                       page_end=rng.choice([None, 2, 3]), provisional=status == V.TEXT_READY))
                        chunks.append((cid, vid, body))
        db.flush()
        for old, (new, vid, _) in zip(["old_a", "old_b", "old_c", "old_d"], rng.sample(chunks, 4)):
            db.add(m.ChunkAlias(old_chunk_id=old, new_chunk_id=new, evidence_version_id=vid))
        db.add(m.ChunkAlias(old_chunk_id="old_none", new_chunk_id=None, evidence_version_id="ev_0001"))
        for j, (sid, status, stats) in enumerate([
                ("s1", m.IngestionJobStatus.PARTIAL, {"skipped_counts": {"ignored": 3, "unsupported_other": "2"}}),
                ("s2", m.IngestionJobStatus.RUNNING, {"skipped_counts": {}}),
                ("s3", m.IngestionJobStatus.SUCCEEDED, {"skipped_counts": {"ignored": 0}}),
                ("s3", m.IngestionJobStatus.FAILED, {"nothing": 1})]):
            db.add(m.IngestionJob(id=f"job_{j}", source_id=sid, status=status, stats_json=json.dumps(stats),
                                  started_at=WHEN + dt.timedelta(hours=j)))
            db.flush()
            for k, reason in enumerate(REASONS):
                db.add(m.IngestionFileResult(job_id=f"job_{j}", path=f"f{k}", failure_reason=reason,
                                             outcome=["ingested", "skipped", "failed", "weird"][(j + k) % 4 if j < 2 else k % 3]))
        for k, (sid, state) in enumerate([("s1", "dead"), ("s2", "queued"), ("s2", "running"), ("s3", "done")]):
            db.execute(text("INSERT INTO ingest_queue (id, source_id, file_path, tier, state) VALUES "
                            "(:i, :s, :p, 1, :st)"), {"i": f"q{k}", "s": sid, "p": f"p{k}", "st": state})
        db.commit()
    return factory, chunks


def requests(factory, chunks):
    rng = random.Random(3)
    out = [("sources.list", {}), ("documents.list", {})]
    for query in ["", "  ", "a", "TXT", "straße", "STRASSE", "file", "σίσυφοσ", "%", "_", "sub/deep", "docs (work)",
                  "named", "pdf", "istanbul", "nothing-matches", "#"]:
        out.append(("documents.list", {"query": query}))
        out.append(("documents.list", {"query": query, "limit": 3, "offset": 2, "source_id": "s1"}))
    for source in ["s1", "s3", "s4", "s6", "s8", "nope"]:
        out.append(("documents.list", {"source_id": source, "limit": 500}))
    ids = [document_id_for("s1", f"/lib/work/docs/{NAMES[0]}"), document_id_for("s2", f"/lib/home/docs/sub/{NAMES[1]}"),
           "doc_unknown"]
    out.append(("documents.list", {"ids": ids + ids}))
    out.append(("documents.list", {"ids": ids, "source_id": "s2", "query": "zzz", "limit": 1}))
    every = sorted({v for _, v, _ in chunks})
    targets = [c for c, _, _ in chunks] + ["old_a", "old_b", "old_c", "old_d", "old_none", "absent"]
    bodies = {c: b for c, _, b in chunks}
    for chunk in targets:
        allowed = every if rng.random() < 0.85 else rng.sample(every, 3)
        params = {"chunk_id": chunk, "allowed_version_ids": allowed,
                  "before": rng.randint(0, 3), "after": rng.randint(0, 3)}
        if rng.random() < 0.5:
            body = bodies.get(chunk, "x")
            excerpt = "\n".join(" ".join(line.split()) for line in body.splitlines() if line.split())[:400]
            params["answer_excerpt"] = excerpt if rng.random() < 0.8 else excerpt[:20]
        out.append(("evidence.get", params))
    return out


def main() -> int:
    reader = pathlib.Path(sys.argv[1]).resolve()
    base = pathlib.Path(tempfile.mkdtemp(prefix="dk-library-parity-"))
    data = base / "data"
    try:
        factory, chunks = build(data)
        context = types.SimpleNamespace(
            settings=types.SimpleNamespace(data_dir=data, sqlite_path=data / "docket.sqlite3"), session_factory=factory,
            source_manager=SourceManager(factory), readiness=ReadinessService(factory))
        methods = build_methods(context, None)
        asked = requests(factory, chunks)
        asked += [("recovery_needed", {})]
        rust = subprocess.run([str(reader), str(data)], input="".join(
            json.dumps({"method": a, "params": b}) + "\n" for a, b in asked), capture_output=True, text=True, check=True)
        replies = [json.loads(line) for line in rust.stdout.split("\n") if line]
        assert len(replies) == len(asked), rust.stderr[-2000:]

        def steady(value):
            if isinstance(value, dict):
                return {k: steady(v) for k, v in value.items() if k != "snapshot_ms"}
            return [steady(v) for v in value] if isinstance(value, list) else value

        different, seen = [], {}
        for (method, params), got in zip(asked[:-1], replies):
            want = json.loads(json.dumps(methods[method](params, lambda *_: None)))
            seen[want.get("outcome", method)] = seen.get(want.get("outcome", method), 0) + 1
            if steady(want) != steady(got):
                different.append((method, params, want, got))
        for method, params, want, got in different[:5]:
            print(method, {k: v for k, v in params.items() if k != "allowed_version_ids"})
            print(" python", json.dumps(want, ensure_ascii=False)[:900])
            print(" rust  ", json.dumps(got, ensure_ascii=False)[:900])

        def needed():
            run = subprocess.run([str(reader), str(data)], input='{"method":"recovery_needed","params":{}}\n',
                                 capture_output=True, text=True, check=True)
            return json.loads(run.stdout)

        # No imports folder; then a managed folder with each thing recovery settles.
        cases = {"nothing": needed()}
        (data / "imports").mkdir()
        cases["empty folder"] = needed()
        (data / "imports" / ".import-1.tmp").write_text("x")
        cases["stale copy"] = needed()
        (data / "imports" / ".import-1.tmp").unlink()
        with factory() as db:
            db.execute(text("UPDATE evidence_versions SET status='PENDING', file_path=:p WHERE id='ev_0001'"),
                       {"p": str(data / "imports" / "a.txt")})
            db.commit()
        cases["interrupted import"] = needed()
        (data / "removals").mkdir()
        (data / "removals" / ("doc_" + "0" * 32 + ".json")).write_text("{}")
        cases["interrupted removal"] = needed()
        shutil.rmtree(data / "removals")
        shutil.rmtree(data / "imports")
        with factory() as db:
            db.execute(text("UPDATE alembic_version SET version_num='old'"))
            db.commit()
        cases["old schema"] = needed()
        expected = {"nothing": None, "empty folder": None, "stale copy": "stale_copy",
                    "interrupted import": "pending_import", "interrupted removal": "pending_removal",
                    "old schema": "schema"}
        print(json.dumps({"requests": len(asked) - 1, "different": len(different), "outcomes": seen, "recovery": cases}))
        return 0 if not different and cases == expected else 1
    finally:
        shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
