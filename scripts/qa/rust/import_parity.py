#!/usr/bin/env python3
"""The same synthetic text, Markdown, CSV, Excel and PowerPoint files imported by the Python process and by the daemon itself into copies of
one scratch library, compared row by row; then questions asked of the daemon-imported library on both query paths.

Embeddings come from the local Ollama. Generation is the QA stand-in (`performance/scripted_model.py`): no request
reaches a generating model. The daemon run has `DOCKET_IMPORT_CMD=/bin/false`, so a fallback to Python shows as a failure.

    PYTHON=agent/python/.venv/bin/python $PYTHON scripts/qa/rust/import_parity.py [--tokenizer hf|heuristic] [--keep DIR]
"""
import argparse, hashlib, json, os, pathlib, re, shutil, signal, sqlite3, subprocess, sys, tempfile, time

HERE = pathlib.Path(__file__).resolve()
ROOT = HERE.parents[3]
sys.path[:0] = [str(HERE.parents[1] / "performance"), str(ROOT / "agent/python"), str(ROOT / "agent/python/tests/e2e")]
import harness  # noqa: E402
import scripted_model  # noqa: E402
from tests.isolation import development_docketd  # noqa: E402

PROBLEMS: list[str] = []


def check(ok, what):
    if not ok:
        PROBLEMS.append(what)


def workbook(path: pathlib.Path, sheets: dict, *, formats: dict | None = None, merged: tuple = (), hidden: tuple = ()):
    import openpyxl

    book = openpyxl.Workbook()
    book.remove(book.active)
    for title, rows in sheets.items():
        sheet = book.create_sheet(title)
        for row in rows:
            sheet.append(row)
        for cell, code in (formats or {}).get(title, {}).items():
            sheet[cell].number_format = code
    for title, span in merged:
        book[title].merge_cells(span)
    for title, row in hidden:
        book[title].row_dimensions[row].hidden = True
    book.save(path)


def presentation(path: pathlib.Path):
    from pptx import Presentation
    from pptx.util import Inches

    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[1])
    slide.shapes.title.text = "Quarterly review"
    slide.placeholders[1].text = "The dredger is named Kestrel.\nIt returned to service in May.\n東京 and café."
    slide.notes_slide.notes_text_frame.text = "Mention the fuel contract."
    slide = deck.slides.add_slide(deck.slide_layouts[5])
    slide.shapes.title.text = "Berths"
    table = slide.shapes.add_table(3, 2, Inches(1), Inches(2), Inches(6), Inches(1.5)).table
    for r, values in enumerate((("Berth", "Depth"), ("North", "9 m"), ("South", "7 m"))):
        for c, value in enumerate(values):
            table.cell(r, c).text = value
    slide = deck.slides.add_slide(deck.slide_layouts[1])
    slide.shapes.title.text = "Long notes"
    slide.placeholders[1].text = "\n".join(f"Item {n}: the crew inspected mooring line {n} and logged it." for n in range(80))
    deck.slides.add_slide(deck.slide_layouts[6])
    deck.save(path)


SHIPMENTS = [["Depot", "Units", "Cost"], ["Larkfield", 120, 1500], ["Oxmoor", 80, 900], ["Pinewell", 45, 610]]


def office(folder: pathlib.Path) -> list[str]:
    workbook(folder / "shipments.xlsx", {"Shipments": SHIPMENTS})
    workbook(folder / "accounts FY2024-25.xlsx", {
        "Q1": [["Harbour accounts (all amounts in USD thousands)"], [], ["Month", "Revenue", "Margin", "Booked"],
               ["April", 1234.5, 0.125, __import__("datetime").date(2024, 4, 30)], ["May", -87.25, 0.5, None],
               ["June", 0, 0.0, None], ["Total", 1147.25, None, None]],
        "Notes": [["Item", "Remark"], ["Fuel", "café contract renewed"], ["Ropes", "x" * 2500], ["Paint", True]],
        "Empty": [],
    }, formats={"Q1": {"B4": "$#,##0.00", "B5": "$#,##0.00", "C4": "0.0%", "C5": "0%", "D4": "yyyy-mm-dd"}},
        merged=(("Q1", "A1:D1"),), hidden=(("Notes", 3),))
    presentation(folder / "review.pptx")
    return [str(folder / n) for n in ("shipments.xlsx", "accounts FY2024-25.xlsx", "review.pptx")]


