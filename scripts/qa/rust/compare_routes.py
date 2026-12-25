#!/usr/bin/env python3
"""The same questions over synthetic documents, answered by the Python route and the Rust route, side by side.

Two scratch daemons import the same documents; each question is asked of both before the next one, so a run stopped by the
cap still compares like with like. By default the model is the QA stand-in (mechanics only). With `--real` the local Ollama
answers and every generation is counted in `ALPHA_GEN_LOG` under `ALPHA_GEN_CAP`.

    DOCKET_TEST_DOCKETD=... agent/python/.venv-worker/bin/python scripts/qa/rust/compare_routes.py --out out.json [--real]
"""
import argparse, contextlib, json, os, pathlib, re, shutil, sys, tempfile, threading, time

HERE = pathlib.Path(__file__).resolve()
ROOT = HERE.parents[3]
sys.path[:0] = [str(HERE.parent), str(ROOT / "agent/python")]
import e2e  # noqa: E402
import real_probe as probe  # noqa: E402
from tests.isolation import development_docketd  # noqa: E402

q = probe.question

DOCUMENTS = {
    "shipments.csv": "Depot,Parcels,Weight (kg)\nLeeds,40,120.5\nYork,25,80\nHull,35,99.5\nOverall,100,300\n",
    "donations.csv": 'Campaign,Raised (INR)\nWinter,"1,23,456"\nSpring,"2,00,000"\n',
    "finance.csv": "Unit,Revenue ($bn),Cost (USD mn)\nAtlas,3,200\nBoreal,2,150\n",
    "sales.csv": ("Month,Region,Gross Sales (USD),Net Sales (USD)\nJanuary,North,100,90\nFebruary,North,150,120\n"
                  "January,South,70,60\nFebruary,South,80,75\n"),
    "handbook.md": ("# Staff handbook\n\nNew starters serve a probation period of 6 months. During probation either side may end "
                    "employment with 1 week of notice.\n\nStaff may work from home up to 3 days a week with their manager's "
                    "approval. Core hours are 10am to 4pm.\n\nThe IT helpdesk is on extension 4410.\n"),
    "parking.txt": "Visitor parking.\n\nVisitors may park for up to 2 hours in bays marked V. Permits are issued at reception.\n",
}

EXTRA = [
    q("parcels", "total with Overall row", "What is the total number of Parcels in the shipments table?", ["100"], absent=["200"]),
    q("depots", "count with Overall row", "How many depots are listed in the shipments table?", ["3|three"]),
    q("busiest", "max with Overall row", "Which depot handled the most Parcels?", ["Leeds"], absent=["Overall"]),
    q("raised", "Indian grouping", "What is the total amount Raised across the campaigns?", ["323456|3.23 lakh"]),
    q("spring", "lookup", "How much was Raised by the Spring campaign?", ["200000|2 lakh"]),
    q("margin", "mixed scales", "What is Revenue minus Cost for Atlas?", ["2800|2.8"], expect="clarify"),
    q("atlas", "lookup", "What is the Revenue for Atlas?", ["3"]),
    q("gross", "table total", "What is the total Gross Sales?", ["400"]),
    q("febsouth", "two filters", "What were the Net Sales for South in February?", ["75"]),
    q("avggross", "average", "What is the average Gross Sales?", ["100"]),
    q("topnet", "max", "Which region and month had the highest Net Sales?", ["North", "February"]),
    q("staff", "total (XLSX)", "What is the total Headcount across all teams?", ["50"]),
    q("largest", "max (XLSX)", "Which team has the largest Headcount?", ["Engineering"]),
    q("design", "lookup (XLSX)", "What is the Budget for the Design team?", ["96000"]),
    q("teams", "count (XLSX)", "How many teams are listed?", ["4|four"]),
    q("fewest", "min", "Which company sold the fewest Units?", ["Canto"]),
    q("probation", "prose", "How long is the probation period?", ["6 months|six months"]),
    q("probnotice", "prose", "How much notice is needed to end employment during probation?", ["1 week|one week"]),
    q("remote", "prose", "How many days a week can I work from home?", ["3|three"]),
    q("hours", "prose", "What are the core hours?", ["10am|10 am|10:00", "4pm|4 pm|16:00"]),
    q("helpdesk", "prose", "What is the extension for the IT helpdesk?", ["4410"]),
    q("visitors", "prose", "How long can a visitor park?", ["2 hours|two hours"]),
    q("approval", "reference", "Who approves equipment loans?", ["Maria Lopez"]),
    q("salary", "must refuse", "What is the salary of the chief executive?", expect="refuse"),
    q("gym", "must refuse", "How much does gym membership cost?", expect="refuse"),
    q("glasgow", "absent row", "How many Parcels did the Glasgow depot handle?", expect="refuse"),
    q("march", "absent period", "What were the Net Sales for North in March?", expect="refuse"),
]

