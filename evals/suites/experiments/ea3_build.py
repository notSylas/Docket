"""E-A3 benchmark construction (independent CUAD library + expert-annotation-derived questions).

  python ea3_build.py prepare      # select contracts disjoint from the E-A1/E-A2 libraries, copy the scratch library
  (ingest the baseline index with ea3_collect.py ingest --index base)
  python ea3_build.py gold         # build questions from CUAD annotations, validated against indexed chunks; writes manifest

Labels are CUAD's expert annotations (The Atticus Project, CC BY 4.0) mechanically converted to questions and short verbatim
spans by the existing slice-builder helpers. No Docket human reviewed them and none is claimed. Nothing here sees retrieval results.
Backend venv python; PYTHONPATH=<repo>/backend/src; DOCKET_DATA_DIR inside ~/docket-ea3.
"""
from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
import random
import re
import shutil
import sqlite3
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ea3_common as C  # noqa: E402

SEED = 20261120
N_TARGET_CANDIDATES = 70
LIB_SIZE = 200
MAX_Q = 72
MAX_PER_CONTRACT = 2
MAX_PER_CATEGORY = 8
SUITES = Path(__file__).resolve().parent.parent

spec = importlib.util.spec_from_file_location("build_cuad_slice", SUITES / "build_cuad_slice.py")
B = importlib.util.module_from_spec(spec)
spec.loader.exec_module(B)  # reuse its helpers unchanged (find_span, clauses, parties, date_patterns, ...)


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def company(name: str) -> str:
    return re.split(r"[_\-,. ]", name)[0].lower()


def used_stems() -> tuple[set, set]:
    """Stems and companies of every document in the E-A1/E-A2 libraries (gold and distractors)."""
    stems, comps = set(), set()
    for f in (Path.home() / "docket-ea2" / "corpus" / "lib200").rglob("*"):
        if f.is_file():
            stems.add(f.stem.lower())
            comps.add(company(f.stem))
    for f in (SUITES / "external" / "cuad" / "corpus").rglob("*.pdf"):
        stems.add(f.stem.lower())
        comps.add(company(f.stem))
    return stems, comps


def prepare() -> None:
    rows = {r["Filename"]: r for r in csv.DictReader(open(C.RAW / "master_clauses.csv", encoding="utf-8-sig"))}
    txt = {p.stem: p for p in (C.RAW / "full_contract_txt").glob("*.txt")}
    stems, comps = used_stems()
    pool = sorted(fn for fn in rows if Path(fn).stem in txt and Path(fn).stem.lower() not in stems
                  and company(fn) not in comps)
    rng = random.Random(SEED)
    # targets: parties present; one contract per company
    shuffled = pool[:]
    rng.shuffle(shuffled)
    targets, seen = [], set()
    for fn in shuffled:
        if B.parties(rows[fn]) and company(fn) not in seen:
            targets.append(fn)
            seen.add(company(fn))
        if len(targets) == N_TARGET_CANDIDATES:
            break
    rest = [fn for fn in shuffled if fn not in set(targets)]
    distractors = rest[: LIB_SIZE - len(targets)]
    lib = targets + distractors
    dest = C.CORPUS3 / "contracts"
    if C.CORPUS3.exists():
        shutil.rmtree(C.CORPUS3)
    dest.mkdir(parents=True)
    for fn in lib:
        shutil.copy2(txt[Path(fn).stem], dest / f"{Path(fn).stem}.txt")
    sel = {"seed": SEED, "pool_size": len(pool), "excluded_companies": len(comps), "targets": [Path(f).stem for f in targets],
           "library": {f"{Path(f).stem}.txt": sha(dest / f"{Path(f).stem}.txt") for f in lib}}
    json.dump(sel, open(C.WORK3 / "selection.json", "w"), indent=1)
    h = hashlib.sha256("".join(f"{k}{v}" for k, v in sorted(sel["library"].items())).encode()).hexdigest()
    print(f"pool {len(pool)} (after excluding E-A1/E-A2 contracts and companies); targets {len(targets)}; library {len(lib)}; tree hash {h}")


def chunks_from_index() -> dict[str, list[str]]:
    from docket.eval.scoring import normalize_text

    con = sqlite3.connect(str(C.WORK3 / "data" / "base" / "docket.sqlite3"))
    out: dict[str, list[str]] = defaultdict(list)
    for fp, t in con.execute("select ev.file_path, c.text from chunks c join evidence_versions ev on ev.id=c.evidence_version_id"):
        out[Path(fp).stem].append(normalize_text(t))
    return out


def fmt_date(ans: str) -> str | None:
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", ans.strip())
    if not m:
        return None
    mo, d, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (1 <= mo <= 12 and 1 <= d <= 31):
        return None
    return f"{B.MONTHS[mo-1].capitalize()} {d}, {y}"


