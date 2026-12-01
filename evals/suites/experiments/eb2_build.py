"""E-B2 confirmation-set construction (independent of E-A1..E-A4 question targets; mechanically derived; NOT human-reviewed).

  python eb2_build.py prepare   # select contracts never used as question targets in E-A1..E-A4, build the scratch library (+ duplicate controls)
  (ingest: eb2_collect.py ingest)
  python eb2_build.py gold      # questions from CUAD expert annotations validated against indexed chunks -> eb2_questions.json
  python eb2_build.py power     # power table for the pre-registration
Styles deliberately do NOT quote the file name or the exact title (except the labelled filename control): paraphrased title, partial title,
title+year, date-only, counterparty-named, plus filename control. Colloquial phrasings are NEW wording (not the E-A4 templates).
Labels: CUAD v1 expert annotations (The Atticus Project, CC BY 4.0, master_clauses.csv) mechanically converted to questions and short
verbatim spans. No Docket human reviewed them. The script never sees retrieval results."""
from __future__ import annotations

import csv
import hashlib
import json
import math
import random
import re
import shutil
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ea4_build as EB4  # noqa: E402  (helpers/templates only)
import eb2_common as C  # noqa: E402  (must come last: re-points shared paths)

B = EB4.B
SEED = 20261201
N_TARGETS = 120
N_FAMILY_COMPANIES = 8
N_DUP = 12
N_DISTRACT_FRESH, N_DISTRACT_DEV = 70, 30
MAX_PER_CONTRACT, MAX_PER_CATEGORY = 3, 30
QUOTAS = {"para_title": 44, "partial_title": 36, "title_year": 36, "date_only": 40, "counterparty": 44, "filename": 24}
LIB = C.WORK / "corpus" / "conf"
QFILE = C.EXP / "eb2_questions.json"

