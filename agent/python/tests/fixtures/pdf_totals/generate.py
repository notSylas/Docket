"""Deterministic generator of PDF table fixtures (DOCX -> LibreOffice PDF). No model. Invented companies and figures."""
from __future__ import annotations
import subprocess, sys
from pathlib import Path
import docx
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt


def _doc():
    d = docx.Document()
    d.styles["Normal"].font.name, d.styles["Normal"].font.size = "DejaVu Sans", Pt(10)
    return d


def _fill(d, rows, header_rows=1, repeat_header=False, spacing=0):
    t = d.add_table(rows=len(rows), cols=len(rows[0]))
    t.style = "Table Grid"
    for r, row in enumerate(rows):
        for c, v in enumerate(row):
            t.cell(r, c).text = str(v)
            if spacing:
                pf = t.cell(r, c).paragraphs[0].paragraph_format
                pf.space_before = Pt(spacing); pf.space_after = Pt(spacing)
    for row in t.rows:  # a row never breaks across pages
        trPr = row._tr.get_or_add_trPr(); cs = OxmlElement("w:cantSplit"); cs.set(qn("w:val"), "true"); trPr.append(cs)
    if repeat_header:
        for r in range(header_rows):
            trPr = t.rows[r]._tr.get_or_add_trPr()
            h = OxmlElement("w:tblHeader"); h.set(qn("w:val"), "true"); trPr.append(h)
    return t


def totals(path):
    d = _doc(); d.add_heading("Alder Works Cost Report", 1)
    d.add_paragraph("Table 1: Operating cost by line")
    _fill(d, [["Line", "Q1", "Q2", "Q3"], ["Labour", 120, 130, 140], ["Materials", 80, 85, 90], ["Transport", 30, 35, 40], ["Total", 230, 250, 270]])
    d.save(path)


def subtotals(path):
    d = _doc(); d.add_heading("Birchfield Budget", 1)
    d.add_paragraph("Table 1: Budget by department (USD)")
    _fill(d, [["Item", "Amount"], ["Staff - Salaries", 500], ["Staff - Benefits", 100], ["Staff subtotal", 600],
              ["Plant - Rent", 300], ["Plant - Power", 50], ["Plant subtotal", 350], ["Grand total", 950]])
    d.save(path)


def repeated_totals(path):
    d = _doc(); d.add_heading("Cedar Estates Rent Roll", 1)
    d.add_paragraph("Table 1: Rent by block and month")
    _fill(d, [["Block", "Jan", "Feb"], ["A1", 10, 11], ["A2", 12, 13], ["Total", 22, 24], ["B1", 20, 21], ["B2", 5, 6], ["Total", 25, 27]])
    d.save(path)


def grouped(path):
    d = _doc(); d.add_heading("Dunmore Revenue Report", 1)
    d.add_paragraph("Table 1: Revenue by region and quarter")
    rows = [["Region", "Revenue (GBP thousands)", "", "", ""], ["", "Q1", "Q2", "Q3", "Q4"],
            ["Northern", 400, 410, 420, 430], ["Southern", 300, 310, 320, 330], ["Eastern", 200, 210, 220, 230]]
    t = _fill(d, rows)
    t.cell(0, 1).merge(t.cell(0, 4)); t.cell(0, 0).merge(t.cell(1, 0))
    t.cell(0, 1).text = "Revenue (GBP thousands)"; t.cell(0, 0).text = "Region"
    d.save(path)


def grouped_unflagged(path):
    """The layout a layout parser leaves without flagged column headers: a spanning group heading over the quarters and a
    row heading merged down two rows (the Docling comparison fixture of 2026-12-23)."""
    d = _doc(); d.add_heading("Eskdale Revenue Report", 1)
    d.add_paragraph("Table 1: Revenue by region and quarter")
    t = d.add_table(rows=2 + 4, cols=5); t.style = "Table Grid"
    body = [["", "Q1", "Q2", "Q3", "Q4"], ["Northern", 400, 409, 418, 427], ["Southern", 431, 440, 450, 461],
            ["Eastern", 462, 473, 484, 490], ["Western", 493, 505, 512, 524]]
    for r, row in enumerate(body, start=1):
        for c, v in enumerate(row):
            t.cell(r, c).text = str(v)
    t.cell(0, 1).text = "Revenue (GBP thousands)"
    t.cell(0, 1).merge(t.cell(0, 4))
    t.cell(0, 0).text = "Region"
    t.cell(0, 0).merge(t.cell(1, 0))
    d.save(path)


