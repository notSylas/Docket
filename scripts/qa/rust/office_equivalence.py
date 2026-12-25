"""Compare the Rust Excel/PowerPoint import (`docket_knowledge::office`) with the Python parsers on synthetic files.

    cargo build -j 8 -p docket-knowledge --example office_dump
    PYTHONPATH=agent/python/src python scripts/qa/rust/office_equivalence.py --scratch DIR [--random N] [--seed S]

Every file is made in DIR. No library, service or model is used. Units, chunks, locators (byte for byte), the recipe
id and the table record must be equal, or the Rust reading must refuse the file. Exit status 1 on any difference.
"""

from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import os
import random
import re
import subprocess
import sys
import zipfile
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def _args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scratch", required=True, type=Path)
    parser.add_argument("--random", type=int, default=150, help="random workbooks and decks of each kind")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--dump", default=str(ROOT / "target/debug/examples/office_dump"))
    return parser.parse_args()


ARGS = _args()
ARGS.scratch = ARGS.scratch.resolve()
ARGS.scratch.mkdir(parents=True, exist_ok=True)
os.environ.update(DOCKET_ISOLATED="1", DOCKET_DATA_DIR=str(ARGS.scratch / "data"), HF_HUB_OFFLINE="1")

import openpyxl  # noqa: E402
from openpyxl.styles import Alignment, Font  # noqa: E402
from pptx import Presentation  # noqa: E402
from pptx.chart.data import CategoryChartData  # noqa: E402
from pptx.enum.chart import XL_CHART_TYPE  # noqa: E402
from pptx.util import Inches  # noqa: E402

from docket.documents.parsing import recipes, tokens  # noqa: E402
from docket.documents.parsing.pptx_chunker import chunk_presentation  # noqa: E402
from docket.documents.parsing.pptx_wrapper import PptxParser  # noqa: E402
from docket.documents.parsing.structure_tabular import extract_workbook  # noqa: E402
from docket.documents.parsing.xlsx_chunker import chunk_workbook  # noqa: E402
from docket.documents.parsing.xlsx_wrapper import XlsxParser  # noqa: E402
from docket.core.config import settings  # noqa: E402


# -- making files -------------------------------------------------------------


def rewrite(path: Path, part: str, change) -> None:
    """Rewrite one XML part of a package."""
    with zipfile.ZipFile(path) as source:
        items = [(i.filename, source.read(i.filename)) for i in source.infolist()]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as out:
        for name, data in items:
            if name == part:
                data = change(data.decode()).encode()
            out.writestr(name, data)


def cache(path: Path, values: dict[str, object], part: str = "xl/worksheets/sheet1.xml") -> None:
    """Give formula cells the cached result Excel would have stored."""

    def change(xml: str) -> str:
        for ref, value in values.items():
            kind = ' t="str"' if isinstance(value, str) else ""
            if isinstance(value, str) and value.startswith("#"):
                kind = ' t="e"'
            xml, n = re.subn(rf'<c r="{ref}"([^>]*)><f>([^<]*)</f><v\s*/?>(?:</v>)?</c>',
                             rf'<c r="{ref}"\1{kind}><f>\2</f><v>{value}</v></c>', xml)
            assert n == 1, (ref, xml[:2000])
        return xml

    rewrite(path, part, change)


def save(book: openpyxl.Workbook, name: str, cached: dict[str, object] | None = None) -> Path:
    path = ARGS.scratch / name
    book.save(path)
    if cached:
        cache(path, cached)
    return path


def sheet_of(rows: list[list[object]], title: str = "Data") -> openpyxl.Workbook:
    book = openpyxl.Workbook()
    book.active.title = title
    for row in rows:
        book.active.append(row)
    return book


