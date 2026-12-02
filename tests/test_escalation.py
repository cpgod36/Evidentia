"""Part 9 section 2.6: the 48-hour escalation while a report is drafted (9.R1-R3, 9.T27-T29), and section 2.5:
a shield left in force past revoke_sla."""

from __future__ import annotations

from dataclasses import replace

import pytest

from evidentia import actions as act
from evidentia.coordinator import Coordinator
from evidentia.drafting import Drafter
from evidentia.ledger import WriteRejected
from evidentia.people import Staff

from .bank import SYS
from .lifekit import AGENT, human
from .test_dossier import Case
from .test_drafting import AGENT_RUN, GOOD

BAD = replace(GOOD, harmed=0)                      # section 2.4 fails: no warning
HOUR = 3600


class Facts:
    def __init__(self, value):
        self.value = value

    def __call__(self, *a, **k):
        return self.value


class Esc:
    """A case under review whose dossier calls for a report: the core drafts it at hour 0 and the fence is on."""

    def __init__(self, warn=False):
        self.facts = Facts(BAD)                     # section 2.4 false at first: the dossier drafts no warning
        self.c = Case(**AGENT_RUN)
        self.L, self.b = self.c.life, self.c.b
        self.L.co.drafter = Drafter(self.c.tb, facts=self.facts)
        self.L.co.staff = [Staff(f"u:{i}") for i in range(1, 9)]          # enough people for every draw
        self.L.co.pool = sorted(s.id for s in self.L.co.staff)
        assert self.L.tick()[:1] == ["draft"]
        self.sar = self.of(act.SAR)[0]
        if warn:
            self.facts.value = GOOD                 # and true by hour 48
        self.t0 = self.b.clock.now_us()

    def at(self, hours):
        """Move the clock to `hours` after the first report and let the coordinator act."""
        self.b.clock.advance(us=self.t0 + int(hours * HOUR * 1_000_000) - self.b.clock.now_us())
        return self.L.tick()

    def requested(self):
        return [e for e in self.b.led.case_events("case:1") if e["type"] == "ActionRequested"]

    def of(self, kind):
        return [e["payload"]["action_id"] for e in self.requested() if e["payload"]["action_kind"] == kind]

    def session(self):
        return sorted(aid for aid, a in self.L.life.actions.items() if a.session)

    def state(self, aid):
        return self.L.life.action_state(aid, self.b.clock.now_us())

    def esc(self, pair):
        return {"trigger": "sar_48h", "reason_code": "r:hold", "reason_text": "x", "paired_action_id": pair}

    def drawn(self, before):
        return sorted(self.L.life.assignees - before)


def rejected(code, fn, *a, **k):
    with pytest.raises(WriteRejected) as e:
        fn(*a, **k)
    assert e.value.code == code, e.value


# ---------- 9.R1, 9.R2 ----------

def test_R2_nothing_before_hour_48():
    e = Esc()
    assert "escalation" not in e.at(47.99)
    assert e.session() == []


def test_R2_at_hour_48_a_restriction_and_a_warning_in_one_batch_and_two_people_drawn():
    e = Esc(warn=True)
    assert e.of(act.WARNING) == []                       # the warning needs section 2.4; it was false at first
    before = set(e.L.life.assignees)
    assert e.at(48)[:1] == ["escalation"]
    assert e.L.life.history[-1]["step"] == "U6"
    r, w = "action:case:1:esc1:account_restriction:acc:boss", "action:case:1:esc1:user_warning:party:boss"
    assert e.session() == [r, w]
    evs = [x for x in e.requested() if x["payload"]["action_id"] in (r, w)]
    assert evs[0]["recorded_at"] == evs[1]["recorded_at"]                  # one batch: decided together
    assert {x["payload"]["produced_by"] for x in evs} == {"rule_fallback"}
    assert evs[0]["payload"]["justification"] == evs[1]["payload"]["justification"] != []
    assert len(e.drawn(before)) == 2                                        # two people drawn at random


def test_R2_without_section_24_only_the_restriction():
    e = Esc()
    e.at(48)
    assert e.session() == ["action:case:1:esc1:account_restriction:acc:boss"]