def grouped_continued(path):
    """A grouped two-row header (a heading spanning four quarter columns) that is printed again at the top of the next page."""
    d = _doc(); d.add_heading("Fairlight Revenue Ledger", 1)
    d.add_paragraph("Table 1: Revenue by account and quarter")
    rows = [["Account", "Revenue (GBP thousands)", "", "", ""], ["", "Q1", "Q2", "Q3", "Q4"]] + \
           [[f"Account {i:02d}", 100 + i, 110 + i, 120 + i, 130 + i] for i in range(1, 51)]
    t = _fill(d, rows, header_rows=2, repeat_header=True, spacing=3)
    t.cell(0, 1).merge(t.cell(0, 4)); t.cell(0, 1).text = "Revenue (GBP thousands)"
    t.cell(0, 0).merge(t.cell(1, 0)); t.cell(0, 0).text = "Account"
    d.save(path)


def grouped_span_lost(path):
    """A group heading over only part of the width, whose span a parser may not record: which columns it covers is not stated."""
    d = _doc(); d.add_heading("Garrick Ledger", 1)
    d.add_paragraph("Table 1: Sales and returns by entry")
    rows = [["Entry", "Sales (EUR)", ""], ["", "Net", "Returned"]] + [[f"Entry {i:02d}", 100 + i, i % 7] for i in range(1, 6)]
    t = _fill(d, rows, header_rows=2)
    t.cell(0, 1).merge(t.cell(0, 2)); t.cell(0, 1).text = "Sales (EUR)"
    t.cell(0, 0).merge(t.cell(1, 0)); t.cell(0, 0).text = "Entry"
    d.save(path)


def continued(path):
    d = _doc(); d.add_heading("Elmwood Ledger", 1)
    d.add_paragraph("Table 1: Monthly sales ledger")
    rows = [["Entry", "Sales", "Returns"]] + [[f"Entry {i:02d}", 100 + i, i % 7] for i in range(1, 51)]
    _fill(d, rows, repeat_header=True, spacing=4)
    d.save(path)


def continued_noheader_repeat(path):
    d = _doc(); d.add_heading("Fenwick Ledger", 1)
    d.add_paragraph("Table 1: Monthly sales ledger")
    rows = [["Entry", "Sales", "Returns"]] + [[f"Entry {i:02d}", 100 + i, i % 7] for i in range(1, 51)]
    _fill(d, rows, repeat_header=False, spacing=4)
    d.save(path)


def units_caption(path):
    d = _doc(); d.add_heading("Garnet Capital Plan", 1)
    d.add_paragraph("All amounts in this section are in millions of yen (JPY).")
    d.add_paragraph("Table 1: Project cost by year")
    _fill(d, [["Category", "Year 1", "Year 2", "Year 3"], ["Personnel", 50, 60, 70], ["Equipment", 20, 10, 5]])
    d.save(path)


def ambiguous(path):  # numeric first row, no header: must be refused
    d = _doc(); d.add_heading("Hollin Counts", 1)
    d.add_paragraph("Counts follow.")
    _fill(d, [["Alpha", 1, 2], ["Beta", 3, 4], ["Gamma", 5, 6]])
    d.save(path)

ALL = [totals, subtotals, repeated_totals, grouped, grouped_unflagged, grouped_continued, grouped_span_lost, continued, continued_noheader_repeat, units_caption, ambiguous]

if __name__ == "__main__":
    out = Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
    for fn in ALL:
        fn(out / f"{fn.__name__}.docx")
    subprocess.run(["soffice", f"-env:UserInstallation={(out / 'profile').as_uri()}", "--headless", "--convert-to", "pdf",
                    "--outdir", str(out)] + [str(out / f"{fn.__name__}.docx") for fn in ALL], check=True, capture_output=True, timeout=300)
    print(sorted(p.name for p in out.glob("*.pdf")))
