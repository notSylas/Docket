"""E7 qualification harness (preparation build; the full benchmark has NOT been run).

Run with the backend venv, in isolated mode, from anywhere:
  PY=backend/.venv/bin/python
  $PY -I evals/e7_qualification/harness.py verify-spec CORPUS            # second-pass re-extraction of every passage
  $PY -I evals/e7_qualification/harness.py import-corpus WORK CORPUS [--ids c01,f02]   # scratch library WORK/lib
  $PY -I evals/e7_qualification/harness.py run WORK RUNDIR [--ids ..] [--limit N] [--arms default,unified] [--seed 7]
  $PY -I evals/e7_qualification/harness.py check-corpus WORK [--ids ..]       # read-only: each document READY exactly once, hashes match the spec
  $PY -I evals/e7_qualification/harness.py grade-prep RUNDIR            # mechanical pre-grade -> RUNDIR/grade_prep.jsonl
  $PY -I evals/e7_qualification/harness.py summarize RUNDIR             # counts, latency, paired transitions
CORPUS = local-archive/e7-qualification-corpus-2026-12-02 (documents are git-excluded); RUNDIR under
local-archive/e7-qualification-runs/ (git-excluded). The candidate environment (candidate.json) is applied and verified
before anything runs; DOCKET_DATA_DIR is set to WORK/lib by this script and a real library is refused.
Both arms query the SAME library with the same model/settings; only unified_engine_enabled and table_query_enabled
differ. Per question the arm order is randomised (seeded, recorded in order.json). `run` resumes: finished (id, arm) pairs
in RUNDIR/raw.jsonl are skipped. Warm-up asks one throw-away question per arm before timing.
Reference answers and grading prepared by an AI assistant; NOT independently human-validated.
"""
import argparse
import hashlib
import json
import os
import random
import shutil
import statistics
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import candidate
import pregrade

SPEC = json.loads((HERE / "spec.json").read_text())
ITEMS = {q["id"]: q for q in SPEC["questions"]}


def select(ids, limit):
    chosen = [i for i in ITEMS if not ids or i in ids]
    return chosen[:limit] if limit else chosen


def guard_data_dir(work):
    d = Path(os.environ.get("DOCKET_DATA_DIR", ""))
    assert d == Path(work) / "lib", "DOCKET_DATA_DIR must be WORK/lib (scratch)"
    assert ".local/share/docket" not in str(d.resolve()), "refusing a real library"


def setup(work):
    os.environ["DOCKET_DATA_DIR"] = str(Path(work).resolve() / "lib")
    candidate.apply_env()
    guard_data_dir(Path(work).resolve())
    bad = candidate.verify()
    if bad:
        sys.exit("candidate deviates:\n" + "\n".join(bad))


def corpus_integrity(db_path, expected=None):
    """Deterministic, read-only check that a scratch library holds each corpus document exactly once.

    `db_path` is the library's SQLite file (opened read-only with plain sqlite3: nothing is migrated or written);
    `expected` maps file name -> sha256 (default: the spec's documents). Returns a list of problem strings, empty
    when the library is clean. Detects what silently skews retrieval: more than one registered source (a second
    import registers its folder again), the same file READY more than once (by path or by content hash), a READY
    version with no chunks or with chunks duplicated across versions, a document that is missing, failed, unexpected
    or whose stored hash differs from the spec. It reads only; it does not change how Docket de-duplicates."""
    import sqlite3

    expected = {n: d["sha256"] for n, d in SPEC["documents"].items()} if expected is None else expected
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        sources = con.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
        versions = con.execute("SELECT id, file_path, content_hash, status FROM evidence_versions").fetchall()
        chunks = dict(con.execute("SELECT evidence_version_id, COUNT(*) FROM chunks GROUP BY evidence_version_id").fetchall())
    finally:
        con.close()
    problems = []
    if sources != 1:
        problems.append(f"{sources} sources are registered (one import should register one)")
    ready = [v for v in versions if v[3] == "READY"]
    by_name, by_hash = defaultdict(list), defaultdict(list)
    for vid, path, chash, _status in ready:
        by_name[Path(path).name].append(vid)
        by_hash[chash].append(Path(path).name)
    for name, ids in sorted(by_name.items()):
        if len(ids) > 1:
            problems.append(f"{name}: {len(ids)} READY versions")
    for chash, names in sorted(by_hash.items()):
        if len(set(names)) > 1:
            problems.append(f"files with identical content are all READY: {sorted(set(names))}")
    for vid, path, chash, status in versions:
        name = Path(path).name
        if status != "READY":
            problems.append(f"{name}: version is {status}")
        elif not chunks.get(vid):
            problems.append(f"{name}: READY with no chunks")
        if expected and name not in expected:
            problems.append(f"{name}: not in the corpus spec")
        elif expected and status == "READY" and chash != expected[name]:
            problems.append(f"{name}: content hash differs from the spec")
    for name in sorted(expected or {}):
        if name not in by_name and not any(Path(p).name == name for _i, p, _c, _s in versions):
            problems.append(f"{name}: not in the library")
    return problems


