"""Retrieval only, on the scratch library, with the 42 public development questions. No generative call, no engine change.
A: production retrieval.  B: A + document profiles (actual/budget, financial year) over a wider pool.  C: A + the units note of each retrieved file.
D: A + the whole sheet of each retrieved row (parent evidence).  Each arm changes one thing.
  . demo/scratch-env.sh && ../document-worker/.venv/bin/python -I bench/retrieval_probe.py"""
import json, os, pathlib, re, statistics, sys, time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent / "document-worker/src"))
assert "scratch-library" in os.environ.get("DOCKET_DATA_DIR", ""), "source demo/scratch-env.sh first"
import yaml
from docket.interfaces.cli.context import AppContext
from docket.services.query.service import QueryService
from docket.services.query.signals import load_eligible_versions
from docket.services.structure.passages import load_chunks

MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
alnum = lambda t: re.sub(r"[^0-9a-z]+", "", str(t).lower())


def fiscal_years(text):
    return {f"{a}-{b}" for a, b in re.findall(r"FY\s?(20\d\d)\s?[-–]\s?(\d\d)", text, re.I)}


def wanted(question):
    """What the question itself says: which kind of figures, which financial year. Empty means it does not say."""
    q = question.lower()
    kind = "budget" if re.search(r"\b(budget|budgeted|plan)\b", q) and "actual" not in q else (
        "actual" if "actual" in q and "budget" not in q else "")
    years = fiscal_years(question)
    for month, year in re.findall(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+(20\d\d)\b", q):
        start = int(year) - (MONTHS.index(month) < 3)
        years.add(f"{start}-{(start + 1) % 100:02d}")
    return kind, years


def main():
    ctx = AppContext()
    svc = QueryService(engine=ctx.engine, table=ctx.vector_writer.table, gateway=ctx.gateway, resolver=ctx.resolver)
    versions = load_eligible_versions(ctx.engine)
    chunks, profile = {}, {}
    with ctx.vector_writer and __import__("sqlalchemy.orm", fromlist=["Session"]).Session(ctx.engine) as s:
        for v in versions:
            name = pathlib.Path(v.path).name
            chunks[v.version_id] = load_chunks(s, v.version_id)
            text = name + " " + " ".join(c.text for c in chunks[v.version_id])
            years = fiscal_years(name) or fiscal_years(text)
            profile[name] = {"kind": "budget" if "budget" in name.lower() else "actual", "years": years,
                             "spreadsheet": name.endswith(".xlsx"),
                             "units": "INR thousands" if re.search(r"INR thousands|in thousands|INR '?000", text, re.I) else ""}
    by_id = {c.chunk_id: (pathlib.Path(v.path).name, c.text) for v in versions for c in chunks[v.version_id]}

    def ranked(question, k=None):
        hits = svc._hybrid(question, None, None, k)
        return [(by_id[r.chunk_id][0], r.chunk_id, by_id[r.chunk_id][1]) for r in hits if r.chunk_id in by_id]

    def arm_a(q):
        return ranked(q)

    def arm_b(q):
        kind, years = wanted(q)
        base = len(ranked(q))

        def fits(name):
            p = profile[name]
            return not ((kind and p["spreadsheet"] and p["kind"] != kind) or (years and p["years"] and not years & p["years"]))
        pool = ranked(q, base * 3)
        return [h for h in pool if fits(h[0])][:base]

    def expand(q, parents, units):
        hits = ranked(q)
        have = {h[1] for h in hits}
        sheets = {(n, t.splitlines()[0]) for n, _, t in hits if t.startswith("Sheet:")}
        sheets = {(n, head.split("|")[0].strip()) for n, head in sheets}
        for v in versions:
            name = pathlib.Path(v.path).name
            mine = {sh for n, sh in sheets if n == name}
            for c in chunks[v.version_id]:
                head = c.text.splitlines()[0].split("|")[0].strip() if c.text else ""
                if c.chunk_id not in have and any(n == name for n, *_ in hits) and (
                        (parents and head in mine) or (units and re.match(r"Sheet: (Notes|About)", head))):
                    hits.append((name, c.chunk_id, c.text))
        return hits

    gold = [q for q in yaml.safe_load((ROOT.parents[1] / "evals/suites/gold-extended.yaml").read_text())["questions"]
            if q.get("split") == "dev" and q.get("answerable") and q.get("gold_spans")]
    typed = {r["id"]: r["typed_pass"] for r in json.loads((ROOT / "results/docket_parity.json").read_text())["rows"]}
    report = {"questions": len(gold), "generative_calls": 0, "arms": {}}
    for label, arm in (("A_baseline", arm_a), ("B_profiles", arm_b), ("C_units_note_only", lambda q: expand(q, False, True)),
                       ("D_parent_sheet_only", lambda q: expand(q, True, False))):
        rows = []
        for q in gold:
            t = time.perf_counter()
            hits = arm(q["question"])
            took = time.perf_counter() - t
            text = alnum(" ".join(h[2] for h in hits))
            spans = [alnum(s) in text for s in q["gold_spans"]]
            docs = {h[0] for h in hits}
            money = any(profile.get(d, {}).get("units") for d in q["source_documents"])
            kind, years = wanted(q["question"])
            wrong = [h for h in hits if (kind and profile[h[0]]["spreadsheet"] and profile[h[0]]["kind"] != kind)
                     or (years and profile[h[0]]["years"] and not years & profile[h[0]]["years"])]
            rows.append({"id": q["id"], "typed_pass": typed.get(q["id"]), "all_spans": all(spans), "spans": f"{sum(spans)}/{len(spans)}",
                         "docs_found": set(q["source_documents"]) <= docs, "units_in_context": ("thousand" in " ".join(h[2] for h in hits).lower()) if money else None,
                         "competing_chunks": len(wrong), "chunks": len(hits), "chars": sum(len(h[2]) for h in hits), "s": round(took, 3),
                         "follow_up": q["type"] == "follow_up"})
        standalone = [r for r in rows if not r["follow_up"]]
        failed = [r for r in standalone if r["typed_pass"] is False]
        units = [r for r in standalone if r["units_in_context"] is not None]
        if label == "A_baseline":
            report["missed_by_baseline"] = [r["id"] for r in standalone if not r["all_spans"]]
            print("baseline misses:", report["missed_by_baseline"])
        report["arms"][label] = {"summary": {
            "all_gold_spans": f"{sum(r['all_spans'] for r in standalone)}/{len(standalone)}",
            "expected_documents": f"{sum(r['docs_found'] for r in standalone)}/{len(standalone)}",
            "gold_spans_present_on_failed_questions": f"{sum(r['all_spans'] for r in failed)}/{len(failed)}",
            "units_note_in_context": f"{sum(r['units_in_context'] for r in units)}/{len(units)}",
            "competing_chunks_total": sum(r["competing_chunks"] for r in standalone),
            "median_chunks": statistics.median(r["chunks"] for r in rows), "median_chars": statistics.median(r["chars"] for r in rows),
            "median_s": round(statistics.median(r["s"] for r in rows), 3)}, "rows": rows}
        print(label, json.dumps(report["arms"][label]["summary"]))
    print("profiles:", json.dumps({n: [p["kind"], sorted(p["years"]), p["units"]] for n, p in profile.items()}))
    (ROOT / "results/retrieval_probe.json").write_text(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
