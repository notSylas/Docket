"""The database the Rust service creates for a new library (`agent/intelligence/knowledge/src/schema.sql`) is the one the
migrations make: a migration added without regenerating that file fails here."""
import sqlite3
from pathlib import Path

from docket.interfaces.cli.context import ensure_schema

SCHEMA = Path(__file__).resolve().parents[3] / "intelligence/knowledge/src/schema.sql"


def _shape(db: sqlite3.Connection):
    objects = db.execute("SELECT type, name, sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY type, name").fetchall()
    return objects, db.execute("SELECT version_num FROM alembic_version").fetchall()


def test_the_native_schema_is_the_migrated_one(tmp_path):
    ensure_schema(tmp_path / "python.sqlite3")
    native = sqlite3.connect(":memory:")
    native.executescript(SCHEMA.read_text(encoding="utf-8"))
    with sqlite3.connect(tmp_path / "python.sqlite3") as migrated:
        assert _shape(native) == _shape(migrated)
