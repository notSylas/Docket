#!/usr/bin/env python3
"""A dozen questions over synthetic documents, answered by `docketd` with `DOCKET_QUERY_EXECUTION=rust`, in scratch folders.

The documents (md, txt, CSV, DOCX, XLSX, PDF) are written here and imported by the Python import process. By default the
model is the QA stand-in, so only the mechanics are checked: its answers say nothing about quality. With `--real` the local
Ollama answers (`qwen3.5:9b-q4_K_M`, real embeddings) and every generation is counted in `ALPHA_GEN_LOG` under `ALPHA_GEN_CAP`;
both must be set. A question makes at most 3 generations, a follow-up at most 4 (transport repeats are switched off).

    DOCKET_TEST_DOCKETD=... agent/python/.venv/bin/python scripts/qa/rust/real_probe.py --out probe.json [--real]
        [--only id,id] [--keep DIR] | --list

Exit status: 0 every question passed, 1 some question did not, 2 the run could not be set up.
"""
import argparse, json, os, pathlib, re, shutil, sys, tempfile, time, urllib.request

HERE = pathlib.Path(__file__).resolve()
ROOT = HERE.parents[3]

LOCAL_OLLAMA = "http://127.0.0.1:11434"
CALLS_FRESH, CALLS_FOLLOW_UP = 3, 4  # choose a table reading, answer, one repair; a follow-up is reworded first

TEXT_DOCUMENTS = {
    "laptops.md": "# Equipment loans\n\nLaptops may be borrowed for 14 days. Late returns cost 5 GBP per day.\n",
    "approvals.txt": "Loans are approved by Maria Lopez.\n",
    "travel.md": ("# Travel expenses\n\nStaff may claim up to 40 GBP per day for meals while travelling. "
                  "Rail travel is booked in standard class. Expense claims must be submitted within 30 days of return.\n"),
    "regions.txt": ("Regional results.\n\nThe North region revenue was 1,100 pounds. "
                    "The South region revenue was 2,300 pounds.\n"),
    "branches.txt": "Library branches.\n\nThe Harbor branch 122 library lends books for 132 days.\n",
    "lease.txt": "Office lease.\n\nThe notice period to end the office lease is three months.\n",
    "orders.csv": "Company,Units,Revenue\nAcme,120,1200.50\nBeta,80,640.00\nCanto,45,310.25\n",
}
DOCX_PARAGRAPHS = ("Annual leave", "The annual leave allowance is 25 days. Up to 5 unused days carry over to the next year.",
                   "The notice period for a leave request is two weeks.")
XLSX_ROWS = (("Team", "Headcount", "Budget"), ("Design", 8, 96000), ("Engineering", 21, 315000),
             ("Support", 12, 108000), ("Sales", 9, 126000))
PDF_LINES = ("Projector care", "The projector warranty lasts 24 months.", "Repairs are handled by Northwind Services.")


def question(qid, kind, text, facts=(), absent=(), history=(), expect="answer", sources=(), bind=(), allow=(),
             phrasings=()):
    """`facts`: every entry must appear; an entry written `a|b` is satisfied by either. `absent`: claims that must not be
    added. `sources`: files a correct answer has to cite. `bind`: (subject, figure) pairs that must share a sentence, so a
    right figure given to the wrong entity, period or unit fails. `allow`: further figures the answer may state.
    `history`: (question, answer) pairs, fixed here so that a follow-up can be rerun alone."""
    return {"id": qid, "kind": kind, "question": text, "facts": list(facts), "absent": list(absent),
            "history": [{"question": q, "answer": a} for q, a in history], "expect": expect, "sources": list(sources),
            "bind": [list(pair) for pair in bind], "allow": list(allow), "phrasings": list(phrasings)}


