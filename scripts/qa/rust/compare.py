#!/usr/bin/env python3
"""The same questions over the same generated library through the Python worker and through `docketd` itself, measuring every
Docket process: start-up, memory (RSS and PSS), CPU time, cold and warm latency, model and embedding requests.

The model server is the QA stand-in (fixed answers, hashed vectors), so nothing here says anything about Ollama or about answer
quality on a real model. Scratch folders only; the documents are imported by the Python import process.

    cargo build --release -p docketd
    DOCKET_TEST_DOCKETD=$PWD/target/release/docketd agent/python/.venv/bin/python scripts/qa/rust/compare.py \
        [--files 190] [--rounds 3] [--warm 10] [--json OUT] [--keep DIR]

`--files 0` measures the three small documents alone.

The library also holds hard negatives: documents worded like the ones asked about but about another entity, period or
version, several of each (`--hard-negatives 0` leaves them out). `shown_target` says how often the right file's passage reached the model (retrieval), `cited_target` how often it was cited
(which also depends on the stand-in's line-picking rule).
The stand-in's vectors are a bag of words, so this measures lexical competition, not a real embedding model.
"""
import argparse, json, os, pathlib, random, re, shutil, sqlite3, statistics, subprocess, sys, tempfile, threading, time

import e2e
from tests.isolation import development_docketd

QUESTIONS = {
    "table sum": (e2e.QUESTION, "245"),
    "prose fact": ("Who approves requests for the warehouse keys?", "facilities manager"),
    "prose figure": ("What was the North region revenue?", "1,100"),
}
FACT = "Access rules.\n\nRequests for the warehouse keys are approved by the facilities manager.\n"
TARGETS = {"table sum": "orders.csv", "prose fact": "access.txt", "prose figure": "regions.txt"}
CONFIGS = {
    "python worker, always (default)": ("python", "always"),
    "python worker, on demand": ("python", "on_demand"),
    "native, on demand": ("rust", "on_demand"),
}
TICK = os.sysconf("SC_CLK_TCK")
# Words for the filler documents: none of them occurs in the two documents the questions are about.
WORDS = ("harbor lantern meadow copper violin glacier orchard pencil saddle thimble walnut beacon canyon ferry granite "
         "juniper kettle magnet nickel pebble quartz ribbon spindle timber velvet willow anchor basalt cedar dune ember "
         "fathom gable hazel inlet jasper kiln ledger mortar nettle oyster plume quill rudder sable tallow umber vessel "
         "wicker yarrow zephyr").split()


def write_filler(folder: pathlib.Path, files: int) -> list[pathlib.Path]:
    """Seeded, so every run generates the same library. Sixteen sections of about one passage each per text file; the last
    two files of every twenty are CSVs, whose columns share no name with the orders table."""
    chooser = random.Random(7)
    folder.mkdir(exist_ok=True)
    paths = []
    for n in range(files):
        if n % 20 >= 18:
            path = folder / f"sensors-{n:03}.csv"
            rows = [f"{chooser.choice(WORDS)}-{i},{chooser.randint(1, 900)},{chooser.choice(WORDS)}" for i in range(100)]
            path.write_text("Sensor,Reading,Site\n" + "\n".join(rows) + "\n")
        else:
            path = folder / f"notes-{n:03}.txt"
            sections = []
            for s in range(16):
                sentences = (" ".join(chooser.choice(WORDS) for _ in range(12)).capitalize() + "." for _ in range(18))
                sections.append(f"Section {s + 1} of record {n}\n\n" + " ".join(sentences))
            path.write_text("\n\n".join(sections) + "\n")
        paths.append(path)
    return paths


#: {file stem: text with `{year}`, `{n}` (a figure) and `{who}`}: near misses of the documents the questions are about.
NEGATIVES = {
    "access-server-room": "Access rules.\n\nRequests for the server room keys are approved by the {who}. Revision {year}.\n",
    "access-warehouse-passes": "Access rules.\n\nRequests for warehouse visitor passes are approved by the {who}. Revision {year}.\n",
    "regions-east": "Regional results {year}.\n\nThe North-East region revenue was {n} pounds. The South-West region revenue was {n} pounds.\n",
    "regions-forecast": "Regional forecast {year}.\n\nThe North region cost forecast was {n} pounds. The South region cost forecast was {n} pounds.\n",
}
ROLES = ("security officer", "shift supervisor", "site director", "duty manager", "office coordinator")


