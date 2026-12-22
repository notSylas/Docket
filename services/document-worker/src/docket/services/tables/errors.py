"""Why a table operation was not carried out."""

from __future__ import annotations

# The request is understood but the data cannot support a reliable result: say
# so, rather than letting a model produce a figure from the same data.
LIMITATIONS = frozenset({
    "ambiguous_column", "ambiguous_row", "ambiguous_table", "incompatible_units",
    "missing_values", "malformed_values", "incomplete_data", "unverified_data", "summary_rows",
    "too_large", "unsupported_filter", "entity_unresolved", "ambiguous_entity", "entity_mismatch",
    "unauthorized", "unverified_revision",
})
# The request could not be turned into an operation on this data: the ordinary
# retrieval path may still answer it, with no claim of verification.
FALLBACKS = frozenset({
    "invalid_plan", "unknown_table", "unknown_column", "no_matching_row", "unsupported", "plan_mismatch",
    "unknown_row", "unresolved_selection", "invalid_support", "incomplete_evidence", "source_changed",
})


class Refusal(Exception):
    def __init__(self, code: str, message: str, **details: object):
        assert code in LIMITATIONS or code in FALLBACKS, code
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details

    @property
    def is_limitation(self) -> bool:
        return self.code in LIMITATIONS

    def to_record(self) -> dict:
        return {"code": self.code, "message": self.message, **self.details}
