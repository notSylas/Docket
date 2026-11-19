"""E-A4 benchmark construction: powered, independently built CUAD confirmation set (design checkpoint; arms are NOT run here).

  python ea4_build.py prepare   # eligibility tiers, target/family/distractor selection, PDF extraction, scratch library
  (build the baseline index once: ea4_collect.py ingest --index base)
  python ea4_build.py gold      # questions from CUAD expert annotations, validated against indexed chunks; writes manifest

Labels: CUAD v1 expert annotations (The Atticus Project, CC BY 4.0) mechanically converted to questions and short verbatim
spans. No Docket human reviewed them. The script sees contract text and chunks only, never retrieval results of either arm.
Backend venv python; PYTHONPATH=<repo>/backend/src; DOCKET_DATA_DIR inside ~/docket-ea4.
"""
from __future__ import annotations

import csv
import hashlib
import json
import random
import re
import shutil
import sqlite3
import subprocess
import sys
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ea3_build as EB3  # noqa: E402  (helpers/templates only; its path patch is overridden by the next import)
import ea4_common as C  # noqa: E402  (must come last)

B = EB3.B
SEED = 20261121
LIB_SIZE = 300
N_TARGETS = 124
N_FAMILY_COMPANIES = 26
N_PDF_TARGETS, N_PDF_DISTRACTORS = 25, 25
MAX_PER_CONTRACT, MAX_PER_CATEGORY = 2, 24
QUOTAS = {"named_plain": 40, "named_family": 56, "company_unnamed_dated": 48, "title_only": 48, "exact_filename": 48}
SUITES = EB3.SUITES


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


company = EB3.company


def earlier() -> dict:
    """Stems of every document in the E-A1/E-A2/E-A3 libraries and which of them were ever question targets."""
    e1 = {f.stem for f in (SUITES / "external" / "cuad" / "corpus").rglob("*.pdf")}
    e2 = {f.stem for f in (Path.home() / "docket-ea2" / "corpus" / "lib200").rglob("*") if f.is_file()}
    sel3 = json.load(open(Path.home() / "docket-ea3" / "selection.json"))
    e3lib = {Path(k).stem for k in sel3["library"]}
    e3targets = set(sel3["targets"])
    return {"e1": e1, "e2": e2, "e3lib": e3lib, "e3targets": e3targets}