def fixed_workbooks() -> dict[str, Path]:
    made: dict[str, Path] = {}

    book = sheet_of([["Month", "Revenue", "Margin", "As of", "Active", "Note"],
                     ["Jul", 1250000, 0.2, dt.datetime(2025, 7, 31), True, "café \U0001f600 <&\">"],
                     ["Aug", 1310500.5, 0.12345, dt.date(2025, 8, 31), False, "two\nlines"],
                     ["Sept.", -5, 1, dt.time(13, 30, 5), None, "#N/A"],
                     [None, None, None, None, None, "1,234.50"],
                     ["dec", 1e-7, 0, dt.datetime(1900, 2, 1, 6, 0, 0, 500000), True, "(12.5%)"]],
                    "Monthly Revenue")
    ws = book.active
    for r in range(2, 7):
        ws.cell(r, 2).number_format = "#,##0,"
        ws.cell(r, 3).number_format = "0.0%"
    notes = book.create_sheet("Notes")
    for line in [["Units", "All amounts in INR thousands"], ["Owner", "Finance"], ["Scope: excludes hidden items"]]:
        notes.append(line)
    made["values"] = save(book, "Revenue-FY2025-26 Q2.xlsx")

    book = sheet_of([["Item", "Qty", "Price", "Total"], ["A", 2, 3.5, "=B2*C2"], ["B", 4, 1.25, "=B3*C3"],
                     ["Sum", "=SUM(B2:B3)", None, "=SUM(D2:D3)"], ["Ratio", None, None, "=D2/0"],
                     ["Label", None, None, '=A2&"x"']])
    made["formulas"] = save(book, "formulas.xlsx",
                            {"D2": 7, "D3": 5, "B4": 6, "D4": 12, "D5": "#DIV/0!", "D6": "Ax"})

    path = save(sheet_of([["n", "double"], [1, "=A2*2+$A$2"], [2, "=1"], [3, "=1"]]), "shared.xlsx",
                {"B2": 3, "B3": 2, "B4": 2})
    rewrite(path, "xl/worksheets/sheet1.xml", lambda x: x
            .replace("<f>A2*2+$A$2</f>", '<f t="shared" si="0" ref="B2:B4">A2*2+$A$2</f>')
            .replace("<f>1</f><v>2</v>", '<f t="shared" si="0"/><v>2</v>'))
    made["shared_formula"] = path

    book = sheet_of([["Annual housing report"], ["All figures in USD millions"], [None],
                     ["Region", "United States", None, "Europe", None], [None, "Total", "1 unit", "Total", "1 unit"],
                     ["Totals"], ["North", 10, 4, 7, 2], ["South", 12, 5, 9, 3],
                     ["Year 2025"], ["East", 1, 1, 1, 1], ["West", 2, 2, 2, 2], ["Source: invented"]],
                    "FY 2025-2026 Housing")
    ws = book.active
    for area in ("A1:E1", "B4:C4", "D4:E4", "A4:A5", "A6:E6", "A9:E9"):
        ws.merge_cells(area)
    made["band"] = save(book, "housing.xlsx")

    book = sheet_of([["Title over all columns", None, None], ["Name", "Score", "Grade"], ["Total"],
                     ["x", 1, "a"], ["Group"], ["y", 2, "b"]])
    ws = book.active
    ws.merge_cells("A1:C1")
    ws.merge_cells("A3:C3")
    ws.merge_cells("A5:C5")
    ws["A5"].alignment = Alignment(indent=1)
    ws["A2"].font = Font(bold=True)
    made["sections"] = save(book, "sections.xlsx")

    book = sheet_of([["Year", "Sales", None], [2020, 1, 2], [2021, 3, 4], [2022, 5, 6]])
    ws = book.active
    ws.merge_cells("B1:C1")
    ws.row_dimensions[3].hidden = True
    ws.column_dimensions["C"].hidden = True
    ws.auto_filter.ref = "A1:C4"
    made["hidden_row_filter"] = save(book, "filtered.xlsx")

    book = sheet_of([["a", None, "c"], [None, 2, None], [], [3, None, 5]])
    book.create_sheet("Empty")
    one = book.create_sheet("One")
    one["C7"] = "alone"
    made["sparse"] = save(book, "sparse.xlsx")

    book = sheet_of([["Neg", "Acc", "Sci", "Big"], [-1200, 0.5, 12345.678, 12345678901234567.0]])
    ws = book.active
    ws["A2"].number_format = '#,##0,;(#,##0,)'
    ws["B2"].number_format = '_("$"* #,##0.00_);_("$"* \\(#,##0.00\\);_("$"* "-"??_);_(@_)'
    ws["C2"].number_format = '0.00E+00'
    ws["D2"].number_format = '#,##0.0,,"M"'
    made["formats"] = save(book, "formats.xlsx")

    path = save(sheet_of([["h", "d"], ["plain", dt.datetime(2024, 3, 1)], ["x", 2]]), "handmade.xlsx")
    rewrite(path, "xl/workbook.xml", lambda x: re.sub(r"<workbookPr\s*/>", '<workbookPr date1904="1"/>', x))
    rewrite(path, "xl/worksheets/sheet1.xml", lambda x: re.sub(r' r="[A-Z]*[0-9]+"', "", x)
            .replace("<sheetData>", '<sheetData><!-- note -->'))
    rewrite(path, "xl/sharedStrings.xml", lambda x: x.replace(
        "<t>plain</t>", '<r><rPr><b/></rPr><t xml:space="preserve">rich </t></r><r><t>te&amp;x&#x74;\r\n_x005F_x000D_</t></r>'
        '<rPh sb="0" eb="1"><t>phonetic</t></rPh>'))
    made["handmade"] = path

    made["long_row"] = save(sheet_of([["id", "text"], [1, "word. " * 600], [2, "short"]]), "long.xlsx")
    return made


