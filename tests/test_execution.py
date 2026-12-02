"""Part 9 section 2: carrying out an approved action (9.A10, 9.A11, 9.T16-T20, T30, T31, T39, T40)."""

from __future__ import annotations

import json

import pytest

from evidentia import actions as act
from evidentia.claims import FALSE, NE, TRUE
from evidentia.execution import (
    RESTRICTION_CODE,
    ExecPolicy,
    Executor,
    ReceiverError,
    RecipientCheck,
    release,
    release_id,
    watch,
)
from evidentia.ledger import Submission

from .bank import SYS
from .test_dossier import Case

CLAIM = "c" * 64
SECRET = b"release-secret"


class Receiver:
    """A receiving system that fails `fail` times, then takes releases, once per release id."""

    def __init__(self, fail=0):
        self.fail, self.calls, self.effects = fail, 0, {}

    def send(self, kind, rel):
        self.calls += 1
        if self.fail:
            self.fail -= 1
            raise ReceiverError("down")
        key = rel.get("release_id") or rel["token"]
        self.effects.setdefault(key, (kind, rel))


class Claims:
    """A checker whose answer for the claim depends on the offset it is asked at: true up to `until`."""

    def __init__(self, after=TRUE, until=None):
        self.after, self.until, self.asked = after, until, []

    def check(self, case_id, claim, ctx=None, at=None, change=None):
        self.asked.append(at)
        state = TRUE if self.until is None or at <= self.until else self.after
        return type("V", (), {"state": state})()


class World:
    """A case under review with people on it and an action of `kind` waiting for signatures."""

    def __init__(self, kind=act.RESTRICTION, target="acc:boss", justification=(CLAIM,), core=("boss",), sar=False):
        self.c = Case(core=core)
        self.life, self.b = self.c.life, self.c.b
        self.life.add_people("u:2")
        self.aid = f"action:{kind}"
        self.request(self.aid, kind, target, list(justification))
        if sar:
            self.request("action:sar", act.SAR, "ent:S", [])
        self.receiver = Receiver()
        self.checker = Claims()

    def request(self, aid, kind, target, justification):
        d, _ = self.life.life.dossier
        p = {"action_id": aid, "case_id": "case:1", "dossier_id": d, "action_kind": kind, "target_ref": target,
             "justification": justification, "approvals_required": str(act.POLICY.approvals(kind)),
             "produced_by": "rule_fallback"}
        self.life.put("ActionRequested", p, SYS)

    def approve(self, aid=None, people=("u:1", "u:2")):
        aid = aid or self.aid
        for u in people[:self.life.life.actions[aid].required]:
            self.life.sign(u, aid)

    def executor(self, retry=5):
        ex = Executor(self.c.tb, self.checker, self.receiver, SECRET, ExecPolicy(retry))
        ex._claims = lambda case_id: {CLAIM: {"stance": "supports", "expr": {}}}
        return ex

    def state(self, aid=None):
        return self.life.life.action_state(aid or self.aid, self.b.clock.now_us())

    def events(self, kind):
        return [e for e in self.b.led.case_events("case:1") if e["type"] == kind]


def started(w, frm, to):
    """The TransferInitiated of the last transfer from `frm` to `to`."""
    return [e for e in w.b.led.scan(type_="TransferInitiated")
            if e["payload"]["from_ref"] == frm and e["payload"]["to_ref"] == to][-1]


# ---------- 9.T31: what leaves the core ----------

FIELDS = {act.WARNING: {"token", "level", "expires_at"},
          act.RESTRICTION: {"account_ref", "restriction_code", "until", "release_id"},
          "contact_customer": {"party_ref", "template_id", "release_id"},
          "reverification": {"party_ref", "template_id", "release_id"}}


@pytest.mark.parametrize("kind", sorted(FIELDS))
def test_T31_a_release_has_its_fields_and_nothing_of_the_case(kind):
    aid = "action:case:1:3:user_warning:party:boss"
    rel = release(kind, aid, "acc:boss", "2026-12-31T00:00:00.000000Z", SECRET)
    assert set(rel) == FIELDS[kind]
    text = json.dumps(rel)
    for leak in ("case", aid, "dos", "action", "reason", "ponzi", "suspicious"):
        assert leak not in text, leak


@pytest.mark.parametrize("kind", [act.SAR, "trace_request", "trace_response"])
def test_T31_a_report_or_a_trace_request_has_no_release(kind):
    assert release(kind, "action:x", "ent:S", None, SECRET) is None


