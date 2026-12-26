"""Chunking recipe definitions used by the parser/chunker pipeline.

A ``ChunkRecipe`` here is the pure-data description of "how a document was
chunked" (size, overlap, splitter strategy, parser identity). Its ``id`` is
the same deterministic id that would land in the ``chunk_recipes`` table (see
``docket.core.db.identity.compute_recipe_id`` / ``docket.core.db.models.ChunkRecipe``),
computed here rather than redefined so callers can key/dedupe recipes before
any DB row exists.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

from docket.core.db.identity import compute_recipe_id

# `_tokcap` marks the checkpoint that added token-bounded chunks and table-aware
# splitting: chunk boundaries changed, so new chunks get a new recipe id.
# `_tokcap2`: mixed prose+table sections that fit the cap stay one chunk, and
# table padding is normalized.
DEFAULT_SPLITTER = "heading_then_sliding_window_tokcap2"


@dataclass(frozen=True)
class ChunkRecipe:
    chunk_size: int
    overlap: int
    splitter: str
    parser_name: str
    parser_version: str

    @property
    def id(self) -> str:
        return compute_recipe_id(
            chunk_size=self.chunk_size,
            overlap=self.overlap,
            splitter=self.splitter,
            parser_name=self.parser_name,
            parser_version=self.parser_version,
        )


# Row/unit chunkers for native formats: their own splitter ids, so a change to
# the docling splitter above never reports spreadsheets/decks as stale.
XLSX_SPLITTER = "xlsx_row_tokcap2"
PPTX_SPLITTER = "pptx_unit_tokcap2"

FAMILY_DOCLING = "docling"
FAMILY_XLSX = "xlsx"
FAMILY_PPTX = "pptx"
FAMILY_TEXT = "text"
FAMILY_MAIL = "mail"


def recipe_family(file_path: str | None) -> str:
    """Parser family for a stored file path (by extension; unknown/legacy
    paths are the Docling text path, matching how ingestion routes files)."""
    suffix = Path(file_path).suffix.lower() if file_path else ""
    from docket.documents.parsing.text_family import TEXT_EXTENSIONS

    if suffix in {".eml", ".mbox"}:
        return FAMILY_MAIL
    if suffix in TEXT_EXTENSIONS:
        return FAMILY_TEXT
    if suffix in {".xlsx", ".xls"}:
        return FAMILY_XLSX
    if suffix in {".pptx", ".ppt"}:
        return FAMILY_PPTX
    return FAMILY_DOCLING


def docling_recipe(settings, parser_name: str, parser_version: str) -> ChunkRecipe:
    return ChunkRecipe(
        chunk_size=settings.chunk_size_words,
        overlap=settings.chunk_overlap_words,
        # The cap moves chunk boundaries, so it is part of the recipe identity.
        splitter=f"{DEFAULT_SPLITTER}:max_tokens={settings.chunk_max_tokens}"
        + (NATIVE_DOCUMENT if getattr(settings, "native_document_chunking", False) else ""),
        parser_name=parser_name,
        parser_version=parser_version,
    )


#: Marks documents chunked from the parser's document tree (`native_chunker`). Bump when that chunking changes.
NATIVE_DOCUMENT = ":native_doc=1"

#: Marks PDF chunks read with the table repair (`table_regrid`, `table_repair`).
#: Bump the number when the repair changes what it produces.
PDF_TABLE_REPAIR = ":pdf_tables=4"
#: Earlier repair versions. Their documents stay current: a newer repair applies
#: only when a file is read again for another reason.
PDF_TABLE_REPAIR_PAST = (":pdf_tables=1", ":pdf_tables=2", ":pdf_tables=3")


def repaired_pdf_recipe(base: ChunkRecipe) -> ChunkRecipe:
    """The Docling recipe for a PDF read with the table repair. A PDF indexed
    with `base` stays current: the repair never makes it stale."""
    return replace(base, splitter=base.splitter + PDF_TABLE_REPAIR)


def pdf_recipes(base: ChunkRecipe) -> list[ChunkRecipe]:
    """Every recipe under which an indexed PDF counts as up to date."""
    past = [replace(base, splitter=base.splitter + mark) for mark in PDF_TABLE_REPAIR_PAST]
    return [base, repaired_pdf_recipe(base), *past]


def xlsx_recipe(settings, parser_name: str, parser_version: str) -> ChunkRecipe:
    """Hashes only what the row chunker depends on (no word window)."""
    from docket.documents.parsing.xlsx_context import XLSX_CONTEXT_VERSION

    return ChunkRecipe(
        chunk_size=0,
        overlap=0,
        splitter=(
            f"{XLSX_SPLITTER}:max_tokens={settings.chunk_max_tokens}"
            f":period_context={int(bool(settings.xlsx_period_context_enabled))}"
            f":context_v={XLSX_CONTEXT_VERSION}"
        ),
        parser_name=parser_name,
        parser_version=parser_version,
    )


def pptx_recipe(settings, parser_name: str, parser_version: str) -> ChunkRecipe:
    return ChunkRecipe(
        chunk_size=0,
        overlap=0,
        splitter=f"{PPTX_SPLITTER}:max_tokens={settings.chunk_max_tokens}",
        parser_name=parser_name,
        parser_version=parser_version,
    )


def text_recipe(settings, parser_name: str, parser_version: str) -> ChunkRecipe:
    from docket.documents.parsing.text_family import DECODED_TEXT_VERSION

    return ChunkRecipe(0, 0,
        f"text_exact_v1:max_tokens={settings.chunk_max_tokens}:decoded_v={DECODED_TEXT_VERSION}",
        parser_name, parser_version)


#: CSV only: one passage per row, carrying its column names. Bump when that changes; other text files stay current.
CSV_ROWS = ":csv_rows=1"


def csv_recipe(base: ChunkRecipe) -> ChunkRecipe:
    """The text recipe as it applies to a CSV file."""
    return replace(base, splitter=base.splitter + CSV_ROWS)


def mail_recipe(settings, parser_name: str, parser_version: str) -> ChunkRecipe:
    return ChunkRecipe(0, 0,
        f"mail_exact_v1:max_tokens={settings.chunk_max_tokens}:messages={settings.mail_max_messages}"
        f":bytes={settings.mail_max_bytes}:decoded_v=1", parser_name, parser_version)