def refused_workbooks() -> dict[str, Path]:
    made: dict[str, Path] = {}
    made["uncached_formula"] = save(sheet_of([["a"], ["=1+1"]]), "uncached.xlsx")
    book = sheet_of([["a"], [1]])
    book.create_sheet("Secret").append([1])
    book["Secret"].sheet_state = "hidden"
    made["hidden_sheet"] = save(book, "hidden.xlsx")
    path = save(sheet_of([["a", "b"], [1, 2]]), "under.xlsx")
    rewrite(path, "xl/worksheets/sheet1.xml",
            lambda x: x.replace("</sheetData>", '</sheetData><mergeCells count="1"><mergeCell ref="A2:B2"/></mergeCells>'))
    made["value_under_merge"] = path
    book = sheet_of([["a"], [1000]])
    book.active["A2"].number_format = "#,##0,_)"
    made["scale_python_misses"] = save(book, "scale.xlsx")
    book = sheet_of([["a"], [1.5]])
    book.active["A2"].number_format = "[h]:mm"
    made["elapsed_time"] = save(book, "elapsed.xlsx")
    path = save(sheet_of([["a"], ["x"]]), "dtd.xlsx")
    rewrite(path, "xl/worksheets/sheet1.xml",
            lambda x: '<!DOCTYPE worksheet [<!ENTITY e SYSTEM "file:///etc/hostname">]>' + x)
    made["document_type"] = path
    path = save(sheet_of([["a"], ["x"]]), "deep.xlsx")
    rewrite(path, "xl/worksheets/sheet1.xml",
            lambda x: x.replace("</worksheet>", "<a>" * 5000 + "</a>" * 5000 + "</worksheet>"))
    made["deep_xml"] = path
    path = save(sheet_of([["a"], ["x"]]), "bomb.xlsx")
    rewrite(path, "xl/worksheets/sheet1.xml", lambda x: x + " " * (64 << 20))
    made["zip_bomb"] = path
    path = ARGS.scratch / "corrupt.xlsx"
    path.write_bytes(b"PK\x03\x04 not really")
    made["corrupt"] = path
    return made


def deck(name: str, build) -> Path:
    prs = Presentation()
    build(prs)
    path = ARGS.scratch / name
    prs.save(path)
    return path