COLLOQ = {   # NEW wording, independent of the E-A4 colloquial templates
    "Governing Law": "Which state's courts or laws would settle a dispute about {h}?",
    "Effective Date": "Starting when is {h} in force?",
    "Agreement Date": "What day did the parties put their names on {h}?",
    "Expiration Date": "At what point does {h} come to an end on its own?",
    "Renewal Term": "Does {h} roll into another period automatically, and for how long?",
    "Termination For Convenience": "How many days of warning must one side give to quit {h} early without needing a reason?",
    "Cap On Liability": "What is the most money one side could owe the other under {h}?",
    "Exclusivity": "Does {h} stop a party from using anyone but the other side for these goods or services? Quote it.",
    "Anti-Assignment": "May either side pass {h} on to a new owner without asking? Quote the clause.",
    "Non-Compete": "Are the parties prevented from entering the same line of business as each other under {h}? Quote the clause.",
    "Audit Rights": "Is a party allowed to go through the other side's accounting records under {h}? Quote the clause.",
    "Insurance": "Must a party hold a policy to cover losses under {h}? Quote the clause.",
}
FORMAL = {k: v.replace("the {h}", "{h}") for k, v in EB4.EB3.FORMAL.items()}


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def sha_s(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


company = EB4.company
SYN = {"agreement": ["contract", "arrangement", "deal"]}


def paraphrase(title: str, key: str) -> str:
    """Deterministic paraphrase of a document title: leading 'Master/Form of/Amended and Restated' dropped; the type noun replaced."""
    t = re.sub(r"^(?:master|form of|amended and restated|first amended)\s+", "", title.strip(), flags=re.I)
    h = int(hashlib.sha1(key.encode()).hexdigest(), 16)
    rep = SYN["agreement"][h % 3]
    out = re.sub(r"\bagreement\b", rep, t, flags=re.I)
    return out if out.lower() != title.lower() else out + ""


def earlier_targets() -> set[str]:
    ev = EB4.earlier()
    m4 = json.load(open(C.EA4_DIR / "selection.json")) if (C.EA4_DIR / "selection.json").exists() else {"targets": []}
    return set(ev["e1"]) | set(ev["e3targets"]) | set(m4["targets"])


def prepare() -> None:
    rows = {r["Filename"]: r for r in csv.DictReader(open(C.RAW / "master_clauses.csv", encoding="utf-8-sig"))}
    stems = {Path(f).stem: f for f in rows}
    txt = {p.stem: p for p in (C.RAW / "full_contract_txt").glob("*.txt")}
    targeted = earlier_targets()
    ev = EB4.earlier()
    used = ev["e1"] | ev["e2"] | ev["e3lib"] | {Path(k).stem for k in json.load(open(C.EA4_DIR / "selection.json"))["library"]}
    tcomp = {company(s) for s in targeted}
    pool = sorted(s for s in stems if s in txt and s not in targeted and company(s) not in tcomp and B.parties(rows[stems[s]]))
    rng = random.Random(SEED)
    by_comp = defaultdict(list)
    for s in stems:
        by_comp[company(s)].append(s)
    fam = sorted(c for c, ss in by_comp.items() if len([x for x in ss if x in pool]) >= 2 and all(x in txt for x in ss) and len(ss) <= 4)
    rng.shuffle(fam)
    fam_companies = fam[:N_FAMILY_COMPANIES]
    fam_targets = [s for c in fam_companies for s in sorted(x for x in by_comp[c] if x in pool)[:2]]
    singles = [s for s in pool if s not in fam_targets and company(s) not in fam_companies]
    rng.shuffle(singles)
    targets = fam_targets + singles[: N_TARGETS - len(fam_targets)]
    tset = set(targets)
    tcomps = {company(s) for s in targets}
    fam_sibs = [s for c in fam_companies for s in by_comp[c] if s not in tset]
    rest = [s for s in singles[N_TARGETS - len(fam_targets):] if company(s) not in tcomps]
    dev_pool = sorted(s for s in targeted if s in txt and company(s) not in tcomps)
    rng.shuffle(dev_pool)
    distractors = fam_sibs + rest[:N_DISTRACT_FRESH] + dev_pool[:N_DISTRACT_DEV]
    dups = sorted(rng.sample(targets, N_DUP))
    if LIB.exists():
        shutil.rmtree(LIB)
    LIB.mkdir(parents=True)
    files, copy_of = {}, {}
    for s in targets + distractors:
        shutil.copy2(txt[s], LIB / f"{s}.txt")
        files[f"{s}.txt"] = sha(LIB / f"{s}.txt")
    for s in dups:
        shutil.copy2(txt[s], LIB / f"{s}(1).txt")
        files[f"{s}(1).txt"] = sha(LIB / f"{s}(1).txt")
        copy_of[f"{s}(1).txt"] = f"{s}.txt"
    sel = {"seed": SEED, "targets": targets, "fam_companies": fam_companies, "distractors": distractors, "dups": dups, "copy_of": copy_of,
           "library": files, "pool_eligible": len(pool), "targeted_excluded": len(targeted),
           "distractor_prior_use": {"never_in_any_library": sum(1 for s in distractors if s not in used)},
           "target_prior_library_exposure": {"in_earlier_library_as_distractor": sum(1 for s in targets if s in used), "fresh": sum(1 for s in targets if s not in used)}}
    json.dump(sel, open(C.WORK / "conf_selection.json", "w"), indent=1)
    print(json.dumps({k: (len(v) if isinstance(v, (list, dict)) else v) for k, v in sel.items()}, indent=1))


def chunks_from_index() -> dict[str, list[str]]:
    from docket.eval.scoring import normalize_text

    con = sqlite3.connect(f"file:{C.WORK}/conf-data/docket.sqlite3?mode=ro&immutable=1", uri=True)
    out: dict[str, list[str]] = defaultdict(list)
    for fp, t in con.execute("select ev.file_path, c.text from chunks c join evidence_versions ev on ev.id=c.evidence_version_id"):
        out[Path(fp).name].append(normalize_text(t))
    return out


def gold() -> None:
    from docket.eval.scoring import normalize_text

    sel = json.load(open(C.WORK / "conf_selection.json"))
    rows = {r["Filename"]: r for r in csv.DictReader(open(C.RAW / "master_clauses.csv", encoding="utf-8-sig"))}
    by_stem = {Path(k).stem: k for k in rows}
    cs = chunks_from_index()
    copy_of = sel["copy_of"]
    rng = random.Random(SEED + 1)
    lib_files = sorted(f for f in sel["library"] if f not in copy_of)
    lib_stems = [Path(f).stem for f in lib_files]
    lib_rows = {Path(f).stem: rows[by_stem[Path(f).stem]] for f in lib_files}
    chunks = {Path(f).stem: cs[f] for f in lib_files}
    missing = [f for f in lib_files if f not in cs]
    assert not missing, missing[:3]
    # uniqueness maps over the library (a duplicate copy counts as the same document)
    title_key = {s: " ".join(B.normalize_text(B.title_of(lib_rows[s])).split()) for s in lib_stems}
    para_key = {s: " ".join(B.normalize_text(paraphrase(B.title_of(lib_rows[s]), s)).split()) for s in lib_stems}
    year_of = {}
    for s in lib_stems:
        d = EB4.date_from_clause(lib_rows[s]["Agreement Date-Answer"], B.clauses(lib_rows[s], "Agreement Date"))
        year_of[s] = d
    tcount = Counter(title_key.values())
    date_count = Counter(year_of[s] for s in lib_stems if year_of[s])
    comp_docs = defaultdict(list)
    for s in lib_stems:
        comp_docs[company(s)].append(s)
    head = {s: " ".join(chunks[s][:3]) for s in lib_stems}
    sh_cache: dict = {}

    def partial_of(title: str) -> str | None:
        t = re.sub(r"\b(agreement|contract)\b", "", re.sub(r"^(?:master|form of|amended and restated)\s+", "", title, flags=re.I), flags=re.I).strip(" ,-")
        return t if len(t.split()) >= 1 and len(t) >= 6 else None

    cands, dropped = [], Counter()
    for stem in sel["targets"]:
        row = lib_rows[stem]
        title = B.title_of(row)
        pn = [B.SUFFIX_RE.sub("", B.clean_party(p)[0]).lower() for p in B.parties(row)]
        parts = [B.clean_party(p)[0] for p in B.parties(row)]
        comp = company(stem)
        counter = None
        for p, n in zip(parts[1:], pn[1:]):
            if len(n) >= 4 and not any(n in x or x in n for x in [comp]) and n not in comp and not any(n in head[o] for o in lib_stems if o != stem):
                counter = p
                break
        dstr = year_of[stem]
        year = dstr.split(",")[-1].strip() if dstr else None
        fname = f"{stem}.txt" if stem not in sel["dups"] else rng.choice([f"{stem}.txt", f"{stem}(1).txt"])
        h = {
            "para_title": f"the {paraphrase(title, stem)}" if tcount[title_key[stem]] == 1 else None,
            "partial_title": (lambda p: f"the {p} contract" if p and sum(1 for s in lib_stems if p.lower() in B.title_of(lib_rows[s]).lower()) == 1 else None)(partial_of(title)),
            "title_year": f"the {paraphrase(title, stem)} from {year}" if (year and tcount[title_key[stem]] <= 3 and sum(1 for s in lib_stems if title_key[s] == title_key[stem] and (year_of[s] or "").endswith(year)) == 1) else None,
            "date_only": f"the contract dated {dstr}" if dstr and date_count[dstr] == 1 else None,
            "counterparty": f"the {paraphrase(title, stem)} with {counter}" if counter and tcount[title_key[stem]] <= 3 and not any(counter.lower() in head[o] for o in lib_stems if o != stem) else None,
            "filename": f'the contract file "{fname}"',
        }
        for k in ("para_title", "title_year", "counterparty"):
            if h[k] and any(len(n) >= 3 and n in h[k].lower() for n in pn[:1]) and k != "counterparty":
                h[k] = None

        def add(cat, qtype, cl):
            span, shared = EB4.find_span2(cl, stem, chunks)
            if not span:
                dropped[f"{cat}: no span"] += 1
                return
            cands.append({"stem": stem, "cat": cat, "type": qtype, "span": span, "shared": shared, "h": h, "row": row, "fname": fname})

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
        for cat in ("Exclusivity", "Anti-Assignment", "Non-Compete", "Audit Rights", "Insurance"):
            cl = B.clauses(row, cat)
            if cl:
                add(cat, "single_fact", cl)
    rng.shuffle(cands)
    per_contract, per_cat, fill = Counter(), Counter(), Counter()
    final = []
    for c in sorted(cands, key=lambda c: (per_cat[c["cat"]], c["stem"])):
        if per_contract[c["stem"]] >= MAX_PER_CONTRACT or per_cat[c["cat"]] >= MAX_PER_CATEGORY or len(final) >= sum(QUOTAS.values()):
            continue
        feas = [s for s in QUOTAS if fill[s] < QUOTAS[s] and c["h"].get(s) and not (s in ("date_only", "title_year") and c["cat"] in ("Agreement Date", "Effective Date"))]
        if not feas:
            dropped["no feasible style"] += 1
            continue
        style = min(feas, key=lambda s: fill[s] / QUOTAS[s])
        phr = "formal" if fill[style] % 2 == 0 else "colloquial"
        fill[style] += 1
        per_contract[c["stem"]] += 1
        per_cat[c["cat"]] += 1
        tmpl = (FORMAL if phr == "formal" else COLLOQ)[c["cat"]]
        final.append((c, style, phr, tmpl.format(h=c["h"][style])))
    out_q = []
    for c, style, phr, qtext in final:
        stem = c["stem"]
        gold_docs = [f"{stem}.txt"] + ([f"{stem}(1).txt"] if stem in sel["dups"] else [])
        if style == "filename" and stem in sel["dups"]:
            gold_docs = [c["fname"]]                       # strict: the named copy
        n = normalize_text(c["span"])
        assert any(n in t for t in chunks[stem]), stem
        sibs = [f"{s}.txt" for s in comp_docs[company(stem)] if s != stem]
        out_q.append({
            "id": f"eb2-{re.sub(r'[^a-z0-9]', '', c['cat'].lower())}-{re.sub(r'[^a-z0-9]', '', stem.lower())[:18]}-{hashlib.sha1((stem + style).encode()).hexdigest()[:6]}",
            "type": c["type"], "category": c["cat"], "style": style, "phrasing": phr, "question": qtext,
            "gold": [[c["span"], gold_docs[0]]], "gold_docs": gold_docs, "contract": stem, "same_company_docs": sibs,
            "duplicate_control": stem in sel["dups"], "named_file": c["fname"] if style == "filename" else None,
            "span_shared_with_docs": c["shared"], "format": "txt", "tier": "confirmation",
        })
    out_q.sort(key=lambda q: q["id"])
    assert len({q["id"] for q in out_q}) == len(out_q)
    json.dump({"questions": out_q, "dropped": dict(dropped), "library_size": len(sel["library"])}, open(QFILE, "w"), indent=1)
    print(json.dumps({"questions": len(out_q), "contracts": len({q["contract"] for q in out_q}), "style": Counter(q["style"] for q in out_q),
                      "phrasing": Counter(q["phrasing"] for q in out_q), "category": Counter(q["category"] for q in out_q),
                      "dup_control_questions": sum(q["duplicate_control"] for q in out_q), "dropped": dict(dropped)}, indent=1))


def power() -> None:
    """Exact-binomial power of the exact McNemar test (alpha 0.05, two-sided) for N paired questions."""
    from math import comb

    def pmf(n, k, p):
        return comb(n, k) * p**k * (1 - p) ** (n - k)

    def p_exact(g, l):
        n = g + l
        k = min(g, l)
        return min(1.0, 2 * sum(pmf(n, i, 0.5) for i in range(k + 1)))

    rows = []
    N = int(sys.argv[2]) if len(sys.argv) > 2 else 173
    for pg, pl in [(0.03, 0.01), (0.05, 0.01), (0.06, 0.02), (0.08, 0.01), (0.10, 0.02), (0.15, 0.02)]:
        rng = random.Random(1)
        hit = 0
        R = 2000
        for _ in range(R):
            g = sum(1 for _ in range(N) if rng.random() < pg)
            l = sum(1 for _ in range(N) if rng.random() < pl)
            if g + l and g > l and p_exact(g, l) < 0.05:
                hit += 1
        rows.append((pg, pl, hit / R))
    print(f"N={N}", rows)


if __name__ == "__main__":
    {"prepare": prepare, "gold": gold, "power": power}[sys.argv[1]]()
