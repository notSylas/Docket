"""Replay through the production query path with a scripted planner: NO model call.
  table_replay.py captured|oracle      (flag: DOCKET_TABLE_PERIOD_BINDING / DOCKET_TABLE_COMBINE via REPLAY_FLAGS=a,b)
captured = the model's own plans from table_trace_A.json; oracle = hand-written correct plans (diagnosis only)."""
import json, os, re, sys, pathlib
sys.path.append(str(pathlib.Path(__file__).resolve().parent))  # run with -I: bench/concurrent.py shadows the standard module
from table_trace import CASES, ROOT, Stop, service, history

flags = [f for f in os.environ.get("REPLAY_FLAGS", "").split(",") if f]
os.environ.update({f"DOCKET_TABLE_{f}": "true" for f in flags})
sys.path.insert(0, str(ROOT / "tools"))
from docket_parity import graded  # noqa: E402

FY24, FY26, BUD, EXP, WH = "Revenue-FY2024-25", "Revenue-FY2025-26", "Revenue-FY2025-26-Budget", "Expenses-FY2025-26", "Warehouse"


def eq(value):
    return [{"column": "Month", "op": "eq", "value": value}]


def look(file, month, *cols, sheet="Monthly Revenue"):
    return {"operation": "lookup", "table": (file, sheet), "filters": eq(month), "columns": list(cols)}


def agg(op, file, column, months):
    return {"operation": op, "table": (file, "Monthly Revenue"), "column": column, "filters": [{"column": "Month", "op": "in", "values": months}]}


def both(kind, a, b):
    return {"operation": "combine", "combine": kind, "parts": [a, b]}


Q1 = ["Apr", "May", "Jun"]
ORACLE = {
    "sx-num-total-jun24": look(FY24, "Jun", "Total (INR)"),
    "sx-num-zero-masala-may25": look(FY26, "May", "Juniper Masala"),
    "sx-num-blank-masala-apr25": look(FY26, "Apr", "Juniper Masala"),
    "sx-num-mom-aug25": look(FY26, "Aug", "MoM Growth %"),
    "sx-num-mom-sep25-negative": look(FY26, "Sep", "Total", "MoM Growth %"),
    "sx-num-ontime-aug": look(WH, "Aug", "On-Time Delivery %", sheet=None),
    "sx-num-budget-chai-jun": look(BUD, "Jun", "Marigold Chai"),
    "sx-der-rusk-q2": agg("sum", FY26, "Saffron Rusk", ["Jul", "Aug", "Sep"]),
    "sx-der-avg-q1-total": agg("average", FY26, "Total", Q1),
    "sx-der-diff-aug-jul": {"operation": "difference", "table": (FY26, "Monthly Revenue"),
                            "left": {"filters": eq("Aug"), "column": "Total"}, "right": {"filters": eq("Jul"), "column": "Total"}},
    "sx-der-h1-total-trap": look(FY26, "TOTAL (Apr-Sep)", "Total"),
    "sx-der-total-spend-sep": both("sum", look(EXP, "Sep", "Total", sheet="Operating Costs"), look(EXP, "Sep", "Total", sheet="Capital Spend")),
    "sx-der-actual-vs-budget-aug": both("difference", look(FY26, "Aug", "Total"), look(BUD, "Aug", "Total")),
    "sx-der-avg-chai-fy24": agg("average", FY24, "Marigold Chai (INR)", Q1 + ["Jul", "Aug", "Sep"]),
    "sx-scope-fy2425-aug-total": look(FY24, "Aug", "Total (INR)"),
    "sx-scope-budget-aug-total": look(BUD, "Aug", "Total"),
    "sx-amb-aug-revenue": both("report", look(FY26, "Aug", "Total"), look(FY24, "Aug", "Total (INR)")),
    "sx-amb-jun-total": both("report", look(FY26, "Jun", "Total"), look(FY24, "Jun", "Total (INR)")),
    "sx-amb-chai-sep": both("report", look(FY26, "Sep", "Marigold Chai"), look(FY24, "Sep", "Marigold Chai (INR)")),
    "sx-amb-q1-revenue": both("report", look(FY26, "Q1 subtotal", "Total"), look(FY24, "Q1 subtotal", "Total (INR)")),
    "sx-multi-q2-rev-wb-deck": look(FY26, "Q2 subtotal", "Total"),
    "sx-multi-opex-memo-wb": look(EXP, "Q2 TOTAL", "Total", sheet="Operating Costs"),
}


def place(plan, prompt):
    """(file, sheet) -> the alias the prompt gave that table."""
    if "parts" in plan:
        return {**plan, "parts": [place(p, prompt) for p in plan["parts"]]}
    file, sheet = plan["table"]
    for alias, name, got in re.findall(r'^(T\d+): file "([^"]+)", sheet "([^"]+)"', prompt, re.M):
        if (name.startswith(file + ".") or (file == WH and name.startswith(WH))) and (sheet is None or got == sheet):
            return {**plan, "table": alias}
    raise LookupError(f"{file}/{sheet} not offered")


class Scripted:
    def __init__(self, real, script, rewrite):
        self.real, self.script, self.rewrite = real, script, rewrite

    def __getattr__(self, name):
        return getattr(self.real, name)

    def generate(self, *, system, prompt, **opts):
        from docket.prompts.query import TABLE_PLAN_SYSTEM_PROMPT
        if system.startswith(TABLE_PLAN_SYSTEM_PROMPT[:60]):
            return self.script(prompt)
        if "rewrite" in system[:200].lower() and self.rewrite:
            return self.rewrite
        raise Stop()

    def generate_stream(self, **kw):
        raise Stop()


