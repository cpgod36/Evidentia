"""What an agent's model reads (part 8 section 2): typed segments built from the ledger, never text.

    opening(case_id)          the case's scope (accounts, window) and the packs of its round, by name (S0)
    result(case_id, step_id)  what one call gave: its rows, or why it gave none

A read call that ran is named first (`returns.step`), so a claim can cite it as its `tool_call_ref`. Rows go as
`rows.*` segments, one per row, each ending with the row's handle so a claim can cite it (3.C6). One
result shows at most `PROMPT_ROWS` rows, the largest by money first (3.C5 picks the same way); the rest the model
does not see, and the predicates still run on the whole result (3.C5). A row with a value the gate would refuse is
left out here rather than have the gate refuse the whole send (8.G3) and leave the agent with no way forward.

A write call answers in its own words: the hypothesis recorded, or not (3.Q3: the claims that did not hold are not
named, the checker's measures stay with it); the dossier passed, or each check it failed (6.2).
"""

from __future__ import annotations

from .canon import content_hash
from .claims import TOOL_ROWS
from .gate import Gate, Refused, Segment, Value, row_kind
from .rows import ROW_TYPES
from .templates import TEMPLATES
from .tools import SYSTEM_AGENTS, Toolbox, ToolError, typology_versions

PROMPT_ROWS = 50
RETURN_CHECKS = 20                    # checks named from one return; the rest the agent meets on the next one
ROW_SEGMENTS = {
    "R_flow": ("rows.flow", ("from_unit", "to_unit", "hop", "amount", "count", "rail", "period", "handle")),
    "R_netpos": ("rows.netpos", ("unit", "period", "in", "out", "cum_net", "first_in", "handle")),
    "R_period": ("rows.period", ("period", "in", "out", "new_payers", "returning_payers", "handle")),
    "R_funding": ("rows.funding", ("payout", "payee_unit", "source", "source_kind", "amount", "share", "method",
                                   "handle")),
    "R_cp": ("rows.counterparty", ("unit", "role", "amount", "count", "round_share", "handle")),
    "R_member": ("rows.member", ("ref", "tier", "tier_noflow", "c", "handle")),
    "R_link": ("rows.link", ("ref_a", "ref_b", "kind", "public_id", "same_onboarding_group", "handle")),
    "R_indicator": ("indicators.state", ("indicator_id", "state", "coverage")),
}