def fixed_decks() -> dict[str, Path]:
    made: dict[str, Path] = {}

    def text(prs):
        slide = prs.slides.add_slide(prs.slide_layouts[1])
        slide.shapes.title.text = "Quarterly review"
        slide.placeholders[1].text = "First point\nSecond\vwrapped é \U0001f600"
        box = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(2), Inches(1))
        box.text_frame.text = "   "
        slide.shapes.add_textbox(Inches(1), Inches(3), Inches(2), Inches(1)).text_frame.text = "Free text"
        group = slide.shapes.add_group_shape()
        group.shapes.add_textbox(Inches(1), Inches(4), Inches(2), Inches(1)).text_frame.text = "Grouped"
        slide.notes_slide.notes_text_frame.text = "Say this slowly.\nThen stop."
        prs.slides.add_slide(prs.slide_layouts[6])

    made["text_notes_group"] = deck("text.pptx", text)

    def tables(prs):
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        table = slide.shapes.add_table(4, 3, Inches(1), Inches(1), Inches(6), Inches(2)).table
        for r, row in enumerate([["Region", "", "Total"], ["North", "1,200", "5"], ["", "", ""], ["South", "x\ny", ""]]):
            for c, value in enumerate(row):
                table.cell(r, c).text = value
        table.cell(0, 0).merge(table.cell(0, 1))
        one = slide.shapes.add_table(1, 2, Inches(1), Inches(4), Inches(4), Inches(1)).table
        one.cell(0, 0).text, one.cell(0, 1).text = "only", "row"

    made["tables"] = deck("tables.pptx", tables)

    def charts(prs):
        kinds = [XL_CHART_TYPE.COLUMN_CLUSTERED, XL_CHART_TYPE.BAR_STACKED, XL_CHART_TYPE.LINE,
                 XL_CHART_TYPE.LINE_MARKERS, XL_CHART_TYPE.PIE, XL_CHART_TYPE.DOUGHNUT, XL_CHART_TYPE.AREA_STACKED_100]
        for index, kind in enumerate(kinds):
            slide = prs.slides.add_slide(prs.slide_layouts[6])
            data = CategoryChartData()
            data.categories = ["Q1", "Q2", "Q3"]
            data.add_series("Revenue", (1.5, None, 3))
            if kind not in (XL_CHART_TYPE.PIE, XL_CHART_TYPE.DOUGHNUT):
                data.add_series("Cost", (0.1, 2e-7, 1e17))
            frame = slide.shapes.add_chart(kind, Inches(1), Inches(1), Inches(6), Inches(4), data)
            if index % 2 == 0:
                frame.chart.has_title = True
                frame.chart.chart_title.text_frame.text = f" Sales {index} "

    made["charts"] = deck("charts.pptx", charts)

    def long_text(prs):
        slide = prs.slides.add_slide(prs.slide_layouts[1])
        slide.shapes.title.text = "Long"
        slide.placeholders[1].text = "\n".join(f"Sentence number {i} is here. And another one follows it." for i in range(120))

    made["long_text"] = deck("longtext.pptx", long_text)
    return made


def refused_decks() -> dict[str, Path]:
    made: dict[str, Path] = {}

    def two(prs):
        for _ in range(2):
            prs.slides.add_slide(prs.slide_layouts[1]).shapes.title.text = "t"

    path = deck("hiddenslide.pptx", two)
    rewrite(path, "ppt/slides/slide2.xml", lambda x: x.replace("<p:sld ", '<p:sld show="0" ', 1))
    made["hidden_slide"] = path
    path = deck("alternate.pptx", two)
    rewrite(path, "ppt/slides/slide1.xml", lambda x: x.replace(
        "</p:spTree>", '<mc:AlternateContent xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"/></p:spTree>'))
    made["alternate_content"] = path

    def scatter(prs):
        from pptx.chart.data import XyChartData

        data = XyChartData()
        data.add_series("s").add_data_point(1, 2)
        prs.slides.add_slide(prs.slide_layouts[6]).shapes.add_chart(
            XL_CHART_TYPE.XY_SCATTER, Inches(1), Inches(1), Inches(6), Inches(4), data)

    made["scatter_chart"] = deck("scatter.pptx", scatter)
    return made


WORDS = ["Revenue", "Total", "Month", "Region", "FY2024-25", "Q1", "budget in USD", "North", "Jan", "note", " ",
         "12%", "1,000", "$5", "(3)", "007", "2025-01-31", "#REF!", "Ünits", "period", "2023"]
FORMATS = ["General", "0", "0.00", "#,##0", "#,##0,", "0%", "0.00%", "mm-dd-yy", "yyyy-mm-dd", "h:mm", '"$"#,##0.00',
           "#,##0;[Red]-#,##0"]


def random_workbook(rng: random.Random, number: int) -> Path:
    book = openpyxl.Workbook()
    book.active.title = rng.choice(["Data", "Notes", "Sheet Q2", "FY25-26 plan", "readme"])
    if rng.random() < 0.4:
        book.create_sheet(rng.choice(["About", "Other", "H1 2025"]))
    for ws in book.worksheets:
        width, height = rng.randint(1, 5), rng.randint(1, 10)
        text_rows = rng.randint(0, 3)
        for r in range(1, height + 1):
            shape = rng.random()
            for c in range(1, width + 1):
                if rng.random() < 0.2 or (shape < 0.2 and c > 1):
                    continue
                if r <= text_rows:
                    value: object = rng.choice(WORDS) + rng.choice(["", f" {c}"])
                else:
                    value = rng.choice([rng.randint(-5000, 5000), round(rng.uniform(-10, 10), rng.randint(0, 6)),
                                        rng.choice(WORDS), 2020 + rng.randint(0, 6), True,
                                        dt.datetime(2024, rng.randint(1, 12), rng.randint(1, 28))])
                cell = ws.cell(r, c, value)
                if not isinstance(value, (str, dt.datetime)):
                    cell.number_format = rng.choice(FORMATS)
        for _ in range(rng.randint(0, 2)):
            r, c = rng.randint(1, height), rng.randint(1, width)
            r2, c2 = min(height, r + rng.randint(0, 1)), rng.randint(c, width + 1)
            if (r, c) == (r2, c2) or any(
                    not (r2 < m.min_row or r > m.max_row or c2 < m.min_col or c > m.max_col) for m in ws.merged_cells.ranges):
                continue
            ws.merge_cells(start_row=r, start_column=c, end_row=r2, end_column=c2)
    return save(book, f"random-{number} FY2025-26.xlsx")