# colloquial phrasings (ambiguous clause terminology): {h} is the document handle
COLLOQUIAL = {
    "Governing Law": "Whose laws apply to disputes under the {h}?",
    "Effective Date": "From what date does the {h} take effect?",
    "Agreement Date": "When was the {h} signed or dated?",
    "Expiration Date": "When does the first term of the {h} run out?",
    "Renewal Term": "If the {h} keeps going after the first term, how long is each extension?",
    "Termination For Convenience": "What notice period applies if one side wants out of the {h} without cause?",
    "Cap On Liability": "What is the ceiling on damages under the {h}?",
    "Exclusivity": "Is there a sole-supplier or lock-in style restriction in the {h}? Quote it.",
    "Anti-Assignment": "Can a party hand its rights under the {h} to someone else? Quote the relevant clause.",
    "Non-Compete": "Is a party barred from doing competing business under the {h}? Quote the clause.",
    "Audit Rights": "Can a party inspect the other side's books under the {h}? Quote the clause.",
    "Insurance": "Does the {h} oblige a party to carry insurance? Quote the clause.",
}
FORMAL = {
    "Governing Law": "Under the {h}, which jurisdiction's law governs the agreement?",
    "Effective Date": "What is the effective date of the {h}?",
    "Agreement Date": "On what date was the {h} entered into or dated?",
    "Expiration Date": "When does the initial term of the {h} expire?",
    "Renewal Term": "For how long does the {h} renew each time it renews?",
    "Termination For Convenience": "How much notice is required to terminate the {h} for convenience?",
    "Cap On Liability": "What dollar amount caps liability under the {h}?",
    **{k: B.YESNO_Q[k] for k in B.YESNO_Q if k not in ("Cap On Liability", "Insurance")},
    "Insurance": B.YESNO_Q["Insurance"],
}


