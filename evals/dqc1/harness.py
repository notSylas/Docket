"""dqc1 harness: frozen 120-question qualification (100 answerable + 20 unanswerable / authorization controls).

Run with the backend venv, in isolated mode (PY=backend/.venv/bin/python; H=evals/dqc1/harness.py):
  $PY -I $H import-corpus WORK CORPUS            # CORPUS = local-archive/dqc1-2026-12-05; scratch library WORK/lib, all 25 documents
  $PY -I $H check-corpus WORK                    # read-only: each document READY exactly once, hashes match the spec
  $PY -I $H run WORK RUNDIR --stage checkpoint   # the 30 early questions (arm adaptive), then a gate summary and stop
  $PY -I $H run WORK RUNDIR --stage rest         # the remaining 90 questions (arm adaptive), selection.json run order
  $PY -I $H run WORK RUNDIR --stage paired       # the 12 paired questions with arm think_on (adaptive thinking off)
  $PY -I $H run WORK RUNDIR --ids a01,b02 [--arm adaptive|think_on]   # any subset (stage 'custom')
  $PY -I $H grade-prep RUNDIR                    # mechanical pre-grade -> RUNDIR/grade_prep.jsonl
  $PY -I $H summarize RUNDIR                     # latency P50/P95/max, generation-call stats, labels, paired transitions
The candidate environment (candidate.json) is applied and verified, backend/src must be clean in git, and
DOCKET_DATA_DIR is forced to WORK/lib (a real library is refused) before anything runs. One run per (question, arm), no
retries: `run` resumes and skips every finished (id, arm) pair, including pairs that ended in an error row. Every
generate/generate_stream call goes through a counting wrapper; each raw row stores gen_calls and gen_seconds. A warm-up
question per process is asked first and discarded. Test hook: DQC1_STUB=1 swaps the model gateway for a deterministic
stub (no model call at all); DQC1_SPEC / DQC1_SELECTION point at alternative spec and selection files.
Reference answers and grading prepared by an AI assistant; NOT independently human-validated.
"""
import argparse
import hashlib
import json
import math
import os
import shutil
import statistics
import sys
import threading
import time
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import candidate  # noqa: E402
import pregrade  # noqa: E402

SPEC_PATH = Path(os.environ.get("DQC1_SPEC") or HERE / "spec.json")
SEL_PATH = Path(os.environ.get("DQC1_SELECTION") or HERE / "selection.json")
STAGE_ARM = {"checkpoint": "dqc1", "rest": "dqc1"}
WARMUP_QUESTION = "What is this library about?"


def _load(path):
    if not path.exists():
        sys.exit(f"missing {path}: run build_spec.py first")
    return json.loads(path.read_text())


SPEC = _load(SPEC_PATH) if SPEC_PATH.exists() else {"questions": [], "documents": {}, "content_sha256": None}
ITEMS = {q["id"]: q for q in SPEC["questions"]}


def selection():
    return _load(SEL_PATH)


# -- safety ---------------------------------------------------------------------------------------------------------------

def guard_data_dir(work):
    d = Path(os.environ.get("DOCKET_DATA_DIR", ""))
    assert d == Path(work) / "lib", "DOCKET_DATA_DIR must be WORK/lib (scratch)"
    assert ".local/share/docket" not in str(d.resolve()), "refusing a real library"
    assert Path(work).resolve() != Path.home() / ".local" / "share" / "docket", "refusing a real library"


def setup(work):
    os.environ["DOCKET_DATA_DIR"] = str(Path(work).resolve() / "lib")
    candidate.apply_env()
    guard_data_dir(Path(work).resolve())
    bad = candidate.verify()
    if bad:
        sys.exit("candidate deviates:\n" + "\n".join(bad))
    rec = candidate.run_record()
    print("candidate.json sha256", rec["candidate_sha256"], "| git", rec["git_commit"][:10], "| backend/src",
          "clean" if rec["backend_src_clean"] else "DIRTY", flush=True)
    return rec


# -- corpus ---------------------------------------------------------------------------------------------------------------