# Alternate the two sets, so that a run stopped early has asked a mix of kinds.
CASES = [c for pair in zip(EXTRA, probe.QUESTIONS) for c in pair] + EXTRA[len(probe.QUESTIONS):]
ROUTES = ("python", "rust")


def tree_mib(root_pid):
    kids = {}
    for p in os.listdir("/proc"):
        if p.isdigit():
            try:
                s = open(f"/proc/{p}/stat").read()
                kids.setdefault(int(s[s.rindex(")") + 2:].split()[1]), []).append(int(p))
            except OSError:
                pass
    todo, total = [root_pid], 0
    while todo:
        p = todo.pop()
        todo += kids.get(p, [])
        try:
            total += int(next(l for l in open(f"/proc/{p}/status") if l.startswith("VmRSS")).split()[1])
        except (OSError, StopIteration):
            pass
    return total // 1024


class Memory(threading.Thread):
    def __init__(self, services):
        super().__init__(daemon=True)
        self.services, self.peak, self.done = services, {r: 0 for r in services}, threading.Event()

    def run(self):
        while not self.done.wait(0.1):
            for route, s in self.services.items():
                self.peak[route] = max(self.peak[route], tree_mib(s.proc.pid))


def build(route, base, binary, url, real, hf_home):
    (base / "home").mkdir(parents=True, exist_ok=True)
    env = probe.environment(base, binary, url, real, hf_home)
    if route == "python":
        # The worker goes through the counting wrapper, so its generations are counted and capped like the service's.
        wrapper = base / "counted.sh"
        wrapper.write_text(f"#!/bin/sh\nexec {sys.executable} {ROOT}/scripts/alpha/worker.py\n")
        wrapper.chmod(0o700)
        env.update(DOCKET_QUERY_EXECUTION="python", DOCKET_WORKER_CMD=str(wrapper))
        env.pop("DOCKET_WORKER_LIFECYCLE", None)
    service = e2e.Service.__new__(e2e.Service)
    service.base, service.binary, service.env = base, binary, env
    import harness

    service.daemon = harness.Daemon.__new__(harness.Daemon)
    service.daemon.sock = str(base / "d.sock")
    return service


EXIT = {"passed": 0, "failed": 1, "incomplete": 3}  # 2: the run could not be set up


def status_of(report, routes, expected):
    """A comparison that stopped early, asked nothing or has a failed answer is never a success."""
    rows = report["questions"]
    if not expected or len(rows) != expected or report["not_run"]:
        return "incomplete"
    return "failed" if any(not row[r]["passed"] for row in rows for r in routes) else "passed"


