"""Document analysis never downloads a model (local first).

Hugging Face is put offline in `docket/__init__.py`. RapidOCR ignores that variable and fetches a missing
checkpoint itself, so its one download request is refused here. Both cases end in a message saying what to do.
Nothing changes when the model files are present: no request is made then.
"""

from __future__ import annotations

from pathlib import Path

#: Shown per file (see `documents/ingestion/failure.py`), so: one line, short, no paths, and none of the
#: words that file rewrites as "damaged" ("cannot be read") or "empty".
OCR_MISSING = "Text recognition (OCR) models are not installed, so scanned pages are not supported. See README-INSTALL.md."
MODELS_MISSING = "PDF analysis models are not installed, so this file was not processed. See README-INSTALL.md."

#: Characters that make a page count as having its own text even if it also carries a picture.
_MIN_PAGE_CHARS = 40


class ModelsMissing(Exception):
    """A model needed for this file is not on this computer."""


class OcrModelsMissing(ModelsMissing):
    def __init__(self, message: str = OCR_MISSING):
        super().__init__(message)


def _refuse_download(cls, url, logger):
    raise OcrModelsMissing()


def block_rapidocr_downloads() -> None:
    """Make RapidOCR raise instead of fetching a file it does not have. Safe to call again."""
    try:
        from rapidocr.utils.download_file import DownloadFile
    except ImportError:  # no RapidOCR installed, or a version that downloads some other way
        return
    DownloadFile._make_http_request = classmethod(_refuse_download)


def missing_models(exc: BaseException) -> ModelsMissing | None:
    """The `ModelsMissing` a parser exception stands for, or None for any other failure."""
    try:
        from huggingface_hub.errors import LocalEntryNotFoundError, OfflineModeIsEnabled

        hub_offline: tuple[type, ...] = (LocalEntryNotFoundError, OfflineModeIsEnabled)
    except ImportError:
        hub_offline = ()
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, ModelsMissing):
            return current
        # docling's own check when DOCLING_ARTIFACTS_PATH is set
        if isinstance(current, FileNotFoundError) and "RapidOCR artifacts not found" in str(current):
            return OcrModelsMissing()
        if hub_offline and isinstance(current, hub_offline):
            return ModelsMissing(MODELS_MISSING)
        current = current.__cause__ or current.__context__
    return None


def readable_without_ocr(path: Path) -> bool:
    """True only when skipping OCR cannot lose a page: every page of the PDF has its own text, and a page with
    little text carries no picture. Anything that cannot be checked reads as False."""
    if Path(path).suffix.lower() != ".pdf":
        return False
    try:
        import pypdfium2 as pdfium
        from pypdfium2.raw import FPDF_PAGEOBJ_IMAGE

        pdf = pdfium.PdfDocument(str(path))
        try:
            for index in range(len(pdf)):
                page = pdf[index]
                textpage = page.get_textpage()
                try:
                    chars = textpage.count_chars()
                    if chars >= _MIN_PAGE_CHARS:
                        continue
                    if chars == 0 or any(True for _ in page.get_objects(filter=[FPDF_PAGEOBJ_IMAGE])):
                        return False
                finally:
                    textpage.close()
                    page.close()
            return len(pdf) > 0
        finally:
            pdf.close()
    except Exception:  # noqa: BLE001
        return False
