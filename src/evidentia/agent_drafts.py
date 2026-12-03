"""The investigator's drafts of actions (part 3 section 2.4 `draft_action`, part 9 section 2.2, 9.A1, 9.A5, 9.A6).

`draft_action` only keeps a draft: an `AgentStepRecorded` of the agent, nothing else. The agent names

    action_kind      one of DRAFTABLE that the institution's registry lists
    target           a member of the case's cluster (a party), or one of its accounts for a restriction; none for a
                     report, whose target is the cluster
    hypothesis_id    the suspicious hypothesis the action rests on; its supporting claims are the justification

and the draft is refused at once (a semantic error) when the kind cannot be drafted, the target is not a member
that may be acted on (3.V13: core, c at the threshold, not core only through the flow family), the hypothesis is
not a suspicious one of the case with supporting claims, or, for a warning, a condition of 9 section 2.4 does not
hold on the deterministic table.

`submit_dossier` names the drafts it carries in `draft_action_ids` (the calls that drafted them). When the dossier
goes in, each is checked again at the dossier offset; the ones that still hold become `ActionRequested` with
`produced_by = agent`, written in the same batch as the `DossierSubmitted` that lists them (9.A1). A draft whose
target no longer qualifies, whose claims went stale, or whose (kind, target) is already pending, approved or in
force (9.A6) is left out with its reason, never returned. No pack or scenario name is written here (10.N6).
"""

from __future__ import annotations

from . import actions as act
from .checker import Checker
from .drafting import DraftPolicy, eligible, warning_conditions, warning_facts
from .network import recorded_members
from .tools import Toolbox, ToolError, case_policy

TOOL = "draft_action"
DRAFTABLE = (act.SAR, act.WARNING, act.RESTRICTION, "contact_customer", "reverification")
SUSPICIOUS_KINDS = ("typology", "unclassified")


def draft_shape(params: dict) -> dict:
    """The fields of a draft, or a semantic error: no other key, no prose."""
    if not isinstance(params, dict) or set(params) - {"action_kind", "target", "hypothesis_id"}:
        raise ToolError("semantic", "schema")
    kind, target, hid = params.get("action_kind"), params.get("target"), params.get("hypothesis_id")
    if not isinstance(kind, str) or not isinstance(hid, str) or not (target is None or isinstance(target, str)):
        raise ToolError("semantic", "schema")
    return {"action_kind": kind, "target": target, "hypothesis_id": hid}