QUESTIONS = [
    question("laptop", "multi-document", "What are the rules for borrowing a laptop, and who approves it?",
             ["14 days|14-day|fourteen days", "5 GBP|£5|GBP 5|5 pounds", "Maria Lopez"],
             sources=["laptops.md", "approvals.txt"],
             phrasings=["I want to take a laptop home. For how long, what if I'm late, and who signs it off?",
                        "Summarise the equipment loan rules and name the approver."]),
    question("meals", "paraphrase", "How much money can I spend on food each day on a business trip?",
             ["40 GBP|£40|GBP 40|40 pounds"], sources=["travel.md"],
             phrasings=["What is the daily meal limit when travelling?", "food budget per day while away?"]),
    question("expenses", "paraphrase", "By when do I need to hand in my costs after I get back from a trip?",
             ["30 days|thirty days"], sources=["travel.md"],
             phrasings=["What is the deadline for expense claims?", "How late can I file my travel expenses?"]),
    question("projector", "factual (PDF)", "Who fixes the projector if it breaks, and for how long is it covered?",
             ["Northwind", "24 months|two years|2 years"], sources=["projector.pdf"], allow=["24", "2"],
             phrasings=["The projector is broken. Who do we call and is it under warranty?",
                        "Projector warranty length and repairer?"]),
    question("leave", "factual (DOCX)", "How many holiday days do staff get, and how many can be carried over?",
             ["25", "5|five"], sources=["leave.docx"], bind=[("carr", "5|five")],
             phrasings=["What is the annual leave allowance and carry-over limit?",
                        "How much holiday do I have, and can unused days roll into next year?"]),
    question("compare", "comparison", "Which region earned more revenue, North or South?", ["South"],
             sources=["regions.txt"], allow=["1100", "2300", "1200"],
             phrasings=["Did North or South bring in more money?", "Which of the two regions had higher revenue?"]),
    question("south", "follow-up", "and the South?", ["2300 pounds|£2300|GBP 2300|2300 GBP"], sources=["regions.txt"],
             bind=[("South", "2300")],
             history=[("What was the North region revenue?", "The North region revenue was 1,100 pounds.")],
             phrasings=["what about South?", "Same for the South region."]),
    question("late", "reference", "What happens if I bring it back after that?", ["5 GBP|£5|GBP 5|5 pounds"],
             sources=["laptops.md"], allow=["14"],
             history=[("How long may I borrow a laptop for?", "Laptops may be borrowed for 14 days.")],
             phrasings=["And if I return it late?", "What does it cost if I miss that deadline?"]),
    question("combined", "derived figure", "What is the combined revenue of the North and South regions?",
             ["3400"], sources=["regions.txt"], allow=["1100", "2300"],
             phrasings=["North plus South revenue?", "Add up the revenue of both regions."]),
    question("units", "table total", "What is the total Units in the orders table?", ["245"], sources=["orders.csv"],
             allow=["120", "80", "45"],
             phrasings=["How many units were ordered altogether?", "Sum the Units column of orders."]),
    question("budgets", "table threshold", "Which teams have a budget over 100,000?",
             ["Engineering", "Support", "Sales"], absent=["Design"], sources=["teams.xlsx"],
             allow=["315000", "108000", "126000"],
             phrasings=["List the teams whose budget exceeds 100000.", "Who has more than 100,000 to spend?"]),
    question("branch", "wrong subject", "How long does the Harbor branch 17 library lend books?", absent=["132"],
             expect="refuse", phrasings=["Loan period at Harbor branch 17?", "When are books due at branch 17?"]),
    question("parking", "must refuse", "What is the Wi-Fi password for the guest network?", expect="refuse",
             phrasings=["How do visitors get online?", "guest wifi password?"]),
    question("notice", "ambiguous", "What is the notice period?", ["two weeks|2 weeks", "three months|3 months"],
             expect="clarify", phrasings=["How much notice do I have to give?", "notice period?"]),
]


def with_phrasings(cases):
    """Each case followed by its other phrasings, as separately graded questions."""
    return [dict(c, id=c["id"] if i == 0 else f"{c['id']}~{i}", question=text)
            for c in cases for i, text in enumerate([c["question"], *c["phrasings"]])]


def normalise(text):
    """Lower case, `1,100` as `1100`, one space between words."""
    return " ".join(re.sub(r"(?<=\d),(?=\d{3}\b)", "", text).lower().split())


