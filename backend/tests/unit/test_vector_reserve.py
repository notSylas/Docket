from docket.core.config import Settings
from docket.infra.retrieval.hybrid import _cut, reciprocal_rank_fusion


def _ids(ranked):
    return [rc.chunk_id for rc in ranked]


def test_off_by_default_and_identical_to_plain_fusion():
    keyword, vector = ["a", "b", "c"], ["c", "d", "e"]
    fused = reciprocal_rank_fusion([keyword, vector])

    assert Settings().retrieval_vector_reserve == 0
    assert _cut(fused, [vector], 3, 0) == fused[:3]


def test_a_semantic_only_hit_keeps_a_place():
    # "k1".."k4" are found by both searches, "gold" only by meaning, ranked 3rd.
    keyword = ["k1", "k2", "k3", "k4"]
    vector = ["k1", "k2", "gold", "k3", "k4"]
    fused = reciprocal_rank_fusion([keyword, vector])
    assert "gold" not in _ids(fused[:4])

    kept = _cut(fused, [vector], 4, 1)

    assert _ids(kept) == ["k1", "k2", "k3", "gold"]
    assert all(rc.score > 0 for rc in kept)


def test_each_query_gets_its_best_hit_before_any_second_best():
    first, second = ["x1", "x2"], ["y1", "y2"]
    fused = reciprocal_rank_fusion([["a", "b"], first, ["a", "b"], second])

    assert _ids(_cut(fused, [first, second], 4, 2)) == ["a", "b", "x1", "y1"]


def test_fusion_order_fills_places_the_semantic_search_cannot():
    fused = reciprocal_rank_fusion([["a", "b", "c", "d"], ["a"]])

    assert _ids(_cut(fused, [["a"]], 3, 2)) == ["a", "b", "c"]
    assert _ids(_cut(fused, [[]], 3, 2)) == ["a", "b", "c"]
    assert _cut([], [[]], 3, 2) == []


def test_a_reserve_larger_than_the_cut_is_all_semantic():
    vector = ["v1", "v2", "v3"]
    fused = reciprocal_rank_fusion([["a", "b"], vector])

    assert _ids(_cut(fused, [vector], 2, 9)) == ["v1", "v2"]