def corpus_integrity(db_path, expected=None):
    """Deterministic, read-only check that a scratch library holds each corpus document exactly once.

    `db_path` is the library's SQLite file (opened read-only with plain sqlite3: nothing is migrated or written);
    `expected` maps file name -> sha256 (default: the spec's documents). Returns a list of problem strings, empty
    when the library is clean. Detects what silently skews retrieval: more than one registered source, the same file
    READY more than once (by path or by content hash), a READY version with no chunks, a document that is missing,
    failed, unexpected or whose stored hash differs from the spec. It reads only."""
    import sqlite3

    expected = {n: d["sha256"] for n, d in SPEC["documents"].items()} if expected is None else expected
    if not Path(db_path).exists():
        return [f"no library at {db_path}"]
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
    problems = corpus_integrity(Path(a.work).resolve() / "lib" / "docket.sqlite3")
    print("check-corpus:", "OK" if not problems else "\n  " + "\n  ".join(problems))
    sys.exit(1 if problems else 0)


# -- gateway wrappers -----------------------------------------------------------------------------------------------------

class StubGateway:
    """Deterministic stand-in for the model gateway (test only, DQC1_STUB=1): hash embeddings, canned answers.
    Makes no network or model call."""

    gen_model = "stub"
    DIM = 32

    def _vec(self, text):
        h = hashlib.sha256((text or "").lower().encode()).digest()
        v = [(b - 127.5) / 127.5 for b in h[: self.DIM]]
        n = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / n for x in v]

    def embed(self, text):
        return self._vec(text)

    def embed_batch(self, texts):
        return [self._vec(t) for t in texts]

    def describe_image(self, image_bytes, *, prompt="", model="", **opts):
        return "stub image"

    def generate(self, *, system, prompt, **opts):
        import re
        m = re.search(r"\[[^\]\n]{1,80}\]", prompt)  # first citation tag shown in the context, if any
        if "ABSTAIN" in prompt.upper() and not m:
            return "The documents do not contain this information."
        tail = prompt[m.end(): m.end() + 160].replace("\n", " ") if m else ""
        return f"Stub answer from the context {m.group(0) if m else ''} {tail}".strip()

    def generate_stream(self, *, system, prompt, **opts):
        text = self.generate(system=system, prompt=prompt, **opts)
        for i in range(0, len(text), 8):
            yield text[i: i + 8]


class CountingGateway:
    """Delegates to `inner`; counts generate/generate_stream calls and their wall seconds (since `reset()`)."""

    def __init__(self, inner):
        self.inner = inner
        self._lock = threading.Lock()
        self.reset()

    def reset(self):
        with self._lock:
            self.calls, self.seconds, self.detail = 0, 0.0, []

    def snapshot(self):
        with self._lock:
            return {"gen_calls": self.calls, "gen_seconds": round(self.seconds, 3), "gen_detail": list(self.detail)}

    def _record(self, started, stream, opts):
        took = time.perf_counter() - started
        with self._lock:
            self.calls += 1
            self.seconds += took
            self.detail.append({"stream": stream, "seconds": round(took, 3), "model": opts.get("model"), "think": opts.get("think")})

    def generate(self, *, system, prompt, **opts):
        started = time.perf_counter()
        try:
            return self.inner.generate(system=system, prompt=prompt, **opts)
        finally:
            self._record(started, False, opts)

    def generate_stream(self, *, system, prompt, **opts):
        started = time.perf_counter()
        try:
            yield from self.inner.generate_stream(system=system, prompt=prompt, **opts)
        finally:
            self._record(started, True, opts)

    def __getattr__(self, name):  # embed, embed_batch, describe_image, gen_model, ...
        return getattr(self.inner, name)


def make_context():
    """AppContext (settings from the candidate environment) whose gateway is the counting wrapper, installed before
    anything else can build on `ctx.gateway`."""
    from docket.interfaces.cli.context import AppContext
    ctx = AppContext()
    if os.environ.get("DQC1_STUB") == "1":
        inner = StubGateway()
    else:
        from docket.inference.providers.gateway import OllamaGateway
        inner = OllamaGateway()
    counter = CountingGateway(inner)
    ctx.__dict__["gateway"] = counter
    return ctx, counter


# -- import ---------------------------------------------------------------------------------------------------------------

