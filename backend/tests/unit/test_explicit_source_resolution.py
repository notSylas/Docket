"""A question that names its source is held to it (flag explicit_source_resolution): tables by printed identifier,
documents by the words of their file names. Deterministic, no model."""

from __future__ import annotations

import json

from sqlalchemy import Engine, text

from docket.core.config import Settings
from docket.infra.index.base import ChunkRecord
from docket.infra.retrieval.hybrid import RankedChunk, named_tables, resolve_explicit_tables
from docket.services.documents.identity_first import Candidate, file_name_resolution

from test_hybrid_retrieval import _insert_metadata

BODY = "|  | 2023 | 2022 |\n|---|---|---|\n| {label} | {a} | {b} |"


def _unit(version, unit, caption, bodies=("Return on equity (%)",), foot=True, context=True, heading=None):
    """caption chunk, one table chunk per label, a footnote; ordinals continue per unit."""
    texts = [f"## SECTION {caption}"] + [BODY.format(label=b, a="11.5", b="12.1") for b in bodies]
    if foot:
        texts.append("* Excludes insured branches.")
    return unit, caption, heading or "SECTION", context, [
        ChunkRecord(chunk_id=f"{unit}_c{i}", source_id="src_1", evidence_version_id=version, evidence_unit_id=unit,
                    chunk_recipe_id="rcp_1", ordinal=i, heading=heading or "SECTION", text=body, content_hash=f"h_{unit}_{i}")
        for i, body in enumerate(texts)
    ]


def _library(engine: Engine, units, *, hashes=None, paths=None):
    records = [r for u in units for r in u[4]]
    _insert_metadata(engine, records)
    with engine.begin() as conn:
        for unit, caption, heading, context, recs in units:
            loc = {"context": [caption] if context else [], "heading_path": [heading]}
            conn.execute(text("UPDATE evidence_units SET locator_json = :j, heading = :h WHERE id = :u"),
                         {"j": json.dumps(loc), "h": heading if context else caption, "u": unit})
        for version, h in (hashes or {}).items():
            conn.execute(text("UPDATE evidence_versions SET content_hash = :h WHERE id = :v"), {"h": h, "v": version})
        for version, path in (paths or {}).items():
            conn.execute(text("UPDATE evidence_versions SET file_path = :p WHERE id = :v"), {"p": path, "v": version})
    return records


def _ranked(*ids):
    return [RankedChunk(chunk_id=i, score=1.0 - n / 100) for n, i in enumerate(ids)]


def _two_docs(engine, same_content=False, ident_b="Table I-A. Selected Indicators"):
    ua = _unit("ev_a", "eu_a", "Table I-A. Selected Indicators")
    ub = _unit("ev_b", "eu_b", ident_b)
    # give the second document its own chunk ids
    for r in ub[4]:
        object.__setattr__(r, "source_id", "src_1")
    hashes = {"ev_a": "H", "ev_b": "H" if same_content else "G"}
    return _library(engine, [ua, ub], hashes=hashes, paths={"ev_a": "/x/a.pdf", "ev_b": "/x/b (1).pdf" if same_content else "/x/b.pdf"})


QUESTION = "What was the return on equity in 2020 in Table I-A?"


def test_named_tables_reads_whole_identifiers_only():
    assert named_tables("In Table I-A and table II-A, and Schedule 3.2") == [("Table", "I-A"), ("Table", "II-A"), ("Schedule", "3.2")]
    assert named_tables("What is on the table in the kitchen? A table a") == []
    assert named_tables("What does Table I-A say about Table I-A?") == [("Table", "I-A")]


def test_a_named_table_is_found_even_when_its_caption_was_not_retrieved(migrated_sqlite_engine):
    _library(migrated_sqlite_engine, [_unit("ev_a", "eu_a", "Table I-A. Selected Indicators"),
                                       _unit("ev_o", "eu_o", "Table V-A. Loans", bodies=("Loans",))])
    ranked = _ranked("eu_o_c1", "eu_o_c0")  # only the other table was retrieved
    trace: dict = {}
    out = resolve_explicit_tables(migrated_sqlite_engine, ranked, QUESTION, 12, None, trace)
    ids = [r.chunk_id for r in out]
    assert ids[:3] == ["eu_a_c0", "eu_a_c1", "eu_a_c2"] and trace == {"Table I-A": {"status": "resolved", "chunks": 3}}
    assert {"eu_o_c1", "eu_o_c0"} <= set(ids)  # nothing retrieved was removed (room within top_k)