def cmd_check_corpus(a):
    problems = corpus_integrity(Path(a.work).resolve() / "lib" / "docket.sqlite3", None if not a.ids else
                                {n: SPEC["documents"][n]["sha256"] for i in a.ids.split(",") for n in ITEMS[i]["docs"]})
    print("check-corpus:", "OK" if not problems else "\n  " + "\n  ".join(problems))
    sys.exit(1 if problems else 0)


def cmd_verify_spec(a):
    import build_spec
    root = Path(a.corpus)
    problems = []
    for q in SPEC["questions"]:
        for p in q["passages"]:
            r = build_spec.find(root, {k: p[k] for k in ("doc", "text", "kind")})
            if not r["found"]:
                problems.append((q["id"], "passage not re-found", p["text"][:50]))
            if build_spec.sha(root / "documents" / p["doc"]) != p["doc_sha256"]:
                problems.append((q["id"], "document hash changed", p["doc"]))
    for name, d in SPEC["documents"].items():
        if build_spec.sha(root / "documents" / name) != d["sha256"]:
            problems.append(("-", "document hash changed", name))
    print("verify-spec:", "OK" if not problems else problems)
    sys.exit(1 if problems else 0)


def cmd_import(a):
    setup(a.work)
    from docket.interfaces.cli.context import AppContext
    work, corpus = Path(a.work).resolve(), Path(a.corpus)
    ids = select(a.ids.split(",") if a.ids else None, None)
    names = sorted({d for i in ids for d in ITEMS[i]["docs"]})
    (work / "docs").mkdir(parents=True, exist_ok=True)
    for n in names:
        shutil.copy2(corpus / "documents" / n, work / "docs" / n)
        assert hashlib.sha256((work / "docs" / n).read_bytes()).hexdigest() == SPEC["documents"][n]["sha256"]
    ctx = AppContext()
    assert ctx.settings.structured_evidence
    manager = ctx.source_manager
    sources = manager.list_sources()
    source = sources[0] if sources else manager.register_source(work / "docs")
    started = time.time()
    result = ctx.pipeline.run_ingestion_for_source(source.id)
    print("import", result.status, "processed", result.files_processed, "failed", result.files_failed, "docs", len(names),
          "seconds", round(time.time() - started, 1), flush=True)


def build_services(ctx, arms):
    from docket.core.config import Settings
    from docket.services.query.service import QueryService
    services = {}
    for arm in arms:
        services[arm] = QueryService(engine=ctx.engine, table=ctx.vector_writer.table, gateway=ctx.gateway, resolver=ctx.resolver,
                                     settings=Settings(**candidate.arm_overrides(arm)), manifest_guard=ctx.index_manifest_guard)
    return services


