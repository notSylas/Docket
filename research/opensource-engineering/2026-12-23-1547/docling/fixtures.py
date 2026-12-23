"""Authored fixtures with known ground truth (no model involved).

Four look-alike company reports (same headings, same table shapes, different names and figures) so that a question
can only be answered from the right report. Each is a DOCX built with python-docx; a PDF is made from it with
LibreOffice. `truth(company)` is what a perfect reading holds: heading levels and paths, table grids, header rows.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import docx
from docx.shared import Pt

COMPANIES = ["Northwind Ltd", "Harbor Foods", "Pinecrest plc", "Redwood Group"]
REGIONS = ["Northern", "Southern", "Eastern", "Western"]
SUPPLIERS = ["Acme Fasteners", "Birch Logistics", "Cobalt Tooling"]

HEADINGS = [  # (template, level)
    ("{c} Annual Operations Report", 1),
    ("1. Regional Performance", 2),
    ("1.1 Revenue by Region", 3),
    ("1.2 Staffing", 3),
    ("2. Supply Chain", 2),
    ("2.1 Supplier Terms", 3),
]
T1_CAPTION = "Table 1: Revenue by region and quarter"
T2_CAPTION = "Table 2: Supplier payment terms"
FILLER = "Operating notes for the period follow. " * 12


def data(index: int) -> dict:
    """Deterministic figures for company ``index``."""
    rev = [[400 + 17 * index + 31 * r + 9 * q + (r * q) % 5 for q in range(4)] for r in range(4)]
    staff = {"Eastern": 40 + 3 * index, "Western": 55 + 4 * index}
    terms = [[30 + 15 * s + index, f"{1.0 + 0.5 * ((s + index) % 4):.1f}"] for s in range(3)]
    return {"company": COMPANIES[index], "rev": rev, "staff": staff, "terms": terms}


def truth(index: int) -> dict:
    d = data(index)
    return {
        "headings": [(t.format(c=d["company"]), lvl) for t, lvl in HEADINGS],
        "t1_header_leaf": ["Region", "Q1", "Q2", "Q3", "Q4"],
        "t1_group": "Revenue (GBP thousands)",
        "t1_body": [[REGIONS[r], *[str(v) for v in d["rev"][r]]] for r in range(4)],
        "t2_header": ["Supplier", "Terms (days)", "Late fee (%)"],
        "t2_body": [[SUPPLIERS[s], str(d["terms"][s][0]), d["terms"][s][1]] for s in range(3)],
        "q3_total": sum(d["rev"][r][2] for r in range(4)),
    }


def paths(index: int) -> list[list[str]]:
    """Expected heading path (outermost first) of each heading, by the document's own numbering."""
    h = [t for t, _ in truth(index)["headings"]]
    return [[h[0]], [h[0], h[1]], [h[0], h[1], h[2]], [h[0], h[1], h[3]], [h[0], h[4]], [h[0], h[4], h[5]]]


def qa(index: int) -> list[dict]:
    """Questions whose answer sits in company ``index``'s report only. ``needles`` must all be in ONE retrieved chunk."""
    d, t = data(index), truth(index)
    c = d["company"]
    q3 = [str(d["rev"][r][2]) for r in range(4)]
    return [
        {"q": f"What was Northern region revenue in Q3 for {c}?", "answer": q3[0], "needles": ["Northern", q3[0]], "doc": index},
        {"q": f"What is the total Q3 revenue across all regions for {c}?", "answer": str(t["q3_total"]),
         "needles": ["Northern", "Western", *q3], "doc": index},
        {"q": f"How many people did the Eastern region of {c} employ at year end?", "answer": str(d["staff"]["Eastern"]),
         "needles": [f"Eastern region employed {d['staff']['Eastern']}"], "doc": index},
        {"q": f"What late fee percentage does Birch Logistics charge {c}?", "answer": d["terms"][1][1],
         "needles": ["Birch Logistics", d["terms"][1][1]], "doc": index},
    ]


def build_docx(path: Path, index: int) -> None:
    d = data(index)
    doc = docx.Document()
    style = doc.styles["Normal"]
    style.font.name, style.font.size = "DejaVu Sans", Pt(10)
    for template, level in HEADINGS:
        text = template.format(c=d["company"])
        doc.add_heading(text, level=level)
        if text == "1. Regional Performance":
            doc.add_paragraph("This section reviews regional results for the year.")
        if text == "1.1 Revenue by Region":
            doc.add_paragraph("Revenue grew in every region. See the table below for the quarterly breakdown.")
            doc.add_paragraph(T1_CAPTION)
            t = doc.add_table(rows=2 + 4, cols=5)
            t.style = "Table Grid"
            for r, row in enumerate([["", "Q1", "Q2", "Q3", "Q4"], *[[REGIONS[i], *map(str, d["rev"][i])] for i in range(4)]], start=1):
                for c, v in enumerate(row):
                    t.cell(r, c).text = v
            t.cell(0, 1).text = "Revenue (GBP thousands)"
            t.cell(0, 1).merge(t.cell(0, 4))
            t.cell(0, 0).text = "Region"
            t.cell(0, 0).merge(t.cell(1, 0))
        if text == "1.2 Staffing":
            doc.add_paragraph(f"The Eastern region employed {d['staff']['Eastern']} people at year end, "
                              f"the Western region {d['staff']['Western']}.")
            for _ in range(7):  # push the rest of the report onto a second page
                doc.add_paragraph(FILLER)
        if text == "2. Supply Chain":
            doc.add_paragraph("Supplier agreements were reviewed in the autumn.")
        if text == "2.1 Supplier Terms":
            doc.add_paragraph("Payment terms and late fees for the three main suppliers are listed below.")
            doc.add_paragraph(T2_CAPTION)
            t = doc.add_table(rows=4, cols=3)
            t.style = "Table Grid"
            body = [[SUPPLIERS[s], str(d["terms"][s][0]), d["terms"][s][1]] for s in range(3)]
            for r, row in enumerate([["Supplier", "Terms (days)", "Late fee (%)"], *body]):
                for c, v in enumerate(row):
                    t.cell(r, c).text = v
    doc.save(str(path))


def build_all(root: Path, formats=("docx", "pdf")) -> dict[str, list[Path]]:
    """``{"docx": [...], "pdf": [...]}`` one file per company, named ``report_<n>``."""
    out: dict[str, list[Path]] = {f: [] for f in formats}
    work = root / "work"
    work.mkdir(parents=True, exist_ok=True)
    for i in range(len(COMPANIES)):
        src = work / f"report_{i}.docx"
        build_docx(src, i)
        if "docx" in formats:
            (root / "docx").mkdir(exist_ok=True)
            target = root / "docx" / src.name
            shutil.copy(src, target)
            out["docx"].append(target)
        if "pdf" in formats:
            (root / "pdf").mkdir(exist_ok=True)
            subprocess.run(["soffice", f"-env:UserInstallation={(work / 'profile').as_uri()}", "--headless",
                            "--convert-to", "pdf", "--outdir", str(root / "pdf"), str(src)],
                           check=True, capture_output=True, timeout=180)
            out["pdf"].append(root / "pdf" / f"report_{i}.pdf")
    return out


if __name__ == "__main__":
    import sys
    print(build_all(Path(sys.argv[1])))