def corpus(folder: pathlib.Path) -> list[list[str]]:
    """Two rounds of synthetic files; the second repeats and renames some of the first."""
    folder.mkdir()
    para = ("The harbour office logged {n} arrivals in week {n}. Crews checked moorings, fuel and ledgers; "
            "naïve estimates put the déficit near £{n},250 (≈{n}%). 東京の倉庫も確認した。\n")
    files = {
        "notes.txt": "The lighthouse keeper is Mara Quill.\nShe was appointed in March 2021.\n",
        "long.txt": "".join(para.format(n=n) for n in range(1, 90)),
        "one-line.txt": "alpha beta gamma delta " * 700,
        "nospace.txt": "x" * 4000 + "\n" + "é" * 3000,
        "crlf.txt": "first line\r\nsecond line\r\n\r\nfourth line\x0cafter a form feed\r\n",
        "bom.txt": "\ufeffA file that starts with a byte order mark.\n",
        "blank.txt": "   \n\n\t\n",
        "guide.md": ("Intro before any heading.\n# Operations\nThe depot opens at 07:00.\n\n## Night shift ##\n"
                     "The night supervisor is Ivo Brandt.\n```sh\n# not a heading\n~~~\n```\n### Deep\n"
                     "text\n## Stores\n" + "Spare part 44-B is kept in bay 9. " * 200 + "\n# Ännex\nlast\n"),
        "orders.csv": "Company,Units,Revenue\nAcme,120,1200.50\nBeta,80,640.00\nCanto,45,310.25\n",
        "semi.csv": 'Name;Note;Paid;Share\n"Lund; Ada";"said ""later""";(1,234.50);12.5 %\nOtto;"two\nlines";$ 90;007\nPia;;2026-02-28;-0\n',
        "tabs.csv": "city\tpopulation\narea north\t12000\narea south\t9000\n",
        "noheader.csv": "1,2,3\n4,5,6\n7,8,9\n",
        "words.csv": "fruit,colour\napple,red\nplum,purple\n",
        "single.csv": "inventory\nlamp\nrope\nanchor\n",
        "ragged.csv": "a,b,c\n1,2\n3,4,5,6\n\n7,8,9\n",
        "quoted.csv": "'id','label'\n'1','a, b'\n'2','c'\n",
    }
    for name, text in files.items():
        (folder / name).write_bytes(text.encode("utf-8"))
    (folder / "latin.txt").write_bytes("Caf\xe9 owner: Ren\xe9e \x93quoted\x94 \x81 end.\n".encode("latin-1"))
    shutil.copy(folder / "notes.txt", folder / "notes copy.txt")
    (folder / "empty.md").write_bytes(b"")
    other = folder / "again"
    other.mkdir()
    (other / "notes.txt").write_text("A different notes file: the keeper's deputy is Sol Arden.\n")
    shutil.copy(folder / "orders.csv", other / "orders.csv")
    first = [str(folder / n) for n in [*files, "latin.txt", "notes copy.txt", "empty.md", "gone.txt"]]
    documents = office(folder)
    # the same name with other contents, and a workbook already indexed
    workbook(other / "shipments.xlsx", {"Shipments": [["Depot", "Units"], ["Quarry", 7]]})
    return [first + documents, [str(other / "notes.txt"), str(other / "orders.csv"), str(folder / "guide.md"),
                                str(other / "shipments.xlsx"), documents[1]]]


