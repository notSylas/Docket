"""Structured evidence (experimental): the document structure a parser already
extracts, kept beside the text chunks instead of being discarded.

Everything here is pure: parser output in, plain JSON-compatible dicts out. No
database, no ids tied to a library, no model. `docket.documents.structure` adds
identity and passage references and stores the result.

A *body* is ``{"blocks": [...], "sections": [...], "tables": [...]}``:

- **blocks** are the parser's paragraphs, list items, headings and tables in
  reading order, with their page positions. Page headers and footers are kept
  as ``furniture`` and never belong to a section's text.
- **sections** are *derived*: PDF headings come out of the parser at a single
  level, so nesting is read from clause numbering (``ARTICLE 2`` > ``2.5`` >
  ``(a)`` > ``(i)``). Each records the basis it was derived from. A section is
  the half-open block range ``[first_block, end_block)``, descendants included,
  so a clause carries its continuation however the text was chunked.
- **tables** keep columns, header paths, rows and cells. Extracted values stay
  as the parser returned them; anything computed from them sits in a separate
  ``derived`` field.
"""

from __future__ import annotations

import re
from typing import Any

from docket.documents.parsing.table_context import (
    INFERRED_HEADER, attach_context, infer_header_band, infer_header_row, promote_header, repeated_band, repeats_header, resolve_refs,
)
from docket.documents.parsing.table_repair import _continues
from docket.documents.parsing.table_sections import apply_sections, distinguish_repeated_headings
from docket.documents.parsing.values import derive_value

SCHEMA = "docket.structure"
SCHEMA_VERSION = 1

# Numbered headings and clause openings. Each requires what follows the number to
# look like a heading or sentence start, so "Section 3.3 of the Agreement" or
# "2.5 percent" at the start of a paragraph is not read as a clause.
_OPENS = r"(?=[A-Z\"'‘“\[(])"
_ARTICLE_RE = re.compile(
    r"^(?:ARTICLE|Article|PART|Part|CHAPTER|Chapter)\s+(\d{1,3}|[IVXLC]{1,7})\b"
    r"(?:\s*[.:\-–—]\s*" + _OPENS + r"|\s+(?=[A-Z\"'‘“\[])|\s*[.:]?\s*$)"
)
_SECTION_RE = re.compile(
    r"^(?:SECTION|Section|§)\s*(\d{1,3}(?:\.\d{1,3})*)(?:\s*[.:\-–—]?\s*" + _OPENS + r"|\s*[.:]?\s*$)"
)
_DOTTED_RE = re.compile(r"^(\d{1,3}(?:\.\d{1,3})+)\.?\s+" + _OPENS)
_SINGLE_RE = re.compile(r"^(\d{1,3})[.)]\s+" + _OPENS)
_BARE_RE = re.compile(r"^(\d{1,3}(?:\.\d{1,3})+)\.?$")  # a number on its own, in a heading
_PAREN_RE = re.compile(r"^\(([a-z]{1,2}|[ivxl]{1,6}|[A-Z]|\d{1,2})\)\s*(?=\S)")
_ROMAN_RE = re.compile(r"^(?=[ivxl])(?:xl|l?x{0,3})(?:ix|iv|v?i{0,3})$")
_MAX_TITLE = 90


def _round_box(bbox: Any) -> dict | None:
    if bbox is None:
        return None
    origin = getattr(bbox, "coord_origin", None)
    return {
        "l": round(bbox.l, 2), "t": round(bbox.t, 2), "r": round(bbox.r, 2), "b": round(bbox.b, 2),
        "origin": getattr(origin, "value", None),
    }


def _locators(item: Any) -> list[dict]:
    out = []
    for prov in getattr(item, "prov", None) or []:
        span = getattr(prov, "charspan", None)
        out.append({
            "page": prov.page_no,
            "bbox": _round_box(prov.bbox),
            "charspan": list(span) if span else None,
        })
    return out


# -- numbering and sections ---------------------------------------------------


