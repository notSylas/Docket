"""The verification duties of the Rust core: parity with the Python reference for derivations and citations, the semantic checks
on operands, and what happens when the core is not there. No model, no store."""

from __future__ import annotations

import json
import random
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from docket.core.config import settings
from docket.intelligence.query import derivation
from docket.intelligence.query.citations import validate_citations
from docket.intelligence.tables import executor, semantics
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.units import Unit
from docket.knowledge.retrieval.authorization import evidence_scope
from docket.prompts.shared import ABSTENTION_PHRASE
from tests.isolation import development_docketd

_BINARY = development_docketd()
pytestmark = pytest.mark.skipif(_BINARY is None, reason="docketd is not built (cargo build -p docketd)")
_GOLDEN = json.loads((Path(__file__).parents[1] / "fixtures/parity/derivation.json").read_text())["cases"]


@pytest.fixture()
def mode(monkeypatch):
    def choose(name: str, binary: str | None = str(_BINARY)):
        monkeypatch.setattr(settings, "rust_execution", name)
        monkeypatch.setattr(settings, "rust_execution_bin", binary)

    yield choose
    executor._process.close()


def _verify(case: dict) -> dict:
    given = case["input"]
    found = derivation.verify(
        {Decimal(v) for v in given["stray"]}, answer_lines=given["answer_lines"], passage_texts=given["passage_texts"],
        question=given["question"], supported={Decimal(v) for v in given["supported"]}, asked={Decimal(v) for v in given["asked"]})
    return {"verified": {format(k, "f"): v.record() for k, v in found.verified.items()},
            "rejected": {format(k, "f"): v for k, v in found.rejected.items()}}


@pytest.mark.parametrize("name", ["python", "shadow", "rust"])
@pytest.mark.parametrize("case", [c for c in _GOLDEN if "stray" in c["input"]], ids=lambda c: c["name"])
def test_derivation_goldens_hold_in_every_mode(mode, name, case):
    mode(name)
    assert _verify(case) == case["expected"]


_WORDS = ("What is the total?", "What is the difference between the two?", "What percentage of the first is the second?",
          "What is the ratio per unit?", "What is the average?", "How much did it change?", "State the figure.",
          "How much larger was the total revenue of A than B?")
_UNITS = ("{}", "£{}", "${}m", "{}%", "{} thousand", "{} million", "GBP {}", "{} units", "{} MWh")


def _random_case(rng: random.Random) -> dict:
    values = [Decimal(rng.randint(1, 4000)).scaleb(-rng.choice((0, 0, 1, 2))) for _ in range(rng.randint(2, 6))]
    a, b = rng.sample(values, 2)
    result = rng.choice((a + b, a - b, a * b, a / b, a / b * 100, (a - b) / b * 100, sum(values) / len(values), a * b / 100,
                         sum(values), Decimal(rng.randint(1, 9999))))
    result = result.quantize(Decimal(1).scaleb(-rng.choice((0, 1, 2, 4))))
    if rng.random() < 0.2:
        result = result.scaleb(rng.choice((3, -3)))
    shared = rng.choice(_UNITS)
    written = [(rng.choice(_UNITS) if rng.random() < 0.15 else shared).format(format(v, "f")) for v in values]
    stated = (shared if rng.random() < 0.7 else rng.choice(_UNITS)).format(format(result, "f")) + rng.choice(("", "", "..."))
    working = rng.choice(("", f" ({a} + {b} = {result})", f" ({a} ÷ {b} = {result})", f" ({a} - {b} = {result})"))
    return {"input": {
        "stray": [format(result, "f")], "answer_lines": [f"The figures are {', '.join(written)}.", f"The result is {stated}{working}."],
        "passage_texts": [" ".join(f"Item {i}: {v}." for i, v in enumerate(values[1:]))], "question": rng.choice(_WORDS),
        "supported": [format(v, "f") for v in values], "asked": [format(values[0], "f")]}}


def test_random_derivations_agree_with_the_reference(mode):
    rng = random.Random(7)
    verified = rejected = 0
    for _ in range(1500):
        case = _random_case(rng)
        mode("python")
        expected = _verify(case)
        mode("rust")
        assert _verify(case) == expected, case["input"]
        verified += bool(expected["verified"])
        rejected += bool(expected["rejected"])
    assert verified > 150 and rejected > 100  # the generator reaches both outcomes


def test_a_derivation_is_not_accepted_when_the_core_is_unavailable(mode):
    case = next(c for c in _GOLDEN if c["name"] == "sum_two_passage_figures")
    mode("rust", "/bin/true")
    assert _verify(case) == {"verified": {}, "rejected": {}}


def _chunk(ident: str, label: str, version: str = "v"):
    return SimpleNamespace(chunk_id=ident, citation_label=label, evidence_version_id=version)


def test_citations_agree_and_count_a_passage_once(mode):
    offered = [_chunk("c1", "[a.pdf #c1]"), _chunk("c2", "[a.pdf #c2]"), _chunk("c1", "[a.pdf #c1]")]
    for answer in ("Ten. [a.pdf #c1]", "Ten [a.pdf #c2] and [a.pdf #c1].", "Ten. [made up #zz]", "Ten.", ABSTENTION_PHRASE, "",
                   "An [aside] and [x [y #1]."):
        mode("python")
        expected = validate_citations(answer, offered)
        mode("rust")
        assert validate_citations(answer, offered) == expected, answer
    assert validate_citations("Ten. [a.pdf #c1]", offered).cited_labels == ["[a.pdf #c1]"]


