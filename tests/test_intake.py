"""The signal without the people who raised a trigger, and a staff request (part 7 sections 1 and 2.1)."""

import pytest

from evidentia.coordinator import Coordinator
from evidentia.detect import Detection
from evidentia.intake import (
    RECEIPT,
    Intake,
    IntakePolicy,
    alerts_on,
    basis_commitment,
    fires_again,
    has_signal,
    linked_parties,
)
from evidentia.ledger import Identity, Submission, WriteRejected
from evidentia.network import recorded_clusters
from evidentia.params import Params
from evidentia.people import Staff, order
from evidentia.world import World

from .bank import SYS, Bank
from .casekit import open_case, record_cluster
from .test_detect import S, activate, anomaly_rules, blank

SEED = b"period-seed"
DAY_US = 86_400_000_000
APPROVERS = [f"u:a{i}" for i in range(1, 7)]


def staff(requesters=(("u:req", ()),), approvers=APPROVERS):
    return ([Staff(u, roles=frozenset({"requester"}), accounts=acc) for u, acc in requesters]
            + [Staff(u, roles=frozenset({"approver"}), accounts=()) for u in approvers])


def setup(b, people, **kw):
    co = Coordinator(b.led, staff=people, seed_key=SEED)
    it = Intake(co, **kw)
    b.led.gates["InvestigationRequested"] = it.request_gate
    b.led.gates["InvestigationDecided"] = it.decision_gate
    return co, it


def req(b, rid, who, cluster, nonce=b"n", basis=b"basis"):
    ver = recorded_clusters(b.led, b.led.head()["ledger_offset"])[cluster].version
    return {"request_id": rid, "requested_by": who, "basis_kind": "suspicious_behavior",
            "basis_commitment": basis_commitment(basis, nonce), "subject_refs": [f"{cluster}@{ver}"],
            "scope": {"accounts": ["acc:hub"], "institutions": ["inst:a"], "window": {"from": b.now(), "to": b.now()}},
            "key_ref": f"key:{rid}", "retention_until": b.now()}


def ask(b, it, rid, who, cluster, **kw):
    return it.ask(req(b, rid, who, cluster, **kw), Identity("human", who, who), b.now())


def decide(b, it, rid, outcome="approved", who=None):
    got = it.assignment(rid)
    person, proof, chk = got
    who = who or person
    p = {"decision_for": [rid], "outcome": outcome, "decided_by": who, "draw_proof": proof, "conflict_check_ref": chk}
    b.led.append([Submission("InvestigationDecided", p, b.now(), "attested")], Identity("human", who, who))


def fan_in(linked=20, strangers=20):
    """A hub paid by `strangers` unrelated people and by `linked` people who each share a device with the
    requester (four to a device, under shared_id_max). The a2 fan-in detector fires on the hub's cluster."""
    r = blank()
    b = r.b
    for i in range(220):
        b.people(f"p{i}")
    b.people("hub", "req", *[f"s{i}" for i in range(linked)])
    for j in range(0, linked, 4):
        b.device(f"dev:{j}", "req", *[f"s{i}" for i in range(j, min(j + 4, linked))])
    for i in range(220):
        b.pay(f"acc:p{i}", f"acc:p{(i + 1) % 220}", S)
    for i in range(strangers):
        b.pay(f"acc:p{i}", "acc:hub", S)
    for i in range(linked):
        b.pay(f"acc:s{i}", "acc:hub", S)
    b.days(1)
    b.people("after")
    activate(b, anomaly_rules("core.a2_nhieu_vao_mot"))
    alerts = Detection(b.led).run(b.now())
    assert [a.detector_id for a in alerts] == ["core.a2_nhieu_vao_mot"]
    return b, alerts[0].cluster


# ---------- section 1 ----------

@pytest.fixture(scope="module")
def hub():
    return fan_in()


