"""Part 9 section 4.3: after a case closes, and a report already filed (9.T38, 9.T42)."""

from __future__ import annotations

import pytest

from evidentia import actions as act
from evidentia.claims import FALSE
from evidentia.execution import RecipientCheck, watch
from evidentia.ledger import WriteRejected

from .lifekit import AGENT, Life
from .test_drafting import UNCLASSIFIED, drafted, requested
from .test_execution import World

DAY = 86_400


def rejected(code, fn, *a, **k):
    with pytest.raises(WriteRejected) as e:
        fn(*a, **k)
    assert e.value.code == code, e.value


# ---------- 9.T38 ----------

def test_T38_data_changes_after_a_report_was_filed_the_new_dossier_follows_it_up():
    c = drafted(agent_verdict=UNCLASSIFIED, c1_verdict=UNCLASSIFIED)
    L = c.life
    [sar] = [p["action_id"] for p in requested(c)]
    u = min(L.life.assignees)
    L.sign(u, sar)
    L.file(u, sar)
    c.b.pay("acc:p1", "acc:boss", 5_000)                                   # the data changes
    L.revalidated()
    assert L.tick()[0] == "U2"
    L.hypothesis(new=True)
    L.submit()
    L.tick()
    L.challenge("pass")
    p = L.dossier_payload(2, "run", "agent") | {
        "agent_verdict": UNCLASSIFIED, "c1_verdict": UNCLASSIFIED, "dossier_offset": c.b.led.head()["ledger_offset"],
        "cluster_ref": "ent:S@1", "draft_action_ids": [], "flags": []}
    rejected("W11", L.put, "DossierSubmitted", p, AGENT)                   # it must say a report went out
    L.put("DossierSubmitted", p | {"flags": ["report_followup"]}, AGENT)
    for _ in range(3):
        L.tick()
    assert L.status == "under_review" and L.life.dossier[1] == 2
    assert [q["action_kind"] for q in requested(c)] == [act.SAR]           # no new report drafted
    rejected("W12", L.request, "act:s2", act.SAR, who=max(L.life.assignees))   # nor proposed by a person


# ---------- 9.T42 ----------

def test_T42_a_cleared_case_past_its_retention_cannot_be_read_again():
    L = Life()
    L.to_review()
    L.decide(min(L.life.assignees), "not_suspicious")
    assert L.tick() == ["U4", "U5"]
    closed = L.b.led.scan(type_="CaseClosed")[-1]
    assert closed["payload"]["sealed"] is True
    assert L.b.led.life("case:1").status == "closed"
    L.b.clock.advance(seconds=364 * DAY)
    assert L.b.led.destroy_expired() == []
    L.b.clock.advance(seconds=2 * DAY)
    assert "case:case:1" in L.b.led.destroy_expired()
    assert L.b.led.life("case:1") is None                                  # nothing of it opens any more
    left = [e for e in L.b.led.scan(type_="CaseClosed") if e["id"] == closed["id"]]
    assert len(left) == 1 and left[0].get("locked") and "payload" not in left[0]   # only that it was there


# ---------- section 4.3: a shield outlives its case, and can still be taken down ----------

def test_43_after_closing_the_data_changes_and_one_person_takes_the_shield_down():
    w = World(kind=act.WARNING, target="party:boss")
    w.approve()
    ex = w.executor()
    assert ex.run("case:1")[0].done == "executed"
    L = w.life
    L.decide(min(L.life.assignees), "monitor", until_days=3)
    assert L.tick() == ["U3"]
    w.b.clock.advance(seconds=4 * DAY)
    assert L.tick() == ["M2"]
    assert L.status == "closed" and w.state() == act.EFFECTIVE              # in force until it expires
    w.checker.until, w.checker.after = w.b.led.head()["ledger_offset"], FALSE
    w.b.pay("acc:p1", "acc:p2", 5_000)                                     # the data changes after closing
    api = RecipientCheck(w.b.led)
    assert api.level("acc:boss")["level"] == "high"
    assert watch(ex, "case:1") == [w.aid]
    L.revoke(min(L.life.assignees), w.aid)
    assert w.state() == act.REVOKED and L.status == "closed"               # not reopened
    assert L.tick() == []
    assert api.level("acc:boss")["level"] == "low"