def cmd_run(a):
    setup(a.work)
    ids_for_check = a.ids.split(",") if a.ids else None
    problems = corpus_integrity(Path(a.work).resolve() / "lib" / "docket.sqlite3", {
        n: SPEC["documents"][n]["sha256"] for i in select(ids_for_check, None) for n in ITEMS[i]["docs"]})
    if problems:
        sys.exit("library is not a clean copy of the corpus; refusing to run:\n  " + "\n  ".join(problems))
    from docket.core.db.models import EvidenceVersion, VersionStatus
    from docket.interfaces.cli.context import AppContext
    from docket.services.query.scope import QueryScope
    from docket.services.sources.documents import document_id_for
    from sqlalchemy import select as sa_select
    ctx = AppContext()
    run = Path(a.rundir)
    run.mkdir(parents=True, exist_ok=True)
    arms = a.arms.split(",")
    ids = select(a.ids.split(",") if a.ids else None, a.limit)
    rng = random.Random(a.seed)
    order_file = run / "order.json"
    if order_file.exists():
        order = json.loads(order_file.read_text())
    else:
        shuffled = ids[:]
        rng.shuffle(shuffled)
        order = {"seed": a.seed, "arms": arms, "questions": [{"id": i, "arm_order": rng.sample(arms, len(arms))} for i in shuffled]}
        order_file.write_text(json.dumps(order, indent=1))
    (run / "candidate_effective.json").write_text(json.dumps(candidate.effective(), indent=1, default=str))
    raw = run / "raw.jsonl"
    done = {(r["id"], r["config"]) for r in map(json.loads, raw.read_text().splitlines())} if raw.exists() else set()
    with ctx.session_factory() as session:
        versions = {v.file_path.rsplit("/", 1)[-1]: v for v in session.execute(
            sa_select(EvidenceVersion).where(EvidenceVersion.status == VersionStatus.READY)).scalars()}
    services = build_services(ctx, arms)
    retrieved_log = []
    for svc in services.values():  # harness-only observation of hybrid retrieval results; no behaviour change
        original = svc._hybrid

        def spy(*args, _original=original, **kwargs):
            out = _original(*args, **kwargs)
            retrieved_log.extend(getattr(rc, "chunk_id", None) for rc in out)
            return out
        svc._hybrid = spy
    for arm, svc in services.items():
        t = time.time()
        svc.ask("What is this library about?")  # warm-up, discarded
        print("warm", arm, round(time.time() - t, 1), flush=True)
    for position, entry in enumerate(order["questions"]):
        item = ITEMS[entry["id"]]
        scope = None
        if item["scope"]:
            v = versions[item["scope"]]
            scope = QueryScope.for_documents([document_id_for(v.source_id, v.file_path)])
        for slot, arm in enumerate(entry["arm_order"]):
            if arm not in services or (item["id"], arm) in done:
                continue
            retrieved_log.clear()
            started = time.time()
            try:
                r = services[arm].ask(item["question"], scope=scope)
                seen, retrieved = set(), []
                for cid in retrieved_log:
                    if cid and cid not in seen:
                        seen.add(cid)
                        ev = ctx.resolver.resolve(cid)
                        retrieved.append({"chunk_id": cid, "document": ev.source_display_name, "text": ev.text})
                row = {"answer": r.answer, "abstained": r.abstained, "mode": r.mode, "warnings": r.validation_warnings,
                       "table_query": r.table_query, "unified": r.unified, "doc_layer": r.doc_layer,
                       "latency_by_phase": r.latency_by_phase, "latency_s": r.latency_s, "completeness": r.completeness,
                       "dropped_chunk_ids": r.dropped_chunk_ids, "retrieved": retrieved,
                       "citations": [{"label": c.citation_label, "chunk_id": c.chunk_id, "document": c.source_display_name,
                                      "text": ctx.resolver.resolve(c.chunk_id).text} for c in r.citations]}
            except Exception as exc:  # noqa: BLE001
                row = {"error": f"{type(exc).__name__}: {exc}"}
            row.update(id=item["id"], config=arm, seconds=round(time.time() - started, 2), order_index=position, arm_position=slot,
                       ts=time.strftime("%Y-%m-%dT%H:%M:%S"), spec_sha256=SPEC["content_sha256"])
            with raw.open("a") as stream:
                stream.write(json.dumps(row, default=str) + "\n")
            print(item["id"], arm, row["seconds"], (row.get("unified") or {}).get("route"), "|",
                  (row.get("answer") or row.get("error") or "")[:110].replace("\n", " "), flush=True)
    print("DONE")


