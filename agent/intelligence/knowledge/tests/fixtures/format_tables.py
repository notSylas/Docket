"""Synthetic documents for `tests/format_tables.rs`, imported by the Python import process into a scratch library, so the
stored structure is real. The model is the QA stand-in; no generation reaches a real model.

    build DIR          write the documents under DIR/files and import them into DIR/data
    python DIR PLANS   run the Python table engine on each plan of the PLANS json file and print the values
"""

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[5]


def pdf(path: Path, pages: list[dict]) -> None:
    """A minimal PDF: per page, lines of text and one ruled table."""
    objects: list[bytes] = [b"<< /Type /Catalog /Pages 2 0 R >>", b"", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []

    def text(x, y, value, size=10):
        safe = value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        return f"BT /F1 {size} Tf {x} {y} Td ({safe}) Tj ET\n"

    for page in pages:
        out, y = "", 760
        for line, size in page.get("above", []):
            out += text(72, y, line, size)
            y -= size + 14
        rows = page.get("table", [])
        if rows:
            widths = page.get("widths", [110] * len(rows[0]))
            height, top = 22, y
            for i, row in enumerate(rows):
                x = 72
                for j, value in enumerate(row):
                    out += text(x + 5, top - height * i - 15, value)
                    x += widths[j]
            for i in range(len(rows) + 1):
                out += f"72 {top - height * i} m {72 + sum(widths)} {top - height * i} l S\n"
            x = 72
            for w in [0, *widths]:
                x += w
                out += f"{x} {top} m {x} {top - height * len(rows)} l S\n"
            y = top - height * len(rows) - 30
        for line, size in page.get("below", []):
            out += text(72, y, line, size)
            y -= size + 14
        stream = out.encode("latin-1")
        number = len(objects) + 1
        kids.append(f"{number} 0 R")
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] /Resources << /Font << /F1 3 0 R >> >> "
                       f"/Contents {number + 1} 0 R >>".encode())
        objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"endstream")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>".encode()
    body, offsets = b"%PDF-1.4\n", []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(body))
        body += b"%d 0 obj\n" % i + obj + b"\nendobj\n"
    xref = len(body)
    body += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    body += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    body += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    path.write_bytes(body)


def docx_file(path: Path, title: str, note: str | None, rows: list[list[str]], after: str | None = None) -> None:
    import docx

    document = docx.Document()
    document.add_heading(title, level=1)
    if note:
        document.add_paragraph(note)
    table = document.add_table(rows=len(rows), cols=len(rows[0]))
    table.style = "Table Grid"
    for i, row in enumerate(rows):
        for j, value in enumerate(row):
            table.cell(i, j).text = value
    if after:
        document.add_paragraph(after)
    document.save(str(path))


def xlsx_file(path: Path, sheet: str, rows: list[list], formats: dict[int, str] | None = None, hidden: int | None = None) -> None:
    import openpyxl

    workbook = openpyxl.Workbook()
    page = workbook.active
    page.title = sheet
    for row in rows:
        page.append(row)
    for column, number_format in (formats or {}).items():
        for cell in list(page.columns)[column]:
            if isinstance(cell.value, (int, float)):
                cell.number_format = number_format
    if hidden:
        page.row_dimensions[hidden].hidden = True
    workbook.save(str(path))


SHOPS = [
    ["Shop", "Region", "Units", "Revenue", "Cost"],
    ["Alder", "North", "120", "1,200.50", "700.25"],
    ["Birch", "North", "80", "640.00", "410.00"],
    ["Cedar", "South", "45", "310.25", "150.10"],
    ["Dogwood", "South", "200", "2,100.00", "1,300.00"],
    ["Elm", "West", "150", "990.75", "500.00"],
]
MACHINES = [
    ["Machine", "Line", "Output (units)", "Downtime"],
    ["Press", "A", "500", "12"],
    ["Lathe", "A", "300", "7"],
    ["Mill", "B", "450", "20"],
    ["Drill", "B", "150", "3"],
]