def random_report(rng: random.Random, number: int) -> Path:
    """A title, captions, a band of one to three heading rows, sections, data and footnotes."""
    width = rng.randint(2, 5)
    rows: list[list[object]] = [[rng.choice(["Annual report", "Table in USD millions", "FY2024-25 summary"])]]
    merges = [f"A1:{chr(64 + width)}1"] if rng.random() < 0.7 else []
    for _ in range(rng.randint(0, 2)):
        rows.append([rng.choice(["All figures estimated", "Units: thousands", None])])
    for level in range(rng.randint(1, 4)):
        row: list[object] = [None if level else "Item"]
        for column in range(2, width + 1):
            row.append(rng.choice([f"H{level}-{column}", "Total", None]) if rng.random() < 0.4 else f"H{level}-{column}")
        rows.append(row)
        if rng.random() < 0.4 and width >= 3:
            merges.append(f"B{len(rows)}:C{len(rows)}")
    if rng.random() < 0.3:
        rows.append(["Item"] + [2019 + c for c in range(width - 1)])
    for _ in range(rng.randint(2, 7)):
        if rng.random() < 0.2:
            rows.append([rng.choice(["Group A", "Year 2025", "12"])])
            if rng.random() < 0.8:
                merges.append(f"A{len(rows)}:{chr(64 + width)}{len(rows)}")
        rows.append([rng.choice(["x", "y", "z", None])] + [rng.choice([rng.randint(0, 99), 1.5, None, "n/a"])
                                                           for _ in range(width - 1)])
    for _ in range(rng.randint(0, 2)):
        rows.append([rng.choice(["Source: invented", "1. Revised."])])
    book = sheet_of(rows)
    ws = book.active
    for area in merges:
        # keep the covered cells empty, as Excel does
        cells = [c for row in ws[area] for c in row]
        for cell in cells[1:]:
            cell.value = None
        ws.merge_cells(area)
    return save(book, f"report-{number}.xlsx")


def random_deck(rng: random.Random, number: int) -> Path:
    def build(prs):
        for _ in range(rng.randint(1, 3)):
            slide = prs.slides.add_slide(prs.slide_layouts[rng.choice([1, 5, 6])])
            for _ in range(rng.randint(0, 3)):
                words = [rng.choice(WORDS + ["\n", "\v", ""]) for _ in range(rng.randint(0, 20))]
                slide.shapes.add_textbox(0, 0, Inches(2), Inches(1)).text_frame.text = " ".join(words)
            if rng.random() < 0.5:
                rows, cols = rng.randint(1, 4), rng.randint(1, 4)
                table = slide.shapes.add_table(rows, cols, 0, 0, Inches(4), Inches(2)).table
                for r in range(rows):
                    for c in range(cols):
                        table.cell(r, c).text = rng.choice(WORDS + ["", ""])
            if rng.random() < 0.3:
                slide.notes_slide.notes_text_frame.text = rng.choice(WORDS)

    return deck(f"random-{number}.pptx", build)


# -- comparing ----------------------------------------------------------------


def python_reading(path: Path) -> dict:
    if path.suffix == ".xlsx":
        parsed = XlsxParser().parse("src", path)
        units, chunks = chunk_workbook(parsed)
        recipe = recipes.xlsx_recipe(settings, parsed.parser_name, parsed.parser_version)
        structure = extract_workbook(parsed)
    else:
        parsed = PptxParser().parse("src", path)
        units, chunks = chunk_presentation(parsed)
        recipe = recipes.pptx_recipe(settings, parsed.parser_name, parsed.parser_version)
        structure = None
    keep_unit = ("unit_index", "heading", "text", "content_hash", "unit_kind", "locator_json")
    return {
        "recipe_id": recipe.id,
        "units": [{k: asdict(u)[k] for k in keep_unit} for u in units],
        "chunks": [{k: asdict(c)[k] for k in ("evidence_unit_index", "ordinal", "heading", "text", "content_hash",
                                             "provenance")} for c in chunks],
        "structure": structure,
    }