def test_7_T1_a_fan_in_made_by_the_requesters_own_links_is_no_signal(hub):
    b, k = hub
    now = b.clock.now_us()
    w = World(b.led)
    assert has_signal(b.led, k, now, frozenset())
    _co, it = setup(b, staff(requesters=(("u:req", ("acc:req",)),)))
    drop = it.requester_drop({"payload": {"requested_by": "u:req"}})
    assert {f"acc:s{i}" for i in range(20)} | {"acc:req"} <= drop
    assert not has_signal(b.led, k, now, drop)
    assert has_signal(b.led, k, now, frozenset({"acc:req"}))         # the links are what matter, not the person
    assert w.accounts_of("party:hub")[0] not in drop


def test_7_S2_nothing_declared_leaves_out_only_the_requester(hub):
    b, _ = hub
    _co, it = setup(b, staff(requesters=(("u:req", ()), ("u:x", None))))
    assert it.requester_drop({"payload": {"requested_by": "u:req"}}) == frozenset()
    assert it.requester_drop({"payload": {"requested_by": "u:x"}}) == frozenset()


def test_section_1_only_alerts_on_the_cluster_count(hub):
    b, k = hub
    now = b.clock.now_us()
    assert len(alerts_on(b.led, k, now, 90)) == 1
    assert alerts_on(b.led, "ent:other", now, 90) == []


def test_section_1_a_unit_on_the_same_recorded_entity_core_or_extended_is_linked():
    b = small()
    b.people("me", "twin", "far")
    ms = [{"ref": "party:me", "c": "0.95", "tier": "core", "basis_families": ["identity"]},
          {"ref": "party:twin", "c": "0.8", "tier": "extended", "basis_families": ["identity"]},
          {"ref": "party:far", "c": "0.5", "tier": "reference", "basis_families": ["identity"]}]
    b.led.append([Submission("EntityResolved", {"resolved_entity_id": "ent:R", "version": 1, "members": ms,
                                                "confidence": "0.95"}, b.now(), "inferred", confidence="0.95",
                             derived_from=[b.led.scan(1, 1)[0]["id"]])], SYS)
    w = World(b.led)
    assert linked_parties(w, {"party:me"}, b.led, w.offset, Params()) == {"party:me", "party:twin"}
    assert linked_parties(w, {"party:boss"}, b.led, w.offset, Params()) == {"party:boss"}


def test_section_1_only_alerts_in_the_signal_window_count(hub):
    b, k = hub
    now = b.clock.now_us()
    assert has_signal(b.led, k, now + 89 * DAY_US, frozenset(), days=90)
    assert not has_signal(b.led, k, now + 91 * DAY_US, frozenset(), days=90)
    assert not has_signal(b.led, "ent:other", now, frozenset())


def test_section_1_the_same_detector_version_must_fire_again(hub):
    """An alert names the version that raised it; the version in force at its offset is the one run again."""
    b, k = hub
    e = b.led.scan(1, None, "AlertRaised")[-1]
    assert fires_again(b.led, e, k, frozenset())
    v9 = dict(e, payload=dict(e["payload"], detector_version=9))
    assert not fires_again(b.led, v9, k, frozenset())
    other = dict(e, payload=dict(e["payload"], detector_id="core.a3_mot_ra_nhieu"))
    assert not fires_again(b.led, other, k, frozenset())


# ---------- section 2.1: the whole request ----------

def test_7_T1_an_approved_request_with_only_self_made_signal_opens_sealed():
    b, k = fan_in()
    co, it = setup(b, staff(requesters=(("u:req", ("acc:req",)),)))
    assert ask(b, it, "req:1", "u:req", k) == RECEIPT
    assert it.tick("req:1") == "drawn"
    decide(b, it, "req:1")
    assert it.tick("req:1") == "sealed"
    opened = b.led.scan(1, None, "CaseOpened")[-1]["payload"]
    assert opened["trigger_kind"] == "human_request" and opened["read_mode"] == "sealed"
    assert co.life(opened["case_id"]).status == "sealed_scoring"