class Service:
    def __init__(self, base, binary, model, tokenizer, *, imports, query="rust"):
        python = sys.executable
        env = {k: v for k, v in os.environ.items() if not k.startswith(("DOCKET_", "ALPHA_", "XDG_", "HF_"))}
        env.update(
            HOME=str(base / "home"), XDG_RUNTIME_DIR=str(base), PYTHONPATH=f"{ROOT}/scripts/alpha:{ROOT}/agent/python/src",
            DOCKET_ISOLATED="1", DOCKET_DATA_DIR=str(base / "data"), DOCKET_SOCKET=str(base / "d.sock"),
            DOCKET_WORKER_CMD=f"{python} -m docket worker", DOCKET_QUERY_EXECUTION=query,
            DOCKET_IMPORT_EXECUTION=imports,
            DOCKET_IMPORT_CMD=f"{python} -m docket import-run" if imports == "python" else "/bin/false import-run",
            DOCKET_HEALTH_INTERVAL_MS="0", OLLAMA_HOST=model.url, ALPHA_GEN_LOG=str(base / "standin-calls.jsonl"),
            # the model cache is only read
            HF_HOME=os.environ.get("HF_HOME", str(pathlib.Path.home() / ".cache/huggingface")), HF_HUB_OFFLINE="1")
        if tokenizer == "heuristic":
            env["DOCKET_EMBED_TOKENIZER"] = "heuristic"
        self.base, self.binary, self.env = base, binary, env
        self.daemon = harness.Daemon.__new__(harness.Daemon)
        self.daemon.sock = str(base / "d.sock")

    def __enter__(self):
        self.log = open(self.base / "docketd.log", "ab")
        self.proc = subprocess.Popen([str(self.binary)], env=self.env, stdout=self.log, stderr=self.log,
                                     start_new_session=True)
        self.until("the daemon did not come up", lambda: self.daemon.request("GET", "/v1/status")[0] == 200)
        return self

    def __exit__(self, *exc):
        self.proc.terminate()
        try:
            self.proc.wait(20)
        except subprocess.TimeoutExpired:
            os.killpg(self.proc.pid, signal.SIGKILL)  # the group this script started
        self.log.close()

    def until(self, what, test, limit=300):
        end = time.monotonic() + limit
        while time.monotonic() < end and self.proc.poll() is None:
            try:
                if (found := test()):
                    return found
            except OSError:
                pass
            time.sleep(0.05)
        raise RuntimeError(f"{what}: " + (self.base / "docketd.log").read_text(errors="replace")[-3000:])

    def load(self, paths):
        code, body = self.daemon.request("POST", "/v1/imports", {"paths": paths})
        assert code in (200, 202), body
        return self.until("the import did not finish", lambda: (
            s := self.daemon.request("GET", f"/v1/imports/{body['import_id']}")[1])["state"] in
            ("succeeded", "partial", "failed", "cancelled") and s)


def rows(db, sql):
    return [dict(r) for r in db.execute(sql)]