class Prompt:
    def __init__(self, gate: Gate):
        self.gate = gate

    @property
    def tb(self) -> Toolbox:
        return self.gate.tb

    def _fits(self, case_id: str, seg: Segment) -> bool:
        try:
            for v in seg.values:
                self.gate.value(case_id, TEMPLATES[seg.template_id].kind, v)
        except (Refused, ToolError):
            return False
        return True

    # ---------- the start of a session ----------

    def opening(self, case_id: str) -> list[Segment]:
        events = self.gate.led.case_events(case_id)
        opened = next(e for e in events if e["type"] == "CaseOpened")
        out = [Segment("case.account", (Value("alias", opened["id"], f"scope.accounts.{i}"),))
               for i in range(len(opened["payload"]["scope"]["accounts"]))]
        out.append(Segment("case.window", (Value("time", opened["id"], "scope.window.from"),
                                           Value("time", opened["id"], "scope.window.to"))))
        head = self.gate.led.head()["ledger_offset"]
        versions = typology_versions(self.tb, case_id, head)
        for e in self.gate.led.scan(type_="TypologyPublished"):
            p = e.get("payload")
            if p is not None and versions.get(p["typology_id"]) == p["version"]:
                out.append(Segment("pack.typology", (Value("enum", e["id"], "typology_id"),
                                                     Value("count", e["id"], "version"))))
        return [s for s in out if self._fits(case_id, s)]

    # ---------- what a call gave ----------

    def result(self, case_id: str, step_id: str | None) -> list[Segment]:
        if step_id is None:
            return [Segment("returns.none")]
        ev = next((e for e in self.gate.led.case_events(case_id)
                   if e["type"] == "AgentStepRecorded" and e["payload"]["step_id"] == step_id), None)
        if ev is None:
            return [Segment("returns.none")]
        step = ev["payload"]
        if step["status"] != "ok":
            return [Segment("returns.call", (Value("enum", ev["id"], "error_class"),))]
        if step["tool"] == "propose_hypothesis":
            return self._hypothesis(case_id, step_id)
        if step["tool"] == "submit_dossier":
            return self._dossier(case_id, ev)
        if step["tool"] == "propose_override":
            return self._override(case_id, ev)
        if step["tool"] == "challenge":
            return self._challenged(case_id, ev)
        if step["tool"] == "draft_action":
            seg = Segment("returns.draft", (Value("alias", ev["id"], "step_id"),))
            return [seg] if self._fits(case_id, seg) else [Segment("returns.hidden")]
        rt = TOOL_ROWS.get(step["tool"])
        named = Segment("returns.step", (Value("alias", ev["id"], "step_id"),))
        named = [named] if self._fits(case_id, named) else []
        rows = self.gate.rows_of(case_id)
        mine = []
        while (h := Toolbox.handle(step_id, len(mine))) in rows:
            mine.append((h, rows[h][1]))
        if not mine:
            return [*named, Segment("returns.empty")]
        if rt not in ROW_SEGMENTS:
            return [*named, Segment("returns.hidden")]
        template, cols = ROW_SEGMENTS[rt]
        money = ROW_TYPES[rt].money
        order = sorted(range(len(mine)), key=lambda i: (-(int(mine[i][1].get(money) or 0) if money else 0), i))
        out = []
        for i in sorted(order[:PROMPT_ROWS]):
            h, row = mine[i]
            vals = tuple(Value(row_kind(rt, c, h if c == "handle" else row.get(c)), h, c) for c in cols)
            seg = Segment(template, vals)
            if self._fits(case_id, seg):
                out.append(seg)
        return [*named, *(out or [Segment("returns.hidden")])]

    def _hypothesis(self, case_id: str, step_id: str) -> list[Segment]:
        hid = "hyp:" + content_hash([case_id, step_id])[:24]          # as the checker names it
        ev = next((e for e in self.gate.led.case_events(case_id)
                   if e["type"] == "HypothesisProposed" and e["payload"]["hypothesis_id"] == hid), None)
        if ev is None:
            return [Segment("returns.not_written")]
        seg = Segment("returns.hypothesis", (Value("alias", ev["id"], "hypothesis_id"),))
        return [seg] if self._fits(case_id, seg) else [Segment("returns.hidden")]

    def _challenged(self, case_id: str, step_ev: dict) -> list[Segment]:
        """The verdict the core computed for this challenge (7.3)."""
        hc = next((e for e in self.gate.led.case_events(case_id, step_ev["ledger_offset"] + 1)
                   if e["type"] == "HypothesisChallenged"), None)
        if hc is None:
            return [Segment("returns.hidden")]
        seg = Segment("returns.challenged", (Value("enum", hc["id"], "verdict"),))
        return [seg] if self._fits(case_id, seg) else [Segment("returns.hidden")]

    def _override(self, case_id: str, step_ev: dict) -> list[Segment]:
        """Step 1 of the override: passed, named by the call that proposed it; or the checks it failed, with no
        number (3 section 6.3)."""
        ret = None
        for e in self.gate.led.case_events(case_id, step_ev["ledger_offset"] + 1):
            p = e["payload"] or {}
            if e["type"] == "AgentStepRecorded" and p.get("agent_id") not in SYSTEM_AGENTS:
                break
            if e["type"] == "DossierReturned" and p.get("return_kind") == "override":
                ret = e
                break
        if ret is None:
            seg = Segment("returns.override", (Value("alias", step_ev["id"], "step_id"),))
            return [seg] if self._fits(case_id, seg) else [Segment("returns.hidden")]
        out = []
        for i in range(min(len(ret["payload"]["failed_checks"]), RETURN_CHECKS)):
            seg = Segment("returns.override_check", (Value("enum", ret["id"], f"failed_checks.{i}.check"),))
            if self._fits(case_id, seg):
                out.append(seg)
        return out or [Segment("returns.hidden")]

    def _dossier(self, case_id: str, step_ev: dict) -> list[Segment]:
        """The return written right after this submit, if any."""
        ret = None
        for e in self.gate.led.case_events(case_id, step_ev["ledger_offset"] + 1):
            if e["type"] == "AgentStepRecorded" and e["payload"]["tool"] == "submit_dossier":
                break
            if e["type"] == "DossierReturned" and e["payload"]["return_kind"] == "dossier":
                ret = e
                break
        if ret is None:
            return [Segment("returns.accepted")]
        out = []
        for i in range(min(len(ret["payload"]["failed_checks"]), RETURN_CHECKS)):
            seg = Segment("returns.check", (Value("enum", ret["id"], f"failed_checks.{i}.check"),
                                            Value("alias", ret["id"], f"failed_checks.{i}.at")))
            if self._fits(case_id, seg):
                out.append(seg)
        return out or [Segment("returns.hidden")]


__all__ = ["PROMPT_ROWS", "RETURN_CHECKS", "ROW_SEGMENTS", "Prompt"]
