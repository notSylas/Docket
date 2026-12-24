"""Per-question evidence capability, intersected at read entry points.

None is unrestricted; an empty collection authorizes no versions. ContextVar
keeps concurrent questions independent and propagates to agent executor tasks.
Standalone ingestion and historical readers retain their explicit scope APIs.
"""
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_versions: ContextVar[frozenset[str] | None] = ContextVar("docket_authorized_versions", default=None)


def restrict_versions(ids: Iterable[str] | None) -> list[str] | None:
    boundary = _versions.get()
    if boundary is None:
        return None if ids is None else list(ids)
    return sorted(boundary if ids is None else boundary.intersection(ids))


def permits(version: str) -> bool:
    boundary = _versions.get()
    return boundary is None or version in boundary


@contextmanager
def evidence_scope(ids: Iterable[str] | None) -> Iterator[None]:
    narrowed = restrict_versions(ids)
    token = _versions.set(None if narrowed is None else frozenset(narrowed))
    try:
        yield
    finally:
        _versions.reset(token)