def prepare() -> None:
    rows = {r["Filename"]: r for r in csv.DictReader(open(C.RAW / "master_clauses.csv", encoding="utf-8-sig"))}
    stems = {Path(f).stem: f for f in rows}
    txt = {p.stem: p for p in (C.RAW / "full_contract_txt").glob("*.txt")}
    zf = zipfile.ZipFile(C.ZIP)
    pdf_member = {Path(n).name.lower(): n for n in zf.namelist() if n.lower().endswith(".pdf")}
    ev = earlier()
    used = ev["e1"] | ev["e2"] | ev["e3lib"]
    targeted = ev["e1"] | ev["e3targets"]            # ever a question target (E-A1/E-A2 gold = E-A1 12; E-A3 targets)
    comp_used = {company(s) for s in used}
    comp_targeted = {company(s) for s in targeted}
    eligible = [s for s in stems if s in txt and (Path(stems[s]).name.lower() in pdf_member) and s not in targeted
                and company(s) not in comp_targeted and B.parties(rows[stems[s]])]
    tier1 = [s for s in eligible if s not in used and company(s) not in comp_used]   # file AND company never in any library
    tier2 = [s for s in eligible if s not in tier1]                                  # only ever a distractor (or company-sharing)
    rng = random.Random(SEED)

    by_comp = defaultdict(list)
    for s in stems:
        by_comp[company(s)].append(s)
    fam_pool = sorted(c for c, ss in by_comp.items() if len(ss) >= 2 and c not in comp_targeted and all(x in txt for x in ss))
    rng.shuffle(fam_pool)
    fam_targets, fam_companies = [], []
    for c in fam_pool:
        members = [s for s in by_comp[c] if s in eligible]
        if len(members) >= 2 and len(fam_companies) < N_FAMILY_COMPANIES:
            fam_companies.append(c)
            fam_targets += sorted(members)[:2]
    singles1 = [s for s in tier1 if s not in fam_targets]
    singles2 = [s for s in tier2 if s not in fam_targets]
    rng.shuffle(singles1)
    rng.shuffle(singles2)
    need = N_TARGETS - len(fam_targets)
    targets = fam_targets + singles1[:need] + singles2[: max(0, need - len(singles1))]
    targets = targets[:N_TARGETS]
    tset = set(targets)
    fam_sibs = [s for c in fam_companies for s in by_comp[c] if s not in tset]
    t_comps = {company(s) for s in targets}
    # distractors: fresh files first, then previous distractors; never a non-family target's company
    others = [s for s in stems if s not in tset and s not in fam_sibs and s in txt and Path(stems[s]).name.lower() in pdf_member
              and company(s) not in t_comps and s not in targeted]
    fresh_d = [s for s in others if s not in used]
    old_d = [s for s in others if s in used]
    rng.shuffle(fresh_d)
    rng.shuffle(old_d)
    distractors = (fam_sibs + fresh_d + old_d)[: LIB_SIZE - len(targets)]
    library = targets + distractors
    pdf_t = set(rng.sample([s for s in targets], N_PDF_TARGETS))
    pdf_d = set(rng.sample([s for s in distractors], N_PDF_DISTRACTORS))
    pdfs = pdf_t | pdf_d

    dest = C.CORPUS4 / "contracts"
    if C.CORPUS4.exists():
        shutil.rmtree(C.CORPUS4)
    dest.mkdir(parents=True)
    C.RAW_PDF.mkdir(parents=True, exist_ok=True)
    files = {}
    for s in library:
        if s in pdfs:
            member = pdf_member[Path(stems[s]).name.lower()]
            tgt = (C.RAW_PDF / Path(stems[s]).name).resolve()
            assert str(tgt).startswith(str(C.RAW_PDF.resolve()))
            tgt.write_bytes(zf.read(member))
            out = dest / Path(stems[s]).name          # original CUAD file name, .pdf
            shutil.copy2(tgt, out)
        else:
            out = dest / f"{s}.txt"
            shutil.copy2(txt[s], out)
        files[out.name] = sha(out)
    sel = {"seed": SEED, "targets": targets, "family_companies": fam_companies, "pdf": sorted(pdfs), "library": files,
           "tier1_targets": [s for s in targets if s in tier1], "tier2_targets": [s for s in targets if s not in tier1],
           "distractor_prior_use": {"never_in_any_library": sum(1 for s in distractors if s not in used),
                                    "previous_distractor_only": sum(1 for s in distractors if s in used)},
           "pools": {"all": len(stems), "eligible_targets": len(eligible), "tier1": len(tier1), "tier2": len(tier2)}}
    json.dump(sel, open(C.WORK4 / "selection.json", "w"), indent=1)
    print(json.dumps({k: (v if not isinstance(v, (list, dict)) or k in ("pools", "distractor_prior_use") else len(v)) for k, v in sel.items()}, indent=1))
    print("tree sha256", hashlib.sha256("".join(f"{k}{v}" for k, v in sorted(files.items())).encode()).hexdigest())


def chunks_from_index() -> dict[str, list[str]]:
    from docket.eval.scoring import normalize_text

    con = sqlite3.connect(str(C.WORK4 / "data" / "base" / "docket.sqlite3"))
    out: dict[str, list[str]] = defaultdict(list)
    for fp, t in con.execute("select ev.file_path, c.text from chunks c join evidence_versions ev on ev.id=c.evidence_version_id"):
        out[Path(fp).stem].append(normalize_text(t))
    return out


