"""Tests for docket.documents.parsing.docling_wrapper.DoclingParser.

No Ollama/GPU dependency here -- everything runs locally through Docling's
own models, so nothing in this file needs the ``integration`` marker. The
real-file smoke test is slower (Docling loads layout/OCR/table models on
first use, ~seconds) but still fully local and deterministic.
"""

from __future__ import annotations

import re
import types
from pathlib import Path

import pytest

from docket.documents.parsing.docling_wrapper import DoclingParser, ParseError, ParsedDocument

REPO_ROOT = Path(__file__).resolve().parents[4]
DOCS_DIR = REPO_ROOT / "docs" / "product"
SAMPLE_DOCX = DOCS_DIR / "01_Work_Intelligence_PRD_v1.0.docx"


@pytest.fixture(scope="module")
def parser() -> DoclingParser:
    # Constructed once per test module: Docling loads its models on
    # DocumentConverter() construction, which is expensive the first time
    # (see archive/spike/RESULTS.md's first-call-latency finding).
    return DoclingParser()


def test_pdf_page_queue_is_bounded(parser: DoclingParser) -> None:
    from docling.datamodel.base_models import InputFormat

    from docket.documents.parsing.docling_wrapper import PDF_PAGE_QUEUE

    options = parser._converter.format_to_options[InputFormat.PDF].pipeline_options
    assert options.queue_max_size == PDF_PAGE_QUEUE <= 16


def test_parse_directory_raises_parse_error_not_raw_docling_exception(
    parser: DoclingParser, tmp_path: Path
) -> None:
    fake_docx_dir = tmp_path / "not_really_a_file.docx"
    fake_docx_dir.mkdir()

    with pytest.raises(ParseError) as exc_info:
        parser.parse("src-directory", fake_docx_dir)

    err = exc_info.value
    assert err.source_id == "src-directory"
    assert err.path == fake_docx_dir
    assert isinstance(err.cause, Exception)
    assert not isinstance(err.cause, ParseError)
    assert "src-directory" in str(err)
    assert str(fake_docx_dir) in str(err)


def test_parse_corrupt_file_with_misleading_extension_raises_parse_error(
    parser: DoclingParser, tmp_path: Path
) -> None:
    fake_docx = tmp_path / "fake.docx"
    fake_docx.write_text("this is plain text, not a real .docx file")

    with pytest.raises(ParseError) as exc_info:
        parser.parse("src-corrupt", fake_docx)

    err = exc_info.value
    assert err.source_id == "src-corrupt"
    assert err.path == fake_docx
    assert isinstance(err.cause, Exception)


def test_parse_nonexistent_file_raises_parse_error(
    parser: DoclingParser, tmp_path: Path
) -> None:
    missing = tmp_path / "does_not_exist.docx"

    with pytest.raises(ParseError) as exc_info:
        parser.parse("src-missing", missing)

    assert exc_info.value.source_id == "src-missing"
    assert exc_info.value.path == missing


@pytest.mark.skipif(not SAMPLE_DOCX.exists(), reason="sample docx not present in docs/product/")
def test_parse_real_docx_smoke_test(parser: DoclingParser) -> None:
    result = parser.parse("src-real", SAMPLE_DOCX)

    assert isinstance(result, ParsedDocument)
    assert result.source_path == SAMPLE_DOCX
    assert result.parser_name == "docling"
    assert result.parser_version  # non-empty, introspected from installed docling
    assert len(result.text) > 0
    # Proves unescape_markdown actually ran: a real design doc full of
    # snake_case identifiers should contain no leftover CommonMark escapes.
    assert "\\_" not in result.text


def test_formula_provenance_preserves_coordinates_without_ocr_text():
    from types import SimpleNamespace as NS
    from docket.documents.parsing.docling_wrapper import _formula_regions
    document = NS(texts=[NS(label="formula", self_ref="#/texts/2", text="invented equation",
                           prov=[NS(page_no=3, bbox=NS(l=1, t=2, r=10, b=20, coord_origin="TOPLEFT"))])],
                  pages={3: NS(size=NS(width=600, height=800))})
    (region,) = _formula_regions(document)
    assert region["page_no"] == 3 and region["item_ref"] == "#/texts/2"
    assert region["bbox"] == {"l": 1, "t": 2, "r": 10, "b": 20}
    assert region["coordinate_origin"] == "TOPLEFT"
    assert region["page_width"] == 600
    assert "invented" not in str(region)


