"""Chunk limits under the embedding model's own tokenizer (EVAL-08); the rest of the suite counts words. Offline: the
tokenizer is read from the local cache and never fetched. Without it the tests are skipped, not passed."""
import pytest

from docket.documents.parsing import tokens
from docket.documents.parsing.chunker import chunk_document
from docket.documents.parsing.recipes import DEFAULT_SPLITTER, ChunkRecipe

MODEL = "Qwen/Qwen3-Embedding-0.6B"
CAP = 128
RECIPE = ChunkRecipe(200, 40, DEFAULT_SPLITTER, "test", "1")


def chunks_of(text, counter):
    return chunk_document(text, RECIPE, counter=counter, max_tokens=CAP)[1]

TABLE = "| Item code | Supplier | Unit price | Delivery window |\n|---|---|---|---|\n" + "\n".join(
    f"| ZX-{i:05d}-Q/{i * 7 % 997} | Ünïted Fabrikken AS | ₹{i * 1234:,}.50 | 2026-{i % 12 + 1:02d}-01 to 2026-{i % 12 + 1:02d}-28 |"
    for i in range(60))
TEXTS = {
    "table": "# Price list\n\n" + TABLE,
    "identifiers": "# Parts\n\n" + " ".join(f"SKU-{i:08X}-REV{i % 9}" for i in range(400)),
    "unicode": "# टिप्पणी\n\n" + " ".join(["यह अनुबंध इकतीस मार्च को समाप्त होता है।", "契約は三月三十一日に終了します。", "🙂👍🏽"] * 60),
    "unbroken": "# Key\n\n" + "a9F3kQ7zLm2Xp8Rt" * 500,
    "unbroken-cjk": "# 長文\n\n" + "契約期間は自動的に更新されます" * 300,
}


@pytest.fixture(scope="module")
def counter():
    try:
        return tokens._load_hf(MODEL)  # not load_token_counter: the suite replaces that, and it falls back silently
    except Exception as exc:
        pytest.skip(f"{MODEL} is not in the local cache: {exc}")


@pytest.mark.parametrize("name", sorted(TEXTS))
def test_no_chunk_exceeds_the_cap_in_real_tokens(counter, name):
    chunks = chunks_of(TEXTS[name], counter)
    assert chunks
    over = [(counter.count(c.text), c.text[:60]) for c in chunks if counter.count(c.text) > CAP]
    assert not over, over[:3]


def test_nothing_is_lost_from_identifiers_or_table_rows(counter):
    text = "".join(c.text for c in chunks_of(TEXTS["identifiers"], counter))
    assert all(f"SKU-{i:08X}-REV{i % 9}" in text for i in range(400))
    rows = "\n".join(c.text for c in chunks_of(TEXTS["table"], counter))
    assert all(f"ZX-{i:05d}-Q/{i * 7 % 997}" in rows for i in range(60))


def test_a_word_count_would_not_have_caught_an_unbroken_line(counter):
    word = "a9F3kQ7zLm2Xp8Rt" * 500
    assert len(word.split()) == 1 and counter.count(word) > CAP
