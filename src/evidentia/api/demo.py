"""Part 12 section 4: the demo control panel and the online trial mode.

The panel acts only through the generator (synthetic world events on a `synthetic` ledger) and through the
policy (which model a new agent session uses); it cannot write a decision, sign or change a dossier (12.C1). The
core does not import the generator (10.N6): the server hands in a `WorldControl` for each trial world, and a
`rebuild(scenario, model, data, seed)` that makes a new trial world. Scenario and incident codes pass through as
they are; the generator says which it knows.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from ..canon import fmt_time
from ..detect import Detection, PackRun
from ..triage import triage

if TYPE_CHECKING:
    from .reviewer import Trial

DAY_US = 86_400_000_000


@dataclass(frozen=True)
class DemoPolicy:
    """Section 4.2, the online trial mode's parameters, with the spec's starting values."""
    demo_sessions_max: int = 1
    demo_idle_minutes: int = 60
    demo_live_runs_per_day: int = 20
    demo_live_runs_per_session: int = 2
    demo_days_per_call: int = 1            # simulated days one call may step; the rest of a backlog is skipped


class WorldControl(Protocol):
    """The generator's three ways in (contract L2 of docs/phan-cong.md), seen from the panel. Each returns the
    description of the world: seed, scenario, data mode, length in weeks, the current time `now`, generator
    version. Times are simulated microseconds, as in the ledger. None returns which case is which or the answers."""

    def describe(self) -> dict: ...

    def advance(self, until: int) -> dict: ...

    def inject(self, case: str, target: str | None = None) -> dict: ...


class WorldRefused(Exception):
    """The generator does not know a scenario, data mode, seed or incident code it was given."""


@dataclass
class Clock:
    """The panel's simulated clock (10.S7): paused or running, and how fast (simulated seconds per second of the
    server). World settings change only while it is paused (section 4.1). `since` is the server time the clock was
    last read; `carry` the simulated microseconds owed that do not yet make a whole day."""
    running: bool = False
    speed: int = 1
    since: float | None = None
    carry: int = 0


def catch_up(trial: Trial, now: float, policy: DemoPolicy) -> int:
    """Move a running world on by whole simulated days: the generator writes the day (`advance`), then the core
    makes one pass over it (`trial.step`). The world moves only at day ends, so the ledger depends on how many days
    went by and never on when the screens called (10.N2, 10.S7); the server's clock only decides how many. A
    backlog beyond `demo_days_per_call` is dropped: a slow machine slows the world down instead of stalling a
    call. Returns the days stepped. The caller holds the trial's lock."""
    c = trial.clock
    if not c.running or trial.world is None:
        return 0
    owed = c.carry + int((now - (c.since if c.since is not None else now)) * 1_000_000) * c.speed
    c.since = now
    days, c.carry = divmod(owed, DAY_US)
    steps = min(days, policy.demo_days_per_call)
    for _ in range(steps):
        until = trial.world.describe()["now"] + DAY_US
        trial.world.advance(until)
        if trial.step is not None:
            trial.step(until)
    return steps


def core_step(trial: Trial, packs: dict[str, PackRun]) -> Callable[[int], None]:
    """One pass of the core at the end of a simulated day: the detection layer (step 1, clusters, step 2, fresh
    alerts), the triage agent on every alert still waiting (4 section 1), then the coordinator on every case not
    closed."""
    detection = Detection(trial.led, packs)

    def step(now_us: int) -> None:
        detection.run(fmt_time(now_us))
        triage(trial.led, trial.co)
        for e in trial.led.scan(type_="CaseOpened"):
            p = e.get("payload")
            if p is not None and trial.led.life(p["case_id"]).status != "closed":
                trial.co.tick(p["case_id"])
    return step


__all__ = ["DAY_US", "Clock", "DemoPolicy", "WorldControl", "WorldRefused", "catch_up", "core_step"]