# ---------------------------------------------------------------------------
# Page markers (<!--PAGE:N-->) -- provenance for the visual retrieval
# checkpoint. Same fake `document.texts`/`.prov` mocking style as the
# formula-region test above, since `_insert_page_markers` reads the exact
# same field (`item.prov[0].page_no`) that `_formula_regions` reads.
# ---------------------------------------------------------------------------


def _text_item(text: str, page_no: int):
    from types import SimpleNamespace as NS
    return NS(text=text, prov=[NS(page_no=page_no)])


def test_insert_page_markers_at_genuine_transitions_only():
    from docket.documents.parsing.docling_wrapper import _insert_page_markers
    from types import SimpleNamespace as NS

    # Every anchor text is >= _MIN_ANCHOR_LEN (32 chars) -- short strings are
    # deliberately skipped as untrustworthy anchors (see _MIN_ANCHOR_LEN's
    # docstring), so a real transition-marking test has to use realistic,
    # sentence-length text, not short placeholders.
    markdown = (
        "Intro paragraph opening the whole first page.\n\n"
        "Still page one, a second paragraph here.\n\n"
        "First paragraph starting the second page.\n\n"
        "Still page two, a second paragraph here.\n\n"
        "First paragraph starting the third page.\n"
    )
    document = NS(texts=[
        _text_item("Intro paragraph opening the whole first page.", 1),
        _text_item("Still page one, a second paragraph here.", 1),
        _text_item("First paragraph starting the second page.", 2),
        _text_item("Still page two, a second paragraph here.", 2),
        _text_item("First paragraph starting the third page.", 3),
    ])

    annotated = _insert_page_markers(markdown, document)

    assert annotated.count("<!--PAGE:1-->") == 1
    assert annotated.count("<!--PAGE:2-->") == 1
    assert annotated.count("<!--PAGE:3-->") == 1
    # Marker order in the string matches document/page order.
    assert (
        annotated.index("<!--PAGE:1-->")
        < annotated.index("<!--PAGE:2-->")
        < annotated.index("<!--PAGE:3-->")
    )
    # Markers sit immediately before the matched text, not scattered.
    assert "<!--PAGE:2-->First paragraph starting the second page." in annotated
    assert "<!--PAGE:3-->First paragraph starting the third page." in annotated
    # Stripping markers reproduces the original markdown exactly.
    assert re.sub(r"<!--PAGE:\d+-->", "", annotated) == markdown


def test_insert_page_markers_skips_unmatched_items_without_error():
    from docket.documents.parsing.docling_wrapper import _insert_page_markers
    from types import SimpleNamespace as NS

    markdown = "Only this sentence survived the exporter.\n"
    document = NS(texts=[
        # A table/formula/image item whose text never appears verbatim in
        # the exported markdown -- must be silently skipped, not raise.
        _text_item("| a | b |\n| - | - |", 1),
        _text_item("Only this sentence survived the exporter.", 2),
    ])

    annotated = _insert_page_markers(markdown, document)

    # The unmatched item is skipped; the matched one still gets its marker
    # (this is the very first successful match, so it always gets one).
    assert annotated == "<!--PAGE:2-->Only this sentence survived the exporter.\n"


def test_insert_page_markers_never_goes_backwards():
    from docket.documents.parsing.docling_wrapper import _insert_page_markers
    from types import SimpleNamespace as NS

    markdown = (
        "First sentence appearing here on page five.\n\n"
        "Then an out-of-order item appears right here.\n"
    )
    document = NS(texts=[
        _text_item("First sentence appearing here on page five.", 5),
        # Docling/layout quirk: a later item claims an earlier page number.
        _text_item("Then an out-of-order item appears right here.", 2),
    ])

    annotated = _insert_page_markers(markdown, document)

    assert annotated.count("<!--PAGE:") == 1
    assert "<!--PAGE:5-->First sentence appearing here on page five." in annotated
    assert "<!--PAGE:2-->" not in annotated


def test_insert_page_markers_no_duplicate_marker_within_same_page():
    from docket.documents.parsing.docling_wrapper import _insert_page_markers
    from types import SimpleNamespace as NS

    markdown = (
        "Sentence A appears first in this short test.\n\n"
        "Sentence B appears second in this short test.\n\n"
        "Sentence C appears third in this short test.\n"
    )
    document = NS(texts=[
        _text_item("Sentence A appears first in this short test.", 1),
        _text_item("Sentence B appears second in this short test.", 1),
        _text_item("Sentence C appears third in this short test.", 1),
    ])

    annotated = _insert_page_markers(markdown, document)

    assert annotated.count("<!--PAGE:1-->") == 1
    assert annotated.startswith("<!--PAGE:1-->Sentence A appears first in this short test.")


