"""What a model can do, as the server reports it (`/api/show`), and how much it is asked to reason.

The server says whether a model can reason (`thinking`) but not how that is set, so one table keyed on the reported family says
it. When the server cannot be asked, the model's name stands in for the family; that guess is made here and nowhere else.
"""

from __future__ import annotations

from typing import Any

#: Families that take a reasoning level and cannot be switched off. Every other reasoning model takes on or off.
LEVEL_FAMILIES = frozenset({"gptoss", "gpt-oss"})
#: Room reasoning needs on top of the answer budget (added to the reply limit and to the context window).
ROOM = {"low": 1200, "medium": 2400, "high": 3600}
ON_ROOM = 3600

LEVELS, ON_OFF, NONE = "levels", "on_off", "none"


def _get(value: Any, name: str) -> Any:
    return value.get(name) if isinstance(value, dict) else getattr(value, name, None)


def reasoning_style(model: str, show: Any = None) -> str:
    """`levels`, `on_off` or `none`, from an `/api/show` reply; from the name when there is no reply."""
    capabilities = _get(show, "capabilities")
    if capabilities is None:
        return LEVELS if model.rsplit("/", 1)[-1].startswith("gpt-oss") else ON_OFF
    if "thinking" not in capabilities:
        return NONE
    return LEVELS if _get(_get(show, "details"), "family") in LEVEL_FAMILIES else ON_OFF


def think_value(style: str, level: str) -> tuple[bool | str, int]:
    """What to send as `think` and the extra room, for a reasoning setting (`auto|off|low|medium|high`)."""
    asked = level if level in ROOM else None
    if style == LEVELS:
        return (asked or "low"), ROOM[asked or "low"]
    if style == ON_OFF and asked:
        return True, ON_ROOM
    return False, 0