def write_hard_negatives(folder: pathlib.Path, versions: int) -> list[pathlib.Path]:
    """Seeded. `versions` near-duplicates of each, differing only in year, figure and role; plus orders-like tables whose
    columns are deliberately not `Units`, so that the stand-in planner cannot sum them by mistake."""
    chooser = random.Random(11)
    folder.mkdir(exist_ok=True)
    paths = []
    for version in range(versions):
        for stem, text in NEGATIVES.items():
            path = folder / f"{stem}-{version:02}.txt"
            path.write_text(text.format(year=2015 + version % 9, n=f"{chooser.randint(3, 9)},{chooser.randint(100, 999)}",
                                        who=ROLES[version % len(ROLES)]))
            paths.append(path)
        path = folder / f"orders-returned-{version:02}.csv"
        rows = [f"{name},{chooser.randint(1, 200)},{chooser.randint(100, 2000)}.00" for name in ("Acme", "Beta", "Canto")]
        path.write_text("Company,Returned units,Refunded\n" + "\n".join(rows) + "\n")
        paths.append(path)
    return paths


def cited_target(result: dict, name: str) -> bool:
    return any(TARGETS[name] in (str(c.get("source_display_name")) + str(c.get("label"))) for c in result.get("citations") or [])


def planner() -> "e2e.Planner":
    """The `e2e.Planner` server with other replies: a sum over whichever offered table has a Units column (a larger library offers
    several), and otherwise the QA stand-in's own rule (quote the passage line closest to the question), not the fixed
    two-region sum `e2e.Planner` gives, which does not answer the questions asked here."""
    quoting = e2e.scripted_model.scripted_answer
    model = e2e.Planner()

    model.prompts = []  # everything the model was shown, so that retrieval is measured apart from the reply

    def answer(prompt):
        model.prompts.append(prompt)
        for block in re.split(r"(?m)^(?=T\d+: )", prompt):
            label = re.match(r"(T\d+): ", block)
            if label and 'column "Units"' in block:
                return json.dumps({"operation": "sum", "table": label[1], "column": "Units", "filters": []})
        return quoting(prompt)

    e2e.scripted_model.scripted_answer = answer
    return model


def process_table() -> dict[int, tuple[int, int, int]]:
    """pid -> (parent, own CPU ticks, reaped children's CPU ticks)."""
    out = {}
    for entry in pathlib.Path("/proc").glob("[0-9]*"):
        try:
            fields = (entry / "stat").read_text().rsplit(")", 1)[1].split()
        except OSError:
            continue
        out[int(entry.name)] = (int(fields[1]), int(fields[11]) + int(fields[12]), int(fields[13]) + int(fields[14]))
    return out


def tree(root: int, table=None) -> list[int]:
    table = table or process_table()
    found, frontier = [root] if root in table else [], {root}
    while frontier:
        frontier = {pid for pid, row in table.items() if row[0] in frontier}
        found += frontier
    return found


def cpu_seconds(root: int) -> float:
    """CPU of the service and everything it has run, living or reaped."""
    table = process_table()
    return sum(table[pid][1] + table[pid][2] for pid in tree(root, table)) / TICK


def kind(root: int, pid: int) -> str:
    if pid == root:
        return "docketd"
    try:
        command = pathlib.Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return "other"
    if b"--recover-only" in command:
        return "boot recovery"
    if b"\0worker" in command:
        return "python worker"
    return "other"


def memory_mib(root: int, field: str) -> dict[str, float]:
    """`field` is Rss, Pss or Anonymous from smaps_rollup, per kind of process and in total."""
    out: dict[str, float] = {}
    for pid in tree(root):
        try:
            text = pathlib.Path(f"/proc/{pid}/smaps_rollup").read_text()
            value = int(text.split(f"\n{field}:")[1].split()[0]) / 1024
        except (OSError, IndexError):
            continue
        name = kind(root, pid)
        out[name] = out.get(name, 0) + value
    out["total"] = sum(out.values())
    return {name: round(value, 1) for name, value in out.items()}


class Peak:
    """Highest total PSS (and per-kind PSS) seen while the block runs, sampled about every 25 ms."""

    def __init__(self, root: int):
        self.root, self.peak, self.done = root, {}, threading.Event()

    def sample(self):
        while True:
            for name, value in memory_mib(self.root, "Pss").items():
                self.peak[name] = max(self.peak.get(name, 0), value)
            if self.done.wait(0.025):
                return

    def __enter__(self):
        self.thread = threading.Thread(target=self.sample)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.done.set()
        self.thread.join()