def test_insert_page_markers_repeated_text_matches_forward_only():
    from docket.documents.parsing.docling_wrapper import _insert_page_markers
    from types import SimpleNamespace as NS

    # The running header appears twice -- once per page -- and must not both
    # collapse onto the first occurrence.
    header = "Running Header For This Whole Chapter"
    markdown = (
        f"{header}\n\n"
        "Body text that only appears on page one.\n\n"
        f"{header}\n\n"
        "Body text that only appears on page two.\n"
    )
    document = NS(texts=[
        _text_item(header, 1),
        _text_item("Body text that only appears on page one.", 1),
        _text_item(header, 2),
        _text_item("Body text that only appears on page two.", 2),
    ])

    annotated = _insert_page_markers(markdown, document)

    assert annotated.count("<!--PAGE:1-->") == 1
    assert annotated.count("<!--PAGE:2-->") == 1
    first_header_idx = annotated.index(header)
    marker2_idx = annotated.index("<!--PAGE:2-->")
    second_header_idx = annotated.index(header, first_header_idx + 1)
    # The page-2 marker precedes the *second* header, not the first.
    assert marker2_idx < second_header_idx
    assert marker2_idx > first_header_idx


# ---------------------------------------------------------------------------
# Page images (ParsedDocument.page_images) -- visual retrieval checkpoint 2.
# ---------------------------------------------------------------------------


def test_page_images_extracts_png_bytes_and_skips_pages_without_image():
    from types import SimpleNamespace as NS
    from PIL import Image
    from docket.documents.parsing.docling_wrapper import _page_images

    tiny_image = Image.new("RGB", (4, 4))
    document = NS(
        pages={
            1: NS(image=NS(pil_image=tiny_image)),
            2: NS(image=None),  # generation failed for this page -- must be skipped
        }
    )

    images = _page_images(document)

    assert set(images.keys()) == {1}
    assert isinstance(images[1], bytes)
    assert len(images[1]) > 0
    # A real PNG, not just arbitrary bytes.
    assert images[1].startswith(b"\x89PNG\r\n\x1a\n")


def test_page_images_empty_when_no_pages_have_images():
    from types import SimpleNamespace as NS
    from docket.documents.parsing.docling_wrapper import _page_images

    document = NS(pages={1: NS(image=None), 2: NS(image=None)})
    assert _page_images(document) == {}


def test_page_images_missing_pages_attribute_returns_empty():
    from types import SimpleNamespace as NS
    from docket.documents.parsing.docling_wrapper import _page_images

    document = NS()
    assert _page_images(document) == {}


def test_parsed_document_page_images_end_to_end_via_fake_converter(tmp_path):
    """Exercises `DoclingParser.parse()` end to end (same fake-converter
    technique as `test_parsed_document_text_has_no_markers_fake_docling_result`
    below), confirming `ParsedDocument.page_images` is populated from
    `document.pages[n].image.pil_image` and pages with `image=None` are
    skipped, not errored."""
    from types import SimpleNamespace as NS
    from PIL import Image
    from docket.documents.parsing import docling_wrapper as dw

    tiny_image = Image.new("RGB", (4, 4))
    document = NS(
        texts=[],
        pages={
            1: NS(image=NS(pil_image=tiny_image)),
            2: NS(image=None),
        },
    )
    document.export_to_markdown = lambda: "Some page text.\n"
    fake_result = NS(document=document)

    parser = object.__new__(dw.DoclingParser)
    parser._converter = NS(convert=lambda path: fake_result)
    parser._parser_name = "docling"
    parser._parser_version = "test-version"

    fake_path = tmp_path / "fake.pdf"
    fake_path.write_text("%PDF-1.4 irrelevant")
    result = parser.parse("src-fake", fake_path)

    assert set(result.page_images.keys()) == {1}
    assert result.page_images[1].startswith(b"\x89PNG\r\n\x1a\n")