def snapshot(data: pathlib.Path) -> dict:
    """Everything stored, with random ids replaced by what they stand for and times by their shape."""
    import lancedb

    db = sqlite3.connect(f"file:{data}/docket.sqlite3?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    name = lambda p: str(p).replace(str(data), "<data>")
    stamp = lambda v: None if v is None else re.sub(r"\d", "9", v)
    versions, out = {}, {}
    for r in rows(db, "SELECT * FROM evidence_versions ORDER BY file_path, content_hash"):
        versions[r["id"]] = f"ev:{name(r['file_path'])}"
        if r["status"] == "READY":
            check(r["source_mtime"] == os.stat(r["file_path"]).st_mtime, f"source_mtime of {name(r['file_path'])}")
    units = {r["id"]: f"eu:{versions[r['evidence_version_id']]}:{r['unit_index']}"
             for r in rows(db, "SELECT * FROM evidence_units")}
    chunks = {}
    for r in rows(db, "SELECT * FROM chunks"):
        expected = hashlib.sha256(f"{r['evidence_version_id']}|{r['chunk_recipe_id']}|{r['ordinal']}|{r['content_hash']}"
                                  .encode()).hexdigest()
        check(r["id"] == f"chk_{expected}", "chunk id is not the content-derived one")
        chunks[r["id"]] = f"chk:{versions[r['evidence_version_id']]}:{r['ordinal']}"

    def clean(table, sql, drop=(), times=(), order=None):
        found = []
        for r in rows(db, sql):
            for key in drop:
                r.pop(key, None)
            for key in times:
                r[key] = stamp(r[key])
            for key, value in r.items():
                if isinstance(value, str):
                    r[key] = name(versions.get(value) or units.get(value) or chunks.get(value) or value)
            found.append(r)
        out[table] = sorted(found, key=lambda r: json.dumps(r, sort_keys=True, default=str))

    clean("evidence_versions", "SELECT * FROM evidence_versions", drop=("source_mtime",), times=("observed_at",))
    clean("evidence_units", "SELECT * FROM evidence_units")
    clean("chunks", "SELECT * FROM chunks")
    clean("chunk_recipes", "SELECT * FROM chunk_recipes WHERE id IN (SELECT chunk_recipe_id FROM chunks)",
          times=("created_at",))
    clean("fts", "SELECT f.chunk_id, f.text, f.evidence_version_id, f.source_id, m.source_id AS map_source, "
          "m.evidence_version_id AS map_version FROM fts_chunks f JOIN fts_chunk_map m "
          "ON m.fts_rowid = f.rowid AND m.chunk_id = f.chunk_id")
    clean("blob_references", "SELECT * FROM evidence_blob_references", drop=("id",), times=("created_at",))
    clean("jobs", "SELECT source_id, status, error, stats_json FROM ingestion_jobs")
    clean("file_results", "SELECT path, outcome, chunks_written, failure_reason, started_at, finished_at "
          "FROM ingestion_file_results", times=("started_at", "finished_at"))
    out["documents"] = rows(db, "SELECT COUNT(*) AS n FROM documents")
    out["sources"] = rows(db, "SELECT id, status, rules_json FROM sources")
    counts = rows(db, "SELECT (SELECT COUNT(*) FROM fts_chunks) f, (SELECT COUNT(*) FROM fts_chunk_map) m")[0]
    check(counts["f"] == counts["m"] == len(chunks), f"keyword rows {counts} for {len(chunks)} chunks")
    db.close()
    store = data / "evidence_store"
    out["objects"] = sorted((p.name, hashlib.sha256(p.read_bytes()).hexdigest()) for p in store.glob("objects/*/*"))
    out["manifests"] = {p.name: p.read_text() for p in sorted(store.glob("manifests/*/*.json"))}
    out["imports"] = sorted((p.name, hashlib.sha256(p.read_bytes()).hexdigest()) for p in (data / "imports").iterdir())
    out["structure"] = sorted(versions.get(p.stem, "orphan") for p in store.glob("structure/v1/*.json"))
    out["index_manifest"] = {k: v for k, v in json.loads((data / "index_manifest.json").read_text()).items()
                             if k not in ("created_at", "updated_at")}
    table = lancedb.connect(str(data / "lancedb")).open_table("chunks")
    vectors = {}
    for r in table.to_arrow().to_pylist():
        vectors[chunks.get(r["chunk_id"], "orphan:" + r["chunk_id"])] = (
            versions.get(r["evidence_version_id"]), r["source_id"], r["text"], r["vector"])
    check(table.count_rows() == len(chunks), f"{table.count_rows()} vector rows for {len(chunks)} chunks")
    out["vectors"] = vectors
    return out


def compare(python: dict, rust: dict):
    """Vectors are compared by distance: the local model does not repeat them exactly (about 4e-4 between equal requests)."""
    for key in python:
        a, b = python[key], rust[key]
        if key == "vectors":
            check(a.keys() == b.keys(), f"vectors: different chunks {set(a) ^ set(b)}")
            for chunk in a.keys() & b.keys():
                check(a[chunk][:3] == b[chunk][:3], f"vector row of {chunk}")
                distance = sum((x - y) ** 2 for x, y in zip(a[chunk][3], b[chunk][3]))
                check(distance < 1e-2, f"vector of {chunk} differs by {distance}")
        elif a != b:
            only = lambda x, y: [r for r in x if r not in y][:3] if isinstance(x, list) else {
                k: v for k, v in x.items() if y.get(k) != v}
            check(False, f"{key} differs\n  python only: {only(a, b)}\n  rust only:   {only(b, a)}")


def structure_is_pythons(base, data):
    """Python rebuilds each CSV record from the daemon's rows: the file must not change by a byte."""
    script = (
        "import pathlib,sys\n"
        "from docket.interfaces.cli.context import build_context\n"
        "from docket.documents.structure.build import build_for_version\n"
        "c = build_context()\n"
        "bad = 0\n"
        "for p in sorted((c.settings.evidence_store_path/'structure/v1').glob('*.json')):\n"
        "    before = p.read_bytes()\n"
        "    build_for_version(c.session_factory, c.store, p.stem, settings=c.settings)\n"
        "    bad += p.read_bytes() != before\n"
        "print('records', len(list((c.settings.evidence_store_path/'structure/v1').glob('*.json'))), 'changed', bad)\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("DOCKET_", "XDG_"))}
    env.update(HOME=str(base / "home"), DOCKET_ISOLATED="1", DOCKET_DATA_DIR=str(data), HF_HUB_OFFLINE="1",
               PYTHONPATH=f"{ROOT}/scripts/alpha:{ROOT}/agent/python/src")
    done = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=300)
    line = (done.stdout.strip().splitlines() or [done.stderr[-800:]])[-1]
    check(done.returncode == 0 and line.endswith("changed 0") and "records 0" not in line, f"structure records: {line}")
    return line


QUESTIONS = [("Who is the lighthouse keeper?", "Mara Quill"), ("Who is the night supervisor?", "Ivo Brandt")]


TABLE_QUESTIONS = [("What is the total Units in shipments.xlsx?", "245"),
                   ("What was the Cost for Oxmoor?", "900")]


def ask(service, label, expect=True, questions=QUESTIONS):
    answers = []
    for question, expected in questions:
        task = service.daemon.ask(question)
        result = task.result or {}
        answers.append({"path": label, "question": question, "state": task.state, "answer": result.get("answer"),
                        "citations": len(result.get("citations") or [])})
        check(not expect or task.state == "succeeded" and expected in (result.get("answer") or "") and result.get("citations"),
              f"{label}: {question!r} -> {task.state} {result.get('answer')!r}")
    return answers


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tokenizer", default="hf", choices=("hf", "heuristic"))
    parser.add_argument("--keep", help="keep the scratch folder here")
    args = parser.parse_args()
    binary = development_docketd()
    if binary is None:
        print("no usable development build: cargo build -p docketd", file=sys.stderr)
        return 2
    base = pathlib.Path(args.keep or tempfile.mkdtemp(prefix="dk-ip-"))
    (base / "home").mkdir(parents=True, exist_ok=True)
    rounds = corpus(base / "files")
    (base / "seed.txt").write_text("Seed document: the library already holds one file.\n")
    model = scripted_model.Server()
    events, answers = {}, []
    try:
        # A first import is always Python's: it creates the library both runs start from.
        with Service(base, binary, model, args.tokenizer, imports="python") as service:
            check(service.load([str(base / "seed.txt")])["state"] == "succeeded", "seeding failed")
        shutil.copytree(base / "data", base / "seed")
        for path in ("python", "rust"):
            shutil.rmtree(base / "data")
            shutil.copytree(base / "seed", base / "data")
            with Service(base, binary, model, args.tokenizer, imports=path) as service:
                events[path] = []
                for paths in rounds:
                    began = time.monotonic()
                    status = service.load(paths)
                    print(f"{path}: {status['state']} {len(paths)} files in {time.monotonic() - began:.1f}s",
                          file=sys.stderr)
                    status.pop("import_id")
                    events[path].append(status)
                # the daemon's own answers over each import; the corpus holds headerless tables, which must not matter here
                answers += ask(service, f"rust query, {path} import")
            state = snapshot(base / "data")
            if path == "python":
                expected = state
            else:
                compare(expected, state)
                counts = {k: len(v) for k, v in state.items()}
        native = [[(a["state"], re.sub(r"#chk_\w+", "#chk", a["answer"] or ""), a["citations"]) for a in answers
                   if a["path"] == f"rust query, {p} import"] for p in ("python", "rust")]
        check(native[0] == native[1], f"native answers differ between the two imports: {native}")
        check(events["python"] == events["rust"], "import status differs:\n" + "\n".join(
            f"  {p} | {r}" for a, b in zip(events["python"], events["rust"])
            for p, r in zip(a["files"], b["files"]) if p != r)
            + f"\n  {[s['state'] for s in events['python']]} {[s['state'] for s in events['rust']]}")
        # Questions over files the daemon imported, answered by the daemon. Over the whole corpus its own answer is that
        # the headerless table is not supported (the same after either import), so these use the files the questions need.
        state_dir = base / "data"
        state_dir.rename(base / "compared")
        shutil.copytree(base / "seed", state_dir)
        with Service(base, binary, model, args.tokenizer, imports="rust") as service:
            chosen = [str(base / "files" / n) for n in ("notes.txt", "guide.md", "orders.csv", "shipments.xlsx",
                                                       "review.pptx")]
            check(service.load(chosen)["state"] == "succeeded", "the small native import failed")
            answers += ask(service, "rust query, rust import of five files")
            answers += ask(service, "rust query, table questions", questions=TABLE_QUESTIONS)
            # A workbook the reader does not take leaves the whole batch to the import process, nothing stored before it.
            (base / "fine.txt").write_text("Read by the daemon only on its own.\n")
            (base / "broken.xlsx").write_bytes(b"PK\x03\x04 not really a workbook")
            before = snapshot(state_dir)
            refused = service.load([str(base / "fine.txt"), str(base / "broken.xlsx")])
            check(refused["state"] == "failed", f"a refused workbook did not send the batch to Python: {refused}")
            check(snapshot(state_dir) == before, "the daemon stored part of a batch Python should take")
            # One other file type in the batch leaves all of it to the import process, which is /bin/false here.
            (base / "page.html").write_text("<p>Not a file the daemon reads.</p>")
            (base / "mixed.txt").write_text("Read by the daemon only on its own.\n")
            before = snapshot(state_dir)
            mixed = service.load([str(base / "mixed.txt"), str(base / "page.html")])
            check(mixed["state"] == "failed", f"a mixed batch did not go to the import process: {mixed}")
            check(snapshot(state_dir)["chunks"] == before["chunks"], "the daemon indexed part of a mixed batch")
        shutil.rmtree(state_dir)
        (base / "compared").rename(state_dir)
        print(structure_is_pythons(base, base / "data"), file=sys.stderr)
        with Service(base, binary, model, args.tokenizer, imports="python", query="python") as service:
            service.until("the worker did not come up",
                          lambda: service.daemon.status()["worker"]["state"] == "up")
            answers += ask(service, "python query")
            # Python carries on in the library the daemon wrote.
            (base / "later.txt").write_text("A later file imported by Python.\n")
            check(service.load([str(base / "later.txt")])["state"] == "succeeded", "Python import after Rust failed")
        after = snapshot(base / "data")
        check(len(after["chunks"]) == counts["chunks"] + 1, "Python's next import changed the daemon's chunks")
    finally:
        model.close()
    fallbacks = [l for l in (base / "docketd.log").read_text(errors="replace").splitlines()
                 if "left to the backend" in l]
    # only the refused workbook
    check(len(fallbacks) == 1 and "office" in fallbacks[0], f"native runs fell back: {fallbacks[:3]}")
    print(json.dumps({"tokenizer": args.tokenizer, "compared": counts, "answers": answers,
                      "standin_generations": model.generations,
                      "files": [(f["name"], f["state"], f["chunks"]) for s in events["rust"] for f in s["files"]]},
                     indent=1, ensure_ascii=False))
    for problem in PROBLEMS:
        print("PROBLEM:", problem, file=sys.stderr)
    print("FAIL" if PROBLEMS else "PASS", file=sys.stderr)
    if PROBLEMS or args.keep:
        print(f"scratch folder: {base}", file=sys.stderr)
    else:
        shutil.rmtree(base, ignore_errors=True)
    return 1 if PROBLEMS else 0


if __name__ == "__main__":
    sys.exit(main())
