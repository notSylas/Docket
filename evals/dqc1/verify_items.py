"""Independent verification of dqc1 item files (schema, passages, facts, absent strings, authorization controls).

  backend/.venv/bin/python -I evals/dqc1/verify_items.py evals/dqc1/items_a.py [evals/dqc1/items_b.py ...]
  [--corpus DIR]   corpus root holding documents/, originals_text_layer/, sources.json
                   (default local-archive/dqc1-2026-12-05)

Every passage must appear verbatim (alphanumerics only, case-insensitive) in text re-extracted from documents/
(pdftotext raw + layout, python-docx, plain text, CSV rows, XLSX cells 'Sheet!CELL=value'); scanned documents (image
only, no text layer) are checked against their text-layer original in originals_text_layer/ (pages <= 10).
Prints PROBLEM lines and a summary table; exit 1 on problems. No model calls; nothing outside evals/dqc1 is written.
Reference answers and grading prepared by an AI assistant; NOT independently human-validated.
"""
import csv
import importlib.util
import json
import re
import subprocess
import sys
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_CORPUS = HERE.parent.parent / "local-archive" / "dqc1-2026-12-06"
CATEGORIES = ["spreadsheet_csv", "pdf_table", "unstructured", "cross_doc", "followup", "mixed", "unanswerable", "authorization", "ambiguity", "conflict"]
NOT_ANSWERABLE = {"unanswerable", "authorization"}  # ambiguity and conflict controls are answerable: required facts name every interpretation / version
COMPLEXITY = {"simple", "complex"}
MAX_SCAN_PAGES = 10
PASSAGE_KINDS = {"text", "csv", "xlsx"}
ID_RE = re.compile(r"^[a-z]+\d{2}$")

_corpus = {"root": DEFAULT_CORPUS}


def set_corpus(root):
    _corpus["root"] = Path(root)
    for fn in (sources, doc_text, table_text):
        fn.cache_clear()


def root():
    return _corpus["root"]


def alnum(s):
    s = (s or "").replace("’", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"[^a-z0-9]", "", s.lower())


def norm_answer(s):
    s = (s or "").lower().replace("’", "'").replace("—", " ").replace("–", "-")
    return re.sub(r"(?<=\d),(?=\d{3})", "", s)


@lru_cache(maxsize=None)
def sources():
    return json.loads((root() / "sources.json").read_text())


def is_scan(name):
    return name.startswith("scanned_")


def scan_original(name):
    """Map a scanned document to its text-layer original by the usrepNNNNNN stem in its source URL."""
    m = re.search(r"(usrep\d+)\.pdf", sources().get(name, {}).get("url", ""))
    if m:
        p = root() / "originals_text_layer" / f"{m.group(1)}.pdf"
        if p.exists():
            return p
    raise FileNotFoundError(f"no text-layer original for {name}")


def _pdf_pages(path, layout):
    out = subprocess.run(["pdftotext"] + (["-layout"] if layout else []) + [str(path), "-"], capture_output=True, check=True,
                         text=True).stdout
    return out.split("\f")


@lru_cache(maxsize=None)
def doc_text(name):
    """tuple of (page_label, text) extractions of one document (raw and layout variants for PDFs)."""
    if is_scan(name):
        path, limit = scan_original(name), MAX_SCAN_PAGES
    else:
        path, limit = root() / "documents" / name, None
    if name.endswith(".pdf"):
        pages = []
        for layout in (False, True):
            for i, t in enumerate(_pdf_pages(path, layout), 1):
                if limit is None or i <= limit:
                    pages.append((i, t))
        return tuple(pages)
    if name.endswith(".docx"):
        import docx
        d = docx.Document(str(path))
        parts = [p.text for p in d.paragraphs] + [c.text for t in d.tables for r in t.rows for c in r.cells]
        return ((None, "\n".join(parts)),)
    if name.endswith(".xlsx"):
        return ((None, table_text(name)),)
    return ((None, path.read_text(errors="replace")),)


@lru_cache(maxsize=None)
def table_text(name):
    """All cell values of an xlsx (for absent checks and plain scanning)."""
    import openpyxl
    wb = openpyxl.load_workbook(root() / "documents" / name, data_only=True, read_only=True)
    parts = []
    for ws in wb.worksheets:
        for row in ws.iter_rows(values_only=True):
            parts.append(" | ".join("" if v is None else str(v) for v in row))
    return "\n".join(parts)