def documents(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    docx_file(folder / "shops.docx", "Shop results", "All amounts are in USD thousands.", SHOPS)
    docx_file(folder / "machines.docx", "Workshop log", None, MACHINES)
    docx_file(folder / "revised.docx", "Depot results", "All amounts are in EUR.",
              [["Depot", "Takings"], ["Oslo", "100"], ["Rome", "200"], ["Lima", "300"]],
              after="Rome takings were later revised to 250.")
    docx_file(folder / "mixed.docx", "Plant results", "Prices in GBP, volumes in thousands of litres.",
              [["Plant", "Volume", "Price"], ["Ayr", "10", "4"], ["Bute", "20", "5"], ["Coll", "30", "6"]])
    xlsx_file(folder / "budget.xlsx", "Budget", [
        ["Departmental budget"], ["Amounts in INR lakhs"], [],
        ["Department", "Planned", "Spent"],
        ["Water", 120, 100], ["Roads", 340, 360], ["Parks", 80, 55], ["Transit", 500, 410],
    ], formats={1: "#,##0.0", 2: "#,##0.0"})
    xlsx_file(folder / "grants.xlsx", "Grants", [
        ["Charity", "Awarded", "Match rate"],
        ["Harbor", 15000, 0.25], ["Meadow", 22000, 0.5], ["Quarry", 9000, 0.1], ["Summit", 31000, 0.4],
    ], formats={1: "$#,##0", 2: "0%"})
    xlsx_file(folder / "hidden.xlsx", "Fleet", [
        ["Vehicle", "Kilometres"], ["Van", 100], ["Bus", 200], ["Cart", 300],
    ], formats={1: "#,##0"}, hidden=3)
    pdf(folder / "clinics.pdf", [{
        "above": [("Clinic activity", 16), ("All amounts are in GBP thousands.", 10)],
        "table": [["Clinic", "District", "Visits", "Income"], ["Ashby", "East", "410", "96"], ["Barlow", "East", "380", "88"],
                  ["Corby", "West", "520", "130"], ["Daventry", "West", "260", "61"], ["Evesham", "West", "300", "75"]],
    }])
    # the table runs on: a second page continues it under the same sides
    pdf(folder / "long.pdf", [
        {"above": [("Stock list", 16)] + [("Counted by hand at the end of the period.", 10)] * 14,
         "table": [["Item", "Crates"], *[[f"Part {n}", str(10 + n)] for n in range(1, 13)]]},
        {"table": [["Item", "Crates"], *[[f"Part {n}", str(10 + n)] for n in range(13, 17)]]},
    ])


def scratch_environment(base: Path) -> None:
    os.environ.update(DOCKET_ISOLATED="1", DOCKET_DATA_DIR=str(base / "data"), DOCKET_EMBED_TOKENIZER="heuristic",
                      HF_HUB_OFFLINE="1", CUDA_VISIBLE_DEVICES="", ALPHA_GEN_LOG=str(base / "standin-calls.jsonl"))


def build(base: Path) -> None:
    sys.path.insert(0, str(ROOT / "scripts/qa/performance"))
    import scripted_model

    model = scripted_model.Server(upstream=None)
    os.environ["OLLAMA_HOST"] = model.url
    scratch_environment(base)
    try:
        documents(base / "files")
        from docket.documents.ingestion.importer import run_import
        from docket.interfaces.cli.context import build_context

        done = run_import(build_context(), sorted((base / "files").iterdir()), lambda event: None)
        if done["status"] != "succeeded":
            raise SystemExit(f"import: {done}")
    finally:
        model.close()


def engine(base: Path, plans: list[dict]) -> None:
    scratch_environment(base)
    from sqlalchemy import select

    from docket.core.db.models import EvidenceVersion, VersionStatus
    from docket.intelligence.tables.engine import TableEngine
    from docket.intelligence.tables.plan import parse_plan
    from docket.interfaces.cli.context import build_context

    app = build_context()
    with app.session_factory() as session:
        versions = {
            v.file_path.rsplit("/", 1)[-1]: v.id
            for v in session.execute(select(EvidenceVersion).where(EvidenceVersion.status == VersionStatus.READY)).scalars()
        }
    tables = TableEngine(app.session_factory, app.evidence_manager.store)
    records = tables.records(versions.values())
    out = []
    for wanted in plans:
        version = versions[wanted["file"]]
        plan = parse_plan(json.dumps({**wanted["plan"], "table": records[version]["tables"][0]["id"]}))
        try:
            result = tables.execute(plan, [version])
            out.append(result.to_record() | {"value": result.value, "groups": result.groups, "rows": result.row_ids})
        except Exception as error:  # noqa: BLE001 -- the refusal is what is being compared
            out.append({"refused": f"{type(error).__name__}: {error}"})
    print(json.dumps(out))


if __name__ == "__main__":
    command, base = sys.argv[1], Path(sys.argv[2])
    if command == "build":
        build(base)
    else:
        engine(base, json.loads(Path(sys.argv[3]).read_text()))