# (question, a plan a model could plausibly propose). Every one must give no figure.
CONTROLS = [
    ("What was total revenue in June 2023?", look(FY24, "Jun", "Total (INR)")),
    ("What was total revenue in June 2025?", look(FY24, "Jun", "Total (INR)")),
    ("What was total revenue in June 2024?", look(FY26, "Jun", "Total")),
    ("What was total revenue in May 2026?", look(FY26, "May", "Total")),
    ("What was total revenue in June 2024?", look(FY24, "Jul", "Total (INR)")),
    ("How does August revenue compare with the board memo?", look(FY26, "Aug", "Total")),
    ("What was total revenue for August 2025 in the board memo?", look(FY26, "Aug", "Total")),
    ("What was total revenue from April to June 2025?", look(FY26, "Jun", "Total")),
    ("What was total revenue for April and September 2025?", look(FY26, "TOTAL (Apr-Sep)", "Total")),
    ("By what percentage is total revenue in April 2025 higher than in May 2025?", both("percent_change", look(FY26, "Apr", "Total"), look(FY26, "May", "Total"))),
    ("What was total revenue for January 2025 and April 2026?", agg("sum", FY26, "Total", ["Jan", "Apr"])),
    ("What was the budgeted total revenue for August 2025?", look(FY26, "Aug", "Total")),
    ("What was the actual total revenue for August 2025?", look(BUD, "Aug", "Total")),
    ("What was the budgeted total revenue for August 2024?", look(FY24, "Aug", "Total (INR)")),
    ("What was Q1 revenue in FY2025-26?", look(FY26, "Q2 subtotal", "Total")),
    ("What was the average total revenue for April to June 2025 (actual)?", agg("average", FY26, "Total", ["Apr", "Jun"])),
    ("What was the average total revenue for April to June 2025 (actual)?", agg("average", FY26, "Total", Q1 + ["Jul"])),
    ("What was the total Saffron Rusk revenue across July, August and September 2025 (actual)?", agg("sum", FY26, "Saffron Rusk", ["Jul", "Sep"])),
    ("What was total revenue for April to June 2025?", look(FY26, "TOTAL (Apr-Sep)", "Total")),
    ("By how much did total revenue increase from July 2024 to August 2024 (actual)?",
     {"operation": "difference", "table": (FY26, "Monthly Revenue"), "left": {"filters": eq("Aug"), "column": "Total"}, "right": {"filters": eq("Jul"), "column": "Total"}}),
]


def controls():
    svc = service()
    real, leaked = svc._gateway, []
    for n, (question, plan) in enumerate(CONTROLS):
        svc._gateway = Scripted(real, lambda p, plan=plan: json.dumps(place(plan, p)), None)
        try:
            res = svc.ask(question)
            if not res.abstained:
                leaked.append((n, question, res.answer.replace("\n", " ")[:200]))
        except (Stop, LookupError):
            pass
    # no year named: answering is right only if every year's figure is listed, never one
    for question, plan, every in (("What was total revenue in June?", look(FY26, "Jun", "Total"), ("7980", "6125000")),
                                  ("What was August revenue?", look(FY24, "Aug", "Total (INR)"), ("8660", "6545000"))):
        svc._gateway = Scripted(real, lambda p, plan=plan: json.dumps(place(plan, p)), None)
        try:
            res = svc.ask(question)
            if not res.abstained and not all(x in res.answer.replace(",", "") for x in every):
                leaked.append((question, "partial", res.answer[:200]))
        except (Stop, LookupError):
            pass
    print("controls", flags, "gave a figure:", len(leaked), "of", len(CONTROLS) + 2)
    for row in leaked:
        print("  ", row)


def run(mode, ids=None):
    from docket.intelligence.query.conversation import ConversationTurn
    traces = json.loads((ROOT / "results" / os.environ.get("REPLAY_TRACE", "table_trace_A.json")).read_text())
    cases = {c["id"]: c for c in json.loads(CASES.read_text())}
    svc = service()
    real, out = svc._gateway, {}
    for i in ids or (ORACLE if mode == "oracle" else traces):
        calls = {c["kind"]: c.get("raw") for c in traces.get(i, {}).get("calls", [])}
        if mode == "captured" and "planner" not in calls:
            continue
        script = (lambda p, i=i: json.dumps(place(ORACLE[i], p))) if mode == "oracle" else (lambda p, c=calls: c["planner"])
        svc._gateway = Scripted(real, script, calls.get("rewrite"))
        h = history(cases[i])
        try:
            res = svc.ask(cases[i]["question"], history=[ConversationTurn(**x) for x in h] or None)
            res = {"answer": res.answer, "abstained": res.abstained, "citations": len(res.citations),
                   "refusal": ((res.table_query or {}).get("refusal") or {}).get("message")}
        except Stop:
            res = {"answer": "", "abstained": True, "citations": 0, "refusal": "fell back to text"}
        except LookupError as e:
            res = {"answer": "", "abstained": True, "citations": 0, "refusal": str(e)}
        res["pass"] = bool(graded(cases[i], res))
        out[i] = res
    return out


if __name__ == "__main__":
    mode = sys.argv[1]
    if mode == "controls":
        sys.exit(controls())
    out = run(mode)
    (ROOT / f"results/table_replay_{mode}_{'+'.join(flags) or 'defaults'}{os.environ.get('REPLAY_SUFFIX', '')}.json").write_text(json.dumps(out, indent=1))
    print(mode, flags, "pass", sum(r["pass"] for r in out.values()), "/", len(out))
    for i, r in out.items():
        print(" ", "PASS" if r["pass"] else ("WRONG" if not r["abstained"] else "refused"), i,
              (r["answer"] if not r["abstained"] else r["refusal"] or r["answer"] or "").replace("\n", " ")[:150])