def _lead_title(rest: str) -> str | None:
    """The heading-like opening of a clause ("Non-Compete Covenant"), when the
    text has one; ``None`` for a clause that goes straight into a sentence."""
    rest = rest.strip()
    if not rest:
        return None
    match = re.search(r"\s*[.:](?:\s|$)", rest)
    title = rest[: match.start()] if match else rest
    title = title.strip()
    return title if title and len(title) <= _MAX_TITLE and not title[0].islower() else None


def _depth(number: str) -> int:
    """"2.5" is at depth 2; "2.0" is how some documents write section 2."""
    parts = number.split(".")
    return 1 if len(parts) == 2 and parts[1] == "0" else len(parts)


def read_numbering(text: str, *, heading: bool = False) -> dict | None:
    """``{style, number, title, depth}`` for text that opens a numbered heading
    or clause, else ``None``. ``depth`` is ``None`` for parenthesised items,
    whose depth depends on what is open around them. A number with nothing after
    it counts only in a ``heading``: elsewhere it is more likely a value."""
    text = " ".join(text.split())
    bare = _BARE_RE.match(text) if heading else None
    if bare:
        number = bare.group(1)
        return {"style": "number", "number": number, "depth": _depth(number), "title": None}
    for style, pattern in (
        ("article", _ARTICLE_RE), ("section", _SECTION_RE), ("dotted", _DOTTED_RE), ("single", _SINGLE_RE),
    ):
        match = pattern.match(text)
        if match:
            number = match.group(1)
            if style == "article":
                depth = 1
                style_name = "article"
            else:
                depth = _depth(number) if "." in number else None
                style_name = "number" if "." in number else "single"
            return {
                "style": style_name, "number": number, "depth": depth,
                "title": _lead_title(text[match.end():].lstrip(".:-–— ")),
            }
    match = _PAREN_RE.match(text)
    if match:
        token = match.group(1)
        if token.isdigit():
            style = "paren-digit"
        elif token.isupper():
            style = "paren-upper"
        elif _ROMAN_RE.match(token):
            style = "paren-roman"
        else:
            style = "paren-lower"
        return {"style": style, "number": f"({token})", "depth": None, "title": _lead_title(text[match.end():])}
    return None


def _paren_style(numbering: dict, stack: list[dict]) -> str:
    """"(i)", "(v)" and "(x)" are letters when they follow the letter before
    them ("(h)", "(i)"), romans otherwise."""
    style, token = numbering["style"], numbering["number"].strip("()")
    if style == "paren-roman" and len(token) == 1:
        for open_section in reversed(stack):
            if open_section["style"] == "paren-lower":
                if open_section["number"] == f"({chr(ord(token) - 1)})":
                    return "paren-lower"
                break
    return style


def _is_sentence(text: str) -> bool:
    return text.rstrip().endswith(".") and len(text.split()) > 5


def build_sections(blocks: list[dict]) -> list[dict]:
    """Derive the section tree from heading blocks and clause numbering, and set
    each block's ``section`` to the index of its innermost section."""
    sections: list[dict] = []
    stack: list[dict] = []  # open sections, outermost first

    def close(upto: int, end: int) -> None:
        while len(stack) > upto:
            stack.pop()["end_block"] = end

    for index, block in enumerate(blocks):
        block["section"] = None
        if block["kind"] == "furniture":
            continue
        text = block.get("text") or ""
        marker = block.get("marker") or ""
        if marker and not text.startswith(marker):
            text = f"{marker} {text}"
        is_heading = block["kind"] == "heading"
        numbering = (
            read_numbering(text, heading=is_heading)
            if block["kind"] in ("heading", "paragraph", "list_item") else None
        )
        if numbering is None and is_heading and stack:
            # "ARTICLE 9" with its title set as a second heading.
            top = stack[-1]
            if top["style"] == "article" and top["title"] is None and all(
                b["kind"] == "furniture" for b in blocks[top["first_block"] + 1 : index]
            ):
                top["title"] = " ".join(text.split())
                block["section"] = top["index"]
                continue
        # A "heading" that reads as a sentence is the parser's mistake: it does
        # not close what is open.
        if numbering is None and (not is_heading or _is_sentence(text)):
            block["section"] = stack[-1]["index"] if stack else None
            continue

        if numbering is None:
            rank, style, number = block.get("parser_level") or 1, "heading", None
            title, basis = " ".join(text.split()), "parser_heading"
        else:
            number, title, basis = numbering["number"], numbering["title"], "numbering"
            style = numbering["style"]
            if style.startswith("paren"):
                style = _paren_style(numbering, stack)
                sibling = None
                for open_section in reversed(stack):
                    if not open_section["style"].startswith("paren"):
                        break
                    if open_section["style"] == style:
                        sibling = open_section
                        break
                rank = sibling["rank"] if sibling else (stack[-1]["rank"] + 1 if stack else 1)
            elif style == "single":
                rank = 2 if any(s["style"] == "article" for s in stack) else 1
            else:
                rank = numbering["depth"]
        keep = 0
        while keep < len(stack) and stack[keep]["rank"] < rank:
            keep += 1
        close(keep, index)
        section = {
            "index": len(sections), "number": number, "title": title, "style": style, "rank": rank,
            "basis": basis, "parent": stack[-1]["index"] if stack else None,
            "label": " ".join(text.split())[:160], "first_block": index, "end_block": len(blocks),
        }
        sections.append(section)
        stack.append(section)
        block["section"] = section["index"]
    close(0, len(blocks))
    return sections


