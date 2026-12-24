"""Answers about a named table row stay on that row (`docket.intelligence.query.table_rows`)."""

from __future__ import annotations

from tests.unit._plain import plain

from pathlib import Path

import pytest

import test_query_service as service_tests
from docket.core.config import Settings
from docket.inference.providers.gateway import FakeInferenceGateway
from docket.knowledge.retrieval.resolver import ResolvedEvidence
from docket.intelligence.query import table_rows
from docket.intelligence.query.prompts import ABSTENTION_PHRASE

HEADING = "| Ref | Balance | Change | Units | Closed |\n|---|---|---|---|---|\n"
ROWS = [
    "| N-2091 | 557,100 | -39.2% | 1,501,207 | no |",
    "| N-2092 | 96,913 | -37.8% | 6,515,419 | n/a |",
    "| N-2093 | -57,111 | -30.1% | 467,946 | yes |",
    "| N-2094 | 181,189 |  |  | yes |",
    "| N-2095 | 796,425 | -34.5% | 5,856,123 | n/a |",
    "| N-2096 | 461,342 | 21.0% | 7,323,449 | n/a |",
    "| N-2097 | 648,067 | -13.6% | 5,532,767 | no |",
]
TABLE = HEADING + "\n".join(ROWS)
QUESTION = "For ref N-2097, what are the change, units, closed?"


def _chunk(text=TABLE, name="register.pdf", ident="a1", label=None):
    return ResolvedEvidence(
        chunk_id=f"chk_{ident}", text=text, source_display_name=name, evidence_version_id="ev",
        heading=None, citation_label=label or f"[{name} #chk_{ident}]",
    )


def test_the_named_row_is_copied_with_its_headings_and_tag():
    named = table_rows.named_rows(QUESTION, [_chunk()])
    assert [row.cells[0] for _, row in named.rows] == ["N-2097"] and not named.damaged
    note = table_rows.note(named)
    assert "[register.pdf #chk_a1]\nRef: N-2097; Balance: 648,067; Change: -13.6%; Units: 5,532,767; Closed: no" in note
    assert "N-2096" not in note


@pytest.mark.parametrize("question", [
    "Which refs are closed?",                      # names no row
    "For ref N-9999, what are the units?",         # not in the evidence
    "What changed in version 2.5?",
])
def test_a_question_naming_no_row_adds_nothing(question):
    assert table_rows.note(table_rows.named_rows(question, [_chunk()])) == ""


def test_only_pdf_tables_are_read():
    for name in ("register.csv", "register.md", "register.xlsx", "register.docx"):
        assert table_rows.named_rows(QUESTION, [_chunk(name=name)]) == table_rows.NamedRows()


def test_a_name_shared_by_many_rows_is_a_filter_not_a_row():
    text = "| Code | Depot |\n|---|---|\n" + "\n".join(f"| X-{i} | Aldwick |" for i in range(1000, 1006))
    assert not table_rows.named_rows("List every code in Aldwick.", [_chunk(text)]).rows


def test_a_row_can_be_named_by_its_first_cell_without_digits():
    text = "| Plant | Headcount |\n|---|---|\n| Aldwick | 214 |\n| Brenmoor | 187 |"
    named = table_rows.named_rows("What is the headcount at Brenmoor?", [_chunk(text)])
    assert [row.cells for _, row in named.rows] == [("Brenmoor", "187")]


def test_a_name_alone_does_not_pick_a_row():
    text = "| Reed's, Inc. | Full Sail Brewing |\n|---|---|\n| Reed's, Inc. | Full Sail Brewing |\n| By: | By: |"
    assert not table_rows.named_rows("What exclusivity does Reed's, Inc. grant?", [_chunk(text)]).rows
    assert not table_rows.named_rows("Does Reed's, Inc. grant the company exclusivity?", [_chunk(text)]).rows
    plants = "| Plant | Headcount |\n|---|---|\n| Aldwick | 214 |\n| Brenmoor | 187 |"
    assert not table_rows.named_rows("Where is Brenmoor?", [_chunk(plants)]).rows


def test_a_data_row_used_as_heading_never_labels_values():
    text = "| N-2047 | 327,105 |\n|---|---|\n| N-2096 | 461,342 |\n| N-2097 | 648,067 |"
    named = table_rows.named_rows(QUESTION, [_chunk(text)])
    assert table_rows.shown(named.rows[0][1]) == "| N-2097 | 648,067 |"
    # ...and that top row is still a row that can be asked about.
    assert table_rows.named_rows("What about N-2047?", [_chunk(text)]).rows