def test_parsed_document_text_has_no_markers_fake_docling_result(monkeypatch, tmp_path):
    """Exercises `DoclingParser.parse()` end to end with a faked converter
    result (no real Docling model load), confirming `ParsedDocument.text`
    stays marker-free while `text_with_page_markers` carries them."""
    from types import SimpleNamespace as NS
    from docket.documents.parsing import docling_wrapper as dw

    document = NS(texts=[
        _text_item("Page one sentence that is long enough now.", 1),
        _text_item("Page two sentence that is long enough now.", 2),
    ], pages={})

    def fake_export_to_markdown():
        return "Page one sentence that is long enough now.\n\nPage two sentence that is long enough now.\n"

    document.export_to_markdown = fake_export_to_markdown
    fake_result = NS(document=document)

    parser = object.__new__(dw.DoclingParser)
    parser._converter = NS(convert=lambda path: fake_result)
    parser._parser_name = "docling"
    parser._parser_version = "test-version"

    fake_path = tmp_path / "fake.pdf"
    fake_path.write_text("%PDF-1.4 irrelevant")
    result = parser.parse("src-fake", fake_path)

    assert "<!--PAGE:" not in result.text
    assert result.text_with_page_markers is not None
    assert "<!--PAGE:2-->" in result.text_with_page_markers
    assert "<!--PAGE:" not in result.text_with_page_markers.replace(
        "<!--PAGE:2-->", ""
    ).replace("<!--PAGE:1-->", "")


# --- Step 1b-D: optional OCR skip for PDFs with a text layer ---------------


def _text_pdf(path, text="The quick brown fox jumps over the lazy dog. " * 3):
    body = f"BT /F1 12 Tf 50 700 Td ({text}) Tj ET".encode()
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(body) + body + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    path.write_bytes(out)


def test_pdf_has_text_layer(tmp_path):
    from docket.documents.parsing.docling_wrapper import pdf_has_text_layer

    good = tmp_path / "t.pdf"
    _text_pdf(good)
    assert pdf_has_text_layer(good) is True
    empty = tmp_path / "e.pdf"
    _text_pdf(empty, text="")
    assert pdf_has_text_layer(empty) is False
    assert pdf_has_text_layer(tmp_path / "missing.pdf") is False
    (tmp_path / "junk.pdf").write_bytes(b"not a pdf")
    assert pdf_has_text_layer(tmp_path / "junk.pdf") is False


def test_skip_ocr_flag_selects_no_ocr_converter(tmp_path):
    import types

    import docket.documents.parsing.docling_wrapper as dw

    text_pdf, other_pdf = tmp_path / "t.pdf", tmp_path / "e.pdf"
    _text_pdf(text_pdf)
    _text_pdf(other_pdf, text="")
    used = []

    class _Doc:
        pages = {}
        texts = []

        def export_to_markdown(self):
            return "hello"

    def conv(name):
        return types.SimpleNamespace(
            convert=lambda p, **kw: (used.append((name, p.rsplit("/", 1)[1])), types.SimpleNamespace(document=_Doc()))[1]
        )

    parser = object.__new__(dw.DoclingParser)
    parser._converter = conv("ocr")
    parser._converter_no_ocr = None
    parser._build_converter = lambda do_ocr: conv("noocr" if not do_ocr else "ocr")
    parser._parser_name, parser._parser_version = "docling", "x"
    parser._skip_ocr_with_text_layer = True
    parser.parse("s", text_pdf)
    parser.parse("s", other_pdf)
    assert used == [("noocr", "t.pdf"), ("ocr", "e.pdf")]
    parser._skip_ocr_with_text_layer = False
    parser.parse("s", text_pdf)
    assert used[-1] == ("ocr", "t.pdf")


