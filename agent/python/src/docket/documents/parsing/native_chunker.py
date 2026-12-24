"""Sections for the chunker taken from the parser's own document tree (default off,
``DOCKET_NATIVE_DOCUMENT_CHUNKING``), not from its Markdown export.

Input is the body `docket.documents.parsing.structure.extract_docling` builds with ``native=True``; output is the same
``(heading, raw section text, heading path)`` triples `chunker._iter_sections` reads out of Markdown, so token caps,
windows, table splitting and header repetition stay one implementation (`chunker.chunk_document`). What changes is
where the facts come from:

- heading **hierarchy** is the parser's tree (a Word heading hangs under its parent heading), else the numbering-derived
  section tree (PDF headings come out of the parser at one level), at any depth. The Markdown path stops at ``###``.
- **tables** are written from their cell grid: spans repeat across the columns they cover, header cells are the
  parser's column headers joined from outermost to innermost, a row cut by a page break keeps its cut-off part as the
  following row (what `passages.row_text` expects).
- **pages** are the parser's page numbers per block and per table row, not words matched back to a page.
- each unit also carries its **regions** (page and union box of its blocks, tables apart) in ``locator_json``, so a
  citation can be drawn on the page without searching the text.
- text that is the content of a table cell, which the table already holds, is not repeated as a paragraph.

Pure: no database, no model, no ids.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_MAX_DEPTH = 6
# "Table 2: Supplier payment terms" that the layout model labelled a section heading: it is a caption, not a section
_CAPTION_HEADING = re.compile(r"^\s*(?:table|figure|exhibit|schedule)\s+[A-Za-z0-9.\-]+\s*[.:\u2013\u2014-]\s*\S", re.IGNORECASE)


def _is_heading(block: dict) -> bool:
    return block["kind"] == "heading" and not _CAPTION_HEADING.match(block.get("text") or "")


@dataclass
class NativeSection:
    heading: str | None
    raw: str  # section text; ``<!--PAGE:N-->`` markers at page changes, like the Markdown path
    heading_path: list[str]
    regions: list[dict] = field(default_factory=list)
    caption: str | None = None  # the parser's own caption of the section's only table, when it labels one


def _marker(page: int) -> str:
    return f"<!--PAGE:{page}-->"


def _cell(value: object) -> str:
    return " ".join(str(value if value is not None else "").replace("|", "\\|").split())


def _line(cells: list[str]) -> str:
    return "| " + " | ".join(cells) + " |"


def _table_lines(table: dict, page: int | None) -> tuple[list[tuple[str, int | None]], int | None]:
    """``[(line, page)]`` of a pipe table written from the cell grid; ``page`` in effect at the end."""
    width = len(table["columns"])
    rows = list(table["rows"])
    lines: list[tuple[str, int | None]] = []
    if table.get("header_basis") == "none" and rows:
        # no heading was read: the first row stands in the header position (a pipe table needs one), as in Markdown;
        # no "Column 1" label is invented into the evidence text
        first, rows = rows[0], rows[1:]
        header = [""] * width
        for cell in first["cells"]:
            for offset in range(cell.get("column_span", 1)):
                if cell["column"] + offset < width:
                    header[cell["column"] + offset] = _cell(cell["value"])
        lines.append((_line(header), (first.get("locator") or {}).get("page")))
    else:
        header = [_cell(" - ".join(c.get("header_path") or [])) for c in table["columns"]]
        lines.append((_line(header), None))
    lines.append(("|" + "|".join(["---"] * width) + "|", None))
    for row in rows:
        cells = [""] * width
        for cell in row["cells"]:
            for offset in range(cell.get("column_span", 1)):
                if cell["column"] + offset < width:
                    cells[cell["column"] + offset] = _cell(cell["value"])
        lines.append((_line(cells), (row.get("locator") or {}).get("page")))
        for number, held in enumerate(row.get("continued", [])):
            rest = [""] * width
            for cell in row["cells"]:
                cut = cell.get("continuation", [])
                if len(cut) > number:
                    rest[cell["column"]] = _cell(cut[number]["value"])
            # the headings as printed again at the top of the next page, so the cut-off words stay next to them
            # wherever the chunk boundary falls (`passages` looks for the headings followed by the cut-off words)
            at = held.get("page") or (row.get("locator") or {}).get("page")
            lines.append((_line(header), at))
            lines.append((_line(rest), at))
    return lines, page


def _union(boxes: list[dict]) -> dict:
    out = {k: min(b[k] for b in boxes) if k in "lt" else max(b[k] for b in boxes) for k in "ltrb"}
    # origin TOPLEFT: top is the smaller y; BOTTOMLEFT: top is the larger y
    if boxes[0].get("origin") == "BOTTOMLEFT":
        out["t"], out["b"] = max(b["t"] for b in boxes), min(b["b"] for b in boxes)
    out["origin"] = boxes[0].get("origin")
    return {k: (round(v, 2) if isinstance(v, float) else v) for k, v in out.items()}


def _regions(blocks: list[dict], tables: list[dict]) -> list[dict]:
    """Per page: the union box of the section's text blocks; each table's own boxes apart."""
    text: dict[int, list[dict]] = {}
    out: list[dict] = []
    for block in blocks:
        for loc in block.get("locators") or []:
            if loc.get("page") is None or not loc.get("bbox"):
                continue
            if block["kind"] == "table":
                out.append({"kind": "table", "page": loc["page"], "bbox": loc["bbox"]})
            else:
                text.setdefault(loc["page"], []).append(loc["bbox"])
    return [{"kind": "text", "page": p, "bbox": _union(b)} for p, b in sorted(text.items())] + out


def _document_title(blocks, sections, by_ref, section_of) -> int | None:
    """Block index of a document title: the first heading when it is unnumbered, sits at the top of the parser's tree
    and a later top-level heading is numbered ("1. Scope", "2. Terms"). The parser gives a PDF's title and its
    chapters the same level; the title is what names the document, so the chapters belong under it."""
    headings = [i for i, b in enumerate(blocks) if _is_heading(b)]
    if len(headings) < 2 or headings[0] != min(i for i, b in enumerate(blocks) if b["kind"] != "furniture"):
        return None
    first = headings[0]
    section = section_of.get(first)
    if section is None or section["basis"] != "parser_heading" or section["parent"] is not None:
        return None
    tops = []
    for i in headings[1:]:  # a parser-labelled "heading" that is really a caption or note never decides this
        ref = blocks[i].get("parent_ref")
        if ref in by_ref:
            continue  # nested by the parser's own tree
        sec = section_of.get(i)
        if sec is None or sec["parent"] is not None:
            continue
        tops.append(sec)
    if not any(s["basis"] == "numbering" for s in tops):
        return None
    return first


def heading_paths(body: dict) -> dict[int, list[str]]:
    """Block index -> heading path for each heading block (outermost first, at any depth). The parser's tree wins; a
    heading it left at the top is nested by the numbering-derived section tree."""
    blocks, sections = body["blocks"], body["sections"]
    by_ref = {b.get("source_ref"): i for i, b in enumerate(blocks) if _is_heading(b)}
    section_of = {s["first_block"]: s for s in sections}
    memo: dict[int, list[str]] = {}

    def name(i: int) -> str:
        return " ".join((blocks[i].get("text") or "").split())

    def parent(i: int) -> int | None:
        ref = blocks[i].get("parent_ref")
        if ref in by_ref and by_ref[ref] != i:
            return by_ref[ref]
        section = section_of.get(i)
        while section is not None and section["parent"] is not None:
            section = sections[section["parent"]]
            if _is_heading(blocks[section["first_block"]]):
                return section["first_block"]
        return None

    title = _document_title(blocks, sections, by_ref, section_of)

    def path(i: int, depth: int = 0) -> list[str]:
        if i not in memo:
            up = parent(i) if depth < 64 else None
            if up is None and title is not None and i != title:
                up = title
            memo[i] = ([*path(up, depth + 1)] if up is not None and up < i else []) + [name(i)]
        return memo[i]

    return {i: path(i) for i, b in enumerate(blocks) if _is_heading(b)}


def _text_line(block: dict) -> str:
    text = block.get("text") or ""
    if block["kind"] == "list_item":
        return f"{block.get('marker') or '-'} {text}"
    return text


def _paged_text(block: dict, page: int | None) -> tuple[str, int | None]:
    """The block's line with a page marker where the parser's own character spans put a page change inside it (a
    paragraph that runs over a page break has one span per page), and the page in effect at its end."""
    locators = block.get("locators") or []
    text = block.get("text") or ""
    spans = [loc.get("charspan") for loc in locators]
    starts = [sp[0] for sp in spans[1:] if sp]
    usable = (
        len(locators) > 1 and all(spans[1:]) and starts == sorted(starts)
        and all(0 < st < len(text) for st in starts) and all(loc.get("page") is not None for loc in locators)
    )
    if not usable or block["kind"] == "list_item":
        pages = [loc.get("page") for loc in locators if loc.get("page") is not None]
        line = _text_line(block)
        first = pages[0] if pages else None
        return (_marker(first) + line if first is not None and first != page else line), (first if first is not None else page)
    cuts = [0, *starts, len(text)]
    out = []
    for k, loc in enumerate(locators):
        piece = text[cuts[k]:cuts[k + 1]]
        if loc["page"] != page:
            out.append(_marker(loc["page"]))
            page = loc["page"]
        out.append(piece)
    return "".join(out), page


def native_sections(body: dict) -> list[NativeSection]:
    """The document's sections in reading order, each cut at a heading."""
    blocks, tables = body["blocks"], body["tables"]
    paths = heading_paths(body)
    out: list[NativeSection] = []
    current: dict | None = None
    page: int | None = None

    def open_section(heading: str | None, path: list[str]) -> dict:
        return {"heading": heading, "path": path, "lines": [], "blocks": [], "caption": None, "tables": 0}

    def close() -> None:
        if current is None or not current["lines"]:
            return
        out.append(NativeSection(
            heading=current["heading"], raw="\n".join(current["lines"]), heading_path=current["path"],
            regions=_regions(current["blocks"], tables),
            caption=current["caption"] if current["tables"] == 1 else None,
        ))

    def mark(to: int | None) -> None:
        nonlocal page
        if to is not None and to != page:
            current["lines"].append(_marker(to))
            page = to

    taken: set[int] = set()  # captions written ahead of their table
    for index, block in enumerate(blocks):
        kind = block["kind"]
        if kind == "furniture" or block.get("table_content") or index in taken:
            continue
        if _is_heading(block):
            close()
            depth = len(paths[index])
            heading = paths[index][-1]
            current = open_section(heading, paths[index])
            current["blocks"].append(block)
            locators = block.get("locators") or []
            mark(locators[0]["page"] if locators else None)
            current["lines"].append(f"{'#' * min(depth + 1, _MAX_DEPTH)} {heading}")
            current["lines"].append("")
            continue
        if current is None:
            current = open_section(None, [])
        current["blocks"].append(block)
        if kind == "table":
            table = tables[block["table"]]
            current["tables"] += 1
            first = (block.get("locators") or [{}])[0].get("page")
            mark(first)
            # the parser's captions of this table (it lists them after the table; they are printed above it)
            ahead = [j for j in range(index + 1, len(blocks))
                     if blocks[j].get("parser_label") == "caption" and blocks[j].get("parent_ref") == block.get("source_ref")]
            for j in ahead:
                taken.add(j)
                current["blocks"].append(blocks[j])
                current["lines"].append(blocks[j]["text"])
                current["lines"].append("")
                current["caption"] = " ".join(blocks[j]["text"].split())
            previous = blocks[index - 1] if index else None
            if not ahead and previous is not None and previous.get("parser_label") == "caption" and previous.get("text"):
                current["caption"] = " ".join(previous["text"].split())
            rows, _ = _table_lines(table, page)
            for line, row_page in rows:
                mark(row_page)
                current["lines"].append(line)
            current["lines"].append("")
            continue
        if block.get("text"):
            line, page = _paged_text(block, page)
            current["lines"].append(line)
            current["lines"].append("")
    close()
    return out
