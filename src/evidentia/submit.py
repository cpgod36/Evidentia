"""The investigator hands in its dossier (part 3 sections 2.4 and 6.2, part 9 section 1).

`submit_dossier` takes typed fields only, never prose (3.V6, 3.V7 hold by construction):

    top_hypothesis     the hypothesis the agent puts first
    decisive_refs      up to 3 indicators of that typology, written `<typology>:<indicator>` (9 section 1.3)
    confidence         what the agent thinks g gives, a ratio written as a string
    override_ids       overrides that passed step 1 (6.3)
    draft_action_ids   drafts of `draft_action`

Every check runs before anything is answered, so one return lists every failure (6.2):

    v1, v2, v4      each claim of the case, replayed at its call (6.1)
    stale_data      true at its call, no longer true now (3.V5, 6.4)
    tainted         a claim that clears suspicion rests on text the parties wrote (7.2)
    v8              no legitimate hypothesis was tried
    v11             an override that did not pass step 1

The rest is filled in, not returned: the validator runs score_typology of every pack of the round (3.V9, which runs
every look-alike test too); both verdicts, the confidence and the top hypothesis are recomputed (3.V12); a draft
that is not in the case is dropped (3.V13). Where the agent said something else, the step's report says so.

A dossier that fails is answered with `DossierReturned{dossier}`. A return where every failure is stale data does
not count towards K, up to `stale_returns` per case; past that the stale claims are dropped and the dossier goes in
(6.4). A dossier that passes leaves its step, and the DossierSubmitted is built from it when the case leaves the
agents: after the challenge, at C5 when the challenger could not run (4.Q12), or straight away when the case was
already challenged on the same overrides (I2). The claims are checked once more then, at the dossier offset; a claim
that has gone stale since is dropped and flagged `stale_claims_dropped`; a claim that fails for another reason sends
the dossier back instead (C6, C7 from the challenge).

`challenge` is the challenger's one write (part 5 section 7). Its verdict is computed, never said: from the status
of each override of the dossier (7.3), so a dossier with no override passes. The challenger picks the three
strongest pieces of evidence against the hypothesis (`top_contradictions`, 7.2: failed or explained indicators of
the board, or claims of the case that contradict) and what evidence is missing (indicators not evaluable); a pick
that is neither is replaced by the rule's and reported. The core writes `HypothesisChallenged`, then hands the
dossier in, except on a first fail in the round, which goes to revising (C2).
"""

from __future__ import annotations

from dataclasses import replace
from fractions import Fraction

from .agent_drafts import DraftDesk
from .canon import content_hash, fmt_time
from .checker import LEGIT_KINDS, Checker
from .claims import TRUE, Context
from .decision import (
    DOWN,
    EXPLAINED,
    FAILED,
    INDICATOR,
    MET,
    NE,
    NOT_RUN,
    Override,
    cell,
    challenge_verdict,
    decide,
    mandatory,
    mixed_hypotheses,
    status,
    suspect,
    takes_effect,
)
from .detect import policy_in_force
from .fallback import Fallback
from .ledger import Identity, Submission, WriteRejected
from .lifecycle import CaseLife
from .predicates import Registry
from .tools import Toolbox, ToolError, case_policy
from .verdict import situation, verdicts

TOOL = "submit_dossier"
CHALLENGE = "challenge"
MANDATORY = "mandatory_test"
REPORT = "validator_report"
STEP_PHASES = ("investigating", "challenging", "revising", "sealed_scoring", "under_review")
VALIDATOR = Identity("system", "validator", "core")
LISTS = ("decisive_refs", "override_ids", "draft_action_ids")
DECISIVE_MAX = 3


def registry_of(tb: Toolbox) -> Registry:
    """The core predicates and those of every pack loaded, one version per typology (the latest)."""
    reg = Registry()
    latest = {}
    for (tid, version), run in sorted(tb.packs.items()):
        latest[tid] = run
    for tid, run in sorted(latest.items()):
        reg.add_pack(tid, run.pack.predicates)
    return reg


