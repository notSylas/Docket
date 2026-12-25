"""Thin wrapper around Docling's ``DocumentConverter`` used by ingestion.

Isolates the rest of the codebase from Docling's API and exception surface:
callers get a plain ``ParsedDocument`` back, or a ``ParseError`` they can
catch to skip a single bad file without crashing a batch ingestion run (a
later checkpoint's concern -- this module just makes that possible).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from importlib.metadata import version

from docket.documents.parsing.filecheck import check_file_signature
from docket.documents.parsing.normalize import unescape_markdown
from docket.documents.parsing.offline import (
    OcrModelsMissing,
    block_rapidocr_downloads,
    missing_models,
    readable_without_ocr,
)
from docket.documents.parsing.structure import extract_docling, snapshot_tables
from docket.documents.parsing.table_regrid import regrid_tables
from docket.documents.parsing.table_text_recovery import recover_damaged_tables
from docket.documents.parsing.table_repair import repair_tables

logger = logging.getLogger(__name__)

# Inline, invisible page-boundary sentinel inserted into markdown at points
# where Docling's page number changes (see `_insert_page_markers`).
# `docket.documents.parsing.chunker` recognizes and strips these; they must never
# reach `ParsedDocument.text` or anything downstream of it.
_PAGE_MARKER_RE = re.compile(r"<!--PAGE:(\d+)-->")

# Scale factor each page is rendered at when Docling produces
# `document.pages[n].image` (visual retrieval checkpoint 2) -- 2x the PDF's
# point-based page_width/page_height. Passed straight into `PdfPipelineOptions`
# below (see `DoclingParser.__init__`'s comment on why 2.0, not Docling's
# default of 1.0). Exposed as a module constant, not just inlined there, so
# any code converting a formula region's point-based bbox into this same
# page image's pixel coordinates (`docket.documents.parsing.formula_crop`) uses the
# exact value actually used to render -- never a second hardcoded "2.0"
# that could silently drift out of sync with the real render call.
PAGE_IMAGES_SCALE = 2.0

# Pages Docling may hold between its processing stages. Its default of 100 lets
# memory grow with document length (a 136-page PDF peaked at 7.0 GiB; at 12 pages
# 4.9 GiB, with the same output and about 4% more time).
PDF_PAGE_QUEUE = 12


def parse_threads(cpus: int | None = None, workers: int | None = None, override: str | None = None) -> int:
    """Threads Docling's models may use inside one parse.

    Docling's own default is 4. Measured on a 5-page PDF (CPU only, same output byte for byte): 4 threads 7.9 s, 8
    threads 5.0 s, 16 threads 4.9 s. So each parse worker gets the processors its siblings leave, between 4 and 8:
    one worker on a 16-processor machine uses 8, four workers on 16 processors keep 4, and a small machine keeps the
    default. ``DOCKET_PARSE_THREADS`` (a positive integer) sets it exactly."""
    import os

    raw = os.environ.get("DOCKET_PARSE_THREADS") if override is None else override
    try:
        if raw is not None and int(raw) > 0:
            return int(raw)
    except ValueError:
        pass
    if cpus is None:
        try:
            cpus = len(os.sched_getaffinity(0))
        except AttributeError:
            cpus = os.cpu_count() or 4
    if workers is None:
        try:
            from docket.core.config import Settings

            workers = Settings().parse_workers
        except Exception:  # noqa: BLE001 - a configuration problem must not stop a parse
            workers = 1
    return max(4, min(8, cpus // max(1, workers)))


def _page_marker(page_no: int) -> str:
    return f"<!--PAGE:{page_no}-->"


@dataclass
class ParsedDocument:
    text: str  # full markdown, already unescaped via normalize.unescape_markdown, marker-free
    source_path: Path
    parser_name: str  # e.g. "docling"
    parser_version: str  # docling.__version__
    formula_regions: list[dict] = field(default_factory=list)  # source coordinates, not recognized text
    # page_no -> raw PNG bytes of that page's rendered image (visual
    # retrieval checkpoint 2). Only used as a VLM-description input
    # (`docket.knowledge.index.visual_index`) -- never citable evidence, never shown to
    # a user. A page missing from this dict means Docling couldn't produce an
    # image for it (see `_page_images`); callers must skip it, not error.
    page_images: dict[int, bytes] = field(default_factory=dict)
    # Same content as `text`, but with `<!--PAGE:N-->` markers left in at
    # each genuine page transition -- consumed only by
    # `docket.documents.parsing.chunker.chunk_document` to derive per-chunk
    # page_start/page_end. `None` when no page-boundary information could
    # be recovered (e.g. a fixture/fake `ParsedDocument` built without it);
    # callers should fall back to `text` in that case, which chunks exactly
    # as before with page_start/page_end left `None` throughout.
    text_with_page_markers: str | None = None
    # Experimental structured evidence (`docket.documents.parsing.structure`),
    # captured only when asked for; `None` otherwise or if capture failed.
    structure: dict | None = None


class ParseError(Exception):
    """Raised for any failure parsing ``path`` for ``source_id``.

    Wraps the underlying Docling (or filesystem) exception as ``cause`` so
    callers never need to catch Docling's own exception types directly.
    """

    def __init__(self, source_id: str, path: Path, cause: Exception):
        self.source_id = source_id
        self.path = path
        self.cause = cause
        super().__init__(f"failed to parse {path} for source {source_id}: {cause}")


def _formula_regions(document: object) -> list[dict]:
    """Keep source coordinates for detected formulas without trusting OCR text."""
    regions: list[dict] = []
    for item in getattr(document, "texts", []) or []:
        if "formula" not in str(getattr(item, "label", "")).lower():
            continue
        for prov in getattr(item, "prov", []) or []:
            bbox = getattr(prov, "bbox", None)
            page_no = getattr(prov, "page_no", None)
            pages = getattr(document, "pages", {})
            page = pages.get(page_no) if isinstance(pages, dict) else None
            size = getattr(page, "size", None)
            origin = getattr(bbox, "coord_origin", None)
            regions.append({
                "item_ref": getattr(item, "self_ref", None),
                "page_no": page_no,
                "coordinate_origin": getattr(origin, "value", str(origin)) if origin is not None else None,
                "page_width": getattr(size, "width", None),
                "page_height": getattr(size, "height", None),
                "bbox": {axis: getattr(bbox, axis, None) for axis in ("l", "t", "r", "b")}
                if bbox is not None else None,
            })
    return regions


def _page_images(document: object) -> dict[int, bytes]:
    """Extract each page's rendered image as PNG bytes, for the VLM
    description pass (visual retrieval checkpoint 2).

    Reads `document.pages[page_no].image`, a Pydantic `ImageRef | None` (see
    `docling_core.types.doc.document`). Rendered via `.pil_image` (a PIL
    Image, re-encoded to PNG here) rather than parsing `.uri`'s data-URI by
    hand. A page whose `image` is `None` (e.g. generation failed for that
    page) is skipped, not an error -- `generate_page_images` is best-effort
    per Docling's own semantics.
    """
    from io import BytesIO

    images: dict[int, bytes] = {}
    pages = getattr(document, "pages", {}) or {}
    items = pages.items() if isinstance(pages, dict) else []
    for page_no, page in items:
        image_ref = getattr(page, "image", None)
        if image_ref is None:
            continue
        pil_image = getattr(image_ref, "pil_image", None)
        if pil_image is None:
            continue
        buffer = BytesIO()
        pil_image.save(buffer, format="PNG")
        images[page_no] = buffer.getvalue()
    return images


#: Minimum length (in whitespace-collapsed characters) a `document.texts`
#: item's text must have before it's trusted as a search anchor for marker
#: insertion. Below this length, an item is skipped entirely -- neither
#: used to place a marker nor allowed to advance the forward search cursor.
#:
#: Root-caused against two real 26/29-page NCERT physics chapter PDFs
#: (see docling_wrapper fix history): short, generic, or per-page-repeating
#: strings -- single-letter formula variable labels docling splits into
#: their own text item ("A", "E", "l", ...), running headers/footers
#: ("Physics", "Reprint 2026-27", "EXAMPLE 3.1"), and even a full repeated
#: chapter-title running header ("Moving Charges and Magnetism", 28 chars)
#: -- recur dozens of times across a chapter. Forward-searching for one of
#: these can land on a wildly wrong (much-too-far-ahead) occurrence instead
#: of the intended one, since "first match forward of the cursor" is a
#: near-arbitrary occurrence when the text repeats constantly. Once that
#: happens the shared search cursor overshoots real content that never gets
#: revisited (search is forward-only), and every subsequent item silently
#: stops matching -- observed in practice as markers correctly appearing for
#: the first few pages and then permanently stopping for the rest of the
#: document. 32 was chosen empirically: it comfortably exceeds every
#: generic/repeating string observed in either fixture (max 28 chars) while
#: still being well under typical prose sentence length, so real transition
#: text on ordinary pages is essentially never excluded by it.
_MIN_ANCHOR_LEN = 32


def _anchor_pattern(normalized: str) -> re.Pattern[str]:
    """Build a regex that finds ``normalized`` in raw markdown tolerant of
    exactly how much whitespace separates each word.

    ``normalized`` has already collapsed every run of whitespace in the
    source ``item.text`` to a single space. Docling's raw markdown export
    does not reliably mirror that whitespace one-for-one -- confirmed
    against the same two real PDFs noted on ``_MIN_ANCHOR_LEN``: ordinary
    prose is routinely exported with runs of two or more literal spaces
    between words (hundreds of occurrences per document) where the
    whitespace-collapsed item text has only one. A plain ``str.find`` of
    the collapsed needle against the raw haystack silently fails on any
    such item -- not a rare edge case here, but the majority of prose items
    past the first page or two. Escaping the needle for regex safety and
    then turning each of *those* single spaces into ``\\s+`` matches either
    representation without needing to build (and index-map back from) a
    whitespace-collapsed copy of the whole markdown string.
    """
    return re.compile(re.escape(normalized).replace(r"\ ", r"\s+"))


def _insert_page_markers(markdown: str, document: object) -> str:
    """Insert ``<!--PAGE:N-->`` right before the first (forward) occurrence
    of each text item's content in ``markdown``, at every point where the
    page number genuinely changes.

    Walks ``document.texts`` in order (the same field/shape
    ``_formula_regions`` reads for ``.prov[0].page_no``) and, for each
    item's whitespace-collapsed ``.text`` long enough to trust as an anchor
    (see ``_MIN_ANCHOR_LEN``), searches for it in ``markdown`` strictly
    forward of the previous match, whitespace-tolerantly (see
    ``_anchor_pattern``) -- documents can repeat text (e.g. running
    headers), so searching forward avoids re-matching an earlier
    occurrence. Tables/formulas/images are transformed by the markdown
    exporter and typically won't be found verbatim; those items are simply
    skipped (this only needs to catch transitions on ordinary prose/heading
    text, which is the overwhelming majority of content) -- as are items
    below the minimum anchor length, which skip searching *and* leave the
    cursor untouched, so they can never corrupt it (see ``_MIN_ANCHOR_LEN``).

    Runs against the *raw* (still CommonMark-escaped) markdown, before
    ``unescape_markdown`` -- Docling's own exported text is un-escaped, so
    matching it against the escaped export would silently fail on any
    prose containing escapable characters (e.g. underscores); comparing
    against the raw export is the more accurate match target for the
    overwhelming majority of items.

    Never inserts a marker out of order: once a marker for page N has been
    inserted, a later match whose page number is < N is skipped (no
    marker inserted) though the search position still advances past it.
    A marker is inserted only when the page number genuinely differs from
    the last one inserted (including the very first match, which always
    differs from the initial "no page seen yet" state) -- this also
    prevents duplicate markers for a page with several matched items.
    """
    search_from = 0
    current_page: int | None = None
    result = markdown

    for item in getattr(document, "texts", []) or []:
        prov_list = getattr(item, "prov", []) or []
        if not prov_list:
            continue
        page_no = getattr(prov_list[0], "page_no", None)
        if page_no is None:
            continue

        item_text = getattr(item, "text", None)
        if not item_text:
            continue
        normalized = " ".join(item_text.split())
        if len(normalized) < _MIN_ANCHOR_LEN:
            # Too short/generic to trust as a search anchor -- skip without
            # touching the cursor (see _MIN_ANCHOR_LEN).
            continue

        match = _anchor_pattern(normalized).search(result, search_from)
        if match is None:
            continue

        idx = match.start()
        search_from = match.end()

        if current_page is not None and page_no <= current_page:
            # Same page (no-op) or a backwards/out-of-order page number --
            # never insert a marker that would go backwards.
            continue

        marker = _page_marker(page_no)
        result = result[:idx] + marker + result[idx:]
        search_from += len(marker)
        current_page = page_no

    return result


_PAGE_BREAK = "<!--DOCKET-PAGE-BREAK-->"
#: Words used to find where a paragraph starts, or resumes on a later page.
_CONTINUATION_WORDS = 8


def _mark_continuations(part: str, item: object) -> str:
    """Add a page marker inside ``part`` where ``item`` (one paragraph) runs on
    to a later page, using the character offsets Docling records per page. A
    place that cannot be found exactly is left unmarked."""
    text = getattr(item, "text", "") or ""
    provenance = item.prov

    def find(offset: int, after: int) -> re.Match[str] | None:
        words = " ".join(text[offset:].split()[:_CONTINUATION_WORDS])
        return _anchor_pattern(words).search(part, after) if words else None

    start = find(0, 0)
    position = start.start() if start else 0
    page = provenance[0].page_no
    for span in provenance[1:]:
        offsets = getattr(span, "charspan", None)
        if span.page_no <= page or not offsets or not 0 < offsets[0] < len(text):
            continue
        match = find(offsets[0], position + 1)
        if match is None:
            continue
        marker = _page_marker(span.page_no)
        part = part[: match.start()] + marker + part[match.start():]
        position, page = match.start() + len(marker), span.page_no
    return part



def _paged_markdown(document: object) -> str | None:
    """The markdown export with a ``<!--PAGE:N-->`` line before the content of
    each page, built from Docling's own page breaks. Unlike matching item text
    (``_insert_page_markers``), this also covers the first page, tables, and
    pages holding only short lines.

    The exporter starts a new page whenever the next item's page number is
    higher than any before it; the same walk over the items gives the numbers of
    those pages. Returns ``None`` (the caller falls back) when the document has
    no page information or the two do not line up."""
    iterate = getattr(document, "iterate_items", None)
    if iterate is None:
        return None
    pages: list[int] = []
    spanning: list[tuple[int, object]] = []  # (index of its first page, item)
    for item, _level in iterate(with_groups=True):
        provenance = getattr(item, "prov", None)
        page_no = getattr(provenance[0], "page_no", None) if provenance else None
        if page_no is None:
            continue
        if not pages or page_no > pages[-1]:
            pages.append(page_no)
        if len(provenance) > 1 and page_no in pages:
            spanning.append((pages.index(page_no), item))
    if not pages:
        return None
    parts = document.export_to_markdown(page_break_placeholder=_PAGE_BREAK).split(_PAGE_BREAK)
    if len(parts) != len(pages):
        return None
    for index, item in spanning:
        parts[index] = _mark_continuations(parts[index], item)
    return "\n\n".join(
        f"{_page_marker(page_no)}\n\n{part.strip(chr(10))}" for page_no, part in zip(pages, parts)
    )


def pdf_has_text_layer(path, *, min_chars: int = 40, min_fraction: float = 1.0) -> bool:
    """True when at least `min_fraction` of the PDF's pages carry a real text
    layer (>= `min_chars` extractable characters). Any failure (pypdfium2
    missing, encrypted or corrupt file) reads as "no text layer", so the
    caller falls back to the normal OCR-capable conversion."""
    try:
        import pypdfium2 as pdfium

        pdf = pdfium.PdfDocument(str(path))
        try:
            total = len(pdf)
            if total == 0:
                return False
            good = 0
            for i in range(total):
                page = pdf[i]
                textpage = page.get_textpage()
                try:
                    if textpage.count_chars() >= min_chars:
                        good += 1
                finally:
                    textpage.close()
                    page.close()
            return good / total >= min_fraction
        finally:
            pdf.close()
    except Exception:  # noqa: BLE001
        return False


def _capture(document: object, parser_tables: dict | None, path: Path, native: bool = False) -> dict | None:
    """The document's structure; a failure here never fails the parse."""
    try:
        return extract_docling(document, parser_tables, native=native)
    except Exception:  # noqa: BLE001
        logger.warning("Could not capture the structure of %s", path.name, exc_info=True)
        return None


