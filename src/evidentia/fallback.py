"""The C1+ package and the dossier the system hands in by itself (part 4 section 5.3, part 9 section 1).

C1+ is the system without a model: every deterministic tool of every pack, the verdict from `score_typology` and the
deterministic look-alikes, the score from g (thiet-ke.md, "C1+"). Two steps, because the case's state decides what
the ledger takes (1.W12):

- `prepare`, while an agent still holds the case (investigating, revising, challenging): the validator runs
  `score_typology` of every pack of the round, which costs the case nothing (3.C8); and when no hypothesis of the
  case is C1+'s top, the core proposes it (`HypothesisProposed` by system, statement_template `c1.top`).
- `__call__(life, kind)`, once the case waits for people: the DossierSubmitted payload, `rule_fallback` or
  `insufficient` from the C1+ package, `not_run` from the investigator's own last dossier (4.Q12).

The payload passes the same computation as an agent's dossier: both verdicts, the indicator table and the confidence
come from the checker (5.T26); the front page fields follow 9 section 1.3 with no claim to cite, so the suspicious
transfer list is empty (9 section 1.4 takes the leaves of claims). No pack is named here (10.N6).
"""

from __future__ import annotations

from fractions import Fraction

from .canon import fmt_time
from .decision import EXPLAINED, FAILED, MET, DecisionPolicy, top_contradictions
from .detect import policy_in_force
from .ledger import Identity, Submission
from .lifecycle import DAY_US, CaseLife
from .packapi import View
from .rows import ratio_text
from .tools import Toolbox, typology_versions
from .verdict import GModel, boards, situation, verdicts

VALIDATOR = "validator"
VERSION = "c1+1"
CORE = Identity("system", "core", "core")
TEMPLATE = "c1.top"
DECISIVE = 3
AGENT_STATES = ("investigating", "revising", "challenging")
KINDS = {"typology": "typology_id", "look_alike": "look_alike_id"}