def rust_readings(paths: list[Path], mode: str) -> dict[str, dict]:
    command = [ARGS.dump, *([f"--{mode}"] if mode != "exact" else []), *map(str, paths)]
    out = subprocess.run(command, check=True, capture_output=True, text=True, timeout=600).stdout
    return {r["path"]: r for r in map(json.loads, out.splitlines())}


def typed(value):
    """1, 1.0 and True are told apart."""
    if isinstance(value, dict):
        return {k: typed(v) for k, v in value.items()}
    if isinstance(value, list):
        return [typed(v) for v in value]
    return (type(value).__name__, value)


def first_difference(a, b, where="") -> str:
    if isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(set(a) | set(b)):
            if key not in a or key not in b:
                return f"{where}.{key}: only in {'python' if key in a else 'rust'}"
            if a[key] != b[key]:
                return first_difference(a[key], b[key], f"{where}.{key}")
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return f"{where}: {len(a)} items in python, {len(b)} in rust: {a[:2]!r} / {b[:2]!r}"
        for index, (x, y) in enumerate(zip(a, b)):
            if x != y:
                return first_difference(x, y, f"{where}[{index}]")
    return f"{where}: python {a!r} / rust {b!r}"


def compare(files: dict[str, Path], mode: str, label: str) -> tuple[int, int, int]:
    """(equal, refused, different)"""
    tokens.get_token_counter.cache_clear()
    settings.embed_tokenizer = "heuristic" if mode == "heuristic" else "Qwen/Qwen3-Embedding-0.6B"
    print(f"\n== {label} (python tokenizer: {tokens.get_token_counter().name})")
    rust = rust_readings(list(files.values()), mode)
    equal = refused = different = 0
    reasons: dict[str, int] = {}
    for name, path in files.items():
        ours = rust[str(path)]
        try:
            theirs = python_reading(path)
        except Exception as exc:  # noqa: BLE001
            if "refused" in ours:
                refused += 1
                continue
            different += 1
            print(f"DIFFER  {name}: python fails ({type(exc).__name__}), rust reads it")
            continue
        if "refused" in ours:
            refused += 1
            reasons[ours["refused"]] = reasons.get(ours["refused"], 0) + 1
            if not name.startswith("random"):
                print(f"REFUSED {name}: {ours['refused']}")
            continue
        ours.pop("path")
        if typed(theirs) == typed(ours):
            equal += 1
            if not name.startswith("random"):
                print(f"EQUAL   {name}: {len(theirs['units'])} units")
        else:
            different += 1
            print(f"DIFFER  {name}: {first_difference(typed(theirs), typed(ours))[:900]}")
    for reason, count in sorted(reasons.items()):
        print(f"   refused {count}: {reason}")
    print(f"-- {equal} equal, {refused} refused, {different} different")
    return equal, refused, different


def split_files() -> dict[str, Path]:
    """Units well over the cap, in the scripts and shapes a tokenizer treats differently."""
    pieces = {
        "prose": "The supplier shall pay within thirty days. Late fees apply! Do they? ",
        "digits": "1234567.89 2025-01-31 0x1F3A ",
        "unicode": "Überweisung café naïve e\u0301 मूल्य क़ 价格为一百元。 \U0001f600\U0001f468\u200d\U0001f469 ",
        "unbroken": "abcdefgh12345678",
        "special": "<|endoftext|> <|im_start|> it's they'll   spaced\ttabbed ",
    }
    made: dict[str, Path] = {}
    for name, piece in pieces.items():
        long = (piece * 400)[:9000]
        made[f"split_row_{name}"] = save(sheet_of([["id", "text", "n"], [1, long, 2], [2, "short", 3]]), f"split-{name}.xlsx")
        made[f"split_wide_{name}"] = save(
            sheet_of([[f"Column heading {i}" for i in range(60)], [piece.strip() + f" {i}" for i in range(60)]]),
            f"wide-{name}.xlsx")

        def build(prs, long=long, piece=piece):
            slide = prs.slides.add_slide(prs.slide_layouts[1])
            slide.shapes.title.text = piece.strip()
            slide.placeholders[1].text = "\n".join(long[i:i + 700] for i in range(0, 4200, 700))
            slide.notes_slide.notes_text_frame.text = long
            table = slide.shapes.add_table(2, 3, 0, 0, Inches(4), Inches(2)).table
            for column in range(3):
                table.cell(0, column).text, table.cell(1, column).text = f"h{column}", long[:1500]
            data = CategoryChartData()
            data.categories = [f"category {piece.strip()[:30]} {i}" for i in range(60)]
            data.add_series("s", tuple(i * 1234.5 for i in range(60)))
            slide.shapes.add_chart(XL_CHART_TYPE.LINE, 0, 0, Inches(4), Inches(3), data)

        made[f"split_deck_{name}"] = deck(f"split-{name}.pptx", build)
    return made


