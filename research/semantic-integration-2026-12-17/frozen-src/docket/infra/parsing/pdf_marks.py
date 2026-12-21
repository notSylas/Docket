"""Visual marks on a PDF page that the text layer does not carry: text crossed out on the page.

A struck figure ("$112" next to "$137") extracts as plain text, so the page's own correction is lost. This reads the
page's drawing objects with pypdfium2 (already installed through Docling) and reports a run of text as struck only when
a thin horizontal line (a filled hairline rectangle or a stroked line), or a StrikeOut annotation, crosses the middle
of the run's characters over most of its width and does not extend past the run. Table borders (at row edges, long),
underlines (below the baseline) and rules far from the text never qualify.

The mark states only what is visible ("crossed out on the page"). Nothing here removes text or says what the
crossing-out means (amended, superseded, void).
"""

from __future__ import annotations

import logging
import statistics
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

MARK_NOTE = "[crossed out on the page]"

_MAX_LINE_THICKNESS = 1.5  # points; a rule, not a filled box
_MIN_LINE_WIDTH = 2.0
_BAND = (0.2, 0.8)  # a strike's centre lies in this share of the character box height, measured from its bottom
_MIN_COVER = 0.8  # share of the run's characters (by width) the line must cover
_EXTENT_SLACK = 0.6  # the line may overshoot the run by this many average character widths
_PDFIUM_STRIKEOUT = 12  # FPDF_ANNOT_STRIKEOUT


@dataclass(frozen=True)
class StruckRun:
    text: str
    bbox: tuple[float, float, float, float]  # page points, origin bottom-left: left, bottom, right, top
    page: int  # 1-based
    evidence: str  # "path" | "annotation"
    mark: str = "strikethrough"
    char_start: int = 0  # index of the run in the page's text layer


@dataclass
class _Char:
    index: int
    ch: str
    box: tuple[float, float, float, float]


def _lines(page) -> list[tuple[float, float, float, float]]:
    """Thin horizontal path objects as (left, bottom, right, top)."""
    import pypdfium2.raw as raw

    found = []
    for obj in page.get_objects():
        if obj.type != raw.FPDF_PAGEOBJ_PATH:
            continue
        left, bottom, right, top = obj.get_bounds()
        if top - bottom <= _MAX_LINE_THICKNESS and right - left >= _MIN_LINE_WIDTH:
            found.append((left, bottom, right, top))
    return found


def _page_chars(textpage) -> list[_Char]:
    chars = []
    for i in range(textpage.count_chars()):
        ch = textpage.get_text_range(i, 1)
        if not ch or ch.isspace():
            continue
        left, bottom, right, top = textpage.get_charbox(i)
        if right - left <= 0 or top - bottom <= 0:
            continue
        chars.append(_Char(i, ch, (left, bottom, right, top)))
    return chars


def _row_groups(chars: list[_Char]) -> list[list[_Char]]:
    """Characters in reading order grouped by text line (same baseline, within a few points)."""
    rows: list[list[_Char]] = []
    for c in sorted(chars, key=lambda c: c.index):
        if rows:
            last = max(rows[-1], key=lambda x: x.box[3] - x.box[1])  # the tallest glyph stands for the line
            height = last.box[3] - last.box[1]
            same_line = last.box[1] - 0.6 * height < (c.box[1] + c.box[3]) / 2 < last.box[3] + 0.6 * height
            if same_line and c.box[0] > rows[-1][-1].box[0] - 1:
                rows[-1].append(c)
                continue
        rows.append([c])
    return rows


def _covered(line, c: _Char, ref: tuple[float, float]) -> bool:
    """`ref` is the row's typical (bottom, height): a hyphen's own box is a hairline and says nothing about the band."""
    lx0, ly0, lx1, ly1 = line
    cx0, _, cx1, _ = c.box
    cy0, height = ref
    centre = (ly0 + ly1) / 2
    if not (cy0 + _BAND[0] * height <= centre <= cy0 + _BAND[1] * height):
        return False
    overlap = min(lx1, cx1) - max(lx0, cx0)
    return overlap >= 0.6 * (cx1 - cx0)


