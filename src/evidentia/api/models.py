"""Part 12 sections 4.1 and 4.2: which model the agents of a trial world use.

    Tape.of(data)                 ->  a tape file: who was recorded, when, on which world, and its answers (12.O4)
    ModelDesk(values, tapes, live)
        .choices()                ->  the panel's list (12.C4): the four fake models, one row per tape, one per provider
        .resolve(id, scenario, seed, sid, today)  ->  the transport and inside model for a new world; checks 12.C5, 12.O6
        .label(id)                ->  what the screens say about the model (12.O4, 12.T21)
    agent(led, tb, co, model)     ->  the runtime that sends the agents' turns through one gate

A model id is `silent`, `random`, `adversarial`, `recorded:<tape id>` or `provider:<name>`. A fake model stands
for the inside model too (fakes.py), so the inside-only jobs of a recorded world use its tape (12.O7). A live
provider has no inside model here: the trial server has none (section 4.2), so those jobs follow part 8 section 1.2.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
from collections.abc import Callable
from dataclasses import dataclass, field

from .. import fakes
from ..canon import content_hash
from ..coordinator import Coordinator
from ..gate import Gate
from ..ledger import Ledger
from ..providers import parse as parse_providers
from ..runtime import Runtime
from ..tools import Toolbox
from .reviewer import ApiError

FAKE_IDS = ("silent", "random", "adversarial")
TAPE, PROVIDER = "recorded:", "provider:"
TAPE_FIELDS = {"provider", "model", "recorded_on", "scenario", "seed", "entries"}


@dataclass(frozen=True)
class Tape:
    """A recorded run (12.O3, 12.O4): recorded on a synthetic ledger only, with its provider, model and date, and
    the scenario and seed of the world it was recorded on: it matches that world only (12.C5)."""
    provider: str
    model: str
    recorded_on: str                       # YYYY-MM-DD
    scenario: str
    seed: int
    entries: tuple[dict, ...]

    @classmethod
    def of(cls, data: dict) -> Tape:
        if not isinstance(data, dict) or set(data) != TAPE_FIELDS:
            raise ValueError("tape")
        for k in ("provider", "model", "scenario"):
            if not isinstance(data[k], str) or not data[k]:
                raise ValueError("tape")
        if type(data["seed"]) is not int or data["seed"] < 0 or not isinstance(data["entries"], list):
            raise ValueError("tape")
        try:
            dt.date.fromisoformat(data["recorded_on"])
        except (TypeError, ValueError):
            raise ValueError("tape") from None
        tape = cls(data["provider"], data["model"], data["recorded_on"], data["scenario"], data["seed"],
                   tuple(data["entries"]))
        fakes.Recorded(list(tape.entries))                               # the entries are checked once, here
        return tape

    @property
    def id(self) -> str:
        return content_hash({"provider": self.provider, "model": self.model, "recorded_on": self.recorded_on,
                             "scenario": self.scenario, "seed": self.seed, "entries": list(self.entries)})[:12]


@dataclass
class LiveRuns:
    """12.O6: rebuilding a world on a live provider is one run; at most `per_day` a day for the whole server and
    `per_session` per trial session. The count is the server's own, not the ledger's."""
    per_day: int
    per_session: int
    days: dict[str, int] = field(default_factory=dict)
    sessions: dict[str, int] = field(default_factory=dict)

    def left(self, sid: str, today: str) -> int:
        return max(0, min(self.per_day - self.days.get(today, 0), self.per_session - self.sessions.get(sid, 0)))

    def take(self, sid: str, today: str) -> None:
        self.days[today] = self.days.get(today, 0) + 1
        self.sessions[sid] = self.sessions.get(sid, 0) + 1


@dataclass(frozen=True)
class Model:
    """What a new world's agents use: the transport the gate sends through, the inside model, and its label."""
    id: str
    transport: object
    inside: object | None
    live: bool


