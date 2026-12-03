"""Overrides, step 1: `propose_override` (part 3 sections 2.4 and 6.3, part 5 sections 5 and 6).

The investigator proposes one override. Its own step carries the full text. The checker then runs, in this order:

    schema          the four kinds of 5.1, and every claim's schema (3.V1, 3.V2); every error is listed
    attempts        at most `override_attempts` per override_key in the case (5.1)
    value           each claim true at its call
    coverage        the coverage rules and n_min for a claim that clears suspicion (3 section 4.1)
    tainted         5.2.3 for a down flip; for an up flip, one untainted claim, not external_category alone
    robustness      at the standard params and with the window moved one period each way (3 section 4.3)
    look_alikes     an up flip tried a look-alike that explains the cell; unclassified ran every look-alike
    discrimination  5.2.2 and 5.2.4: discriminating power measured on the reference set (5 section 6), positive
                    evidence for a core cell

From `coverage` on, the agent learns only the name of the first group that failed, never a number. The checker
writes `AgentStepRecorded{agent_id = validator, tool = check_override}` whether the override passed or not; that
step holds the measurements, and no agent role reads it. A failed override is answered with
`DossierReturned{override}`: the case keeps its state, and it does not count towards K.

A down flip names the legitimate hypothesis it belongs to (`hypothesis_id`): a look_alike or novel_legit
hypothesis already proposed in the case (5.2.1).
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from .canon import fmt_time
from .checker import Checker
from .claims import NE as CLAIM_NE
from .claims import TRUE, Context, Step, leaves, validate
from .decision import (
    DOWN,
    INDICATOR,
    LOOK_ALIKE,
    NOVEL_LEGIT,
    UNCLASSIFIED,
    UP,
    ClaimFacts,
    DecisionPolicy,
    Override,
    admit,
    attempt_allowed,
    discriminates,
    operators,
    override_id,
    override_key,
    predicates,
)
from .discrimination import Frame, NotNormal, age_of, counts, indicator_at, indicator_met, normalise, tally
from .ledger import Identity, Submission
from .tools import SYSTEM_AGENTS, Toolbox, ToolError, indicator_state, request_knobs, typology_versions
from .verdict import GModel, situation

TOOL = "propose_override"
CHECK = "check_override"
VALIDATOR = "validator"
GROUPS = ("schema", "attempts", "value", "coverage", "tainted", "robustness", "look_alikes", "discrimination")
KINDS = {INDICATOR: (DOWN, UP), LOOK_ALIKE: (DOWN, UP), NOVEL_LEGIT: (DOWN,), UNCLASSIFIED: (UP,)}
FIELDS = {"target_kind", "target_id", "direction", "explains", "claims"}
COVERAGE_WHY = ("coverage", "coverage_positive", "narrower_than_standard", "fewer_hops_than_standard", "empty", "ratio")


@dataclass
class Packs:
    """The packs in force for the case: the latest version of each typology."""
    runs: dict

    def look_alike(self, la_id: str):
        for tid, run in sorted(self.runs.items()):
            if la_id in run.pack.look_alikes:
                return tid, run.pack.look_alikes[la_id]
        return None, None

    def cells(self) -> set[str]:
        return {f"{tid}:{i}" for tid, run in self.runs.items() for i in run.pack.indicators}


def in_force(tb: Toolbox) -> Packs:
    latest: dict = {}
    for (tid, _), run in sorted(tb.packs.items()):
        latest[tid] = run
    return Packs(latest)


class OverrideDesk:
    """Step 1 of the two-step override. `refset` is the frozen reference set (5 section 6.1); only the checker runs
    predicates on it."""

    def __init__(self, checker: Checker, g: GModel, refset, policy: DecisionPolicy | None = None):
        self.ck, self.g, self.refset = checker, g, refset
        self.policy = policy or DecisionPolicy()

    @property
    def tb(self) -> Toolbox:
        return self.ck.tools

    def _head(self) -> int:
        return self.tb.led.head()["ledger_offset"]

    def _events(self, case_id: str) -> list[dict]:
        return list(self.tb._case_events(case_id))

    # ---------- the call ----------

    def propose_override(self, *, agent_id: str, agent_version: str, case_id: str, override: dict,
                         hypothesis_id: str | None = None, phase: str = "investigating") -> dict:
        if not isinstance(override, dict):
            raise ToolError("semantic", "schema")
        params = {"override": override, "hypothesis_id": hypothesis_id}
        proposal = self.ck._record(agent_id, agent_version, case_id, TOOL, params, {}, phase)
        packs = in_force(self.tb)
        o = {k: override.get(k) for k in sorted(FIELDS)}
        errors, la = self._schema(case_id, o, hypothesis_id, packs)
        oid = override_id(_body(o)) if not errors else None
        key = override_key(case_id, o["target_kind"], o["target_id"], o["direction"]) if not errors else None
        record: dict = {"proposal": proposal["step_id"], "override_id": oid, "override_key": key,
                        "hypothesis_id": hypothesis_id}
        group = "schema" if errors else None
        if group is None and not attempt_allowed(self._keys(case_id), key, self.policy):
            group = "attempts"
        kept = None
        if group is None:
            group, kept, measured = self._checks(case_id, o, hypothesis_id, packs, la)
            record |= measured
        record |= {"passed": group is None, "failed_group": group, "errors": errors,
                   "explains": sorted(kept.explains) if kept else [], "measured": sorted(kept.measured) if kept else []}
        self.ck._record(VALIDATOR, "core", case_id, CHECK, record, {}, phase)
        if group is not None:
            self._return(case_id, phase, group, errors)
        out = {"passed": group is None, "failed_group": group, "override_id": oid, "step_id": proposal["step_id"]}
        if errors:
            out["errors"] = errors
        if kept is not None:
            out["explains"] = sorted(kept.explains)                  # pass or fail per cell; no number (6.3)
        return out

    def passed(self, case_id: str) -> dict[str, dict]:
        """override_id -> the validator's record, for every override of the case that passed step 1, with the
        override as the agent proposed it (`override`)."""
        steps = self.tb.steps(case_id)
        proposals = {s["step_id"]: self.tb.decode(s["input"]) for s in steps if s["tool"] == TOOL}
        out = {}
        for s in steps:
            if s["tool"] == CHECK and s["agent_id"] == VALIDATOR:
                r = self.tb.decode(s["input"])
                if r.get("passed"):
                    out[r["override_id"]] = r | {"override": proposals[r["proposal"]]["override"]}
        return out

    # ---------- groups ----------

    def _keys(self, case_id: str) -> list[str]:
        return [self.tb.decode(s["input"]).get("override_key") for s in self.tb.steps(case_id)
                if s["tool"] == CHECK and s["agent_id"] == VALIDATOR]

    def _schema(self, case_id: str, o: dict, hid: str | None, packs: Packs) -> tuple[list[str], object]:
        errs: list[str] = []
        kind, tid, direction, expl, claims = (o["target_kind"], o["target_id"], o["direction"], o["explains"],
                                             o["claims"])
        if kind not in KINDS:
            return ["target_kind"], None
        if direction not in KINDS[kind]:
            errs.append("direction")
        if not isinstance(expl, list) or not all(isinstance(x, str) for x in expl):
            return errs + ["explains"], None
        la = None
        if kind == INDICATOR:
            if tid not in packs.cells():
                errs.append("target_id")
            elif direction == DOWN and expl != [tid]:
                errs.append("explains")                                    # 5.1: exactly that indicator
        elif kind == LOOK_ALIKE:
            _, la = packs.look_alike(tid) if isinstance(tid, str) else (None, None)
            if la is None:
                errs.append("target_id")
            elif sorted(expl) != sorted(la.explains):
                errs.append("explains")                                    # copied from the pack, not changed
        elif kind == NOVEL_LEGIT:
            if tid != NOVEL_LEGIT:
                errs.append("target_id")
            if not expl or not set(expl) <= packs.cells():
                errs.append("explains")
        elif kind == UNCLASSIFIED:
            if tid != UNCLASSIFIED:
                errs.append("target_id")
            if expl:
                errs.append("explains")
        if not isinstance(claims, list) or not claims or not all(isinstance(c, dict) for c in claims):
            return errs + ["claims"], la
        light = self.ck._light(self.ck._index())
        for n, c in enumerate(claims):
            errs += [f"claims[{n}]:{e}" for e in validate(c, light, self.ck.reg, case_id, self.ck.policy)]
        if direction == DOWN:
            errs += self._hypothesis(case_id, kind, tid, expl, hid)
        elif hid is not None:
            errs.append("hypothesis_id")                                    # only a down flip belongs to one
        return errs, la

    def _hypothesis(self, case_id: str, kind: str, tid, expl: list[str], hid: str | None) -> list[str]:
        """5.2.1: a down flip belongs to a legitimate hypothesis of the case."""
        h = next((e["payload"] for e in self._events(case_id) if e["type"] == "HypothesisProposed"
                  and e["payload"]["hypothesis_id"] == hid), None)
        if h is None or h["hypothesis_kind"] not in (LOOK_ALIKE, NOVEL_LEGIT):
            return ["hypothesis_id"]
        if kind == LOOK_ALIKE and h.get("look_alike_id") != tid:
            return ["hypothesis_id"]
        if kind == NOVEL_LEGIT and (h["hypothesis_kind"] != NOVEL_LEGIT or sorted(h.get("explains") or []) != sorted(expl)):
            return ["hypothesis_id"]
        if kind == INDICATOR:
            covers = h.get("explains") or []
            if h["hypothesis_kind"] == LOOK_ALIKE:
                _, la = in_force(self.tb).look_alike(h.get("look_alike_id"))
                covers = list(la.explains) if la is not None else []
            if tid not in covers:
                return ["hypothesis_id"]
        return []

    def _checks(self, case_id: str, o: dict, hid: str | None, packs: Packs, la) -> tuple[str | None, Override | None, dict]:
        down = o["direction"] == DOWN
        std = self._standard(case_id, o["claims"])
        light = self.ck._light(self.ck._index())
        per: list[dict] = []
        for c in o["claims"]:
            v = self.ck.check(case_id, c, Context(clearing=down, standard=std))
            per.append({"state": v.state, "why": v.why, "tainted": v.tainted, "claim_id": v.claim_id,
                        "coverage": None if v.coverage is None else str(v.coverage)})
        measured: dict = {"claims": per}
        if any(p["state"] not in (TRUE, CLAIM_NE) for p in per):
            return "value", None, measured
        if any(p["state"] == CLAIM_NE and set(p["why"]) - {"tainted_clearing"} for p in per):
            return "coverage", None, measured
        if down and any(p["tainted"] for p in per):
            return "tainted", None, measured
        if not down and (all(p["tainted"] for p in per)
                         or all(predicates(c) == frozenset({"external_category"}) for c in o["claims"])):
            return "tainted", None, measured
        period = self.refset.period_days
        robust = [self.ck.robustness(case_id, c, Context(clearing=down, standard=std), std, period) for c in o["claims"]]
        measured["robustness"] = robust
        if "not_effective" in robust:
            return "robustness", None, measured
        tried, ran_all = self._tried(case_id, o, packs)
        if not tried or (o["target_kind"] == UNCLASSIFIED and not ran_all):
            return "look_alikes", None, measured
        facts, disc = self._facts(case_id, o, hid, packs, la, light, std, per)
        measured["discrimination"] = disc
        cores = {x for s in self.g.scorings.values() for x in s.core_cells()}
        ov = Override(override_id(_body(o)), o["target_kind"], o["target_id"], o["direction"],
                      frozenset(o["explains"]), hid)
        kept, why = admit(ov, facts, cores, self.policy, tried_look_alike=tried, ran_all_look_alikes=ran_all)
        measured["admit"] = why
        return (None if kept is not None else "discrimination"), kept, measured

    def _standard(self, case_id: str, claims: list[dict]) -> dict[str, dict]:
        """3 section 4.3: the pack names no standard params for these tools, so the tool's default holds: the case
        window."""
        case = self.tb.case(case_id, self._head())
        a, b = case.window
        w = {k: d.isoformat() for k, d in (("from", a), ("to", b)) if d is not None}
        light = self.ck._light(self.ck._index())
        tools = {light(x["tool_call_ref"]).tool for c in claims for x in leaves(c["expr"]) if light(x["tool_call_ref"])}
        return {t: {"window": w} for t in sorted(tools)}

    def _tried(self, case_id: str, o: dict, packs: Packs) -> tuple[bool, bool]:
        """Read from the ledger: the typologies whose score_typology an agent ran (each runs every look-alike test of
        its pack)."""
        ran = {self.tb.decode(s["input"]).get("typology_id") for s in self.tb.steps(case_id)
               if s["tool"] == "score_typology" and s["agent_id"] not in SYSTEM_AGENTS and s["status"] == "ok"}
        ran_all = set(packs.runs) <= ran
        if o["direction"] != UP or o["target_kind"] != INDICATOR:
            return True, ran_all
        mine = [tid for tid, run in packs.runs.items() for la in run.pack.look_alikes.values()
                if o["target_id"] in la.explains]
        return (not mine or bool(set(mine) & ran)), ran_all

    # ---------- discriminating power (5 section 6) ----------

    def _facts(self, case_id: str, o: dict, hid: str | None, packs: Packs, la, light, std, per) -> tuple[list, list]:
        off = self._head()
        period = self.refset.period_days
        fr = Frame(self.tb, case_id, off, period)
        age = age_of(self.tb, case_id, off, period)
        legit, suspect = self.refset.side("legit"), self.refset.side("suspect")
        down = o["direction"] == DOWN
        cells = list(o["explains"]) if down else ([o["target_id"]] if o["target_kind"] == INDICATOR else
                                                  list(la.explains) if la is not None else [])
        support = self._supported(o, hid, la, packs) if down else suspect
        facts, disc = [], []
        for c, p in zip(o["claims"], per, strict=True):
            row: dict = {"claim_id": p["claim_id"], "cells": {}}
            try:
                tpl = normalise(c, light, fr, self.ck.reg)
            except NotNormal as e:
                row["not_normal"] = e.args[0] if e.args else "not_normal"
                tpl = None
            good: set[str] = set()
            rare = False
            if tpl is not None:
                for j in cells:
                    t = j.partition(":")[0]
                    keep = indicator_met(self.tb.packs, t, j) if down else None
                    opp = counts(tpl, {x: self.refset.clusters(x) for x in (suspect if down else legit)}, age,
                                 self.ck.reg, period, self.ck.policy, keep, self.tb.packs)
                    sup = None if support is None else counts(tpl, {x: self.refset.clusters(x) for x in support}, age,
                                                              self.ck.reg, period, self.ck.policy, None, self.tb.packs)
                    ok = discriminates(opp, sup, self.policy)
                    row["cells"][j] = {"opposite": _pairs(opp), "supported": _pairs(sup), "ok": ok}
                    if ok:
                        good.add(j)
                if o["target_kind"] == UNCLASSIFIED:
                    rare, row["rare"] = self._rare(tpl, case_id, off, age, legit, packs)
                    if discriminates(counts(tpl, {x: self.refset.clusters(x) for x in legit}, age, self.ck.reg,
                                            period, self.ck.policy, None, self.tb.packs), None, self.policy):
                        good.add(UNCLASSIFIED)
            positive = down and self.ck.check(case_id, c, Context(clearing=True, positive=True, standard=std)).state == TRUE
            tools = frozenset(t for x in leaves(c["expr"]) if (t := _tool(light, x)))
            facts.append(ClaimFacts(p["claim_id"], tools, operators(c), predicates(c), p["tainted"], positive,
                                    frozenset(good), rare))
            disc.append(row | {"positive": positive})
        return facts, disc

    def refutes(self, case_id: str, claim: dict, cells: list[str]) -> tuple[bool, dict]:
        """5 section 7.2: an objection to a down flip of the cells `cells` discriminates the other way (6.3): the
        opposite side is every legitimate type, keeping the clusters where j is met; the supported side is the
        suspicious types. It refutes when it does so on at least one cell. Returns the measurements as well, for the
        checker's own step."""
        off = self._head()
        period = self.refset.period_days
        light = self.ck._light(self.ck._index())
        try:
            tpl = normalise(claim, light, Frame(self.tb, case_id, off, period), self.ck.reg)
        except NotNormal as e:
            return False, {"not_normal": e.args[0] if e.args else "not_normal"}
        age = age_of(self.tb, case_id, off, period)
        legit, suspect = self.refset.side("legit"), self.refset.side("suspect")
        out: dict = {}
        for j in cells:
            t = j.partition(":")[0]
            opp = counts(tpl, {x: self.refset.clusters(x) for x in legit}, age, self.ck.reg, period, self.ck.policy,
                         indicator_met(self.tb.packs, t, j), self.tb.packs)
            sup = counts(tpl, {x: self.refset.clusters(x) for x in suspect}, age, self.ck.reg, period, self.ck.policy,
                         None, self.tb.packs)
            out[j] = {"opposite": _pairs(opp), "supported": _pairs(sup), "ok": discriminates(opp, sup, self.policy)}
        return any(x["ok"] for x in out.values()), {"cells": out}

    def test_request(self, case_id: str, offset: int, tr: dict, cells: list[str]) -> tuple[bool, dict]:
        """5 section 7.2: an objection written as a test request, measured as the claim "indicator j is met with
        these params". j is each cell of the down flip that belongs to the typology `target_id` and rests on `tool`.
        It must hold on the case at `offset` (the dossier offset), or the challenge is refused; then it refutes when
        it discriminates the other way on at least one such j, as `refutes` does for a claim."""
        if tr["target_kind"] != "typology":
            raise ToolError("semantic", "objection_kind")             # a look-alike has no indicator to meet
        tid = tr["target_id"]
        run = self.tb.packs.get((tid, typology_versions(self.tb, case_id, offset).get(tid)))
        mine = [] if run is None else [j for j in cells if j.partition(":")[0] == tid
                                       and tr["tool"] in run.pack.indicators[j.partition(":")[2]].tools]
        if not mine:
            raise ToolError("semantic", "objection_target")
        knobs = request_knobs(tr["tool"], tr["params"], (tr["tool"],), self.tb.s.window_max_days)
        held = [j for j in mine if indicator_state(self.tb, case_id, offset, tid, j, knobs) == "met"]
        if not held:
            raise ToolError("semantic", "objection_false")
        age = age_of(self.tb, case_id, self._head(), self.refset.period_days)
        legit, suspect = self.refset.side("legit"), self.refset.side("suspect")
        out: dict = {}
        for j in held:
            t = j.partition(":")[0]
            state = indicator_at(self.tb.packs, t, j, knobs)
            opp = tally(state, {x: self.refset.clusters(x) for x in legit}, age, indicator_met(self.tb.packs, t, j))
            sup = tally(state, {x: self.refset.clusters(x) for x in suspect}, age)
            out[j] = {"opposite": _pairs(opp), "supported": _pairs(sup), "ok": discriminates(opp, sup, self.policy)}
        return any(x["ok"] for x in out.values()), {"cells": out, "knobs": knobs}

    def _supported(self, o: dict, hid: str | None, la, packs: Packs) -> list[str] | None:
        """6.3: the types of the look-alike; for an indicator, those of the legitimate hypothesis it belongs to.
        novel_legit has none (5.2)."""
        if o["target_kind"] == LOOK_ALIKE:
            return list(la.reference_types)
        return self._hypothesis_types(hid, packs)                   # a novel_legit hypothesis gives None

    def _hypothesis_types(self, hid: str | None, packs: Packs) -> list[str] | None:
        for e in self.tb.led.scan(type_="HypothesisProposed"):
            p = e.get("payload")
            if p is not None and p["hypothesis_id"] == hid:
                if p["hypothesis_kind"] == LOOK_ALIKE:
                    _, la = packs.look_alike(p.get("look_alike_id"))
                    return list(la.reference_types) if la is not None else []
                return None
        return []

    def _rare(self, tpl, case_id: str, off: int, age: int, legit: list[str], packs: Packs) -> tuple[bool, dict]:
        """5.2, unclassified: true on ≤ 20% of the legitimate reference clusters pooled, and on ≤ 20% of the types of
        each standing look-alike."""
        cut = self.policy.disc_opposite_max
        per = counts(tpl, {x: self.refset.clusters(x) for x in legit}, age, self.ck.reg, self.refset.period_days,
                     self.ck.policy, None, self.tb.packs)
        k, n = sum(a for a, _ in per.values()), sum(b for _, b in per.values())
        ok = n > 0 and Fraction(k, n) <= cut
        standing = situation(self.tb, case_id, off, self.g).standing
        for la_id in sorted(standing):
            _, la = packs.look_alike(la_id)
            types = [t for t in (la.reference_types if la is not None else ()) if t in per]
            a, b = sum(per[t][0] for t in types), sum(per[t][1] for t in types)
            if b and Fraction(a, b) > cut:
                ok = False
        return ok, {"pooled": [k, n], "per_type": _pairs(per)}

    # ---------- the answer ----------

    def _return(self, case_id: str, phase: str, group: str, errors: list[str]) -> None:
        """Every schema error is listed; past the schema, only the group's name (6.3)."""
        attempt = 1 + sum(1 for e in self._events(case_id)
                          if e["type"] == "DossierReturned" and e["payload"]["return_kind"] == "override")
        codes = [_code(e) for e in errors] if group == "schema" else [group]
        fails = [{"check": c, "at": "override"} for c in dict.fromkeys(codes)]
        ret = {"case_id": case_id, "return_kind": "override", "phase": phase, "attempt": attempt,
               "failed_checks": fails}
        last = self.ck._last(case_id)
        self.tb.led.append([Submission("DossierReturned", ret, fmt_time(self.tb.led.clock.now_us()), "observed")],
                           Identity("system", VALIDATOR, "core"), {case_id: last})


def _code(err: str) -> str:
    """A schema error as a code the agent can be shown: `schema_<field>`, or `claim<n>_<check>` for a claim."""
    if err.startswith("claims["):
        n = err[len("claims["):err.index("]")]
        parts = err.split(":")
        return f"claim{n}_{parts[1].lower() if len(parts) > 1 else 'schema'}"
    return f"schema_{err}"


def _body(o: dict) -> dict:
    return {k: o[k] for k in ("target_kind", "target_id", "direction", "explains", "claims")}


def _pairs(c: dict | None) -> dict | None:
    return None if c is None else {k: [a, b] for k, (a, b) in sorted(c.items())}


def _tool(light, leaf: dict) -> str | None:
    s: Step | None = light(leaf["tool_call_ref"])
    return s.tool if s is not None else None


__all__ = ["CHECK", "GROUPS", "TOOL", "OverrideDesk", "in_force"]
