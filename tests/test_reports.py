"""Victim reports, linked cases and the weak cool-off (part 7 sections 2.2, 2.3 and 2.4)."""

import pytest

from evidentia.coordinator import Coordinator
from evidentia.intake import Intake, IntakePolicy
from evidentia.ledger import Identity, Submission, WriteRejected
from evidentia.network import recorded_clusters
from evidentia.people import Staff, order
from evidentia.reports import Reports

from .bank import SYS, Bank
from .casekit import open_case, record_cluster
from .test_detect import S
from .test_intake import APPROVERS, SEED, fan_in, staff
from .test_intake import ask as ask_request
from .test_intake import decide as decide_request

DAY_US = 86_400_000_000


def bank(n=6):
    b = Bank()
    b.people("boss", *[f"r{i}" for i in range(n)])
    record_cluster(b, ["boss"])
    b.days(100)                                    # the reporters' accounts are old enough
    return b


def setup(b, people=None, **kw):
    co = Coordinator(b.led, staff=people or staff(), seed_key=SEED)
    it = Intake(co, **kw)
    rp = Reports(it)
    b.led.gates["InvestigationRequested"] = it.request_gate
    b.led.gates["InvestigationDecided"] = rp.decision_gate
    return co, it, rp


def report(b, rid, who, matched=True, attested=None, method="form", to="acc:boss", tid=None):
    t = tid or b.pay(f"acc:{who}", to, S)
    p = {"report_id": rid, "complaint_kind": "r1", "intake_method": method, "key_ref": f"key:{rid}",
         "matched_transfer_refs": [t] if matched else [], "reporter_account_ref": f"acc:{who}",
         "retention_until": b.now(), "transfer_refs": [t]}
    if attested:
        p["attested_by"] = attested
    b.led.append([Submission("VictimReportReceived", p, b.now(), "observed")], SYS)
    return rid


def decide(b, rp, rid, who, outcome="approved", as_of=None):
    proof, chk = rp.assignment(rid, as_of or who)
    p = {"decision_for": rp.checks(rid)[-1]["report_ids"], "outcome": outcome, "decided_by": who,
         "draw_proof": proof, "conflict_check_ref": chk}
    b.led.append([Submission("InvestigationDecided", p, b.now(), "attested")], Identity("human", who, who))


def opened(b):
    return b.led.scan(1, None, "CaseOpened")[-1]["payload"]


# ---------- what is a trigger ----------

def test_7_T5_a_report_of_transfers_not_in_the_ledger_is_no_trigger():
    b = bank()
    _co, _it, rp = setup(b)
    report(b, "rep:1", "r0", matched=False)
    assert rp.tick("rep:1") == "not_a_trigger"
    report(b, "rep:2", "r1", tid="t:made-up", matched=True)
    assert rp.tick("rep:2") == "not_a_trigger"
    assert b.led.scan(1, None, "CaseOpened") == []
    assert rp.tick("rep:1") is None


def test_2_2_an_agent_drafted_report_needs_an_attester():
    b = bank()
    _co, _it, rp = setup(b)
    report(b, "rep:1", "r0", method="agent_drafted")
    assert rp.tick("rep:1") == "not_a_trigger"
    report(b, "rep:2", "r1", method="agent_drafted", attested="u:x")
    assert rp.tick("rep:2") == "sealed"


def test_2_2_a_report_whose_transfers_touch_no_recorded_cluster_opens_nothing():
    b = bank()
    _co, _it, rp = setup(b)
    report(b, "rep:1", "r0", to="acc:r1")
    assert rp.tick("rep:1") == "no_cluster"


# ---------- the paths ----------

def test_2_2_no_signal_and_few_reports_runs_sealed():
    b = bank()
    co, _it, rp = setup(b)
    report(b, "rep:1", "r0")
    assert rp.tick("rep:1") == "sealed"
    p = opened(b)
    assert (p["trigger_kind"], p["read_mode"], p["subject_cluster_ref"]) == ("victim_report", "sealed", "ent:S@1")
    assert p["scope"]["accounts"] == ["acc:boss"]
    assert co.life(p["case_id"]).status == "sealed_scoring"
    report(b, "rep:2", "r1")
    assert rp.tick("rep:2") == "busy"                       # one unclosed sealed case per cluster
    assert rp.tick("rep:2") is None


