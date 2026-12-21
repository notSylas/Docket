"""Printed table captions recovered from the PDF text layer for tables whose stored context holds none.

Source-supported only: a caption is taken from the page text printed above the table's first row, from an authorized PDF
version. Because a page may print an earlier table's caption in the same region, a recovered "Table N" is accepted for a
table only when no other table of the same document already carries number N (stored or already accepted); otherwise it
stays unresolved. Nothing is invented and nothing is read from an unauthorized version.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

_NUMBER = re.compile(r"\btable\s+(\d+(?:\.\d+)?)", re.IGNORECASE)


class DocumentCaptions:
    """Callable ``(version_id, table) -> caption lines`` for the tables of the documents it has been asked about."""

    def __init__(self, engine, allowed_version_ids: Iterable[str], records: dict[str, dict]):
        self._engine = engine
        self._allowed = set(allowed_version_ids)
        self._records = records
        self._cache: dict[str, dict[str, tuple[str, ...]]] = {}

    def _document(self, version_id: str) -> dict[str, tuple[str, ...]]:
        if version_id in self._cache:
            return self._cache[version_id]
        found: dict[str, tuple[str, ...]] = {}
        self._cache[version_id] = found
        record = self._records.get(version_id)
        if record is None or version_id not in self._allowed:
            return found
        stored = {t["id"]: set(_NUMBER.findall(" ".join(self._engine.table_context(version_id, t, self._allowed)))) for t in record["tables"]}
        taken = set().union(*stored.values()) if stored else set()
        for table in record["tables"]:
            if stored[table["id"]]:
                continue
            lines = self._engine.recovered_caption(version_id, table, self._allowed)
            numbers = set(_NUMBER.findall(" ".join(lines)))
            if lines and numbers and not (numbers & taken):
                found[table["id"]] = lines
                taken |= numbers
        return found

    def __call__(self, version_id: str, table: dict) -> tuple[str, ...]:
        return self._document(version_id).get(table["id"], ())