def ask(service, model, name: str) -> dict:
    question, expected = QUESTIONS[name]
    calls, embeds, cpu = model.generations, model.embeds, cpu_seconds(service.proc.pid)
    shown = len(model.prompts)
    began = time.monotonic()
    task = service.daemon.ask(question)
    wall = (time.monotonic() - began) * 1000
    result = task.result or {}
    correct = result.get("abstained") is False and expected in (result.get("answer") or "")
    return {"ms": wall, "cpu_ms": 1000 * (cpu_seconds(service.proc.pid) - cpu), "correct": correct,
            "cited_target": cited_target(result, name),
            # a table is offered to the planner by its columns, not by a passage label
            "shown_target": any(('column "Units"' if name == "table sum" else f"[{TARGETS[name]} #") in p
                                for p in model.prompts[shown:]),
            "answer": result.get("answer"), "model_calls": model.generations - calls, "embed_calls": model.embeds - embeds,
            "phases_ms": {k: 1000 * v for k, v in ((result.get("timings") or {}).get("by_phase") or {}).items()}}


def start(service, lifecycle: str) -> dict:
    """Spawn the daemon and time it: HTTP answering, the worker up (always-on only), the boot recovery process gone."""
    service.log = open(service.base / "docketd.log", "ab")
    began = time.monotonic()
    service.proc = subprocess.Popen([str(service.binary)], env=service.env, stdout=service.log, stderr=service.log,
                                    start_new_session=True)
    out = {}
    with Peak(service.proc.pid) as peak:
        service.until("the daemon did not answer", lambda: service.daemon.status())
        out["ready_ms"] = 1000 * (time.monotonic() - began)
        if lifecycle == "always":
            service.until("the worker did not come up", lambda: service.daemon.status()["worker"]["state"] == "up")
            out["worker_up_ms"] = 1000 * (time.monotonic() - began)
        recovery, seen = (lambda: any(kind(service.proc.pid, p) == "boot recovery" for p in tree(service.proc.pid))), False
        while time.monotonic() - began < 60:
            running = recovery()
            seen = seen or running
            if not running and (seen or time.monotonic() - began > 3):
                break
            time.sleep(0.01)
        out["recovery_seen"] = seen
        out["recovery_done_ms"] = 1000 * (time.monotonic() - began)
    out["boot_cpu_s"] = cpu_seconds(service.proc.pid)
    out["boot_peak_total_pss_mib"] = peak.peak.get("total", 0)
    out["recovery_peak_pss_mib"] = peak.peak.get("boot recovery", 0)
    return out


def one_round(service, model, launches: pathlib.Path, execution: str, lifecycle: str, warm: int) -> dict:
    service.env.update(DOCKET_QUERY_EXECUTION=execution, DOCKET_WORKER_LIFECYCLE=lifecycle)
    before = len(launches.read_text().splitlines())
    try:
        out = {"boot": start(service, lifecycle)}
        root = service.proc.pid
        time.sleep(2)
        out["idle_after_boot_pss_mib"] = memory_mib(root, "Pss")
        out["idle_after_boot_rss_mib"] = memory_mib(root, "Rss")
        cpu = cpu_seconds(root)
        time.sleep(10)
        out["idle_cpu_ms_per_s"] = 100 * (cpu_seconds(root) - cpu)
        with Peak(root) as peak:
            out["cold"] = {name: ask(service, model, name) for name in QUESTIONS}
            out["warm"] = {name: [ask(service, model, name) for _ in range(warm)] for name in QUESTIONS}
        out["question_peak_pss_mib"] = peak.peak
        time.sleep(2)
        out["idle_after_questions_pss_mib"] = memory_mib(root, "Pss")
        out["idle_after_questions_rss_mib"] = memory_mib(root, "Rss")
        out["idle_after_questions_anonymous_mib"] = memory_mib(root, "Anonymous")
    finally:
        service.__exit__()
    out["python_launches"] = [line.split()[0] for line in launches.read_text().splitlines()[before:]]
    return out


def median(values):
    values = list(values)
    if isinstance(values[0], dict):
        keys = sorted({k for v in values for k in v})
        return {k: median(v.get(k, 0) for v in values) for k in keys}
    if isinstance(values[0], (int, float)) and not isinstance(values[0], bool):
        return round(statistics.median(values), 1)
    return values[0]