def test_overlapping_passages_count_a_row_once_and_keep_the_first_tag():
    named = table_rows.named_rows(QUESTION, [_chunk(ident="a1"), _chunk(ident="b2")])
    assert [row.label for _, row in named.rows] == ["[register.pdf #chk_a1]"]


def _parts(bad):
    good = [f"| SL-10{i:02d} | Seal type A{i} | {i + 3} | {i}.50 | B1-{i % 8 + 1} |" for i in range(10, 22)]
    return "| Part | Description | Stock | Cost | Bin |\n|---|---|---|---|---|\n" + "\n".join([*good, bad])


@pytest.mark.parametrize("row", [
    "| SL-1001 SL-1002 | Seal type B1 | 7 | 4.50 | B1-2 |",        # two rows merged
    "| SL-1001 | Seal type B1 | 22 9 | 4.50 | B1-2 |",             # two numbers in one cell
    "| SL-1001 | Seal type B1 | 7 | 388.24 65.23 | B1-2 |",
    "| SL-1001 | Seal type B1 | 7 | 4.50 | B1-2 B4-1 |",
    "| SL-1001 |  |  |  | B1-2 |",                                  # most of the row lost
])
def test_a_plainly_damaged_row_is_not_given_to_the_model_as_the_answer(row):
    named = table_rows.named_rows("What is the stock for SL-1001?", [_chunk(_parts(row))])
    assert named.damaged and not named.rows
    answer = table_rows.unreadable_answer(named)
    assert "can't give reliable values for SL-1001" in answer and "[register.pdf #chk_a1]" in answer
    assert "4.50" not in plain(answer) and "388.24" not in plain(answer)


@pytest.mark.parametrize("row", [
    "| SL-1001 | Valve seat type B1 | 7 | 4.50 | B1-2 |",   # free text varies in length
    "| SL-1001 | Seal type B1 |  | 4.50 | B1-2 |",          # one blank cell
    "| SL-1001 | Seal | 7 | 4.50 | B1-2 |",
])
def test_ordinary_variation_is_not_damage(row):
    named = table_rows.named_rows("What is the stock for SL-1001?", [_chunk(_parts(row))])
    assert named.rows and not named.damaged


def test_two_word_values_in_a_one_word_column_need_both_words_to_be_values():
    cities = ["Aldwick", "Brenmoor", "Corvale", "Dunmere", "Eastholt", "Fernby", "Gorsey", "Halmere", "Aldwick", "Corvale"]
    def table(last):
        rows = [f"| JB-70{i:02d} | {city} |" for i, city in enumerate(cities, 10)]
        return "| Code | Owner |\n|---|---|\n" + "\n".join([*rows, f"| JB-7001 | {last} |"])
    ask = "Who owns JB-7001?"
    assert table_rows.named_rows(ask, [_chunk(table("Corvale Dunmere"))]).damaged
    assert table_rows.named_rows(ask, [_chunk(table("New Haven"))]).rows


def _stray(answer, question=QUESTION, chunks=None):
    chunks = chunks or [_chunk()]
    return table_rows.stray_values(question, answer, table_rows.named_rows(question, chunks), chunks)


def test_values_from_the_neighbouring_row_are_found():
    wrong = "For ref N-2097, the change is 21.0%, units 7,323,449, closed n/a [register.pdf #chk_a1]."
    assert _stray(wrong) == ["21%", "7323449"]


def test_one_borrowed_value_is_enough():
    assert _stray("N-2097: change -13.6%, units 7323449 [register.pdf #chk_a1]") == ["7323449"]


@pytest.mark.parametrize("answer", [
    "For ref N-2097, the change is -13.6%, the units are 5,532,767, closed no [register.pdf #chk_a1].",
    "N-2097 changed -13.60% to 5532767 units. See page 2. [register.pdf #chk_a1]",
    "Unlike N-2096 at 21.0%, N-2097 changed -13.6% [register.pdf #chk_a1].",   # the other row is named
    "N-2097 changed -13.6%, a difference of 4,000 from the plan [register.pdf #chk_a1].",  # not a table value
    "1. Change: -13.6%\n2. Units: 5,532,767 [register.pdf #chk_a1]",
])
def test_the_rows_own_values_are_accepted(answer):
    assert _stray(answer) == []


def test_numbers_printed_outside_tables_or_in_the_question_are_accepted():
    chunks = [_chunk(), _chunk("The limit is 461,342 for the year.", ident="b2")]
    assert _stray("N-2097 stays under 461,342 [register.pdf #chk_b2]", chunks=chunks) == []
    assert _stray("N-2097 is not 21.0% [register.pdf #chk_a1]", question="Is N-2097 at 21.0%?") == []