def test_2_1_an_approved_request_on_a_cluster_with_its_own_signal_opens_open():
    b, k = fan_in()
    _co, it = setup(b, staff(requesters=(("u:req", ()),)))
    ask(b, it, "req:1", "u:req", k)
    it.tick("req:1")
    decide(b, it, "req:1")
    assert it.tick("req:1") == "open"
    opened = b.led.scan(1, None, "CaseOpened")[-1]
    assert opened["payload"]["read_mode"] == "open"
    assert opened["payload"]["trigger_ref"] == b.led.scan(1, None, "InvestigationDecided")[-1]["id"]
    assert it.tick("req:1") is None                                    # the case is opened once


def small():
    b = Bank()
    b.people("boss", "hub")
    record_cluster(b, ["boss"])
    return b


def test_2_1_approved_on_a_cluster_with_an_open_case_opens_nothing():
    b = small()
    open_case(b, "case:x", ["acc:boss"], b.now(), b.now())
    _co, it = setup(b, staff())
    ask(b, it, "req:1", "u:req", "ent:S")
    it.tick("req:1")
    decide(b, it, "req:1")
    n = len(b.led.scan(1, None, "CaseOpened"))
    assert it.tick("req:1") == "busy"
    assert len(b.led.scan(1, None, "CaseOpened")) == n
    assert it.tick("req:1") is None


def test_7_T2_the_requester_gets_the_same_line_at_once_in_all_four_cases():
    seen = []
    for case in ("open_case", "no_case", "declined", "expired"):
        b = small()
        if case == "open_case":
            open_case(b, "case:x", ["acc:boss"], b.now(), b.now())
        _co, it = setup(b, staff())
        seen.append(ask(b, it, "req:1", "u:req", "ent:S"))
        assert not b.led.scan(1, None, "InvestigationDecided")          # given back before anything is decided
        it.tick("req:1")
        if case == "declined":
            decide(b, it, "req:1", "declined")
        if case == "expired":
            b.days(8)
            assert it.tick("req:1") == "expired"
    assert seen == [RECEIPT] * 4


def test_2_1_no_decision_in_seven_days_expires():
    b = small()
    _co, it = setup(b, staff())
    ask(b, it, "req:1", "u:req", "ent:S")
    it.tick("req:1")
    b.days(6)
    b.clock.advance(seconds=3600)
    assert it.tick("req:1") is None
    b.days(1)
    assert it.tick("req:1") == "expired"
    d = b.led.scan(1, None, "InvestigationDecided")[-1]
    assert d["payload"]["outcome"] == "expired" and d["actor"]["kind"] == "coordinator"
    assert it.tick("req:1") is None


def test_2_1_both_the_requester_and_the_approver_are_checked():
    b = small()
    _co, it = setup(b, staff())
    ask(b, it, "req:1", "u:req", "ent:S")
    it.tick("req:1")
    checked = [c["checked_refs"][0] for c in it.checks("req:1")]
    assert checked[0] == "u:req" and it.drawn("req:1") in checked[1:]
    assert all(c["purpose"] == "approve" and c.get("request_id") == "req:1" for c in it.checks("req:1"))


def test_7_T3_people_taking_turns_on_a_cluster_get_the_next_approver_in_the_old_order():
    b = small()
    reqs = (("u:r1", ()), ("u:r2", ()), ("u:r3", ()))
    _co, it = setup(b, staff(requesters=reqs))
    ranked = order(SEED, "approve_request", "ent:S", APPROVERS)
    got = []
    for i, (who, _) in enumerate(reqs, 1):
        ask(b, it, f"req:{i}", who, "ent:S")
        it.tick(f"req:{i}")
        got.append(it.drawn(f"req:{i}"))
        decide(b, it, f"req:{i}", "declined")
        b.days(1)
    assert got == ranked[:3]