def test_2_2_a_signal_without_the_reporter_opens_an_open_case():
    b, k = fan_in()
    ver = recorded_clusters(b.led, b.led.head()["ledger_offset"])[k].version
    b.people("victim")
    _co, _it, rp = setup(b)
    report(b, "rep:1", "victim", to="acc:hub")
    assert rp.tick("rep:1") == "open"
    assert opened(b)["read_mode"] == "open" and opened(b)["subject_cluster_ref"] == f"{k}@{ver}"


def test_2_2_the_signal_is_counted_without_the_reporter_and_their_links():
    """Twenty of the hub's payers share devices with the reporter: without them the fan-in is gone."""
    b, _k = fan_in()
    _co, _it, rp = setup(b)
    report(b, "rep:1", "req", to="acc:hub")
    assert rp.tick("rep:1") == "sealed"
    drop = rp.report_drop(rp.report("rep:1"))
    assert {f"acc:s{i}" for i in range(20)} | {"acc:req"} <= drop


def test_2_2_the_attesters_declared_accounts_are_dropped_too():
    b = bank()
    b.people("att")
    people = staff(approvers=[]) + [Staff("u:att", roles=frozenset({"approver"}), accounts=("acc:att",))]
    _co, _it, rp = setup(b, people)
    report(b, "rep:1", "r0", attested="u:att")
    assert {"acc:r0", "acc:att"} <= rp.report_drop(rp.report("rep:1"))


def test_2_2_an_open_case_on_the_cluster_keeps_the_report_waiting_and_shows_only_a_number():
    b = bank()
    open_case(b, "case:x", ["acc:boss"], b.now(), b.now())
    _co, _it, rp = setup(b)
    for i in range(3):
        report(b, f"rep:{i}", f"r{i}")
        assert rp.tick(f"rep:{i}") == "waits"
    assert rp.count_on("case:x") == 3
    assert len(b.led.scan(1, None, "CaseOpened")) == 1


# ---------- independent reports ----------

def five(b, rp, shared_device=False):
    if shared_device:
        b.device("dev:x", "r0", "r1")
    for i in range(5):
        report(b, f"rep:{i}", f"r{i}")
    return rp.tick("rep:4")


def test_7_T6_five_reports_two_on_one_device_count_four_and_run_sealed():
    b = bank()
    _co, _it, rp = setup(b)
    assert five(b, rp, shared_device=True) == "sealed"
    assert rp.independent("ent:S", b.clock.now_us()) == ["rep:0", "rep:2", "rep:3", "rep:4"]


def test_2_2_one_person_counts_once():
    b = bank()
    b.account("acc:r0b", "r0")
    b.days(100)
    _co, _it, rp = setup(b)
    report(b, "rep:0", "r0")
    report(b, "rep:1", "r0b")
    assert rp.independent("ent:S", b.clock.now_us()) == ["rep:0"]


def test_2_2_a_reporter_whose_account_is_younger_than_ninety_days_does_not_count():
    b = bank()
    b.people("young")
    b.days(89)
    _co, _it, rp = setup(b)
    report(b, "rep:0", "young")
    report(b, "rep:1", "r1")
    assert rp.independent("ent:S", b.clock.now_us()) == ["rep:1"]


def test_2_2_reports_count_over_ninety_days():
    b = bank()
    _co, _it, rp = setup(b)
    report(b, "rep:0", "r0")
    b.days(30)
    report(b, "rep:1", "r1")
    assert rp.independent("ent:S", b.clock.now_us() + 61 * DAY_US) == ["rep:1"]
    assert rp.independent("ent:S", b.clock.now_us() + 59 * DAY_US) == ["rep:0", "rep:1"]


def test_2_2_policy_sets_how_many_reports_go_to_two_people():
    assert IntakePolicy.of({"reports_direct": "3"}).reports_direct == 3
    b = bank()
    _co, _it, rp = setup(b, policy=IntakePolicy.of({"reports_direct": "3"}))
    for i in range(3):
        report(b, f"rep:{i}", f"r{i}")
    assert rp.tick("rep:2") == "drawn"


# ---------- two people decide ----------

