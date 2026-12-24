"""Numbering, section nesting and derived values: pure functions."""

from __future__ import annotations

import pytest

from docket.documents.parsing.structure import build_sections, join_page_fragment, read_numbering
from docket.documents.parsing.values import derive_value
from docket.documents.structure.passages import StoredChunk, _TextIndex


@pytest.mark.parametrize(("text", "number", "title"), [
    ("ARTICLE 2. GRANT OF RIGHTS", "2", "GRANT OF RIGHTS"),
    ("Article IV - Term", "IV", "Term"),
    ("Section 7.2 Termination. Either party may", "7.2", "Termination"),
    ("2.5 Non-Compete Covenant . During the Term", "2.5", "Non-Compete Covenant"),
    ("1.1 ' Affiliate ' of a Party means", "1.1", "' Affiliate ' of a Party means"),
    ("4. Payment. The buyer pays", "4", "Payment"),
    ("(a) Composition . The committee", "(a)", "Composition"),
    ("(iv) periodically discuss;", "(iv)", None),
])
def test_clause_openings_are_read(text, number, title):
    found = read_numbering(text)
    assert (found["number"], found["title"]) == (number, title)


@pytest.mark.parametrize("text", [
    "Section 3.3 of the Agreement applies.",
    "Article 5 shall survive termination.",
    "2.5 percent of Net Sales is payable.",
    "2026 was the first year.",
    "3.5",
    "The Parties agree as follows.",
])
def test_cross_references_and_figures_are_not_clauses(text):
    assert read_numbering(text) is None


def _tree(*texts):
    blocks = [{"kind": "heading" if t.isupper() else "paragraph", "text": t, "parser_level": 1} for t in texts]
    sections = build_sections(blocks)
    return {
        s["number"] or s["label"]: (
            None if s["parent"] is None else sections[s["parent"]]["number"] or sections[s["parent"]]["label"],
            (s["first_block"], s["end_block"]),
        )
        for s in sections
    }


def test_nesting_follows_numbering_when_headings_are_flat():
    tree = _tree(
        "ARTICLE 3. GOVERNANCE", "3.1 Committee . Established.", "(a) Composition . Members.",
        "(b) Duties . The committee shall:", "(i) review;", "(ii) approve.", "Closing sentence.",
        "3.2 Meetings . Quarterly.", "SIGNATURES", "Signed.",
    )
    assert tree["3.1"] == ("3", (1, 7))
    assert tree["(a)"] == ("3.1", (2, 3))
    assert tree["(b)"] == ("3.1", (3, 7))
    assert tree["(ii)"][0] == "(b)"
    assert tree["3.2"] == ("3", (7, 8))
    assert tree["SIGNATURES"] == (None, (8, 10))


def test_i_after_h_is_a_letter_not_a_roman_numeral():
    tree = _tree("5.1 List . These:", "(g) Seventh.", "(h) Eighth.", "(i) Ninth.", "(j) Tenth.")
    assert {n: tree[n][0] for n in ("(g)", "(h)", "(i)", "(j)")} == dict.fromkeys(("(g)", "(h)", "(i)", "(j)"), "5.1")


def test_an_article_title_in_a_second_heading_keeps_its_clauses():
    blocks = [{"kind": k, "text": t, "parser_level": 1} for k, t in (
        ("heading", "ARTICLE 9"), ("furniture", "12"), ("heading", "MISCELLANEOUS"),
        ("paragraph", "Section 9.1 Amendment. In writing."),
    )]
    article, clause = build_sections(blocks)
    assert (article["number"], article["title"]) == ("9", "MISCELLANEOUS")
    assert clause["parent"] == article["index"] and blocks[2]["section"] == article["index"]


