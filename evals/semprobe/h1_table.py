import json, sys
R = sys.argv[1]
V = ["R0", "R1", "R2", "R3"]; d = {v: {r["id"]: r for r in json.load(open(R + f"/h1_{v}.json"))} for v in V}
cell = lambda r, k: "-" if r.get(k) is None else ("Y" if r[k] is True else "N" if r[k] is False else str(r[k]))  # noqa: E731
print("id   exec  value  ops=truth  hierarchy  unit(result)  provenance  guard   (R0 R1 R2 R3)")
for i in d["R0"]:
    print(i, "|", " ".join("E" if d[v][i]["executes_by_name"] else "X" for v in V), "|", " ".join(cell(d[v][i], "value_correct") for v in V), "|",
          " ".join(cell(d[v][i], "operands_match_truth") for v in V), "|", " ".join(cell(d[v][i], "hierarchy_ok") for v in V), "|",
          " ".join(cell(d[v][i], "unit_result_correct") for v in V), "|", " ".join(cell(d[v][i], "provenance_ok") for v in V), "|",
          " ".join(("ok" if d[v][i].get("guard") == "accepts" else "REF" if d[v][i].get("guard") else "-") for v in V))
print()
for v in V:
    rs = d[v].values(); ex = [r for r in rs if r["executes_by_name"]]
    print(v, "executes_by_name", len(ex), "/23; value correct", sum(bool(r.get("value_correct")) for r in ex), "; operands=truth", sum(r.get("operands_match_truth") is True for r in ex),
          "; hierarchy ok", sum(r.get("hierarchy_ok") is True for r in ex), "of", sum(r.get("hierarchy_ok") is not None for r in ex), "; unit(result) correct", sum(bool(r.get("unit_result_correct")) for r in ex), "/", len(ex),
          "; provenance ok", sum(bool(r.get("provenance_ok")) for r in ex), "; guard refusals of correct oracle", sum(str(r.get("guard", "")).startswith("refuses") for r in ex),
          "; reads outside scope", sum(bool(r.get("reads_outside_scope")) for r in ex))
