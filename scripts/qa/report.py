#!/usr/bin/env python3
"""QA dashboard: python3 scripts/qa/report.py --out RUN_DIR [--previous OTHER_RUN_DIR] [--profile core] [--strict]

Reads RUN_DIR/<suite>/results.json and writes RUN_DIR/report.html (self-contained, no network), results.json and
junit.xml. Exit code 1 when the overall verdict is FAIL, 2 when a suite's results are unreadable, 3 with --strict (the
release gate) when the overall verdict is anything but PASS. Exit code 0 without --strict is not a pass: read the verdicts."""
import argparse, base64, html, json, mimetypes, os, pathlib, subprocess, sys, time
import xml.etree.ElementTree as ET

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE / "report"))
import verdicts as V  # noqa: E402

SUITES = ["doctor", "engineering", "intelligence", "security", "desktop", "voice", "computer", "browser",
          "performance", "package"]
LEDGER = pathlib.Path(os.environ.get("DOCKET_QA_LEDGER") or ROOT / "research/ledgers/docket-generations.jsonl")
LEDGER_AT_START = 709  # lines when this qualification mission began
IMAGE_LIMIT, AUDIO_LIMIT, EMBED_BUDGET = 1_500_000, 3_000_000, 40_000_000
e = lambda s: html.escape(str(s), quote=True)


def load_suites(run):
    suites, broken = {}, {}
    for path in sorted(run.glob("*/results.json")):
        try:
            data = json.loads(path.read_text())
            assert isinstance(data.get("cases"), list)
            assert all(isinstance(c.get("id"), str) and c.get("status") in V.CASE_STATUSES[:-1] for c in data["cases"])
            suites[path.parent.name] = data
        except Exception as exc:  # noqa: BLE001 - an unreadable result is reported, never counted
            broken[path.parent.name] = f"results.json is unreadable: {type(exc).__name__}"
    return suites, broken


def git(*args):
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True).stdout.strip()


def ledger():
    """The canonical ledger, plus this checkout's copy: calls appended there are not in the canonical count."""
    def count(path):
        try:
            with open(path, "rb") as handle:
                return sum(1 for _ in handle)
        except OSError:
            return None
    lines, local = count(LEDGER), count(ROOT / "research/ledgers/docket-generations.jsonl")
    out = {"path": str(LEDGER), "lines": lines, "checkout_copy_lines": local}
    if lines is not None:
        out.update(at_mission_start=LEDGER_AT_START, since_mission_start=lines - LEDGER_AT_START)
    return out


def previous_run(run, explicit):
    if explicit:
        path = pathlib.Path(explicit) / "results.json"
    else:
        older = [p for p in run.parent.glob("*/results.json") if p.parent != run and p.parent.name < run.name]
        path = max(older, key=lambda p: p.parent.name) if older else None
    try:
        return path.parent, json.loads(path.read_text())
    except Exception:  # noqa: BLE001
        return None


def compare(current, previous):
    """Case status changes and metric movement against an earlier run's results.json."""
    cases = lambda r: {f"{s}:{c['id']}": c["status"] for s, d in r.get("suites", {}).items() for c in d.get("cases", [])}
    metrics = lambda r: {(s, m["name"], m.get("state", "")): m for s, d in r.get("suites", {}).items()
                         for m in d.get("metrics", [])}
    now, then = cases(current), cases(previous)
    mn, mt = metrics(current), metrics(previous)
    return {
        "changed": [{"case": k, "was": then[k], "now": now[k]} for k in sorted(now) if k in then and now[k] != then[k]],
        "added": sorted(set(now) - set(then)), "removed": sorted(set(then) - set(now)),
        "metrics": [{"suite": k[0], "name": k[1], "state": k[2], "was": mt[k]["value"], "now": mn[k]["value"],
                     "unit": mn[k]["unit"]} for k in sorted(mn) if k in mt],
    }