def test_R2_nothing_when_the_fence_is_off():
    e = Esc()
    u = min(e.L.life.assignees)
    e.L.sign(u, e.sar)
    e.L.file(u, e.sar)                                                     # 9.R4: the report went out
    assert "escalation" not in e.at(48) and e.session() == []


def test_R2_a_coordinator_that_forgot_everything_does_not_draft_twice():
    e = Esc()
    e.at(48)
    again = Coordinator(e.b.led, pool=["u:1", "u:2", "u:3", "u:4"], drafter=Drafter(e.c.tb, facts=e.facts))
    again.tick("case:1")
    assert e.session() == ["action:case:1:esc1:account_restriction:acc:boss"]


def test_R2_a_target_already_restricted_is_not_drafted_again():
    e = Esc()
    d, _ = e.L.life.dossier
    e.L.put("ActionRequested", {"action_id": "act:r", "case_id": "case:1", "dossier_id": d,
                                "action_kind": act.RESTRICTION, "target_ref": "acc:boss", "justification": [],
                                "approvals_required": "2", "produced_by": "rule_fallback"}, SYS)
    assert "escalation" not in e.at(48) and e.session() == []


# ---------- 9.T29 ----------

def test_T29_decided_only_with_escalation():
    e = Esc(warn=True)
    before = set(e.L.life.assignees)
    e.at(48)
    r, w = e.session()
    a, b = e.drawn(before)
    rejected("W11", e.L.sign, a, r)                                        # approval without escalation
    rejected("W11", e.L.sign, a, w, yes=False)                             # rejection without escalation
    rejected("W11", e.L.sign, a, r, escalation=e.esc(e.sar))               # paired with the report: not a shield
    for u in (a, b):
        e.L.sign(u, r, escalation=e.esc(w))
        e.L.sign(u, w, escalation=e.esc(r))
    assert e.state(r) == e.state(w) == act.APPROVED
    e.L.execute(w)                                                         # escalated: it goes out during the hold
    assert e.L.life.fence(e.b.clock.now_us())                              # the fence does not open by itself


def test_T29_before_hour_48_a_restriction_is_decided_without_escalation():
    e = Esc()
    d, _ = e.L.life.dossier
    e.L.put("ActionRequested", {"action_id": "act:r", "case_id": "case:1", "dossier_id": d,
                                "action_kind": act.RESTRICTION, "target_ref": "acc:boss", "justification": [],
                                "approvals_required": "2", "produced_by": "rule_fallback"}, SYS)
    e.at(10)
    e.L.sign(min(e.L.life.assignees), "act:r")
    assert not e.L.life.actions["act:r"].session


# ---------- 9.R3 ----------

def reject_round(e, drawn):
    for aid in e.session():
        if e.state(aid) == act.PENDING:
            for u in drawn[:act.reject_need(e.L.life.actions[aid].kind, e.L.life.verdicts)]:
                e.L.sign(u, aid, yes=False, escalation=e.esc(aid))


def test_R3_both_rejected_the_next_round_48_hours_later():
    e = Esc(warn=True)
    before = set(e.L.life.assignees)
    e.at(48)
    drawn = e.drawn(before)
    e.at(50)
    reject_round(e, drawn)
    assert all(e.state(aid) == act.REJECTED for aid in e.session())
    assert "escalation" not in e.at(50 + 47.99)
    assert "escalation" in e.at(50 + 48)
    assert [aid for aid in e.session() if ":esc2:" in aid] == [
        "action:case:1:esc2:account_restriction:acc:boss", "action:case:1:esc2:user_warning:party:boss"]


def test_R3_one_approved_and_no_new_round():
    e = Esc(warn=True)
    before = set(e.L.life.assignees)
    e.at(48)
    a, b = e.drawn(before)
    r, w = e.session()
    for u in (a, b):
        e.L.sign(u, r, escalation=e.esc(w))
        e.L.sign(u, w, yes=False, escalation=e.esc(r))
    assert e.state(w) == act.REJECTED and e.state(r) == act.APPROVED
    e.at(200)
    assert len(e.session()) == 2