def summarise(rounds: list[dict]) -> dict:
    out = {key: median(r[key] for r in rounds) for key in rounds[0] if key not in ("cold", "warm", "python_launches")}
    out["python_launches_per_round"] = [r["python_launches"] for r in rounds]
    for name in QUESTIONS:
        cold = [r["cold"][name] for r in rounds]
        warm = [row for r in rounds for row in r["warm"][name]]
        out[name] = {
            "correct": f"{sum(a['correct'] for a in cold + warm)}/{len(cold + warm)}",
            "cited_target": f"{sum(a['cited_target'] for a in cold + warm)}/{len(cold + warm)}",
            "shown_target": f"{sum(a['shown_target'] for a in cold + warm)}/{len(cold + warm)}",
            "answer": warm[-1]["answer"],
            **{f"cold_{k}": median(a[k] for a in cold) for k in ("ms", "cpu_ms", "model_calls", "embed_calls")},
            **{f"warm_{k}": median(a[k] for a in warm) for k in ("ms", "cpu_ms", "model_calls", "embed_calls")},
            "warm_p90_ms": round(sorted(a["ms"] for a in warm)[int(0.9 * (len(warm) - 1))], 1),
            "warm_phases_ms": median(a["phases_ms"] for a in warm),
        }
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--files", type=int, default=160, help="filler documents (an import takes at most 200 paths)")
    parser.add_argument("--hard-negatives", type=int, default=6, help="near-duplicate versions of each near-miss document")
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--warm", type=int, default=10)
    parser.add_argument("--only", nargs="*", choices=list(CONFIGS), default=list(CONFIGS))
    parser.add_argument("--json", help="also write the result here")
    parser.add_argument("--keep", help="keep the scratch folder here")
    args = parser.parse_args()
    binary = development_docketd()
    if binary is None:
        print("no usable build: set DOCKET_TEST_DOCKETD", file=sys.stderr)
        return 2
    base = pathlib.Path(args.keep or tempfile.mkdtemp(prefix="dk-compare-"))
    base.mkdir(parents=True, exist_ok=True)
    if args.files + 1 + args.hard_negatives * (len(NEGATIVES) + 1) > 200:
        parser.error("an import takes at most 200 paths: lower --files or --hard-negatives")
    model = planner()
    try:
        service = e2e.Service(base, binary, "python", model, pass_through=False)
        launches, worker = base / "launches.log", base / "worker.sh"
        worker.write_text(worker.read_text().replace("#!/bin/sh\n", f'#!/bin/sh\necho "$@" >> {launches}\n', 1))
        service.env.update(DOCKET_QUERY_MODEL_ADDR=model.url.removeprefix("http://"))
        fact = base / "access.txt"
        fact.write_text(FACT)
        filler = [fact, *write_filler(base / "filler", args.files),
                  *write_hard_negatives(base / "negatives", args.hard_negatives)]
        with service:
            began = time.monotonic()
            service.load()
            code, body = service.daemon.request("POST", "/v1/imports", {"paths": [str(p) for p in filler]})
            assert code in (200, 202), body
            done = service.until("the filler import did not finish", lambda: (
                state := service.daemon.request("GET", f"/v1/imports/{body['import_id']}")[1])["state"] in
                ("succeeded", "partial", "failed") and state, 1800)
            assert done["state"] == "succeeded", done
            import_s = time.monotonic() - began
        database = sqlite3.connect(f"file:{base / 'data/docket.sqlite3'}?mode=ro", uri=True)
        library = {
            "documents": database.execute("SELECT count(*) FROM evidence_versions").fetchone()[0],
            "chunks": database.execute("SELECT count(*) FROM chunks").fetchone()[0],
            "data_mib": round(sum(p.stat().st_size for p in (base / "data").rglob("*") if p.is_file()) / 2**20, 1),
            "import_s": round(import_s, 1),
        }
        database.close()
        rounds = {name: [] for name in args.only}
        for number in range(args.rounds):  # alternated, so drift in the machine's load falls on every configuration
            for name in args.only:
                execution, lifecycle = CONFIGS[name]
                rounds[name].append(one_round(service, model, launches, execution, lifecycle, args.warm))
                print(f"round {number + 1}: {name}", file=sys.stderr)
        report = {"binary": str(binary), "binary_mib": round(binary.stat().st_size / 2**20, 1), "library": library,
                  "load_average": [round(x, 1) for x in os.getloadavg()],
                  "configs": {name: summarise(rows) for name, rows in rounds.items()}}
    finally:
        model.close()
        if not args.keep:
            shutil.rmtree(base, ignore_errors=True)
    print(json.dumps(report, indent=1))
    if args.json:
        pathlib.Path(args.json).write_text(json.dumps(report, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