def date_from_clause(answer: str, clause_list: list[str]) -> str | None:
    """Month D, YYYY from a CUAD m/d/yy answer, confirmed by the annotated clause text itself."""
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{2,4})", answer.strip())
    if not m:
        return None
    mo, d, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    mname = "|".join(B.MONTHS)
    text = " ".join(clause_list)
    for rx, order in ((rf"\b({mname})[a-z]*\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})", "mdy"),
                      (rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:day\s+of\s+)?({mname})[a-z]*\.?,?\s+(\d{{4}})", "dmy")):
        for mm in re.finditer(rx, text, re.I):
            g = mm.groups()
            t = (B.MONTHS.index(g[0].lower()) + 1, int(g[1]), int(g[2])) if order == "mdy" else (B.MONTHS.index(g[1].lower()) + 1, int(g[0]), int(g[2]))
            if t[0] == mo and t[1] == d and (t[2] == y or t[2] % 100 == y % 100):
                return f"{B.MONTHS[mo-1].capitalize()} {d}, {t[2]}"
    return None


def find_span2(clause_list, stem_key, chunks, max_shared=5):
    """Prefer a window unique to the gold contract; else one shared with at most `max_shared` other contracts (flagged)."""
    own = chunks[stem_key]
    others = {k: v for k, v in chunks.items() if k != stem_key}
    best = None
    for clause in clause_list:
        for w in B.windows(clause):
            if not re.search(r"[A-Za-z]{4}", w):
                continue
            n = B.normalize_text(w)
            if not any(n in c for c in own):
                continue
            shared = sum(1 for cs in others.values() if any(n in c for c in cs))
            if shared == 0:
                return w, 0
            if shared <= max_shared and (best is None or shared < best[1]):
                best = (w, shared)
    return best if best else (None, None)


def shingles(t: str, k: int = 6) -> set:
    w = t.split()
    return {" ".join(w[i:i + k]) for i in range(max(0, len(w) - k + 1))}


def gold() -> None:
    from docket.eval.scoring import normalize_text

    sel = json.load(open(C.WORK4 / "selection.json"))
    rows = {r["Filename"]: r for r in csv.DictReader(open(C.RAW / "master_clauses.csv", encoding="utf-8-sig"))}
    by_stem = {Path(k).stem: k for k in rows}
    file_of = {Path(k).stem: k for k in sel["library"]}      # stem -> library file name (txt or original pdf name)
    lib_stems = [Path(k).stem for k in sel["library"]]
    cs = chunks_from_index()
    miss = [s for s in lib_stems if s not in cs]
    assert not miss, f"not indexed: {miss[:5]}"
    chunks = {s: cs[s] for s in lib_stems}
    lib_rows = {s: rows[by_stem[s]] for s in lib_stems}
    rng = random.Random(SEED + 1)
    title_count = Counter(B.title_of(r).lower() for r in lib_rows.values())
    handle_count = Counter(B.handle(r).lower() for r in lib_rows.values() if B.parties(r))
    tdate = defaultdict(int)
    comp_docs = defaultdict(list)
    for s in lib_stems:
        comp_docs[company(s)].append(s)
    tier1 = set(sel["tier1_targets"])
    pdfs = set(sel["pdf"])
    sh_cache: dict = {}

    def sh(s):
        if s not in sh_cache:
            sh_cache[s] = [shingles(c) for c in chunks[s]]
        return sh_cache[s]

    cands, dropped = [], Counter()
    for stem in sel["targets"]:
        row = rows[by_stem[stem]]
        pnames = [B.SUFFIX_RE.sub("", B.clean_party(p)[0]).lower() for p in B.parties(row)]
        h_named = B.handle(row) if handle_count[B.handle(row).lower()] == 1 else None
        h_title = B.title_of(row)
        if title_count[h_title.lower()] != 1 or any(len(n) >= 3 and n in h_title.lower() for n in pnames):
            h_title = None
        dstr = date_from_clause(row["Agreement Date-Answer"], B.clauses(row, "Agreement Date"))
        h_dated = f"{B.title_of(row)} dated {dstr}" if dstr else None
        if h_dated and any(len(n) >= 3 and n in h_dated.lower() for n in pnames):
            h_dated = None
        fname = file_of[stem]
        h_file = f'contract file "{fname}"'
        sibs = [s for s in comp_docs[company(stem)] if s != stem]
        core = (pnames[0] if pnames else "")[:40]

        def add(cat, qtype, cl):
            span, shared = find_span2(cl, stem, chunks)
            if not span:
                dropped[f"{cat}: no span within sharing limit"] += 1
                return
            cands.append({"stem": stem, "cat": cat, "type": qtype, "span": span, "shared": shared, "named": h_named, "title": h_title,
                          "dated": None if cat in ("Agreement Date", "Effective Date") else h_dated, "file": h_file, "sibs": sibs, "row": row, "core": core})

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

    rng.shuffle(cands)
    per_contract, per_cat, fill = Counter(), Counter(), Counter()
    final = []

    def styles_for(c):
        out = []
        if c["named"] and not c["sibs"]:
            out.append("named_plain")
        if c["named"] and c["sibs"]:
            out.append("named_family")
        if c["dated"]:
            out.append("company_unnamed_dated")
        if c["title"]:
            out.append("title_only")
        out.append("exact_filename")
        return out

    for c in sorted(cands, key=lambda c: (per_cat[c["cat"]], c["stem"])):
        if per_contract[c["stem"]] >= MAX_PER_CONTRACT or per_cat[c["cat"]] >= MAX_PER_CATEGORY or len(final) >= sum(QUOTAS.values()):
            continue
        feas = [s for s in styles_for(c) if fill[s] < QUOTAS[s]]
        if not feas:
            dropped["style quotas full"] += 1
            continue
        style = min(feas, key=lambda s: fill[s] / QUOTAS[s])
        phr = "formal" if fill[style] % 2 == 0 else "colloquial"
        fill[style] += 1
        per_contract[c["stem"]] += 1
        per_cat[c["cat"]] += 1
        handle = {"named_plain": c["named"], "named_family": c["named"], "company_unnamed_dated": c["dated"],
                  "title_only": c["title"], "exact_filename": c["file"]}[style]
        tmpl = (EB3.FORMAL if phr == "formal" else EB3.COLLOQUIAL)[c["cat"]]
        final.append({"c": c, "style": style, "phrasing": phr, "question": tmpl.format(h=handle)})

    # per-question flags (mechanical)
    out_q, flags_n = [], Counter()
    for item in final:
        c = item["c"]
        stem, cat = c["stem"], c["cat"]
        n = normalize_text(c["span"])
        gold_chunk_idx = [i for i, t in enumerate(chunks[stem]) if n in t]
        gold_sh = sh(stem)[gold_chunk_idx[0]] if gold_chunk_idx else set()
        sim = 0.0
        for s2 in lib_stems:
            if s2 == stem:
                continue
            for sh2 in sh(s2):
                if gold_sh and sh2:
                    j = len(gold_sh & sh2) / len(gold_sh | sh2)
                    if j > sim:
                        sim = j
        sib_same, sib_conf = False, False
        for s2 in c["sibs"]:
            r2 = lib_rows[s2]
            a1, a2 = B.squeeze(c["row"][f"{cat}-Answer"]), B.squeeze(r2[f"{cat}-Answer"])
            has2 = bool(B.clauses(r2, cat))
            sib_same |= has2
            sib_conf |= has2 and a1 != a2 and cat in ("Governing Law", "Renewal Term", "Expiration Date", "Effective Date", "Agreement Date")
        core = c["core"]
        ent_other = bool(len(core) >= 6 and any(core in t for s2, cs2 in chunks.items() if s2 != stem and s2 not in c["sibs"] for t in cs2[:3]))
        q = {
            "id": f"ea4-{re.sub(r'[^a-z0-9]', '', cat.lower())}-{re.sub(r'[^a-z0-9]', '', stem.lower())[:20]}-{hashlib.sha1(stem.encode()).hexdigest()[:6]}",
            "type": c["type"], "category": cat, "style": item["style"], "phrasing": item["phrasing"], "question": item["question"],
            "gold": [[c["span"], file_of[stem]]], "gold_docs": [file_of[stem]], "contract": stem,
            "same_company_docs": [file_of[s] for s in c["sibs"]],
            "tier": 1 if stem in tier1 else 2, "format": "pdf" if stem in pdfs else "txt",
            "span_shared_with_docs": c["shared"], "similar_clause_elsewhere": sim >= 0.5, "max_chunk_similarity": round(sim, 3),
            "sibling_same_category": sib_same, "sibling_conflicting_value": sib_conf, "entity_mentioned_in_other_docs": ent_other,
        }
        out_q.append(q)
        for k in ("similar_clause_elsewhere", "sibling_same_category", "sibling_conflicting_value", "entity_mentioned_in_other_docs"):
            flags_n[k] += bool(q[k])
    out_q.sort(key=lambda q: q["id"])
    ids = [q["id"] for q in out_q]
    assert len(ids) == len(set(ids)), "duplicate question ids"
    for q in out_q:   # validity: span verbatim in a chunk of its gold document; identity of the gold document
        stem = q["contract"]
        assert any(normalize_text(q["gold"][0][0]) in t for t in chunks[stem]), q["id"]
    head = subprocess.run(["git", "-C", str(SUITES), "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    tree = hashlib.sha256("".join(f"{k}{v}" for k, v in sorted(sel["library"].items())).encode()).hexdigest()
    ev = earlier()
    prior_t = ev["e1"] | ev["e3targets"]
    man = {
        "name": "E-A4 powered independent CUAD confirmation set (design checkpoint)", "built_from_git": head, "seed": SEED,
        "label_provenance": "CUAD v1 expert annotations (The Atticus Project, CC BY 4.0, master_clauses.csv) mechanically converted to "
                            "questions and short verbatim spans; NOT reviewed by a Docket human",
        "cuad_zip_sha256": sha(C.ZIP), "library_tree_sha256": tree, "library_files": sel["library"],
        "pools": sel["pools"], "targets": sel["targets"], "family_companies": sel["family_companies"],
        "independence": {
            "targets_in_earlier_question_targets": len(set(sel["targets"]) & prior_t),
            "target_companies_shared_with_earlier_targets": len({company(s) for s in sel["targets"]} & {company(s) for s in prior_t}),
            "targets_never_in_any_earlier_library_and_company_fresh": len(sel["tier1_targets"]),
            "targets_previously_only_distractors_or_company_shared": len(sel["tier2_targets"]),
            "distractors": sel["distractor_prior_use"],
        },
        "dropped_candidates": dict(dropped),
        "summary": {
            "questions": len(out_q), "contracts_with_questions": len({q["contract"] for q in out_q}),
            "by_style": Counter(q["style"] for q in out_q), "by_phrasing": Counter(q["phrasing"] for q in out_q),
            "by_category": Counter(q["category"] for q in out_q), "by_tier": Counter(q["tier"] for q in out_q),
            "by_format": Counter(q["format"] for q in out_q), "flags": dict(flags_n),
            "questions_per_contract": Counter(Counter(q["contract"] for q in out_q).values()),
            "shared_span_questions": sum(1 for q in out_q if q["span_shared_with_docs"]),
        },
        "questions": out_q,
    }
    json.dump(man, open(C.MANIFEST, "w"), indent=1)
    print(json.dumps(man["summary"], indent=1), "\nindependence:", json.dumps(man["independence"]), "\ndropped:", dict(dropped))


if __name__ == "__main__":
    {"prepare": prepare, "gold": gold}[sys.argv[1]]()
