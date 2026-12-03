"""The core as a black box over a synthetic world (contract L2 of docs/phan-cong.md, part 12 section 4.1).

The generator and the core take turns, one simulated day at a time, on the same ledger and the same clock:

    setup = load_setup([(pack_yaml, code_py)], policy_yaml, g_yaml)   # files, not names: the core knows no pack
    install(led, setup)                                               # once, after the world is built
    run = CoreRun(led, setup)
    for day in ...:
        world.advance(until)                                          # the generator writes the day
        report = run.day(until)                                       # the core passes over it

`day` runs what the panel's clock runs: the detection layer, the triage agent, then the coordinator on every case
not closed. It returns a plain dict (JSON as it is) of what the day added: alerts, triage outcomes, every case with
its state, and the core's own verdict (C1+, part 5 section 1) on every case not closed, when a g is given. Actions
the institution carried out are ActionExecuted events in the ledger; the generator reads them there.

The generator's tests read only this report and the ledger: nothing in it says which scenario or case a cluster
is (10.S5).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from fractions import Fraction
from pathlib import Path

import yaml

from .canon import content_hash, fmt_time
from .checker import Checker
from .coordinator import Coordinator
from .decision import DecisionPolicy, Scoring
from .detect import ANOMALY, Detection, PackRun, anomaly_definition, policy_in_force
from .fallback import Fallback
from .ledger import Identity, Ledger, Submission
from .network import recorded_clusters, version_members
from .override import OverrideDesk
from .packs import Pack, detector_payloads, load_code, load_pack, payload, read_pack_file
from .submit import Submitter, registry_of
from .tools import Toolbox, ToolError
from .triage import triage
from .verdict import GModel, verdicts

STAFF = ("u:demo:1", "u:demo:2", "u:demo:3", "u:demo:4")      # who signs the setup and who may be drawn
POLICY_VERSION = "policy:demo:1"


@dataclass(frozen=True)
class Setup:
    """The packs (file and code), the policy values and, optionally, a frozen g."""
    runs: dict[str, PackRun]                                     # "typology@version" -> run
    values: dict[str, str]
    g: GModel | None = None
    refset: object | None = None                                 # refset.ReferenceSet; None: overrides are refused

    def by_version(self) -> dict[tuple[str, int], PackRun]:
        return {(r.pack.typology_id, r.pack.version): r for r in self.runs.values()}


def _g(path: str | Path, packs: list[Pack]) -> GModel:
    """A g file: `g_version`, and per typology a `bias` and (w, u) per indicator, written as decimals. The core
    indicators are the pack's."""
    d = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    core = {p.typology_id: frozenset(i for i, x in p.indicators.items() if x.is_core) for p in packs}
    scorings = {}
    for tid, s in d["typologies"].items():
        w = {i: (Fraction(str(x[0])), Fraction(str(x[1]))) for i, x in s["weights"].items()}
        scorings[tid] = Scoring(tid, Fraction(str(s["bias"])), w, core[tid])
    return GModel(str(d["g_version"]), scorings)


def load_setup(packs: list[tuple[str | Path, str | Path]], policy: str | Path, g: str | Path | None = None) -> Setup:
    """Read the pack files and their code (the code passes the 6.G8 audit first), the policy values and g."""
    runs = {}
    for pack_file, code_file in packs:
        pack = load_pack(read_pack_file(Path(pack_file).read_text(encoding="utf-8")))
        runs[f"{pack.typology_id}@{pack.version}"] = PackRun(pack, load_code(str(code_file)))
    values = {str(k): str(v) for k, v in yaml.safe_load(Path(policy).read_text(encoding="utf-8"))["values"].items()}
    return Setup(runs, values, _g(g, [r.pack for r in runs.values()]) if g is not None else None)


def with_reference_set(setup: Setup, recipes: str | Path, per_type: int = 50, periods: int = 17) -> Setup:
    """The setup with its frozen reference set (5 section 6.1). Clusters are built on first use, per type."""
    from .refset import ReferenceSet, load_recipes
    return replace(setup, refset=ReferenceSet(load_recipes(recipes), per_type, periods, setup=setup))


def install(led: Ledger, setup: Setup, staff: tuple[str, ...] = STAFF) -> bool:
    """Activate the policy, the core's anomaly detectors a1–a7 (the cheap filter of step 1), every pack and its
    detectors, signed by two of the staff. Does nothing when a policy is already in force (a world installed
    once). Returns whether it wrote."""
    now = led.clock.now_us()
    if policy_in_force(led, led.head()["ledger_offset"], now)[0] is not None:
        return False
    who = Identity("human", staff[0], staff[0])
    signers = sorted(staff[:2])
    at = fmt_time(now)
    q = {"policy_version": POLICY_VERSION, "values": dict(setup.values), "values_hash": content_hash(setup.values),
         "change_kind": "neutral", "activated_by": signers, "effective_from": at}
    subs = [Submission("PolicyVersionActivated", q, at, "attested")]
    subs += [Submission("DetectorRuleActivated", {"rule_id": i, "version": 1, "definition": anomaly_definition(i),
                                                  "detector_kind": "anomaly", "thresholds_ref": POLICY_VERSION,
                                                  "policy_version": POLICY_VERSION, "approved_by": staff[0]},
                        at, "attested") for i in ANOMALY]
    for run in sorted(setup.runs.values(), key=lambda r: (r.pack.typology_id, r.pack.version)):
        subs.append(Submission("TypologyPublished", payload(run.pack, POLICY_VERSION, signers), at, "attested"))
        subs += [Submission("DetectorRuleActivated", p, at, "attested")
                 for p in detector_payloads(run.pack, POLICY_VERSION, staff[0])]
    led.append(subs, who)
    return True


