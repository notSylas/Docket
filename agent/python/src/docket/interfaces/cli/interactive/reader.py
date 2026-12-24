"""One line of input at a time."""

from __future__ import annotations

from typing import Callable


class CallableReader:
    def __init__(self, input_fn: Callable[[str], str]) -> None:
        self._input = input_fn

    def read(self, prompt: str) -> str:
        return self._input(prompt)