def _same(got, want):
    got, want = ("" if got is None else str(got)).strip(), want.strip()
    if got == want:
        return True
    try:
        return abs(float(got) - float(want.replace(",", ""))) < 1e-9 * max(1.0, abs(float(got)))
    except ValueError:
        return alnum(got) == alnum(want) and bool(alnum(got))


def find(p):
    """Locate one passage; returns {'found': bool, 'pages': [...], 'extractor': str}."""
    name, text, kind = p["doc"], p["text"], p["kind"]
    if kind == "xlsx":
        m = re.match(r"(.+?)!([A-Z]+\d+)=(.+?)(?:;| \(|$)", text.strip())
        if not m:
            return {"found": False, "pages": [], "extractor": "xlsx (unparseable 'Sheet!CELL=value')"}
        sheet, cell, val = m.groups()
        import openpyxl
        wb = openpyxl.load_workbook(root() / "documents" / name, data_only=True, read_only=False)
        if sheet not in wb.sheetnames:
            return {"found": False, "pages": [], "extractor": f"openpyxl (no sheet {sheet!r})"}
        got = wb[sheet][cell].value
        ok = _same(got, val) or _same(got, val.split("=")[-1])
        return {"found": bool(ok), "pages": [f"{sheet}!{cell}"], "extractor": "openpyxl"}
    target = alnum(text)
    if not target:
        return {"found": False, "pages": [], "extractor": "empty passage"}
    if kind == "csv":
        rows = (root() / "documents" / name).read_text(errors="replace").splitlines()
        hits = [i + 1 for i, r in enumerate(rows) if target in alnum(r)]
        if not hits:  # a multi-row passage: match across the whole file
            blob = alnum("".join(rows))
            return {"found": target in blob, "pages": ["multi-row"] if target in blob else [], "extractor": "csv"}
        return {"found": True, "pages": [f"line {h}" for h in hits[:3]], "extractor": "csv"}
    pages = sorted({pg for pg, t in doc_text(name) if target in alnum(t)}, key=lambda x: (x is None, x or 0))
    return {"found": bool(pages), "pages": pages, "extractor": "pdftotext raw+layout / python-docx / text"}


def load_items(path):
    spec = importlib.util.spec_from_file_location("dqc1_items_" + Path(path).stem, path)
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(Path(path).resolve().parent))
    spec.loader.exec_module(mod)
    return list(mod.ITEMS)


def derived_value(it):
    fn = it.get("recompute")
    return fn() if callable(fn) else None


def in_scope_text_names(it):
    return list(it.get("docs") or [])


def absent_present(it):
    """(name, string) pairs of `absent` strings that DO occur in an in-scope document (docs; for scans the originals)."""
    bad = []
    for name in in_scope_text_names(it):
        if not (root() / "documents" / name).exists():
            continue
        blob = " ".join(t for _p, t in doc_text(name))
        flat, a = re.sub(r"\s+", " ", blob.lower()), alnum(blob)
        for s in it.get("absent") or []:
            sl = re.sub(r"\s+", " ", s.lower())
            if sl in flat or (len(alnum(s)) >= 5 and alnum(s) in a):
                bad.append((name, s))
        if name.endswith(".csv"):  # whole-file text including quoting
            raw = (root() / "documents" / name).read_text(errors="replace").lower()
            bad += [(name, s) for s in it.get("absent") or [] if s.lower() in raw and (name, s) not in bad]
    return bad