def test_the_footnote_and_caption_come_with_the_table_rows_and_keep_their_own_ids(migrated_sqlite_engine):
    _library(migrated_sqlite_engine, [_unit("ev_a", "eu_a", "Table I-A. Selected Indicators", bodies=("A", "B"))])
    out = resolve_explicit_tables(migrated_sqlite_engine, _ranked("eu_a_c2"), QUESTION, 12)
    assert [r.chunk_id for r in out] == ["eu_a_c0", "eu_a_c1", "eu_a_c2", "eu_a_c3"]  # caption, rows, footnote; no repeats


def test_similar_identifiers_are_not_confused(migrated_sqlite_engine):
    _library(migrated_sqlite_engine, [_unit("ev_a", "eu_a", "Table I-A. Selected Indicators"),
                                       _unit("ev_a", "eu_b", "Table II-A. Other", bodies=("Other",))])
    out = resolve_explicit_tables(migrated_sqlite_engine, [], "What is in Table II-A?", 12)
    assert [r.chunk_id for r in out][:1] == ["eu_b_c0"] and not any(r.chunk_id.startswith("eu_a") for r in out)
    out = resolve_explicit_tables(migrated_sqlite_engine, [], "What is in Table I-A?", 12)
    assert not any(r.chunk_id.startswith("eu_b") for r in out) and out


def test_heading_only_captions_resolve_too(migrated_sqlite_engine):
    _library(migrated_sqlite_engine, [_unit("ev_a", "eu_a", "Table II-A. Loans", context=False)])
    out = resolve_explicit_tables(migrated_sqlite_engine, [], "What is in Table II-A?", 12)
    assert out and out[0].chunk_id.startswith("eu_a")


def test_the_same_identifier_in_two_different_documents_is_ambiguous_and_nothing_is_picked(migrated_sqlite_engine):
    _two_docs(migrated_sqlite_engine)
    ranked = _ranked("eu_a_c1")
    trace: dict = {}
    out = resolve_explicit_tables(migrated_sqlite_engine, ranked, QUESTION, 12, None, trace)
    assert out is ranked and trace == {"Table I-A": {"status": "ambiguous", "documents": 2}}


def test_a_scope_that_names_one_document_resolves_the_identifier(migrated_sqlite_engine):
    _two_docs(migrated_sqlite_engine)
    out = resolve_explicit_tables(migrated_sqlite_engine, [], QUESTION, 12, ["ev_b"])
    assert out and all(r.chunk_id.startswith("eu_b") for r in out)  # never the document outside the scope


def test_byte_identical_copies_are_one_document_and_the_canonical_copy_is_used(migrated_sqlite_engine):
    _two_docs(migrated_sqlite_engine, same_content=True)
    trace: dict = {}
    out = resolve_explicit_tables(migrated_sqlite_engine, [], QUESTION, 12, None, trace)
    assert trace["Table I-A"]["status"] == "resolved"
    assert {r.chunk_id[:4] for r in out} == {"eu_a"}  # "a.pdf" outranks "b (1).pdf" by E1's canonical order


def test_an_unlabelled_or_unknown_table_is_unresolved_not_missing(migrated_sqlite_engine):
    _library(migrated_sqlite_engine, [_unit("ev_a", "eu_a", "Table I-A. Selected Indicators")])
    ranked = _ranked("eu_a_c1")
    trace: dict = {}
    assert resolve_explicit_tables(migrated_sqlite_engine, ranked, "What is in Table Z-9?", 12, None, trace) is ranked
    assert trace == {"Table Z-9": {"status": "unresolved"}}


def test_a_question_without_a_table_identifier_is_untouched(migrated_sqlite_engine):
    _library(migrated_sqlite_engine, [_unit("ev_a", "eu_a", "Table I-A. Selected Indicators")])
    ranked = _ranked("eu_a_c1")
    assert resolve_explicit_tables(migrated_sqlite_engine, ranked, "What was the return on equity in 2020?", 12) is ranked


def test_two_named_tables_each_get_their_rows_and_nothing_else_is_dropped_needlessly(migrated_sqlite_engine):
    _library(migrated_sqlite_engine, [_unit("ev_a", "eu_a", "Table I-A. Selected Indicators"),
                                       _unit("ev_a", "eu_b", "Table II-A. Loans", bodies=("Loans",))])
    ranked = _ranked("eu_a_c1")
    trace: dict = {}
    out = resolve_explicit_tables(migrated_sqlite_engine, ranked, "Compare Table I-A with Table II-A.", 12, None, trace)
    ids = {r.chunk_id for r in out}
    assert {"eu_a_c1", "eu_b_c1"} <= ids and set(trace) == {"Table I-A", "Table II-A"} and len(out) <= 12


