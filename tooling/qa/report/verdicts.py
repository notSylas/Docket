"""Verdict rules of the QA report. Pure functions over the suites' results.json data: a missing or blocked check is
never a pass."""

PASS, FAIL, INCOMPLETE, BLOCKED, NOT_RUN = "PASS", "FAIL", "INCOMPLETE", "BLOCKED", "NOT RUN"

# verdict name -> (suite, checklist area or None)
VERDICTS = [
    ("Engineering regression", "engineering", None),
    ("Desktop acceptance", "desktop", "desktop"),
    ("Voice acceptance", "voice", "voice"),
    ("Computer-control acceptance", "computer", None),
    ("Browser acceptance", "browser", None),
    ("Package readiness", "package", None),
    ("Security regression", "security", None),
    ("Intelligence development regression", "intelligence", None),
]
INDEPENDENT = "Independent intelligence qualification"


def combine_item(item, suites):
    """One checklist item's status from every suite that reported it.

    Returns (status, notes, cases). A claimed AUTOMATED PASS counts only when it names cases that exist in that suite and
    all passed. An item no suite reported is HUMAN REQUIRED."""
    statuses, notes, cases = [], [], []
    for name, data in suites.items():
        by_id = {c["id"]: c for c in data.get("cases", [])}
        for entry in data.get("checklist", []):
            if entry.get("id") != item["id"]:
                continue
            status, note = entry.get("status"), entry.get("note", "")
            linked = [by_id.get(i) for i in entry.get("cases", [])]
            cases += [f"{name}:{i}" for i in entry.get("cases", [])]
            if any(c and c["status"] == "FAIL" for c in linked):
                status, note = "AUTOMATED FAIL", note + " (a linked case failed)"
            elif status == "AUTOMATED PASS" and not (linked and all(c and c["status"] == "PASS" for c in linked)):
                status, note = "HUMAN REQUIRED", note + " (pass claimed without passing linked cases: not accepted)"
            statuses.append(status)
            notes.append(f"{name}: {note}" if note else name)
    if not statuses:
        return "HUMAN REQUIRED", "no automated evidence in this run", []
    if "AUTOMATED FAIL" in statuses:
        status = "AUTOMATED FAIL"
    elif all(s == "AUTOMATED PASS" for s in statuses):
        status = "AUTOMATED PASS"
    elif {"AUTOMATED PASS", "PARTIALLY AUTOMATED"} & set(statuses):
        status = "PARTIALLY AUTOMATED"
    elif "HUMAN REQUIRED" in statuses:
        status = "HUMAN REQUIRED"
    else:
        status = "BLOCKED"
    return status, "; ".join(notes), cases


def checklist_rows(checklist, suites):
    rows = []
    for item in checklist:
        status, note, cases = combine_item(item, suites)
        rows.append({**item, "status": status, "note": note, "cases": cases})
    return rows


def suite_verdict(data, rows=()):
    """(verdict, reason) for one suite; `rows` are the checklist rows of its area, when it has one."""
    failed_items = [r["id"] for r in rows if r["status"] == "AUTOMATED FAIL"]
    if data is None:
        if failed_items:
            return FAIL, "checklist failures: " + ", ".join(failed_items)
        return NOT_RUN, "the suite produced no results in this run"
    cases = data.get("cases", [])
    count = {s: sum(c["status"] == s for c in cases) for s in ("PASS", "FAIL", "SKIP", "BLOCKED")}
    tally = f"{count['PASS']} pass, {count['FAIL']} fail, {count['SKIP']} skipped, {count['BLOCKED']} blocked"
    if count["FAIL"] or failed_items:
        return FAIL, tally + (f"; checklist failures: {', '.join(failed_items)}" if failed_items else "")
    if not count["PASS"]:
        return BLOCKED, tally
    open_items = [r["id"] for r in rows if r["status"] != "AUTOMATED PASS"]
    if count["SKIP"] or count["BLOCKED"] or open_items:
        extra = f"; {len(open_items)} of {len(rows)} checklist items still need a person or are unproven" if open_items else ""
        return INCOMPLETE, tally + extra
    return PASS, tally


def independent_verdict(suites):
    """Only a suite named `independent` with real-model evidence can move this off BLOCKED; nothing in the harness
    produces one, so development suites can never qualify the product."""
    cases = [c for c in (suites.get("independent") or {}).get("cases", []) if c.get("evidence") == "real-model"]
    if not cases:
        return BLOCKED, ("not run: needs an independent author, a new withheld corpus and separate generation "
                         "authorization; development suites are not qualification evidence")
    if any(c["status"] == "FAIL" for c in cases):
        return FAIL, "independent cases failed"
    if all(c["status"] == "PASS" for c in cases):
        return PASS, f"{len(cases)} independent real-model cases"
    return INCOMPLETE, "independent cases blocked or skipped"


def verdicts(suites, rows):
    out = []
    for title, suite, area in VERDICTS:
        verdict, reason = suite_verdict(suites.get(suite), [r for r in rows if r["area"] == area] if area else ())
        out.append({"name": title, "suite": suite, "verdict": verdict, "reason": reason})
    verdict, reason = independent_verdict(suites)
    out.append({"name": INDEPENDENT, "suite": "independent", "verdict": verdict, "reason": reason})
    return out


def overall(results, suites):
    """FAIL if anything failed (including doctor and performance), PASS only if every verdict passed."""
    if any(v["verdict"] == FAIL for v in results) or any(
            c["status"] == "FAIL" for d in suites.values() for c in d.get("cases", [])):
        return FAIL
    return PASS if all(v["verdict"] == PASS for v in results) else INCOMPLETE
