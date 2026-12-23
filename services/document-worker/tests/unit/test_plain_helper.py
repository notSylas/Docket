from tests.unit._plain import plain


def test_citation_markers_do_not_contribute_digits_to_the_prose():
    # the exact shape of the flaky failures: a chunk-id hash that happens to contain the digits the test says must be absent
    answer = "Revenue (USD): 10 USD [A.csv #chk_d2018851] [A.csv #chk_f7258c5c]\nComputed by Docket. [x.csv #chk_20202020]"
    assert "20" in answer and "258" in answer  # the raw text does contain them, which is what made `"20" not in answer` flaky
    assert "20" not in plain(answer) and "258" not in plain(answer) and "10 USD" in plain(answer)
    assert plain(None) == ""