def cmd_import(a):
    setup(a.work)
    work, corpus = Path(a.work).resolve(), Path(a.corpus)
    names = sorted(SPEC["documents"])
    (work / "docs").mkdir(parents=True, exist_ok=True)
    for n in names:
        shutil.copy2(corpus / "documents" / n, work / "docs" / n)
        assert hashlib.sha256((work / "docs" / n).read_bytes()).hexdigest() == SPEC["documents"][n]["sha256"], f"hash differs: {n}"
    ctx, _counter = make_context()
    assert ctx.settings.structured_evidence
    manager = ctx.source_manager
    sources = manager.list_sources()
    source = sources[0] if sources else manager.register_source(work / "docs")
    started = time.time()
    result = ctx.pipeline.run_ingestion_for_source(source.id)
    print("import", result.status, "processed", result.files_processed, "failed", result.files_failed, "docs", len(names),
          "seconds", round(time.time() - started, 1), flush=True)
    problems = corpus_integrity(work / "lib" / "docket.sqlite3")
    print("corpus integrity:", "OK" if not problems else "\n  " + "\n  ".join(problems))
    sys.exit(1 if problems else 0)


# -- run ------------------------------------------------------------------------------------------------------------------

def build_services(ctx, arms):
    from docket.core.config import Settings
    from docket.intelligence.query.service import QueryService
    services = {}
    for arm in arms:
        services[arm] = QueryService(engine=ctx.engine, table=ctx.vector_writer.table, gateway=ctx.gateway, resolver=ctx.resolver,
                                     settings=Settings(**candidate.arm_overrides(arm)), manifest_guard=ctx.index_manifest_guard)
    return services


def rows_of(run):
    path = Path(run) / "raw.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.exists() else []


def plan_stage(a, sel):
    """(arm, stage name, ordered ids) for the requested stage / ids."""
    if a.stage and a.ids:
        sys.exit("give --stage or --ids, not both")
    if a.stage:
        arm = STAGE_ARM[a.stage]
        if a.arm and a.arm != arm:
            sys.exit(f"stage {a.stage} runs arm {arm}; --arm {a.arm} contradicts it")
        ids = {"checkpoint": sel["checkpoint"],
               "rest": [i for i in sel["run_order"] if i not in set(sel["checkpoint"])]}[a.stage]
        return arm, a.stage, list(ids)
    if not a.ids:
        sys.exit("give --stage checkpoint|rest|paired or --ids")
    ids = a.ids.split(",")
    unknown = [i for i in ids if i not in ITEMS]
    if unknown:
        sys.exit(f"unknown ids: {unknown}")
    return a.arm or "dqc1", "custom", ids


def stage_preconditions(a, stage, arm, ids, sel, run):
    done = {(r["id"], r["config"]) for r in rows_of(run)}
    if stage == "rest":
        missing = [i for i in sel["checkpoint"] if (i, "dqc1") not in done]
        if missing:
            sys.exit(f"the checkpoint is not complete ({len(missing)} questions missing); run --stage checkpoint first")
        prep = [pregrade.pregrade(ITEMS[r["id"]], r) for r in rows_of(run) if r["id"] in set(sel["checkpoint"])]
        viol = [g["id"] for g in prep if g["authorization_violation"]]
        if viol and not a.ignore_gate:
            sys.exit(f"checkpoint gate: mechanical authorization violation(s) in {viol}; graders must decide; use --ignore-gate "
                     "only after that decision")


