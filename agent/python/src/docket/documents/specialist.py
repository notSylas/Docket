"""The specialist boundary of ingestion: a file in, a structured extraction out.

Everything Python-specific about reading a document (Docling, OCR, openpyxl, python-pptx, the family chunkers) sits
behind this module. It never opens the library: no database, evidence store, index or writer lock. `IngestionPipeline`
chunks through `chunk_parsed`; `python -m docket.documents.specialist FILE` prints one file's extraction as JSON, which
is what a caller outside Python reads.
"""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import json
import logging
import sys
from pathlib import Path

from docket.documents.parsing.chunker import chunk_document
from docket.documents.parsing.mail_family import MAIL_EXTENSIONS, chunk_mail
from docket.documents.parsing.pptx_chunker import chunk_presentation
from docket.documents.parsing.recipes import (
    FAMILY_DOCLING,
    FAMILY_MAIL,
    FAMILY_PPTX,
    FAMILY_TEXT,
    FAMILY_XLSX,
    csv_recipe,
)
from docket.documents.parsing.text_family import TEXT_EXTENSIONS, chunk_text
from docket.documents.parsing.xlsx_chunker import chunk_workbook

logger = logging.getLogger(__name__)

SCHEMA = 1


def family_for(path: Path) -> str | None:
    """The parser family that reads `path`, or None for a format this boundary does not read (legacy Office files need
    the pipeline's LibreOffice conversion first)."""
    suffix = Path(path).suffix.lower()
    if suffix in MAIL_EXTENSIONS:
        return FAMILY_MAIL
    if suffix in TEXT_EXTENSIONS:
        return FAMILY_TEXT
    return {".pdf": FAMILY_DOCLING, ".docx": FAMILY_DOCLING, ".xlsx": FAMILY_XLSX, ".pptx": FAMILY_PPTX}.get(suffix)


def chunk_sections(text: str, recipe, parsed, *, native: bool):
    """Docling-family chunking: from the parser's document tree when `native` is on and the parse kept it, else from
    Markdown (also the fallback when the tree cannot be read)."""
    body = getattr(parsed, "structure", None)
    if native and body:
        try:
            from docket.documents.parsing.native_chunker import native_sections

            sections = native_sections(body)
            if sections:
                return chunk_document(text, recipe, native=sections)
        except Exception:  # noqa: BLE001 - the Markdown reading is always available
            logger.warning("Native chunking failed; reading the Markdown instead", exc_info=True)
    return chunk_document(text, recipe)


def chunk_parsed(family: str, parsed, *, settings, recipe, document_chunks=None):
    """`(units, chunks, manifest)` for one parsed document. `manifest` holds the entries the caller must add to the
    original object's manifest (how text and mail were decoded)."""
    if family == FAMILY_MAIL:
        units, chunks = chunk_mail(parsed, max_tokens=settings.chunk_max_tokens)
        return units, chunks, {
            "mail": {"messages_read": len(parsed.messages), "partial_notice": parsed.notice, "decoded_text_version": 1}
        }
    if family == FAMILY_TEXT:
        # The manifest records decoding even for empty documents, which have no evidence-unit locators.
        units, chunks = chunk_text(parsed, max_tokens=settings.chunk_max_tokens)
        return units, chunks, {
            "decoded_text": {
                "encoding": parsed.decoded.encoding,
                "lossy": parsed.decoded.lossy,
                "version": 1,
                "sha256": hashlib.sha256(parsed.decoded.text.encode("utf-8")).hexdigest(),
            }
        }
    if family == FAMILY_XLSX:
        units, chunks = chunk_workbook(parsed)
    elif family == FAMILY_PPTX:
        units, chunks = chunk_presentation(parsed)
    else:
        # Prefer the page-marker-annotated text so chunks and units get page provenance.
        text = parsed.text_with_page_markers if parsed.text_with_page_markers is not None else parsed.text
        if document_chunks is None:
            native = getattr(settings, "native_document_chunking", False)
            units, chunks = chunk_sections(text, recipe, parsed, native=native)
        else:
            units, chunks = document_chunks(text, recipe, parsed)
    return units, chunks, {}


