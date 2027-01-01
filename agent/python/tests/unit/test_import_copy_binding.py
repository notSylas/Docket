"""SAF-03 / RI-055: the copy reads the validated file only, and keeps one document per parser."""

from __future__ import annotations

import os

import pytest

from tests import needs
from docket.documents.ingestion.importer import CopyChangedError, _copy_into


@needs.symlinks
def test_a_link_put_in_place_of_the_validated_file_is_not_followed(tmp_path):
    folder, inbox = tmp_path / "managed", tmp_path / "inbox"
    folder.mkdir()
    inbox.mkdir()
    secret = tmp_path / "secret.txt"
    secret.write_text("private")
    validated = inbox / "notes.txt"
    validated.symlink_to(secret)
    with pytest.raises(OSError):
        _copy_into(folder, validated, "notes.txt")
    # a folder of the validated path replaced by a link
    moved = tmp_path / "moved"
    moved.mkdir()
    (moved / "a.txt").write_text("other")
    (tmp_path / "dir").symlink_to(moved, target_is_directory=True)
    with pytest.raises(CopyChangedError):
        _copy_into(folder, tmp_path / "dir" / "a.txt", "a.txt")
    if hasattr(os, "mkfifo"):
        os.mkfifo(inbox / "pipe.txt")
        with pytest.raises(CopyChangedError):
            _copy_into(folder, inbox / "pipe.txt", "pipe.txt")
    assert list(folder.iterdir()) == []


def test_the_size_limit_holds_while_copying(tmp_path):
    folder = tmp_path / "managed"
    folder.mkdir()
    big = tmp_path / "big.txt"
    big.write_text("x" * 100)
    with pytest.raises(CopyChangedError):
        _copy_into(folder, big, "big.txt", max_bytes=10)
    assert list(folder.iterdir()) == []


def test_same_bytes_under_different_extensions_stay_separate(tmp_path):
    folder = tmp_path / "managed"
    folder.mkdir()
    for name in ("table.csv", "table.txt", "copy.txt"):
        (tmp_path / name).write_text("a,b\n1,2\n")
    seen: dict = {}
    made = [_copy_into(folder, tmp_path / n, n, seen).name for n in ("table.csv", "table.txt", "copy.txt")]
    assert made == ["table.csv", "table.txt", "table.txt"]