def token_counts(rng: random.Random, number: int) -> int:
    """Differences between the Rust and Python token counts over random strings."""
    tokens.get_token_counter.cache_clear()
    settings.embed_tokenizer = "Qwen/Qwen3-Embedding-0.6B"
    counter = tokens.get_token_counter()
    assert counter.name.startswith("hf:"), counter.name
    atoms = [*WORDS, *" \t\n\v\r.,:;!?'\"()[]{}<>|/\\-_=+*&^%$#@~`0123456789aAzZ", "'s", "'LL", "<|endoftext|>",
             "<tool_call>", "é", "e\u0301", "\u0958", "\ufb2c", "ß", "İ", "ǅ", "²", "½", "Ⅻ", "١٢", "价", "の", "한",
             "क", "ा", "\u00a0", "\u2003", "\u200b", "\u200d", "\u3000", "\u2028", "\x85", "\x1c", "\U0001f600",
             "\U0001d15e", "\U000e0041", "\ue000", "\ufeff", "\ufffd", "\U00030000", "\u0345", "\u1fbe"]
    def any_char() -> str:
        while True:
            point = rng.randrange(rng.choice([0x250, 0x3000, 0x10000, 0x32000]))
            if not 0xD800 <= point < 0xE000:
                return chr(point)

    texts = ["".join(any_char() if rng.random() < 0.15 else rng.choice(atoms) for _ in range(rng.randint(0, 80)))
             for _ in range(number)]
    out = subprocess.run([ARGS.dump, "--count"], input=json.dumps(texts), check=True, capture_output=True, text=True,
                         timeout=600).stdout
    wrong = [(t, counter.count(t), ours) for t, ours in zip(texts, json.loads(out)) if counter.count(t) != ours]
    for text, theirs, ours in wrong[:5]:
        print(f"DIFFER  count of {text!r}: python {theirs}, rust {ours}")
    print(f"\n== token counts: {len(texts) - len(wrong)} equal, {len(wrong)} different")
    return len(wrong)


def main() -> int:
    rng = random.Random(ARGS.seed)
    fixed = {**fixed_workbooks(), **fixed_decks()}
    refusals = {**refused_workbooks(), **refused_decks()}
    generated = {f"random-xlsx-{i}": random_workbook(rng, i) for i in range(ARGS.random)}
    generated |= {f"random-report-{i}": random_report(rng, i) for i in range(ARGS.random * 2)}
    generated |= {f"random-pptx-{i}": random_deck(rng, i) for i in range(ARGS.random)}
    total = 0
    splits = split_files()
    total += token_counts(random.Random(ARGS.seed), 20_000)
    total += compare(fixed, "exact", "fixed files, both on the embedding tokenizer")[2]
    total += compare(splits, "exact", "units to split, both on the embedding tokenizer")[2]
    total += compare(fixed, "heuristic", "fixed files, both on the character heuristic")[2]
    total += compare(fixed | splits, "bounded", "fixed and split files, rust without the tokenizer file")[2]
    if generated:
        total += compare(generated, "exact", "random files")[2]
    rust = rust_readings(list(refusals.values()), "exact")
    print("\n== files that must be refused")
    for name, path in refusals.items():
        reason = rust[str(path)].get("refused")
        total += reason is None
        print(f"{'REFUSED' if reason else 'NOT REFUSED'} {name}: {reason}")
    print(f"\n{'PASS' if not total else 'FAIL'}: {total} unexpected")
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main())