class DraftDesk:
    def __init__(self, checker: Checker):
        self.ck = checker

    @property
    def tb(self) -> Toolbox:
        return self.ck.tools

    def _events(self, case_id: str) -> list[dict]:
        return [e for e in self.tb.led.case_events(case_id) if e.get("payload") is not None]

    def _cluster(self, case_id: str) -> str:
        opened = next(e["payload"] for e in self._events(case_id) if e["type"] == "CaseOpened")
        return opened["subject_cluster_ref"].split("@", 1)[0]

    # ---------- the call ----------

    def draft_action(self, *, agent_id: str, agent_version: str, case_id: str, params: dict,
                     phase: str = "investigating") -> dict:
        p = draft_shape(params)
        off = self.tb.led.head()["ledger_offset"]
        target, claims = self._check(case_id, p, off)
        step = self.ck._record(agent_id, agent_version, case_id, TOOL, p,
                               {"target": target, "justification": claims}, phase)
        return {"step_id": step["step_id"]}

    def _check(self, case_id: str, p: dict, offset: int) -> tuple[str, list[str]]:
        """The target and the justification of a draft, checked at `offset`; a semantic error when it cannot be
        drafted."""
        kind = p["action_kind"]
        if kind not in DRAFTABLE or kind not in self.tb.led.registry.get("action_kind", set()):
            raise ToolError("semantic", "draft_kind")          # and the institution's registry lists it (1.W1)
        claims, typology = self._justification(case_id, p["hypothesis_id"])
        pol = DraftPolicy.of(case_policy(self.tb, case_id, offset))
        cluster = self._cluster(case_id)
        if kind == act.SAR:
            if p["target"] is not None:
                raise ToolError("semantic", "draft_target")
            return cluster, claims
        if self._why_not(cluster, kind, p["target"], offset, pol) is not None:
            raise ToolError("semantic", "draft_target")
        if kind == act.WARNING and not self._warning_holds(case_id, offset, typology, pol):
            raise ToolError("semantic", "draft_conditions")
        return p["target"], claims

    def _justification(self, case_id: str, hid: str) -> tuple[list[str], str | None]:
        """The supporting claims of a suspicious hypothesis of the case, and its typology."""
        hyp = next((e["payload"] for e in self._events(case_id)
                    if e["type"] == "HypothesisProposed" and e["payload"]["hypothesis_id"] == hid), None)
        if hyp is None or hyp["hypothesis_kind"] not in SUSPICIOUS_KINDS:
            raise ToolError("semantic", "draft_justification")
        claims = sorted({e["payload"]["claim_id"] for e in self._events(case_id)
                         if e["type"] == "EvidenceAttached" and e["payload"]["hypothesis_id"] == hid
                         and e["payload"]["claim"].get("stance") == "supports"})
        if not claims:
            raise ToolError("semantic", "draft_justification")
        return claims, hyp.get("typology_id")

    def _why_not(self, cluster: str, kind: str, target: str | None, offset: int, pol: DraftPolicy) -> str | None:
        """9.A5, 3.V13: why the target cannot be acted on, or None. A restriction is on an account of an eligible
        member; every other kind is on the member itself."""
        members = recorded_members(self.tb.led, offset).get(cluster, {})
        if kind == act.RESTRICTION:
            w = self.tb.world(offset)
            if target not in w.accounts:
                return "not_an_account"
            m = members.get(target) or members.get(w.holder(target) or "")
        else:
            m = members.get(target)
        if m is None:
            return "not_a_member"
        return eligible(m, pol)

    def _warning_holds(self, case_id: str, offset: int, typology: str | None, pol: DraftPolicy) -> bool:
        """9 section 2.4 on the deterministic table, for the typology of the hypothesis."""
        if typology is None:
            return False
        f = warning_facts(self.tb, case_id, offset, typology)
        return f is not None and not warning_conditions(f, pol)

    # ---------- with the dossier ----------

    def known(self, case_id: str, ids: list[str]) -> tuple[list[str], list[str]]:
        """The ids that name an accepted draft of the case, and the others."""
        mine = {s["step_id"] for s in self.tb.steps(case_id) if s["tool"] == TOOL and s["status"] == "ok"
                and s["agent_id"] not in ("validator", "core")}
        return [i for i in ids if i in mine], [i for i in ids if i not in mine]

    def requests(self, life, d: dict, ids: list[str], stale: list[str], now: int
                 ) -> tuple[list[dict], list[dict]]:
        """The ActionRequested payloads of dossier `d` for the drafts `ids`, checked again at the dossier offset,
        and the drafts left out with why (9.A5, 9.A6)."""
        case_id = life.case_id
        off = d["dossier_offset"]
        steps = {s["step_id"]: self.tb.decode(s["input"]) for s in self.tb.steps(case_id) if s["tool"] == TOOL}
        states = life.states(now)
        taken = {(a.kind, a.target) for aid, a in life.actions.items() if states[aid] in act.LIVE}
        filed = any(states[aid] == act.FILED for aid, a in life.actions.items() if a.kind == act.SAR)
        out, left = [], []
        for i in self.known(case_id, ids)[0]:
            p = steps[i]
            try:
                target, claims = self._check(case_id, p, off)
            except ToolError as e:
                left.append({"draft": i, "reason": e.code})
                continue
            claims = [c for c in claims if c not in stale]
            key = (p["action_kind"], target)
            if not claims:
                left.append({"draft": i, "reason": "stale_justification"})
            elif key in taken or (p["action_kind"] == act.SAR and filed):
                left.append({"draft": i, "reason": "already_live"})
            else:
                taken.add(key)
                out.append({"action_id": f"action:{case_id}:{d['version']}:{key[0]}:{target}", "case_id": case_id,
                            "dossier_id": d["dossier_id"], "action_kind": key[0], "target_ref": target,
                            "justification": claims, "approvals_required": str(act.POLICY.approvals(key[0])),
                            "produced_by": "agent"})
        return out, left


__all__ = ["DRAFTABLE", "TOOL", "DraftDesk", "draft_shape"]