def test_R3_one_still_undecided_and_no_new_round():
    e = Esc()
    e.at(48)
    e.at(200)
    assert len(e.session()) == 1


# ---------- 9.T28, 9.T27: the clock runs from the first report ----------

def test_T28_rejected_and_proposed_again_at_hour_47_escalates_at_hour_48():
    e = Esc()
    e.at(1)
    e.L.add_people("u:7", "u:8")
    a, b = "u:7", "u:8"
    for u in (a, b):                                                       # two people: the verdict is suspicious
        e.L.sign(u, e.sar, yes=False)
    assert not e.L.life.fence(e.b.clock.now_us())
    e.at(47)
    e.L.request("act:s2", act.SAR, who=a)                                  # proposed again
    assert "escalation" not in e.at(47.99)
    assert "escalation" in e.at(48)


def new_version(e, how, rnd=1):
    """Back to investigation (more asked for, or evidence changed), then a new dossier under review."""
    L = e.L
    if how == "more":
        u = min(L.life.assignees)
        L.review(u, "more_requested")
        L.put("CaseBudgetGranted", {"case_id": L.case, "granted_by": u, "round": rnd,
                                    "budget_delta": {"tool_calls": 10, "tokens": 10_000, "deadline": L.now(0.5)}},
              human(u))
    else:
        L.revalidated()
    assert L.tick()[0] in ("U1", "U2")
    L.hypothesis(new=True)
    L.submit()
    L.tick()
    L.challenge("pass")
    v = L.dossier_version() + 1
    p = L.dossier_payload(v, "run", "agent") | AGENT_RUN | {
        "dossier_offset": e.b.led.head()["ledger_offset"], "cluster_ref": "ent:S@1", "draft_action_ids": []}
    L.put("DossierSubmitted", p, AGENT)
    for _ in range(3):
        L.tick()
    assert L.status == "under_review", L.status


def test_T27_three_new_dossiers_in_48_hours_escalate_at_hour_48():
    e = Esc()
    for hours, how, rnd in ((10, "more", 1), (25, "more", 2), (40, "evidence", 0)):
        e.at(hours)
        new_version(e, how, rnd)
    sars = e.of(act.SAR)
    assert len(sars) == 4 and e.L.life.first_sar_at == e.t0                # a report per version, one clock
    assert "escalation" not in e.at(47.99)
    assert "escalation" in e.at(48)
    [r] = e.session()
    assert e.L.life.actions[r].dossier == e.L.life.dossier                 # on the latest dossier


def test_R3_a_round_replaced_by_a_new_dossier_starts_again_at_once():
    e = Esc()
    e.at(48)
    [r1] = e.session()
    new_version(e, "more", 1)
    assert e.state(r1) == act.SUPERSEDED
    assert "action:case:1:esc2:account_restriction:acc:boss" in e.session()


# ---------- section 2.5: revoke_sla ----------

def doubted_shield(monkeypatch):
    """A restriction in force whose target left the cluster; the case stays under review. The challenge ran, so
    one person may clear it and nobody else is drawn for the disposition (7 section 6)."""
    c = Case(challenge_status="run")
    L = c.life
    monkeypatch.setattr(L.co, "_revisit", lambda *a, **k: None)
    d, _ = L.life.dossier
    L.put("ActionRequested", {"action_id": "act:r", "case_id": "case:1", "dossier_id": d,
                              "action_kind": act.RESTRICTION, "target_ref": "acc:boss", "justification": [],
                              "approvals_required": "2", "produced_by": "rule_fallback"}, SYS)
    L.add_people("u:2" if "u:2" not in L.life.assignees else "u:3")
    for u in sorted(L.life.assignees)[:2]:
        L.sign(u, "act:r")
    L.execute("act:r")
    L.put("EvidenceRevalidated", {"ref": "acc:boss", "case_id": "case:1", "cause_ref": L.root, "result": "flips",
                                  "changed": True}, SYS)
    return c