class Fallback:
    """The coordinator's `dossier_maker`, with the C1+ step it runs before a case leaves an agent's hands."""

    def __init__(self, tb: Toolbox, g: GModel, policy: DecisionPolicy | None = None):
        self.tb, self.g, self.policy = tb, g, policy or DecisionPolicy()

    @property
    def led(self):
        return self.tb.led

    def _head(self) -> int:
        return self.led.head()["ledger_offset"]

    # ---------- while an agent still holds the case ----------

    def prepare(self, life: CaseLife) -> None:
        if life.status not in AGENT_STATES:
            return
        off = self._head()
        for tid in sorted(typology_versions(self.tb, life.case_id, off)):
            self.tb.call(agent_id=VALIDATOR, agent_version=VERSION, case_id=life.case_id, tool="score_typology",
                         params={"typology_id": tid}, phase=life.status, role="validator")
        if life.status == "challenging":
            return                                     # the investigator's dossier names its own hypothesis
        off = self._head()
        top = self._top(life.case_id, off)
        if self._matching(life.case_id, top) is None:
            self._propose(life, top, off)

    def _top(self, case_id: str, offset: int) -> dict:
        v, _ = verdicts(self.tb, case_id, offset, {}, (), self.g, self.policy)
        return v["agent_verdict"]["top"]

    def _matching(self, case_id: str, top: dict) -> str | None:
        """The latest hypothesis of the case that is this top: same kind, and same typology or look-alike."""
        kind, ident = top["hypothesis_kind"], top["id"]
        kind = "unclassified" if kind == "no_match" else kind
        found = None
        for e in self.led.case_events(case_id):
            p = e.get("payload")
            if e["type"] != "HypothesisProposed" or p is None or p["hypothesis_kind"] != kind:
                continue
            field = KINDS.get(kind)
            if field is not None and p.get(field) != ident:
                continue
            if kind == "novel_legit" and p["hypothesis_id"] != ident:
                continue
            found = p["hypothesis_id"]
        return found

    def _propose(self, life: CaseLife, top: dict, offset: int) -> None:
        kind = "unclassified" if top["hypothesis_kind"] == "no_match" else top["hypothesis_kind"]
        p = {"hypothesis_id": f"hyp:c1:{life.case_id}:{offset}", "case_id": life.case_id,
             "statement_template": TEMPLATE, "hypothesis_kind": kind}
        if kind in KINDS:
            p[KINDS[kind]] = top["id"]
        if kind == "novel_legit":                              # C1+ never stands a novel_legit of its own
            return
        opened = self.led.case_events(life.case_id)[0]["id"]
        self.led.append([Submission("HypothesisProposed", p, fmt_time(self.led.clock.now_us()), "inferred",
                                    derived_from=[opened])], CORE, {life.case_id: self.led.case_head(life.case_id)})

    # ---------- once the case waits for people ----------

    def __call__(self, life: CaseLife, kind: str) -> dict:
        if kind == "not_run":
            return self._not_run(life)
        return self._c1(life, kind)

    def _last_dossier(self, case_id: str) -> dict | None:
        d = [e["payload"] for e in self.led.case_events(case_id) if e["type"] == "DossierSubmitted" and e.get("payload")]
        return d[-1] if d else None

    def _next_version(self, case_id: str) -> int:
        last = self._last_dossier(case_id)
        return last["version"] + 1 if last else 1

    def _not_run(self, life: CaseLife) -> dict:
        """C5: the challenger did not run; the investigator's work is handed in as it was (4.Q12)."""
        last = self._last_dossier(life.case_id)
        if last is None:
            raise RuntimeError("not_run needs the investigator's dossier")
        return dict(last) | {"version": last["version"] + 1, "challenge_status": "not_run"}

    def _validator_step(self, case_id: str) -> str:
        steps = [e["payload"]["step_id"] for e in self.led.case_events(case_id)
                 if e["type"] == "AgentStepRecorded" and e.get("payload") and e["payload"]["agent_id"] == VALIDATOR]
        if not steps:
            raise RuntimeError("the C1+ package was not prepared before the case left the agent")
        return steps[-1]

    def _c1(self, life: CaseLife, kind: str) -> dict:
        case_id = life.case_id
        off = self._head()
        opened = self.led.case_events(case_id)[0]["payload"]
        reason = life.history[-1]["reason"] if life.history else kind
        base = {"dossier_id": f"dos:{case_id}", "case_id": case_id, "version": self._next_version(case_id),
                "dossier_offset": off, "overrides": [], "cluster_ref": opened["subject_cluster_ref"],
                "reference_set_version": "refset:none",
                "policy_version": policy_in_force(self.led, off, self.led.clock.now_us())[0] or opened["policy_version"],
                "draft_action_ids": [], "produced_by": "rule_fallback", "fallback_reason": reason,
                "challenge_status": "not_run", "validator_report": self._validator_step(case_id), "flags": [],
                "suspicious_transfer_refs": []}
        base["indicator_table"] = self._rows(case_id, off)
        out, _ = verdicts(self.tb, case_id, off, base, (), self.g, self.policy)
        top = out["agent_verdict"]["top"]
        hyp = self._matching(case_id, top)
        if hyp is None and life.history and life.history[-1]["from"] == "challenging":
            hyp = (self._last_dossier(case_id) or {}).get("top_hypothesis")   # nothing new is proposed there
        if hyp is None:
            raise RuntimeError("the C1+ hypothesis was not proposed before the case left the agent")
        out["top_hypothesis"] = hyp
        sit = situation(self.tb, case_id, off, self.g)
        board = {f"{r['typology_id']}:{r['indicator_id']}": r["state"] for r in out["indicator_table"]}
        out["decisive_refs"], out["top_contradictions"] = self._decisive(top, board, sit)
        out["amount_at_risk"], out["inflow_7d"] = self._amounts(case_id, top, off)
        return out

    def _rows(self, case_id: str, offset: int) -> list[dict]:
        """Coverage from score_typology; a leaf that is not coverage-sensitive saw everything (3 section 4.2).
        There is no claim, so no evidence handle."""
        out = []
        for bd in boards(self.tb, case_id, offset):
            for r in bd.rows:
                tid, iid = r["indicator_id"].split(":", 1)
                cov = ratio_text(Fraction(r["coverage"])) if r["coverage"] else "1"   # score_typology says "n/d"
                out.append({"typology_id": tid, "indicator_id": iid, "coverage": cov, "evidence": []})
        return out

    def _decisive(self, top: dict, board: dict[str, str], sit) -> tuple[list[dict], list[str]]:
        """9 section 1.3 with no agent to choose: the 3 met indicators of the top typology with the largest w, and
        the 3 failed or explained ones (7.2 with no challenger)."""
        if top["hypothesis_kind"] != "typology":
            return [], []
        m = next((s for s in sit.scorings if s.typology_id == top["id"]), None)
        if m is None:
            return [], []
        idx = {i: n for n, i in enumerate(m.weights)}
        met = [i for i in m.weights if board.get(f"{m.typology_id}:{i}") == MET]
        met.sort(key=lambda i: (-m.weights[i][0], idx[i]))
        refs = [{"ref": i, "kind": "indicator", "stance": "supports", "state": MET} for i in met[:DECISIVE]]
        against = top_contradictions(board, m, DECISIVE)
        for c in against:
            refs.append({"ref": c.split(":", 1)[1], "kind": "indicator", "stance": "contradicts",
                         "state": board[c] if board[c] in (FAILED, EXPLAINED) else FAILED})
        return refs, against

    def _amounts(self, case_id: str, top: dict, offset: int) -> tuple[int, int]:
        """amount_at_risk: E_victim of the top typology, E_other when it has none (9 section 1.3); inflow_7d: money
        into the cluster from outside in the 7 days to now, less what had left the cluster before (circulating)."""
        case = self.tb.case(case_id, offset)
        net = self.tb.network(case, offset)
        now = self.led.clock.now_us()
        circ = net.circulating
        inflow = sum(max(0, f.amount - circ.get(f.in_id or "", 0)) for f in net.paid_in if now - 7 * DAY_US < f.at <= now)
        harm = {"E_victim": 0, "E_other": 0}
        if top["hypothesis_kind"] == "typology":
            run = self.tb.packs.get((top["id"], typology_versions(self.tb, case_id, offset).get(top["id"])))
            fn = getattr(run.code, "harm", None) if run is not None else None
            if fn is not None:
                harm = fn(View(net))
        at_risk = harm["E_victim"] if harm["E_victim"] else harm["E_other"]
        return int(at_risk), int(inflow)


__all__ = ["CORE", "TEMPLATE", "VALIDATOR", "Fallback"]
