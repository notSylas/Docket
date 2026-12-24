"""Source-bound answers: the application states which table a passage belongs to, and checks that the cited
passages contain the answer's figures, without ever swapping a citation (flag explicit_source_resolution)."""

from __future__ import annotations

from tests.unit._plain import plain

import json
from pathlib import Path

import pytest

import test_query_service as service_tests
from docket.core.config import Settings
from docket.knowledge.retrieval.resolver import ResolvedEvidence, format_location, printed_table_caption
from docket.intelligence.query.citations import source_check, source_note

CAPTION = "TABLE I-A. Selected Indicators, All FDIC-Insured Institutions*"
ROW = "|  | 2023 | 2022 | 2021 | 2020 | 2019 |\n|---|---|---|---|---|---|\n| Number of failed institutions | 5 | 0 | 0 | 4 | 4 |"


def _chunk(text=ROW, ident="a1", name="fdic.pdf", caption=CAPTION, location="Section: QUARTERLY; Table: " + CAPTION + " (page 8)"):
    return ResolvedEvidence(
        chunk_id=f"chk_{ident}", text=text, source_display_name=name, evidence_version_id="ev", heading=None,
        citation_label=f"[{name} #chk_{ident}]", context=[caption] if caption else [], location=location,
    )


# -- the location line comes from the stored caption --------------------------------------------------------------

def test_the_stored_caption_is_part_of_the_chunk_location():
    locator = json.dumps({"context": [CAPTION], "heading_path": ["QUARTERLY"]})
    where = format_location(file_name="fdic.pdf", heading="QUARTERLY", unit_kind="section", locator_json=locator,
                            page_start=8, page_end=8, chunk_ordinal=3)
    assert where == f"Section: QUARTERLY; Table: {CAPTION} (page 8)"
    plain = json.dumps({"heading_path": ["QUARTERLY"]})
    assert "Table:" not in format_location(file_name="fdic.pdf", heading="QUARTERLY", unit_kind="section",
                                           locator_json=plain, page_start=8, page_end=8, chunk_ordinal=3)


def test_only_a_table_style_caption_counts():
    assert printed_table_caption({"context": ["Table 2: BLEU scores"]}) == "Table 2: BLEU scores"
    assert printed_table_caption({"context": ["Table I-A shows that rates rose", "USD thousands"]}) is not None  # starts with Table <id>
    assert printed_table_caption({"context": ["Units: USD thousands"]}) is None
    assert printed_table_caption({}) is None and printed_table_caption({"context": "x"}) is None


# -- source_check -------------------------------------------------------------------------------------------------

def test_a_supported_value_gets_a_source_line_built_from_metadata():
    cited = [_chunk()]
    record = source_check("How many institutions failed in 2019 according to Table I-A?",
                          "The number of failed institutions in 2019 was 4 [fdic.pdf #chk_a1].", cited)
    assert record == {"sources": [f"fdic.pdf, {CAPTION} (page 8)"]}
    assert source_note(record) == f"\n\nCited source: fdic.pdf, {CAPTION} (page 8)"


def test_a_value_no_cited_passage_contains_is_reported_and_no_citation_is_substituted():
    other = _chunk(text="Article 6. 6.1 Rights to Background Inventions. No rights are conveyed.", ident="b2", caption=None, location=None)
    holder = _chunk(text="the other Party shall be provided thirty (30) days to review the proposed publication", ident="c3", caption=None, location=None)
    cited = [other]  # the passage that does hold the value is available but was not cited
    answer = "The other party gets thirty (30) days to review [nist.pdf #chk_b2]."
    record = source_check("How long does the other party get to review a publication?", answer, cited)
    assert record == {"unsupported": ["30"]}
    assert "none of the cited passages contains" in source_note(record)
    assert cited == [other] and holder.chunk_id not in source_note(record)  # nothing was swapped in


def test_a_table_the_cited_caption_does_not_carry_is_a_misattribution():
    record = source_check("How many failed in 2019 according to Table I-A?",
                          "The number is 4, found in Table II-C for 2019 [fdic.pdf #chk_a1].", [_chunk()])
    assert record["misattributed"] == {"named": ["II-C"], "cited_tables": ["I-A"]}
    assert "names Table II-C" in source_note(record) and "Table I-A" in source_note(record)