def test_7_Q9_the_old_order_is_kept_for_ninety_days_only():
    b = small()
    _co, it = setup(b, staff(requesters=(("u:r1", ()), ("u:r2", ()))))
    ranked = order(SEED, "approve_request", "ent:S", APPROVERS)
    ask(b, it, "req:1", "u:r1", "ent:S")
    it.tick("req:1")
    decide(b, it, "req:1", "declined")
    b.days(91)
    ask(b, it, "req:2", "u:r2", "ent:S")
    it.tick("req:2")
    assert it.drawn("req:2") == ranked[0]


def test_2_1_the_order_follows_the_cluster_not_the_request():
    """Who was drawn on one cluster is not skipped on another: the two clusters below start with the same person."""
    b = small()
    b.people("other")
    first = order(SEED, "approve_request", "ent:S", APPROVERS)[0]
    o = next(f"ent:O{i}" for i in range(100) if order(SEED, "approve_request", f"ent:O{i}", APPROVERS)[0] == first)
    record_cluster(b, ["other"], cid=o)
    _co, it = setup(b, staff(requesters=(("u:r1", ()), ("u:r2", ()))))
    ask(b, it, "req:1", "u:r1", "ent:S")
    it.tick("req:1")
    ask(b, it, "req:2", "u:r2", o)
    it.tick("req:2")
    assert it.drawn("req:1") == it.drawn("req:2") == first


def test_2_1_a_linked_approver_is_skipped_and_the_check_is_written():
    b = small()
    b.people("fan")
    b.pay("acc:fan", "acc:boss", S)
    ranked = order(SEED, "approve_request", "ent:S", APPROVERS)
    people = staff(approvers=[]) + [Staff(u, roles=frozenset({"approver"}), accounts=("acc:fan",) if u == ranked[0] else ())
                                    for u in APPROVERS]
    _co, it = setup(b, people)
    ask(b, it, "req:1", "u:req", "ent:S")
    it.tick("req:1")
    assert it.drawn("req:1") == ranked[1]
    res = {c["checked_refs"][0]: c["result"] for c in it.checks("req:1")}
    assert res[ranked[0]] == "linked"
    _, proof, _ = it.assignment("req:1")
    assert proof["excluded"] == [ranked[0]] and proof["index"] == 1


def test_7_Q8_a_requester_who_is_also_an_approver_is_never_drawn_on_the_cluster():
    b = small()
    ranked = order(SEED, "approve_request", "ent:S", APPROVERS)
    both = [Staff(u, roles=frozenset({"approver", "requester"}), accounts=()) for u in APPROVERS]
    _co, it = setup(b, both)
    ask(b, it, "req:1", ranked[0], "ent:S")
    it.tick("req:1")
    assert it.drawn("req:1") == ranked[1]
    decide(b, it, "req:1", "declined")
    b.days(100)                                    # the old order is gone, the 180 days are not
    ask(b, it, "req:2", ranked[2], "ent:S")
    it.tick("req:2")
    assert it.drawn("req:2") == ranked[1]


def test_7_T31_for_a_request_one_eligible_approver_waits_with_an_alarm():
    b = small()
    co, it = setup(b, staff(approvers=["u:a1"]))
    ask(b, it, "req:1", "u:req", "ent:S")
    assert it.tick("req:1") is None
    assert it.drawn("req:1") is None
    assert {"kind": "approver_pool_too_small", "request_id": "req:1"} in co.alarms


# ---------- the gates ----------

def test_2_1_three_requests_a_month():
    b = small()
    for x in ("c1", "c2", "c3", "c4"):
        b.people(x)
        record_cluster(b, [x], cid=f"ent:{x}")
    _co, it = setup(b, staff())
    for i, x in enumerate(("c1", "c2", "c3"), 1):
        ask(b, it, f"req:{i}", "u:req", f"ent:{x}")
    with pytest.raises(WriteRejected, match="3 requests a month"):
        ask(b, it, "req:4", "u:req", "ent:c4")
    b.days(31)
    assert ask(b, it, "req:4", "u:req", "ent:c4") == RECEIPT