def test_a_version_that_is_not_servable_is_never_resolved(migrated_sqlite_engine):
    _library(migrated_sqlite_engine, [_unit("ev_a", "eu_a", "Table I-A. Selected Indicators")])
    with migrated_sqlite_engine.begin() as conn:
        conn.execute(text("UPDATE evidence_versions SET status = 'FAILED' WHERE id = 'ev_a'"))
    ranked = _ranked()
    assert resolve_explicit_tables(migrated_sqlite_engine, ranked, QUESTION, 12) is ranked


# -- documents named by the words of their file names -------------------------------------------------------------------

def _cands(*names):
    return [Candidate(key=f"k{i}", version_ids=(f"v{i}",), name=n, identity=()) for i, n in enumerate(names)]


FILES = ["nist_crada_template.pdf", "nccoe_crada_template.pdf", "nih_phs_model_crada.docx", "doe_hydrogen_multilab_crada.pdf",
         "berkshire_2021_letter.pdf", "berkshire_2022_letter.pdf", "berkshire_2023_letter.pdf", "rfc9293_tcp.txt", "nist_csf_2_0.pdf"]


def _names(question, files=FILES):
    got = file_name_resolution(question, _cands(*files))
    return got.status, got.file_names


def test_one_document_named_by_its_file_name_words_is_resolved():
    got = file_name_resolution("Which state's law governs the NCCoE consortium CRADA template?", _cands(*FILES))
    assert got.status == "resolved" and got.file_names == ("nccoe_crada_template.pdf",) and got.groups == (("v1",),)
    assert _names("How much notice does the NIST CRADA template require?") == ("resolved", ("nist_crada_template.pdf",))
    assert _names("According to Berkshire 2022 letter, what was float?") == ("resolved", ("berkshire_2022_letter.pdf",))


def test_words_elsewhere_in_the_question_are_a_weak_hint_not_a_second_document():
    # "NIST" appears, but away from "CRADA template": the NCCoE template is the one named (was a terminal refusal)
    q = "Under the NCCoE consortium CRADA template, when can NIST terminate the agreement immediately?"
    assert _names(q) == ("resolved", ("nccoe_crada_template.pdf",))
    # the years of the other letters occur later in the sentence
    q = "According to Berkshire Hathaway's 2023 shareholder letter, what were the earnings for 2021, 2022 and 2023?"
    assert _names(q) == ("resolved", ("berkshire_2023_letter.pdf",))


def test_two_documents_each_named_are_both_returned_for_the_multi_document_route():
    got = file_name_resolution("Compare the notice in the NIST CRADA template with the Model PHS (NIH) CRADA.", _cands(*FILES))
    assert got.status == "resolved" and got.file_names == ("nist_crada_template.pdf", "nih_phs_model_crada.docx")
    assert got.groups == (("v0",), ("v2",))  # one group per document, in the order the question names them


def test_inconclusive_hints_resolve_to_nothing_which_proves_nothing():
    for q in ("What does the CRADA template say about patents?", "What does the Berkshire letter say?",
              "What notice does the Harborview Logistics master services agreement require?", "Explain the template.",
              "Compare Berkshire's operating earnings for 2022 in the 2022 letter with the figure in the 2023 letter."):
        got = file_name_resolution(q, _cands(*FILES))
        assert got.status == "none" and not got.groups


def test_genuinely_ambiguous_explicit_references_are_still_ambiguous_and_none_is_picked():
    got = file_name_resolution("What is in the annual report summary?", _cands("annual_report_summary.pdf", "annual-report-summary.docx"))
    assert got.status == "ambiguous" and len(got.groups) == 2


def test_a_longer_name_containing_the_shorter_one_wins_the_same_words():
    got = file_name_resolution("In the nist csf 2 0 draft profile, what is a Tier?", _cands("nist_csf_2_0.pdf", "nist_csf_2_0_draft_profile.pdf"))
    assert got.status == "resolved" and got.file_names == ("nist_csf_2_0_draft_profile.pdf",)
    got = file_name_resolution("In the nist csf 2 0, what is a Tier?", _cands("nist_csf_2_0.pdf", "nist_csf_2_0_draft_profile.pdf"))
    assert got.file_names == ("nist_csf_2_0.pdf",)


def test_byte_identical_copies_are_one_group_and_scope_is_never_widened():
    one = Candidate(key="k", version_ids=("v1", "v9"), name="nist_crada_template.pdf", identity=())
    got = file_name_resolution("the NIST CRADA template", [one])
    assert got.groups == (("v1", "v9"),)  # both copies, one document: only versions the caller already allowed


def test_default_settings_leave_it_off():
    assert Settings().explicit_source_resolution is False