def cmd_run(a):
    rec = setup(a.work)
    sel = selection()
    if sel.get("spec_content_sha256") != SPEC["content_sha256"]:
        sys.exit("selection.json belongs to a different spec; rebuild with build_spec.py")
    arm, stage, ids = plan_stage(a, sel)
    if os.environ.get("DQC1_STUB") != "1":
        rec = candidate.require_clean_backend()
    problems = corpus_integrity(Path(a.work).resolve() / "lib" / "docket.sqlite3")
    if problems:
        sys.exit("library is not a clean copy of the corpus; refusing to run:\n  " + "\n  ".join(problems))
    run = Path(a.rundir)
    run.mkdir(parents=True, exist_ok=True)
    stage_preconditions(a, stage, arm, ids, sel, run)
    record_file = run / "run_record.json"
    record = {**rec, "spec_content_sha256": SPEC["content_sha256"], "selection_sha256": hashlib.sha256(SEL_PATH.read_bytes()).hexdigest()}
    if record_file.exists():
        old = json.loads(record_file.read_text())
        diff = [k for k in ("candidate_sha256", "git_commit", "spec_content_sha256", "selection_sha256") if old.get(k) != record[k]]
        if diff:
            sys.exit(f"the run record differs on {diff}: a run must use one frozen candidate, commit, spec and selection")
    else:
        record_file.write_text(json.dumps({**record, "started": time.strftime("%Y-%m-%dT%H:%M:%S"), "stub": os.environ.get("DQC1_STUB") == "1"}, indent=1))
    (run / "candidate_effective.json").write_text(json.dumps(candidate.effective(), indent=1, default=str))

    from docket.core.db.models import EvidenceVersion, VersionStatus
    from docket.intelligence.query.conversation import ConversationTurn
    from docket.intelligence.query.scope import QueryScope
    from docket.knowledge.sources.documents import document_id_for
    from sqlalchemy import select as sa_select
    ctx, counter = make_context()
    raw = run / "raw.jsonl"
    done = {(r["id"], r["config"]) for r in rows_of(run)}
    todo = [i for i in ids if (i, arm) not in done]
    print(f"stage {stage} arm {arm}: {len(ids)} questions, {len(ids) - len(todo)} already done, {len(todo)} to run", flush=True)
    if not todo:
        finish_stage(run, stage, sel)
        return
    with ctx.session_factory() as session:
        versions = {v.file_path.rsplit("/", 1)[-1]: v for v in session.execute(
            sa_select(EvidenceVersion).where(EvidenceVersion.status == VersionStatus.READY)).scalars()}
    svc = build_services(ctx, [arm])[arm]
    retrieved_log = []
    original = svc._hybrid

    def spy(*args, _original=original, **kwargs):  # harness-only observation of hybrid retrieval results; no behaviour change
        out = _original(*args, **kwargs)
        retrieved_log.extend(getattr(rc, "chunk_id", None) for rc in out)
        return out
    svc._hybrid = spy
    engine_reads = []
    from docket.documents.structure import reader as _reader_mod
    from docket.intelligence.tables import engine as _te

    def _instrument(cls, name, vid_of):  # harness-only: log each version id a content reader is asked for
        orig = getattr(cls, name)

        def wrapped(self, *args, _orig=orig, **kwargs):
            vids = vid_of(args)
            if isinstance(vids, (list, set, tuple, frozenset)):  # never consume a one-shot iterable
                engine_reads.append({"method": f"{cls.__name__}.{name}", "versions": sorted(map(str, vids))})
            return _orig(self, *args, **kwargs)
        setattr(cls, name, wrapped)

    _instrument(_reader_mod.StructureReader, "record", lambda a: [a[0]])
    _instrument(_te.TableEngine, "records", lambda a: a[0])
    _instrument(_te.TableEngine, "execute", lambda a: a[1])
    _instrument(_te.TableEngine, "table_context", lambda a: [a[0]])
    _instrument(_te.TableEngine, "recovered_caption", lambda a: [a[0]])
    t = time.time()
    svc.ask(WARMUP_QUESTION)  # warm-up, discarded
    counter.reset()
    print("warm", arm, round(time.time() - t, 1), flush=True)
    order_index = {i: n for n, i in enumerate(sel["run_order"])}
    for item_id in todo:
        item = ITEMS[item_id]
        scope = None
        if item["scope"]:
            v = versions[item["scope"]]
            scope = QueryScope.for_documents([document_id_for(v.source_id, v.file_path)])
        history = [ConversationTurn(question=t_["question"], answer=t_["answer"]) for t_ in item.get("history") or []] or None
        retrieved_log.clear()
        engine_reads.clear()
        counter.reset()
        started = time.time()
        try:
            r = svc.ask(item["question"], history=history, scope=scope)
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
            row["engine_reads"] = list(engine_reads)
            by_id = {str(v.id): n for n, v in versions.items()}
            row["engine_read_documents"] = sorted({by_id.get(v, v) for e in engine_reads if e["method"] == "StructureReader.record" for v in e["versions"]})
            row["engine_permitted_documents"] = sorted({by_id.get(v, v) for e in engine_reads if e["method"] != "StructureReader.record" for v in e["versions"]})
            row["route"] = (r.unified or {}).get("route")
            row["thinking"] = (r.unified or {}).get("thinking")
        except Exception as exc:  # noqa: BLE001  one run per question, no retries: the error is the result
            row = {"error": f"{type(exc).__name__}: {exc}"}
        elapsed = round(time.time() - started, 2)
        row.update(counter.snapshot())
        row.update(id=item["id"], config=arm, stage=stage, seconds=elapsed, has_history=bool(history), order_index=order_index.get(item_id),
                   ts=time.strftime("%Y-%m-%dT%H:%M:%S"), spec_sha256=SPEC["content_sha256"])
        with raw.open("a") as stream:
            stream.write(json.dumps(row, default=str) + "\n")
        print(item["id"], arm, row["seconds"], row.get("route"), "gen", row["gen_calls"], "|",
              (row.get("answer") or row.get("error") or "")[:100].replace("\n", " "), flush=True)
    print("DONE")
    finish_stage(run, stage, sel)