def test_the_cited_passage_must_hold_the_row():
    chunks = [_chunk(), _chunk(HEADING + "| N-2001 | 1 | 1.0% | 1 | no |", ident="b2")]
    named = table_rows.named_rows(QUESTION, chunks)
    assert table_rows.cites_the_row(["[register.pdf #chk_a1]"], named, chunks)
    assert not table_rows.cites_the_row(["[register.pdf #chk_b2]"], named, chunks)
    assert table_rows.cites_the_row(["[register.pdf #chk_a1]", "[register.pdf #chk_b2]"], named, chunks)


# -- through the query service ------------------------------------------------


class Replies(FakeInferenceGateway):
    def __init__(self):
        super().__init__()
        self.replies: list[str] = []

    def generate(self, *, system, prompt, **kwargs):
        super().generate(system=system, prompt=prompt, **kwargs)
        return self.replies.pop(0)


@pytest.fixture()
def ask(migrated_sqlite_engine, tmp_path: Path, monkeypatch, request):
    def run(question, replies, text=TABLE, grounding=True, years_need_table=False, **kwargs):
        monkeypatch.setattr(service_tests, "CHUNK_TEXT", text)
        built = request.getfixturevalue("built_table")
        gateway = Replies()
        table = service_tests._index_chunk(migrated_sqlite_engine, tmp_path, gateway, built)
        label = f"[report.pdf #{built['chunk_id'][:12]}]"
        gateway.replies = [reply.replace("[T]", label) for reply in replies]
        service = service_tests._service(
            migrated_sqlite_engine, table, gateway, built, settings=Settings(table_row_grounding=grounding, table_row_years_need_table=years_need_table),
        )
        return service.ask(question, **kwargs), gateway, label

    return run


@pytest.fixture()
def built_table(request):
    return request.getfixturevalue("built")


built = service_tests.built

RIGHT = "N-2097: change -13.6%, units 5,532,767, closed no [T]."
WRONG = "N-2097: change 21.0%, units 7,323,449, closed n/a [T]."


@pytest.mark.without_publication_gate
def test_a_right_answer_is_kept_and_the_row_was_in_the_prompt(ask):
    result, gateway, label = ask(QUESTION, [RIGHT])
    assert result.answer == RIGHT.replace("[T]", label) and not result.abstained
    assert len(gateway.generate_calls) == 1
    assert f"{label}\nRef: N-2097; Balance: 648,067" in gateway.generate_calls[0]["prompt"]


@pytest.mark.without_publication_gate
def test_a_wrong_row_answer_is_generated_once_more(ask):
    result, gateway, label = ask(QUESTION, [WRONG, RIGHT])
    assert result.answer == RIGHT.replace("[T]", label)
    assert len(gateway.generate_calls) == 2 and "21%" in gateway.generate_calls[1]["prompt"]


def test_if_it_strays_again_the_row_itself_is_quoted(ask):
    result, gateway, label = ask(QUESTION, [WRONG, WRONG])
    assert len(gateway.generate_calls) == 2
    assert "7,323,449" not in plain(result.answer)
    assert "Ref: N-2097; Balance: 648,067; Change: -13.6%" in result.answer and label in result.answer
    assert [c.citation_label for c in result.citations] == [label]


def test_a_damaged_row_is_answered_with_a_limitation_without_the_model(ask):
    result, gateway, label = ask("What is the stock for SL-1001?", [], text=_parts("| SL-1001 | Seal type B1 | 22 9 | 4.50 | B1-2 |"))
    assert gateway.generate_calls == []
    assert "can't give reliable values for SL-1001" in result.answer and "22 9" not in result.answer
    assert [c.citation_label for c in result.citations] == [label] and not result.abstained


def test_an_abstention_is_left_alone(ask):
    result, gateway, _ = ask(QUESTION, [ABSTENTION_PHRASE])
    assert result.abstained and len(gateway.generate_calls) == 1


@pytest.mark.without_publication_gate
def test_a_checked_answer_is_not_streamed_before_the_check(ask):
    shown: list[str] = []
    result, *_ = ask(QUESTION, [WRONG, RIGHT], on_delta=shown.append)
    assert shown == [] and "7,323,449" not in plain(result.answer)


