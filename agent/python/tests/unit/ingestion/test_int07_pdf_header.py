"""INT-07: a PDF table whose period columns are labelled by year, with its unit in a caption paragraph above it, gets its header.

Built with LibreOffice from a generated DOCX (independent entities and wording from the Stage 4b fixture); no model is involved."""

from __future__ import annotations

import shutil
import subprocess

import docx
import pytest

from docket.documents.parsing.table_context import INFERRED_HEADER, infer_header_row
from docket.intelligence.tables.answer import render

from tests.unit.ingestion.test_int03_context import _row, _tables, lib  # noqa: F401


def _rows(*grid):
    return [_row(n, *r) for n, r in enumerate(grid)]


def test_a_year_labelled_header_row_is_recognised():
    rows = _rows(["Region", "2023", "2024"], ["North", "10.5", "11.0"], ["South", "7.25", "8.5"], ["East", "3.5", "4.0"])
    found = infer_header_row(rows, 3)
    assert found and found["names"] == ["Region", "2023", "2024"] and found["numeric_columns"] == [1, 2]


def test_a_fiscal_range_header_is_recognised():
    rows = _rows(["Dept", "2023-24", "2024-25"], ["Ops", "1.5", "2.5"], ["IT", "3.5", "4.5"], ["HR", "0.5", "0.75"])
    assert infer_header_row(rows, 3) is not None


@pytest.mark.parametrize("grid", [
    [["Alice", "2024", "2025"], ["Bob", "2023", "2022"], ["Cara", "2021", "2020"]],   # years above years: data, not a header
    [["Item", "2024", "2025"], ["Bob", "2023", "2022"], ["Cara", "2021", "2020"]],
    [["Staff", "40.0", "42.5"], ["Travel", "1.5", "2.0"]],                              # numbers that are no years
    [["Item", "2024", "2025"], ["Bolt", "4", "1.5"]],                                    # the INT-03 case: one data row only
    [["Item", "2019", "2024"], ["Bolt", "4", "1.5"], ["Nut", "5", "2.5"], ["Cog", "6", "3.5"]],   # years that do not follow one another
])
def test_data_rows_of_years_are_not_promoted(grid):
    assert infer_header_row(_rows(*grid), len(grid[0])) is None


@pytest.mark.skipif(shutil.which("soffice") is None, reason="LibreOffice is needed to make the PDF")
def test_a_pdf_table_under_a_unit_caption_with_year_headings_gets_its_header(lib, tmp_path):  # noqa: F811
    source = tmp_path / "make"
    source.mkdir()
    document = docx.Document()
    document.add_heading("Orchard Cooperative annual review", 1)
    document.add_paragraph("Table 3: Apple harvest by district (in thousand tonnes)")
    grid = [["District", "2023", "2024"], ["Hillcrest", "55.2", "58.4"], ["Lowfield", "41.0", "39.6"], ["Rivermead", "33.3", "36.1"]]
    table = document.add_table(rows=4, cols=3)
    table.style = "Table Grid"
    for r, row in enumerate(grid):
        for c, value in enumerate(row):
            table.cell(r, c).text = value
    document.add_paragraph("Source: cooperative records.")
    document.save(str(source / "harvest.docx"))
    subprocess.run(["soffice", "--headless", "--convert-to", "pdf", "--outdir", str(lib.folder), str(source / "harvest.docx")],
                   check=True, capture_output=True, timeout=180)
    versions = lib.ingest()
    found = _tables(lib, versions, "harvest.pdf")[0]
    assert [c["name"] for c in found["columns"]] == ["District", "2023", "2024"]
    assert found["header_basis"] in (INFERRED_HEADER, "parser_column_header")
    result = lib.engine.execute({"table": found["id"], "operation": "sum", "column": "2024"}, versions)
    assert result.value == "134.1" and "thousand" in render(result)  # 58.4 + 39.6 + 36.1
