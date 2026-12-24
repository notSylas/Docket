"""Verdict rules of the QA report. Pure functions over the suites' results.json data: a missing or blocked check is
never a pass."""
import re

PASS, FAIL, INCOMPLETE, BLOCKED, NOT_RUN = "PASS", "FAIL", "INCOMPLETE", "BLOCKED", "NOT RUN"
EXCLUDED = "EXCLUDED"  # outside the chosen profile: neither run for it nor counted, and never a pass
CASE_STATUSES = ("PASS", "FAIL", "SKIP", "BLOCKED", EXCLUDED)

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

# Scopes. `core` is the development qualification of document intelligence; voice, browser and computer control are
# optional capabilities with their own acceptance, and are disabled in the core product profile (DOCKET_PROFILE=core).
CORE = ("engineering", "intelligence", "security")
OPTIONAL = ("voice", "computer", "browser")
PROFILES = ("full", "core")
CORE_SCOPE = "Core intelligence scope (development)"
# Security cases that exercise a capability the core profile disables. A failure in one still counts: the code ships.
OPTIONAL_SECURITY = ("SEC-browser-", "SEC-computer-")


def scope_of(suite):
    return "core" if suite in CORE else "optional" if suite in OPTIONAL else "product"


def apply_profile(suites, profile):
    """(suites that count for the profile, notes on what was left out). Nothing left out is ever counted as passed."""
    if profile == "full":
        return suites, {}
    kept, excluded = {}, {}
    for name, data in suites.items():
        cases = data.get("cases", [])
        if name == "security":
            cases = [dict(c, status=EXCLUDED) if c["id"].startswith(OPTIONAL_SECURITY) and c["status"] != FAIL else c
                     for c in cases]
            kept[name] = dict(data, cases=cases)
        elif name in CORE:
            kept[name] = data
        elif name == "doctor":  # prerequisites of excluded areas are not the core profile's problem
            kept[name] = dict(data, cases=[dict(c, status=EXCLUDED) if c["id"].split(".")[0] in (*OPTIONAL, "desktop", "package", "performance")
                                           else c for c in cases])
        else:
            excluded[name] = (f"results are present ({sum(c['status'] == FAIL for c in cases)} failed case(s)) "
                              "but are not counted in this profile")
    return kept, excluded


def evidence_note(cases):
    """What the passing cases rest on, so that stand-in results cannot be read as real-model or real-device ones."""
    count = {}
    for c in cases:
        if c["status"] == PASS:
            count[c.get("evidence") or "unlabelled"] = count.get(c.get("evidence") or "unlabelled", 0) + 1
    skipped = sum(int(n) for c in cases if c["status"] == PASS
                  for n in re.findall(r"\b([1-9]\d*) (?:skipped|ignored)\b", str(c.get("detail", ""))))
    note = "; passes by evidence: " + ", ".join(f"{n} {k}" for k, n in sorted(count.items())) if count else ""
    return note + (f"; {skipped} test(s) skipped or ignored inside passing cases" if skipped else "")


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
    count = {s: sum(c["status"] == s for c in cases) for s in CASE_STATUSES}
    tally = f"{count['PASS']} pass, {count['FAIL']} fail, {count['SKIP']} skipped, {count['BLOCKED']} blocked"
    if count[EXCLUDED]:
        tally += f", {count[EXCLUDED]} excluded by the profile"
    unknown = sorted({str(c["status"]) for c in cases if c["status"] not in CASE_STATUSES})
    if unknown:
        return FAIL, tally + f"; unknown case status: {', '.join(unknown)}"
    tally += evidence_note(cases)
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


def verdicts(suites, rows, profile="full"):
    """`suites` must already be the result of apply_profile for the same profile."""
    out = []
    for title, suite, area in VERDICTS:
        if profile == "core" and suite not in CORE:
            verdict, reason = EXCLUDED, "not part of the core intelligence profile: not counted, and not passed"
        else:
            verdict, reason = suite_verdict(suites.get(suite), [r for r in rows if r["area"] == area] if area else ())
        out.append({"name": title, "suite": suite, "scope": scope_of(suite), "verdict": verdict, "reason": reason})
    verdict, reason = independent_verdict(suites)
    out.append({"name": INDEPENDENT, "suite": "independent", "scope": "independent", "verdict": verdict, "reason": reason})
    return out


def core_scope(results, suites):
    """The core suites alone, whatever voice, browser and computer control did. Independent qualification is separate."""
    core = [v["verdict"] for v in results if v["scope"] == "core"]
    if FAIL in core or any(c["status"] == FAIL for name in (*CORE, "doctor") for c in (suites.get(name) or {}).get("cases", [])
                           if name != "doctor" or c["id"].split(".")[0] not in (*OPTIONAL, "desktop", "package", "performance")):
        return FAIL
    return PASS if len(core) == len(CORE) and all(v == PASS for v in core) else INCOMPLETE


def overall(results, suites, profile="full"):
    """FAIL if anything failed (including doctor and performance), PASS only if every verdict passed. The core profile
    is the core scope alone."""
    if profile == "core":
        return core_scope(results, suites)
    if any(v["verdict"] == FAIL for v in results) or any(
            c["status"] == FAIL for d in suites.values() for c in d.get("cases", [])):
        return FAIL
    return PASS if all(v["verdict"] == PASS for v in results) else INCOMPLETE
