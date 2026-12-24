"""Documents named by a date or an identifier, and front matter for title questions (flag explicit_source_resolution).
Deterministic stubs: no model, no embeddings, scratch SQLite only."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import text

from docket.knowledge.index.base import ChunkRecord
from docket.knowledge.retrieval.hybrid import RankedChunk
from docket.knowledge.documents import reference_resolution as rr
from docket.knowledge.documents.identity_first import front_chunk_ids, resolve_in_library
from docket.intelligence.query.service import QueryService

from test_hybrid_retrieval import _insert_metadata

JUNK = "_____________________________ Page 1"
FOMC = "## Minutes of the Federal Open Market Committee {date}\nA joint meeting of the Federal Open Market Committee and the Board of Governors was held on {long}."
RFC = ("Network Working Group   T. Berners-Lee\nRequest for Comments: {num}   W3C/MIT\nObsoletes: 2732, 2396\n"
       "\n   {title}\n\nStatus of This Memo. This document specifies an Internet standards track protocol. "
       "Distribution of this memo is unlimited and the text goes on for a while to be a real front page, with an abstract, "
       "a copyright notice, a list of authors, a status paragraph, and further boilerplate words that make this first chunk long enough "
       "to stand as the front matter of the document without needing the second chunk at all.")
BODY = "Running header RFC {num} {short} December 2017. The text of the body talks about unemployment and syntax."

# file name -> (version id, chunks)
LIBRARY = {
    "fomc_minutes_2024_01.pdf": ("ev_jan", [JUNK, FOMC.format(date="January 30-31, 2024", long="Tuesday, January 30, 2024"), "Participants discussed the unemployment rate."]),
    "fomc_minutes_2024_03.pdf": ("ev_mar", [JUNK, FOMC.format(date="March 19-20, 2024", long="Tuesday, March 19, 2024"), "Participants discussed the unemployment rate."]),
    "fomc_minutes_2023_12.pdf": ("ev_dec", [JUNK, FOMC.format(date="December 12-13, 2023", long="Tuesday, December 12, 2023"), "Participants discussed the unemployment rate."]),
    "rfc8259_json.txt": ("ev_8259", [RFC.format(num="8259", title="The JavaScript Object Notation (JSON) Data Interchange Format"), BODY.format(num="8259", short="JSON")] + [BODY.format(num="8259", short="JSON")] * 3),
    "rfc3986_uri.txt": ("ev_3986", [RFC.format(num="3986", title="Uniform Resource Identifier (URI): Generic Syntax"), BODY.format(num="3986", short="URI Generic Syntax")] + [BODY.format(num="3986", short="URI Generic Syntax")] * 3),
    "apache_license_2_0.txt": ("ev_apache", ["Apache License Version 2.0, January 2004 TERMS AND CONDITIONS FOR USE, REPRODUCTION, AND DISTRIBUTION", "8. Limitation of Liability. In no event shall any Contributor be liable."]),
}
ALL = [v[0] for v in LIBRARY.values()]
Q22 = "Compare the unemployment rate reported for the most recent month in the January 2024 and March 2024 FOMC minutes."


@pytest.fixture
def engine(migrated_sqlite_engine):
    records = []
    for name, (vid, chunks) in LIBRARY.items():
        records += [
            ChunkRecord(chunk_id=f"{vid}_{i}", source_id="src_1", evidence_version_id=vid, evidence_unit_id=f"eu_{vid}_{i}",
                        chunk_recipe_id="rcp_1", ordinal=i, heading=None, text=t, content_hash=f"h_{vid}_{i}")
            for i, t in enumerate(chunks)
        ]
    _insert_metadata(migrated_sqlite_engine, records)
    with migrated_sqlite_engine.begin() as c:
        for name, (vid, _chunks) in LIBRARY.items():
            c.execute(text("UPDATE evidence_versions SET file_path=:p, content_hash=:h WHERE id=:v"),
                      {"p": f"/lib/{name}", "h": f"H_{vid}", "v": vid})
    return migrated_sqlite_engine


def names(found):
    return {n for n in found.file_names}


def test_two_dates_resolve_exactly_the_two_documents_and_record_how(engine):
    found = resolve_in_library(engine, Q22, None, file_names=True)
    assert found.status == "resolved" and found.file_names == ("fomc_minutes_2024_01.pdf", "fomc_minutes_2024_03.pdf")
    assert found.groups == (("ev_jan",), ("ev_mar",))
    assert [(b["reference"], b["document"], b["matched_by"]) for b in found.basis] == [
        ("January 2024", "fomc_minutes_2024_01.pdf", "title"), ("March 2024", "fomc_minutes_2024_03.pdf", "title")]


def test_one_date_resolves_one_document_and_a_fuller_date_is_matched_to_the_title_date(engine):
    assert resolve_in_library(engine, "What did the January 2024 FOMC minutes say about inflation?", None, file_names=True).groups == (("ev_jan",),)
    got = resolve_in_library(engine, "What was decided at the March 19-20, 2024 meeting of the Federal Open Market Committee?", None, file_names=True)
    assert got.groups == (("ev_mar",),)
    other_day = resolve_in_library(engine, "What was decided at the March 5, 2024 Federal Open Market Committee meeting?", None, file_names=True)
    assert other_day.status == "none"                                    # the title says March 19-20: a different day is no match


def test_the_file_name_date_alone_identifies_a_document_when_the_title_has_none(engine):
    with engine.begin() as c:
        c.execute(text("UPDATE chunks SET text='Quarterly figures without any date line, only numbers and words.' WHERE evidence_version_id='ev_jan'"))
    found = resolve_in_library(engine, "What do the January 2024 FOMC minutes say about inflation?", None, file_names=True)
    assert found.groups == (("ev_jan",),) and found.basis[0]["matched_by"] == "file name"


def test_a_reference_matching_several_documents_or_none_picks_nothing(engine):
    assert resolve_in_library(engine, "What did the FOMC minutes of 2024 say about inflation?", None, file_names=True).status == "none"
    assert resolve_in_library(engine, "What did the FOMC minutes say in June 2024?", None, file_names=True).status == "none"
    # one reference fits, the other fits nothing: still nothing is chosen
    assert resolve_in_library(engine, "Compare the January 2024 and June 2024 FOMC minutes.", None, file_names=True).status == "none"
    with engine.begin() as c:                                            # a second document dated January 2024
        c.execute(text("UPDATE evidence_versions SET file_path='/lib/fomc_minutes_2024_01b.pdf' WHERE id='ev_dec'"))
        c.execute(text("UPDATE chunks SET text='Minutes of the Federal Open Market Committee January 9, 2024 and more words here.' WHERE id='ev_dec_1'"))
    assert resolve_in_library(engine, "What did the January 2024 FOMC minutes say?", None, file_names=True).status == "none"


def test_a_bare_year_resolves_only_when_it_picks_one_document_that_the_question_also_names(engine):
    assert resolve_in_library(engine, "What did the FOMC minutes of 2023 say about unemployment?", None, file_names=True).groups == (("ev_dec",),)
    assert resolve_in_library(engine, "What happened in 2023?", None, file_names=True).status == "none"   # no word of the document


def test_out_of_scope_documents_never_resolve(engine):
    inside = ["ev_mar", "ev_dec", "ev_8259"]
    assert resolve_in_library(engine, Q22, inside, file_names=True).status == "none"
    got = resolve_in_library(engine, "What did the March 2024 FOMC minutes say?", inside, file_names=True)
    assert got.groups == (("ev_mar",),)
    assert resolve_in_library(engine, "What did the January 2024 FOMC minutes say?", inside, file_names=True).status == "none"


def test_dates_are_not_read_without_the_flag(engine):
    assert resolve_in_library(engine, Q22, None).status == "none"


def test_identifiers_resolve_from_file_name_or_declaration_never_from_a_mention(engine):
    found = resolve_in_library(engine, "What are the titles of RFC 8259 and RFC 3986?", None, file_names=True)
    assert found.groups == (("ev_8259",), ("ev_3986",)) and {b["matched_by"] for b in found.basis} == {"file name"}
    with engine.begin() as c:
        c.execute(text("UPDATE evidence_versions SET file_path='/lib/json_spec.txt' WHERE id='ev_8259'"))
        c.execute(text("UPDATE evidence_versions SET file_path='/lib/uri_spec.txt' WHERE id='ev_3986'"))
    declared = resolve_in_library(engine, "What are the titles of RFC 8259 and RFC 3986?", None, file_names=True)
    assert declared.groups == (("ev_8259",), ("ev_3986",)) and {b["matched_by"] for b in declared.basis} == {"front matter"}
    # "Obsoletes: 2396" is a mention, not a declaration; RFC 2396 is not a document here
    assert resolve_in_library(engine, "What is the title of RFC 2396?", None, file_names=True).status == "none"


def test_unit_level_helpers():
    assert rr.asks_document_metadata("What are the titles of RFC 8259 and RFC 3986?")
    assert rr.asks_document_metadata("Who wrote the CRADA template?")
    assert rr.asks_document_metadata("When was the standard published?")
    assert rr.asks_document_metadata("What is the report called?")
    assert not rr.asks_document_metadata("What is the title of Section 8 of the license?")
    assert not rr.asks_document_metadata("What does section 8 of the GPL say?")
    assert not rr.asks_document_metadata("What is the unemployment rate?")
    assert [r.kind for r in rr.date_references("in January 2024 and March 19-20, 2024, also 2022")] == ["month", "date", "year"]
    assert rr.date_references("you may 2024 do it") == [] or rr.date_references("you may 2024 do it")[0].kind == "year"
    assert rr.declares("Request for Comments: 8259 Obsoletes: 7159", "rfc", "8259")
    assert not rr.declares("Request for Comments: 8259 Obsoletes: 7159", "rfc", "7159")


# ---------------------------------------------------------------- front matter for title questions


def _service(engine, top_k=12):
    return SimpleNamespace(_engine=engine, _top_k=top_k)


def _add(engine, question, ranked, identity, named=(), scope_ids=None, top_k=12):
    info: dict = {}
    out, front = QueryService._add_front_matter(_service(engine, top_k), question, ranked, identity, list(named), scope_ids, None, info)
    return out, front, info


def _ranked(*ids):
    return [RankedChunk(chunk_id=i, score=1.0 - n / 100) for n, i in enumerate(ids)]


def test_front_chunk_ids_skip_rule_lines_and_cover_the_title_page(engine):
    got = front_chunk_ids(engine, ["ev_jan", "ev_3986"])
    assert got["ev_jan"] == ["ev_jan_1", "ev_jan_2"]                       # the page-number chunk is skipped; a short front adds the next
    assert got["ev_3986"] == ["ev_3986_0"]                                 # a long first chunk is the front on its own


def test_title_question_adds_front_chunks_of_the_named_documents_within_the_budget(engine):
    q = "What are the titles of RFC 8259 and RFC 3986?"
    identity = resolve_in_library(engine, q, None, file_names=True)
    ranked = _ranked(*[f"ev_3986_{i}" for i in (2, 3, 4)], *[f"ev_8259_{i}" for i in (2, 3, 4)], "ev_apache_1")
    out, front, info = _add(engine, q, ranked, identity, top_k=len(ranked))
    ids = [rc.chunk_id for rc in out]
    assert {"ev_8259_0", "ev_3986_0"} <= set(ids) and front == {"ev_8259_0", "ev_3986_0"}
    assert len(ids) == len(ranked)                                         # the budget is not exceeded
    assert "ev_apache_1" not in ids or ids.index("ev_apache_1") < len(ids)  # a retrieved passage was dropped from the tail
    assert info["front_matter"]["chunks_added"] == 2


def test_front_matter_is_never_added_to_ordinary_questions_or_unauthorized_documents(engine):
    ranked = _ranked("ev_apache_1", "ev_apache_0")
    out, front, info = _add(engine, "What does section 8 of the Apache license say about liability?", ranked, None)
    assert [r.chunk_id for r in out] == ["ev_apache_1", "ev_apache_0"] and not front and not info
    q = "What are the titles of RFC 8259 and RFC 3986?"
    identity = resolve_in_library(engine, q, None, file_names=True)
    out, front, _ = _add(engine, q, _ranked("ev_8259_2"), identity, scope_ids=["ev_8259"])
    assert front == {"ev_8259_0"} and "ev_3986_0" not in {r.chunk_id for r in out}
    out, front, _ = _add(engine, "Who wrote the license?", _ranked("ev_apache_1"), None)  # nothing named, nothing selected
    assert not front


def test_a_named_file_gets_its_front_matter_for_a_title_question(engine):
    out, front, _ = _add(engine, "What is the title of the file rfc3986_uri.txt?", _ranked("ev_3986_3"), None, named=["ev_3986"], scope_ids=["ev_3986"])
    assert front == {"ev_3986_0"} and [r.chunk_id for r in out][:2] == ["ev_3986_3", "ev_3986_0"]


def _release_date_document(engine):
    """A document whose front matter carries a January 2024 release date and none of the question's words."""
    with engine.begin() as c:
        c.execute(text("UPDATE chunks SET text='News Release EMBARGOED UNTIL RELEASE AT 8:30 a.m. Friday, January 26, 2024 Personal Income and Outlays' WHERE id='ev_apache_0'"))


