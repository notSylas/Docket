"""The three chart questions again: the first screenshots were blank because of a script error in the fixture."""
import json, pathlib, shutil
src = pathlib.Path("perception.py").read_text()
src = src.replace('for page, *_ in Q:\n    if page in pages:', 'Q = [q for q in Q if q[0] == "chart"]\nfor page, *_ in Q:\n    if page in pages:')
a = src.index('gate("POST", "/__mode", {"real": False, "category": None})\npathlib.Path("perception.json")')
src = src[:a] + '''gate("POST", "/__mode", {"real": False, "category": None})
res = json.loads(pathlib.Path("perception.json").read_text())
res["rows"] = [r for r in res["rows"] if r["page"] != "chart"] + rows
res["pages"]["chart"] = {k: v for k, v in pages["chart"].items() if k not in ("png", "dom")}
res["used"] = gate("GET", "/__state")["used"]
res["note"] += " Chart rows replaced: the fixture drew nothing the first time."
pathlib.Path("perception.json").write_text(json.dumps(res, indent=1))
shutil.copy(pages["chart"]["png"], "screens/chart.png")
print(res["used"])
'''
exec(compile(src, "chart_rerun", "exec"))
