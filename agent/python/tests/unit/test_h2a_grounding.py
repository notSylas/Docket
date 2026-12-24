"""H2-A plan-check grounding from source evidence (opt-in). Each acceptance has a refusing counterpart."""

import pytest

from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.plan import parse_plan
from docket.intelligence.tables.question import check_plan


def _table(columns, rows):
    cols = [{"id": f"c{i}", "name": n} for i, n in enumerate(columns)]
    return {"columns": cols, "rows": [
        {"id": f"r{j}", "cells": [{"column_id": f"c{i}", "value": v} for i, v in enumerate(r)], "passages": []}
        for j, r in enumerate(rows)]}


RECORD = {"identity": {"file_name": "hospital_admissions.csv"}}
HOSPITALS = _table(["hospital", "ward", "admissions_change_pct", "avg_stay_days"],
                   [["Northgate Hospital", "Maternity", "1", "5.0"], ["Riverside Hospital", "Oncology", "2", "6.0"],
                    ["Riverside Hospital", "Maternity", "3", "8.0"]])


def _plan(**kw):
    return parse_plan({"table": "T1", **kw})


def _check(plan, question, table=HOSPITALS, on=True):
    check_plan(plan, question, RECORD, table, source_grounding=on, wide_superlatives=True)  # production recovery config


LOOKUP = dict(operation="lookup", columns=["admissions_change_pct"], filters=[
    {"column": "hospital", "op": "eq", "value": "Riverside Hospital"}, {"column": "ward", "op": "eq", "value": "Oncology"}])


def test_shared_type_word_grounds_a_partial_name_that_is_unique_in_the_column():
    _check(_plan(**LOOKUP), "What was the admissions change pct for the Riverside oncology ward?")


def test_same_partial_name_is_refused_when_flag_is_off():
    with pytest.raises(Refusal) as e:
        _check(_plan(**LOOKUP), "What was the admissions change pct for the Riverside oncology ward?", on=False)
    assert "not in the question" in e.value.message


def test_partial_name_shared_by_two_values_is_not_grounded():
    table = _table(["hospital", "ward", "admissions_change_pct"], [
        ["Riverside Hospital", "Oncology", "1"], ["Riverside Clinic", "Oncology", "2"]])
    with pytest.raises(Refusal):
        _check(_plan(**LOOKUP), "What was the admissions change pct for the Riverside oncology ward?", table=table)


def test_omitted_words_that_are_not_shared_by_every_value_do_not_ground():
    table = _table(["hospital", "ward", "admissions_change_pct"], [
        ["Riverside Hospital", "Oncology", "1"], ["Northgate Clinic", "Oncology", "2"]])
    with pytest.raises(Refusal):
        _check(_plan(**LOOKUP), "What was the admissions change pct for the Riverside oncology ward?", table=table)


def test_a_different_name_is_never_grounded():
    plan = _plan(**{**LOOKUP, "filters": [{"column": "hospital", "op": "eq", "value": "Northgate Hospital"},
                                          {"column": "ward", "op": "eq", "value": "Oncology"}]})
    with pytest.raises(Refusal):
        _check(plan, "What was the admissions change pct for the Riverside oncology ward?")


MAX = dict(operation="max", column="avg_stay_days", filters=[{"column": "ward", "op": "eq", "value": "Maternity"}])


def test_max_over_a_stored_average_measure_is_allowed_when_the_question_names_it():
    _check(_plan(**MAX), "What was the longest average stay reported for any maternity ward record?")


def test_the_same_plan_is_refused_without_the_flag():
    with pytest.raises(Refusal) as e:
        _check(_plan(**MAX), "What was the longest average stay reported for any maternity ward record?", on=False)
    assert "asks for an average" in e.value.message


def test_max_over_a_column_that_is_not_an_average_of_the_named_thing_is_refused():
    plan = _plan(operation="max", column="admissions_change_pct", filters=[{"column": "ward", "op": "eq", "value": "Maternity"}])
    with pytest.raises(Refusal) as e:
        _check(plan, "What was the longest average stay reported for any maternity ward record?")
    assert "asks for an average" in e.value.message


def test_sum_is_not_an_average_even_over_an_average_column():
    plan = _plan(operation="sum", column="avg_stay_days", filters=[{"column": "ward", "op": "eq", "value": "Maternity"}])
    with pytest.raises(Refusal):  # a total of averages is not what 'average stay' asks for
        _check(plan, "What was the average stay for the maternity ward?")


# ---- unit suffixes ("_pct", "_g") read only when the table states its other units the same way ----
from docket.intelligence.tables.units import unit_info  # noqa: E402


def _info(columns, name, suffixes=True):
    table = _table(columns, [["1"] * len(columns)])
    for c in table["columns"]:
        c["header_path"] = [c["name"]]
    col = next(c for c in table["columns"] if c["name"] == name)
    return unit_info(table, col, table["rows"][0], table["rows"][0]["cells"][table["columns"].index(col)], suffix_units=suffixes)


def test_pct_suffix_is_percent_when_the_table_states_other_units_by_suffix():
    info = _info(["hospital", "avg_stay_days", "admissions_change_pct"], "admissions_change_pct")
    assert info.status == "stated" and info.unit.percent and "suffix" in info.sources[0]["origin"]


def test_g_suffix_is_grams_with_a_unit_suffix_convention_in_the_table():
    info = _info(["species", "flipper_length_mm", "body_mass_g"], "body_mass_g")
    assert info.status == "stated" and info.unit.measure == "g"


def test_suffix_with_no_convention_in_the_table_stays_unknown():
    assert _info(["species", "name", "body_mass_g"], "body_mass_g").status == "not_stated"
    assert _info(["species", "name", "change_pct"], "change_pct").status == "not_stated"


def test_plain_columns_stay_unknown():
    assert _info(["species", "flipper_length_mm", "score"], "score").status == "not_stated"


def test_suffix_reading_is_off_unless_enabled():
    assert _info(["species", "flipper_length_mm", "body_mass_g"], "body_mass_g", suffixes=False).status == "not_stated"