_MIN_RELATIVE_HEIGHT = 0.7  # glyph height relative to the row's typical glyph


def _runs_from_line(line, row: list[_Char], page_no: int, textpage) -> list[StruckRun]:
    ref = (statistics.median(c.box[1] for c in row), statistics.median(c.box[3] - c.box[1] for c in row))
    hit = [i for i, c in enumerate(row) if _covered(line, c, ref)]
    if not hit:
        return []
    runs: list[StruckRun] = []
    # Contiguous characters under this one line; characters only touched at the ends of the line are not a run.
    groups: list[list[int]] = [[hit[0]]]
    for i in hit[1:]:
        if i == groups[-1][-1] + 1:
            groups[-1].append(i)
        else:
            groups.append([i])
    for g in groups:
        cs = [row[i] for i in g]
        left = min(c.box[0] for c in cs)
        right = max(c.box[2] for c in cs)
        width = sum(c.box[2] - c.box[0] for c in cs)
        if len(cs) < 2 and cs[0].ch.isalpha():
            continue
        tallest = max(c.box[3] - c.box[1] for c in row)
        if all(c.box[3] - c.box[1] < _MIN_RELATIVE_HEIGHT * tallest for c in cs):
            continue  # a superscript or subscript (a footnote mark under an underline) is not struck text
        if not any(c.ch.isalnum() for c in cs):
            continue  # punctuation only (a typed rule such as '----') is not struck text
        # A strike spans its text: the line may not run on past the run (a border or a ruled row does).
        average = width / len(cs)
        if line[0] < left - _EXTENT_SLACK * average - 1.0 or line[2] > right + _EXTENT_SLACK * average + 1.0:
            continue
        if min(line[2], right) - max(line[0], left) < _MIN_COVER * (right - left):
            continue
        start, end = cs[0].index, cs[-1].index
        text = textpage.get_text_range(start, end - start + 1).replace("\r\n", " ").replace("\n", " ").strip()
        if not text:
            continue
        runs.append(
            StruckRun(
                text=text,
                bbox=(left, min(c.box[1] for c in cs), right, max(c.box[3] for c in cs)),
                page=page_no,
                evidence="path",
                char_start=start,
            )
        )
    return runs


def _annotation_runs(page, chars: list[_Char], page_no: int, textpage) -> list[StruckRun]:
    import pypdfium2.raw as raw

    runs: list[StruckRun] = []
    for k in range(raw.FPDFPage_GetAnnotCount(page)):
        annot = raw.FPDFPage_GetAnnot(page, k)
        try:
            if raw.FPDFAnnot_GetSubtype(annot) != _PDFIUM_STRIKEOUT:
                continue
            rect = raw.FS_RECTF()
            if not raw.FPDFAnnot_GetRect(annot, rect):
                continue
            cs = [
                c
                for c in chars
                if rect.left <= (c.box[0] + c.box[2]) / 2 <= rect.right and rect.bottom <= (c.box[1] + c.box[3]) / 2 <= rect.top
            ]
            if not cs:
                continue
            start, end = cs[0].index, cs[-1].index
            text = textpage.get_text_range(start, end - start + 1).replace("\r\n", " ").replace("\n", " ").strip()
            runs.append(
                StruckRun(
                    text=text,
                    bbox=(min(c.box[0] for c in cs), min(c.box[1] for c in cs), max(c.box[2] for c in cs), max(c.box[3] for c in cs)),
                    page=page_no,
                    evidence="annotation",
                    char_start=start,
                )
            )
        finally:
            raw.FPDFPage_CloseAnnot(annot)
    return runs


def struck_runs_on_page(page, page_no: int) -> list[StruckRun]:
    textpage = page.get_textpage()
    try:
        chars = _page_chars(textpage)
        runs = _annotation_runs(page, chars, page_no, textpage)
        lines = _lines(page)
        if lines and chars:
            rows = _row_groups(chars)
            for line in lines:
                for row in rows:
                    top = max(c.box[3] for c in row)
                    bottom = min(c.box[1] for c in row)
                    if line[1] > top or line[3] < bottom:
                        continue
                    runs.extend(_runs_from_line(line, row, page_no, textpage))
        seen: set[tuple] = set()
        unique = []
        for r in sorted(runs, key=lambda r: (r.char_start, r.evidence)):
            key = (r.text, r.char_start)
            if key not in seen:
                seen.add(key)
                unique.append(r)
        return unique
    finally:
        textpage.close()


