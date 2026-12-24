from docket.knowledge.retrieval.resolver import ResolvedEvidence
from docket.intelligence.query.citations import compile_citations


def ev(n, text):
    return ResolvedEvidence(chunk_id=f"chk_{n}", text=text, source_display_name="a.pdf", evidence_version_id="v",
                            heading=None, citation_label=f"[a.pdf #chk_{n}]")


EVIDENCE = [ev("1", "Personal saving was 830.1 billion dollars in January 2024."), ev("2", "The retention period is seven years.")]


def test_an_invented_tag_is_removed_and_a_real_one_kept():
    answer, removed = compile_citations("Saving was 830.1 [fake.pdf #chk_9] [a.pdf #chk_1].", EVIDENCE)
    assert removed == ["[fake.pdf #chk_9]"] and "fake" not in answer and "[a.pdf #chk_1]" in answer


def test_an_uncited_sentence_is_attributed_to_the_chunk_holding_every_figure():
    answer, _ = compile_citations("Personal saving was 830.1 billion dollars in January 2024.", EVIDENCE)
    assert answer.endswith("[a.pdf #chk_1]")


def test_a_figure_no_chunk_holds_stays_uncited():
    answer, _ = compile_citations("Personal saving was 999.9 billion dollars in January 2024.", EVIDENCE)
    assert "[a.pdf" not in answer