def _parser_and_recipe(family: str, settings):
    from docket.documents.parsing import recipes

    from docket.documents import sandbox

    if family == FAMILY_MAIL:
        from docket.documents.parsing.mail_family import MailParser

        parser = MailParser(max_bytes=settings.mail_max_bytes, max_messages=settings.mail_max_messages)
        build = recipes.mail_recipe
    elif family == FAMILY_TEXT:
        from docket.documents.parsing.text_family import TextFamilyParser

        parser, build = TextFamilyParser(), recipes.text_recipe
    elif family == FAMILY_XLSX:
        from docket.documents.parsing.xlsx_wrapper import XlsxParser

        parser, build = XlsxParser(), recipes.xlsx_recipe
    elif family == FAMILY_PPTX:
        from docket.documents.parsing.pptx_wrapper import PptxParser

        parser, build = PptxParser(), recipes.pptx_recipe
    else:
        parser = sandbox.docling(
            generate_page_images=settings.page_images_needed,
            max_pages=settings.parse_max_pages,
            skip_ocr_with_text_layer=settings.pdf_skip_ocr_with_text_layer,
            repair_pdf_tables=settings.pdf_table_repair,
            capture_structure=settings.structured_evidence,
            format_marks=settings.pdf_format_marks,
            native_structure=settings.native_document_chunking,
        )
        build = recipes.docling_recipe
    parser = sandbox.confine(parser)
    return parser, build(settings, parser.parser_name, parser.parser_version)


def extract(path: Path, settings) -> dict:
    """One file's extraction as plain data. Raises for an unreadable or unsupported file."""
    from docket.documents.parsing.filecheck import check_file_signature

    path = Path(path)
    family = family_for(path)
    if family is None:
        raise ValueError(f"unsupported file format {path.suffix.lower()!r}")
    size = path.stat().st_size
    if settings.max_file_bytes and size > settings.max_file_bytes:
        raise ValueError(f"file too large ({size} bytes)")
    check_file_signature(path)
    parser, recipe = _parser_and_recipe(family, settings)
    if path.suffix.lower() == ".csv":
        recipe = csv_recipe(recipe)
    parsed = parser.parse("specialist", path)
    units, chunks, manifest = chunk_parsed(family, parsed, settings=settings, recipe=recipe)
    images = getattr(parsed, "page_images", None) or {}
    return {
        "schema": SCHEMA,
        "family": family,
        "parser": {"name": parser.parser_name, "version": parser.parser_version},
        "recipe_id": recipe.id,
        "units": [dataclasses.asdict(u) for u in units],
        "chunks": [dataclasses.asdict(c) for c in chunks],
        "manifest": manifest,
        "formula_regions": [_plain(r) for r in getattr(parsed, "formula_regions", None) or []],
        "page_images": {str(page): base64.b64encode(data).decode("ascii") for page, data in images.items()},
    }


def _plain(value):
    return dataclasses.asdict(value) if dataclasses.is_dataclass(value) else value


def main(argv: list[str] | None = None, *, out=None) -> int:
    """`FILE` -> one JSON object on stdout; `{"schema": 1, "error": ...}` and exit 1 when it cannot be read."""
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("usage: python -m docket.documents.specialist FILE", file=sys.stderr)
        return 2
    out = out or sys.stdout
    previous, sys.stdout = sys.stdout, sys.stderr  # parser libraries print; the result must stay alone on stdout
    try:
        from docket.core.config import Settings

        result, code = extract(Path(args[0]), Settings()), 0
    except Exception as exc:  # noqa: BLE001 - reported to the caller as data
        from docket.documents.ingestion.skips import INVALID_FILE, READ_FAILED, classify_exception
        from docket.documents.parsing.filecheck import InvalidFileError

        if isinstance(exc, InvalidFileError):
            exc_code = INVALID_FILE
        else:
            exc_code = classify_exception(exc) or READ_FAILED
        # The code only: an exception message can carry a path or document text.
        result, code = {"schema": SCHEMA, "error": exc_code}, 1
    finally:
        sys.stdout = previous
    json.dump(result, out, ensure_ascii=False, separators=(",", ":"))
    out.write("\n")
    out.flush()
    return code


if __name__ == "__main__":
    from docket.core.privacy import protect_output_streams

    raise SystemExit(main(out=protect_output_streams()))