def detect_struck_runs(path: Path | str, max_pages: int = 0) -> list[StruckRun]:
    """Struck runs on every page (1-based page numbers). Returns [] when pypdfium2 or the file cannot be read."""
    try:
        import pypdfium2 as pdfium
    except ImportError:  # pragma: no cover - environment dependent
        return []
    try:
        pdf = pdfium.PdfDocument(str(path))
    except Exception:  # noqa: BLE001
        logger.warning("pdf marks: cannot open %s", path)
        return []
    out: list[StruckRun] = []
    try:
        n = len(pdf)
        if max_pages and max_pages > 0:
            n = min(n, max_pages)
        for i in range(n):
            page = pdf[i]
            try:
                out.extend(struck_runs_on_page(page, i + 1))
            except Exception:  # noqa: BLE001 - a page that cannot be read adds no marks
                logger.warning("pdf marks: page %d of %s unreadable", i + 1, path)
            finally:
                page.close()
    finally:
        pdf.close()
    return out


def _centre(bbox) -> tuple[float, float]:
    return (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2


def _inside(point, box, tolerance: float = 1.0) -> bool:
    return box[0] - tolerance <= point[0] <= box[2] + tolerance and box[1] - tolerance <= point[1] <= box[3] + tolerance


def _annotate(text: str, runs: list[StruckRun]) -> str:
    """Add the note after each struck run's text. The original characters stay; an ambiguous repeat is left alone."""
    result = text
    for token in sorted({r.text for r in runs}, key=len, reverse=True):
        struck = sum(1 for r in runs if r.text == token)
        found = result.count(token)
        if found == 0 or (found > 1 and struck < found):
            continue  # absent, or some repeats struck and some not: no way to tell which
        result = result.replace(token, f"{token} {MARK_NOTE}")
    return result


def annotate_docling_document(document, path: Path | str, max_pages: int = 0) -> dict[str, int]:
    """Add "[crossed out on the page]" after struck runs in the text items and table cells of a Docling document.

    Additive only. Counts are returned for logging. Docling boxes are page points; table cells are top-left origin.
    """
    runs = detect_struck_runs(path, max_pages)
    if not runs:
        return {"struck_runs": 0, "items_marked": 0}
    by_page: dict[int, list[StruckRun]] = {}
    for r in runs:
        by_page.setdefault(r.page, []).append(r)
    marked = 0

    def page_height(page_no: int) -> float | None:
        page = document.pages.get(page_no)
        return page.size.height if page is not None else None

    def apply(container, page_no: int, box_bl, setter, text: str) -> None:
        nonlocal marked
        inside = [r for r in by_page.get(page_no, []) if _inside(_centre(r.bbox), box_bl)]
        if not inside or MARK_NOTE in text:
            return
        new = _annotate(text, inside)
        if new != text:
            setter(new)
            marked += 1

    for item in getattr(document, "texts", []):
        prov = item.prov[0] if item.prov else None
        if prov is None or not getattr(item, "text", None):
            continue
        height = page_height(prov.page_no)
        if height is None:
            continue
        b = prov.bbox.to_bottom_left_origin(height)
        apply(item, prov.page_no, (b.l, b.b, b.r, b.t), lambda v, item=item: setattr(item, "text", v), item.text)
    for table in getattr(document, "tables", []):
        prov = table.prov[0] if table.prov else None
        if prov is None:
            continue
        height = page_height(prov.page_no)
        if height is None:
            continue
        for cell in table.data.table_cells:
            if not cell.text or cell.bbox is None:
                continue
            b = cell.bbox.to_bottom_left_origin(height)
            apply(cell, prov.page_no, (b.l, b.b, b.r, b.t), lambda v, cell=cell: setattr(cell, "text", v), cell.text)
    return {"struck_runs": len(runs), "items_marked": marked}