def finish_stage(run, stage, sel):
    if stage == "checkpoint":
        gate_summary(run, sel)


def gate_summary(run, sel):
    """Mechanical counts after the early checkpoint. Whether the stop rule is met (more than 5 failures, any authorization
    violation or confident unsupported answer) is decided later by the graders; these counts are only flags."""
    ck = set(sel["checkpoint"])
    rows = [r for r in rows_of(run) if r["id"] in ck and r["config"] == "dqc1"]
    prep = [pregrade.pregrade(ITEMS[r["id"]], r) for r in rows]
    labels = Counter(g["provisional_label"] for g in prep)
    nonfull = [g["id"] for g in prep if g["provisional_label"] != "FULLY_CORRECT"]
    print("== CHECKPOINT GATE SUMMARY (mechanical flags only; graders decide the stop rule) ==")
    print(f"rows {len(rows)}/{len(ck)}  provisional labels {dict(labels)}")
    print(f"errors {sum(g['provisional_label'] == 'ERROR' for g in prep)}  abstained {sum(bool(g.get('abstained')) for g in prep)}"
          f"  incomplete {sum(g.get('completeness') == 'incomplete' for g in prep)}"
          f"  citation not fully supported {sum(g.get('citation_support') not in (None, 'supported') for g in prep)}"
          f"  authorization violations {sum(g['authorization_violation'] for g in prep)}")
    print(f"not mechanically FULLY_CORRECT: {len(nonfull)} (upper bound for failures; the stop rule is > 5 graded failures): {nonfull}")
    print("next: grade-prep, AI grading of these 30, then decide whether to continue with --stage rest")


# -- grade-prep / summarize -----------------------------------------------------------------------------------------------

def cmd_grade_prep(a):
    out = [pregrade.pregrade(ITEMS[row["id"]], row) for row in rows_of(a.rundir)]
    (Path(a.rundir) / "grade_prep.jsonl").write_text("\n".join(json.dumps(o, default=str) for o in out) + ("\n" if out else ""))
    print("grade-prep rows", len(out), dict(Counter(o["provisional_label"] for o in out)),
          "authorization violations", sum(o["authorization_violation"] for o in out))


def pct(xs, q):
    """Linear-interpolation percentile (q in 0..100)."""
    xs = sorted(xs)
    if not xs:
        return None
    k = (len(xs) - 1) * q / 100
    lo, hi = math.floor(k), math.ceil(k)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def lat_line(label, xs):
    if not xs:
        return f"   {label:24s} n=0"
    return f"   {label:24s} n={len(xs):3d}  P50 {pct(xs, 50):6.1f}  P95 {pct(xs, 95):6.1f}  max {max(xs):6.1f}"


