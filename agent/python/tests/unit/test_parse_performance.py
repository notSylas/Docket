"""Parse performance settings: thread count, and the skip-OCR option that used to be accepted and ignored."""

from __future__ import annotations

from pathlib import Path

import pytest

from docket.documents.parsing.docling_wrapper import DoclingParser, parse_threads

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "pdf_totals" / "totals.pdf"


def test_parse_threads_share_the_processors_between_workers():
    assert parse_threads(cpus=16, workers=1, override="") == 8
    assert parse_threads(cpus=16, workers=4, override="") == 4
    assert parse_threads(cpus=32, workers=4, override="") == 8
    assert parse_threads(cpus=2, workers=1, override="") == 4  # never below Docling's own default
    assert parse_threads(cpus=64, workers=1, override="") == 8  # the measured gain stops at 8


def test_parse_threads_override_and_bad_values():
    assert parse_threads(cpus=16, workers=1, override="12") == 12
    assert parse_threads(cpus=16, workers=1, override="0") == 8
    assert parse_threads(cpus=16, workers=1, override="many") == 8


@pytest.mark.skipif(not FIXTURE.exists(), reason="fixture missing")
def test_skip_ocr_option_is_used_and_gives_the_same_document():
    plain = DoclingParser(generate_page_images=False)
    skipping = DoclingParser(generate_page_images=False, skip_ocr_with_text_layer=True)
    assert skipping._converter_no_ocr is None
    a = plain.parse("s", FIXTURE)
    b = skipping.parse("s", str(FIXTURE))  # a plain string path works too
    assert skipping._converter_no_ocr is not None  # the PDF has a text layer: read without OCR
    assert plain._converter_no_ocr is None
    assert a.text == b.text and a.text_with_page_markers == b.text_with_page_markers