# -- Docling documents ----------------------------------------------------------


def _cell_record(cell: Any) -> dict:
    return {
        "row": cell.start_row_offset_idx, "column": cell.start_col_offset_idx,
        "row_span": cell.row_span, "column_span": cell.col_span, "text": cell.text,
        "column_header": bool(cell.column_header), "row_header": bool(cell.row_header),
        "bbox": _round_box(cell.bbox),
    }


def snapshot_tables(document: Any) -> dict[str, list[dict]]:
    """Each table's cells exactly as the parser returned them. Taken *before* the
    PDF table repairs, which change the document in place."""
    return {
        table.self_ref: [_cell_record(c) for c in table.data.table_cells]
        for table in getattr(document, "tables", None) or []
    }


def _grid(table: Any) -> dict[tuple[int, int], Any]:
    """``(row, column) -> cell``, a merged cell filling every position it spans."""
    grid: dict[tuple[int, int], Any] = {}
    for cell in table.data.table_cells:
        for row in range(cell.start_row_offset_idx, cell.start_row_offset_idx + cell.row_span):
            for column in range(cell.start_col_offset_idx, cell.start_col_offset_idx + cell.col_span):
                grid.setdefault((row, column), cell)
    return grid


def _header_rows(table: Any, grid: dict) -> list[int]:
    """The leading rows the parser marks as column headings."""
    rows: list[int] = []
    for row in range(table.data.num_rows):
        cells = [grid[row, c] for c in range(table.data.num_cols) if (row, c) in grid]
        if not any(c.column_header for c in cells):
            break
        rows.append(row)
    return rows


def _header_paths(table: Any, grid: dict, header_rows: list[int]) -> list[list[str]]:
    paths = []
    for column in range(table.data.num_cols):
        path: list[str] = []
        for row in header_rows:
            cell = grid.get((row, column))
            text = (cell.text or "").strip() if cell is not None else ""
            if text and (not path or path[-1] != text):
                path.append(text)
        paths.append(path)
    return paths


def _table_rows(table: Any, grid: dict, header_rows: list[int], page: int | None) -> list[dict]:
    rows = []
    for row in range(table.data.num_rows):
        if row in header_rows:
            continue
        cells, seen = [], set()
        for column in range(table.data.num_cols):
            cell = grid.get((row, column))
            if cell is None:
                continue
            if id(cell) in seen:
                continue
            seen.add(id(cell))
            record = {
                "column": column, "value": cell.text, "value_type": "text",
                "locator": {"page": page, "bbox": _round_box(cell.bbox)},
            }
            if cell.col_span > 1:
                record["column_span"] = cell.col_span
            if cell.row_span > 1:
                record["row_span"] = cell.row_span
            if cell.start_row_offset_idx != row:
                record["merged_from_row"] = cell.start_row_offset_idx
            if cell.row_header or cell.row_section:
                record["row_header"] = True
            derived = derive_value(cell.text)
            if derived:
                record["derived"] = derived
            cells.append(record)
        if cells:
            rows.append({"locator": {"page": page, "parser_row": row}, "cells": cells})
    return rows


