"""The generator behind the panel (contract L2 of docs/phan-cong.md), for one trial world.

    BackgroundWorld(seed, data)   ->  a new synthetic ledger with the background population, stopped at the time 0
                                      of the scenario; `describe`, `advance(until)`, `inject(case, target)`

Until the generator's `build_world` is on main, the only world is the background population (the only scenario,
`background`) on clean data; anything else is refused (`WorldRefused`), never faked. Swapping in `build_world`
changes this file only.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from evidentia.api.demo import WorldRefused
from evidentia.canon import parse_time
from evidentia.ledger import Ledger
from evidentia_gen import SimulatedClock
from evidentia_gen.background import BackgroundPolicy, BackgroundPopulation
from evidentia_gen.commerce import load_commerce_policy
from evidentia_gen.population import PopulationComposition
from evidentia_gen.profiles import load_profile_policy, load_world_configuration

ROOT = Path(__file__).resolve().parents[2]
SPEC = ROOT / "docs" / "dac-ta" / "kich-ban.yaml"
SCENARIOS = ("background",)
DATA = ("clean",)
INCIDENTS: tuple[str, ...] = ()                   # none until the generator writes K8-K14
INSTITUTION = "inst:synthetic"


@dataclass(frozen=True)
class Size:
    """How big a world is: the generator's background policy and its population mix (10.S9)."""
    policy: BackgroundPolicy
    composition: PopulationComposition

    @classmethod
    def profile(cls, name: str = "demo", spec: Path = SPEC) -> Size:
        return cls(load_profile_policy(spec, name), load_world_configuration(spec, name).composition)


class BackgroundWorld:
    """A trial world on the background population. Its ledger is new, synthetic and seeded by the scenario and
    seed, so the same choice gives the same ledger byte for byte (12.C2) and the same projection keys, which a
    tape needs (12.C5)."""

    def __init__(self, scenario: str, data: str, seed: int, size: Size):
        if scenario not in SCENARIOS or data not in DATA or type(seed) is not int or seed < 0:
            raise WorldRefused(f"{scenario}/{data}")
        self.scenario, self.data, self.seed, self.size = scenario, data, seed, size
        self.led = Ledger(":memory:", institution_id=INSTITUTION, ledger_kind="synthetic",
                          clock=SimulatedClock(size.policy.setup_start), seed=f"{scenario}|{seed}".encode())
        self.gen = BackgroundPopulation(seed, self.led, size.policy, composition=size.composition,
                                        commerce=load_commerce_policy())

    def start(self) -> dict:
        """The background weeks, up to the time 0 of the scenario (contract: build_world stops there)."""
        return self.advance(self.size.policy.scenario_start)

    def describe(self) -> dict:
        p = self.size.policy
        return {"seed": self.seed, "scenario": self.scenario, "data": self.data,
                "weeks": p.background_weeks + p.scenario_weeks, "now": self.led.clock.now_us(),
                "generator_version": p.version,
                "start": parse_time(p.baseline_start), "background_weeks": p.background_weeks}

    def advance(self, until: int) -> dict:
        """Up to `until`, or to the end of the world: past it nothing more happens (the world is over)."""
        until = min(until, self.size.policy.end)
        if until > self.led.clock.now_us():
            self.gen.advance(until)
        return self.describe()

    def inject(self, case: str, target: str | None = None) -> dict:
        raise WorldRefused(case)                         # no incident until the generator's scenarios are on main


def background(size: Size):
    """`worlds(scenario, data, seed)` for the Composer: a background world, already at the time 0 of the scenario."""
    def make(scenario: str, data: str, seed: int) -> BackgroundWorld:
        w = BackgroundWorld(scenario, data, seed, size)
        w.start()
        return w
    return make


__all__ = ["DATA", "INCIDENTS", "SCENARIOS", "BackgroundWorld", "Size", "background"]