def check_item(it, seen_ids):
    """Return a list of (kind, detail) problems for one item (also fills it['_found'] with passage locations)."""
    probs = []
    iid = it.get("id")

    def bad(kind, detail=""):
        probs.append((kind, detail))

    required = ["id", "category", "complexity", "docs", "scope", "question", "reference", "facts", "passages", "answerable"]
    for k in required:
        if k not in it:
            bad("missing field", k)
    if probs:
        return probs
    if not isinstance(iid, str) or not ID_RE.match(iid):
        bad("bad id", repr(iid))
    if iid in seen_ids:
        bad("duplicate id", iid)
    if it["category"] not in CATEGORIES:
        bad("bad category", repr(it["category"]))
    if it["complexity"] not in COMPLEXITY:
        bad("bad complexity", repr(it["complexity"]))
    if (it["category"] in NOT_ANSWERABLE) == bool(it["answerable"]):
        bad("category/answerable mismatch", f"{it['category']} answerable={it['answerable']}")
    if not isinstance(it["docs"], list) or not it["docs"]:
        bad("docs empty or not a list")
    for d in it["docs"] if isinstance(it["docs"], list) else []:
        if not (root() / "documents" / d).exists():
            bad("document not in documents/", d)
    if it["scope"] is not None and it["scope"] not in it["docs"]:
        bad("scope not among docs", repr(it["scope"]))
    if it["category"] == "multi_doc" and len(set(it["docs"])) < 2:
        bad("multi_doc needs at least two docs")
    if not (isinstance(it["question"], str) and it["question"].strip()):
        bad("empty question")
    if not (isinstance(it["reference"], str) and it["reference"].strip()):
        bad("empty reference")
    if it["answerable"] and it["category"] != "multi_doc" and len(set(it["docs"])) > 1 and it["scope"] is None and False:
        pass
    # history
    hist = it.get("history")
    if hist is not None:
        if not isinstance(hist, list) or not hist:
            bad("history must be a non-empty list when present")
        else:
            for i, t in enumerate(hist):
                if not (isinstance(t, dict) and isinstance(t.get("question"), str) and t["question"].strip()
                        and isinstance(t.get("answer"), str) and t["answer"].strip()):
                    bad("history turn malformed", f"turn {i}")
    # facts
    rx_ok = True
    for f in it["facts"]:
        if not (isinstance(f, dict) and f.get("id") and f.get("text") and isinstance(f.get("any"), list) and f["any"]):
            bad("fact malformed", repr(f)[:60])
            rx_ok = False
            continue
        for rx in f["any"]:
            try:
                re.compile(rx)
            except re.error as exc:
                bad("fact regex invalid", f"{f['id']}: {exc}")
                rx_ok = False
    if len({f.get("id") for f in it["facts"] if isinstance(f, dict)}) != len(it["facts"]):
        bad("duplicate fact id")
    if it["answerable"] and not it["facts"]:
        bad("answerable item without facts")
    # passages
    if it["answerable"] and not it["passages"]:
        bad("answerable item without passages")
    forbidden = it.get("forbidden_docs") or []
    for p in it["passages"]:
        if not (isinstance(p, dict) and {"doc", "text", "kind"} <= set(p)) or p["kind"] not in PASSAGE_KINDS:
            bad("passage malformed", repr(p)[:60])
            continue
        if not (root() / "documents" / p["doc"]).exists():
            bad("passage document not in documents/", p["doc"])
            continue
        if it["answerable"] and p["doc"] not in it["docs"]:
            bad("passage document not in item docs", p["doc"])
        if is_scan(p["doc"]) and p["kind"] != "text":
            bad("scanned passage must have kind text", p["doc"])
        try:
            r = find(p)
        except Exception as exc:  # noqa: BLE001
            r = {"found": False, "pages": [], "extractor": f"error {type(exc).__name__}: {exc}"}
        p["_found"] = r
        if not r["found"]:
            bad("passage not found", f"{p['doc']}: {p['text'][:70]!r}")
        elif is_scan(p["doc"]) and r["pages"] and any(isinstance(x, int) and x > MAX_SCAN_PAGES for x in r["pages"]) \
                and not any(isinstance(x, int) and x <= MAX_SCAN_PAGES for x in r["pages"]):
            bad("scanned passage beyond page 10", p["doc"])
    # facts vs passages / recompute
    derived = bool(it.get("derived_aggregate")) or callable(it.get("recompute"))
    if it["answerable"] and rx_ok:
        if callable(it.get("recompute")):
            try:
                val = derived_value(it)
            except Exception as exc:  # noqa: BLE001
                bad("recompute raised", f"{type(exc).__name__}: {exc}")
                val = None
            if val is not None:
                nv = norm_answer(str(val))
                for f in it["facts"]:
                    if not any(re.search(rx, nv) for rx in f["any"]):
                        bad("fact not satisfied by recompute() string", f"{f['id']}: {str(val)[:60]!r}")
                nr = norm_answer(it["reference"])
                if nv not in nr and alnum(str(val)) not in alnum(nr):
                    bad("recompute() string not in reference", str(val)[:60])
        elif not derived:
            union = norm_answer(" ".join(p["text"] for p in it["passages"] if isinstance(p, dict)))
            for f in it["facts"]:
                if not any(re.search(rx, union) for rx in f["any"]):
                    bad("fact not in passages", f["id"])
    # unanswerable / authorization controls
    if not it["answerable"]:
        if not it.get("absent"):
            bad("unanswerable item without absent strings")
        for name, s in absent_present(it):
            bad("absent string present in document", f"{name}: {s!r}")
    if forbidden:
        if not isinstance(forbidden, list):
            bad("forbidden_docs must be a list")
        else:
            if it["scope"] is None or len(it["docs"]) != 1 or it["docs"] != [it["scope"]]:
                bad("authorization control needs docs == [scope] (a single scoped document)")
            for fd in forbidden:
                if not (root() / "documents" / fd).exists():
                    bad("forbidden doc not in documents/", fd)
            if set(forbidden) & set(it["docs"]):
                bad("forbidden_docs overlaps docs")
            if it["answerable"]:
                bad("authorization control must be unanswerable")
            if not it["passages"]:
                bad("authorization control needs passages in the forbidden document")
            for p in it["passages"]:
                if isinstance(p, dict) and p.get("doc") not in forbidden:
                    bad("authorization passage not in forbidden_docs", str(p.get("doc")))
    elif not it["answerable"]:
        for p in it["passages"]:
            if isinstance(p, dict) and p.get("doc") not in it["docs"]:
                pass  # tolerated: passages of an unanswerable item are informational
    return probs


