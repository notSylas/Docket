"""An older library is copied, and the copy verified, before it is migrated."""

from __future__ import annotations

import os
import sqlite3
import stat
import time

from alembic import command

from docket.interfaces.cli.context import SNAPSHOT_DIR, _alembic_config, ensure_schema


def _revision(path):
    with sqlite3.connect(path) as db:
        return db.execute("select version_num from alembic_version").fetchone()[0]


def test_new_and_current_libraries_are_not_copied(tmp_path):
    db = tmp_path / "docket.sqlite3"
    ensure_schema(db)
    ensure_schema(db)
    assert not (tmp_path / SNAPSHOT_DIR).exists()


def test_an_older_library_is_copied_before_the_upgrade(tmp_path, capsys):
    db = tmp_path / "docket.sqlite3"
    command.upgrade(_alembic_config(db), "f6c9e3a18e36")
    old = _revision(db)
    ensure_schema(db)
    (copy,) = (tmp_path / SNAPSHOT_DIR).glob("docket-*.sqlite3")
    assert _revision(copy) == old != _revision(db)
    assert stat.S_IMODE(copy.stat().st_mode) == 0o600
    assert str(copy) in capsys.readouterr().err
    os.utime(copy, (time.time() - 30 * 86400,) * 2)
    ensure_schema(db)
    assert not copy.exists()