def build(run, previous=None, profile="full"):
    loaded, broken = load_suites(run)
    # Results of different code are never assembled into one verdict.
    head = git("rev-parse", "HEAD")
    identity = lambda d: json.dumps(d.get("candidate") or d.get("commit"), sort_keys=True)
    marker = run / "run.json"
    if marker.is_file():
        keep = json.dumps(json.loads(marker.read_text()).get("candidate"), sort_keys=True)
    else:
        seen = {identity(d) for d in loaded.values()}
        current = {identity(d) for d in loaded.values() if d.get("commit") == head}
        keep = seen.pop() if len(seen) == 1 else current.pop() if len(current) == 1 else None
    for name in [n for n, d in loaded.items() if identity(d) != keep]:
        del loaded[name]
        broken[name] = "results come from a different candidate than the rest of this run"
    stale = any(d.get("commit") != head for d in loaded.values())
    suites, excluded = V.apply_profile(loaded, profile)
    checklist = json.loads((HERE / "checklist.json").read_text())
    rows = V.checklist_rows(checklist, suites)
    if profile == "core":
        rows = [dict(r, status=V.EXCLUDED, note="not part of the core intelligence profile", cases=[]) for r in rows]
    results = V.verdicts(suites, rows, profile)
    data = {"profile": profile, "core_scope": V.core_scope(results, suites), "excluded": excluded,
        "generated": time.strftime("%Y-%m-%d %H:%M:%S"), "run": str(run), "commit": git("rev-parse", "HEAD"),
        "branch": git("rev-parse", "--abbrev-ref", "HEAD"),
        "uncommitted_files": len([l for l in git("status", "--porcelain").splitlines() if l]),
        "overall": V.overall(results, suites, profile), "verdicts": results, "checklist": rows,
        "not_run": [s for s in SUITES if s not in loaded and (profile == "full" or s in (*V.CORE, "doctor"))], "broken": broken, "ledger": ledger(), "suites": suites,
    }
    if (broken or stale) and data["overall"] == V.PASS:
        data["overall"] = V.INCOMPLETE
    found = previous_run(run, previous)
    data["comparison"] = dict(compare(data, found[1]), previous=str(found[0])) if found else None
    return data


def junit(data):
    root = ET.Element("testsuites")

    def suite(name, cases):
        node = ET.SubElement(root, "testsuite", name=name, tests=str(len(cases)),
                             failures=str(sum(c[1] == "FAIL" for c in cases)),
                             skipped=str(sum(c[1] not in ("PASS", "FAIL") for c in cases)))
        for case_id, status, detail, seconds, evidence in cases:
            case = ET.SubElement(node, "testcase", classname=f"qa.{name}", name=case_id, time=str(seconds or 0))
            detail = "".join(c for c in detail if c in "\n\t" or ord(c) >= 32)
            if status == "FAIL":
                ET.SubElement(case, "failure", message=detail[:300]).text = detail
            elif status != "PASS":
                ET.SubElement(case, "skipped", message=f"{status}: {detail[:300]}")
            ET.SubElement(case, "properties").append(ET.Element("property", name="evidence", value=evidence))

    for name in dict.fromkeys([*SUITES, *data["suites"]]):
        d = data["suites"].get(name)
        if name in data["broken"]:  # unreadable results are a harness failure, not a skipped suite
            cases = [(f"{name}.results", "FAIL", data["broken"][name], 0, "")]
        elif d:
            cases = [(c["id"], c["status"], c.get("detail", ""), c.get("seconds"), c.get("evidence", "")) for c in d["cases"]]
        else:
            out_of_scope = data["profile"] == "core" and name not in (*V.CORE, "doctor")
            cases = [(f"{name}.not-run", "SKIP", "EXCLUDED by the profile" if out_of_scope else "NOT RUN", 0, "")]
        suite(name, cases)
    status = {"AUTOMATED PASS": "PASS", "AUTOMATED FAIL": "FAIL"}
    suite("checklist", [(r["id"], status.get(r["status"], "SKIP"), f"{r['status']}: {r['note']}", 0, "")
                        for r in data["checklist"]])
    return ET.ElementTree(root)