def test_switched_off_nothing_changes(ask):
    result, gateway, label = ask(QUESTION, [WRONG], grounding=False)
    # The row-grounding mechanism stays off: one generation and no row-grounding prompt block. The answer text is the model's
    # own; the independent verification engine (cell binding, WP-2) may still append a "Not established" line to it.
    # P0-A: the verification engine (cell binding) is authoritative: the figure it names as unbound is withdrawn from the answer.
    assert len(gateway.generate_calls) == 1 and "7,323,449" not in plain(result.answer) and "Not established" in result.answer
    assert "Rows named in the question" not in gateway.generate_calls[0]["prompt"]


def test_the_prompt_is_unchanged_when_no_row_is_named(ask):
    _, gateway, _ = ask("Which refs are closed?", ["Some [T]."])
    assert "Rows named in the question" not in gateway.generate_calls[0]["prompt"]


@pytest.mark.parametrize("mode", ["fast", "agent"])
def test_damaged_row_finalization_still_fails_closed_if_evidence_disappears(mode):
    from types import SimpleNamespace

    from docket.knowledge.retrieval.resolver import ChunkNotFoundError
    from docket.intelligence.query.classifier import QueryMode
    from docket.intelligence.query.service import QueryService

    def missing(ids):
        raise ChunkNotFoundError(ids[0])

    service = QueryService.__new__(QueryService)
    service._settings = Settings()
    service._resolver = SimpleNamespace(resolve_many=missing)
    service._gateway = Replies()
    chunk = _chunk(_parts("| SL-1001 | Seal type B1 | 22 9 | 4.50 | B1-2 |"))
    result = service._finalize_answer(
        question="What is the stock for SL-1001?", answer="Unsafe model answer",
        resolved=[chunk], mode=QueryMode(mode), retry_system="", retry_prompt="",
        required=[("ev",), ("other",)],
    )
    assert result.abstained and result.answer == ABSTENTION_PHRASE
    assert result.validation_warnings == ["cited evidence is no longer available"]
    assert result.citations == [] and result.completeness is None
    assert service._gateway.generate_calls == []


# -- a year in a prose question does not make a table row required (table_row_years_need_table) ---------------------

YEARS = "| Year | Revenue | Margin | Units | Note |\n|---|---|---|---|---|\n" + "\n".join(
    f"| {year} | {10 + n}.5 | {n}.2% | {1000 + n} | ok |" for n, year in enumerate(range(2015, 2024))
)
YEARS_DAMAGED = YEARS + "\n| 2024 | 33.5 | 4.1% 7.7% | 1011 | ok |"
PROSE_Q = "What did the letter say about revenue in 2021?"
TABLE_Q = "In the table, what was the revenue for 2021?"


def test_a_year_alone_names_a_row_only_when_the_question_is_about_a_table():
    chunks = [_chunk(YEARS)]
    assert table_rows.named_rows(PROSE_Q, chunks).rows  # existing behaviour, unchanged by default
    assert not table_rows.named_rows(PROSE_Q, chunks, years_need_table=True).rows
    assert table_rows.named_rows(TABLE_Q, chunks, years_need_table=True).rows
    assert table_rows.named_rows("What is on the 2021 row?", chunks, years_need_table=True).rows


def test_identifiers_are_unaffected_by_the_year_rule():
    named = table_rows.named_rows(QUESTION, [_chunk()], years_need_table=True)
    assert [row.cells[0] for _, row in named.rows] == ["N-2097"]
    damaged = table_rows.named_rows("What is the stock for SL-1001?", [_chunk(_parts("| SL-1001 | Seal type B1 | 22 9 | 4.50 | B1-2 |"))], years_need_table=True)
    assert damaged.damaged and not damaged.rows


def test_a_damaged_year_row_is_ignored_for_a_prose_question_but_still_terminal_for_a_table_question():
    chunks = [_chunk(YEARS_DAMAGED)]
    ask_year = "2024"
    assert table_rows.named_rows(f"What did the letter say about {ask_year}?", chunks).damaged  # existing behaviour
    assert not table_rows.named_rows(f"What did the letter say about {ask_year}?", chunks, years_need_table=True).damaged
    assert table_rows.named_rows(f"In the table, what was the margin for {ask_year}?", chunks, years_need_table=True).damaged


def test_prose_answer_is_not_refused_when_an_unrelated_table_holds_the_year(ask):
    prose = "Revenue rose to 99.9 in 2021 [T]."  # a number that is not in the table: withdrawn (WP-2), never a refusal from the row guard
    shared = "Revenue in 2021 was 1000 units, as in the 2022 row [T]."  # 1000 is in another row of the table
    flag_off, _, label = ask(PROSE_Q, [shared, shared], text=YEARS)
    assert flag_off.answer.startswith("I could not give a reliable answer from this table")
    result, gateway, _ = ask(PROSE_Q, [shared], text=YEARS, years_need_table=True)
    assert result.answer.startswith(shared.replace("[T]", label)) and len(gateway.generate_calls) == 1  # a note may follow (WP-2 selection check)
    assert "Rows named in the question" not in gateway.generate_calls[0]["prompt"]
    # WP-2: 99.9 is in no passage, so a looked-up figure like it is withdrawn rather than kept
    assert ask(PROSE_Q, [prose], text=YEARS, years_need_table=True)[0].abstained