@dataclass
class CoreRun:
    """One pass of the core per simulated day. `co` is the coordinator to use (the panel passes its own)."""
    led: Ledger
    setup: Setup
    co: Coordinator | None = None
    runtime: object | None = None                             # the agents (runtime.Runtime); None: no agent runs
    turns: int = 10                                           # agent turns per case per pass
    seen: int = field(default=0)
    blocked: dict[str, str] = field(default_factory=dict)   # case -> the state it cannot leave yet
    staff: tuple[str, ...] = STAFF                            # who the coordinator may draw (an auditor is not)

    def __post_init__(self):
        if self.co is None:
            maker = None
            if self.setup.g is not None:                       # the system's own dossier needs C1+, so g
                tb = Toolbox(self.led, packs=self.setup.by_version())
                ck = Checker(tb, registry_of(tb))
                desk = OverrideDesk(ck, self.setup.g, self.setup.refset) if self.setup.refset is not None else None
                maker = Submitter(ck, Fallback(tb, self.setup.g), desk)
            self.co = Coordinator(self.led, pool=list(self.staff), dossier_maker=maker)
        self.detection = Detection(self.led, self.setup.runs)
        self.seen = self.led.head()["ledger_offset"]

    def step(self, now_us: int) -> None:
        """Detection, triage, then the coordinator on every case not closed, and the agents' turns when a runtime
        is given."""
        self.detection.run(fmt_time(now_us))
        triage(self.led, self.co)
        for e in self.led.scan(type_="CaseOpened"):
            p = e.get("payload")
            if p is None or self.led.life(p["case_id"]).status == "closed":
                continue
            try:
                self.co.tick(p["case_id"])
                if self.runtime is not None:
                    self.runtime.run(p["case_id"], self.turns)
            except RuntimeError:
                if self.co.dossier_maker is not None:
                    raise
                self.blocked[p["case_id"]] = self.led.life(p["case_id"]).status   # no fallback dossier yet (part 9)
            else:
                self.blocked.pop(p["case_id"], None)

    def day(self, now_us: int) -> dict:
        """Run the core over the day and report what it added."""
        since = self.seen
        self.step(now_us)
        out = report(self.led, since, self.setup)
        self.seen = out["head"]
        return out | {"now": fmt_time(now_us), "blocked": dict(sorted(self.blocked.items()))}


def report(led: Ledger, since: int, setup: Setup) -> dict:
    """Alerts and triage outcomes written after `since`, every case with its state, and C1+ on the cases not
    closed (when the setup has a g). An alert carries the members of the cluster version it names; a case, the
    version of its cluster that C1+ reads (the one in force at `head`) and its members; C1+ is read at `head`."""
    head = led.head()["ledger_offset"]
    alerts = [{"offset": e["ledger_offset"], "alert_id": p["alert_id"], "detector_id": p["detector_id"],
               "typology_id": p.get("typology_id"), "subject_refs": list(p["subject_refs"]),
               "reason_codes": list(p["reason_codes"]),
               "members": {r: version_members(led, r, e["ledger_offset"]) for r in p["subject_refs"]}}
              for e in led.scan(since + 1, head, "AlertRaised") if (p := e.get("payload"))]
    now = recorded_clusters(led, head)
    triaged = [{"offset": e["ledger_offset"], "alert_id": p["alert_id"], "outcome": p["triage_outcome"],
                "case_id": p.get("case_id")}
               for e in led.scan(since + 1, head, "AlertTriaged") if (p := e.get("payload"))]
    cases, c1 = [], {}
    tb = Toolbox(led, packs=setup.by_version())
    for e in led.scan(1, head, "CaseOpened"):
        p = e.get("payload")
        if p is None:
            continue
        life = led.life(p["case_id"])
        c = now.get(p["subject_cluster_ref"].split("@", 1)[0])
        cases.append({"case_id": p["case_id"], "opened_at": e["ledger_offset"], "cluster": p["subject_cluster_ref"],
                      "read_mode": p["read_mode"], "trigger_kind": p["trigger_kind"], "status": life.status,
                      "c1_cluster": f"{c.id}@{c.version}" if c else None,
                      "c1_members": [{"ref": r, "tier": t} for r, _, t in c.members] if c else []})
        if setup.g is not None and life.status != "closed":
            try:
                v, _ = verdicts(tb, p["case_id"], head, {}, (), setup.g, DecisionPolicy())
            except ToolError as err:
                c1[p["case_id"]] = {"error": err.code}
            else:
                top = v["c1_verdict"]["top"]
                c1[p["case_id"]] = {"top": {"kind": top["hypothesis_kind"], "id": top["id"]},
                                    "confidence": v.get("confidence"), "at": head}
    return {"head": head, "alerts": alerts, "triaged": triaged, "cases": cases, "c1": c1}


__all__ = ["POLICY_VERSION", "STAFF", "CoreRun", "Setup", "install", "load_setup", "report"]