def rows_of(run):
    return [json.loads(line) for line in (Path(run) / "raw.jsonl").read_text().splitlines()]


def cmd_grade_prep(a):
    out = []
    for row in rows_of(a.rundir):
        out.append(pregrade.pregrade(ITEMS[row["id"]], row))
    (Path(a.rundir) / "grade_prep.jsonl").write_text("\n".join(json.dumps(o, default=str) for o in out) + "\n")
    print("grade-prep rows", len(out), Counter(o["provisional_label"] for o in out))


def cmd_summarize(a):
    run = Path(a.rundir)
    prep = {(g["id"], g["config"]): g for g in map(json.loads, (run / "grade_prep.jsonl").read_text().splitlines())}
    graded_file = run / "graded.json"  # {"id|config": {"semantic": {...}}} written by the AI grader
    graded = json.loads(graded_file.read_text()) if graded_file.exists() else {}
    labels = {}
    for key, mech in prep.items():
        sem = (graded.get(f"{key[0]}|{key[1]}") or {}).get("semantic")
        labels[key] = (pregrade.final_label(ITEMS[key[0]], mech, sem), True) if sem else (mech["provisional_label"], False)
    for arm in sorted({k[1] for k in prep}):
        mine = {k: v for k, v in labels.items() if k[1] == arm}
        secs = [prep[k]["seconds"] for k in mine if prep[k].get("seconds") is not None]
        print(f"== {arm}: n={len(mine)} labels(provisional unless graded)={dict(Counter(v[0] for v in mine.values()))}")
        if secs:
            print(f"   latency s: median {statistics.median(secs):.1f} mean {statistics.mean(secs):.1f} max {max(secs):.1f}")
        bycat = defaultdict(Counter)
        for k, v in mine.items():
            bycat[ITEMS[k[0]]["category"]][v[0]] += 1
        for cat, c in sorted(bycat.items()):
            print("   ", cat, dict(c))
    arms = sorted({k[1] for k in prep})
    if len(arms) == 2:
        trans = Counter()
        for i in {k[0] for k in prep}:
            if (i, arms[0]) in labels and (i, arms[1]) in labels:
                trans[(labels[(i, arms[0])][0], labels[(i, arms[1])][0])] += 1
        print("paired transitions", arms, dict(trans))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("verify-spec"); s.add_argument("corpus"); s.set_defaults(f=cmd_verify_spec)
    s = sub.add_parser("import-corpus"); s.add_argument("work"); s.add_argument("corpus"); s.add_argument("--ids"); s.set_defaults(f=cmd_import)
    s = sub.add_parser("run"); s.add_argument("work"); s.add_argument("rundir"); s.add_argument("--ids"); s.add_argument("--limit", type=int)
    s.add_argument("--arms", default="default,unified"); s.add_argument("--seed", type=int, default=7); s.set_defaults(f=cmd_run)
    s = sub.add_parser("check-corpus"); s.add_argument("work"); s.add_argument("--ids"); s.set_defaults(f=cmd_check_corpus)
    s = sub.add_parser("grade-prep"); s.add_argument("rundir"); s.set_defaults(f=cmd_grade_prep)
    s = sub.add_parser("summarize"); s.add_argument("rundir"); s.set_defaults(f=cmd_summarize)
    args = ap.parse_args()
    args.f(args)
