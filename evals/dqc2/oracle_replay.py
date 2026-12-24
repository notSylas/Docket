"""Oracle-plan replay: the computational ceiling of the active table pipeline, with NO generative model call.

  PY -I oracle_replay.py LIB OUT.json [--ids p11,s05,...]

For each of the 27 executed diagnostic questions (evals/dqc2/selection_diag.json minus the 3 follow-ups) the hand-built
verified plans in oracle_spec.py are injected as the planner's output into the real `TableQuery.run` (candidates ->
plan parse -> normalize -> merge_parent_filters -> check_plan -> check_only_table -> TableEngine.execute -> check_result
-> render), configured exactly as QueryService._ask_table configures it from Settings (all flags as the diagnostic).
The gateway is a scripted stub: its `generate` returns the oracle plan; it never calls a model.

Two things are recorded separately:
  * reference verification against the ORIGINAL source file (pypdfium2 text for PDF, openpyxl for xlsx, raw text for csv),
    independent of Docling and of the ingested tables;
  * execution of each run, with the stage reached (offered / parsed / validated / executed / result-checked / rendered).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(HERE))


# ---------------------------------------------------------------- original-source verification -------------------

def source_text(path: Path) -> str:
    """Text of the original document, read without the product's own parsers."""
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(str(path))
        try:
            out = []
            for i in range(len(pdf)):
                page = pdf[i]
                tp = page.get_textpage()
                out.append(tp.get_text_range())
                tp.close()
                page.close()
            return "\n".join(out)
        finally:
            pdf.close()
    if suffix in (".xlsx", ".xlsm"):
        import openpyxl
        wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
        out = []
        for ws in wb.worksheets:
            for row in ws.iter_rows(values_only=True):
                out.append(" ".join("" if v is None else (format(v, "g") if isinstance(v, float) and v == int(v) else str(v)) for v in row))
        return "\n".join(out)
    return path.read_text(errors="replace")


def squash(text: str) -> str:
    return re.sub(r"[\s,$]", "", text)


def verify_source(spec_item: dict, docs_dir: Path, cache: dict, passages=()) -> dict:
    """Every `src` token must occur in the named original document (separators ignored); `derived` figures are recomputed."""
    found, missing = [], []
    for doc, token in spec_item.get("src", []):
        if doc not in cache:
            cache[doc] = squash(source_text(docs_dir / doc))
        (found if squash(token) in cache[doc] else missing).append([doc, token])
    derived = []
    for item in spec_item.get("derived", []):
        value = eval(item["expr"], {"__builtins__": {}}, {})  # operands are the verified source figures; arithmetic only
        ok = abs(value - item["value"]) < 0.005
        derived.append({"expr": item["expr"], "value": item["value"], "recomputed": round(value, 4), "ok": ok})
    for token in spec_item.get("text_tokens", []):  # unstructured answers: the expected wording must be in the source
        doc = spec_item["docs"][0]
        if doc not in cache:
            cache[doc] = squash(source_text(docs_dir / doc))
        (found if squash(token).lower() in cache[doc].lower() else missing).append([doc, token])
    pfound = pmissing = 0
    for p in passages:  # the frozen item's verbatim source passages must occur in the original document
        doc = p["doc"]
        if doc not in cache:
            cache[doc] = squash(source_text(docs_dir / doc))
        if squash(p["text"]).lower() in cache[doc].lower():
            pfound += 1
        else:
            pmissing += 1
    has_figures = bool(spec_item.get("src") or spec_item.get("derived"))
    fact_hits = None
    if not has_figures and spec_item.get("docs"):  # text answers: every expected fact's pattern occurs in the original file
        doc = spec_item["docs"][0]
        raw = re.sub(r"\s+", " ", source_text(docs_dir / doc))
        squashed = re.sub(r"[,$]", "", raw)
        fact_hits = [bool(any(re.search(pat, t, re.I) for pat in f["any"] for t in (raw, squashed))) for f in spec_item.get("facts", [])]
    # figures: every operand located in the original file and every derived figure recomputed; text answers: the frozen
    # verbatim passage located in the original file (spreadsheet passages are not literal cell text, so they do not gate figures)
    verified = not missing and all(d["ok"] for d in derived) and (bool(found or derived) if has_figures else (all(fact_hits) if fact_hits else pfound > 0))
    return {"facts_in_source": fact_hits, "verified": verified, "found": found, "missing": missing, "derived": derived,
            "passages_found": pfound, "passages_missing": pmissing}