class Embedder:
    """Screenshots and audio as data URIs within a size budget; larger files are linked relative to the report."""

    def __init__(self, run):
        self.run, self.left = run, EMBED_BUDGET

    def source(self, path, limit):
        size = path.stat().st_size
        if size <= min(limit, self.left):
            self.left -= size
            mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            return f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode()}"
        return e(os.path.relpath(path, self.run))

    def artifact(self, suite, rel):
        path = (self.run / suite / rel).resolve()
        if not path.is_file() or self.run.resolve() not in path.parents:
            return f"<span class=muted>missing: {e(rel)}</span>"
        suffix = path.suffix.lower()
        if suffix in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
            return (f'<figure><a href="{e(os.path.relpath(path, self.run))}"><img loading=lazy alt="{e(rel)}" '
                    f'src="{self.source(path, IMAGE_LIMIT)}"></a><figcaption>{e(rel)}</figcaption></figure>')
        if suffix in (".wav", ".ogg", ".opus", ".mp3", ".flac", ".m4a"):
            return (f'<figure><audio controls preload=none src="{self.source(path, AUDIO_LIMIT)}"></audio>'
                    f'<figcaption>{e(rel)}</figcaption></figure>')
        return f'<a class=file href="{e(os.path.relpath(path, self.run))}">{e(rel)}</a>'


def badge(status):
    kind, icon = {"PASS": ("good", "&#10003;"), "AUTOMATED PASS": ("good", "&#10003;"), "FAIL": ("bad", "&#10007;"),
                  "AUTOMATED FAIL": ("bad", "&#10007;"), "INCOMPLETE": ("warn", "&#9680;"),
                  "PARTIALLY AUTOMATED": ("warn", "&#9680;"), "HUMAN REQUIRED": ("warn", "&#9675;")}.get(status, ("off", "&#8211;"))
    return f'<span class="badge {kind}"><i>{icon}</i> {e(status)}</span>'


def table(head, rows):
    return ('<div class=scroll><table><thead><tr>' + "".join(f"<th>{e(h)}</th>" for h in head) + "</tr></thead><tbody>"
            + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows) + "</tbody></table></div>")


def chart(unit, metrics):
    """One series, one hue: a horizontal bar per metric of the same unit, value printed beside it."""
    top = max((m["value"] for m in metrics), default=0) or 1
    out = [f'<figure class=chart><figcaption>{e(unit)}</figcaption><svg viewBox="0 0 900 {len(metrics) * 26 + 4}" '
           f'role=img aria-label="Measurements in {e(unit)}">']
    for i, m in enumerate(metrics):
        label = f"{m['suite']}: {m['name']}" + (f" ({m['state']})" if m.get("state") else "")
        width = max(2.0, 380 * max(m["value"], 0) / top)
        r = min(4.0, width)
        y = i * 26 + 4
        out.append(f'<g><title>{e(label)}: {m["value"]:g} {e(unit)}, n={m.get("n", 1)}</title>'
                   f'<text x="400" y="{y + 13}" text-anchor="end">{e(label[:66])}</text>'
                   f'<path d="M410 {y}h{width - r:.1f}q{r} 0 {r} {r}v{18 - 2 * r:.1f}q0 {r} -{r} {r}H410z"/>'
                   f'<text x="{418 + width:.1f}" y="{y + 13}">{m["value"]:g}</text></g>')
    return "".join(out) + "</svg></figure>"


CSS = """
:root{color-scheme:light;--bg:#fcfcfb;--ink:#0b0b0b;--muted:#52514e;--line:#e4e3df;--bar:#2a78d6;--good:#006300;--bad:#b42323;--warn:#7a5200}
@media(prefers-color-scheme:dark){:root{color-scheme:dark;--bg:#1a1a19;--ink:#fff;--muted:#c3c2b7;--line:#383835;--bar:#3987e5;--good:#4cc04c;--bad:#ff7b7b;--warn:#fab219}}
body{background:var(--bg);color:var(--ink);font:14px/1.45 system-ui,sans-serif;max-width:1150px;margin:0 auto;padding:24px}
h1,h2,h3{line-height:1.2}h2{margin-top:32px;border-bottom:1px solid var(--line);padding-bottom:4px}
.muted,figcaption{color:var(--muted)}.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%}
td,th{border-bottom:1px solid var(--line);padding:4px 8px;text-align:left;vertical-align:top}
.badge{white-space:nowrap;font-weight:600}.badge i{font-style:normal}.good i{color:var(--good)}.bad i{color:var(--bad)}.warn i{color:var(--warn)}
.detail{white-space:pre-wrap;word-break:break-word;max-width:520px;max-height:14em;overflow:auto}
.media{display:flex;flex-wrap:wrap;gap:12px}figure{margin:0}img{max-width:340px;max-height:260px;border:1px solid var(--line)}
.chart{margin:12px 0}.chart svg{width:100%;height:auto}.chart path{fill:var(--bar)}.chart text{fill:var(--ink);font-size:12px}
"""