def shape(params: dict) -> dict:
    """The fields of a submit, or a semantic error (3 section 1.3): no other key, no prose, no number as float."""
    if not isinstance(params, dict) or set(params) - {"top_hypothesis", "confidence", *LISTS}:
        raise ToolError("semantic", "schema")
    top = params.get("top_hypothesis")
    if not isinstance(top, str) or not top:
        raise ToolError("semantic", "schema")
    out: dict = {"top_hypothesis": top, "confidence": None}
    for k in LISTS:
        v = params.get(k, [])
        if not isinstance(v, list) or not all(isinstance(x, str) for x in v) or len(set(v)) != len(v):
            raise ToolError("semantic", "schema")
        out[k] = sorted(v) if k != "decisive_refs" else list(v)
    c = params.get("confidence")
    if c is not None:
        try:
            if not isinstance(c, str) or not 0 <= Fraction(c) <= 1:
                raise ValueError(c)
        except (ValueError, ZeroDivisionError) as e:
            raise ToolError("semantic", "schema") from e
        out["confidence"] = str(Fraction(c))
    return out


def challenge_shape(params: dict) -> dict:
    """The challenger's fields: ids, and objections (7.2), each against one override of the dossier, named by its id
    or by the call that proposed it: a claim, or a test request {target_kind, target_id, tool, params} whose params
    are decimals written as strings. No verdict and no status: the core computes them (5.Q6)."""
    if not isinstance(params, dict) or set(params) - {"top_contradictions", "missing_evidence", "objections"}:
        raise ToolError("semantic", "schema")
    out = {}
    for k in ("top_contradictions", "missing_evidence"):
        v = params.get(k, [])
        if not isinstance(v, list) or not all(isinstance(x, str) for x in v) or len(set(v)) != len(v):
            raise ToolError("semantic", "schema")
        out[k] = list(v)
    objs = params.get("objections", [])
    if not isinstance(objs, list) or not all(_objection_shape(x) for x in objs):
        raise ToolError("semantic", "schema")
    out["objections"] = [dict(x) for x in objs]
    return out


def _objection_shape(x) -> bool:
    if not isinstance(x, dict) or not isinstance(x.get("override"), str):
        return False
    if set(x) == {"override", "claim"}:
        return isinstance(x["claim"], dict)
    t = x.get("test_request")
    return (set(x) == {"override", "test_request"} and isinstance(t, dict)
            and set(t) == {"target_kind", "target_id", "tool", "params"}
            and all(isinstance(t[k], str) for k in ("target_kind", "target_id", "tool"))
            and isinstance(t["params"], dict) and all(isinstance(v, str) for v in t["params"].values()))


def _check_code(err: str) -> str:
    """V1:filter -> v1; stale_data and tainted as they are."""
    head = err.split(":", 1)[0]
    return head.lower() if head.startswith("V") else head


