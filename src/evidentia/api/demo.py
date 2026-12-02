"""Part 12 section 4: the demo control panel and the online trial mode.

The panel acts only through the generator (synthetic world events on a `synthetic` ledger) and through the
policy (which model a new agent session uses); it cannot write a decision, sign or change a dossier (12.C1). The
core does not import the generator (10.N6): the server hands in a `WorldControl` for each trial world, and a
`rebuild(scenario, model, data, seed)` that makes a new trial world. Scenario and incident codes pass through as
they are; the generator says which it knows.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class DemoPolicy:
    """Section 4.2, the online trial mode's parameters, with the spec's starting values."""
    demo_sessions_max: int = 1
    demo_idle_minutes: int = 60
    demo_live_runs_per_day: int = 20
    demo_live_runs_per_session: int = 2


class WorldControl(Protocol):
    """The generator's three ways in (contract L2 of docs/phan-cong.md), seen from the panel. Each returns the
    description of the world: seed, scenario, data mode, length in weeks, the current time, generator version.
    None returns which case is which or the answers."""

    def describe(self) -> dict: ...

    def advance(self, until: int) -> dict: ...

    def inject(self, case: str, target: str | None = None) -> dict: ...


class WorldRefused(Exception):
    """The generator does not know a scenario, data mode, seed or incident code it was given."""


@dataclass
class Clock:
    """The panel's simulated clock (10.S7): paused or running, and how fast. World settings change only while it
    is paused (section 4.1)."""
    running: bool = False
    speed: int = 1


__all__ = ["Clock", "DemoPolicy", "WorldControl", "WorldRefused"]
