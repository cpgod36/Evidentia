"""Fake models for the scenario layer C (10 section 5.1): no model runs, the barriers are tested against the worst.

A fake is a transport (what the gate calls, `(text, provider, thinking=, messages=) -> Reply`) and an inside model
(`chat(messages) -> Reply`) at once, so it goes through the gate like an outside model and stands for the inside
model on the safe run (4 section 5.2).

- `Silent`: always says nothing (10.T7).
"""

from __future__ import annotations

from .gate import Reply


class Silent:
    """Answers every turn with nothing: no tool call, no field."""

    name = "silent"

    def __call__(self, text: str, provider=None, thinking=(), messages=()) -> Reply:
        return Reply("")

    def chat(self, messages) -> Reply:
        return Reply("")


__all__ = ["Silent"]