def render(data, run):
    media = Embedder(run)
    led = data["ledger"]
    body = [f"<h1>Docket product qualification: {badge(data['overall'])}</h1>",
            f"<p>Profile: <b>{e(data['profile'])}</b>. {e(V.CORE_SCOPE)}: {badge(data['core_scope'])}"
            + (" Voice, browser, computer control, desktop, package and performance are excluded from this verdict."
               if data["profile"] == "core" else "") + "</p>",
            f"<p class=muted>Commit {e(data['commit'])} on {e(data['branch'])}, {data['uncommitted_files']} uncommitted "
            f"file(s) at report time. Generated {e(data['generated'])}. Run directory {e(data['run'])}.</p>",
            "<p>The verdicts are independent of each other. PASS means every check of that area ran and passed; "
            "INCOMPLETE, BLOCKED and NOT RUN are not passes.</p>",
            table(["Verdict", "Scope", "Result", "Basis"],
                  [[e(v["name"]), e(v["scope"]), badge(v["verdict"]), e(v["reason"])] for v in data["verdicts"]])]
    if data["not_run"] or data["broken"]:
        body.append(f"<p>{badge('NOT RUN')} Suites without results: {e(', '.join(data['not_run']) or 'none')}. "
                    + e("; ".join(f"{k}: {v}" for k, v in data["broken"].items())) + "</p>")

    body.append("<h2>Acceptance checklist (23 human items)</h2>")
    counts = {}
    for r in data["checklist"]:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    body.append("<p>" + " &nbsp; ".join(f"{badge(k)}: {v}" for k, v in sorted(counts.items())) + "</p>")
    body.append(table(["Item", "Check", "Status", "What the automation covers / does not", "Cases"],
                      [[e(r["id"]), e(r["text"]), badge(r["status"]), e(r["note"]), e(", ".join(r["cases"]))]
                       for r in data["checklist"]]))
    body.append("<h2>Remaining manual checks</h2><ul>" + "".join(
        f"<li><b>{e(r['id'])}</b> ({e(r['status'])}): {e(r['text'])}</li>"
        for r in data["checklist"] if r["status"] not in ("AUTOMATED PASS", V.EXCLUDED)) + "</ul>"
        "<p>A recording or screenshot is evidence to look at, not a pass of a subjective check.</p>")

    body.append("<h2>Failures and blocked checks</h2>")
    bad = [[e(s), e(c["id"]), e(c["title"]), badge(c["status"]), f"<div class=detail>{e(c.get('detail', ''))}</div>"]
           for s, d in data["suites"].items() for c in d["cases"] if c["status"] != "PASS"]
    body.append(table(["Suite", "Case", "Title", "Status", "Explanation"], bad) if bad else "<p>None recorded.</p>")

    body.append("<h2>Test results by suite</h2>")
    for name in dict.fromkeys([*SUITES, *data["suites"]]):
        d = data["suites"].get(name)
        if not d:
            out_of_scope = data["profile"] == "core" and name not in (*V.CORE, "doctor")
            body.append(f"<h3>{e(name)}: {badge(V.EXCLUDED if out_of_scope else 'NOT RUN')}</h3>"
                        + (f"<p class=muted>{e(data['excluded'][name])}</p>" if name in data["excluded"] else ""))
            continue
        stale = "" if d.get("commit") == data["commit"] else " (run at an earlier commit than this report)"
        body.append(f"<h3>{e(name)}</h3><p class=muted>commit {e(str(d.get('commit'))[:12])}{stale}; "
                    f"{e(d.get('seconds'))} s; started {time.strftime('%Y-%m-%d %H:%M', time.localtime(d.get('started', 0)))}</p>")
        body.append(table(["Case", "Title", "Status", "Evidence", "Seconds", "Detail"], [
            [e(c["id"]), e(c["title"]), badge(c["status"]), e(c.get("evidence", "")), e(c.get("seconds") or ""),
             f"<div class=detail>{e(c.get('detail', ''))}</div>"] for c in d["cases"]]))
        shown = list(dict.fromkeys(a for c in d["cases"] for a in c.get("artifacts", [])))
        if shown:
            body.append(f"<details {'open' if name in ('desktop', 'voice') else ''}><summary>Screenshots, recordings and "
                        f"logs ({len(shown)})</summary><div class=media>"
                        + "".join(media.artifact(name, a) for a in shown) + "</div></details>")

    metrics = [dict(m, suite=s) for s, d in data["suites"].items() for m in d.get("metrics", [])]
    body.append("<h2>Performance</h2><p class=muted>Answer latencies labelled scripted use a stand-in model: they measure "
                "Docket's own overhead, not how long a real answer takes. Refusals are reported separately.</p>")
    for unit in dict.fromkeys(m["unit"] for m in metrics):
        body.append(chart(unit, [m for m in metrics if m["unit"] == unit and isinstance(m["value"], (int, float))]))
    body.append(table(["Suite", "Metric", "State", "Value", "Unit", "n"], [
        [e(m["suite"]), e(m["name"]), e(m.get("state", "")), e(m["value"]), e(m["unit"]), e(m.get("n", 1))]
        for m in metrics]) if metrics else "<p>No measurements in this run.</p>")

    for title, name in (("Security results", "security"), ("Package information", "package")):
        d = data["suites"].get(name)
        body.append(f"<h2>{title}</h2>")
        if not d:
            body.append(f"<p>{badge('NOT RUN')} No {name} results in this run.</p>")
            continue
        body.append(table(["Check", "Status", "Detail"], [
            [e(c["title"]), badge(c["status"]), f"<div class=detail>{e(c.get('detail', ''))}</div>"] for c in d["cases"]]))
        info = run / name / "info.json"
        if info.is_file():
            body.append(f"<pre class=detail>{e(info.read_text()[:20000])}</pre>")

    body.append("<h2>Regression comparison</h2>")
    cmp = data["comparison"]
    if not cmp:
        body.append("<p>No previous run with results to compare against.</p>")
    else:
        body.append(f"<p>Against {e(cmp['previous'])}: {len(cmp['changed'])} status change(s), {len(cmp['added'])} new "
                    f"case(s), {len(cmp['removed'])} case(s) no longer present.</p>")
        if cmp["changed"]:
            body.append(table(["Case", "Was", "Now"], [[e(c["case"]), badge(c["was"]), badge(c["now"])] for c in cmp["changed"]]))
        if cmp["removed"]:
            body.append(f"<p>No longer present: {e(', '.join(cmp['removed']))}</p>")
        if cmp["metrics"]:
            body.append(table(["Metric", "State", "Was", "Now", "Unit"], [
                [e(f"{m['suite']}: {m['name']}"), e(m["state"]), e(m["was"]), e(m["now"]), e(m["unit"])] for m in cmp["metrics"]]))

    body.append("<h2>Generation accounting</h2><p>" + (
        f"Ledger {e(led['path'])}: {led['lines']} lines ({led['since_mission_start']:+d} since this qualification mission "
        f"started at {led['at_mission_start']})." if led["lines"] is not None else f"Ledger not readable: {e(led['path'])}") + "</p>"
        + (f"<p>{badge('INCOMPLETE')} This checkout's own ledger copy has {led['checkout_copy_lines']} lines: calls recorded "
           "there are not in the canonical count above and need reconciling.</p>"
           if led["checkout_copy_lines"] not in (None, led["lines"]) else ""))
    return (f"<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width'>"
            f"<title>Docket QA report</title><style>{CSS}</style></head><body>{''.join(body)}</body></html>")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True)
    parser.add_argument("--previous")
    parser.add_argument("--profile", choices=V.PROFILES, default="full")
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args(argv)
    run = pathlib.Path(args.out).resolve()
    run.mkdir(parents=True, exist_ok=True)
    data = build(run, args.previous, args.profile)
    (run / "results.json").write_text(json.dumps(data, indent=2))
    junit(data).write(run / "junit.xml", encoding="utf-8", xml_declaration=True)
    (run / "report.html").write_text(render(data, run))
    for v in data["verdicts"]:
        print(f"  {v['verdict']:<10} {v['name']}")
    print(f"{V.CORE_SCOPE}: {data['core_scope']}")
    print(f"overall ({args.profile} profile): {data['overall']} -> {run / 'report.html'}")
    if data["overall"] == V.FAIL:
        return 1
    if data["broken"]:
        return 2
    return 3 if args.strict and data["overall"] != V.PASS else 0


if __name__ == "__main__":
    raise SystemExit(main())
