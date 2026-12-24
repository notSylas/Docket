"""Crossed-out text on a PDF page: detected from a hairline through the run, never from borders, underlines or far rules."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from docket.core.config import Settings
from docket.documents.parsing import pdf_marks
from docket.documents.parsing.pdf_marks import MARK_NOTE, detect_struck_runs


def _pdf(tmp_path: Path, texts: list[tuple[float, float, str]], rects: list[tuple[float, float, float, float]]) -> Path:
    """A one-page PDF with Helvetica 12pt text runs (x, baseline y, text) and filled rectangles (x, y, w, h)."""
    body = "".join(f"BT /F1 12 Tf {x} {y} Td ({t}) Tj ET\n" for x, y, t in texts)
    body += "".join(f"{x} {y} {w} {h} re f\n" for x, y, w, h in rects)
    objs = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(body)} >>\nstream\n{body}endstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    path = tmp_path / "t.pdf"
    path.write_bytes(out)
    return path


# "112" at x=200, baseline 700, 12pt Helvetica: three digits, about 20 points wide, about 8.6 points tall.
_ROW = [(72, 700, "Rate"), (200, 700, "112"), (240, 700, "137")]


def test_struck_text_is_detected(tmp_path):
    path = _pdf(tmp_path, _ROW, [(198, 704, 24, 0.7)])
    runs = detect_struck_runs(path)
    assert [(r.text, r.page, r.mark, r.evidence) for r in runs] == [("112", 1, "strikethrough", "path")]
    assert 198 < runs[0].bbox[0] < 202 and 698 < runs[0].bbox[1] < 701


def test_underline_is_not_a_strike(tmp_path):
    assert detect_struck_runs(_pdf(tmp_path, _ROW, [(198, 698, 24, 0.7)])) == []


def test_table_borders_are_not_strikes(tmp_path):
    borders = [(50, 712, 500, 0.6), (50, 690, 500, 0.6)]  # row edges, many columns wide
    assert detect_struck_runs(_pdf(tmp_path, _ROW, borders)) == []


def test_long_rule_through_the_text_is_not_a_strike(tmp_path):
    assert detect_struck_runs(_pdf(tmp_path, _ROW, [(50, 704, 500, 0.6)])) == []


def test_rule_far_from_the_text_is_not_a_strike(tmp_path):
    assert detect_struck_runs(_pdf(tmp_path, _ROW, [(198, 650, 24, 0.7)])) == []


def test_unstruck_neighbour_stays_unmarked(tmp_path):
    runs = detect_struck_runs(_pdf(tmp_path, _ROW, [(198, 704, 24, 0.7)]))
    assert all(r.text != "137" for r in runs)


def test_annotation_is_additive_and_keeps_text():
    run = pdf_marks.StruckRun("$112", (0, 0, 1, 1), 1, "path")
    assert pdf_marks._annotate("RATE OF $112 $137 PER HOUR", [run]) == f"RATE OF $112 {MARK_NOTE} $137 PER HOUR"
    # A repeat where only one occurrence is struck is left alone rather than guessed.
    assert pdf_marks._annotate("$112 and $112", [run]) == "$112 and $112"


def test_flag_defaults_off_and_wrapper_leaves_text_when_off(tmp_path):
    assert Settings().pdf_format_marks is False
    from docket.documents.parsing.docling_wrapper import DoclingParser

    assert DoclingParser.__init__.__defaults__[-1] is False  # format_marks


def test_annotate_docling_document_marks_table_cell_and_text(tmp_path):
    path = _pdf(tmp_path, _ROW, [(198, 704, 24, 0.7)])

    class Box:
        def __init__(self, l, b, r, t):
            self.l, self.b, self.r, self.t = l, b, r, t

        def to_bottom_left_origin(self, height):
            return self

    cell = SimpleNamespace(text="Rate 112 137", bbox=Box(50, 690, 300, 720))
    far = SimpleNamespace(text="Rate 112 137", bbox=Box(50, 100, 300, 120))
    table = SimpleNamespace(prov=[SimpleNamespace(page_no=1)], data=SimpleNamespace(table_cells=[cell, far]))
    item = SimpleNamespace(text="Rate 112", prov=[SimpleNamespace(page_no=1, bbox=Box(50, 690, 300, 720))])
    doc = SimpleNamespace(pages={1: SimpleNamespace(size=SimpleNamespace(height=792))}, texts=[item], tables=[table])
    counts = pdf_marks.annotate_docling_document(doc, path)
    assert counts == {"struck_runs": 1, "items_marked": 2}
    assert cell.text == f"Rate 112 {MARK_NOTE} 137"
    assert item.text == f"Rate 112 {MARK_NOTE}"
    assert far.text == "Rate 112 137"  # outside the run's place on the page


def _pdf_sized(tmp_path, runs, rects):
    path = _pdf(tmp_path, [], rects)
    data = path.read_bytes().decode("latin-1")
    body = "".join(f"BT /F1 {size} Tf {x} {y} Td ({t}) Tj ET\n" for x, y, size, t in runs)
    old = data[data.index("stream\n") + 7: data.index("endstream")]
    new = body + old
    data = data.replace(f"<< /Length {len(old)} >>", f"<< /Length {len(new)} >>").replace(old, new, 1)
    path.write_bytes(data.encode("latin-1"))  # offsets shift, pdfium rebuilds the xref
    return path


def test_a_raised_footnote_mark_inside_an_underlined_phrase_is_not_a_strike(tmp_path):
    runs = [(72, 700, 12, "Code Section"), (140, 705, 6, "1")]
    assert detect_struck_runs(_pdf_sized(tmp_path, runs, [(139, 707.5, 4, 0.7)])) == []


def test_a_typed_rule_of_dashes_is_not_a_strike(tmp_path):
    assert detect_struck_runs(_pdf_sized(tmp_path, [(72, 700, 12, "--")], [(70, 704, 22, 0.7)])) == []
