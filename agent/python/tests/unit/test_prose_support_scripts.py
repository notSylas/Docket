"""A01: a tokeniser that dropped non-Latin letters published any text around the right figure."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from docket.intelligence.query.prose_support import _tokens, prove_or_quote


@dataclass(frozen=True)
class Passage:
    text: str
    chunk_id: str = "c1"
    citation_label: str = "[policy.txt #c1]"
    heading: str | None = None


def published(source: str, draft: str) -> bool:
    out = prove_or_quote(f"{draft} [policy.txt #c1]", [Passage(source)])
    return out is not None and not out.limited


HINDI = "कर्मचारियों को हर साल 25 दिन की छुट्टी मिलती है।"
JAPANESE = "社員は毎年25日の休暇を取得できます。"
RUSSIAN = "Сотрудники получают 25 дней отпуска в год."


@pytest.mark.parametrize("source,fabricated", [
    (HINDI, "कर्मचारियों को 25 दिन का वेतन जुर्माना देना होगा।"),
    (HINDI, "कर्मचारियों को हर साल 25 दिन की छुट्टी मिलती थी।"),  # one vowel sign apart from the source
    (JAPANESE, "社員は25日以内に退職しなければなりません。"),
    (JAPANESE, "社員は毎年25日の休暇を取得できません。"),
    (RUSSIAN, "Сотрудники должны отработать 25 дней без оплаты."),
    ("Employees get 25 days of leave each year.", "Сотрудники должны отработать 25 дней."),
    (RUSSIAN, "Employees must resign within 25 days."),
    (JAPANESE, "Staff resign within 25 days."),
    (HINDI, "वेतन काट लिया जाएगा।"),  # no ASCII letter or digit at all
    ("The fee is 5 GBP.", "The fee is 5 GBP. कोई शुल्क नहीं है।"),
    (HINDI, "Not established: कर्मचारियों को जुर्माना देना होगा।"),
])
def test_a_fabrication_in_another_script_is_not_published(source, fabricated):
    assert not published(source, fabricated)


@pytest.mark.parametrize("source", [HINDI, JAPANESE, RUSSIAN, "The café opens at 9."])
def test_the_source_sentence_itself_is_published(source):
    assert published(source, source)


def test_one_sentence_of_an_unspaced_text_is_found():
    source = "社員は毎年25日の休暇を取得できます。事務所は土曜日に閉まります。"
    assert published(source, "事務所は土曜日に閉まります。")
    assert published(source, source)
    assert not published(source, "事務所は日曜日に閉まります。")
    assert not published(source, "事務所は土曜日に閉まります。社員は退職します。")


def test_no_letter_or_mark_is_dropped_from_a_token():
    assert _tokens("café दिन Q3") == ["café", "दिन", "q3"]