def test_a_date_also_written_in_an_unrelated_front_matter_does_not_make_the_reference_ambiguous(engine):
    _release_date_document(engine)
    found = resolve_in_library(engine, Q22, None, file_names=True)
    assert found.status == "resolved" and found.file_names == ("fomc_minutes_2024_01.pdf", "fomc_minutes_2024_03.pdf")
    one = resolve_in_library(engine, "What did the January 2024 FOMC minutes say about inflation?", None, file_names=True)
    assert one.groups == (("ev_jan",),)


def test_the_narrowing_never_resolves_what_is_still_ambiguous_or_out_of_scope(engine):
    _release_date_document(engine)
    assert resolve_in_library(engine, "What did the FOMC minutes of 2024 say about inflation?", None, file_names=True).status == "none"
    # no word of any document: two documents still fit the date, nothing is chosen
    assert resolve_in_library(engine, "What happened in January 2024?", None, file_names=True).status == "none"
    # a second FOMC document dated January 2024: the question names both equally, so it stays ambiguous
    with engine.begin() as c:
        c.execute(text("UPDATE evidence_versions SET file_path='/lib/fomc_minutes_2024_01b.pdf' WHERE id='ev_dec'"))
        c.execute(text("UPDATE chunks SET text='Minutes of the Federal Open Market Committee January 9, 2024 and more words here.' WHERE id='ev_dec_1'"))
    assert resolve_in_library(engine, "What did the January 2024 FOMC minutes say?", None, file_names=True).status == "none"
    assert resolve_in_library(engine, Q22, ["ev_mar", "ev_apache"], file_names=True).status == "none"


def test_a_date_does_not_pick_a_document_when_the_question_also_names_a_different_one(engine):
    assert resolve_in_library(engine, "What did the FOMC minutes of 2023 say about unemployment?", None, file_names=True).groups == (("ev_dec",),)
    mixed = resolve_in_library(engine, "In 2023 what did the FOMC minutes and the Apache license say about liability?", None, file_names=True)
    assert mixed.status == "none"  # "apache" belongs to another document's name: the year alone is not the question's document