def _paged_document():
    """A real DoclingDocument: short heading and line on page 1, a table alone on
    page 2, only short lines on page 3, prose on page 5 (page 4 has nothing)."""
    from docling_core.types.doc import (
        BoundingBox, DocItemLabel, DoclingDocument, ProvenanceItem, Size, TableCell, TableData,
    )

    document = DoclingDocument(name="paged")
    for number in range(1, 6):
        document.add_page(page_no=number, size=Size(width=612, height=792))

    def at(page, length=1):
        return ProvenanceItem(page_no=page, bbox=BoundingBox(l=0, t=0, r=1, b=1), charspan=(0, length))

    document.add_heading(text="Parts", level=1, prov=at(1))
    document.add_text(label=DocItemLabel.PARAGRAPH, text="Stock: 4", prov=at(1))
    rows = [["Part", "Stock"], ["FV-4088", "36"]]
    cells = [
        TableCell(text=value, start_row_offset_idx=r, end_row_offset_idx=r + 1,
                  start_col_offset_idx=c, end_col_offset_idx=c + 1)
        for r, row in enumerate(rows) for c, value in enumerate(row)
    ]
    document.add_table(data=TableData(table_cells=cells, num_rows=2, num_cols=2), prov=at(2))
    document.add_heading(text="Vote", level=1, prov=at(3))
    document.add_text(label=DocItemLabel.PARAGRAPH, text="7 for, 2 against", prov=at(3))
    document.add_heading(text="Next", level=1, prov=at(5))
    document.add_text(label=DocItemLabel.PARAGRAPH, text="The next meeting is on 30 June.", prov=at(5))
    return document


def test_paged_markdown_records_the_page_of_first_page_text_tables_and_short_lines():
    from docket.core.config import settings
    from docket.documents.parsing.chunker import chunk_document
    from docket.documents.parsing.docling_wrapper import _paged_markdown
    from docket.documents.parsing.recipes import docling_recipe

    document = _paged_document()
    annotated = _paged_markdown(document)
    assert re.findall(r"<!--PAGE:(\d+)-->", annotated) == ["1", "2", "3", "5"]
    # Only markers are added: the words are those of the plain export.
    assert re.sub(r"<!--PAGE:\d+-->", " ", annotated).split() == document.export_to_markdown().split()

    _, chunks = chunk_document(annotated, docling_recipe(settings, "docling", "test"))
    pages = {word: (c.page_start, c.page_end) for word in ("Stock: 4", "FV-4088", "7 for", "30 June") for c in chunks if word in c.text}
    assert pages["Stock: 4"][0] == 1
    assert pages["FV-4088"][1] == 2
    assert pages["7 for"] == (3, 3)
    assert pages["30 June"] == (5, 5)


def test_paged_markdown_is_unavailable_without_page_information():
    from docket.documents.parsing.docling_wrapper import _paged_markdown

    assert _paged_markdown(types.SimpleNamespace(texts=[])) is None
    from docling_core.types.doc import DoclingDocument

    assert _paged_markdown(DoclingDocument(name="empty")) is None


def test_parse_uses_the_exporters_page_breaks(tmp_path):
    from docket.documents.parsing.docling_wrapper import DoclingParser

    pdf = tmp_path / "parts.pdf"
    pdf.write_bytes(b"%PDF-1.4\n")
    parser = object.__new__(DoclingParser)
    result = types.SimpleNamespace(document=_paged_document())
    parser._converter = types.SimpleNamespace(convert=lambda path, **_: result)
    parser._parser_name, parser._parser_version = "docling", "test"
    parser._generate_page_images = False

    marked = parser.parse("s", pdf).text_with_page_markers
    # Nothing here is long enough to anchor by text, and one page is only a table.
    assert re.findall(r"<!--PAGE:(\d+)-->", marked) == ["1", "2", "3", "5"]


def test_paged_markdown_marks_where_a_paragraph_runs_onto_the_next_page():
    from docling_core.types.doc import BoundingBox, DocItemLabel, DoclingDocument, ProvenanceItem, Size

    from docket.core.config import settings
    from docket.documents.parsing.chunker import chunk_document
    from docket.documents.parsing.docling_wrapper import _paged_markdown
    from docket.documents.parsing.recipes import docling_recipe

    first = "Each Party will notify the other of its members. "
    second = "The committee meets quarterly and decides by consensus."
    document = DoclingDocument(name="span")
    for number in (1, 2):
        document.add_page(page_no=number, size=Size(width=612, height=792))
    box = BoundingBox(l=0, t=0, r=1, b=1)
    item = document.add_text(label=DocItemLabel.PARAGRAPH, text=first + second,
                             prov=ProvenanceItem(page_no=1, bbox=box, charspan=(0, len(first) - 1)))
    item.prov.append(ProvenanceItem(page_no=2, bbox=box, charspan=(len(first), len(first + second))))

    annotated = _paged_markdown(document)
    assert f"members. <!--PAGE:2-->The committee" in annotated
    _, chunks = chunk_document(annotated, docling_recipe(settings, "docling", "test"))
    assert [(c.text, c.page_start, c.page_end) for c in chunks] == [(first + second, 1, 2)]