def test_25_past_revoke_sla_an_alarm_and_one_more_person_once(monkeypatch):
    c = doubted_shield(monkeypatch)
    L = c.life
    t = L.life.actions["act:r"].doubted_at
    c.b.clock.advance(us=t + 24 * HOUR * 1_000_000 - 1 - c.b.clock.now_us())
    assert L.tick() == [] and L.co.alarms == []
    before = set(L.life.assignees)
    c.b.clock.advance(us=1)
    assert L.tick() == ["U6"]
    assert L.co.alarms == [{"kind": "revoke_sla", "case_id": "case:1", "action_id": "act:r"}]
    assert len(L.life.assignees - before) == 1
    assert L.tick() == [] and len(L.co.alarms) == 1                        # once
    again = Coordinator(c.b.led, pool=["u:1", "u:2", "u:3", "u:4"])
    monkeypatch.setattr(again, "_revisit", lambda *a, **k: None)
    again.tick("case:1")
    assert len(L.life.assignees - before) == 1                              # no second draw after a restart


def test_25_taken_down_in_time_and_no_alarm(monkeypatch):
    c = doubted_shield(monkeypatch)
    L = c.life
    L.revoke(min(L.life.assignees), "act:r")                               # one person is enough now
    c.b.clock.advance(seconds=48 * HOUR)
    assert L.tick() == [] and L.co.alarms == []


def test_25_the_alarm_also_while_the_case_is_back_in_investigation(monkeypatch):
    c = doubted_shield(monkeypatch)
    L = c.life
    monkeypatch.undo()
    assert L.tick()[0] == "U2"                                             # the changed evidence is looked at again
    c.b.clock.advance(seconds=24 * HOUR)
    L.tick()
    assert {"kind": "revoke_sla", "case_id": "case:1", "action_id": "act:r"} in L.co.alarms


# ---------- what counts as a round ----------

def put_request(e, aid, kind, who=SYS, produced_by="rule_fallback", target="acc:boss"):
    d, _ = e.L.life.dossier
    e.L.put("ActionRequested", {"action_id": aid, "case_id": "case:1", "dossier_id": d, "action_kind": kind,
                                "target_ref": target, "justification": [], "produced_by": produced_by,
                                "approvals_required": str(act.POLICY.approvals(kind))}, who)


def test_R2_only_the_core_s_shield_drafts_in_the_session_make_a_round():
    e = Esc()
    e.at(50)
    u = min(e.L.life.assignees)
    put_request(e, "act:h", act.WARNING, who=human(u), produced_by="human", target="party:boss")
    put_request(e, "act:c", "contact_customer", target="party:boss")
    assert not e.L.life.actions["act:h"].session and not e.L.life.actions["act:c"].session
    assert e.session() == ["action:case:1:esc1:account_restriction:acc:boss"]


def test_R3_the_48_hours_run_from_the_last_rejection():
    e = Esc(warn=True)
    before = set(e.L.life.assignees)
    e.at(48)
    a, b = e.drawn(before)
    r, w = e.session()
    e.at(50)
    e.L.sign(a, r, yes=False, escalation=e.esc(w))
    e.L.sign(a, w, yes=False, escalation=e.esc(r))
    e.at(60)
    e.L.sign(b, w, yes=False, escalation=e.esc(r))                        # the round ends at hour 60
    assert "escalation" not in e.at(98)
    assert "escalation" not in e.at(107.99)
    assert "escalation" in e.at(108)


def test_A5_a_member_below_the_threshold_gets_no_escalation_draft(monkeypatch):
    from fractions import Fraction

    from evidentia import drafting
    e = Esc(warn=True)
    monkeypatch.setattr(drafting.DraftPolicy, "of", classmethod(lambda cls, v: cls(member_threshold=Fraction(96, 100))))
    assert "escalation" not in e.at(48) and e.session() == []


def test_A6_a_restriction_already_in_force_is_not_drafted_again():
    e = Esc()
    put_request(e, "act:r", act.RESTRICTION)
    e.at(10)
    e.L.add_people("u:7", "u:8")
    for u in ("u:7", "u:8"):
        e.L.sign(u, "act:r")                                               # a restriction is not held (2.6)
    e.L.execute("act:r")
    assert e.state("act:r") == act.EFFECTIVE
    assert "escalation" not in e.at(48) and e.session() == []