def _require_complete(result: object) -> None:
    """Docling returns a partial document rather than raising when some pages fail. Indexing it as if it were whole would
    hide the missing pages, so the file fails with the reason."""
    status = str(getattr(getattr(result, "status", None), "value", getattr(result, "status", "")) or "").lower()
    if status in ("partial_success", "failure", "skipped"):
        errors = [str(getattr(e, "error_message", e)) for e in getattr(result, "errors", None) or []]
        raise IncompleteConversionError(
            f"the document was only partly read ({status}): " + ("; ".join(errors[:3]) or "no details given"))


class IncompleteConversionError(RuntimeError):
    pass


class DoclingParser:
    """Parses documents via Docling and returns normalized markdown text.

    ``DocumentConverter`` is constructed once (it loads layout/OCR/table
    models -- expensive, see archive/spike/RESULTS.md's first-call-latency finding)
    and reused across ``parse()`` calls, mirroring the spike's usage.
    """

    def __init__(
        self,
        generate_page_images: bool = True,
        max_pages: int = 0,
        skip_ocr_with_text_layer: bool = False,
        repair_pdf_tables: bool = True,
        capture_structure: bool = False,
        format_marks: bool = False,
        native_structure: bool = False,
    ) -> None:
        from docling.datamodel.accelerator_options import AcceleratorOptions

        # Formula OCR is generative and must not silently become authoritative evidence.
        # generate_page_images=True: captures each page's rendered image so a
        # VLM can describe it as a retrieval-ranking signal (visual retrieval
        # checkpoint 2) -- never citable evidence, see ParsedDocument.page_images.
        # images_scale=2.0 (Docling's default is 1.0): a real, considered choice,
        # not an arbitrary bump -- a VLM reading a small/blurry render will
        # describe it worse (missed headings, misread numbers), so legibility
        # is worth the extra memory/time per page during ingestion.
        self._options = {
            "do_formula_enrichment": False,
            "generate_page_images": generate_page_images,
            "images_scale": PAGE_IMAGES_SCALE,
            "queue_max_size": PDF_PAGE_QUEUE,
            "accelerator_options": AcceleratorOptions(num_threads=parse_threads()),
        }
        self._skip_ocr_with_text_layer = skip_ocr_with_text_layer
        self._converter_no_ocr = None  # built on first use (`_build_converter(False)`)
        self._generate_page_images = generate_page_images
        self._repair_pdf_tables = repair_pdf_tables
        self._capture_structure = capture_structure
        # Also keep the parser's tree position of each block (`extract_docling(native=True)`); implies a capture.
        self._native_structure = native_structure
        self._format_marks = format_marks
        self._max_pages = max_pages
        self._ocr_missing = False  # set once a conversion finds the OCR models absent
        self._converter = self._build_converter(True)
        self._parser_name = "docling"
        self._parser_version = self._detect_version()

    def _build_converter(self, do_ocr: bool):
        """A Docling converter with this parser's options; ``do_ocr=False`` for PDFs that already carry a text layer
        (`skip_ocr_with_text_layer`). Before this existed the flag was accepted and never used, and turning it on
        raised AttributeError."""
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import PdfPipelineOptions
        from docling.document_converter import DocumentConverter, PdfFormatOption

        block_rapidocr_downloads()
        options = PdfPipelineOptions(**self._options, **({} if do_ocr else {"do_ocr": False}))
        return DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)})

    @staticmethod
    def _detect_version() -> str:
        return version("docling")

    @property
    def parser_name(self) -> str:
        """The parser identity to record on `EvidenceVersion` rows -- exposed
        so callers (e.g. the ingestion pipeline) can pass it to
        `EvidenceManager.ingest_file` before parsing happens (bytes are
        stored, and their EvidenceVersion recorded, independently of whether
        parsing subsequently succeeds)."""
        return self._parser_name

    @property
    def parser_version(self) -> str:
        return self._parser_version

    def _no_ocr_converter(self):
        if self._converter_no_ocr is None:
            self._converter_no_ocr = self._build_converter(False)
        return self._converter_no_ocr

    def _convert(self, converter, path: Path):
        max_pages = getattr(self, "_max_pages", 0)
        if max_pages and max_pages > 0:
            return converter.convert(str(path), max_num_pages=max_pages)
        return converter.convert(str(path))

    def _convert_locally(self, converter, path: Path):
        """Convert with the models on this computer. Without the OCR models a PDF whose pages all carry their own
        text is read without OCR; any other file fails with `OcrModelsMissing`, never with partial text."""
        try:
            if converter is self._converter and getattr(self, "_ocr_missing", False):
                if not readable_without_ocr(path):
                    raise OcrModelsMissing()
                converter = self._no_ocr_converter()
            try:
                return self._convert(converter, path)
            except Exception as exc:
                if converter is not self._converter or not isinstance(missing_models(exc), OcrModelsMissing):
                    raise
                self._ocr_missing = True
                if not readable_without_ocr(path):
                    raise OcrModelsMissing() from exc
                logger.warning("OCR models are not installed; reading %s from its text layer only", path.name)
                return self._convert(self._no_ocr_converter(), path)
        except Exception as exc:
            missing = missing_models(exc)
            if missing is None or missing is exc:
                raise
            raise missing from exc

    def parse(self, source_id: str, path: Path) -> ParsedDocument:
        """Run Docling's ``DocumentConverter`` on ``path`` and export markdown.

        Any exception raised by Docling (or by the filesystem, e.g. a
        directory or unreadable/corrupt file) is caught and re-raised as
        ``ParseError(source_id, path, cause)`` -- never propagated raw, so a
        single bad file in a batch ingestion run can be caught and skipped.
        """
        path = Path(path)  # a str path used to fail only when a repair was logged (`path.name`)
        try:
            # Cheap magic-byte check first: a text file named *.pdf is
            # reported as "not a valid PDF file" without invoking Docling.
            check_file_signature(path)
            converter = self._converter
            if (
                getattr(self, "_skip_ocr_with_text_layer", False)
                and Path(path).suffix.lower() == ".pdf"
                and pdf_has_text_layer(path)
            ):
                converter = self._no_ocr_converter()
            max_pages = getattr(self, "_max_pages", 0)
            result = self._convert_locally(converter, path)
            _require_complete(result)
            native = getattr(self, "_native_structure", False)
            capture = getattr(self, "_capture_structure", False) or native
            # Before the repairs below, which change the tables in place.
            parser_tables = snapshot_tables(result.document) if capture else None
            if getattr(self, "_repair_pdf_tables", False) and Path(path).suffix.lower() == ".pdf":
                # Rows first: the heading repair reads the rows it carries to.
                refiled = regrid_tables(result.document, path)
                repaired = {"tables_refiled": refiled, **repair_tables(result.document)}
                # Last: a table still showing damage is read again from the page's text, or left as parsed.
                repaired["tables_recovered_from_text"] = recover_damaged_tables(result.document, path)
                if any(repaired.values()):
                    logger.info("Repaired tables in %s: %s", path.name, repaired)
            if getattr(self, "_format_marks", False) and Path(path).suffix.lower() == ".pdf":
                # Opt-in: text crossed out on the page keeps its characters and gains a note after it.
                from docket.documents.parsing.pdf_marks import annotate_docling_document

                marks = annotate_docling_document(result.document, path, max_pages)
                if marks["struck_runs"]:
                    logger.info("PDF format marks in %s: %s", path.name, marks)
            markdown = result.document.export_to_markdown()
            # Marker insertion runs on the raw (still-escaped) markdown --
            # see `_insert_page_markers`'s docstring for why -- then
            # unescape_markdown runs on both the marker-annotated and
            # marker-free variants. `text` itself is computed exactly as
            # before (unaffected by marker insertion): no regression for
            # any existing caller.
            text = unescape_markdown(markdown)
            annotated_markdown = _paged_markdown(result.document)
            if annotated_markdown is None:
                annotated_markdown = _insert_page_markers(markdown, result.document)
            text_with_page_markers = unescape_markdown(annotated_markdown)
            formula_regions = _formula_regions(result.document)
            page_images = _page_images(result.document) if getattr(self, "_generate_page_images", True) else {}
            structure = _capture(result.document, parser_tables, path, native) if capture else None
        except Exception as exc:  # noqa: BLE001 -- intentionally broad, see docstring
            raise ParseError(source_id, path, exc) from exc

        return ParsedDocument(
            text=text,
            source_path=path,
            parser_name=self._parser_name,
            parser_version=self._parser_version,
            formula_regions=formula_regions,
            text_with_page_markers=text_with_page_markers,
            page_images=page_images,
            structure=structure,
        )
