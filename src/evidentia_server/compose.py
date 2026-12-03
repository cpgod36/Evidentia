"""One trial world per viewer (12.O1): a generated synthetic ledger, the packs installed, the core and its agents on
the chosen model, the inside model when the model has one (12.O7).

    Composer(setup, desk, worlds).trial(scenario, model, data, seed)  ->  a Trial for the API
    Composer.first()                  ->  the default world, for a new session (12.O1, 12.O3)
    Composer.rebuild(...)             ->  the panel's "Tạo lại thế giới" (12.C2), with the resolved model
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Callable
from dataclasses import dataclass

from evidentia import run_core as rc
from evidentia.api import Trial
from evidentia.api import models as md
from evidentia.api.reviewer import ROLES
from evidentia.checker import Checker
from evidentia.qa import QA
from evidentia.submit import registry_of
from evidentia.tools import Toolbox

PEOPLE = dict(zip(ROLES, rc.STAFF, strict=True))
REVIEWERS = tuple(PEOPLE[r] for r in ROLES if r != "auditor")    # the auditor is never drawn onto a case
FIRST_SID = "server"                                              # the default world takes no session's live run


@dataclass(frozen=True)
class Default:
    """The world a new session starts on (12.O1) and its model (12.O3: a tape of that world when there is one)."""
    scenario: str
    data: str
    seed: int
    model: str


class Composer:
    def __init__(self, setup: rc.Setup, desk: md.ModelDesk, worlds: Callable[[str, str, int], object],
                 default: Default, secret: bytes = b"evidentia-trial"):
        """`worlds(scenario, data, seed)` makes a world (a `.led` and the panel's three ways in) stopped at the time 0
        of its scenario, or raises WorldRefused. `secret` keys each trial's own seed (12.H2)."""
        self.setup, self.desk, self.worlds, self.default, self.secret = setup, desk, worlds, default, secret

    def trial(self, scenario: str, model: md.Model, data: str, seed: int) -> Trial:
        world = self.worlds(scenario, data, seed)
        led = world.led
        rc.install(led, self.setup)
        run = rc.CoreRun(led, self.setup, staff=REVIEWERS)
        tb = Toolbox(led, packs=self.setup.by_version())
        run.runtime = md.agent(led, tb, run.co, model)
        qa = None if model.inside is None else QA(run.co, tb, Checker(tb, registry_of(tb)), model.inside,
                                                    md.projection_key(led))
        key = hmac.new(self.secret, f"trial|{scenario}|{data}|{seed}".encode(), hashlib.sha256).digest()
        return Trial(led, tb, run.co, dict(PEOPLE), key, world=world, model=model.id,
                     model_label=self.desk.label(model.id), step=run.step, qa=qa)

    def first(self) -> Trial:
        d = self.default
        return self.trial(d.scenario, self.desk.resolve(d.model, d.scenario, d.seed, FIRST_SID, ""), d.data, d.seed)

    def rebuild(self, scenario: str, model: md.Model, data: str, seed: int) -> Trial:
        return self.trial(scenario, model, data, seed)


def default_model(desk: md.ModelDesk, scenario: str, seed: int) -> str:
    """12.O3: the recorded model of the default world when a tape of it is here; else the silent model, whose
    cases take the fallback dossier, the same path as a send the tape does not have (12.O5)."""
    for c in desk.choices():
        if c["kind"] == "recorded" and (c["scenario"], c["seed"]) == (scenario, seed):
            return c["id"]
    return "silent"


__all__ = ["PEOPLE", "REVIEWERS", "Composer", "Default", "default_model"]