def test_2_2_five_independent_reports_go_to_two_people_and_both_approving_opens():
    b = bank()
    co, _it, rp = setup(b)
    assert five(b, rp) == "drawn"
    two = rp.drawn("rep:4")
    assert two == order(SEED, "approve_report", "ent:S", APPROVERS)[:2]
    checks = rp.checks("rep:4")
    assert checks[0]["report_ids"] == [f"rep:{i}" for i in range(5)]
    decide(b, rp, "rep:4", two[0])
    assert rp.tick("rep:4") is None
    decide(b, rp, "rep:4", two[1])
    assert rp.tick("rep:4") == "open"
    p = opened(b)
    assert p["read_mode"] == "open" and p["trigger_ref"] == b.led.scan(1, None, "InvestigationDecided")[-1]["id"]
    assert rp.tick("rep:4") is None and rp.tick("rep:0") is None
    assert co.life(p["case_id"]).status == "investigating"


def test_7_T7_five_independent_reports_and_one_approver_declines_runs_sealed():
    b = bank()
    _co, _it, rp = setup(b)
    five(b, rp)
    one, two = rp.drawn("rep:4")
    decide(b, rp, "rep:4", one)
    decide(b, rp, "rep:4", two, "declined")
    assert rp.tick("rep:4") == "sealed"
    assert opened(b)["trigger_kind"] == "victim_report"


def test_2_2_no_decision_in_seven_days_expires_and_runs_sealed():
    b = bank()
    _co, _it, rp = setup(b)
    five(b, rp)
    b.days(6)
    b.clock.advance(seconds=3600)
    assert rp.tick("rep:4") is None
    b.days(1)
    assert rp.tick("rep:4") == "expired"
    d = b.led.scan(1, None, "InvestigationDecided")[-1]
    assert d["payload"]["outcome"] == "expired" and d["actor"]["kind"] == "coordinator"
    assert rp.tick("rep:4") == "sealed"


def test_7_T8_the_attester_of_a_report_is_not_drawn():
    b = bank()
    ranked = order(SEED, "approve_report", "ent:S", APPROVERS)
    _co, _it, rp = setup(b)
    for i in range(5):
        report(b, f"rep:{i}", f"r{i}", attested=ranked[0] if i == 2 else None)
    assert rp.tick("rep:4") == "drawn"
    assert rp.drawn("rep:4") == ranked[1:3]


def test_2_2_a_linked_approver_is_skipped():
    b = bank()
    b.people("fan")
    b.pay("acc:fan", "acc:boss", S)
    ranked = order(SEED, "approve_report", "ent:S", APPROVERS)
    people = staff(approvers=[]) + [Staff(u, roles=frozenset({"approver"}),
                                          accounts=("acc:fan",) if u == ranked[0] else ()) for u in APPROVERS]
    _co, _it, rp = setup(b, people)
    five(b, rp)
    assert rp.drawn("rep:4") == ranked[1:3]
    assert {c["checked_refs"][0]: c["result"] for c in rp.checks("rep:4")}[ranked[0]] == "linked"


def test_2_2_a_new_draw_on_the_cluster_goes_on_from_the_next_people():
    b = bank(n=10)
    ranked = order(SEED, "approve_report", "ent:S", APPROVERS)
    _co, _it, rp = setup(b)
    five(b, rp)
    one, _two = rp.drawn("rep:4")
    decide(b, rp, "rep:4", one, "declined")
    assert rp.tick("rep:4") == "sealed"
    for i in range(5, 10):
        report(b, f"rep:{i}", f"r{i}")
    assert rp.tick("rep:9") == "drawn"
    assert rp.drawn("rep:9") == ranked[2:4]


def test_2_2_too_few_approvers_waits_with_an_alarm():
    b = bank()
    co, _it, rp = setup(b, staff(approvers=["u:a1"]))
    assert five(b, rp) is None
    assert {"kind": "approver_pool_too_small", "report_id": "rep:4"} in co.alarms