def test_T31_release_id_is_stable_and_not_the_action_id():
    assert release_id(SECRET, "action:x") == release_id(SECRET, "action:x") != release_id(SECRET, "action:y")
    assert release_id(SECRET, "action:x") != release_id(b"other", "action:x")
    assert "action" not in release_id(SECRET, "action:x").removeprefix("rel:")


# ---------- 9.A10: computing the claims again ----------

def test_A10_true_claims_go_out():
    w = World()
    w.approve()
    [o] = w.executor().run("case:1")
    assert (o.done, o.attempts, o.flag) == ("executed", 1, None)
    [ex] = w.events("ActionExecuted")
    assert ex["payload"]["result"] == "done" and ex["payload"]["release_ref"] == release_id(SECRET, w.aid)
    assert w.state() == act.EFFECTIVE
    kind, rel = next(iter(w.receiver.effects.values()))
    assert kind == act.RESTRICTION and rel["account_ref"] == "acc:boss" and rel["restriction_code"] == RESTRICTION_CODE
    assert rel["until"] == ex["payload"]["expires_at"]
    assert w.checker.asked == [w.b.led.head()["ledger_offset"] - 1]        # asked at the ledger as it was then


def test_T16_a_claim_false_before_execution_sends_it_back():
    w = World()
    w.approve()
    w.b.pay("acc:p1", "acc:p2", 5_000)                                       # what made it false
    w.checker.until, w.checker.after = w.b.led.head()["ledger_offset"] - 1, FALSE
    [o] = w.executor().run("case:1")
    assert o.done == "back_to_pending" and w.receiver.calls == 0
    assert w.events("ActionExecuted") == []
    [rv] = w.events("EvidenceRevalidated")
    assert rv["payload"]["result"] == "flips" and rv["payload"]["ref"] == CLAIM and rv["payload"]["changed"]
    assert w.state() == act.PENDING                                         # approvals void: approve again
    assert w.life.life.actions[w.aid].approvals == set()
    w.checker.after = TRUE
    w.life.add_people("u:3", "u:4")
    w.approve(people=("u:3", "u:4"))                                       # one signature per person and action
    assert w.executor().run("case:1")[0].done == "executed"


def test_T17_the_cluster_cashes_out_after_approval_and_it_still_goes_out():
    w = World()
    w.approve()
    w.b.pay("acc:boss", "cash:atm", 2_000_000, rail="cash")                 # the boss's own transfer
    first = started(w, "acc:boss", "cash:atm")
    w.checker.until, w.checker.after = first["ledger_offset"] - 1, NE
    [o] = w.executor().run("case:1")
    assert (o.done, o.flag) == ("executed", "not_evaluable_own")
    names = [e["type"] for e in w.b.led.case_events("case:1")][-2:]
    assert names == ["ActionExecuted", "EvidenceRevalidated"]                # the flag, after the execution
    rv = w.events("EvidenceRevalidated")[0]["payload"]
    assert rv["result"] == NE and rv["cause_ref"] == first["id"]
    assert w.state() == act.EFFECTIVE
    w.life.revoke("u:1", w.aid)                                             # not evaluable is not a doubt (2.5)
    assert w.state() == act.EFFECTIVE


def test_A10_a_claim_made_false_by_the_cluster_itself_does_not_go_out():
    w = World()
    w.approve()
    w.b.pay("acc:boss", "cash:atm", 2_000_000, rail="cash")
    w.checker.until, w.checker.after = started(w, "acc:boss", "cash:atm")["ledger_offset"] - 1, FALSE
    assert w.executor().run("case:1")[0].done == "back_to_pending" and w.receiver.calls == 0
    assert w.events("EvidenceRevalidated")[0]["payload"]["result"] == "flips"


def test_T18_the_bank_reversing_the_cluster_s_own_transfer_is_the_bank_s():
    w = World()
    w.approve()
    t = w.b.pay("acc:boss", "cash:atm", 2_000_000, rail="cash")
    w.b.reverse(t, "cash:atm", "acc:boss", 2_000_000)
    rev = w.b.led.scan(type_="TransferReversed")[-1]
    w.checker.until, w.checker.after = rev["ledger_offset"] - 1, NE
    assert w.executor().run("case:1")[0].done == "back_to_pending"
    assert w.events("EvidenceRevalidated")[0]["payload"]["cause_ref"] == rev["id"]


