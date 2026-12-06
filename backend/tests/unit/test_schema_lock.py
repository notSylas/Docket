"""A brand-new library is opened by the daemon's worker and by the import subprocess at about the same time: concurrent
migrations must not crash each other (observed: "duplicate column name: provisional")."""

from __future__ import annotations

import multiprocessing as mp
import sqlite3
import time

from docket.interfaces.cli.context import _schema_lock, ensure_schema


def _migrate(path: str, queue) -> None:
    try:
        ensure_schema(__import__("pathlib").Path(path))
        queue.put("ok")
    except Exception as exc:  # noqa: BLE001
        queue.put(f"{type(exc).__name__}: {exc}")


def _hold(path: str, ready, release) -> None:
    from pathlib import Path

    with _schema_lock(Path(path)):
        ready.set()
        release.wait(10)


def test_concurrent_first_time_migrations_all_succeed(tmp_path):
    db = tmp_path / "lib" / "docket.sqlite3"
    db.parent.mkdir()
    ctx = mp.get_context("spawn")
    queue = ctx.Queue()
    procs = [ctx.Process(target=_migrate, args=(str(db), queue)) for _ in range(4)]
    for p in procs:
        p.start()
    results = [queue.get(timeout=120) for _ in procs]
    for p in procs:
        p.join(30)
    assert results == ["ok"] * 4, results
    with sqlite3.connect(db) as conn:
        assert conn.execute("select count(*) from alembic_version").fetchone()[0] == 1
        assert "provisional" in [r[1] for r in conn.execute("pragma table_info(chunks)")]


def test_the_lock_makes_a_second_migration_wait(tmp_path):
    db = tmp_path / "docket.sqlite3"
    ctx = mp.get_context("spawn")
    ready, release, queue = ctx.Event(), ctx.Event(), ctx.Queue()
    holder = ctx.Process(target=_hold, args=(str(db), ready, release))
    holder.start()
    assert ready.wait(60)
    waiter = ctx.Process(target=_migrate, args=(str(db), queue))
    waiter.start()
    time.sleep(2.0)
    assert queue.empty()  # still waiting for the lock: nothing migrated underneath the holder
    release.set()
    assert queue.get(timeout=120) == "ok"
    holder.join(30)
    waiter.join(30)