class ModelDesk:
    def __init__(self, values: dict, tapes: list[Tape], live: LiveRuns,
                 transports: Callable[[], object] | None = None, seed: bytes = b""):
        """`values`: the policy values in force (provider rows, 8 section 6); `transports()`: the real transports,
        made only when a live run is allowed (None: no live provider can run here); `seed`: seeds the random and
        adversarial models of a world, with the world's own seed."""
        self.values, self.live, self.transports, self.seed = values, live, transports, seed
        self.tapes = {t.id: t for t in tapes}
        self.providers = {p.name: p for p in parse_providers(values)[0]}

    def choices(self) -> list[dict]:
        """12.C4: the four fake models (the recorded one once per tape) and the provider rows. A `synthetic_only`
        row says it keeps data (8.D3)."""
        out = [{"id": f, "kind": "fake"} for f in FAKE_IDS]
        out += [{"id": TAPE + i, "kind": "recorded", **self.label(TAPE + i)} for i in sorted(self.tapes)]
        out += [{"id": PROVIDER + n, "kind": "live", **self.label(PROVIDER + n)} for n in sorted(self.providers)]
        return out

    def label(self, model_id: str | None) -> dict | None:
        """12.O4: a recorded model says so, with its provider, model and the day it was recorded; never shown as a
        live run."""
        if model_id is None:
            return None
        if model_id in FAKE_IDS:
            return {"name": model_id, "fake": True}
        if model_id.startswith(TAPE) and model_id[len(TAPE):] in self.tapes:
            t = self.tapes[model_id[len(TAPE):]]
            return {"name": t.model, "provider": t.provider, "recorded_on": t.recorded_on,
                    "scenario": t.scenario, "seed": t.seed}
        if model_id.startswith(PROVIDER) and model_id[len(PROVIDER):] in self.providers:
            p = self.providers[model_id[len(PROVIDER):]]
            return {"name": p.model, "provider": p.name, "live": True, "keeps_data": p.synthetic_only}
        return None

    def resolve(self, model_id: str, scenario: str, seed: int, sid: str, today: str) -> Model:
        """The model of a new world. A tape fits only the scenario and seed it was recorded on (12.C5). A live
        provider takes one of the runs left (12.O6); with none left it is refused before anything is sent (12.T16).
        The run is counted by `taken` once the world is built."""
        if self.label(model_id) is None:
            raise ApiError(422, "unknown_model")
        if model_id.startswith(TAPE):
            t = self.tapes[model_id[len(TAPE):]]
            if (t.scenario, t.seed) != (scenario, seed):
                raise ApiError(422, "tape_locked")
            m = fakes.Recorded(list(t.entries))
            return Model(model_id, m, m, False)
        if model_id.startswith(PROVIDER):
            if self.transports is None or self.live.left(sid, today) <= 0:
                raise ApiError(429, "live_quota")
            return Model(model_id, self.transports(), None, True)
        world_seed = int.from_bytes(hmac.new(self.seed, f"{model_id}|{seed}".encode(), hashlib.sha256).digest()[:8])
        m = {"silent": lambda: fakes.Silent(), "random": lambda: fakes.Random(world_seed),
             "adversarial": lambda: fakes.Adversarial(world_seed)}[model_id]()
        return Model(model_id, m, m, False)

    def taken(self, model: Model, sid: str, today: str) -> None:
        if model.live:
            self.live.take(sid, today)


def projection_key(led: Ledger) -> Callable[[str], bytes]:
    """The key of a case's projection (8 section 3), from the ledger's own index secret."""
    return lambda case_id: hmac.new(led.secret, b"projection|" + case_id.encode(), hashlib.sha256).digest()


def agent(led: Ledger, tb: Toolbox, co: Coordinator, model: Model) -> Runtime:
    """The agents of one trial world: one gate sending through the model's transport, the model's inside model."""
    return Runtime(co, Gate(led, tb, projection_key(led), model.transport), inside=model.inside)


def utc_day(now: Callable[[], float]) -> Callable[[], str]:
    return lambda: dt.datetime.fromtimestamp(now(), dt.UTC).date().isoformat()


__all__ = ["FAKE_IDS", "LiveRuns", "Model", "ModelDesk", "Tape", "agent", "projection_key", "utc_day"]