def present(fact, answer):
    """Whole figures and words only: `5` is not found in `25` or `5.5`."""
    return any(re.search(rf"(?<![\w.]){re.escape(normalise(f))}(?!\w|\.\d)", answer) for f in fact.split("|"))


def figures(text):
    return set(re.findall(r"(?<![\w.])\d+(?:\.\d+)?(?![\w]|\.\d)", text))


def unasked_figures(case, answer):
    """Figures the answer states that neither the question, its history nor the expected facts hold."""
    known = [case["question"], *case["facts"], *case["allow"], *(t["question"] + " " + t["answer"] for t in case["history"])]
    return sorted(figures(re.sub(r"(?m)^\s*\d+[.)] ", "", answer)) - figures(normalise(" ".join(known).replace("|", " "))))


def bound(subject, figure, answer):
    return any(subject.lower() in sentence and present(figure, sentence) for sentence in re.split(r"(?<=[.!?;])\s+", answer))


def judge(case, state, result):
    """One grade per answer. `direct`, `clarified` and `refused` are the only passing grades; a quotation handed back
    instead of an answer (`quoted`), a missing or wrong citation (`uncited`), extra claims (`padded`) and a figure bound
    to the wrong subject (`misbound`) are failures of their own kind."""
    raw = result.get("answer") or ""
    body = re.sub(r"\[[^\]\n]*#\w+\]", " ", raw)  # a citation label holds file names and ids, not facts
    answer = normalise(body)
    missing = [f for f in case["facts"] if not present(f, answer)]
    forbidden = [f for f in case["absent"] if present(f, answer)]
    extra = unasked_figures(case, normalise(body)) if case["expect"] == "answer" else []
    misbound = [subject for subject, figure in case["bind"] if not bound(subject, figure, answer)]
    outcome, abstained = result.get("answer_outcome"), result.get("abstained")
    cited = {c.get("source_display_name") for c in result.get("citations") or []}
    uncited = [s for s in case["sources"] if s not in cited]
    quoted = "prose_limited" in (result.get("citation_violations") or []) or bool(re.search(r"(?m)^> ", raw))
    if state != "succeeded":
        grade = "failed"
    elif case["expect"] == "refuse":
        grade = "refused" if abstained is True and outcome in ("insufficient_evidence", "clarification_required") else "wrong"
    elif case["expect"] == "clarify":  # asking which one is the only right reply; a list of answers is not
        grade = "clarified" if outcome == "clarification_required" else "unclarified"
    elif abstained is not False:
        grade = "false_refusal"
    elif forbidden or extra:
        grade = "padded"
    elif quoted:
        grade = "quoted"
    elif missing:
        grade = "incomplete"
    elif misbound:
        grade = "misbound"
    elif uncited:
        grade = "uncited"
    else:
        grade = "direct"
    passed = grade in ("direct", "clarified", "refused")
    return {"passed": passed, "grade": grade, "facts_present": not missing if case["facts"] else None, "missing": missing,
            "forbidden_present": forbidden, "extra_figures": extra, "misbound": misbound, "uncited_sources": uncited,
            "quoted_verbatim": quoted, "false_warning": bool(passed and result.get("warning_codes"))}


def tally(records):
    """Directness, quotation fallback, refusals and warnings counted apart, never folded into one pass count."""
    grades = {}
    for record in records:
        grades[record["grade"]] = grades.get(record["grade"], 0) + 1
    return {"passed": sum(r["passed"] for r in records), "asked": len(records), "grades": dict(sorted(grades.items())),
            "quoted_verbatim": [r["id"] for r in records if r["quoted_verbatim"]],
            "false_refusals": [r["id"] for r in records if r["grade"] == "false_refusal"],
            "false_warnings": [r["id"] for r in records if r["false_warning"]],
            "failed": [r["id"] for r in records if not r["passed"]]}