def test_one_label_for_two_passages_identifies_neither(mode):
    mode("rust")
    found = validate_citations("Ten. [a.pdf #c]", [_chunk("c1", "[a.pdf #c]"), _chunk("c2", "[a.pdf #c]")])
    assert found.uncited and found.unknown_citations == ["[a.pdf #c]"]


def test_an_unavailable_core_leaves_an_answer_uncited(mode):
    mode("rust", "/bin/true")
    assert validate_citations("Ten. [a.pdf #c1]", [_chunk("c1", "[a.pdf #c1]")]).uncited


def test_each_derivation_operand_names_the_passages_it_was_read_from(mode):
    mode("rust")
    sources = [("c1", "v", "North revenue 100."), ("c2", "v", "South revenue 200 and costs 50.")]
    args = dict(answer_lines=["North 100, South 200, costs 50.", "Combined revenue is 300.", "After costs 250."],
                passage_texts=[s[2] for s in sources], question="What is the combined figure?",
                supported={Decimal(v) for v in (50, 100, 200)}, asked=set(), sources=sources)
    found = derivation.verify({Decimal(300), Decimal(350)}, **args)
    assert found.verified[Decimal(300)].record()["operands"] == [
        {"value": "100", "from": "passage", "evidence": ["c1"]}, {"value": "200", "from": "passage", "evidence": ["c2"]}]
    for figure in found.verified.values():
        assert all(figure.evidence), figure.record()


@pytest.mark.parametrize("granted", [["other"], []])
def test_stale_or_ungranted_evidence_verifies_nothing(mode, granted):
    mode("rust")
    sources = [("c1", "v", "100 and 200")]
    args = dict(answer_lines=["100 and 200 make 300."], passage_texts=["100 and 200"], question="What is the total?",
                supported={Decimal(100), Decimal(200)}, asked=set(), sources=sources)
    assert derivation.verify({Decimal(300)}, **args).verified
    with evidence_scope(granted):
        assert not derivation.verify({Decimal(300)}, **args).verified
        found = validate_citations("Ten. [a.pdf #c1]", [_chunk("c1", "[a.pdf #c1]")])
        assert found.uncited and found.unknown_citations == ["[a.pdf #c1]"]


# -- the semantic checks on operands -------------------------------------------------------------------------------------------

_TABLE = {
    "id": "t",
    "columns": [{"id": "n", "name": "Company", "header_path": ["Company"]}, {"id": "u", "name": "Units", "header_path": ["Units"]},
                {"id": "r", "name": "Revenue", "header_path": ["Revenue"]}],
    "rows": [{"id": f"row{i}", "locator": {}, "cells": [{"column_id": "n", "value": name}]} for i, name in enumerate(("Acme", "Beta"))],
}


def _operand(entity: str, measure: str, period: str | None = None, ident: str = "a", version: str = "v", cited: str = "v"):
    return executor.operand(ident, Decimal(1), Unit(), version_id=version, entity=entity, measure=measure,
                            evidence=[{"id": "c1", "version_id": cited}], **({"period": period} if period else {}))


@pytest.mark.parametrize("operand, required, code", [
    (_operand("acme", "units"), {"required_entities": ["beta"]}, "entity_mismatch"),
    (_operand("acme", "units"), {"required_measures": ["revenue"]}, "unverified_data"),
    (_operand("acme", "units", "2025-Q1"), {"required_periods": ["2025-Q2"]}, "incomplete_data"),
    (_operand("acme", "units", cited="other"), {}, "unverified_data"),
])
def test_an_operand_for_something_else_is_refused(mode, operand, required, code):
    mode("rust")
    with pytest.raises(Refusal) as refused:
        executor.run("sum", lambda: None, lambda: ([operand], {"authorized_versions": ["v"], **required}))
    assert refused.value.code == code


def test_a_passage_behind_two_operands_is_evidence_once(mode):
    mode("rust")
    cells = [_operand("acme", "units", ident="a"), _operand("beta", "units", ident="b")]
    result, record = executor.run("sum", lambda: None, lambda: (cells, {
        "authorized_versions": ["v"], "required_measures": ["units"], "required_entities": ["acme", "beta"]}))
    assert result.value == "2" and result.evidence == ["c1"] and record["checked"]["required_measures"] == ["units"]


def test_requirements_come_from_the_plan_and_the_question_not_the_operands():
    columns = _TABLE["columns"][1:2]
    assert semantics.requirements("What are the Units of Acme?", _TABLE, columns, [{}]) == {
        "required_measures": ["units"], "required_entities": ["acme"]}
    assert semantics.requirements("Total units", _TABLE, columns, [{}]) == {"required_measures": ["units"]}


@pytest.mark.parametrize("question, periods", [
    ("Total for January 2025 and March 2025", ["2025-01", "2025-03"]),
    ("Change from Q1 2025 to Q2 2025", ["2025-Q1", "2025-Q2"]),
    ("Total from January to March 2025", []),
    ("Revenue in March", []),
    ("Compare the first and second quarters of 2025", []),
    ("What may the total be?", []),
])
def test_periods_are_required_only_when_each_is_named_with_its_year(question, periods):
    assert semantics.asked_periods(question) == periods