def test_naming_the_verified_table_is_not_a_misattribution():
    record = source_check("Q?", "In Table I-A the number of failed institutions in 2019 was 4 [fdic.pdf #chk_a1].", [_chunk()])
    assert "misattributed" not in record and "unsupported" not in record


def test_figures_that_are_only_in_the_question_do_not_count_as_support():
    record = source_check("What happened in 2019?", "Something happened in 2019 [x.pdf #chk_a1].", [_chunk(text="nothing relevant here", caption=None)])
    assert record is None


def test_spaced_and_comma_numbers_are_matched():
    cited = [_chunk(text="a score of 28 . 4 and 1,116,822 balances", caption=None, location=None)]
    assert source_check("Q?", "It reached 28.4 BLEU and 1,116,822 [x.pdf #chk_a1].", cited) is None


def test_a_derived_figure_is_fine_when_its_inputs_are_in_the_cited_passage():
    cited = [_chunk(text="| Commercial banks | 4,026 |\n| Savings institutions | 561 |", caption=None, location=None)]
    assert source_check("Q?", "4,026 minus 561 is 3,465 [x.pdf #chk_a1].", cited) is None


@pytest.mark.parametrize("answer", [
    "I can't give reliable values for 2019: its table row in fdic.pdf was not read cleanly from the PDF. [fdic.pdf #chk_a1]",
    "I could not give a reliable answer from this table. 4 [fdic.pdf #chk_a1]",
    "",
])
def test_guard_written_and_empty_answers_are_left_alone(answer):
    assert source_check("Q?", answer, [_chunk(text="unrelated")]) is None


def test_nothing_to_check_without_citations():
    assert source_check("Q?", "It was 4.", []) is None


# -- the service ----------------------------------------------------------------------------------------------------

def _run(migrated_sqlite_engine, tmp_path, request, monkeypatch, reply, flag, text):
    from test_table_rows import Replies

    monkeypatch.setattr(service_tests, "CHUNK_TEXT", text)
    built = request.getfixturevalue("built")
    gateway = Replies()
    table = service_tests._index_chunk(migrated_sqlite_engine, tmp_path, gateway, built)
    label = f"[report.pdf #{built['chunk_id'][:12]}]"
    gateway.replies = [reply.replace("[T]", label)]
    service = service_tests._service(migrated_sqlite_engine, table, gateway, built, settings=Settings(explicit_source_resolution=flag))
    return service.ask("What is the limit in units?"), label


built = service_tests.built


def test_with_the_flag_off_an_unsupported_answer_is_unchanged(migrated_sqlite_engine, tmp_path, request, monkeypatch):
    result, label = _run(migrated_sqlite_engine, tmp_path, request, monkeypatch, "The figure is 777 [T].", False, "The limit is 12 units.")
    # WP-2: a looked-up figure that no retrieved passage prints is invented, not misplaced: it is withdrawn whatever the source-check flag says
    assert result.abstained and "777" not in plain(result.answer) and "Not established" in result.answer and not result.doc_layer


def test_with_the_flag_on_an_unsupported_figure_is_noted_not_rewritten(migrated_sqlite_engine, tmp_path, request, monkeypatch):
    result, label = _run(migrated_sqlite_engine, tmp_path, request, monkeypatch, "The figure is 777 [T].", True, "The limit is 12 units.")
    # WP-2: the figure is in no retrieved passage at all, so the claim is withdrawn (it used to be kept with a note)
    assert result.abstained and "777" not in plain(result.answer) and "Not established" in result.answer
    assert result.doc_layer == {"source_check": {"unsupported": ["777"]}}


def test_with_the_flag_on_a_supported_figure_is_left_untouched(migrated_sqlite_engine, tmp_path, request, monkeypatch):
    result, label = _run(migrated_sqlite_engine, tmp_path, request, monkeypatch, "The limit is 12 [T].", True, "The limit is 12 units.")
    assert result.answer == f"The limit is 12 {label}." and not result.doc_layer