# -- documents -------------------------------------------------------------
def write_pdf(path, lines):
    """One page of Helvetica text with a real text layer, so no library beyond the standard one is needed."""
    text = b"".join(b"BT /F1 %d Tf 72 %d Td (%s) Tj ET\n" % (18 if i == 0 else 12, 740 - 40 * i, line.encode("ascii"))
                    for i, line in enumerate(lines))
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
               b"/Resources << /Font << /F1 5 0 R >> >> >>",
               b"<< /Length %d >>\nstream\n%sendstream" % (len(text), text),
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % at for at in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    path.write_bytes(bytes(out))


def write_documents(folder):
    import docx, openpyxl

    folder.mkdir(exist_ok=True)
    for name, text in TEXT_DOCUMENTS.items():
        (folder / name).write_text(text)
    leave = docx.Document()
    leave.add_heading(DOCX_PARAGRAPHS[0], level=1)
    for paragraph in DOCX_PARAGRAPHS[1:]:
        leave.add_paragraph(paragraph)
    leave.save(folder / "leave.docx")
    book = openpyxl.Workbook()
    book.active.title = "Teams"
    for row in XLSX_ROWS:
        book.active.append(row)
    book.save(folder / "teams.xlsx")
    write_pdf(folder / "projector.pdf", PDF_LINES)
    return sorted(folder.iterdir())


# -- the daemon --------------------------------------------------------------
def environment(base, binary, model_url, real, hf_home):
    """Nothing of the caller's `DOCKET_*`, `ALPHA_*` or `XDG_*` reaches the daemon; in a real run the two counter settings do."""
    worker = base / "worker.sh"
    worker.write_text(f'#!/bin/sh\necho "$@" >> {base}/launches.log\nexec {sys.executable} -m docket "$@"\n')
    worker.chmod(0o700)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("DOCKET_", "ALPHA_", "XDG_", "OLLAMA_"))}
    env.update(
        HOME=str(base / "home"), XDG_RUNTIME_DIR=str(base), PYTHONPATH=f"{ROOT}/scripts/alpha:{ROOT}/agent/python/src",
        DOCKET_ISOLATED="1", DOCKET_DATA_DIR=str(base / "data"), DOCKET_SOCKET=str(base / "d.sock"),
        DOCKET_WORKER_CMD=f"{worker} worker", DOCKET_IMPORT_CMD=f"{worker} import-run",
        DOCKET_WORKER_LIFECYCLE="on_demand", DOCKET_QUERY_EXECUTION="rust", DOCKET_RUST_EXECUTION="python",
        DOCKET_INFERENCE_RETRIES="0", DOCKET_EMBED_TOKENIZER="heuristic", DOCKET_HEALTH_INTERVAL_MS="0",
        DOCKET_QUERY_MODEL_ADDR=model_url.removeprefix("http://"), OLLAMA_HOST=model_url,
        # the PDF reader's own models, already on this machine; it stays off the GPU and off the network
        HF_HOME=hf_home, HF_HUB_OFFLINE="1", CUDA_VISIBLE_DEVICES="", DOCKET_PDF_SKIP_OCR_WITH_TEXT_LAYER="true",
        ALPHA_GEN_LOG=str(base / "standin-calls.jsonl"))
    if real:
        env.update(ALPHA_GEN_LOG=str(pathlib.Path(os.environ["ALPHA_GEN_LOG"]).resolve()),
                   ALPHA_GEN_CAP=os.environ["ALPHA_GEN_CAP"])
    return env


def calls_made(env):
    path = pathlib.Path(env["ALPHA_GEN_LOG"])
    return sum(1 for line in path.read_text().splitlines() if line.strip()) if path.exists() else 0


def load(service, paths):
    code, body = service.daemon.request("POST", "/v1/imports", {"paths": [str(p) for p in paths]})
    if code not in (200, 202):
        raise RuntimeError(f"the import was refused: {code} {body}")
    return service.until("the import did not finish", lambda: (
        state := service.daemon.request("GET", f"/v1/imports/{body['import_id']}")[1])["state"] in
        ("succeeded", "partial", "failed") and state, limit=900)