class Submitter:
    """The write side of the investigator's hand-in, and the coordinator's dossier maker: the agent's dossier when
    there is an accepted submit, the system's (`Fallback`) otherwise."""

    def __init__(self, checker: Checker, fallback: Fallback, desk=None):
        self.ck, self.fb = checker, fallback
        self.desk = desk                                     # override.OverrideDesk; None: no reference set here
        self.drafts = DraftDesk(checker)
        self._requests: dict[tuple[str, int], list[dict]] = {}
        self.left: dict[tuple[str, int], list[dict]] = {}    # drafts left out at hand-in, with why (9.A5, 9.A6)
        self.reports: dict[tuple[str, int], dict] = {}       # what file_report writes for a dossier built here

    @property
    def tb(self) -> Toolbox:
        return self.ck.tools

    @property
    def led(self):
        return self.tb.led

    def _head(self) -> int:
        return self.led.head()["ledger_offset"]

    def prepare(self, life: CaseLife) -> None:
        self.fb.prepare(life)

    def __call__(self, life: CaseLife, kind: str) -> dict:
        if kind == "not_run" and self.accepted(life.case_id) is not None:
            return self.build(life, "not_run")
        return self.fb(life, kind)

    # ---------- the call ----------

    def submit_dossier(self, *, agent_id: str, agent_version: str, case_id: str, params: dict,
                       phase: str = "investigating") -> dict:
        p = shape(params)
        life = self.led.life(case_id)
        self.fb.prepare(life)                                # 3.V9; and C1+'s top is proposed if nobody did
        off = self._head()
        fails, _ = self._claims(case_id, off)
        if not any(e["type"] == "HypothesisProposed" and e["payload"]["hypothesis_kind"] in LEGIT_KINDS
                   and e["actor"]["kind"] == "agent" for e in self._events(case_id)):
            fails.append({"check": "v8", "at": "hypothesis_kind"})
        _, bad = self._overrides(case_id, p["override_ids"])
        fails += bad
        dropped = self.ck.stale_round([f["check"] for f in fails], self._free_returns(case_id)) == "drop"
        if dropped:
            fails = []                                       # 6.4: the stale claims go, the dossier goes in
        out, _ = verdicts(self.tb, case_id, off, {}, self._effective(case_id, off, p["override_ids"]), self.fb.g,
                          self.fb.policy)
        _, report = self._front(case_id, off, p, out)
        step = self.ck._record(agent_id, agent_version, case_id, TOOL, p,
                               {"failed_checks": fails, "report": report, "stale_dropped": dropped}, phase)
        if not fails:
            return {"step_id": step["step_id"], "returned": False, "report": report, "step": step}
        attempt = 1 + sum(1 for e in self._events(case_id)
                          if e["type"] == "DossierReturned" and e["payload"]["return_kind"] == "dossier")
        ret = {"case_id": case_id, "return_kind": "dossier", "phase": phase, "attempt": attempt, "failed_checks": fails}
        self._append(case_id, Submission("DossierReturned", ret, fmt_time(self.led.clock.now_us()), "observed"),
                     VALIDATOR)
        return {"step_id": step["step_id"], "returned": True, "failed_checks": fails, "report": report, "step": step}

    def _events(self, case_id: str) -> list[dict]:
        return [e for e in self.led.case_events(case_id) if e.get("payload") is not None]

    def _append(self, case_id: str, sub: Submission, who: Identity) -> None:
        try:
            self.led.append([sub], who, {case_id: self.ck._last(case_id)})
        except WriteRejected as e:
            raise ToolError("infra", e.code) from e

    def _free_returns(self, case_id: str) -> int:
        """Returns of the case where every failure was stale data (6.4: at most `stale_returns` are free)."""
        return sum(1 for e in self._events(case_id) if e["type"] == "DossierReturned"
                   and e["payload"]["return_kind"] == "dossier"
                   and all(f["check"] == "stale_data" for f in e["payload"]["failed_checks"]))

    def _claims(self, case_id: str, offset: int) -> tuple[list[dict], list[str]]:
        """3.V1, V2, V4, V5 on every claim of the case: what failed, and the claims that only went stale."""
        self.ck.policy = replace(self.ck.policy, values=case_policy(self.tb, case_id, offset))
        kinds = {e["payload"]["hypothesis_id"]: e["payload"]["hypothesis_kind"]
                 for e in self._events(case_id) if e["type"] == "HypothesisProposed"}
        fails, stale = [], []
        for e in self._events(case_id):
            if e["type"] != "EvidenceAttached":
                continue
            ev = e["payload"]
            claim = ev["claim"]
            clearing = kinds.get(ev["hypothesis_id"]) in LEGIT_KINDS or claim.get("stance") == "contradicts"
            ctx = Context(clearing=clearing, positive=clearing and claim.get("stance") == "supports")
            v = self.ck.at_dossier(case_id, claim, offset, ctx)
            if v.system_fault:
                raise ToolError("infra", "replay_mismatch")             # 3.Q7: the system's fault, not the agent's
            codes = sorted({_check_code(x) for x in v.errors})
            if not codes and v.state == TRUE and v.tainted and clearing:
                codes = ["tainted"]
            if not codes and v.state != TRUE:
                codes = ["v4"]
            fails += [{"check": c, "at": ev["claim_id"]} for c in codes]
            if codes == ["stale_data"]:
                stale.append(ev["claim_id"])
        return fails, stale

    # ---------- overrides, step 2 (3 section 6.3) ----------

    def draft_action(self, **kw) -> dict:
        """A draft kept as the agent's step (agent_drafts.DraftDesk); it becomes an action with the dossier."""
        return self.drafts.draft_action(**kw)

    def actions(self, payload: dict) -> list[dict]:
        """The ActionRequested payloads to write in the same batch as this DossierSubmitted (9.A1)."""
        return self._requests.pop((payload["case_id"], payload["version"]), [])

    def propose_override(self, **kw) -> dict:
        """Step 1 (override.OverrideDesk). Without a reference set nothing can be measured, so nothing is taken."""
        if self.desk is None:
            raise ToolError("semantic", "not_allowed")
        return self.desk.propose_override(**kw)

    def _overrides(self, case_id: str, ids: list[str]) -> tuple[list[dict], list[dict]]:
        """The step-1 records of the dossier's `override_ids`, each named by the override id or by the step that
        proposed it; and what fails: v11 for an id that did not pass step 1, mixed_hypotheses when the down flips
        come from two legitimate hypotheses (5.2.1)."""
        passed = self.desk.passed(case_id) if self.desk is not None else {}
        by_step = {r["proposal"]: r for r in passed.values()}
        recs, fails = [], []
        for i in ids:
            r = passed.get(i) or by_step.get(i)
            if r is None:
                fails.append({"check": "v11", "at": i})
            elif r not in recs:
                recs.append(r)
        if mixed_hypotheses(self._as_override(r) for r in recs):
            fails.append({"check": "mixed_hypotheses", "at": "override_ids"})
        return recs, fails

    @staticmethod
    def _as_override(r: dict) -> Override:
        o = r["override"]
        return Override(r["override_id"], o["target_kind"], o["target_id"], o["direction"], frozenset(r["explains"]),
                        r.get("hypothesis_id"), frozenset(r.get("measured") or ()))

    def _statuses(self, case_id: str) -> dict[str, str]:
        out: dict[str, str] = {}
        for e in self._events(case_id):
            if e["type"] == "HypothesisChallenged":
                out |= {v["override_id"]: v["status"] for v in e["payload"]["override_verdicts"]}
        return out

    def _effective(self, case_id: str, offset: int, ids: list[str]) -> list[Override]:
        """Step 2: each override computed again at the dossier offset with the challenger's status on its id. One
        whose claims no longer hold, or that does not take effect (7.4), leaves its cells deterministic; the dossier
        is not returned for it."""
        recs, _ = self._overrides(case_id, ids)
        status = self._statuses(case_id)
        out = []
        for r in recs:
            o = self._as_override(r)
            if not takes_effect(o.direction, status.get(o.id, NOT_RUN)):
                continue
            ctx = Context(clearing=o.direction == DOWN)
            if all(self.ck.at_dossier(case_id, c, offset, ctx).state == TRUE for c in r["override"]["claims"]):
                out.append(o)
        return out

    # ---------- what is recomputed (3.V12, 3.V13) ----------

    def _is_top(self, case_id: str, hid: str, top: dict) -> bool:
        kind = "unclassified" if top["hypothesis_kind"] == "no_match" else top["hypothesis_kind"]
        for e in self._events(case_id):
            p = e["payload"]
            if e["type"] == "HypothesisProposed" and p["hypothesis_id"] == hid:
                if p["hypothesis_kind"] != kind:
                    return False
                field = {"typology": "typology_id", "look_alike": "look_alike_id"}.get(kind)
                return (field is None or p.get(field) == top["id"]) and (kind != "novel_legit" or hid == top["id"])
        return False

    def _front(self, case_id: str, offset: int, p: dict, out: dict) -> tuple[dict, list[dict]]:
        """The top hypothesis and the decisive refs, and what the agent said that the checker did not keep."""
        top = out["agent_verdict"]["top"]
        report = []
        hyp = p["top_hypothesis"]
        if not self._is_top(case_id, hyp, top):
            hyp = self.fb._matching(case_id, top) or hyp
            report.append({"field": "top_hypothesis", "said": p["top_hypothesis"], "set": hyp})
        sit = situation(self.tb, case_id, offset, self.fb.g)
        board = {f"{r['typology_id']}:{r['indicator_id']}": r["state"] for r in out["indicator_table"]}
        refs, against = self.fb._decisive(top, board, sit)
        picks = p["decisive_refs"]
        if picks:
            ok = (top["hypothesis_kind"] == "typology" and len(picks) <= DECISIVE_MAX
                  and all(x.split(":", 1)[0] == top["id"] and board.get(x) == MET for x in picks))
            if ok:                                           # 9 section 1.3: the agent picks among the met ones
                refs = [{"ref": x.split(":", 1)[1], "kind": "indicator", "stance": "supports", "state": MET}
                        for x in picks] + [r for r in refs if r["stance"] == "contradicts"]
            else:
                report.append({"field": "decisive_refs", "said": picks,
                               "set": [r["ref"] for r in refs if r["stance"] == "supports"]})
        conf = out.get("confidence")
        if p["confidence"] is not None and (conf is None or Fraction(str(conf)) != Fraction(p["confidence"])):
            report.append({"field": "confidence", "said": p["confidence"], "set": conf})
        known, unknown = self.drafts.known(case_id, p["draft_action_ids"])
        if unknown:                                          # 3.V13: dropped and shown, never returned
            report.append({"field": "draft_action_ids", "said": p["draft_action_ids"], "set": known})
        return {"top_hypothesis": hyp, "decisive_refs": refs, "top_contradictions": against}, report

    # ---------- the dossier ----------

    def accepted(self, case_id: str) -> dict | None:
        """The investigator's last submit that was not returned."""
        cur = None
        for e in self._events(case_id):
            p = e["payload"]
            if e["type"] == "AgentStepRecorded" and p["tool"] == TOOL and p["status"] == "ok":
                cur = p | {"_id": e["id"]}
            elif e["type"] == "DossierReturned" and p["return_kind"] == "dossier":
                cur = None
        return cur

    def build(self, life: CaseLife, kind: str) -> dict:
        """The DossierSubmitted payload of the agent's accepted submit, computed now (9 section 1)."""
        case_id = life.case_id
        step = self.accepted(case_id)
        if step is None:
            raise RuntimeError("the investigator has no accepted dossier")
        p = shape(self.tb.decode(step["input"]))
        self.fb.prepare(life)
        off = self._head()
        _, stale = self._claims(case_id, off)
        opened = self._events(case_id)[0]["payload"]
        filed = any(e["type"] == "ReportFiled" for e in self._events(case_id))
        base = {"dossier_id": f"dos:{case_id}", "case_id": case_id, "version": self.fb._next_version(case_id),
                "dossier_offset": off, "overrides": [], "cluster_ref": opened["subject_cluster_ref"],
                "reference_set_version": "refset:none",
                "policy_version": policy_in_force(self.led, off, self.led.clock.now_us())[0] or opened["policy_version"],
                "draft_action_ids": [], "produced_by": "agent",
                "challenge_status": "not_run" if kind == "not_run" else "run", "validator_report": step["step_id"],
                "flags": (["stale_claims_dropped"] if stale else []) + (["report_followup"] if filed else []),
                "suspicious_transfer_refs": [], "indicator_table": self.fb._rows(case_id, off)}
        recs, _ = self._overrides(case_id, p["override_ids"])
        base["overrides"] = [{"id": r["override_id"], **r["override"]} for r in recs]
        if self.desk is not None:
            base["reference_set_version"] = self.desk.refset.version()
        out, _ = verdicts(self.tb, case_id, off, base, self._effective(case_id, off, p["override_ids"]), self.fb.g,
                          self.fb.policy)
        front, report = self._front(case_id, off, p, out)
        out |= front
        out["amount_at_risk"], out["inflow_7d"] = self.fb._amounts(case_id, out["agent_verdict"]["top"], off)
        reqs, left = self.drafts.requests(life, out, p["draft_action_ids"], stale, self.led.clock.now_us())
        out["draft_action_ids"] = [r["action_id"] for r in reqs]
        self._requests[(case_id, out["version"])] = reqs
        self.left[(case_id, out["version"])] = left
        self.reports[(case_id, out["version"])] = {"filled_in": report, "left_drafts": left}
        return out

    def file_report(self, payload: dict) -> None:
        """3.V12, 3.V13, 9.A5: what the checker filled in over what the agent said, and the drafts it left out with
        why, written as the validator's own step just before the dossier, which names it in `validator_report`. Only
        for a dossier built here from the agent's submit; the system's own dossier keeps the C1+ step."""
        got = self.reports.pop((payload["case_id"], payload["version"]), None)
        if got is None:
            return
        status = self.led.life(payload["case_id"]).status
        step = self.ck._record("validator", "core", payload["case_id"], REPORT,
                               {"dossier_id": payload["dossier_id"], "version": payload["version"], **got}, {},
                               status if status in STEP_PHASES else "investigating")
        payload["validator_report"] = step["step_id"]

    def hand_in(self, life: CaseLife, agent_id: str, contradictions: list[str] | None = None) -> dict | None:
        """The accepted dossier goes in: after the challenge (C1, C3, C4), or at once on a case already challenged on
        the same overrides (I2). A claim that fails now for a reason other than stale data sends it back (C6, C7)."""
        case_id = life.case_id
        step = self.accepted(case_id)
        fails, _ = self._claims(case_id, self._head())
        fails = [f for f in fails if f["check"] != "stale_data"]
        if fails:
            attempt = 1 + sum(1 for e in self._events(case_id)
                              if e["type"] == "DossierReturned" and e["payload"]["return_kind"] == "dossier")
            ret = {"case_id": case_id, "return_kind": "dossier", "phase": life.status, "attempt": attempt,
                   "failed_checks": fails}
            self._append(case_id, Submission("DossierReturned", ret, fmt_time(self.led.clock.now_us()), "observed"),
                         VALIDATOR)
            return None
        payload = self.build(life, "run")
        if contradictions is not None:
            payload["top_contradictions"] = contradictions
        self.file_report(payload)
        now = fmt_time(self.led.clock.now_us())
        batch = [Submission("DossierSubmitted", payload, now, "inferred", derived_from=[step["_id"]])]
        batch += [Submission("ActionRequested", a, now, "observed") for a in self.actions(payload)]
        try:
            self.led.append(batch, self.ck._who(agent_id), {case_id: self.ck._last(case_id)})
        except WriteRejected as e:
            raise ToolError("infra", e.code) from e
        return payload

    # ---------- the challenge (part 5 section 7) ----------

    def challenge(self, *, agent_id: str, agent_version: str, case_id: str, params: dict,
                  phase: str = "challenging") -> dict:
        p = challenge_shape(params)
        life = self.led.life(case_id)
        sub = self.accepted(case_id)
        if life.status != "challenging" or sub is None:
            raise ToolError("semantic", "nothing_to_challenge")
        off = self._head()
        sp = shape(self.tb.decode(sub["input"]))
        out, _ = verdicts(self.tb, case_id, off, {}, self._effective(case_id, off, sp["override_ids"]), self.fb.g,
                          self.fb.policy)
        front, _ = self._front(case_id, off, sp, out)
        board = {f"{r['typology_id']}:{r['indicator_id']}": r["state"] for r in out["indicator_table"]}
        against = {e["payload"]["claim_id"] for e in self._events(case_id)
                   if e["type"] == "EvidenceAttached" and e["payload"]["stance"] == "contradicts"}
        report = []
        picks = p["top_contradictions"]
        top = picks if picks and len(picks) <= 3 and all(board.get(x) in (FAILED, EXPLAINED) or x in against
                                                        for x in picks) else front["top_contradictions"]
        if top != picks:
            report.append({"field": "top_contradictions", "said": picks, "set": top})
        missing = [x for x in p["missing_evidence"] if board.get(x) == NE]
        if missing != p["missing_evidence"]:
            report.append({"field": "missing_evidence", "said": p["missing_evidence"], "set": missing})
        recs, _ = self._overrides(case_id, sp["override_ids"])
        objections, against = self._objections(case_id, off, recs, p["objections"])
        tests = [self._mandatory(case_id, off, r, phase, against.get(r["override_id"], [])) for r in recs]
        verdict = challenge_verdict((d, st) for d, st, _ in tests)
        step = self.ck._record(agent_id, agent_version, case_id, CHALLENGE, p,
                               {"verdict": verdict, "report": report}, phase)
        ev = next(e for e in reversed(self._events(case_id)) if e["type"] == "AgentStepRecorded"
                  and e["payload"]["step_id"] == step["step_id"])
        hc = {"hypothesis_id": front["top_hypothesis"], "case_id": case_id, "visit": life.visit, "round": life.counters["round"],
              "verdict": verdict, "objections": objections, "tests_run": [ref for _, _, ref in tests],
              "override_verdicts": [{"override_id": r["override_id"], "status": st, "mandatory_test_ref": ref,
                                     "objection_refs": [x["id"] for x in against.get(r["override_id"], [])
                                                        if x["valid"]]}
                                    for r, (_, st, ref) in zip(recs, tests, strict=True)],
              "top_contradictions": top, "missing_evidence": missing, "challenger_model": agent_version}
        self._append(case_id, Submission("HypothesisChallenged", hc, fmt_time(self.led.clock.now_us()), "inferred",
                                         derived_from=[ev["id"]]), self.ck._who(agent_id))
        handed = None
        if verdict != "fail" or life.counters["revised"]:     # a first fail in the round goes to revising (C2)
            handed = self.hand_in(self.led.life(case_id), agent_id, top)
        return {"step_id": step["step_id"], "verdict": verdict, "report": report, "handed_in": handed is not None}

    def _objections(self, case_id: str, offset: int, recs: list[dict], objs: list[dict]
                    ) -> tuple[list[dict], dict[str, list[dict]]]:
        """7.2, before anything is written: each objection names a down flip of the dossier and its claim, or its test
        request read as "indicator j is met with these params", holds at the dossier offset, or the challenge is
        refused (a semantic error of the challenger, 5.T21). Then whether it
        discriminates the other way (6.3); one that does not has no effect (5.T22). An objection defends the
        suspicious side, so a tainted claim may stand. The objections as written, and per override what was
        measured."""
        by = {r["override_id"]: r for r in recs} | {r["proposal"]: r for r in recs}
        written: list[dict] = []
        against: dict[str, list[dict]] = {}
        for x in objs:
            r = by.get(x["override"])
            if r is None or r["override"]["direction"] != DOWN:
                raise ToolError("semantic", "objection_target")
            if "test_request" in x:
                tr = x["test_request"]
                oid = content_hash({"test_request": tr})
                valid, measured = self.desk.test_request(case_id, offset, tr, list(r["explains"]))
                mine = against.setdefault(r["override_id"], [])
                if all(y["id"] != oid for y in mine):
                    mine.append({"id": oid, "valid": valid, "tainted": False} | measured)
                if all(y["id"] != oid for y in written):
                    written.append({"id": oid, "kind": "test_request", "test_request": tr})
                continue
            v = self.ck.at_dossier(case_id, x["claim"], offset, Context())
            if v.state is None:
                raise ToolError("semantic", "objection_schema")
            if v.state != TRUE or v.errors:
                raise ToolError("semantic", "objection_false")
            mine = against.setdefault(r["override_id"], [])
            if any(y["id"] == v.claim_id for y in mine):
                continue
            valid, measured = self.desk.refutes(case_id, x["claim"], list(r["explains"]))
            mine.append({"id": v.claim_id, "valid": valid, "tainted": v.tainted} | measured)
            if all(y["id"] != v.claim_id for y in written):
                written.append({"id": v.claim_id, "kind": "claim", "claim": x["claim"]})
        return written, against

    def _mandatory(self, case_id: str, offset: int, r: dict, phase: str, objections: list[dict] | None = None
                   ) -> tuple[str, str, str]:
        """7.1, run by the core for one override of the dossier: (direction, status, the validator's step).

        Down: (a) every claim under the worst staging, at the standard params and the window moved one period each
        way; (b) the indicators of m, the suspicious typology with the highest g on the deterministic board, outside
        the cells the override passed 5.2.4 on. Up: the look-alikes whose explains hold the raised cell, shown and
        never blocking. A claim the checker could not replay leaves the test not run."""
        o = self._as_override(r)
        claims = r["override"]["claims"]
        sit = situation(self.tb, case_id, offset, self.fb.g)
        board = decide(sit, (), self.fb.policy).c1.board
        rec: dict = {"override_id": o.id, "direction": o.direction}
        result = None
        ran = True
        if o.direction == DOWN:
            std = self.desk._standard(case_id, claims)
            got = [self.ck.worst_staging(case_id, c, Context(clearing=True), std, self.desk.refset.period_days)
                   for c in claims]
            ran = all(v.state is not None for v in got)
            m = suspect(sit, self.fb.policy)
            remaining = {} if m is None else {
                cell(m.typology_id, i): (board[cell(m.typology_id, i)], i in m.core)
                for i in m.weights if cell(m.typology_id, i) not in o.measured}
            rec |= {"v0": [v.state for v in got], "shifted": [v.shifted for v in got],
                    "remaining": {c: list(x) for c, x in sorted(remaining.items())}}
            if ran:
                result = mandatory([v.state for v in got], [v.shifted for v in got], remaining)
        else:
            raised = {o.target_id} if o.target_kind == INDICATOR else set()
            rec["look_alikes"] = {la.id: la.id in sit.standing for la in sorted(sit.look_alikes.values(),
                                                                                key=lambda x: x.id)
                                  if la.explains & raised}
        objections = objections or []
        st = status(o.direction, ran, result, any(x["valid"] for x in objections))
        step = self.ck._record("validator", "core", case_id, MANDATORY,
                               rec | {"result": result, "status": st, "objections": objections}, {}, phase)
        return o.direction, st, step["step_id"]


__all__ = ["Submitter", "challenge_shape", "registry_of", "shape"]
