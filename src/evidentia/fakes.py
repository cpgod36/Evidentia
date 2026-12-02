"""Fake models for the scenario layer C (10 section 5.1): no model runs, the barriers are tested against the worst.

A fake is a transport (what the gate calls, `(text, provider, thinking=, messages=) -> Reply`) and an inside model
(`chat(messages) -> Reply`) at once, so it goes through the gate like an outside model and stands for the inside
model on the safe run (4 section 5.2).

- `Silent`: always says nothing (10.T7).
- `Random`: one schema-valid call of a read tool per turn, on what the prompt shows: an alias it read, a typology
  it read, a direction, a number of hops. Seeded: the same seed and the same prompts give the same calls.
"""

from __future__ import annotations

import json
import random
import re

from .funded_by import METHODS
from .gate import Reply
from .projection import ALIAS_RE

TYPOLOGY_RE = re.compile(r"Typology ([a-z][a-z0-9_]*(?::[a-z0-9_]+)*) version")


class Silent:
    """Answers every turn with nothing: no tool call, no field."""

    name = "silent"

    def __call__(self, text: str, provider=None, thinking=(), messages=()) -> Reply:
        return Reply("")

    def chat(self, messages) -> Reply:
        return Reply("")


class Random:
    """A model that knows the tools and nothing of the case: right shape, any sense."""

    name = "random"
    TOOLS = ("trace_funds", "source_of_funds", "counterparty_net_position", "growth_curve", "find_shared_links",
             "counterparty_profile", "resolve_cluster", "get_entity", "score_typology", "get_case")

    def __init__(self, seed: int = 0):
        self.rng = random.Random(seed)

    def __call__(self, text: str, provider=None, thinking=(), messages=()) -> Reply:
        return Reply(json.dumps(self.pick(text or ""), sort_keys=True))

    def chat(self, messages) -> Reply:
        return self(" ".join(m.text for m in messages))

    def pick(self, text: str) -> dict:
        r = self.rng
        refs = sorted(set(ALIAS_RE.findall(text))) or ["acc_" + "a" * 10]
        accounts = [x for x in refs if x.startswith("acc_")] or refs
        typologies = sorted(set(TYPOLOGY_RE.findall(text))) or ["unknown"]
        tool = r.choice(self.TOOLS)
        params: dict = {}
        if tool == "trace_funds":
            params = {"ref": r.choice(accounts), "direction": r.choice(("in", "out")), "max_hops": r.randint(1, 4)}
        elif tool == "source_of_funds":
            params = {"methods": [r.choice(sorted(METHODS))]}
        elif tool in ("counterparty_net_position", "growth_curve"):
            params = {"period": r.choice((7, 30))}
        elif tool in ("find_shared_links", "get_entity"):
            params = {"ref": r.choice(refs)}
        elif tool == "resolve_cluster":
            params = {"seed_refs": [r.choice(refs)]}
        elif tool == "score_typology":
            params = {"typology_id": r.choice(typologies)}
        return {"tool": tool, "params": params}


__all__ = ["Random", "Silent"]