def test_2_2_only_the_two_drawn_decide_never_an_attester_and_expired_is_the_coordinators():
    b = bank()
    _co, _it, rp = setup(b)
    for i in range(5):
        report(b, f"rep:{i}", f"r{i}", attested="u:a6" if i == 0 else None)
    rp.tick("rep:4")
    one, _ = rp.drawn("rep:4")
    other = next(u for u in APPROVERS if u not in rp.drawn("rep:4") and u != "u:a6")
    with pytest.raises(WriteRejected, match="only the two drawn"):
        decide(b, rp, "rep:4", other, as_of=one)
    with pytest.raises(WriteRejected, match="attester of a report"):
        decide(b, rp, "rep:4", "u:a6", as_of=one)
    with pytest.raises(WriteRejected, match="expired is written by the coordinator"):
        decide(b, rp, "rep:4", one, "expired")
    decide(b, rp, "rep:4", one)


# ---------- 2.4: the cool-off ----------

def sealed_below(b, co, rp, rid="rep:0", who="r0"):
    report(b, rid, who)
    assert rp.tick(rid) == "sealed"
    case = opened(b)["case_id"]
    co.scored(case, "below")
    assert co.life(case).closed
    return case


def test_7_T37_a_weak_trigger_the_day_after_a_sealed_run_waits_until_day_seven():
    b = bank()
    co, _it, rp = setup(b)
    sealed_below(b, co, rp)
    b.days(1)
    report(b, "rep:1", "r1")
    assert rp.tick("rep:1") == "cooling"
    b.days(5)
    assert rp.tick("rep:1") == "cooling"
    b.days(1)
    assert rp.tick("rep:1") == "sealed"
    assert opened(b)["case_id"] == "case:rep:1"


def test_2_4_the_cool_off_holds_a_request_too_and_it_is_not_dropped():
    b = bank()
    b.people("hub")
    co, it, rp = setup(b)
    sealed_below(b, co, rp)
    ask_request(b, it, "req:1", "u:req", "ent:S")
    it.tick("req:1")
    decide_request(b, it, "req:1")
    assert it.tick("req:1") == "cooling"
    b.days(7)
    b.clock.advance(seconds=3600)
    assert it.tick("req:1") == "sealed"


def test_2_4_policy_sets_the_cool_off():
    b = bank()
    co, _it, rp = setup(b, policy=IntakePolicy.of({"weak_cooloff": "2"}))
    sealed_below(b, co, rp)
    b.days(2)
    report(b, "rep:1", "r1")
    assert rp.tick("rep:1") == "sealed"


def test_2_4_a_sealed_run_that_went_to_two_people_is_not_below_and_holds_nothing():
    b = bank()
    co, _it, rp = setup(b, staff() + [Staff(f"u:v{i}") for i in range(4)])
    report(b, "rep:0", "r0")
    rp.tick("rep:0")
    case = opened(b)["case_id"]
    co.scored(case, "above")
    drawn = [e["payload"] for e in b.led.case_events(case)
             if e["type"] == "ConflictCheckPerformed" and e["payload"]["result"] == "clear"]
    who = drawn[0]["checked_refs"][0]
    p = {"decision_for": [case], "outcome": "declined", "decided_by": who, "conflict_check_ref": drawn[0]["check_id"],
         "draw_proof": {"pool_hash": "0" * 64, "seed_commitment": "0" * 64, "index": 0, "excluded": []}}
    b.led.append([Submission("InvestigationDecided", p, b.now(), "attested")], Identity("human", who, who),
                 {case: b.led.case_head(case)})
    co.tick(case)
    assert co.life(case).closed
    report(b, "rep:1", "r1")
    assert rp.tick("rep:1") == "sealed"


def test_2_4_an_open_case_is_never_held_by_the_cool_off():
    b, _k = fan_in()
    b.people("victim")
    co, _it, rp = setup(b)
    report(b, "rep:0", "req", to="acc:hub")
    assert rp.tick("rep:0") == "sealed"
    co.scored(opened(b)["case_id"], "below")
    report(b, "rep:1", "victim", to="acc:hub")
    assert rp.tick("rep:1") == "open"


# ---------- 2.3: linked cases ----------

def linked_bank():
    b, k = fan_in()
    b.people("chief", "other")
    record_cluster(b, ["chief"])
    record_cluster(b, ["other"], cid="ent:Q")
    open_case(b, "case:1", ["acc:chief"], b.now(), b.now())
    ver = recorded_clusters(b.led, b.led.head()["ledger_offset"])[k].version
    return b, f"{k}@{ver}"