def test_A10_a_trace_request_is_recorded_and_never_sent():
    w = World(kind="trace_request", target="inst:b", justification=())
    w.approve()
    assert w.executor().run("case:1") == [] and w.receiver.calls == 0
    assert w.events("ActionExecuted") == []


def test_T18_a_correction_by_the_bank_makes_it_not_evaluable_and_it_does_not_go_out():
    w = World()
    w.approve()
    t = started(w, "acc:p1", "acc:boss")["payload"]["transfer_id"]
    w.b.reverse(t, "acc:boss", "acc:p1", 1_000_001)                         # the bank corrects a payment
    w.checker.until, w.checker.after = w.b.led.head()["ledger_offset"] - 1, NE
    [o] = w.executor().run("case:1")
    assert o.done == "back_to_pending" and w.events("ActionExecuted") == []
    assert w.events("EvidenceRevalidated")[0]["payload"]["result"] == NE
    assert w.state() == act.PENDING


def test_T18_a_transfer_from_outside_the_cluster_is_not_the_cluster_s_own():
    w = World()
    w.approve()
    w.b.pay("acc:p1", "cash:atm", 70_000, rail="cash")
    w.checker.until, w.checker.after = started(w, "acc:p1", "cash:atm")["ledger_offset"] - 1, NE
    assert w.executor().run("case:1")[0].done == "back_to_pending"


def test_A10_the_cause_is_the_first_event_after_which_the_claim_fails():
    w = World()
    w.approve()
    lo = w.b.led.head()["ledger_offset"]
    tids = [w.b.pay("acc:p1", "acc:p2", 1_000 + i) for i in range(6)]
    hi = w.b.led.head()["ledger_offset"]
    ex = w.executor()
    for tid in tids:
        start = next(e for e in w.b.led.scan(type_="TransferInitiated") if e["payload"]["transfer_id"] == tid)
        w.checker.until, w.checker.after = start["ledger_offset"] - 1, FALSE
        first, last = ex._cause("case:1", {}, lo, hi)
        assert first == start["ledger_offset"] and w.b.led.scan(last, last)[0]["type"] == "PostingRecorded"
    assert set(w.checker.asked) <= set(ex._batch_ends(0, hi))                 # read at batch ends only (2.P2)
    w.checker.asked.clear()
    ex.run("case:1")
    assert w.events("EvidenceRevalidated")[0]["payload"]["cause_ref"] == start["id"]


def test_A10_a_claim_that_cannot_be_recomputed_stops_with_an_alarm():
    w = World()
    w.approve()
    ex = w.executor()
    ex._claims = lambda case_id: {}
    assert ex.run("case:1")[0].done == "system_fault"
    assert ex.alarms[0]["kind"] == "claim_not_recomputed" and w.events("ActionExecuted") == []


def test_A10_an_action_with_no_claim_goes_out():
    w = World(kind="contact_customer", target="party:boss", justification=())
    w.approve()
    assert w.executor().run("case:1")[0].done == "executed"


# ---------- 9.A11, 9.T19, 9.T20: retries ----------

def test_T19_the_receiver_fails_once_then_takes_it_one_effect():
    w = World(kind=act.WARNING, target="party:boss")
    w.receiver.fail = 1
    w.approve()
    [o] = w.executor().run("case:1")
    assert (o.done, o.attempts) == ("executed", 2)
    assert len(w.receiver.effects) == 1 and len(w.events("ActionExecuted")) == 1
    assert w.executor().run("case:1") == []                                 # in force: nothing to do again


def test_T20_five_failures_and_the_action_failed():
    w = World()
    w.receiver.fail = 5
    w.approve()
    [o] = w.executor().run("case:1")
    assert (o.done, o.attempts) == ("failed", 5) and w.receiver.effects == {}
    assert w.events("ActionExecuted")[0]["payload"]["result"] == "failed"
    assert w.state() == act.FAILED and not w.life.life.settled(w.b.clock.now_us())
    w.life.add_people("u:3")
    w.life.sign("u:3", w.aid, yes=False)                                    # a person rejects it: settled
    assert w.state() == act.REJECTED and w.life.life.settled(w.b.clock.now_us())


def test_A11_four_failures_then_it_goes_through():
    w = World()
    w.receiver.fail = 4
    w.approve()
    assert w.executor().run("case:1")[0].attempts == 5


# ---------- held while a report is drafted ----------

def test_R_a_held_warning_is_not_carried_out():
    w = World(kind="contact_customer", target="party:boss", sar=True)
    w.approve()
    [o] = w.executor().run("case:1")
    assert o.done == "held" and w.events("ActionExecuted") == [] and w.receiver.calls == 0