def join_page_fragment(previous: dict, first: dict, num_cols: int) -> bool:
    """Rejoin a row cut by a page break: ``first``, the first row under a table's
    continuation, belongs to ``previous`` when its first column is blank, most
    columns are blank and every filled one is also filled in ``previous``. The
    join is an inference and is marked as one: each cell keeps its extracted
    ``value``, gains the rest as ``continuation`` and the whole as the derived
    ``joined_value``."""
    rest = [c for c in first["cells"] if str(c["value"]).strip()]
    held = {c["column"]: c for c in previous["cells"] if str(c["value"]).strip()}
    if (
        not rest or len(rest) * 2 >= num_cols
        or any(c["column"] == 0 or c["column"] not in held for c in rest)
    ):
        return False
    for piece in rest:
        cell = held[piece["column"]]
        cell.setdefault("continuation", []).append({"value": piece["value"], "locator": piece["locator"]})
        cell["joined_value"] = f"{cell.get('joined_value', cell['value'])} {piece['value']}"
        derived = derive_value(cell["joined_value"])
        cell.pop("derived", None)
        if derived:
            cell["derived"] = derived
    previous.setdefault("continued", []).append({"basis": "inferred from a page break", **first["locator"]})
    return True


def extract_docling(
    document: Any, parser_tables: dict[str, list[dict]] | None = None, native: bool = False
) -> dict:
    """The body of a Docling document (after any table repairs). Tables that
    carry on across pages under the same headings become one logical table.

    ``native`` (``DOCKET_NATIVE_DOCUMENT_CHUNKING``) additionally keeps, on each text block, the parser's own tree
    position: ``parent_ref`` (the item it hangs under) and ``table_content`` (text that is the content of a table cell,
    which the table already holds). The extra keys change no id and are absent when ``native`` is off."""
    from docling_core.types.doc import ContentLayer, TableItem

    parser_tables = parser_tables or {}
    in_table = {
        getattr(ref, "cref", None)
        for t in (getattr(document, "tables", None) or []) for ref in (getattr(t, "children", None) or [])
    } if native else set()
    blocks: list[dict] = []
    tables: list[dict] = []
    previous = None  # the table item directly before, in body order
    items = document.iterate_items(included_content_layers={ContentLayer.BODY, ContentLayer.FURNITURE})
    for item, _level in items:
        label = str(getattr(getattr(item, "label", None), "value", getattr(item, "label", "")))
        furniture = (
            getattr(item, "content_layer", None) == ContentLayer.FURNITURE
            or label in ("page_header", "page_footer")
        )
        if isinstance(item, TableItem):
            grid = _grid(item)
            header_rows = _header_rows(item, grid)
            paths = _header_paths(item, grid, header_rows)
            page = item.prov[0].page_no if item.prov else None
            printed = any(
                grid[r, c].bbox is not None
                for r in header_rows for c in range(item.data.num_cols) if (r, c) in grid
            )
            part = {
                "source_ref": item.self_ref, "locators": _locators(item),
                "header": "printed" if printed else ("carried" if header_rows else "none"),
                "layout": "as_parsed",
            }
            cells_now = [_cell_record(c) for c in item.data.table_cells]
            original = parser_tables.get(item.self_ref)
            if original is not None and original != cells_now:
                part["layout"] = "repaired"
                part["parser_cells"] = original
            continued = (
                previous is not None and header_rows and tables
                and paths == [c["header_path"] for c in tables[-1]["columns"]]
                and _continues(document, previous, item)
            )
            rows = _table_rows(item, grid, header_rows, page)
            repeated, repeated_more = None, []
            if (
                not continued and not header_rows and previous is not None and tables and rows
                and tables[-1]["header_basis"] == INFERRED_HEADER
                and len(tables[-1]["columns"]) == item.data.num_cols and _continues(document, previous, item)
            ):
                # a continuation of a table whose header was inferred: the header printed again is not data, and a
                # part with no header at all carries on the same columns
                band = repeated_band(tables[-1], rows, item.data.num_cols)
                if band:
                    gone = [rows.pop(0) for _ in range(band)]
                    continued, repeated, repeated_more = True, gone[0], gone[1:]
                    part["header"] = "printed"
                elif repeats_header(tables[-1], rows[0], item.data.num_cols):
                    continued, repeated = True, rows.pop(0)
                    part["header"] = "printed"
                elif not infer_header_row(rows, item.data.num_cols):
                    continued = True
            if continued:
                table = tables[-1]
            else:
                table = {
                    "columns": [
                        {"index": i, "name": " / ".join(path) or f"Column {i + 1}", "header_path": path}
                        for i, path in enumerate(paths)
                    ],
                    "header_basis": "parser_column_header" if header_rows else "none",
                    "continuation_basis": None, "parts": [], "rows": [],
                }
                tables.append(table)
                blocks.append({
                    "kind": "table", "parser_label": label, "table": len(tables) - 1,
                    "text": "", "locators": [], "source_ref": item.self_ref,
                    "captions": resolve_refs(document, getattr(item, "captions", None)),
                    "footnotes": resolve_refs(document, getattr(item, "footnotes", None)),
                })
            if repeated is not None:
                part["repeated_header"] = {"locator": dict(repeated["locator"]), "cells": repeated["cells"]}
                if repeated_more:
                    part["repeated_header"]["more_rows"] = [{"locator": dict(r["locator"]), "cells": r["cells"]} for r in repeated_more]
            if continued:
                table["continuation_basis"] = (
                    "next page, same column positions and headings" if header_rows or repeated is not None
                    else "next page, same column positions (header inferred on the first part)"
                )
                if rows and table["rows"] and join_page_fragment(table["rows"][-1], rows[0], len(paths)):
                    table["rows"][-1]["continued"][-1]["part"] = len(table["parts"])
                    rows = rows[1:]
            for row in rows:
                row["locator"]["part"] = len(table["parts"])
            table["parts"].append(part)
            table["rows"].extend(rows)
            if not continued and not header_rows and table["header_basis"] == "none":
                inferred = (infer_header_row(table["rows"], len(table["columns"]))
                            or infer_header_band(table["rows"], len(table["columns"])))
                if inferred is not None:
                    first = table["rows"][0]
                    printed_first = any((c.get("locator") or {}).get("bbox") for c in first["cells"])
                    promote_header(table, inferred, part)
                    part["header"] = "printed" if printed_first else part["header"]
            owner = next(b for b in reversed(blocks) if b.get("table") == len(tables) - 1)
            owner["locators"].extend(part["locators"])
            previous = item
            continue
        text = getattr(item, "text", None)
        if not furniture:
            previous = None  # anything in the body ends a table's continuation
        if text is None:
            continue
        if furniture:
            kind = "furniture"
        elif label in ("section_header", "title"):
            kind = "heading"
        elif label == "list_item":
            kind = "list_item"
        elif label in ("text", "paragraph"):
            kind = "paragraph"
        else:
            kind = label or "paragraph"
        block = {
            "kind": kind, "parser_label": label, "text": text, "locators": _locators(item),
            "source_ref": item.self_ref,
        }
        original_text = getattr(item, "orig", None)
        if original_text is not None and original_text != text:
            block["original_text"] = original_text
        if getattr(item, "marker", None):
            block["marker"] = item.marker
        if native:
            parent = getattr(getattr(item, "parent", None), "cref", None)
            block["parent_ref"] = parent
            if parent in in_table:
                block["table_content"] = True
        if kind == "heading":
            block["parser_level"] = getattr(item, "level", 1)
        blocks.append(block)
    attach_context(blocks, tables)
    for block in blocks:
        block.pop("captions", None)
        block.pop("footnotes", None)
    for table in tables:
        apply_sections(table)
        distinguish_repeated_headings(table)
    return {"blocks": blocks, "sections": build_sections(blocks), "tables": tables}
