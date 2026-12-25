"""Size limits checked on a workbook before openpyxl builds it in memory.

A small compressed file can declare a huge sheet: one styled cell at XFD1048576, or a merge over a whole column, makes
openpyxl (and the row scan after it) allocate every position of the rectangle. The sheet XML is streamed once here and
the file is refused when it would cost too much. Nothing is read from it as data.
"""
from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree

MAX_UNCOMPRESSED_BYTES = 256 * 1024 * 1024
MAX_CELLS = 1_000_000          # cells present in the sheet XML, all sheets
MAX_AREA = 2_000_000           # rows x columns of each sheet's used rectangle, summed
MAX_MERGED_CELLS = 500_000     # positions covered by merged ranges, all sheets

_REF = re.compile(r"^\$?([A-Z]{1,3})\$?(\d+)$")


class WorkbookTooLargeError(ValueError):
    def __init__(self, what: str):
        super().__init__(f"the workbook is too large to read safely: {what}")


def _position(ref: str) -> tuple[int, int] | None:
    match = _REF.match(ref)
    if not match:
        return None
    column = 0
    for letter in match[1]:
        column = column * 26 + ord(letter) - 64
    return int(match[2]), column


def check_workbook_budget(source: Path | bytes) -> None:
    """Raise `WorkbookTooLargeError` for a workbook over the limits. A file that is not a readable zip or XML is left
    for openpyxl to report."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(source) if isinstance(source, bytes) else source)
    except (OSError, zipfile.BadZipFile):
        return
    with archive:
        if sum(info.file_size for info in archive.infolist()) > MAX_UNCOMPRESSED_BYTES:
            raise WorkbookTooLargeError("it expands to more than 256 MB")
        cells = area = merged = 0
        for info in archive.infolist():
            if not info.filename.lower().endswith(".xml"):
                continue
            row = column = max_row = max_column = 0
            try:
                with archive.open(info) as stream:
                    for event, element in ElementTree.iterparse(stream, events=("start", "end")):
                        tag = element.tag.rpartition("}")[2]
                        if event == "end":
                            if tag in ("c", "row", "si"):
                                element.clear()
                            continue
                        if tag == "row":
                            row = int(element.get("r") or row + 1)
                            column = 0
                        elif tag == "c" and row:
                            at = _position(element.get("r") or "")
                            column = at[1] if at else column + 1
                            max_row, max_column = max(max_row, at[0] if at else row), max(max_column, column)
                            cells += 1
                            if cells > MAX_CELLS:
                                raise WorkbookTooLargeError(f"more than {MAX_CELLS} cells")
                        elif tag == "mergeCell":
                            ends = [_position(p) for p in (element.get("ref") or "").split(":")]
                            if len(ends) == 2 and all(ends):
                                (r1, c1), (r2, c2) = ends
                                merged += (abs(r2 - r1) + 1) * (abs(c2 - c1) + 1)
                                max_row, max_column = max(max_row, r1, r2), max(max_column, c1, c2)
                                if merged > MAX_MERGED_CELLS:
                                    raise WorkbookTooLargeError("its merged ranges cover too many cells")
            except (ElementTree.ParseError, zipfile.BadZipFile, ValueError) as exc:
                if isinstance(exc, WorkbookTooLargeError):
                    raise
                continue
            area += max_row * max_column
            if area > MAX_AREA:
                raise WorkbookTooLargeError("its sheets span too many rows and columns")
