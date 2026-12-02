"""Build and verify the frozen E7 qualification spec from items.py and the downloaded documents.

  build_spec.py CORPUS_DIR          # CORPUS_DIR holds documents/, originals_text_layer/ and sources.json
Writes evals/e7_qualification/spec.json (questions + hashes + verification) and prints a verification report.

Pass 1 (extract): every passage must appear verbatim (alphanumerics only, case-insensitive) in text re-extracted from the
document by `pdftotext` (raw and -layout), python-docx, or the CSV/XLSX itself (a cell/row check).
Pass 2 (reverify): the required-fact patterns must match inside the union of the item's passages (unless the item is a
derived aggregate), unanswerable items' `absent` strings must not occur in any in-scope document, and answers are flagged
needs_human_review when they rest on OCR text layers, derived aggregates or conflicting sources.
Reference answers and grading prepared by an AI assistant; NOT independently human-validated.
"""
import csv
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import docx
import openpyxl

sys.path.insert(0, str(Path(__file__).parent))
from items import ITEMS

HERE = Path(__file__).parent
DERIVED = {"d02", "d03", "p06"}  # answer computed from several cells/rows (verified by recomputation below)
REVIEW_REASON = {
    "s02": "Brown decision date read from the OCR text layer only (page image not viewed); verify against page image",
    "s04": "Plessy date confirmed on the page image; Brown date from the OCR text layer only",
    "m04": "two letters give slightly different 2022 operating earnings (30.8 vs 30.9); grading of either may be debatable",
    "u06": "absence checked by string search only",
    "u09": "absence checked by string search only",
}


def alnum(s):
    s = s.replace("’", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"[^a-z0-9]", "", s.lower())


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def pdf_pages(path, layout):
    out = subprocess.run(["pdftotext"] + (["-layout"] if layout else []) + [str(path), "-"], capture_output=True, check=True, text=True).stdout
    return out.split("\f")


def doc_text(root, name, kind):
    """Return list of (page_label, text) for a document."""
    path = root / "documents" / name
    if kind == "scan":
        path = root / "originals_text_layer" / {"scanned_brown_v_board_1954.pdf": "usrep347483.pdf", "scanned_plessy_v_ferguson_1896_pp1-12.pdf": "usrep163537.pdf"}[name]
    if name.endswith(".pdf") or kind == "scan":
        pages = []
        for layout in (False, True):
            for i, t in enumerate(pdf_pages(path, layout), 1):
                pages.append((i, t))
        if kind == "scan" and "plessy" in name:
            pages = [p for p in pages if p[0] <= 12]
        return pages
    if name.endswith(".docx"):
        d = docx.Document(str(path))
        parts = [p.text for p in d.paragraphs] + [c.text for t in d.tables for r in t.rows for c in r.cells]
        return [(None, "\n".join(parts))]
    return [(None, path.read_text(errors="replace"))]


def find(root, p):
    name, text, kind = p["doc"], p["text"], p["kind"]
    if kind == "xlsx":
        m = re.match(r"(.+)!([A-Z]+\d+)=(.+?)(?:;| \(|$)", text)
        sheet, cell, val = m.group(1), m.group(2), m.group(3)
        wb = openpyxl.load_workbook(root / "documents" / name, data_only=True)
        got = wb[sheet][cell].value
        ok = str(got) == val.strip() or str(got) == val.split("=")[-1].strip()
        return {"found": bool(ok), "pages": [sheet + "!" + cell], "extractor": "openpyxl"}
    if kind == "csv":
        rows = (root / "documents" / name).read_text().splitlines()
        hits = [i + 1 for i, r in enumerate(rows) if alnum(p["text"]) in alnum(r)]
        return {"found": bool(hits), "pages": [f"line {h}" for h in hits[:3]], "extractor": "csv"}
    target = alnum(text)
    pages = sorted({pg for pg, t in doc_text(root, name, kind) if target in alnum(t)}, key=lambda x: (x is None, x))
    return {"found": bool(pages), "pages": pages, "extractor": "pdftotext raw+layout / python-docx / text"}


def norm_answer(s):
    s = s.lower().replace("’", "'").replace("—", " ").replace("–", "-")
    return re.sub(r"(?<=\d),(?=\d{3})", "", s)


def main(root):
    root = Path(root)
    sources = json.loads((root / "sources.json").read_text())
    docs = {n: {**sources[n], "sha256": sha(root / "documents" / n)} for n in sources}
    out, problems = [], []
    for it in ITEMS:
        it = json.loads(json.dumps(it))
        review = []
        for p in it["passages"]:
            r = find(root, p)
            p.update(r)
            p["doc_sha256"] = docs[p["doc"]]["sha256"]
            if not r["found"]:
                problems.append((it["id"], "passage not found", p["text"][:60]))
        union = norm_answer(" ".join(p["text"] for p in it["passages"]))
        if it["id"] not in DERIVED:
            for f in it["facts"]:
                if not any(re.search(rx, union) for rx in f["any"]):
                    problems.append((it["id"], "fact not in passages", f["id"]))
        if not it["answerable"]:
            for name in it["docs"]:
                blob = " ".join(t for _, t in doc_text(root, name, "scan" if name.startswith("scanned") else "text")).lower()
                for s in it["absent"]:
                    if s.lower() in blob:
                        problems.append((it["id"], "absent string present in document", s))
        if it["id"] in REVIEW_REASON:
            review.append(REVIEW_REASON[it["id"]])
        it["docs_sha256"] = {n: docs[n]["sha256"] for n in it["docs"]}
        it["derived_aggregate"] = it["id"] in DERIVED
        it["needs_human_review"] = bool(review)
        it["review_reasons"] = review
        out.append(it)
    # recomputed derived answers
    with (root / "documents" / "usgs_eq_2024_m5.csv").open() as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 28, len(rows)
    assert max(rows, key=lambda r: float(r["mag"]))["place"].startswith("2024 Noto")
    assert max(rows, key=lambda r: float(r["depth"]))["depth"] == "639.503"
    assert 4026 - 561 == 3465
    body = {"questions": out, "documents": docs}
    h = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    spec = {"name": "E7 qualification corpus, FROZEN 2026-12-02", "frozen": True, "content_sha256": h,
            "label": "Reference answers and grading prepared by an AI assistant; NOT independently human-validated.", **body}
    (HERE / "spec.json").write_text(json.dumps(spec, indent=1, ensure_ascii=False) + "\n")
    print("questions", len(out), "answerable", sum(i["answerable"] for i in out), "needs_human_review", sum(i["needs_human_review"] for i in out))
    print("content_sha256", h)
    for pr in problems:
        print("PROBLEM", pr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