def test_bare_and_zero_numbered_headings_nest_by_their_numbers():
    blocks = [{"kind": k, "text": t, "parser_level": 1} for k, t in (
        ("heading", "10.0 Confidentiality"), ("heading", "10.1"), ("paragraph", "(a) keep it secret;"),
        ("heading", "'Materials' is defined in Section 2.17."), ("paragraph", "10.2 Return. On request."),
    )]
    sections = build_sections(blocks)
    parents = {s["number"]: None if s["parent"] is None else sections[s["parent"]]["number"] for s in sections}
    assert parents == {"10.0": None, "10.1": "10.0", "(a)": "10.1", "10.2": "10.0"}
    assert read_numbering("10.1") is None  # outside a heading it may be a value


def test_page_furniture_belongs_to_no_section():
    blocks = [
        {"kind": "paragraph", "text": "2.1 Grant . Begins here and"},
        {"kind": "furniture", "text": "Page 4"},
        {"kind": "paragraph", "text": "carries on here."},
    ]
    build_sections(blocks)
    assert [b["section"] for b in blocks] == [0, None, 0]


@pytest.mark.parametrize(("text", "expected"), [
    ("1,250.50", {"type": "number", "number": "1250.50"}),
    ("(1,000)", {"type": "number", "number": "-1000"}),
    ("-$45.5", {"type": "number", "number": "-45.5", "currency": "$"}),
    ("12.5%", {"type": "number", "number": "12.5", "percent": True}),
    ("2026-02-28", {"type": "date", "date": "2026-02-28"}),
    ("007", None), ("1.234,5", None), ("1,23,456", None), ("03/04/2026", None),
    ("2026-02-30", None), ("(5", None), ("about 5", None), ("", None), (None, None),
])
def test_only_unambiguous_values_are_derived(text, expected):
    assert derive_value(text) == expected


def _chunks(*texts):
    return [StoredChunk(f"c{i}", i, t, {}) for i, t in enumerate(texts)]


def test_a_block_cut_between_chunks_without_overlap_is_fully_linked():
    words = [f"w{i}" for i in range(40)]
    index = _TextIndex(_chunks(" ".join(["intro", *words[:3]]), " ".join(words[3:37]), " ".join(words[37:])))
    assert index.find(" ".join(words)) == (["c0", "c1", "c2"], 1.0)


def test_text_that_is_not_in_the_passages_is_reported_missing():
    index = _TextIndex(_chunks("alpha beta gamma delta epsilon zeta eta theta"))
    ids, coverage = index.find("alpha beta gamma delta epsilon zeta and then entirely other words follow")
    assert ids == ["c0"] and coverage < 0.6
    assert index.find("nothing like it") == ([], 0.0)


def test_a_repeated_short_phrase_far_from_the_last_match_is_not_guessed():
    index = _TextIndex(_chunks("Total 5", *["filler words here now"] * 100, "Total 5"))
    index.cursor = 25
    assert index.find("Total 5") == ([], 0.0)


def _row(*values):
    return {"locator": {"page": 1}, "cells": [
        {"column": i, "value": v, "locator": {}} for i, v in enumerate(values)]}


def test_a_wrapped_remainder_is_joined_and_the_extracted_parts_are_kept():
    previous = _row("PN-1", "Gasket type", "36", "158.69")
    assert join_page_fragment(previous, _row("", "69", "", ""), 4)
    cell = previous["cells"][1]
    assert (cell["value"], cell["joined_value"]) == ("Gasket type", "Gasket type 69")
    assert [c["value"] for c in cell["continuation"]] == ["69"]
    assert previous["continued"][0]["basis"] == "inferred from a page break"


@pytest.mark.parametrize("first", [
    ("PN-2", "", "", ""),  # starts a row of its own
    ("", "Subtotal", "12", ""),  # half or more of the columns filled
    ("", "", "", "note"),  # nothing above it to continue
    ("", "", "", ""),
])
def test_other_sparse_rows_stay_separate(first):
    previous = _row("PN-1", "Gasket", "36", "")
    assert not join_page_fragment(previous, _row(*first), 4)
    assert "continued" not in previous