def answer_of(case, record):
    # Indian grouping is compared without its commas.
    plain = dict(record, answer=re.sub(r"(?<=\d),(?=\d)", "", record.get("answer") or ""), answer_outcome=record.get("outcome"),
                 citation_violations=record.get("violations"), warning_codes=record.get("warnings"))
    return probe.judge(case, record["state"], plain)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", required=True)
    parser.add_argument("--real", action="store_true")
    parser.add_argument("--only")
    parser.add_argument("--routes", default=",".join(ROUTES), help="one route alone, to spend calls on it only")
    args = parser.parse_args()
    if args.real and not (os.environ.get("ALPHA_GEN_LOG", "").strip() and os.environ.get("ALPHA_GEN_CAP", "").strip().isdigit()):
        print("--real needs ALPHA_GEN_LOG and ALPHA_GEN_CAP", file=sys.stderr)
        return 2
    wanted = None if args.only is None else [w.strip() for w in args.only.split(",") if w.strip()]
    unknown = sorted(set(wanted or []) - {c["id"] for c in CASES})
    if unknown or wanted == []:
        parser.error(f"unknown or empty question selection: {', '.join(unknown) or args.only!r}")
    cases = [c for c in CASES if wanted is None or c["id"] in wanted]
    routes = [r for r in ROUTES if r in args.routes.split(",")]
    if not routes or set(args.routes.split(",")) - set(ROUTES):
        parser.error(f"--routes must name one or both of {', '.join(ROUTES)}")
    binary = development_docketd()
    if binary is None:
        print("DOCKET_TEST_DOCKETD must name a docketd built from this checkout", file=sys.stderr)
        return 2
    hf_home = os.environ.get("HF_HOME") or str(pathlib.Path.home() / ".cache/huggingface")
    model = None if args.real else e2e.scripted_model.Server(upstream=None)
    url = probe.LOCAL_OLLAMA if args.real else model.url
    base = pathlib.Path(tempfile.mkdtemp(prefix="dk-cmp-")).resolve()
    documents = probe.write_documents(base / "documents")
    for name, text in DOCUMENTS.items():
        (base / "documents" / name).write_text(text)
    documents = sorted((base / "documents").iterdir())
    out = pathlib.Path(args.out)
    report = {"real": args.real, "questions": [], "not_run": [], "import": {}, "memory_mib": {}}
    services = {r: build(r, base / r, binary, url, args.real, hf_home) for r in routes}
    counter = services[routes[0]].env
    started = probe.calls_made(counter)
    cap = int(os.environ["ALPHA_GEN_CAP"]) if args.real else None
    try:
        with contextlib.ExitStack() as running:
            for service in services.values():
                running.enter_context(service)
            for route, service in services.items():
                state = probe.load(service, documents)
                report["import"][route] = state["state"]
                if state["state"] != "succeeded":
                    raise RuntimeError(f"{route}: the import ended {state}")
            report["memory_mib"]["after_import"] = {r: tree_mib(s.proc.pid) for r, s in services.items()}
            memory = Memory(services)
            memory.start()
            for at, case in enumerate(cases):
                # Room for the worst case on both routes, so no question is compared half answered.
                if cap and cap - probe.calls_made(counter) < (8 if case["history"] else 6):
                    report["not_run"] = [c["id"] for c in cases[at:]]
                    break
                row = {"id": case["id"], "kind": case["kind"], "question": case["question"], "expect": case["expect"]}
                for route, service in services.items():
                    record = probe.run_question(service, case)
                    record.update(answer_of(case, record))
                    row[route] = {k: record[k] for k in ("id", "answer", "state", "outcome", "abstained", "passed", "grade",
                                                         "missing", "forbidden_present", "quoted_verbatim", "false_warning",
                                                         "model_calls", "seconds", "errors", "sources")}
                report["questions"].append(row)
                print(f"{case['id']:11} " + "  ".join(
                    f"{r}: {'pass' if row[r]['passed'] else 'FAIL'} {row[r]['model_calls']}c {row[r]['seconds']}s" for r in routes),
                    flush=True)
                out.write_text(json.dumps(report, indent=1))
            report["memory_mib"]["settled"] = {r: tree_mib(s.proc.pid) for r, s in services.items()}
            report["memory_mib"]["peak_during_questions"] = memory.peak
            memory.done.set()
    finally:
        report["generations"] = probe.calls_made(counter) - started if args.real else None
        report["summary"] = {r: dict(probe.tally([row[r] for row in report["questions"]]), of=len(cases)) for r in routes}
        report["status"] = status_of(report, routes, len(cases))
        out.write_text(json.dumps(report, indent=1))
        if model:
            model.close()
    shutil.rmtree(base, ignore_errors=True)
    print(json.dumps({k: report[k] for k in ("status", "summary", "generations", "memory_mib", "not_run")}, indent=1))
    return EXIT[report["status"]]


if __name__ == "__main__":
    sys.exit(main())
