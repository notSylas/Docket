"""E3 computed results re-checked against their recorded operation and operands."""

from __future__ import annotations

import copy
from decimal import Decimal

from docket.intelligence.verification.checks import (
    check_calculation,
    recompute,
    recorded_matches_operands,
)
from docket.intelligence.verification.extraction import extract_claims
from docket.intelligence.verification.models import Provenance, Verdict


def operand(number, original=None, role="value"):
    return {"role": role, "number": number, "original": original or number, "unit": "GBP", "chunk_ids": []}


SUM = {
    "status": "answered", "operation": "sum", "result": "100.30", "unit": "GBP", "rounded": None,
    "verification": "verified", "row_ids": ["r1", "r2", "r3"], "filters": [{"column": "Region", "op": "eq", "value": "North"}],
    "operands": [operand("10.10"), operand("20.20"), operand("70.00")],
}
AVG = {**SUM, "operation": "average", "result": "33.4333333333333333333333333", "rounded": "33.43"}


def claim_for(text, record):
    return extract_claims(text, calculation=record)[0]


def test_recompute_each_operation():
    assert recompute(SUM) == (Decimal("100.30"), None)
    assert recompute({**SUM, "operation": "max"})[0] == Decimal("70.00")
    assert recompute({**SUM, "operation": "min"})[0] == Decimal("10.10")
    assert recompute({**SUM, "operation": "count"})[0] == 3
    assert recompute({"operation": "difference", "operands": [operand("5", role="left"), operand("8", role="right")]})[0] == -3


def test_correct_sum_supported_and_computed():
    f = check_calculation(claim_for("Sum of Amount over 3 rows where Region is North: 100.30 GBP", SUM), SUM)
    assert f.verdict is Verdict.SUPPORTED and f.provenance is Provenance.COMPUTED


def test_wrong_claimed_number_contradicted():
    f = check_calculation(claim_for("Sum of Amount over 3 rows where Region is North: 110.30 GBP", SUM), SUM)
    assert f.verdict is Verdict.CONTRADICTED and "110.30" in f.reason


def test_record_that_does_not_follow_from_operands_contradicted():
    bad = copy.deepcopy(SUM)
    bad["result"] = "999.00"
    f = check_calculation(claim_for("Sum of Amount over 3 rows: 999.00 GBP", bad), bad)
    assert f.verdict is Verdict.CONTRADICTED and "recomputed" in f.reason


def test_average_rounded_matches_and_wrong_rounding_does_not():
    assert check_calculation(claim_for("Average of Amount over 3 rows: 33.43 GBP (rounded)", AVG), AVG).verdict is Verdict.SUPPORTED
    bad = {**AVG, "rounded": "33.44"}
    assert recorded_matches_operands(bad)[0] is False


def test_currency_mismatch_contradicted():
    f = check_calculation(claim_for("Sum of Amount over 3 rows: 100.30 USD", SUM), SUM)
    assert f.verdict is Verdict.CONTRADICTED


def test_unverified_record_never_supported():
    rec = {**SUM, "verification": "inferred"}
    f = check_calculation(claim_for("Sum of Amount over 3 rows: 100.30 GBP", rec), rec)
    assert f.verdict is Verdict.INSUFFICIENT and f.grounded


def test_count_and_filter_use_row_ids_and_filter_numbers_are_allowed():
    count = {**SUM, "operation": "count", "result": "3", "unit": None, "operands": []}
    assert check_calculation(claim_for("Count of rows where Status is held: 3", count), count).verdict is Verdict.SUPPORTED
    assert check_calculation(claim_for("Count of rows where Status is held: 4", count), count).verdict is Verdict.CONTRADICTED
    rec = {**count, "filters": [{"column": "On hand", "op": "lt", "value": "15"}]}
    assert check_calculation(claim_for("Count of rows where On hand is under 15: 3", rec), rec) .verdict is Verdict.SUPPORTED


def test_lookup_value_must_be_an_operand_value():
    rec = {"status": "answered", "operation": "lookup", "result": None, "unit": None, "verification": "verified",
           "row_ids": ["r1"], "operands": [operand(None, "3,173.77")], "filters": [{"column": "Order", "op": "eq", "value": "SO-4037"}]}
    assert check_calculation(claim_for("Amount (GBP): 3,173.77", rec), rec).verdict is Verdict.SUPPORTED
    assert check_calculation(claim_for("Amount (GBP): 3,137.77", rec), rec).verdict is Verdict.CONTRADICTED


def test_not_answered_record_is_insufficient():
    f = check_calculation(claim_for("Sum of Amount over 3 rows: 100.30 GBP", SUM), {**SUM, "status": "limitation"})
    assert f.verdict is Verdict.INSUFFICIENT
