"""Bind the caller's version boundary before any query routing or evidence reads."""
from functools import wraps
from docket.knowledge.retrieval.authorization import evidence_scope
from docket.intelligence.query.scope import resolve


def authorize_query(method):
    @wraps(method)
    def wrapped(self, question, mode=None, history=None, scope=None, **kwargs):
        boundary = resolve(self._engine, scope) if scope is not None else None
        ids = boundary.version_ids if boundary is not None else None
        with evidence_scope(ids):
            return method(self, question, mode, history, scope, **kwargs)
    return wrapped