# ------------------------------------------------------------------- the active pipeline, scripted planner ----------

class ScriptedGateway:
    """Returns the oracle plan as the planner's output. Makes no model call; counts what was asked of it."""

    def __init__(self):
        self.plan_text = "{}"
        self.calls = 0

    def generate(self, *, system, prompt, **opts):
        self.calls += 1
        return self.plan_text

    def __getattr__(self, name):  # the table path calls nothing else
        raise AttributeError(name)


class StageRecorder:
    """Wraps the validators and the engine to record how far one run got."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.executed_calls = 0
        self.executed_ok = 0
        self.checked_ok = 0
        self.validation_calls = []
        self.last_error = None


def build_table_query(svc, gateway, recorder, tq_module):
    """TableQuery configured exactly as QueryService._ask_table configures it."""
    from docket.core.db.engine import get_session_factory
    from docket.knowledge.evidence.store import ContentAddressedStore
    from docket.intelligence.tables.engine import TableEngine

    s = svc._settings
    recovery = bool(getattr(s, "spreadsheet_recovery_enabled", False))
    engine = TableEngine(
        get_session_factory(svc._engine), ContentAddressedStore(s.evidence_store_path), max_pages=s.parse_max_pages,
        row_context=recovery, overlap_tolerance=0.0,
        unit_provenance=bool(getattr(s, "table_unit_provenance", False)),
        unit_suffixes=bool(getattr(s, "table_unit_suffixes", False)))
    original_execute = engine.execute

    def execute(*a, **k):
        recorder.executed_calls += 1
        out = original_execute(*a, **k)
        recorder.executed_ok += 1
        return out
    engine.execute = execute
    tq = tq_module.TableQuery(
        engine, gateway, model=s.table_query_model, num_predict=s.table_query_num_predict, max_tables=s.table_query_max_tables,
        wide_superlatives=recovery, refuse_unmatched_filters=recovery, numeric_contract=recovery,
        expose_repeats=bool(getattr(s, "planner_repeated_labels", False)),
        single_word_heading=bool(getattr(s, "heading_single_word_grounding", False)),
        typed_schema=bool(getattr(s, "planner_typed_schema", False)),
        source_grounding=bool(getattr(s, "planner_source_grounding", False)),
        alternatives=bool(getattr(s, "table_alternatives", False)),
        recovery=bool(getattr(s, "table_recovery", False)), combine=bool(getattr(s, "table_combine", False)), source_bound=bool(getattr(s, "table_source_bound", False)))
    return tq, engine


def resolve_name(want: str, names: list[str], what: str) -> str:
    """Authoring convenience only: "~prefix" is the unique stored name starting with the prefix (case-folded)."""
    if not want.startswith("~"):
        return want
    prefix = want[1:].casefold()
    hits = [n for n in names if " ".join(n.split()).casefold().startswith(prefix)]
    hits = list(dict.fromkeys(hits))
    if len(hits) != 1:
        raise LookupError(f"{what} {want!r} matches {len(hits)} stored names: {hits[:6] if hits else [' '.join(n.split())[:70] for n in names[:30]]}")
    return " ".join(hits[0].split()) if False else hits[0]


def select_table(records: dict, sel: dict):
    """The one stored table a selector names: file substring, optional sheet, optional column prefix, optional row text."""
    found = []
    for vid, rec in records.items():
        if sel["file"] not in rec["identity"]["file_name"]:
            continue
        for t in rec["tables"]:
            if sel.get("sheet") is not None and (t.get("sheet") or "") != sel["sheet"]:
                continue
            names = [c["name"] for c in t["columns"]]
            if any(w.casefold() not in " | ".join(n.casefold() for n in names) for w in sel.get("cols", [])):
                continue
            if sel.get("rows") and not (sel["rows"][0] <= len(t["rows"]) <= sel["rows"][1]):
                continue
            found.append((vid, rec, t))
    if len(found) != 1:
        raise LookupError(f"table selector {sel} matches {len(found)} tables")
    return found[0]


def materialize(plan: dict, records: dict, order: list):
    """Replace every {"table": selector} by its "T<n>" alias (n = position in `order`, appended as needed) and resolve "~" names."""
    plan = json.loads(json.dumps(plan))

    def alias_for(sel):
        vid, rec, t = select_table(records, sel)
        for n, (v, _r, tt) in enumerate(order, 1):
            if tt["id"] == t["id"]:
                return f"T{n}", t
        order.append((vid, rec, t))
        return f"T{len(order)}", t

    def fix_names(obj, table):
        names = [c["name"] for c in table["columns"]]
        from docket.intelligence.tables.units import cell_text
        if isinstance(obj, dict):
            if "column" in obj and isinstance(obj["column"], str):
                obj["column"] = resolve_name(obj["column"], names, "column")
            if "columns" in obj:
                obj["columns"] = [resolve_name(c, names, "column") for c in obj["columns"]]
            if "filters" in obj:
                for f in obj["filters"]:
                    f["column"] = resolve_name(f["column"], names, "filter column")
                    col_ids = {c["id"] for c in table["columns"] if c["name"] == f["column"]}
                    vals = list(dict.fromkeys(" ".join(cell_text(c).split()) for r in table["rows"] for c in r["cells"] if c["column_id"] in col_ids))
                    if isinstance(f.get("value"), str):
                        f["value"] = resolve_name(f["value"], vals, "filter value")
                    if isinstance(f.get("values"), list):
                        f["values"] = [resolve_name(v, vals, "filter value") for v in f["values"]]

    def walk(node):
        if node.get("operation") == "combine":
            for part in node["parts"]:
                walk(part)
            return
        if node.get("operation") in ("difference", "compare"):
            alias, table = alias_for(node["table"])
            node["table"] = alias
            fix_names(node["left"], table)
            fix_names(node["right"], table)
            return
        alias, table = alias_for(node["table"])
        node["table"] = alias
        fix_names(node, table)

    walk(plan)
    return plan


def classify(outcome, recorder, facts, answer):
    """(stage reached, first blocker, facts missing)."""
    refusal = (outcome.record or {}).get("refusal") or {}
    code, message = refusal.get("code"), refusal.get("message")
    if outcome.status == "not_applicable":
        return "offered: none", "no candidate table offered", None
    reached = ["offered", "parsed"]
    if recorder.executed_calls:
        reached.append("validated")
    if recorder.executed_ok:
        reached.append("executed")
    if outcome.status == "answered":
        reached += ["result-checked", "rendered"]
        return "rendered", None, None
    if recorder.executed_calls == 0:
        return "validation", f"validation refused: {code}: {message}", None
    if recorder.executed_ok < recorder.executed_calls:
        return "execution", f"engine refused: {code}: {message}", None
    return "result check", f"result check refused: {code}: {message}", None


def facts_in(facts: list[dict], answer: str) -> tuple[list[str], list[str]]:
    text = re.sub(r"(?<=\d),(?=\d)", "", answer or "")
    got, missing = [], []
    for f in facts:
        (got if any(re.search(p, text, re.I) for p in f["any"]) else missing).append(f["id"])
    return got, missing


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("lib")
    ap.add_argument("out")
    ap.add_argument("--ids", default="")
    ap.add_argument("--docs", default="")
    ap.add_argument("--with-bypass", action="store_true", help="also run the research-only validation-bypass ceiling pass")
    ap.add_argument("--stage", default="")
    a = ap.parse_args()
    import devsetup
    harness = devsetup.setup(a.lib)
    import oracle_spec
    from docket.intelligence.tables import query as tq_module
    spec = {q["id"]: q for q in json.loads((REPO / "evals/dqc1/spec.json").read_text())["questions"]}
    sel = json.loads((HERE / "selection_diag.json").read_text())["chosen"]
    executed = [i for cat, ids in sel.items() if cat != "followup" for i in ids]
    ids = a.ids.split(",") if a.ids else executed
    docs_dir = Path(a.docs) if a.docs else Path(a.lib) / "docs"
    ctx, _ = harness.make_context()
    svc = harness.build_services(ctx, ["dqc1"])["dqc1"]
    from docket.intelligence.query.signals import load_eligible_versions
    allowed_all = [v.version_id for v in load_eligible_versions(svc._engine)]
    diag = {r["id"]: r for r in map(json.loads, open(HERE / "diag_results.jsonl"))}

    def ranked_evidence(question):
        """What production retrieval returns for the question (the passages a mixed answer may quote)."""
        return ctx.resolver.resolve_many([r.chunk_id for r in svc._hybrid(question, None, None)])
    grades = json.loads((HERE / "grading/grades.json").read_text())
    grades = {g["id"]: g for g in grades} if isinstance(grades, list) else grades
    cache: dict = {}
    results = []
    flags = {k: getattr(svc._settings, k) for k in ("unified_engine_enabled", "table_query_enabled", "spreadsheet_recovery_enabled", "table_recovery", "table_combine", "table_alternatives", "heading_recovery", "planner_source_grounding", "planner_typed_schema", "pdf_format_marks")}
    print("flags", flags, flush=True)
    for qid in ids:
        item = spec[qid]
        entry = oracle_spec.SPEC.get(qid, {})
        row = {"id": qid, "category": item["category"], "question": item["question"], "docs": item["docs"],
               "diagnostic_live": {"correct": grades[qid]["correct"], "note": grades[qid]["note"],
                                   "abstained": diag[qid].get("abstained")}}
        row["reference_check"] = verify_source({**entry, "docs": item["docs"], "facts": item["facts"]}, docs_dir, cache, item.get("passages") or []) if entry else {"verified": False, "note": "no spec"}
        row["expressible"] = entry.get("expressible", "no")
        row["expressible_note"] = entry.get("expressible_note", "")
        runs = []
        if entry.get("runs"):
            gateway = ScriptedGateway()
            recorder = StageRecorder()
            tq, engine = build_table_query(svc, gateway, recorder, tq_module)
            records = engine.records(set(allowed_all))
            for run in entry["runs"]:
                try:
                    order: list = []
                    planner = materialize(run["plan"], records, order)
                except LookupError as exc:
                    runs.append({"label": run["label"], "stage": "offered", "answered": False,
                                 "blocker": f"oracle table not located in the library: {exc}"})
                    continue
                entry_run = execute_run(run, planner, order, item, records, tq, gateway, recorder, tq_module, bypass=False,
                                        composition=entry.get("compose"), engine=engine, evidence=ranked_evidence(item["question"]))
                credit(entry_run, entry)
                entry_run["cells_hold_figures"] = cells_hold(order, entry.get("src", []))
                if a.with_bypass and entry_run["stage"] in ("validation", "result check") and not entry_run["answered"]:
                    # same verified plan, ONLY the validation layer removed: can the engine and renderer finish it?
                    entry_run["with_validation_bypassed"] = execute_run(run, planner, order, item, records, tq, gateway, recorder, tq_module, bypass=True)
                    credit(entry_run["with_validation_bypassed"], entry)
                runs.append(entry_run)
        strict = oracle_spec.STRICT.get(qid, {})
        roles = strict.get("roles", {})
        for r in runs:
            r["role"] = roles.get(r["label"], "single")
        row["runs"] = runs
        if strict:
            singles = [r for r in runs if r["role"] == "single"]
            parts = [r for r in runs if r["role"] == "part"]
            row["strict_single_runs"] = [{"label": r["label"], **strict_check(strict, [r], item["docs"])} for r in singles if r.get("answered")]
            row["strict_complete_single_run"] = any(x["strict_ok"] and facts_all_present(item["facts"], next(r for r in singles if r["label"] == x["label"])) for x in row["strict_single_runs"])
            row["strict_sequence"] = strict_check(strict, parts, item["docs"]) if parts and all(r.get("answered") for r in parts) else None
            row["strict_complete_sequence"] = bool(row["strict_sequence"] and row["strict_sequence"]["strict_ok"]
                                                   and facts_all_present(item["facts"], {"answer": " ".join(r["answer"] for r in parts)}))
            row["text_spans_required"] = strict.get("text_spans", [])
            have_text = " ".join(r.get("text_evidence", "") for r in singles)
            row["text_spans_supported"] = bool(row["text_spans_required"]) and all(sp["text"] in have_text for sp in row["text_spans_required"])
        all_got = set()
        for r in runs:
            all_got |= set(r.get("facts_present", []))
        facts_all = [f["id"] for f in item["facts"]]
        single = [r for r in runs if r.get("answered") and not r.get("facts_missing")]
        row["complete_single_pass"] = bool(single)
        row["complete_by_sequence"] = bool(runs) and set(facts_all) <= all_got
        row["facts_missing_after_all_runs"] = [f for f in facts_all if f not in all_got]
        bp = [r.get("with_validation_bypassed") or r for r in runs if r.get("answered") or r.get("with_validation_bypassed")]
        bp_got = set()
        for r in bp:
            bp_got |= set(r.get("facts_present", []))
        row["complete_single_pass_if_validation_bypassed"] = any(r.get("answered") and not r.get("facts_missing") for r in bp)
        row["complete_by_sequence_if_validation_bypassed"] = bool(bp) and set(facts_all) <= bp_got
        row["facts_missing_if_validation_bypassed"] = [f for f in facts_all if f not in bp_got]
        results.append(row)
        print(qid, "ref", row["reference_check"]["verified"], "| runs", [(r["label"], r.get("stage"), r.get("answered")) for r in runs],
              "| single", row["complete_single_pass"], "| seq", row["complete_by_sequence"], flush=True)
    Path(a.out).write_text(json.dumps({"harness": "oracle_replay.py", "stage": a.stage, "with_bypass": a.with_bypass, "model_calls": 0, "note": "OLLAMA_HOST should be a dead port when this is run: any model call would fail", "flags": flags, "results": results}, indent=1, default=str))


def credit(run_result: dict, entry: dict) -> None:
    """A fact a regex finds by accident (a month label, a listing) is not credited when the spec says it was not computed."""
    drop = entry.get("not_credited") or {}
    if drop and run_result.get("facts_present") is not None:
        removed = [f for f in run_result["facts_present"] if f in drop]
        run_result["facts_present"] = [f for f in run_result["facts_present"] if f not in drop]
        run_result["facts_missing"] = sorted(set(run_result.get("facts_missing", [])) | set(removed))
        run_result["not_credited"] = {f: drop[f] for f in removed}


def cells_hold(order: list, src: list) -> dict:
    """Which verified operand figures are present as stored cells of the tables the oracle plan names."""
    from docket.intelligence.tables.units import cell_text
    names = {rec["identity"]["file_name"] for _v, rec, _t in order}
    cells = {re.sub(r"[$(),\s\u2020*+-]", "", cell_text(c)) for _v, _r, t in order for r in t["rows"] for c in r["cells"]}
    cells |= {x.rstrip("0").rstrip(".") if "." in x else x for x in cells}
    out = {}
    for doc, token in src:
        if doc in names:
            key = re.sub(r"[$(),\s]", "", token)
            out[token] = key in cells or (key.rstrip("0").rstrip(".") if "." in key else key) in cells
    return out


class bypass_validation:
    """Research-only: remove the validation layer (grounding, period/threshold/negation checks, combine wording) so the
    engine and renderer can be exercised on a verified plan. Never used by the product."""

    def __init__(self, tq_module):
        import docket.intelligence.tables.combine as combine_module
        self.targets = [(tq_module, "check_plan", lambda *a, **k: None), (tq_module, "check_only_table", lambda *a, **k: None),
                        (tq_module, "numeric_constraints", lambda *a, **k: None), (tq_module, "_grounded", lambda *a, **k: True),
                        (combine_module, "words_support", lambda *a, **k: True)]

    def __enter__(self):
        self.saved = [(m, n, getattr(m, n)) for m, n, _ in self.targets]
        for m, n, f in self.targets:
            setattr(m, n, f)

    def __exit__(self, *exc):
        for m, n, f in self.saved:
            setattr(m, n, f)


def execute_run(run, planner, order, item, records, tq, gateway, recorder, tq_module, bypass: bool, composition=None, engine=None, evidence=None) -> dict:
    recorder.reset()
    gateway.plan_text = json.dumps(planner)
    tq.candidates = lambda *args, _o=order, **kw: list(_o)  # offered: exactly the oracle tables, nothing else changed
    allowed = {v for v, _r, _t in order} | set(item_versions(records, item["docs"]))
    entry_run = {"label": run["label"]}
    try:
        if bypass:
            with bypass_validation(tq_module):
                outcome = tq.run(item["question"], allowed, [], [v for v, _r, _t in order], [])
        else:
            outcome = tq.run(item["question"], allowed, [], [v for v, _r, _t in order], [])
    except Exception as exc:  # noqa: BLE001
        entry_run.update(stage="exception", blocker=f"{type(exc).__name__}: {exc}"[:300], answered=False)
        return entry_run
    composed = None
    if engine is not None and outcome.status == "answered" and evidence is not None:
        # production acquisition of the prose a mixed question needs: nothing here supplies a span (the oracle's own `compose`
        # entries are only the expected result, used by the strict check)
        from docket.intelligence.tables.compose import support_text
        composed = support_text(item["question"], outcome, engine, allowed, evidence)
        if composed is not None:
            outcome = composed.outcome
    stage, blocker, _ = classify(outcome, recorder, item["facts"], outcome.answer)
    got, missing = facts_in(item["facts"], outcome.answer if outcome.status == "answered" else "")
    lineage, computed = lineage_of(outcome.record or {})
    outside = sorted({getattr(e, "source_display_name", "") for e in (outcome.evidence or [])} - set(item["docs"]) - {""})
    entry_run.update(lineage=lineage, computed=computed, evidence_outside_scope=outside)
    if composed is not None and composed.supported:
        entry_run["text_evidence"] = (outcome.answer or "").split("Text evidence", 1)[-1]
    if composed is not None:
        entry_run["composition"] = {"supported": composed.supported, "problems": composed.problems, "components": composed.components}
    entry_run.update(planner=planner, stage=stage, status=outcome.status, answered=outcome.status == "answered",
                     blocker=blocker, answer=(outcome.answer or "")[:1800],
                     refusal=(outcome.record or {}).get("refusal"), facts_present=got, facts_missing=missing,
                     notes=(outcome.record or {}).get("notes"), scripted_planner_calls=gateway.calls)
    return entry_run


def _row_of(locator: dict):
    for key in ("row", "parser_row", "record"):
        if key in (locator or {}):
            return locator[key]
    return None


def lineage_of(record: dict):
    """Operand identities (document, source row, column, cell text) and engine-computed figures of one outcome."""
    parts = record.get("parts") or [record]
    lineage, computed = [], []
    for part in parts:
        doc = (part.get("table") or {}).get("document") or (record.get("table") or {}).get("document")
        for o in part.get("operands") or []:
            lineage.append({"doc": doc, "row": _row_of(o.get("locator")), "col": " ".join(str(o.get("column", "")).split()),
                            "cell": o.get("original"), "unit": o.get("unit"), "role": o.get("role")})
        for key in ("result", "value", "rounded"):
            if part.get(key) not in (None, ""):
                computed.append(str(part[key]))
    for key in ("value", "shown", "formula"):
        if record.get(key) not in (None, ""):
            computed.append(str(record[key]))
    for part in record.get("composition") or []:
        if part.get("value"):
            computed.append(str(part["value"]))
    computed += [str(n) for n in (record.get("notes") or [])]
    return lineage, computed


def _num(text) -> str:
    return re.sub(r"[$(),\s]", "", str(text or "")).lstrip("+").rstrip("0").rstrip(".") if re.search(r"\d", str(text or "")) else str(text or "").strip()


def strict_check(strict: dict, runs: list[dict], docs: list[str]) -> dict:
    """Strict source-identity verification over the runs given (a single run, or the parts of a sequence)."""
    lineage = [x for r in runs for x in (r.get("lineage") or [])]
    computed = " | ".join(c for r in runs for c in (r.get("computed") or []))
    answer = " ".join((r.get("answer") or "") for r in runs)
    missing_ops, wrong_ops = [], []
    for e in strict.get("expect", []):
        same = [x for x in lineage if x["doc"] == e["doc"] and x["row"] == e["row"] and " ".join(str(x["col"]).split()).startswith(" ".join(e["col"].split())[:40])]
        if not same:
            missing_ops.append({"expected": e})
        elif not any(_num(x["cell"]) == _num(e["cell"]) for x in same):
            wrong_ops.append({"expected": e, "found": [x["cell"] for x in same]})
    missing_computed = [c for c in strict.get("computed", []) if c not in computed and c not in re.sub(r"[,\s]", "", computed)]
    # the figure must be one of the computed results, rounded as shown, not a number that happens to be in the answer
    named_missing = []
    for word in strict.get("named", []):
        lines = [re.sub(r"\[[^\]]*\]", "", ln) for ln in answer.splitlines() if "combined result" in ln.lower()]
        if not any(word in ln.lower() for ln in lines):
            named_missing.append(word)
    outside = sorted({d for r in runs for d in (r.get("evidence_outside_scope") or [])})
    return {"operands_missing": missing_ops, "operands_wrong": wrong_ops, "computed_missing": missing_computed,
            "named_missing": named_missing, "evidence_outside_scope": outside,
            "strict_ok": not (missing_ops or wrong_ops or missing_computed or named_missing or outside)}


def facts_all_present(facts, run) -> bool:
    got, missing = facts_in(facts, run.get("answer") or "")
    return not missing


def item_versions(records: dict, docs: list[str]):
    return [vid for vid, rec in records.items() if rec["identity"]["file_name"] in docs]


if __name__ == "__main__":
    main()
