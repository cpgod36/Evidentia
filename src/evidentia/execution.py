"""Carrying out an approved action (part 9 section 2.1, 9.A10, 9.A11, 9.R5).

    Executor(tb, checker, receiver, secret).run(case_id)

Right before an action goes out, the core computes every claim of its justification again on the ledger as it is
now (9.A10). True: it goes out. False: it does not, and EvidenceRevalidated{flips} sends it back to wait for
approval. Not evaluable: if what made it so is a transfer the cluster's own members started (cash out to blur the
picture after the approval), it goes out with the flag (EvidenceRevalidated{not_evaluable} in the same batch, after
the execution); any other cause counts as false.

The release is safe to send again: `release_id` is the receiver's key against duplicates. A failing receiver is tried
`exec_retry` times in all; then ActionExecuted{failed}, and a person must reject the action or propose a new one.
A release carries no case, dossier or action id, no reason and no template name (section 2.1). A report has no
release (ReportFiled is its execution) and trace requests are not sent.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from . import actions as act
from .canon import fmt_time, hmac_hex
from .checker import Checker
from .claims import NE, TRUE
from .ledger import Identity, Submission
from .lifecycle import CaseLife
from .network import recorded_clusters
from .tools import Toolbox

SYSTEM = Identity("system", "core", "core")
RESTRICTION_CODE = "hold_outgoing"
TEMPLATE = "tpl:general"                       # the one generic letter; it says nothing of an investigation
OWN_TYPES = frozenset({"TransferInitiated", "TransferCompleted"})


@dataclass(frozen=True)
class ExecPolicy:
    exec_retry: int = 5                        # policy.exec_retry: attempts in all (9.T20)


class ReceiverError(Exception):
    """The receiving system did not take the release; it may be tried again."""


class Receiver(Protocol):
    def send(self, kind: str, release: dict) -> None: ...


def release_id(secret: bytes, action_id: str) -> str:
    return "rel:" + hmac_hex(secret, f"release|{action_id}".encode())[:24]


def release(kind: str, action_id: str, target: str, until: str | None, secret: bytes) -> dict | None:
    """Section 2.1: what leaves the core, and nothing else. None: nothing leaves (a report, a trace request)."""
    rid = release_id(secret, action_id)
    if kind == act.WARNING:
        return {"token": rid, "level": "high", "expires_at": until}
    if kind == act.RESTRICTION:
        return {"account_ref": target, "restriction_code": RESTRICTION_CODE, "until": until, "release_id": rid}
    if kind in ("contact_customer", "reverification"):
        return {"party_ref": target, "template_id": TEMPLATE, "release_id": rid}
    return None


@dataclass
class Outcome:
    action_id: str
    done: str                                  # executed | failed | back_to_pending | held | system_fault
    attempts: int = 0
    flag: str | None = None


class Executor:
    def __init__(self, tb: Toolbox, checker: Checker, receiver: Receiver, secret: bytes,
                 policy: ExecPolicy | None = None):
        self.tb, self.led, self.checker, self.receiver, self.secret = tb, tb.led, checker, receiver, secret
        self.policy = policy or ExecPolicy()
        self.alarms: list[dict] = []

    def now(self) -> int:
        return self.led.clock.now_us()

    def _write(self, case_id: str, subs: list[Submission]) -> None:
        self.led.append(subs, SYSTEM, {case_id: self.led.case_head(case_id)})

    def run(self, case_id: str) -> list[Outcome]:
        out = []
        life = self.led.life(case_id)
        for aid in sorted(life.actions):
            life = self.led.life(case_id)
            a = life.actions[aid]
            if life.action_state(aid, self.now()) != act.APPROVED or a.kind == act.SAR or a.kind in act.NOT_SENT:
                continue
            if a.kind in act.HELD and life.fence(self.now()) and not (a.kind == act.WARNING and a.escalated):
                out.append(Outcome(aid, "held"))                              # 9.R: nothing is written
                continue
            out.append(self._one(case_id, life, aid))
        return out

    # ---------- 9.A10 ----------

    def _claims(self, case_id: str) -> dict[str, dict]:
        return {e["payload"]["claim_id"]: e["payload"]["claim"] for e in self.led.case_events(case_id)
                if e["type"] == "EvidenceAttached"}

    def _approved_at(self, case_id: str, aid: str) -> int:
        return max(e["ledger_offset"] for e in self.led.case_events(case_id)
                   if e["type"] in ("ActionRequested", "ActionApproved") and e["payload"]["action_id"] == aid)

    def _state(self, case_id: str, claim: dict, at: int) -> str | None:
        return self.checker.check(case_id, claim, at=at).state

    def _batch_ends(self, lo: int, hi: int) -> list[int]:
        """The last offset of every batch after `lo` up to `hi`: the ledger is read only there (2.P2)."""
        rows = self.led.db.execute("SELECT MAX(ledger_offset) FROM events WHERE ledger_offset > ? AND ledger_offset <= ?"
                                   " GROUP BY recorded_at ORDER BY 1", (lo, hi)).fetchall()
        return [r[0] for r in rows]

    def _cause(self, case_id: str, claim: dict, lo: int, hi: int) -> tuple[int, int]:
        """The first batch after `lo` (where the claim held) after which it no longer holds, as (first, last)."""
        ends = self._batch_ends(lo, hi)
        a, b = 0, len(ends) - 1                         # the claim does not hold after ends[b]
        while a < b:
            mid = (a + b) // 2
            if self._state(case_id, claim, ends[mid]) == TRUE:
                a = mid + 1
            else:
                b = mid
        return (ends[b - 1] + 1 if b else lo + 1), ends[b]

    def _own(self, life: CaseLife, first: int, last: int) -> str | None:
        """9.Q12: the batch holds a transfer started from an account of a cluster member; that event's id."""
        evs = [e for e in self.led.scan(first, last) if e["type"] in OWN_TYPES]    # a reversal is the bank's
        if not evs:
            return None
        w = self.tb.world(last)
        cluster = recorded_clusters(self.led, last).get(life.cluster)
        members = {r for r, _, _ in cluster.members} if cluster else set()
        for ev in evs:
            t = w.transfers.get(ev["payload"]["transfer_id"])
            if t is not None and (w.holder(t.frm) or t.frm) in members:
                return ev["id"]
        return None

    def _revalidation(self, life: CaseLife, ref: str, cause: str, result: str, head: int) -> Submission:
        p = {"case_id": life.case_id, "ref": ref, "cause_ref": cause, "result": result, "changed": True,
             "state_at_submission": "met", "at_ledger_offset": head, "projection_version": 1,
             "cluster_ref": f"{life.cluster}@{self._cluster_version(life, head)}"}
        return Submission("EvidenceRevalidated", p, fmt_time(self.now()), "observed")

    def _cluster_version(self, life: CaseLife, head: int) -> int:
        c = recorded_clusters(self.led, head).get(life.cluster)
        return c.version if c else 1

    def _one(self, case_id: str, life: CaseLife, aid: str) -> Outcome:
        a = life.actions[aid]
        head = self.led.head()["ledger_offset"]
        bodies = self._claims(case_id)
        flagged: list[Submission] = []
        for cid in a.justification:
            claim = bodies.get(cid)
            state = self._state(case_id, claim, head) if claim is not None else None
            if state == TRUE:
                continue
            if state is None:
                self.alarms.append({"kind": "claim_not_recomputed", "case_id": case_id, "action_id": aid, "claim": cid})
                return Outcome(aid, "system_fault")
            first, last = self._cause(case_id, claim, self._approved_at(case_id, aid), head)
            own = self._own(life, first, last) if state == NE else None
            if own is not None:
                flagged.append(self._revalidation(life, cid, own, NE, head))
                continue
            cause = self.led.scan(first, first)[0]["id"]
            self._write(case_id, [self._revalidation(life, cid, cause, "flips" if state != NE else NE, head)])
            return Outcome(aid, "back_to_pending")
        return self._send(case_id, aid, a, flagged)

    # ---------- 9.A11 ----------

    def _send(self, case_id: str, aid: str, a: act.Action, flagged: list[Submission]) -> Outcome:
        longest = act.POLICY.expiry_max_us(a.kind)
        until = fmt_time(self.now() + longest) if longest else None
        rel = release(a.kind, aid, a.target, until, self.secret)
        attempts, ok = 0, False
        while attempts < self.policy.exec_retry and not ok:
            attempts += 1
            try:
                self.receiver.send(a.kind, rel)
                ok = True
            except ReceiverError:
                pass
        p = {"action_id": aid, "executed_at": fmt_time(self.now()), "release_ref": release_id(self.secret, aid),
             "result": "done" if ok else "failed"}
        if ok and until is not None:
            p["expires_at"] = until
        self._write(case_id, [Submission("ActionExecuted", p, fmt_time(self.now()), "observed"), *flagged])
        return Outcome(aid, "executed" if ok else "failed", attempts, "not_evaluable_own" if flagged else None)