def ask(daemon, case):
    body = {"kind": "ask", "question": case["question"]}
    if case["history"]:
        body["history"] = case["history"]
    code, reply = daemon.request("POST", "/v1/tasks", body)
    if code != 202:
        return "refused_request", {}, [reply]
    events = daemon.events(reply["task_id"], timeout=900)
    state = [e["state"] for e in events if e.get("type") == "state"][-1]
    result = next((e["result"] for e in events if e.get("type") == "result"), {})
    return state, result, [e for e in events if e.get("type") == "error"]


def run_question(service, case):
    before, began = calls_made(service.env), time.monotonic()
    try:
        state, result, errors = ask(service.daemon, case)
    except (OSError, IndexError) as error:
        state, result, errors = "no_reply", {}, [type(error).__name__]
    record = {k: case[k] for k in ("id", "kind", "question", "expect", "history")}
    record.update(
        answer=result.get("answer"), state=state, outcome=result.get("answer_outcome"), abstained=result.get("abstained"),
        violations=result.get("citation_violations") or [], warnings=result.get("warning_codes") or [],
        sources=sorted({c.get("source_display_name") for c in result.get("citations") or []}),
        citations=[{"source_display_name": c.get("source_display_name"), "chunk_id": c.get("chunk_id")}
                   for c in result.get("citations") or []],
        model_calls=calls_made(service.env) - before, seconds=round(time.monotonic() - began, 2),
        errors=errors, **judge(case, state, result))
    return record


def show(record):
    facts = {True: "all facts", False: "missing " + ", ".join(record["missing"]), None: "no facts expected"}
    print(f"\n[{'PASS' if record['passed'] else 'FAIL'}: {record['grade']}] {record['id']} ({record['kind']}): "
          f"{record['question']}")
    print(f"  answer : {record['answer']!r}")
    print(f"  outcome: {record['state']} / {record['outcome']}; {facts[record['facts_present']]}"
          + (f"; should not name {', '.join(record['forbidden_present'])}" if record["forbidden_present"] else ""))
    print(f"  quoted verbatim: {'yes' if record['quoted_verbatim'] else 'no'}; model calls: {record['model_calls']}; "
          f"{record['seconds']}s" + (f"; errors: {record['errors']}" if record["errors"] else ""), flush=True)


