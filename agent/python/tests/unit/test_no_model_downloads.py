"""Local first: with model files absent nothing is fetched, and the failure says what to do.

Parsing runs in a child process with every outbound socket refused and recorded, so a swallowed download attempt
still fails the test. "OCR model absent" is made by telling RapidOCR its file is not there.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from docket.documents.parsing import offline

SRC = Path(__file__).resolve().parents[2] / "src"
TEXT_PDF = Path(__file__).resolve().parents[1] / "fixtures" / "pdf_totals" / "totals.pdf"

CHILD = """
import json, socket, sys
attempts = []
def refuse(*a, **k):
    attempts.append(repr(a[:2]))
    raise OSError("network disabled by the test")
socket.socket.connect = socket.socket.connect_ex = socket.getaddrinfo = socket.create_connection = refuse
from docket.documents.parsing.docling_wrapper import DoclingParser, ParseError
ocr_absent, files = sys.argv[1] == "1", sys.argv[2:]
if ocr_absent:
    from rapidocr.utils.download_file import DownloadFile
    DownloadFile._should_skip_download = classmethod(lambda cls, *a: False)
parser = DoclingParser(generate_page_images=False)
results = []
for name in files:
    try:
        results.append({"ok": parser.parse("s", name).text})
    except ParseError as exc:
        results.append({"error": str(exc.cause)})
from docket.documents.parsing.tokens import load_token_counter
print("RESULT" + json.dumps({"files": results, "attempts": attempts,
                             "tokenizer": load_token_counter("example/not-on-disk").name}))
"""


def run_child(files, *, ocr_absent=False, **env):
    environment = {k: v for k, v in os.environ.items() if k not in ("HF_HUB_OFFLINE", "DOCLING_ARTIFACTS_PATH")}
    environment.update(PYTHONPATH=str(SRC), **env)
    done = subprocess.run([sys.executable, "-c", CHILD, "1" if ocr_absent else "0", *map(str, files)],
                          env=environment, capture_output=True, text=True, timeout=600, check=False)
    lines = [line for line in done.stdout.splitlines() if line.startswith("RESULT")]
    assert lines, done.stderr[-3000:]
    return json.loads(lines[0][len("RESULT"):])


def require_layout_models():
    hub = Path(os.environ.get("HF_HOME") or Path.home() / ".cache" / "huggingface") / "hub"
    if not list(hub.glob("models--docling-project--docling-layout-heron")):
        pytest.skip("the PDF layout models are not on this computer")


@pytest.fixture
def scanned_pdf(tmp_path):
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (1240, 1754), "white")
    ImageDraw.Draw(image).text((100, 150), "The warranty lasts 24 months.", fill="black")
    path = tmp_path / "scanned.pdf"
    image.save(path, resolution=150)
    return path


def test_without_any_models_nothing_is_fetched(tmp_path, scanned_pdf):
    out = run_child([TEXT_PDF, scanned_pdf], ocr_absent=True, HF_HOME=str(tmp_path / "no-models"))
    assert out["attempts"] == []
    assert out["files"] == [{"error": offline.MODELS_MISSING}, {"error": offline.OCR_MISSING}]
    assert out["tokenizer"].startswith("heuristic")


def test_without_ocr_models_text_pdfs_are_read_and_scans_say_why(scanned_pdf):
    require_layout_models()
    out = run_child([scanned_pdf, TEXT_PDF, scanned_pdf], ocr_absent=True)
    assert out["attempts"] == []
    first, text, again = out["files"]
    assert first == again == {"error": offline.OCR_MISSING}
    assert "Alder Works" in text["ok"]


def test_messages_survive_the_stored_reason_wording():
    from docket.documents.ingestion.importer import failure_message

    for message in (offline.OCR_MISSING, offline.MODELS_MISSING):
        assert failure_message(message, "a.pdf") == message


def test_a_short_or_pictured_page_is_judged_for_ocr(scanned_pdf):
    assert offline.readable_without_ocr(TEXT_PDF)
    assert not offline.readable_without_ocr(scanned_pdf)
    assert not offline.readable_without_ocr(scanned_pdf.with_suffix(".png"))


def test_other_failures_are_left_alone():
    assert offline.missing_models(ValueError("boom")) is None
    wrapped = RuntimeError("conversion failed")
    wrapped.__cause__ = offline.OcrModelsMissing()
    assert offline.missing_models(wrapped) is wrapped.__cause__
