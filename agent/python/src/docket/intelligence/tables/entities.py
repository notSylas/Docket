"""Conservative, model-independent entity binding for explicit table lookups.

Recognizes a stored output heading followed by "of <entity>" and explicit
identity-column equality. This is a bounded grammar, not semantic entailment.
No fuzzy, substring, ticker inference or model-proposed aliases are accepted.
Unknown entities produce a limitation, never an absence claim: the extracted
table alone cannot establish complete coverage of the relevant source.
"""
from __future__ import annotations

import re
import unicodedata

from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.units import cell_text, parse_amount

# Schema roles, not particular records. Category columns (region/status/etc.)
# deliberately are not unique-entity keys.
_IDENTITY = {"name", "entity", "company", "company name", "security", "symbol", "ticker",
             "customer", "customer name", "vendor", "vendor name", "order", "order id",
             "employee", "employee name", "product", "product name", "part"}
_END = r"(?=\s+(?:in|from|among|according to|as (?:listed|reported)|on)\s+|[?;]|$)"


def normalize(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split()).strip(" \"'“”‘’")


def requested_entity(question: str, table: dict) -> str | None:
    identities = [c for c in table["columns"] if normalize(c["name"]) in _IDENTITY]
    if not identities:
        return None
    identity_ids = {c["id"] for c in identities}
    actual_names = {normalize(cell_text(c)) for row in table["rows"] for c in row["cells"]
                    if c["column_id"] in identity_ids}
    phrases = set()
    for column in table["columns"]:
        heading = re.escape(column["name"])
        if not heading:
            continue
        patterns = [rf"(?<!\w){heading}\s+of\s+(.+?){_END}"]
        if column in identities:
            patterns.append(rf"(?<!\w){heading}\s*(?:is|=|equals)\s+(.+?){_END}")
        for pattern in patterns:
            for match in re.finditer(pattern, question, re.IGNORECASE):
                entity = normalize(match.group(1))
                # "Units of at least 3" and "Units of orders with ..." are
                # numerical/category constraints, not singular entities.
                if entity not in actual_names and (re.match(
                    r"(?:at least|at most|more than|less than|all|each|every|orders|rows|records)\b", entity
                ) or re.search(r"\b(?:with|whose|where|have|having)\b", entity)):
                    continue
                if entity not in actual_names:
                    prefixes = sorted(_IDENTITY | {"the " + name for name in _IDENTITY}, key=len, reverse=True)
                    for identity in prefixes:
                        if entity.startswith(identity + " "):
                            entity = entity[len(identity):].strip()
                            break
                # Compound requests need an explicit richer constraint; never
                # silently bind just one of several named entities.
                if entity not in actual_names and re.search(r"\b(?:and|or|versus|vs)\b", entity):
                    raise Refusal("entity_unresolved", "the explicit entity constraint needs clarification")
                if entity and parse_amount(entity) is not None and normalize(column["name"]) not in _IDENTITY:
                    continue  # A numeric attribute value is checked by existing role validation.
                if entity:
                    phrases.add(entity)
    if len(phrases) > 1:
        raise Refusal("entity_unresolved", "the explicit entity constraints need clarification")
    return next(iter(phrases), None)


def bind_entity(question: str, table: dict) -> str | None:
    requested = requested_entity(question, table)
    if requested is None:
        return None
    columns = {c["id"] for c in table["columns"] if normalize(c["name"]) in _IDENTITY}
    matches = {row["id"] for row in table["rows"] if any(
        cell["column_id"] in columns and normalize(cell_text(cell)) == requested for cell in row["cells"])}
    if len(matches) > 1:
        raise Refusal("ambiguous_entity", "the requested entity matches more than one authorized record; clarify it")
    if not matches:
        raise Refusal("entity_unresolved", "the requested entity could not be bound to an authorized record; "
                      "this does not establish that it is absent from the source")
    return next(iter(matches))


def check_entity_result(question: str, table: dict, row_ids) -> None:
    expected = bind_entity(question, table)
    if expected is not None and set(row_ids) != {expected}:
        raise Refusal("entity_mismatch", "the selected record does not match the requested entity")


def check_entity_plan(question: str, table: dict, filters) -> None:
    expected = bind_entity(question, table)
    if expected is None:
        return
    target = next(row for row in table["rows"] if row["id"] == expected)
    identities = {c["id"]: c for c in table["columns"] if normalize(c["name"]) in _IDENTITY}
    for item in filters:
        if item.row_ids is not None and set(item.row_ids) != {expected}:
            raise Refusal("entity_mismatch", "the selected row ID does not match the requested entity")
        column = next((c for c in identities.values() if item.column == c["id"] or
                       normalize(item.column) == normalize(c["name"])), None)
        if column is not None and item.op == "eq":
            held = {normalize(cell_text(c)) for c in target["cells"] if c["column_id"] == column["id"]}
            if normalize(item.value) not in held:
                raise Refusal("entity_mismatch", "the selected identity does not match the requested entity")
