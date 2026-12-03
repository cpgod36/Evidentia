"""The coordinator (part 4): a deterministic program with no model in it, and the only writer of CaseStatusChanged
and CaseClosed.

Every decision is a function of the ledger. `tick` reads a case, decides the next step of the table and writes it;
run it again after a crash and it decides the same thing, because what it already wrote is in the ledger.
Budgets, K and the safe run are counted from AgentStepRecorded (4.Q1); nothing is kept between calls except the
session leases (section 6) and the alarms raised for operators.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from fractions import Fraction

from . import actions as act
from . import approvals
from .canon import fmt_time, parse_time
from .ledger import Identity, Ledger, Submission
from .lifecycle import DAY_US, MACHINE, CaseLife, business_days_after
from .people import CLEAR, DrawPolicy, Staff, conflict, left_out, order, pick, pool_of
from .sealed import handed_in, score_of

COORD = Identity("coordinator", "coordinator", "core")
SYSTEM = Identity("system", "core", "core")
HOUR_US = 3_600_000_000
MINUTE_US = 60_000_000
SYSTEM_AGENTS = ("core", "validator")
RESERVE_TOOLS = ("propose_hypothesis", "submit_dossier", "draft_action")   # what the reserve still allows
FALLBACK_STATES = ("insufficient", "fallback_delivered")                   # where the system hands in by itself
HARMLESS = ("get_case", "get_entity")                                        # 4.Q7: they do not cut a run of errors
ROLE_STATES = {"investigator": ("investigating", "revising"), "challenger": ("challenging",), "sealed": ("sealed_scoring",),
               "qa": ("under_review",)}
PHASE_ROLE = {"investigating": "investigator", "revising": "investigator", "challenging": "challenger",
              "sealed_scoring": "sealed", "under_review": "qa"}


@dataclass(frozen=True)
class LifePolicy:
    """Section 9. Moves into the policy set of part 5."""
    tool_calls: int = 60
    tokens: int = 400_000
    hours: int = 24
    sealed_tool_calls: int = 40
    sealed_tokens: int = 250_000
    sealed_hours: int = 24
    challenger_share: Fraction = Fraction(3, 10)
    reserve_share: Fraction = Fraction(15, 100)
    reserve_calls: int = 3
    revisit_share: Fraction = Fraction(3, 10)
    qa_share: Fraction = Fraction(1, 10)
    revisit_gap_hours: int = 24
    review_sla_days: int = 5
    reveal_per_case: int = 20                      # policy.reveal_per_case (part 7 section 4.2)
    revoke_sla_hours: int = 24                     # policy.revoke_sla (part 9 section 2.5)
    decision_ttl_days: int = 7
    lease_minutes: int = 10
    harm_high: int = 1_000_000_000
    retention_case_days: int = 5 * 365
    retention_sealed_case_days: int = 365
    multiplier: dict = field(default_factory=lambda: {"high": Fraction(2), "normal": Fraction(1), "low": Fraction(1, 2)})


@dataclass
class Use:
    tool_calls: int = 0
    tokens: int = 0
    time_us: int = 0


@dataclass
class KState:
    consec: int
    total: int
    safe_used: bool
    last_error: dict | None

    def hit(self, k: dict) -> bool:
        return self.consec >= k["K_consec"] or self.total >= k["K_total"]


def counting_return(p: dict) -> bool:
    """A DossierReturned that counts towards K: a dossier return with a failure other than stale data (5.1)."""
    return p["return_kind"] == "dossier" and any(f["check"] != "stale_data" for f in p["failed_checks"])


class Coordinator:
    def __init__(self, ledger: Ledger, *, pool: list[str] = (), policy: LifePolicy = LifePolicy(), seed_key: bytes = b"draw",
                 dossier_maker: Callable[[CaseLife, str], dict] | None = None, staff: list[Staff] | None = None,
                 draws: DrawPolicy | None = None, shared_id_max: int = 5,
                 drafter: Callable[[CaseLife, int], list[Submission]] | None = None):
        """`seed_key` is the period's seed, held by the audit role (5.1). `staff` are the people who may be drawn;
        a plain `pool` of ids is people who declared no account here. `drafter` gives the core's own drafts for the
        latest dossier once the case is under review (9.A2, 9.A3)."""
        self.led, self.policy, self.seed_key = ledger, policy, seed_key
        self.staff = list(staff) if staff is not None else [Staff(u) for u in pool]
        self.pool = sorted(s.id for s in self.staff)
        self.draws, self.shared_id_max = draws or DrawPolicy(), shared_id_max
        self.dossier_maker = dossier_maker
        self.drafter = drafter
        self._drafted: set[tuple[str, tuple]] = set()
        self.alarms: list[dict] = []
        self.leases: dict[tuple[str, str], tuple[str, int]] = {}
        self.k = MACHINE.params

    # ---------- reading the ledger ----------

    def now(self) -> int:
        return self.led.clock.now_us()

    def life(self, case_id: str) -> CaseLife:
        life = self.led.life(case_id)
        if life is None:
            raise KeyError(case_id)
        return life

    def review_due(self, life: CaseLife) -> int | None:
        """When review_sla runs out (part 4): `review_sla_days` working days after the case came under review or
        got its last people; None when the case is not waiting for a review."""
        last = life.history[-1] if life.history else None
        if last is None or last["step"] not in ("S1", "S2", "S3", "U6"):
            return None
        return business_days_after(last["at"], self.policy.review_sla_days)

    def last_move(self, life: CaseLife) -> int:
        return life.history[-1]["offset"] if life.history else life.opened_offset

    def since(self, life: CaseLife) -> list[dict]:
        """Events after the last move. I7 only clears `challenged`; what led to it still calls for I1."""
        h = life.history
        start = h[-2]["offset"] if len(h) >= 2 and h[-1]["step"] == "I7" else self.last_move(life)
        return self.led.case_events(life.case_id, start + 1)

    def steps(self, life: CaseLife) -> list[dict]:
        """The case's AgentStepRecorded payloads with their offset and role. A step taken while people hold the case
        is an answer to a question (qa): its phase says `under_review` (qa.py); a step in another phase taken while
        people hold the case is told by the state."""
        out = []
        for e in self.led.case_events(life.case_id):
            if e["type"] != "AgentStepRecorded":
                continue
            p = e["payload"]
            role = PHASE_ROLE[p["phase"]]
            if role == "investigator" and self._status_at(life, e["ledger_offset"]) == "under_review":
                role = "qa"
            out.append({**p, "_offset": e["ledger_offset"], "_role": role})
        return out

    @staticmethod
    def _status_at(life: CaseLife, offset: int) -> str:
        status = "opened"
        for h in life.history:
            if h["offset"] >= offset:
                break
            status = h["to"]
        return status

    def visit_start(self, life: CaseLife, role: str) -> int:
        """Offset where the current stay in the role's state began (K and the safe run count per stay)."""
        states = ROLE_STATES[role]
        for h in reversed(life.history):
            if h["to"] in states and h["from"] not in states:
                return h["offset"]
        return life.opened_offset

    # ---------- budget (section 4) ----------

    def budget_for(self, trigger_kind: str, tier: str, at_us: int) -> dict:
        """The investigation budget written in CaseOpened. A sealed run spends policy.sealed_budget instead, so a
        case released by Z2 still has all of it (section 3)."""
        p = self.policy
        m = p.multiplier[tier] * (Fraction(1, 2) if trigger_kind == "human_request" else 1)
        return {"tool_calls": int(p.tool_calls * m), "tokens": int(p.tokens * m),
                "deadline": fmt_time(at_us + int(p.hours * m * HOUR_US))}

    def limits(self, life: CaseLife, role: str) -> Use:
        b, g = life.budget, life.granted
        revisits = sum(1 for h in life.history if h["step"] in ("U2", "M3"))
        share = self.policy.revisit_share * revisits

        def total(k_open, k_grant):
            return int(b[k_open] + g[k_grant] + share * b[k_open])

        inv = Use(total("tool_calls", "tool_calls"), total("tokens", "tokens"), total("duration_us", "duration_us"))
        if role == "challenger":
            c = self.policy.challenger_share
            return Use(int(c * inv.tool_calls), int(c * inv.tokens), int(c * inv.time_us))
        if role == "qa":
            q = self.policy.qa_share
            return Use(int(q * b["tool_calls"]), int(q * b["tokens"]), int(q * b["duration_us"]))
        if role == "sealed":
            p = self.policy
            return Use(p.sealed_tool_calls, p.sealed_tokens, p.sealed_hours * HOUR_US)
        return inv

    def used(self, life: CaseLife, role: str, steps: list[dict] | None = None) -> Use:
        u = Use()
        for s in steps if steps is not None else self.steps(life):
            if s["_role"] != role or s["agent_id"] in SYSTEM_AGENTS:
                continue
            if s["tool"] == "model_call":
                u.tokens += s.get("tokens_in", 0) + s.get("tokens_out", 0)
            else:
                u.tool_calls += 1
        # the deadline runs on the ledger clock, only while an agent of that role holds the case
        states, at, now = ROLE_STATES[role], None, self.now()
        for h in life.history:
            if h["to"] in states and at is None:
                at = h["at"]
            elif h["to"] not in states and at is not None:
                u.time_us += h["at"] - at
                at = None
        if at is not None:
            u.time_us += now - at
        return u

    def exhausted(self, life: CaseLife, role: str) -> bool:
        lim, use = self.limits(life, role), self.used(life, role)
        return use.tool_calls >= lim.tool_calls or use.tokens >= lim.tokens or use.time_us >= lim.time_us

    def gate(self, case_id: str, role: str, tool: str) -> str | None:
        """None when the agent may call `tool` now; otherwise why not. The reserve keeps enough to hand in (section 4)."""
        life = self.life(case_id)
        lim, use = self.limits(life, role), self.used(life, role)
        if use.tool_calls >= lim.tool_calls or use.tokens >= lim.tokens or use.time_us >= lim.time_us:
            return "budget_exhausted"
        if role == "investigator" and tool not in RESERVE_TOOLS and (
                lim.tool_calls - use.tool_calls <= self.policy.reserve_calls
                or lim.tokens - use.tokens <= self.policy.reserve_share * lim.tokens):
            return "budget_reserved"
        return None

    # ---------- K and the safe run (section 5) ----------

    def k_state(self, life: CaseLife, role: str, steps: list[dict] | None = None) -> KState:
        steps = [s for s in (steps if steps is not None else self.steps(life))
                 if s["_role"] == role and s["agent_id"] not in SYSTEM_AGENTS and s["tool"] != "model_call"]
        semantic = sum(1 for s in steps if s["status"] == "error" and s.get("error_class") == "semantic")
        saved = sum(1 for s in steps if s["agent_version"].endswith("+safe") and s["status"] == "ok")
        returns = 0
        if role == "investigator":
            returns = sum(1 for e in self.led.case_events(life.case_id)
                          if e["type"] == "DossierReturned" and counting_return(e["payload"]))
        start = self.visit_start(life, role)
        consec, safe_used, last_error = 0, False, None
        for s in steps:
            if s["_offset"] <= start:
                continue
            safe_used |= s["agent_version"].endswith("+safe")
            if s["status"] == "ok" and (s["tool"] not in HARMLESS or s["agent_version"].endswith("+safe")):
                consec = 0
            elif s["status"] == "error" and s.get("error_class") == "semantic":
                consec += 1
                last_error = s
        return KState(consec, semantic - saved + returns, safe_used, last_error)

    def needs_safe_run(self, case_id: str, role: str) -> dict | None:
        """The step to run again once in safe mode (5.2), or None. The runtime runs it with agent_version + '+safe'."""
        life = self.life(case_id)
        k = self.k_state(life, role)
        return k.last_error if k.hit(self.k) and not k.safe_used else None

    def k_reached(self, life: CaseLife, role: str) -> bool:
        k = self.k_state(life, role)
        return k.hit(self.k) and k.safe_used

    # ---------- writing ----------

    def _write(self, case_id: str, subs: list[Submission], who: Identity = COORD, also: tuple[str, ...] = ()) -> None:
        expected = {c: self.led.case_head(c) for c in (case_id, *also)}
        self.led.append(subs, who, expected)

    def _status(self, life: CaseLife, step_id: str, **extra) -> Submission:
        t = MACHINE.by_id[step_id]
        p = {"case_id": life.case_id, "from_status": t.src, "to_status": t.dst, "reason_code": t.reason}
        p.update({k: v for k, v in extra.items() if v is not None})
        return Submission("CaseStatusChanged", p, fmt_time(self.now()), "observed")

    def move(self, life: CaseLife, step_id: str, **extra) -> str:
        prepare = getattr(self.dossier_maker, "prepare", None)
        if prepare is not None and MACHINE.by_id[step_id].dst in FALLBACK_STATES:
            prepare(life)                                  # C1+ writes while an agent's state still takes it (1.W12)
        self._write(life.case_id, [self._status(life, step_id, **extra)])
        return step_id

    def _closed(self, life: CaseLife, reason: str, sealed: bool, disposition_id: str | None = None) -> Submission:
        days = self.policy.retention_sealed_case_days if sealed else self.policy.retention_case_days
        p = {"case_id": life.case_id, "close_reason": reason, "closed_by": COORD.id, "sealed": sealed,
             "key_ref": life.key_ref, "retention_until": fmt_time(self.now() + days * DAY_US)}
        if disposition_id is not None:
            p["disposition_id"] = disposition_id
        return Submission("CaseClosed", p, fmt_time(self.now()), "observed")

    def _dossier(self, life: CaseLife, kind: str) -> None:
        """The dossier the system hands in by itself: rule_fallback (I4, I6, C7, R3), insufficient (I3, C8, R2) or
        not_run (C5). Its content is assembled by part 9 from the C1+ package; here it comes from `dossier_maker`."""
        if self.dossier_maker is None:
            raise RuntimeError("the coordinator needs a dossier_maker to hand in a dossier by itself")
        p = self.dossier_maker(life, kind)
        getattr(self.dossier_maker, "file_report", lambda _: None)(p)             # 3.V12, 3.V13: what was filled in
        drafts = getattr(self.dossier_maker, "actions", lambda _: [])(p)          # the agent's drafts ride along (9.A1)
        self._write(life.case_id, [Submission("DossierSubmitted", p, fmt_time(self.now()), "inferred",
                                              derived_from=[self.led.case_events(life.case_id)[0]["id"]]),
                                   *[Submission("ActionRequested", a, fmt_time(self.now()), "observed")
                                     for a in drafts]], SYSTEM)

    # ---------- people (section 2.2; draws are part 7) ----------

    def eligible(self, life: CaseLife, exclude: set[str] = frozenset(), role: str = "reviewer"
                 ) -> tuple[list[str], list[str]]:
        """5.1 and 5.2: the pool for the role, and who of it is left out of this case."""
        off = self.led.head()["ledger_offset"]
        pool = pool_of(self.led, self.staff, role, off, self.draws)
        out = left_out(self.led, life.case_id, off, self.now(), self.draws.exclusion_days) | set(exclude)
        return [u for u in pool if u not in out], sorted(out & set(pool))

    def _conflict(self, life: CaseLife, person: str) -> tuple[str, list[str]]:
        """5.3, run when a person comes up in the order. A failing tool is `unknown`."""
        from .network import Cluster, recorded_clusters
        from .world import World
        try:
            off = self.led.head()["ledger_offset"]
            cl = recorded_clusters(self.led, off).get(life.cluster) or Cluster(life.cluster, 0, ())
            staff = next(s for s in self.staff if s.id == person)
            return conflict(World.at(self.led, off), staff, cl, self.now(), self.shared_id_max, self.draws.link_days)
        except Exception:                                                  # noqa: BLE001 - any failure is unknown
            return "unknown", []

    def draw(self, life: CaseLife, n: int, exclude: set[str] = frozenset(), purpose: str = "review"
             ) -> tuple[list[str], dict, list[Submission]] | None:
        """n people in the fixed order of (seed, purpose, case), skipping whoever is left out or not clear on the
        conflict check. None when fewer than pool_min are eligible: the case waits and an alarm goes off (7.T31)."""
        eligible, out = self.eligible(life, exclude | life.assignees)
        everyone = sorted(set(eligible) | set(out))
        left = set(out)
        checks: list[Submission] = []
        chosen: list[str] = []
        kind = "approve" if purpose == "approve" else "assign"
        for u in order(self.seed_key, purpose, life.case_id, eligible):
            if len(chosen) >= max(n, self.draws.pool_min):                    # enough people are eligible
                break
            result, links = self._conflict(life, u)
            checks.append(Submission("ConflictCheckPerformed", {
                "check_id": f"chk:{life.case_id}:{len(life.history)}:{purpose}:{u}", "purpose": kind,
                "case_id": life.case_id, "checked_refs": [u], "result": result, "link_refs": links},
                fmt_time(self.now()), "observed"))
            (left.add if result != CLEAR else chosen.append)(u)
        got = pick(self.seed_key, purpose, life.case_id, everyone, left, n, self.draws.pool_min)
        if got is None:
            self.alarms.append({"kind": "reviewer_pool_too_small", "case_id": life.case_id,
                                "eligible": len(set(everyone) - left)})
            return None
        return got[0], got[1], checks

    def _redraws(self, life: CaseLife) -> int:
        return sum(1 for h in life.history if h["step"] == "U6")

    # ---------- the loop ----------

    def tick(self, case_id: str, limit: int = 20) -> list[str]:
        """Write every step the ledger already calls for, and return their ids."""
        done = []
        for _ in range(limit):
            life = self.life(case_id)
            self._overdue(life)
            step = getattr(self, f"_in_{life.status}")(life)
            if step is None:
                break
            done.append(step)
        return done

    def _in_opened(self, life: CaseLife) -> str:
        return self.move(life, "O1" if life.read_mode == "open" else "O2")

    def _agent_state(self, life: CaseLife, role: str) -> tuple[list[dict], str | None]:
        """Budget and K, which come first in every state an agent holds. Returns the new events and a step if one was taken."""
        new = self.since(life)
        if any(e["type"] == "CaseBudgetExhausted" for e in new):
            return new, {"investigating": "I3", "challenging": "C8", "revising": "R2"}[life.status]
        if role == "investigator" and self.k_reached(life, role):
            return new, {"investigating": "I4", "revising": "R3"}[life.status]
        if role == "investigator" and self.exhausted(life, role):
            use = self.used(life, role)
            p = {"case_id": life.case_id, "open_questions": [],
                 "budget_used": {"tool_calls": use.tool_calls, "tokens": use.tokens, "deadline": fmt_time(self.now())}}
            self._write(life.case_id, [Submission("CaseBudgetExhausted", p, fmt_time(self.now()), "observed")], SYSTEM)
            return new, {"investigating": "I3", "revising": "R2"}[life.status]
        return new, None

    def _hand_in(self, life: CaseLife, step_id: str) -> str:
        self.move(life, step_id)
        return step_id

    def _in_investigating(self, life: CaseLife) -> str | None:
        new, step = self._agent_state(life, "investigator")
        if step:
            return self._hand_in(life, step)
        if life.counters["challenged"]:
            if any(e["type"] == "DossierReturned" and counting_return(e["payload"]) for e in new):
                return self.move(life, "I5" if MACHINE.holds(MACHINE.by_id["I5"], life.counters) else "I6")
            if any(e["type"] == "DossierSubmitted" for e in new):
                return self.move(life, "I2")
        sub = self._submit_step(new)
        if sub is None:
            return None
        if not life.counters["challenged"]:
            return self.move(life, "I1")
        if self._overrides(sub) != self._overrides_challenged(life):
            return self.move(life, "I7")                                   # a new override set is challenged again
        return None                                                        # same set: the agent hands in (I2)

    def _in_revising(self, life: CaseLife) -> str | None:
        new, step = self._agent_state(life, "investigator")
        if step:
            return self._hand_in(life, step)
        return self.move(life, "R1") if self._submit_step(new) else None

    def _in_challenging(self, life: CaseLife) -> str | None:
        new, step = self._agent_state(life, "challenger")
        if step:
            return self._hand_in(life, step)
        if any(e["type"] == "DossierReturned" and counting_return(e["payload"]) for e in new):
            return self.move(life, "C6" if MACHINE.holds(MACHINE.by_id["C6"], life.counters) else "C7")
        handed = [e for e in new if e["type"] == "DossierSubmitted"]
        if handed and handed[-1]["payload"]["challenge_status"] == "not_run":
            return self.move(life, "C5")
        if not handed and (self.k_reached(life, "challenger") or self.exhausted(life, "challenger")):
            self._dossier(life, "not_run")                                 # 4.Q12: the investigator's work is kept
            return self.move(life, "C5")
        verdicts = [e["payload"]["verdict"] for e in new if e["type"] == "HypothesisChallenged"]
        if handed and verdicts:
            v = verdicts[-1]
            return self.move(life, {"pass": "C1", "unresolved": "C4"}.get(v, "C3"))
        if verdicts and verdicts[-1] == "fail" and not life.counters["revised"]:
            return self.move(life, "C2")
        return None

    def _waiting(self, life: CaseLife, kind: str | None, step_id: str) -> str | None:
        if kind and not any(e["type"] == "DossierSubmitted" for e in self.since(life)):
            self._dossier(life, kind)
        drawn = self.draw(life, 1)
        if drawn is None:
            return None
        people, proof, checks = drawn
        self._write(life.case_id, [*checks, self._status(life, step_id, assignees=people, draw_proof=proof)])
        return step_id

    def _in_submitted(self, life: CaseLife) -> str | None:
        return self._waiting(life, None, "S1")

    def _in_insufficient(self, life: CaseLife) -> str | None:
        return self._waiting(life, "insufficient", "S2")

    def _in_fallback_delivered(self, life: CaseLife) -> str | None:
        return self._waiting(life, "rule_fallback", "S3")

    def _revisit(self, life: CaseLife, new: list[dict], step_id: str) -> str | None:
        """2.4: EvidenceRevalidated{changed}: at most revisit_max times, 24 hours apart; otherwise people decide."""
        changed = [e for e in new if e["type"] == "EvidenceRevalidated" and e["payload"]["changed"]]
        if not changed:
            return None
        last = max((h["at"] for h in life.history if h["step"] in ("U2", "M3")), default=None)
        gap_ok = last is None or self.now() - last >= self.policy.revisit_gap_hours * HOUR_US
        if MACHINE.holds(MACHINE.by_id[step_id], life.counters) and gap_ok:
            ref = changed[-1]["id"] if step_id == "M3" else None
            return self.move(life, step_id, trigger_ref=ref)
        flag = {"kind": "evidence_changed_flag", "case_id": life.case_id, "at": changed[-1]["ledger_offset"]}
        if flag not in self.alarms:
            self.alarms.append(flag)
        return None

    def _in_under_review(self, life: CaseLife) -> str | None:
        new = self.since(life)
        if (any(e["type"] == "CaseBudgetGranted" for e in new)
                and any(e["type"] == "DossierReviewed" and e["payload"]["outcome"] == "more_requested" for e in new)):
            return self.move(life, "U1")
        step = self._revisit(life, new, "U2")
        if step:
            return step
        if self._draft(life):
            return "draft"
        step = self._escalation(life) or self._redraw_overdue(life)
        if step:
            return step
        if self._short_of_signers(life):
            return self._redraw(life, keep=life.assignees)                 # 9.A8, 4.Q14: signers come from the case
        if self._short_for_clearing(life):
            return self._redraw(life, keep=life.assignees)                 # 7 section 6, from the dossier alone
        if not life.counters["disposed"]:
            d = life.disposition()
            if d is not None:
                if d[0] != "monitor":
                    return self.move(life, "U4")
                if life.settled(self.now()):
                    return self.move(life, "U3")
                self.alarms.append({"kind": "actions_open_before_monitoring", "case_id": life.case_id})
                return None
            if life.disagree() and set(life.signatures) >= life.assignees:
                return self._redraw(life, keep=life.assignees)             # 4.Q3: a third person, never a fourth
            due = self.review_due(life)
            reviewed = any(e["type"] == "DossierReviewed" for e in new)
            sla = due is not None and self.now() >= due
            if sla and not reviewed:
                return self._redraw(life, keep=set(), replace=True)
            return None
        return self._close(life)

    def _redraw(self, life: CaseLife, keep: set[str], replace: bool = False) -> str | None:
        if replace and self._redraws(life) >= self.draws.redraw_max:            # 5.1: the audit looks at it
            alarm = {"kind": "redraw_max", "case_id": life.case_id, "redraws": self._redraws(life) + 1}
            if alarm not in self.alarms:
                self.alarms.append(alarm)
        drawn = self.draw(life, len(life.assignees) if replace else 1)
        if drawn is None:
            return None
        people, proof, checks = drawn
        self._write(life.case_id, [*checks, self._status(life, "U6", assignees=sorted(set(keep) | set(people)),
                                                          draw_proof=proof)])
        return "U6"

    def _draft(self, life: CaseLife) -> bool:
        """9.A2, 9.A3: the core's drafts for the latest dossier, once per version. What they may be is decided from
        the ledger (9.A6), so running it again after a restart drafts nothing twice."""
        key = (life.case_id, life.dossier)
        if self.drafter is None or life.dossier is None or key in self._drafted:
            return False
        self._drafted.add(key)
        subs = self.drafter(life, self.now())
        if subs:
            self._write(life.case_id, subs, SYSTEM)
        return bool(subs)

    def _escalation(self, life: CaseLife) -> str | None:
        """9.R1-R3: 48 hours after the first report of the case, with the report still drafted, the core drafts a
        restriction and (when section 2.4 holds) a warning in one batch, and two people drawn at random decide them
        together. A round whose drafts were all rejected opens the next one 48 hours after the last rejection. The
        rounds are read from the ledger, so a restart does not draft twice."""
        now = self.now()
        if self.drafter is None or not life.in_session(now):
            return None
        rounds = sorted({a.requested_at for a in life.actions.values() if a.session})
        if rounds:
            last = {aid: life.action_state(aid, now) for aid, a in life.actions.items()
                    if a.session and a.requested_at == rounds[-1]}
            if any(s not in (act.REJECTED, act.SUPERSEDED) for s in last.values()):
                return None                                    # still being decided, or one went through
            rejected = [life.actions[aid].rejected_at for aid, s in last.items() if s == act.REJECTED]
            if rejected and now < max(rejected) + act.POLICY.fence_hours * HOUR_US:
                return None                                    # 9.R3; a round a new dossier replaced starts again
        subs = self.drafter.escalation(life, now, len(rounds) + 1)
        if not subs:
            return None
        self._write(life.case_id, subs, SYSTEM)
        life = self.life(life.case_id)
        drawn = self.draw(life, 2, purpose="escalation")
        if drawn is not None:
            people, proof, checks = drawn
            self._write(life.case_id, [*checks, self._status(life, "U6", assignees=sorted(life.assignees | set(people)),
                                                              draw_proof=proof)])
        return "escalation"

    def _overdue(self, life: CaseLife) -> list[str]:
        """Section 2.5: shields the core proposed to take down (a claim turned false, or the target left the
        cluster) and still in force after revoke_sla. Each raises an alarm once, whatever the case is doing."""
        now, sla = self.now(), self.policy.revoke_sla_hours * HOUR_US
        late = [aid for aid, a in sorted(life.actions.items())
                if a.doubted_at is not None and now >= a.doubted_at + sla and life.action_state(aid, now) == act.EFFECTIVE]
        for aid in late:
            alarm = {"kind": "revoke_sla", "case_id": life.case_id, "action_id": aid}
            if alarm not in self.alarms:
                self.alarms.append(alarm)
        return late

    def _redraw_overdue(self, life: CaseLife) -> str | None:
        """Section 2.5: one more person for a shield left in force past revoke_sla, once per shield. People are
        added only under review (U6); the ledger tells whether it was done, so a restart does not draw twice."""
        sla = self.policy.revoke_sla_hours * HOUR_US
        for aid in self._overdue(life):
            due = life.actions[aid].doubted_at + sla
            if not any(h["step"] == "U6" and h["at"] >= due for h in life.history):
                return self._redraw(life, keep=life.assignees)
        return None

    def _short_for_clearing(self, life: CaseLife) -> bool:
        """Part 7 section 6: clearing this dossier (`not_suspicious`, `monitor`) needs two people, and only one is on
        the case. Read from the latest dossier alone, never from what anyone signed, so a second person coming says
        nothing about the first one's conclusion (9 section 3.3)."""
        if life.counters["disposed"] or len(life.assignees) >= 2:
            return False
        dossier, ambiguous = approvals.case_state(self.led, life.case_id)
        return dossier is not None and approvals.risky_clear(dossier, ambiguous)

    def _short_of_signers(self, life: CaseLife) -> bool:
        """A pending action that the people on the case can no longer decide: too few of them left who may sign it
        (not its proposer, not who signed already), and fewer than three signers so far."""
        for aid, state in life.states(self.now()).items():
            a = life.actions[aid]
            if state != act.PENDING or len(a.signers) >= 3:
                continue
            free = life.assignees - a.signers - {a.proposer}
            missing = min(a.required - len(a.approvals), act.reject_need(a.kind, life.verdicts) - len(a.rejections))
            if len(free) < missing:
                return True
        return False

    def _close(self, life: CaseLife) -> str | None:
        """U5 when every action is settled and the outcome is honoured (part 9 section 4.1)."""
        d = life.disposition()
        if d is None or not life.closable(d[0], self.now()):
            return None
        outcome, people = d
        sig = life.signatures[people[0]]
        self._write(life.case_id, [self._closed(life, "disposition", outcome == "not_suspicious", sig.disposition_id)])
        return "U5"

    def _in_monitoring(self, life: CaseLife) -> str | None:
        new = self.since(life)
        merged = [e for e in new if e["type"] == "AlertTriaged" and e["payload"]["triage_outcome"] == "merge"]
        if merged:
            return self.move(life, "M1", trigger_ref=merged[-1]["id"])
        step = self._revisit(life, new, "M3")
        if step:
            return step
        if life.monitor_until is not None and self.now() >= life.monitor_until:
            sig = next(g for g in life.signatures.values() if g.outcome == "monitor")
            self._write(life.case_id, [self._closed(life, "disposition", False, sig.disposition_id)])
            return "M2"
        return None

    def _in_closed(self, life: CaseLife) -> None:
        return None

    # ---------- sealed cases (section 3) ----------

    def _in_sealed_scoring(self, life: CaseLife) -> str | None:
        events = self.led.case_events(life.case_id)
        drawn = [e for e in events if e["type"] == "ConflictCheckPerformed" and e["payload"]["purpose"] == "approve"]
        if not drawn:
            if self.k_reached(life, "sealed"):
                return self.scored(life.case_id, "not_scored")             # 4.T27: not scored counts as above
            got = score_of(self.led, life.case_id)                         # part 7 section 3.2
            if got is not None:
                return self.scored(life.case_id, got, int(handed_in(self.led, life.case_id)["amount_at_risk"]))
            if self.exhausted(life, "sealed"):
                return self.scored(life.case_id, "not_scored")             # budget or time used up
            return None
        kind = life.counters["sealed_kind"]
        decided = [e["payload"] for e in events if e["type"] == "InvestigationDecided"]
        approved = {d["decided_by"] for d in decided if d["outcome"] == "approved"}
        if any(d["outcome"] in ("declined", "expired") for d in decided):
            return self._close_sealed(life) if kind != "deferred" else None
        if len(approved) >= 2:
            return self._escalate(life, events) if kind != "deferred" else self.move(life, "Z2", read_mode="open")
        since = drawn[-1]["recorded_at"]
        if self.now() >= parse_time(since) + self.policy.decision_ttl_days * DAY_US:
            p = {"decision_for": [life.case_id], "outcome": "expired", "decided_by": COORD.id,
                 "draw_proof": {"pool_hash": "0" * 64, "seed_commitment": "0" * 64, "index": 0, "excluded": []},
                 "conflict_check_ref": drawn[-1]["payload"]["check_id"]}
            self._write(life.case_id, [Submission("InvestigationDecided", p, fmt_time(self.now()), "observed")])
            return self._close_sealed(life) if kind != "deferred" else None
        return None

    def scored(self, case_id: str, result: str, harm: int = 0) -> str | None:
        """What the sealed run found: below, above or not_scored (which counts as above)."""
        life = self.life(case_id)
        kind = life.counters["sealed_kind"]
        if result == "below":
            return self._close_sealed(life) if kind != "deferred" else None   # deferred waits for the next period
        if kind == "deferred" and harm < self.policy.harm_high:
            return None
        drawn = self.draw(life, 2, purpose="approve")
        if drawn is None:
            return None
        self._write(case_id, drawn[2])
        return None

    def _close_sealed(self, life: CaseLife) -> str:
        self._write(life.case_id, [self._closed(life, "scored_unread", True)])
        return "Z1"

    def _escalate(self, life: CaseLife, events: list[dict]) -> str:
        """4.T25: one batch closes the sealed case unread and opens a clean new case."""
        opened = next(e for e in events if e["type"] == "CaseOpened")
        q = opened["payload"]
        new_id = f"{life.case_id}:esc"
        at = self.now()
        budget = self.budget_for("sealed_escalation", "normal", at)
        p = {**q, "case_id": new_id, "trigger_kind": "sealed_escalation", "trigger_ref": opened["id"], "budget": budget,
             "read_mode": "open", "key_ref": f"key:{new_id}"}
        p.pop("supersedes_case_id", None)
        start = {"case_id": new_id, "from_status": "opened", "to_status": "investigating", "reason_code": "started"}
        self._write(life.case_id, [self._closed(life, "scored_unread", True),
                                   Submission("CaseOpened", p, fmt_time(at), "observed"),
                                   Submission("CaseStatusChanged", start, fmt_time(at), "observed")], also=(new_id,))
        return "Z1"

    def release(self, case_ids: list[str], slots: int) -> list[str]:
        """A new period frees `slots` places: deferred cases go to people by priority (Z2), never closed unread."""
        waiting = []
        for c in case_ids:
            life = self.life(c)
            if life.status == "sealed_scoring" and life.counters["sealed_kind"] == "deferred":
                waiting.append((-Fraction(life.priority), c, life))
        out = []
        for _, c, life in sorted(waiting)[:slots]:
            self.move(life, "Z2", read_mode="open")
            out.append(c)
        return out

    # ---------- submit helpers ----------

    @staticmethod
    def _submit_step(new: list[dict]) -> dict | None:
        """The last submit that the checker did not send back: a submit followed by DossierReturned{dossier} is
        no hand-in (3 section 6.2)."""
        last = None
        for e in new:
            p = e["payload"]
            if e["type"] == "AgentStepRecorded" and p["tool"] == "submit_dossier" and p["status"] == "ok":
                last = p
            elif e["type"] == "DossierReturned" and p["return_kind"] == "dossier":
                last = None
        return last

    def resubmits(self, life: CaseLife, step: dict) -> bool:
        """I2: the case was challenged and the submit names the same overrides, so it goes in without a new
        challenge. Otherwise the coordinator sends it to the challenger (I1, I7)."""
        return (life.status == "investigating" and bool(life.counters["challenged"])
                and self._overrides(step) == self._overrides_challenged(life))

    @staticmethod
    def _overrides(step: dict) -> str:
        return step["input"].get("override_ids", "[]")

    def _overrides_challenged(self, life: CaseLife) -> str | None:
        """The override set that was last sent to the challenger: the submit step before the last I1 or R1."""
        last = next((h["offset"] for h in reversed(life.history) if h["step"] in ("I1", "R1")), None)
        if last is None:
            return None
        subs = [s for s in self.steps(life) if s["tool"] == "submit_dossier" and s["_offset"] < last]
        return self._overrides(subs[-1]) if subs else None

    # ---------- sessions (section 6) ----------

    def acquire(self, case_id: str, role: str, session: str) -> bool:
        """One running session per role of a case, on a lease renewed every `lease_minutes`."""
        now = self.now()
        held = self.leases.get((case_id, role))
        if held and held[0] != session and held[1] > now:
            return False
        self.leases[(case_id, role)] = (session, now + self.policy.lease_minutes * MINUTE_US)
        return True

    def resume(self, case_id: str, role: str) -> dict:
        """What a new session knows, all of it from the ledger (section 6). No free-text handover (4.Q8)."""
        life = self.life(case_id)
        events = self.led.case_events(case_id)
        steps = self.steps(life)
        out = {
            "status": life.status, "history": [(h["step"], h["reason"]) for h in life.history],
            "steps": [s["step_id"] for s in steps if s["_role"] == role],
            "returns": [e["payload"]["failed_checks"] for e in events if e["type"] == "DossierReturned"],
            "budget_left": self._left(life, role, steps),
            "k": self.k_state(life, role, steps).__dict__ | {"last_error": None},
            "new": [e["id"] for e in events if e["type"] in ("EvidenceRevalidated", "AlertTriaged")
                    and e["ledger_offset"] > self.visit_start(life, role)],
        }
        if role != "challenger":                                       # the challenger never inherits the investigator
            out["hypotheses"] = [e["payload"]["hypothesis_id"] for e in events if e["type"] == "HypothesisProposed"]
            out["challenges"] = [e["payload"]["verdict"] for e in events if e["type"] == "HypothesisChallenged"]
        return out

    def _left(self, life: CaseLife, role: str, steps: list[dict]) -> dict:
        lim, use = self.limits(life, role), self.used(life, role, steps)
        return {"tool_calls": lim.tool_calls - use.tool_calls, "tokens": lim.tokens - use.tokens,
                "time_us": lim.time_us - use.time_us}