def test_R_a_restriction_is_not_held():
    w = World(sar=True)
    w.approve()
    assert [o.done for o in w.executor().run("case:1")] == ["executed"]


# ---------- section 2.5: taking a shield down ----------

def effective_warning(core=("boss",), target="party:boss"):
    w = World(kind=act.WARNING, target=target, core=core)
    w.approve()
    w.executor().run("case:1")
    assert w.state() == act.EFFECTIVE
    return w


def test_T39_one_person_cannot_take_down_a_warning_whose_claims_hold():
    w = effective_warning()
    w.life.revoke("u:1", w.aid)
    assert w.state() == act.EFFECTIVE
    w.life.revoke("u:2", w.aid)
    assert w.state() == act.REVOKED


def test_25_a_claim_now_false_lets_one_person_take_it_down():
    w = effective_warning()
    ex = w.executor()
    w.checker.until, w.checker.after = w.b.led.head()["ledger_offset"], FALSE
    w.b.pay("acc:p1", "acc:p2", 5_000)
    assert watch(ex, "case:1") == [w.aid]
    assert watch(ex, "case:1") == []                                        # written once
    w.life.revoke("u:1", w.aid)
    assert w.state() == act.REVOKED


def test_T40_the_target_left_the_cluster_one_person_and_the_check_says_low_at_once():
    w = effective_warning(core=("boss", "p0"), target="party:p0")
    api = RecipientCheck(w.b.led)
    assert api.level("acc:p0")["level"] == "high"
    m = {"ref": "party:p0", "c": "0.95", "tier": "core", "basis_families": ["identity"]}
    w.b.led.append([Submission("EntityResolutionRevised", {
        "resolved_entity_id": "ent:S", "previous_version": 1, "new_version": 2, "added_members": [],
        "removed_members": [m], "tier_changes": [], "reason_code": "split"}, w.b.now(), "inferred", confidence="0.9",
        derived_from=[w.b.led.scan(1, 1)[0]["id"]])], SYS)
    ex = w.executor()
    assert watch(ex, "case:1") == [w.aid]
    assert w.events("EvidenceRevalidated")[-1]["payload"]["ref"] == "party:p0"
    w.life.revoke("u:1", w.aid)
    assert w.state() == act.REVOKED
    assert api.level("acc:p0")["level"] == "low"


def test_25_left_in_force_past_revoke_sla_raises_an_alarm():
    w = effective_warning()
    ex = w.executor()
    w.checker.until, w.checker.after = w.b.led.head()["ledger_offset"], FALSE
    w.b.pay("acc:p1", "acc:p2", 5_000)
    watch(ex, "case:1")
    w.b.clock.advance(seconds=23 * 3600)
    watch(ex, "case:1")
    assert ex.alarms == []
    w.b.clock.advance(seconds=3600)
    watch(ex, "case:1")
    assert ex.alarms == [{"kind": "revoke_sla", "case_id": "case:1", "action_id": w.aid}]


def test_25_a_shield_whose_claims_hold_stays_without_a_proposal():
    w = effective_warning()
    assert watch(w.executor(), "case:1") == []
    assert w.events("EvidenceRevalidated") == []


# ---------- 9.R5, 9.T30 ----------

def test_T30_the_check_is_the_same_before_and_while_a_warning_is_held(monkeypatch):
    w = World(kind=act.WARNING, target="party:boss", sar=True)
    api = RecipientCheck(w.b.led)
    calls = []
    life = w.b.led.life
    monkeypatch.setattr(w.b.led, "life", lambda c: calls.append(c) or life(c))
    held = api.level("acc:boss"), len(calls)                                # a warning waits behind the report
    w.life.sign("u:1", "action:sar", yes=False)
    calls.clear()
    free = api.level("acc:boss"), len(calls)                                # the report is gone; nothing in force
    assert held == free and held[0] == {"account": "acc:boss", "level": "low"}
    assert api.level("acc:p1") == {"account": "acc:p1", "level": "low"}


def test_R5_only_a_warning_in_force_raises_the_level():
    w = effective_warning()
    api = RecipientCheck(w.b.led)
    assert api.level("acc:boss")["level"] == "high" and api.level("party:boss")["level"] == "high"
    assert api.level("acc:p1")["level"] == "low"
    w.b.clock.advance(seconds=31 * 86_400)                                   # expired
    assert api.level("acc:boss")["level"] == "low"
