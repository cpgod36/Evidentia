"""A case and the people around it, for the lifecycle tests (part 4): the agent, the challenger, the validator,
reviewers and the coordinator, each writing what the catalogue lets it write."""

from __future__ import annotations

import json

from evidentia.canon import fmt_time
from evidentia.coordinator import COORD, Coordinator, LifePolicy
from evidentia.ledger import Identity, Submission

from .bank import CAT, SYS, Bank
from .casekit import record_cluster
from .support import minimal_payload

AGENT = Identity("agent", "agent:inv", "agent-runtime")
CHALLENGER = Identity("agent", "agent:ch", "agent-runtime")
VALIDATOR = Identity("system", "validator", "core")
DAY_US = 86_400_000_000


def human(u: str) -> Identity:
    return Identity("human", u, "ui")


class Life:
    def __init__(self, pool=("u:1", "u:2", "u:3", "u:4"), read_mode="open", trigger="alert", cluster="ent:S",
                 case_id="case:1", priority="1", policy=None, bank=None, scope=("acc:boss",)):
        self.b = bank or Bank()
        self.b.led.registry["action_kind"] = {"suspicious_activity_report", "account_restriction", "user_warning",
                                              "contact_customer", "reverification", "trace_request"}
        if bank is None:
            self.b.people("boss")
            record_cluster(self.b, ["boss"], cid=cluster)
        self.case = case_id
        self.n = 0
        self.co = Coordinator(self.b.led, pool=list(pool), policy=policy or LifePolicy(), dossier_maker=self.maker)
        self.root = self.b.led.scan(1, 1)[0]["id"]
        self.made: list[str] = []
        self.verdicts: tuple[str, str] | None = None
        self.open(case_id, read_mode, trigger, cluster, priority, scope=scope)

    # ---------- writing ----------

    def now(self, days: float = 0) -> str:
        return fmt_time(self.b.clock.now_us() + int(days * DAY_US))

    def put(self, name, over, who, assertion=None, case=None):
        spec = CAT.events[name]
        p = {k: v for k, v in (minimal_payload(spec) | over).items() if v is not None}
        a = assertion or ("attested" if who.kind == "human" and "attested" in spec.assertions else spec.assertions[0])
        der = [self.root] if a == "inferred" else []
        conf = "0.9" if a == "inferred" and spec.conf in ("resolver", "matcher") else None
        c = case or self.case
        r = self.b.led.append([Submission(name, p, self.now(), a, derived_from=der, confidence=conf)], who,
                              {c: self.b.led.case_head(c)})
        return r[0]["id"]

    def open(self, case_id, read_mode="open", trigger="alert", cluster="ent:S", priority="1", who=AGENT,
             scope=("acc:boss",)):
        alert = self.put("AlertRaised", {"alert_id": f"alert:{case_id}", "key_ref": f"key:alert:{case_id}",
                                         "subject_refs": ["acc:boss"], "typology_id": "typ:x",
                                         "retention_until": self.now(400)}, SYS, case=case_id)
        p = {"case_id": case_id, "trigger_kind": trigger, "trigger_ref": alert, "subject_cluster_ref": f"{cluster}@1",
             "scope": {"accounts": list(scope), "institutions": ["inst:a"], "window": {"from": self.now(-90), "to": self.now()}},
             "budget": self.co.budget_for(trigger, "normal", self.b.clock.now_us()), "priority": priority,
             "read_mode": read_mode, "policy_version": "policy:1", "key_ref": f"key:{case_id}"}
        writer = who if trigger == "alert" else COORD
        self.b.led.append([Submission("CaseOpened", p, self.now(), "observed")], writer, {case_id: 0})
        self.co.tick(case_id)

    def step(self, tool="flow", status="ok", error_class=None, phase=None, version="v1", who=AGENT, tokens=None, **inp):
        self.n += 1
        phase = phase or {"challenging": "challenging", "revising": "revising",
                          "sealed_scoring": "sealed_scoring"}.get(self.status, "investigating")
        p = {"step_id": f"step:{self.case}:{self.n}", "case_id": self.case, "phase": phase, "agent_id": who.id,
             "agent_version": version, "tool": tool, "input": {k: str(v) for k, v in inp.items()}, "status": status,
             "error_class": error_class}
        if tool == "model_call":
            p |= {"tokens_in": tokens or 0, "tokens_out": 0, "prompt_hmac": "0" * 64}
        self.put("AgentStepRecorded", p, who)
        return p["step_id"]

    def errors(self, n, phase=None, who=AGENT):
        for _ in range(n):
            self.step(status="error", error_class="semantic", phase=phase, who=who)

    def hyps(self):
        return [e["payload"]["hypothesis_id"] for e in self.b.led.case_events(self.case) if e["type"] == "HypothesisProposed"]

    def hypothesis(self, new=False):
        """The latest hypothesis, or a new one. Each round of investigation challenges a fresh one, because the key of
        HypothesisChallenged (case, hypothesis, round) would repeat across rounds."""
        hs = self.hyps()
        if hs and not new:
            return hs[-1]
        hid = f"hyp:{self.case}:{len(hs)}"
        self.put("HypothesisProposed", {"hypothesis_id": hid, "case_id": self.case}, AGENT)
        return hid

    def submit(self, overrides=()):
        self.hypothesis()
        return self.step(tool="submit_dossier", override_ids=json.dumps(sorted(overrides)))

    def dossier_payload(self, version, challenge_status="run", produced_by="agent", fallback_reason=None, drafts=()):
        p = {"dossier_id": f"dos:{self.case}", "case_id": self.case, "version": version, "top_hypothesis": self.hyps()[-1],
             "validator_report": self.last_step(), "draft_action_ids": list(drafts), "challenge_status": challenge_status,
             "produced_by": produced_by, "fallback_reason": fallback_reason,
             "flags": []}                                  # a plain dossier; the catalogue's first flag drops claims
        if self.verdicts:                                   # (c1, agent) kinds of the top hypothesis
            for name, kind in zip(("c1_verdict", "agent_verdict"), self.verdicts, strict=True):
                p[name] = {"top": {"hypothesis_kind": kind, "id": f"h:{kind}"}, "ranking": [f"h:{kind}"]}
        return p

    def last_step(self):
        steps = [e for e in self.b.led.case_events(self.case) if e["type"] == "AgentStepRecorded"]
        return steps[-1]["payload"]["step_id"] if steps else self.step()

    def dossier(self, version=None, challenge_status="run"):
        v = version if version is not None else self.dossier_version() + 1
        self.put("DossierSubmitted", self.dossier_payload(v, challenge_status), AGENT)
        return v

    def dossier_version(self):
        life = self.life
        return life.dossier[1] if life.dossier else 0

    def maker(self, life, kind):
        self.made.append(kind)
        if not any(e["type"] == "HypothesisProposed" for e in self.b.led.case_events(life.case_id)):
            raise AssertionError("tests always propose a hypothesis first")
        v = (life.dossier[1] if life.dossier else 0) + 1
        if kind == "not_run":
            p = self.dossier_payload(v, "not_run")
        else:
            p = self.dossier_payload(v, "not_run" if kind == "rule_fallback" else "run", produced_by="rule_fallback",
                                     fallback_reason=kind)
        return {k: v for k, v in (minimal_payload(CAT.events["DossierSubmitted"]) | p).items() if v is not None}

    def challenge(self, verdict, rnd=None):
        hid = self.hypothesis()
        self.put("HypothesisChallenged", {"hypothesis_id": hid, "case_id": self.case, "round": rnd or self.life.counters["round"],
                                          "verdict": verdict, "override_verdicts": [], "tests_run": [self.last_step()]},
                 CHALLENGER)

    def returned(self, *checks):
        phase = self.status if self.status in ("investigating", "challenging", "revising", "sealed_scoring") else "investigating"
        self.put("DossierReturned", {"case_id": self.case, "return_kind": "dossier", "phase": phase,
                                     "failed_checks": [{"check": c, "at": "x"} for c in checks]}, VALIDATOR)

    def dossier_event(self, version=None):
        d, v = self.life.dossier
        v = v if version is None else version
        return next(e["id"] for e in reversed(self.b.led.case_events(self.case)) if e["type"] == "DossierSubmitted"
                    and e["payload"]["dossier_id"] == d and e["payload"]["version"] == v)

    def access(self, u, purpose="review", version=None):
        """What the ledger writes when a person opens the dossier (9.H6)."""
        self.put("RecordAccessed", {"case_id": self.case, "reader": u, "refs": [self.dossier_event(version)],
                                    "purpose": purpose, "queue_ref": None}, SYS)

    def review(self, u, outcome="approved", reasons=("r:read",), access=True):
        d, v = self.life.dossier
        if access:
            self.access(u)
        self.put("DossierReviewed", {"dossier_id": d, "version": v, "outcome": outcome, "reason_codes": list(reasons)},
                 human(u))

    def request(self, action_id, kind, need=None, who=None, target="acc:boss", produced_by=None):
        """An action on the latest dossier, by an assigned person unless `who` says otherwise."""
        d, _v = self.life.dossier
        need = need or ("2" if kind in ("user_warning", "account_restriction") else "1")
        who = who or max(self.life.assignees)
        self.put("ActionRequested", {"action_id": action_id, "case_id": self.case, "dossier_id": d, "action_kind": kind,
                                     "target_ref": target, "justification": [], "approvals_required": need,
                                     "produced_by": produced_by or ("human" if who.startswith("u:") else "rule_fallback")},
                 human(who) if who.startswith("u:") else SYS)

    def sign(self, u, action_id, yes=True, access=True, **extra):
        if access:
            version = self.life.actions[action_id].dossier[1]
            self.access(u, "approve_action", version)
        if yes:
            self.put("ActionApproved", {"action_id": action_id, "approved_by": u, **extra}, human(u))
        else:
            self.put("ActionRejected", {"action_id": action_id, "rejected_by": u, "reason": "no", **extra}, human(u))

    def execute(self, action_id, result="done", days=None):
        kind = self.life.actions[action_id].kind
        days = days if days is not None else {"user_warning": 30, "account_restriction": 7}.get(kind)
        self.put("ActionExecuted", {"action_id": action_id, "executed_at": self.now(), "result": result,
                                    "release_ref": f"rel:{action_id}",
                                    "expires_at": self.now(days) if days and result == "done" else None}, SYS)

    def revoke(self, u, action_id):
        self.put("ActionRevoked", {"action_id": action_id, "revoked_by": u, "reason_code": "cleared"}, human(u))

    def file(self, u, action_id, report_id="rep:1"):
        self.put("ReportFiled", {"report_id": report_id, "case_id": self.case, "action_id": action_id,
                                 "report_type": "str", "reference_no": "n1"}, human(u))

    def add_people(self, *people):
        """Put more people on the case, as a draw would."""
        self.co.move(self.life, "U6", assignees=sorted(self.life.assignees | set(people)),
                     draw_proof={"pool_hash": "0" * 64, "seed_commitment": "0" * 64, "index": 0, "excluded": []})

    def decide(self, u, outcome, need="1", until_days=None, review=True):
        if review:
            self.review(u)
        self.n += 1
        until = self.now(until_days) if until_days is not None else None
        self.put("DispositionRecorded", {"disposition_id": f"disp:{self.n}", "case_id": self.case, "outcome": outcome,
                                         "decided_by": u, "approvals_required": need, "monitor_until": until}, human(u))

    def revalidated(self, changed=True):
        self.n += 1
        self.put("EvidenceRevalidated", {"ref": f"claim:{self.n}", "case_id": self.case, "cause_ref": self.root,
                                         "result": "flips" if changed else "holds", "changed": changed}, SYS)

    # ---------- driving ----------

    def tick(self):
        return self.co.tick(self.case)

    @property
    def life(self):
        return self.b.led.life(self.case)

    @property
    def status(self):
        return self.life.status

    def to_review(self):
        """From investigating: submit, pass the challenge, hand in, and get drawn people."""
        assert self.status == "investigating", self.status
        self.hypothesis(new=True)
        self.submit()
        self.tick()
        self.challenge("pass")
        self.dossier()
        self.tick()
        assert self.status == "under_review", self.status

    def history(self):
        return [h["step"] for h in self.life.history]