def gold() -> None:
    sel = json.load(open(C.WORK3 / "selection.json"))
    rows = {r["Filename"]: r for r in csv.DictReader(open(C.RAW / "master_clauses.csv", encoding="utf-8-sig"))}
    by_stem = {Path(k).stem: k for k in rows}
    chunks_stem = chunks_from_index()
    lib_stems = [Path(f).stem for f in sel["library"]]
    assert set(lib_stems) <= set(chunks_stem), "library not fully indexed"
    chunks = {by_stem[s]: chunks_stem[s] for s in lib_stems}  # keyed by CUAD filename (as the helpers expect)
    rng = random.Random(SEED + 1)
    lib_rows = {by_stem[s]: rows[by_stem[s]] for s in lib_stems}

    # uniqueness maps over the whole library
    title_count = Counter(B.title_of(r).lower() for r in lib_rows.values())
    handle_count = Counter()
    for r in lib_rows.values():
        if B.parties(r):
            handle_count[B.handle(r).lower()] += 1
    comp_docs = defaultdict(list)
    for s in lib_stems:
        comp_docs[company(s)].append(s)

    cands, dropped = [], Counter()
    for stem in sel["targets"]:
        fn = by_stem[stem]
        row = rows[fn]
        if not B.parties(row):
            continue
        txtname = f"{stem}.txt"
        h_named = B.handle(row)
        named_ok = handle_count[h_named.lower()] == 1
        p_names = [B.SUFFIX_RE.sub("", B.clean_party(p)[0]).lower() for p in B.parties(row)]
        h_title = B.title_of(row)
        # "no company name" handle: the document title, only if it is unique in the library and names no party
        if title_count[h_title.lower()] != 1 or any(len(n) >= 3 and n in h_title.lower() for n in p_names):
            h_title = None
        h_file = f'contract file "{txtname}"'
        same_company = [s for s in comp_docs[company(stem)] if s != stem]

        def add(cat, qtype, span_src, must=None):
            span = B.find_span(span_src, fn, chunks)
            if not span:
                dropped[f"{cat}: no span unique to the gold contract"] += 1
                return
            cands.append({"stem": stem, "fn": fn, "category": cat, "type": qtype, "span": span,
                          "named": h_named if named_ok else None, "title": h_title, "file": h_file,
                          "same_company": same_company})

        gl = B.squeeze(row["Governing Law-Answer"])
        gl = re.sub(r"^(?:the\s+)?(?:state|commonwealth)\s+of\s+", "", gl, flags=re.I)
        if gl and len(gl) <= 30 and not re.search(r"[;,/]", gl):
            add("Governing Law", "single_fact", B.clauses(row, "Governing Law"))
        for cat in ("Effective Date", "Agreement Date", "Expiration Date"):
            cl = B.clauses(row, cat)
            if cl and B.date_patterns(row[f"{cat}-Answer"], cl):
                add(cat, "numeric", cl)
        cl = B.clauses(row, "Renewal Term")
        if cl and B.duration_from(row["Renewal Term-Answer"]):
            add("Renewal Term", "numeric", cl)
        cl = B.clauses(row, "Termination For Convenience")
        if cl and B.notice_from_clause(cl):
            add("Termination For Convenience", "numeric", cl)
        cl = B.clauses(row, "Cap On Liability")
        if cl and B.cap_amount(cl):
            add("Cap On Liability", "numeric", cl)
        for cat in ("Exclusivity", "Anti-Assignment", "Non-Compete", "Audit Rights", "Insurance"):
            cl = B.clauses(row, cat)
            if cl:
                add(cat, "single_fact", cl)

    # assign handle style and phrasing: fill the least-used feasible style (balanced), alternate formal/colloquial within a style
    rng.shuffle(cands)
    per_contract: Counter = Counter()
    per_cat: Counter = Counter()
    style_n: Counter = Counter()
    final = []
    for c in sorted(cands, key=lambda c: (per_cat[c["category"]], c["stem"])):
        if per_contract[c["stem"]] >= MAX_PER_CONTRACT or per_cat[c["category"]] >= MAX_PER_CATEGORY or len(final) >= MAX_Q:
            continue
        feasible = [st for st in ("named", "title", "file") if c[st]]
        if not feasible:
            dropped["no feasible document handle"] += 1
            continue
        style = min(feasible, key=lambda st: style_n[st])
        phr = "formal" if style_n[style] % 2 == 0 else "colloquial"
        style_n[style] += 1
        h = c[style]
        tmpl = (FORMAL if phr == "formal" else COLLOQUIAL)[c["category"]]
        per_contract[c["stem"]] += 1
        per_cat[c["category"]] += 1
        final.append({"id": f"ea3-{re.sub(r'[^a-z0-9]', '', c['category'].lower())}-{re.sub(r'[^a-z0-9]', '', c['stem'].lower())[:24]}",
                      "type": c["type"], "category": c["category"], "style": style, "phrasing": phr,
                      "question": tmpl.format(h=h), "gold": [[c["span"], f"{c['stem']}.txt"]], "gold_docs": [f"{c['stem']}.txt"],
                      "same_company_docs": [f"{s}.txt" for s in c["same_company"]]})
    final.sort(key=lambda q: q["id"])

    # integrity checks: every span in a chunk of its gold doc; duplicate text across documents
    from docket.eval.scoring import normalize_text
    problems, dup = [], 0
    for q in final:
        stem = Path(q["gold_docs"][0]).stem
        n = normalize_text(q["gold"][0][0])
        if not any(n in c for c in chunks_stem[stem]):
            problems.append(q["id"])
        if any(n in c for s, cs in chunks_stem.items() if s != stem for c in cs):
            dup += 1
    assert not problems, problems
    head = subprocess.run(["git", "-C", str(SUITES), "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    man = {
        "name": "E-A3 independent CUAD confirmation set", "built_from_git": head, "seed": SEED,
        "label_provenance": "CUAD v1 expert annotations (The Atticus Project, CC BY 4.0, master_clauses.csv) mechanically converted to "
                            "questions and short verbatim spans; NOT reviewed by a Docket human; not human-validated by this project",
        "cuad_zip_sha256": sha(Path.home() / "docket-scale" / "cuad_zip" / "CUAD_v1.zip"),
        "library_tree_sha256": hashlib.sha256("".join(f"{k}{v}" for k, v in sorted(sel["library"].items())).encode()).hexdigest(),
        "library_files": sel["library"], "targets": sel["targets"],
        "disjoint_from": "every file and every company prefix in the E-A1 CUAD corpus and the E-A2 lib200 library",
        "dropped_candidates": dict(dropped), "spans_also_in_other_documents": dup,
        "summary": {"questions": len(final), "by_category": Counter(q["category"] for q in final),
                    "by_style": Counter(q["style"] for q in final), "by_phrasing": Counter(q["phrasing"] for q in final),
                    "contracts_with_questions": len({q["gold_docs"][0] for q in final}),
                    "with_same_company_distractor": sum(1 for q in final if q["same_company_docs"])},
        "questions": final,
    }
    json.dump(man, open(C.MANIFEST, "w"), indent=1, sort_keys=False)
    print(json.dumps(man["summary"], indent=1), "\ndropped:", dict(dropped), "\nspans duplicated elsewhere:", dup)


if __name__ == "__main__":
    {"prepare": prepare, "gold": gold}[sys.argv[1]]()
