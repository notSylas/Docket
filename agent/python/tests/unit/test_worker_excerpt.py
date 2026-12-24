from docket.knowledge.retrieval.evidence_read import _normalise
from docket.interfaces.worker import EXCERPT_CHARS, excerpt_text


def test_excerpt_keeps_line_breaks_and_collapses_spaces():
    text = "region,month,units  \n\nNorth,March,455\n"
    assert excerpt_text(text) == "region,month,units\nNorth,March,455"


def test_excerpt_is_bounded_and_still_matches_the_stored_text():
    text = "line   one\nline two\n" * 100
    out = excerpt_text(text)
    assert len(out) <= EXCERPT_CHARS
    assert _normalise(out) == _normalise(text)