SCOPE = {"accounts": ["acc:hub"], "institutions": ["inst:a"], "window": {"from": "2026-01-01T00:00:00.000000Z",
                                                                          "to": "2026-01-02T00:00:00.000000Z"}}


def test_2_3_a_linked_case_opens_only_on_the_other_clusters_own_signal():
    b, ref = linked_bank()
    co, _it, rp = setup(b)
    assert rp.link("case:1", "case:2", "ent:Q@1", SCOPE, ["acc:other"], "0.9", "agent:inv") == "no_signal"
    assert b.led.life("case:2") is None
    assert rp.link("case:1", "case:2", ref, SCOPE, ["acc:hub"], "0.9", "agent:inv") == "open"
    p = opened(b)
    assert (p["case_id"], p["trigger_kind"], p["read_mode"]) == ("case:2", "linked_case", "open")
    link = b.led.scan(1, None, "CasesLinked")[-1]["payload"]
    assert (link["case_a"], link["case_b"]) == ("case:1", "case:2")
    assert co.life("case:2").status == "investigating"


def test_2_3_a_linked_case_on_a_cluster_with_an_open_case_opens_nothing():
    b, ref = linked_bank()
    _co, _it, rp = setup(b)
    rp.link("case:1", "case:2", ref, SCOPE, ["acc:hub"], "0.9", "agent:inv")
    assert rp.link("case:1", "case:3", ref, SCOPE, ["acc:hub"], "0.9", "agent:inv") == "busy"


def test_2_3_the_write_layer_opens_no_sealed_case_by_linked_case():
    b, ref = linked_bank()
    from .casekit import COORD
    p = opened(b) | {"case_id": "case:2", "trigger_kind": "linked_case", "trigger_ref": "@1", "read_mode": "sealed",
                     "subject_cluster_ref": ref, "key_ref": "key:case:2"}
    link = Submission("CasesLinked", {"case_a": "case:1", "case_b": "case:2", "shared_refs": ["acc:hub"],
                                      "confidence": "0.9", "proposed_by": "agent:inv"}, b.now(), "inferred",
                      confidence="0.9", derived_from=[b.led.scan(1, 1)[0]["id"]])
    with pytest.raises(WriteRejected, match="opens no sealed case"):
        b.led.append([Submission("CaseOpened", p, b.now(), "observed"), link], COORD,
                     {"case:2": 0, "case:1": b.led.case_head("case:1")})


def test_2_3_the_other_clusters_signal_is_counted_without_the_people_behind_the_first_trigger():
    """The first case came from a report by someone whose links made the hub's fan-in."""
    b, ref = linked_bank()
    _co, _it, rp = setup(b)
    report(b, "rep:1", "req", tid=b.pay("acc:req", "acc:other", S, tid="t:rep1"))
    assert rp.tick("rep:1") == "sealed"
    src = opened(b)["case_id"]
    assert {f"acc:s{i}" for i in range(20)} <= rp.trigger_drop(src)
    assert rp.trigger_drop("case:1") == frozenset()
    assert rp.link(src, "case:9", ref, SCOPE, ["acc:hub"], "0.9", "agent:inv") == "no_signal"
    assert rp.link("case:1", "case:9", ref, SCOPE, ["acc:hub"], "0.9", "agent:inv") == "open"


def test_2_3_trigger_drop_follows_a_request_and_a_two_person_decision():
    b = bank()
    b.people("req", "hub")
    co, it, rp = setup(b, staff(requesters=(("u:req", ("acc:req",)),)))
    ask_request(b, it, "req:1", "u:req", "ent:S")
    it.tick("req:1")
    decide_request(b, it, "req:1")
    assert it.tick("req:1") == "sealed"
    assert "acc:req" in rp.trigger_drop(opened(b)["case_id"])
    co.scored(opened(b)["case_id"], "below")
    b.days(8)
    five(b, rp)
    one, two = rp.drawn("rep:4")
    decide(b, rp, "rep:4", one)
    decide(b, rp, "rep:4", two)
    assert rp.tick("rep:4") == "open"
    assert {f"acc:r{i}" for i in range(5)} <= rp.trigger_drop(opened(b)["case_id"])