def test_a_question_that_depends_on_the_table_is_still_checked(ask):
    wrong = "Revenue for 2021 was 16.5 with units 1007 [T]."  # values of the 2022 row
    result, gateway, _ = ask(TABLE_Q, [wrong, wrong], text=YEARS, years_need_table=True)
    assert len(gateway.generate_calls) == 2
    assert result.answer.startswith("I could not give a reliable answer from this table")


@pytest.mark.without_publication_gate
def test_damaged_year_row_prose_question_reaches_the_model_and_table_question_does_not(ask):
    result, gateway, _ = ask("What did the letter say about 2024?", ["It said little [T]."], text=YEARS_DAMAGED, years_need_table=True)
    assert len(gateway.generate_calls) == 1 and result.answer.startswith("It said little")
    result, gateway, _ = ask("In the table, what was the margin for 2024?", [], text=YEARS_DAMAGED, years_need_table=True)
    assert gateway.generate_calls == [] and "can't give reliable values for 2024" in result.answer


# -- a year never names a column-heading row, even when the question names its table ---------------------------------

SERIES_Q = "How many institutions failed in 2019 according to Table I-A?"


def test_a_year_in_a_column_heading_row_is_not_a_named_row_when_the_flag_is_on():
    chunks = [_chunk("|  | 2023 | 2022 | 2021 | 2020 | 2019 |\n|---|---|---|---|---|---|\n" + "\n".join(
        f"| Measure {n} | {n}.1 | {n}.2 | {n}.3 | {n}.4 | {n}.5 |" for n in range(1, 9)))]
    assert not table_rows.named_rows(SERIES_Q, chunks).rows  # a heading row of years is never a named row (it was the false refusal)
    assert not table_rows.named_rows(SERIES_Q, chunks, years_need_table=True).rows


def test_heading_row_with_dated_labels_is_not_named():
    text = ("| (dollar figures) | Dec. 31 2023 | Dec. 31 2023 | Dec. 31 2022 |\n|---|---|---|---|\n"
            + "\n".join(f"| Item {n} | {n}.1 | {n}.2 | {n}.3 |" for n in range(1, 8)))
    q = "What was the amount at the end of 2023 in Table II-A?"
    default = table_rows.named_rows(q, [_chunk(text)])
    assert default.rows or default.damaged  # default: the heading row is named (and refused as "read badly")
    flagged = table_rows.named_rows(q, [_chunk(text)], years_need_table=True)
    assert not flagged.rows and not flagged.damaged


def test_a_row_labelled_by_its_year_is_still_named_for_a_table_question():
    chunks = [_chunk(YEARS)]
    assert table_rows.named_rows(TABLE_Q, chunks, years_need_table=True).rows
    assert table_rows.named_rows("What is on the 2021 row?", chunks, years_need_table=True).rows


def test_a_damaged_row_named_by_identifier_is_still_refused_with_year_headings():
    heading = "| Ref | 2023 | 2022 | 2021 |\n|---|---|---|---|\n"
    rows = "\n".join(f"| N-20{n}0 | {n}.1 | {n}.2 | {n}.3 |" for n in range(10, 17))
    text = heading + rows + "\n| N-2099 | 5.1 5.2 | 7.2 | 8.3 |"
    named = table_rows.named_rows("In the table, what is N-2099 for 2022?", [_chunk(text)], years_need_table=True)
    assert named.damaged and not named.rows


def test_a_heading_row_with_two_years_fused_in_one_cell_is_not_named():
    text = ("|  | 2022 2020 | 9.34 10.17 | Note |\n|---|---|---|---|\n"
            + "\n".join(f"| Item {n} | {n}.1 | {n}.2 | {n}.3 |" for n in range(1, 8)))
    q = "What was the return on equity in 2020 in Table I-A?"
    default = table_rows.named_rows(q, [_chunk(text)])
    assert default.rows or default.damaged  # default: the heading row is named (and refused as "read badly")
    flagged = table_rows.named_rows(q, [_chunk(text)], years_need_table=True)
    assert not flagged.rows and not flagged.damaged