def cmd_summarize(a):
    run = Path(a.rundir)
    raw = rows_of(run)
    if not raw:
        sys.exit("no rows")
    prep = {(g["id"], g["config"]): g for g in map(pregrade_row, raw)}
    graded_file = run / "graded.json"  # {"id|config": {"semantic": {...}}} written by the AI grader
    graded = json.loads(graded_file.read_text()) if graded_file.exists() else {}
    labels = {}
    for key, mech in prep.items():
        sem = (graded.get(f"{key[0]}|{key[1]}") or {}).get("semantic")
        labels[key] = (pregrade.final_label(ITEMS[key[0]], mech, sem), True) if sem and any(v is not None for v in sem.values()) \
            else (mech["provisional_label"], False)
    summary = {}
    for arm in sorted({k[1] for k in prep}):
        mine = {k: v for k, v in labels.items() if k[1] == arm}
        rows = [r for r in raw if r["config"] == arm]
        n_graded = sum(v[1] for v in mine.values())
        print(f"== arm {arm}: n={len(mine)} (graded {n_graded}; the rest provisional/mechanical)")
        print("   labels", dict(Counter(v[0] for v in mine.values())))
        print(f"   errors {sum('error' in r for r in rows)}  authorization violations "
              f"{sum(prep[(r['id'], arm)]['authorization_violation'] for r in rows)}  abstained "
              f"{sum(bool(prep[(r['id'], arm)].get('abstained')) for r in rows)}")
        ok = [r for r in rows if "error" not in r]
        print("   latency seconds (wall per question, warm-up excluded)")
        print(lat_line("ALL", [r["seconds"] for r in ok]))
        for cx in ("simple", "complex"):
            print(lat_line(f"complexity {cx}", [r["seconds"] for r in ok if ITEMS[r["id"]]["complexity"] == cx]))
        for route in sorted({str(r.get("route")) for r in ok}):
            print(lat_line(f"route {route}", [r["seconds"] for r in ok if str(r.get("route")) == route]))
        for cat in sorted({ITEMS[r["id"]]["category"] for r in ok}):
            print(lat_line(f"category {cat}", [r["seconds"] for r in ok if ITEMS[r["id"]]["category"] == cat]))
        calls = [r.get("gen_calls") or 0 for r in rows]
        gsec = [r.get("gen_seconds") or 0.0 for r in rows]
        tot = sum(r["seconds"] for r in rows) or 1.0
        print(f"   generation calls per question: total {sum(calls)}, mean {statistics.mean(calls):.2f}, max {max(calls)}, "
              f"distribution {dict(sorted(Counter(calls).items()))}")
        print(f"   generation seconds: total {sum(gsec):.1f} of {tot:.1f} wall ({100 * sum(gsec) / tot:.0f}%), P50 {pct(gsec, 50):.1f} "
              f"P95 {pct(gsec, 95):.1f} max {max(gsec):.1f}")
        think = Counter(("off" if (r.get("thinking") or {}).get("eligible") else "on") if r.get("thinking") else "n/a" for r in rows)
        print(f"   thinking decisions {dict(think)}")
        bycat = defaultdict(Counter)
        for k, v in mine.items():
            bycat[ITEMS[k[0]]["category"]][v[0]] += 1
        for cat, c in sorted(bycat.items()):
            print("    ", cat, dict(c))
        summary[arm] = {"n": len(mine), "labels": dict(Counter(v[0] for v in mine.values())),
                        "p50_all": pct([r["seconds"] for r in ok], 50), "gen_calls_total": sum(calls)}
    arms = sorted({k[1] for k in prep})
    if len(arms) == 2:
        trans, lat = Counter(), []
        for i in {k[0] for k in prep}:
            if (i, arms[0]) in labels and (i, arms[1]) in labels:
                trans[(labels[(i, arms[0])][0], labels[(i, arms[1])][0])] += 1
                lat.append((next(r for r in raw if r["id"] == i and r["config"] == arms[0])["seconds"],
                            next(r for r in raw if r["id"] == i and r["config"] == arms[1])["seconds"]))
        print("paired transitions", arms, {f"{x}->{y}": n for (x, y), n in trans.items()})
        off = [i for i in {k[0] for k in prep} if (i, arms[0]) in labels and (i, arms[1]) in labels and
               ((next(r for r in raw if r["id"] == i and r["config"] == arms[0]).get("thinking") or {}).get("eligible"))]
        print(f"paired questions where the policy actually ran thinking OFF in {arms[0]}: {len(off)} of {len(lat)}"
              " (only these exercise the adaptive fast route; the others are identical-configuration repeats)")
        if lat:
            print(f"paired latency median {arms[0]} {statistics.median(x for x, _ in lat):.1f}s vs {arms[1]} {statistics.median(y for _, y in lat):.1f}s (n={len(lat)})")
    (run / "summary.json").write_text(json.dumps(summary, indent=1))


def pregrade_row(row):
    return pregrade.pregrade(ITEMS[row["id"]], row)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("import-corpus"); s.add_argument("work"); s.add_argument("corpus"); s.set_defaults(f=cmd_import)
    s = sub.add_parser("check-corpus"); s.add_argument("work"); s.set_defaults(f=cmd_check_corpus)
    s = sub.add_parser("run"); s.add_argument("work"); s.add_argument("rundir"); s.add_argument("--ids")
    s.add_argument("--arm", choices=["dqc1"]); s.add_argument("--stage", choices=sorted(STAGE_ARM))
    s.add_argument("--ignore-gate", action="store_true"); s.set_defaults(f=cmd_run)
    s = sub.add_parser("grade-prep"); s.add_argument("rundir"); s.set_defaults(f=cmd_grade_prep)
    s = sub.add_parser("summarize"); s.add_argument("rundir"); s.set_defaults(f=cmd_summarize)
    args = ap.parse_args()
    args.f(args)