def test_2_2_a_report_and_a_request_with_the_same_number_open_different_cases():
    b = bank()
    b.people("hub", "far")
    record_cluster(b, ["far"], cid="ent:F")
    _co, it, rp = setup(b)
    ask_request(b, it, "req:1", "u:req", "ent:F")
    it.tick("req:1")
    decide_request(b, it, "req:1")
    assert it.tick("req:1") == "sealed"
    report(b, "rep:1", "r0")
    assert rp.tick("rep:1") == "sealed"
    assert [e["payload"]["case_id"] for e in b.led.scan(1, None, "CaseOpened")] == ["case:req:1", "case:rep:1"]


# ---------- more on who counts and who is drawn ----------

def test_2_2_reports_that_are_no_trigger_or_on_another_cluster_do_not_count():
    b = bank()
    b.people("far")
    record_cluster(b, ["far"], cid="ent:F")
    _co, _it, rp = setup(b)
    report(b, "rep:0", "r0", matched=False)
    report(b, "rep:1", "r1", to="acc:far")
    report(b, "rep:2", "r2")
    report(b, "rep:3", "r3", method="agent_drafted")
    assert rp.independent("ent:S", b.clock.now_us()) == ["rep:2"]
    assert rp.independent("ent:F", b.clock.now_us()) == ["rep:1"]


def test_2_2_a_report_that_does_not_count_draws_nobody_even_after_five():
    b = bank(n=6)
    b.device("dev:x", "r0", "r5")
    _co, _it, rp = setup(b)
    for i in range(6):
        report(b, f"rep:{i}", f"r{i}")
    assert rp.tick("rep:5") == "sealed"
    assert rp.checks("rep:5") == []


def test_2_2_the_cluster_is_the_other_end_never_the_reporters_own_entity():
    b = bank()
    ms = [{"ref": "party:r0", "c": "0.95", "tier": "core", "basis_families": ["identity"]}]
    b.led.append([Submission("EntityResolved", {"resolved_entity_id": "ent:A", "version": 1, "members": ms,
                                                "confidence": "0.95"}, b.now(), "inferred", confidence="0.95",
                             derived_from=[b.led.scan(1, 1)[0]["id"]])], SYS)
    _co, _it, rp = setup(b)
    report(b, "rep:0", "r0")
    assert rp.tick("rep:0") == "sealed"
    assert opened(b)["subject_cluster_ref"] == "ent:S@1"


@pytest.mark.parametrize("tier,got", [("extended", "sealed"), ("reference", "no_cluster")])
def test_2_2_a_core_or_extended_member_makes_the_cluster_a_reference_one_does_not(tier, got):
    b = Bank()
    b.people("boss", "r0")
    ms = [{"ref": "party:boss", "c": "0.4", "tier": tier, "basis_families": ["identity"]}]
    b.led.append([Submission("EntityResolved", {"resolved_entity_id": "ent:S", "version": 1, "members": ms,
                                                "confidence": "0.4"}, b.now(), "inferred", confidence="0.4",
                             derived_from=[b.led.scan(1, 1)[0]["id"]])], SYS)
    b.days(100)
    _co, _it, rp = setup(b)
    report(b, "rep:0", "r0")
    assert rp.tick("rep:0") == got


def test_7_Q8_who_asked_about_the_cluster_is_not_drawn_on_its_reports():
    b = bank()
    ranked = order(SEED, "approve_report", "ent:S", APPROVERS)
    both = [Staff(u, roles=frozenset({"approver", "requester"}), accounts=()) for u in APPROVERS]
    _co, it, rp = setup(b, both)
    ask_request(b, it, "req:1", ranked[0], "ent:S")
    five(b, rp)
    assert ranked[0] not in rp.drawn("rep:4")


def test_2_2_the_combined_gate_keeps_the_request_rules():
    b = bank()
    b.people("hub")
    _co, it, _rp = setup(b)
    ask_request(b, it, "req:1", "u:req", "ent:S")
    it.tick("req:1")
    with pytest.raises(WriteRejected, match="does not decide their own"):
        decide_request(b, it, "req:1", who="u:req")


def test_2_1_an_approved_request_beside_an_unclosed_sealed_run_reports_busy_once():
    b = bank()
    b.people("hub")
    _co, it, rp = setup(b)
    report(b, "rep:0", "r0")
    assert rp.tick("rep:0") == "sealed"
    ask_request(b, it, "req:1", "u:req", "ent:S")
    it.tick("req:1")
    decide_request(b, it, "req:1")
    assert it.tick("req:1") == "busy"
    assert it.tick("req:1") is None