# ---------- shields in force: the core proposes taking them down (section 2.5, section 4.3) ----------

@dataclass(frozen=True)
class WatchPolicy:
    revoke_sla_hours: int = 24                 # policy.revoke_sla


def watch(ex: Executor, case_id: str, policy: WatchPolicy | None = None) -> list[str]:
    """For each warning or restriction in force: a claim of it now false, or its target out of the cluster, is
    written as EvidenceRevalidated{flips}; from then one person may take it down. Left in force past revoke_sla: an
    alarm. Returns what it wrote, by kind."""
    pol = policy or WatchPolicy()
    life = ex.led.life(case_id)
    now, head = ex.now(), ex.led.head()["ledger_offset"]
    cluster = recorded_clusters(ex.led, head).get(life.cluster)
    members = {r for r, _, _ in cluster.members} if cluster else set()
    w = ex.tb.world(head)
    bodies = ex._claims(case_id)
    wrote = []
    for aid in sorted(life.actions):
        a = life.actions[aid]
        if a.kind not in (act.WARNING, act.RESTRICTION) or life.action_state(aid, now) != act.EFFECTIVE:
            continue
        if a.doubted_at is not None:
            if now - a.doubted_at >= pol.revoke_sla_hours * act.HOUR_US:
                alarm = {"kind": "revoke_sla", "case_id": case_id, "action_id": aid}
                if alarm not in ex.alarms:
                    ex.alarms.append(alarm)
            continue
        ref = None
        if (w.holder(a.target) or a.target) not in members and a.target not in members:
            ref = a.target
        else:
            for cid in a.justification:
                claim = bodies.get(cid)
                if claim is not None and ex._state(case_id, claim, head) not in (TRUE, None):
                    ref = cid
                    break
        if ref is not None:
            cause = ex.led.scan(head, head)[0]["id"]
            ex._write(case_id, [ex._revalidation(life, ref, cause, "flips", head)])
            wrote.append(aid)
    return wrote


# ---------- 9.R5: what the receiving side can ask ----------

class RecipientCheck:
    """The check a payer's app makes on the account it is about to pay. The answer and the work done are the same
    whether or not a case holds a warning back: only a warning in force changes it."""

    def __init__(self, ledger):
        self.led = ledger

    def level(self, account: str) -> dict:
        now, head = self.led.clock.now_us(), self.led.head()["ledger_offset"]
        from .world import World
        w = World.at(self.led, head)
        who = {account, w.holder(account) or account}
        cases = sorted({e["payload"]["case_id"] for e in self.led.scan(type_="ActionRequested")
                        if e.get("payload") and e["payload"]["action_kind"] == act.WARNING})
        high = False
        for c in cases:                                  # every case with a warning, whatever the account
            life = self.led.life(c)
            for aid, a in sorted(life.actions.items()):
                state = life.action_state(aid, now)
                high = high or (a.kind == act.WARNING and a.target in who and state == act.EFFECTIVE)
        return {"account": account, "level": "high" if high else "low"}