def test_2_1_policy_sets_the_monthly_number():
    assert IntakePolicy.of({"requests_per_month": "1"}).requests_per_month == 1
    b = small()
    b.people("c1")
    record_cluster(b, ["c1"], cid="ent:c1")
    _co, it = setup(b, staff(), policy=IntakePolicy.of({"requests_per_month": "1"}))
    ask(b, it, "req:1", "u:req", "ent:S")
    with pytest.raises(WriteRejected, match="1 requests a month"):
        ask(b, it, "req:2", "u:req", "ent:c1")


def test_2_1_the_same_person_on_the_same_cluster_waits_ninety_days():
    b = small()
    _co, it = setup(b, staff())
    ask(b, it, "req:1", "u:req", "ent:S")
    b.days(40)
    with pytest.raises(WriteRejected, match="same cluster again"):
        ask(b, it, "req:2", "u:req", "ent:S")
    b.days(51)
    assert ask(b, it, "req:3", "u:req", "ent:S") == RECEIPT


def test_2_1_nobody_asks_in_someone_elses_name():
    b = small()
    _co, it = setup(b, staff())
    with pytest.raises(WriteRejected, match="requested_by is the sender"):
        it.ask(req(b, "req:1", "u:req", "ent:S"), Identity("human", "u:a1", "u:a1"), b.now())


def test_2_1_only_the_drawn_approver_decides_and_never_the_requester():
    b = small()
    _co, it = setup(b, staff())
    ask(b, it, "req:1", "u:req", "ent:S")
    it.tick("req:1")
    other = next(u for u in APPROVERS if u != it.drawn("req:1"))
    with pytest.raises(WriteRejected, match="only the drawn approver"):
        decide(b, it, "req:1", who=other)
    with pytest.raises(WriteRejected, match="does not decide their own"):
        decide(b, it, "req:1", who="u:req")
    with pytest.raises(WriteRejected, match="expired is written by the coordinator"):
        decide(b, it, "req:1", "expired")
    decide(b, it, "req:1")


# ---------- the basis audit ----------

def test_7_T4_a_basis_that_does_not_match_raises_an_alarm_and_holds_the_right_to_request():
    b = small()
    b.people("c1")
    record_cluster(b, ["c1"], cid="ent:c1")
    co, it = setup(b, staff())
    ask(b, it, "req:1", "u:req", "ent:S", basis=b"real reason", nonce=b"n1")
    assert it.open_basis("req:1", b"real reason", b"n1")
    assert co.alarms == []
    assert not it.open_basis("req:1", b"another reason", b"n1")
    assert {"kind": "basis_mismatch", "request_id": "req:1"} in co.alarms
    with pytest.raises(WriteRejected, match="basis audit"):
        ask(b, it, "req:2", "u:req", "ent:c1")
    it.explained("u:req")
    assert ask(b, it, "req:2", "u:req", "ent:c1") == RECEIPT


def test_7_T4_a_basis_never_opened_counts_as_not_matching():
    b = small()
    _co, it = setup(b, staff())
    ask(b, it, "req:1", "u:req", "ent:S")
    assert not it.open_basis("req:1", None, None)
    assert "u:req" in it.locked


def test_2_1_the_audit_draws_a_tenth_of_the_months_requests_at_least_one():
    b = small()
    names = [f"c{i}" for i in range(25)]
    for x in names:
        b.people(x)
        record_cluster(b, [x], cid=f"ent:{x}")
    reqs = tuple((f"u:r{i}", ()) for i in range(25))
    _co, it = setup(b, staff(requesters=reqs))
    month = b.now()[:7]
    assert it.audit_sample(month) == []
    ask(b, it, "req:0", "u:r0", "ent:c0")
    assert it.audit_sample(month) == ["req:0"]
    for i in range(1, 25):
        ask(b, it, f"req:{i}", f"u:r{i}", f"ent:c{i}")
    got = it.audit_sample(month)
    assert len(got) == 3 and got == it.audit_sample(month)
    assert got == order(SEED, "basis_audit", month, [f"req:{i}" for i in range(25)])[:3]
