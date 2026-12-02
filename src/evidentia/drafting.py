"""The drafts the core writes by itself (part 9 section 2.2): a report when a verdict is suspicious (9.A2), and a
public warning only on the deterministic table, when the seven conditions of section 2.4 hold (9.A3, 9.Q10).

    warning_facts(tb, case_id, offset, typology)  ->  what section 2.4 looks at, from the deterministic table
    warning_conditions(facts, policy)             ->  the conditions that do not hold (empty: all hold)
    core_drafts(life, dossier, members, ...)      ->  the ActionRequested payloads, and the targets left out (9.A5)
    Drafter(tb)                                   ->  what the coordinator calls once a dossier is under review

A pack adds what only it knows through its code: `warning(view) -> {"harmed", "loss", "checks"}`, lower bounds of
the people harmed (not linked to the cluster) and of their loss, and its own conditions; `WARNING_NEEDS_CORES`
asks that every core indicator be met. No pack or scenario name is written here (10.N6).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction

from . import actions as act
from .canon import fmt_time
from .decision import MET, takes_effect
from .ledger import Submission
from .network import recorded_members
from .packapi import View
from .tools import Toolbox, ToolError, case_policy
from .verdict import boards

NOT_EVALUABLE, FAILED = "not_evaluable", "failed"
HEX64 = re.compile(r"^[0-9a-f]{64}$")

W_TOOLS, W_ROBUST, W_LOOK_ALIKE, W_HARMED, W_PACK, W_FLOW, W_LOSS = (
    "w1_two_tools", "w2_cluster_robust", "w3_look_alike", "w4_harmed", "w5_pack", "w6_flow_evidence", "w7_loss")


@dataclass(frozen=True)
class DraftPolicy:
    harmed_min: int = 20                             # section 5: people harmed, not linked to the cluster
    warn_loss_min: int = 200_000_000                 # policy.warn_loss_min (10.Q3)
    member_threshold: Fraction = Fraction(9, 10)     # policy.action_member_threshold (2 section 3; calibrated)

    @classmethod
    def of(cls, values: dict) -> DraftPolicy:
        d = cls()
        return cls(int(values.get("warn_harmed_min", d.harmed_min)), int(values.get("warn_loss_min", d.warn_loss_min)),
                   Fraction(values.get("action_member_threshold", d.member_threshold)))


@dataclass(frozen=True)
class WarningFacts:
    """Section 2.4 on the deterministic table of one typology. Every field is a lower bound or a fact; a field
    nobody could compute says so (None) and the condition does not hold."""
    met: tuple[tuple[str, tuple[str, ...]], ...]            # met indicators and the tools each reads
    robust: bool | None                                     # cluster_robust
    look_alikes: tuple[tuple[str, tuple[str, ...]], ...]    # each look-alike and the states of its separating tests
    harmed: int                                             # people harmed, not linked, the pack's lower bound
    loss: int                                               # their loss, the pack's lower bound
    pack_checks: tuple[tuple[str, bool], ...]               # what the pack itself asks
    flow_evidence: bool                                     # flow evidence that does not come from complaints


def two_tools(met) -> bool:
    """Condition 1: two met indicators that two different tools stand for."""
    return any(a != b for i, (_, ta) in enumerate(met) for _, tb in met[i + 1:] for a in ta for b in tb)


def look_alike_blocks(states: tuple[str, ...]) -> bool:
    """Condition 3: a look-alike blocks when it matches. A not_evaluable test blocks only when every other
    separating test of it is met; so: no test failed, and at most one not evaluable."""
    return bool(states) and FAILED not in states and states.count(NOT_EVALUABLE) <= 1


def warning_conditions(f: WarningFacts, pol: DraftPolicy) -> list[str]:
    bad = []
    if not two_tools(f.met):
        bad.append(W_TOOLS)
    if f.robust is not True:
        bad.append(W_ROBUST)
    if any(look_alike_blocks(s) for _, s in f.look_alikes):
        bad.append(W_LOOK_ALIKE)
    if f.harmed < pol.harmed_min:
        bad.append(W_HARMED)
    if not all(ok for _, ok in f.pack_checks):
        bad.append(W_PACK)
    if not f.flow_evidence:
        bad.append(W_FLOW)
    if f.loss < pol.warn_loss_min:
        bad.append(W_LOSS)
    return bad


def warning_facts(tb: Toolbox, case_id: str, offset: int, typology_id: str,
                  robust: bool | None = None) -> WarningFacts | None:
    """Section 2.4 from score_typology without overrides (9.Q10): an up-flip of the agent never counts. `robust`
    comes from cluster_sensitivity; without it the condition does not hold."""
    bd = next((b for b in boards(tb, case_id, offset) if b.typology_id == typology_id), None)
    run = tb.packs.get((typology_id, bd.version)) if bd else None
    if bd is None or run is None:
        return None
    own = {i: x for i, x in run.pack.indicators.items()}
    state = {r["indicator_id"].split(":", 1)[-1]: r["state"] for r in bd.rows}
    met = tuple((i, own[i].tools) for i in sorted(state) if state[i] == MET and i in own)
    tests: dict[str, list[str]] = {}
    for r in sorted(bd.look_alikes, key=lambda r: (r["look_alike_id"], r["test_id"])):
        if r["test_id"] != "all":
            tests.setdefault(r["look_alike_id"], []).append(r["state"])
    checks: list[tuple[str, bool]] = []
    if getattr(run.code, "WARNING_NEEDS_CORES", False):
        checks.append(("cores_met", all(state.get(i) == MET for i in run.pack.core_indicators())))
    harmed = loss = 0
    if hasattr(run.code, "warning"):
        case = tb.case(case_id, offset)
        try:
            w = run.code.warning(View(tb.network(case, offset)))
        except ToolError:
            w = None
        if w is not None:
            harmed, loss = int(w["harmed"]), int(w["loss"])
            checks += sorted((str(k), bool(v)) for k, v in w["checks"].items())
    else:
        checks.append(("pack_has_no_warning", False))
    return WarningFacts(met, robust, tuple((k, tuple(v)) for k, v in sorted(tests.items())), harmed, loss,
                        tuple(checks), bool(met))


def eligible(member: dict, pol: DraftPolicy) -> str | None:
    """9.A5, 3.V13: why a member cannot be a target, or None. A core member with c at the threshold, and core not
    only through the flow family (tier_noflow)."""
    if member["tier"] != "core":
        return "not_core"
    if Fraction(member["c"]) < pol.member_threshold:
        return "below_threshold"
    if set(member.get("basis_families") or ()) <= {"coordinated_flow"}:
        return "core_only_by_flow"
    return None


def _payload(case_id: str, d: dict, kind: str, target: str, claims: list[str]) -> dict:
    need = act.POLICY.approvals(kind)
    return {"action_id": f"action:{case_id}:{d['version']}:{kind}:{target}", "case_id": case_id,
            "dossier_id": d["dossier_id"], "action_kind": kind, "target_ref": target, "justification": claims,
            "approvals_required": str(need), "produced_by": "rule_fallback"}


def core_drafts(life, d: dict, statuses: dict[str, str], members: list[dict], now: int,
                facts: Callable[[str], WarningFacts | None], pol: DraftPolicy) -> tuple[list[dict], list[dict]]:
    """The drafts for dossier `d`, and the targets left out with why (9.A5).

    9.A2: a report when either verdict is suspicious or unclassified, whatever the agent drafted.
    9.A3: a warning per eligible member only on an agent dossier that was challenged, with both verdicts on the same
    typology, no down-flip standing, and every condition of section 2.4.
    9.A6: nothing already pending, approved or in force on the same target, nothing this dossier already has, and
    no report once one was filed (the dossier carries report_followup instead)."""
    states = life.states(now)
    version = (d["dossier_id"], d["version"])
    taken = {(a.kind, a.target) for aid, a in life.actions.items()
             if states[aid] in act.LIVE or a.dossier == version}
    filed = any(states[aid] == act.FILED for aid, a in life.actions.items() if a.kind == act.SAR)
    claims = _claims(d)
    cluster = d["cluster_ref"].split("@", 1)[0]
    out, left = [], []
    tops = (d["c1_verdict"]["top"], d["agent_verdict"]["top"])
    if any(t["hypothesis_kind"] in act.SUSPICIOUS for t in tops) and not filed and (act.SAR, cluster) not in taken:
        out.append(_payload(life.case_id, d, act.SAR, cluster, claims))
    if not warning_due(d, statuses, facts, pol):
        return out, left
    for m in sorted(members, key=lambda m: m["ref"]):
        why = eligible(m, pol)
        if why is not None:
            left.append({"kind": act.WARNING, "target": m["ref"], "reason": why})
        elif (act.WARNING, m["ref"]) not in taken:
            out.append(_payload(life.case_id, d, act.WARNING, m["ref"], claims))
    return out, left


def _claims(d: dict) -> list[str]:
    return sorted({x["ref"] for x in d["decisive_refs"]
                   if x["stance"] == "supports" and x["state"] == MET and HEX64.match(x["ref"])})


def warning_due(d: dict, statuses: dict[str, str], facts: Callable[[str], WarningFacts | None],
                pol: DraftPolicy) -> bool:
    """9.A3: an agent dossier that was challenged, both verdicts on the same typology, no down-flip standing, and
    every condition of section 2.4 on the deterministic table."""
    tops = (d["c1_verdict"]["top"], d["agent_verdict"]["top"])
    same = tops[0] == tops[1] and tops[0]["hypothesis_kind"] == "typology"
    down = any(o["direction"] == "down" and takes_effect("down", statuses.get(o["id"], "not_run")) for o in d["overrides"])
    if d["produced_by"] != "agent" or d["challenge_status"] != "run" or not same or down:
        return False
    f = facts(tops[0]["id"])
    return f is not None and not warning_conditions(f, pol)


def escalation_drafts(life, d: dict, statuses: dict[str, str], members: list[dict], now: int,
                      facts: Callable[[str], WarningFacts | None], pol: DraftPolicy,
                      accounts_of: Callable[[str], list[str]], n: int) -> list[dict]:
    """9.R2: round `n` of the 48-hour escalation. A restriction on every account of each eligible member and, when
    9.A3 and section 2.4 hold, a warning on the member, for the two people drawn to decide together. Nothing on a
    target that already has the same kind pending, approved or in force (9.A6)."""
    states = life.states(now)
    taken = {(a.kind, a.target) for aid, a in life.actions.items() if states[aid] in act.LIVE}
    claims = _claims(d)
    warn = warning_due(d, statuses, facts, pol)
    out = []
    for m in sorted(members, key=lambda m: m["ref"]):
        if eligible(m, pol) is not None:
            continue
        targets = [(act.RESTRICTION, acc) for acc in accounts_of(m["ref"])]
        targets += [(act.WARNING, m["ref"])] if warn else []
        for kind, target in targets:
            if (kind, target) not in taken:
                p = _payload(life.case_id, d, kind, target, claims)
                out.append(p | {"action_id": f"action:{life.case_id}:esc{n}:{kind}:{target}"})
    return out


class Drafter:
    """What the coordinator calls when a case is under review: the core's drafts for the latest dossier."""

    def __init__(self, tb: Toolbox, facts: Callable[..., WarningFacts | None] = warning_facts):
        self.tb, self.facts = tb, facts
        self.left: dict[tuple[str, int], list[dict]] = {}

    def _latest(self, life):
        """The latest dossier, the challenge statuses of its overrides, its members, policy and facts."""
        evs = self.tb.led.case_events(life.case_id)
        sub = [e for e in evs if e["type"] == "DossierSubmitted"]
        if not sub:
            return None
        d = sub[-1]["payload"]
        statuses: dict[str, str] = {}
        for e in evs:
            if e["type"] == "HypothesisChallenged" and e["ledger_offset"] <= sub[-1]["ledger_offset"]:
                statuses |= {v["override_id"]: v["status"] for v in e["payload"]["override_verdicts"]}
        off = d["dossier_offset"]
        cluster = d["cluster_ref"].split("@", 1)[0]
        members = list(recorded_members(self.tb.led, off).get(cluster, {}).values())
        pol = DraftPolicy.of(case_policy(self.tb, life.case_id, off))
        return d, statuses, members, pol, lambda tid: self.facts(self.tb, life.case_id, off, tid)

    def __call__(self, life, now: int) -> list[Submission]:
        got = self._latest(life)
        if got is None:
            return []
        d, statuses, members, pol, facts = got
        drafts, left = core_drafts(life, d, statuses, members, now, facts, pol)
        self.left[(life.case_id, d["version"])] = left
        return [Submission("ActionRequested", p, fmt_time(now), "observed") for p in drafts]

    def escalation(self, life, now: int, n: int) -> list[Submission]:
        """9.R2: the drafts of escalation round `n`, written in one batch."""
        got = self._latest(life)
        if got is None:
            return []
        d, statuses, members, pol, facts = got
        w = self.tb.world(d["dossier_offset"])
        drafts = escalation_drafts(life, d, statuses, members, now, facts, pol, w.accounts_of, n)
        return [Submission("ActionRequested", p, fmt_time(now), "observed") for p in drafts]