def test_2_3_trigger_drop_follows_a_sealed_escalation_back_to_the_report():
    b = bank()
    co, _it, rp = setup(b, staff() + [Staff(f"u:v{i}") for i in range(4)])
    report(b, "rep:0", "r0")
    rp.tick("rep:0")
    case = opened(b)["case_id"]
    co.scored(case, "above")
    for c in [e["payload"] for e in b.led.case_events(case)
              if e["type"] == "ConflictCheckPerformed" and e["payload"]["result"] == "clear"][:2]:
        who = c["checked_refs"][0]
        p = {"decision_for": [case], "outcome": "approved", "decided_by": who, "conflict_check_ref": c["check_id"],
             "draw_proof": {"pool_hash": "0" * 64, "seed_commitment": "0" * 64, "index": 0, "excluded": []}}
        b.led.append([Submission("InvestigationDecided", p, b.now(), "attested")], Identity("human", who, who),
                     {case: b.led.case_head(case)})
    co.tick(case)
    new = opened(b)
    assert new["trigger_kind"] == "sealed_escalation" and new["read_mode"] == "open"
    assert "acc:r0" in rp.trigger_drop(new["case_id"])


class FakeLedger:
    """CaseOpened payloads and the events of each case, for the cool-off rule alone."""

    def __init__(self, cases):
        self.cases = cases

    def scan(self, start, end, type_):
        return [{"payload": p} for p, _ in self.cases]

    def case_events(self, case_id):
        return next(evs for p, evs in self.cases if p["case_id"] == case_id)


def test_2_4_only_a_weak_sealed_run_on_the_cluster_closed_unread_below_holds():
    from types import SimpleNamespace

    from evidentia.canon import fmt_time

    t = 1_800_000_000_000_000

    def case(cid, kind="victim_report", mode="sealed", k="ent:S", reason="scored_unread", drawn=False, closed=True):
        evs = [{"type": "ConflictCheckPerformed", "payload": {"purpose": "approve"}}] if drawn else []
        if closed:
            evs.append({"type": "CaseClosed", "payload": {"close_reason": reason}, "recorded_at": fmt_time(t)})
        return ({"case_id": cid, "trigger_kind": kind, "read_mode": mode, "subject_cluster_ref": f"{k}@1"}, evs)

    def until(*cases):
        return Intake(SimpleNamespace(led=FakeLedger(list(cases)))).cooling_until("ent:S")

    assert until(case("a")) == t + 7 * DAY_US
    assert until(case("a", kind="human_request")) == t + 7 * DAY_US
    for other in (case("b", kind="random_sample"), case("b", mode="open"), case("b", k="ent:X"),
                  case("b", reason="disposition"), case("b", drawn=True), case("b", closed=False)):
        assert until(other) == 0


def test_2_2_the_case_names_the_cluster_at_its_current_version():
    b = bank()
    record_cluster(b, ["boss"], version=2)
    _co, _it, rp = setup(b)
    report(b, "rep:0", "r0")
    rp.tick("rep:0")
    assert opened(b)["subject_cluster_ref"] == "ent:S@2"


def test_2_2_a_case_the_caps_refuse_waits_with_an_alarm_and_other_refusals_are_raised():
    b = bank()
    co, _it, rp = setup(b)
    b.led.gates["CaseOpened"] = lambda p, who, led: ["population cap full: total"]
    report(b, "rep:0", "r0")
    assert rp.tick("rep:0") is None
    assert co.alarms[-1]["kind"] == "trigger_waits" and "population cap" in co.alarms[-1]["why"]
    del b.led.gates["CaseOpened"]
    assert rp.tick("rep:0") == "sealed"
    real = b.led.append

    def refuse(subs, who, expected=None):
        if subs[0].type == "CaseOpened":
            raise WriteRejected("W1", "schema")
        return real(subs, who, expected)
    b.led.append = refuse
    with pytest.raises(WriteRejected, match="schema"):
        rp.it.open_case("victim_report", "x", "ent:F", {}, "open", "case:z", "rep:1")