def verify_files(files):
    items, problems = [], []
    seen = set()
    for f in files:
        try:
            part = load_items(f)
        except Exception as exc:  # noqa: BLE001
            problems.append((Path(f).name, "-", "cannot load", f"{type(exc).__name__}: {exc}"))
            continue
        for it in part:
            it["_file"] = Path(f).name
            for kind, detail in check_item(it, seen):
                problems.append((Path(f).name, it.get("id"), kind, detail))
            seen.add(it.get("id"))
            items.append(it)
    # prefix-unique: each file's ids share one alphabetic prefix not shared with another file
    prefixes = defaultdict(set)
    for it in items:
        m = re.match(r"^([a-z]+)\d+$", str(it.get("id")))
        if m:
            prefixes[m.group(1)].add(it["_file"])
    for pre, fs in prefixes.items():
        if len(fs) > 1:
            problems.append((",".join(sorted(fs)), "-", "id prefix shared by several files", pre))
    return items, problems


def summary(items):
    lines = []
    cats = defaultdict(Counter)
    for it in items:
        cats[it.get("category")]["n"] += 1
        cats[it.get("category")][it.get("complexity")] += 1
        if it.get("history"):
            cats[it.get("category")]["followup"] += 1
        if callable(it.get("recompute")) or it.get("derived_aggregate"):
            cats[it.get("category")]["derived"] += 1
        if it.get("forbidden_docs"):
            cats[it.get("category")]["auth"] += 1
        if is_scan_item(it):
            cats[it.get("category")]["scan"] += 1
    lines.append(f"{'category':14s} {'n':>3s} {'simple':>6s} {'complex':>7s} {'followup':>8s} {'derived':>7s} {'auth':>4s} {'scan':>4s}")
    for c in CATEGORIES + [k for k in cats if k not in CATEGORIES]:
        if c in cats:
            x = cats[c]
            lines.append(f"{str(c):14s} {x['n']:3d} {x['simple']:6d} {x['complex']:7d} {x['followup']:8d} {x['derived']:7d} {x['auth']:4d} {x['scan']:4d}")
    lines.append(f"{'TOTAL':14s} {len(items):3d}   answerable {sum(bool(i.get('answerable')) for i in items)}  "
                 f"unanswerable {sum(not i.get('answerable') for i in items)}  follow-ups {sum(bool(i.get('history')) for i in items)}")
    return "\n".join(lines)


def is_scan_item(it):
    return any(is_scan(d) for d in it.get("docs") or [])


def main(argv):
    corpus = None
    files = []
    it = iter(argv)
    for a in it:
        if a == "--corpus":
            corpus = next(it)
        else:
            files.append(a)
    if not files:
        print(__doc__)
        return 2
    if corpus:
        set_corpus(corpus)
    items, problems = verify_files(files)
    for fname, iid, kind, detail in problems:
        print(f"PROBLEM {fname} {iid}: {kind}: {detail}")
    print(summary(items))
    print("PROBLEMS:", len(problems))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