def most_calls(cases):
    return sum(CALLS_FOLLOW_UP if c["history"] else CALLS_FRESH for c in cases)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", help="write the JSON report here")
    parser.add_argument("--real", action="store_true", help="the local Ollama answers; needs ALPHA_GEN_LOG and ALPHA_GEN_CAP")
    parser.add_argument("--only", help="comma-separated question ids")
    parser.add_argument("--list", action="store_true", help="print the questions and stop")
    parser.add_argument("--keep", help="keep the scratch folder here")
    parser.add_argument("--phrasings", action="store_true", help="ask every phrasing of each question")
    args = parser.parse_args()

    cases = QUESTIONS
    if args.only:
        wanted = [w.strip() for w in args.only.split(",") if w.strip()]
        unknown = sorted(set(wanted) - {c["id"] for c in QUESTIONS})
        if unknown or not wanted:
            parser.error(f"unknown question id: {', '.join(unknown) or args.only!r} (see --list)")
        cases = [c for c in QUESTIONS if c["id"] in wanted]
    if args.phrasings:
        cases = with_phrasings(cases)
    if args.list:
        for c in cases:
            print(f"{c['id']:10} {c['kind']:16} {c['question']}")
        print(f"{len(cases)} questions, at most {most_calls(cases)} generations")
        return 0
    if not args.out:
        parser.error("--out is required")
    if args.real and not (os.environ.get("ALPHA_GEN_LOG", "").strip() and os.environ.get("ALPHA_GEN_CAP", "").strip().isdigit()):
        print("--real needs ALPHA_GEN_LOG (the ledger) and ALPHA_GEN_CAP (a number) in the environment", file=sys.stderr)
        return 2
    if not os.environ.get("DOCKET_TEST_DOCKETD"):
        print("DOCKET_TEST_DOCKETD must name a docketd built from this checkout", file=sys.stderr)
        return 2
    hf_home = os.environ.get("HF_HOME") or str(pathlib.Path.home() / ".cache/huggingface")

    sys.path[:0] = [str(HERE.parent), str(ROOT / "agent/python")]
    import e2e  # the scratch daemon and its client
    from tests.isolation import development_docketd

    binary = development_docketd()
    if binary is None:
        print(f"not a usable development build: {os.environ['DOCKET_TEST_DOCKETD']}", file=sys.stderr)
        return 2
    model = None
    if args.real:
        try:
            with urllib.request.urlopen(LOCAL_OLLAMA + "/api/tags", timeout=10) as reply:
                names = {m["name"] for m in json.load(reply)["models"]}
        except OSError:
            print(f"Ollama does not answer at {LOCAL_OLLAMA}", file=sys.stderr)
            return 2
        missing = {"qwen3.5:9b-q4_K_M", "qwen3-embedding:0.6b"} - names
        if missing:
            print(f"Ollama lacks {', '.join(sorted(missing))}", file=sys.stderr)
            return 2
    else:
        model = e2e.scripted_model.Server(upstream=None)

    base = pathlib.Path(args.keep or tempfile.mkdtemp(prefix="dk-probe-")).resolve()
    (base / "home").mkdir(parents=True, exist_ok=True)
    report = {"real": args.real, "docketd": str(binary), "max_generations": most_calls(cases), "questions": [],
              "not_run": []}
    out = pathlib.Path(args.out)
    completed = False
    try:
        url = LOCAL_OLLAMA if args.real else model.url
        documents = write_documents(base / "documents")
        service = e2e.Service.__new__(e2e.Service)  # its start, stop and HTTP client; its own documents are not wanted
        service.base, service.binary, service.env = base, binary, environment(base, binary, url, args.real, hf_home)
        import harness

        service.daemon = harness.Daemon.__new__(harness.Daemon)
        service.daemon.sock = str(base / "d.sock")
        started_with = calls_made(service.env)
        with service:
            imported = load(service, documents)
            report["import"] = imported
            report["import_model_calls"] = calls_made(service.env) - started_with
            if imported["state"] != "succeeded":
                print(f"warning: the import ended {imported['state']}; see \"import\" in {out}", file=sys.stderr)
            if imported["state"] == "failed":
                raise RuntimeError(f"nothing was imported: {imported}")
            launched = base / "launches.log"
            launches = len(launched.read_text().splitlines()) if launched.exists() else 0
            for at, case in enumerate(cases):
                if args.real and calls_made(service.env) >= int(os.environ["ALPHA_GEN_CAP"]):
                    report["not_run"] = [c["id"] for c in cases[at:]]
                    print("generation cap reached; stopping", file=sys.stderr)
                    break
                record = run_question(service, case)
                report["questions"].append(record)
                show(record)
                out.write_text(json.dumps(report, indent=1))  # what was spent is kept if the run is cut short
            report["workers_launched_for_questions"] = launched.read_text().splitlines()[launches:] if launched.exists() else []
            report["generations"] = calls_made(service.env) - started_with
        completed = True
    except RuntimeError as error:
        print(str(error), file=sys.stderr)
    finally:
        if model:
            model.close()
        records = report["questions"]
        report["summary"] = dict(tally(records), of=len(cases))
        out.write_text(json.dumps(report, indent=1))
        if completed and not args.keep:
            shutil.rmtree(base, ignore_errors=True)
        else:
            print(f"scratch folder: {base}", file=sys.stderr)
    if not completed:
        return 2
    summary = report["summary"]
    print(f"\n{summary['passed']} of {summary['of']} passed; generations: {report['generations']}; "
          f"grades: {summary['grades']}; quoted verbatim: {summary['quoted_verbatim']}; "
          f"false warnings: {summary['false_warnings']}; report: {out}")
    return 0 if summary["passed"] == summary["of"] else 1


if __name__ == "__main__":
    sys.exit(main())
