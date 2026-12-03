"""Population caps (part 7 section 4) and the widening of a case's scope (section 7)."""

from fractions import Fraction

import pytest

from evidentia.canon import content_hash
from evidentia.caps import (
    HUMAN,
    PER_PACK,
    SEALED,
    TOTAL,
    UNCLASSIFIED,
    WEAK,
    CapPolicy,
    Meters,
    active_customers,
    gates,
    record_reached,
    scope_limit,
    warned,
)
from evidentia.detect import Alert, Detection
from evidentia.ledger import Identity, Submission, WriteRejected

from .bank import SYS, Bank
from .casekit import COORD, first_event, record_cluster
from .lifekit import AGENT, Life

HUMAN_ID = Identity("human", "u:cao", "u:cao")
SMALL = {"cap.total.min": "3", "cap.total.share": "0", "cap.human_request.min": "2", "cap.human_request.share": "0",
         "cap.victim_report.min": "2", "cap.victim_report.share": "0", "cap.sealed.min": "6", "cap.sealed.share": "0"}


def policy(b, values, version="policy:1", kind="neutral", effective=None):
    q = {"policy_version": version, "values": dict(values), "values_hash": content_hash(values), "change_kind": kind,
         "activated_by": ["u:cao", "u:long"], "effective_from": effective or b.now()}
    b.led.append([Submission("PolicyVersionActivated", q, b.now(), "attested")], HUMAN_ID)


def town(n=30, values=SMALL):
    """n people who all paid someone in January; the clock then moves into February (period 2026-02)."""
    b = Bank()
    b.people(*[f"p{i}" for i in range(n)])
    for i in range(n):
        b.pay(f"acc:p{i}", f"acc:p{(i + 1) % n}", 1000)
    b.days(30)
    policy(b, values)
    for k, v in gates().items():
        b.led.gates[k] = v
    return b


def cluster(b, cid, *names):
    record_cluster(b, list(names), cid=cid)


def alert(b, cid, typology="ponzi"):
    a = Alert(f"alert:{cid}:{typology}", "x.d1" if typology else "core.a2", 1, "rule" if typology else "anomaly",
              typology, Fraction(1, 2), cid, 1, ("x",))
    Detection(b.led).write([a], b.now(), b.led.head()["ledger_offset"])
    return next(e["id"] for e in b.led.scan(1, None, "AlertRaised") if e["payload"]["alert_id"] == a.alert_id)


def open_case(b, case_id, cid, read_mode="open", trigger="alert", typology="ponzi", trigger_ref=None, accounts=("acc:p0",)):
    ref = trigger_ref or (alert(b, cid, typology) if trigger == "alert" else first_event(b))
    p = {"case_id": case_id, "trigger_kind": trigger, "trigger_ref": ref, "subject_cluster_ref": f"{cid}@1",
         "scope": {"accounts": list(accounts), "institutions": ["inst:a"], "window": {"from": b.now(), "to": b.now()}},
         "budget": {"tool_calls": 10, "tokens": 1000, "deadline": b.now()}, "priority": "1", "read_mode": read_mode,
         "policy_version": "policy:1", "key_ref": f"key:{case_id}"}
    start = {"case_id": case_id, "from_status": "opened", "to_status": "investigating" if read_mode == "open" else
             "sealed_scoring", "reason_code": "started" if read_mode == "open" else "sealed_start"}
    r = b.led.append([Submission("CaseOpened", p, b.now(), "observed"),
                      Submission("CaseStatusChanged", start, b.now(), "observed")], COORD, {case_id: 0})
    return r[0]["id"]


def meters(b):
    return Meters(b.led, b.led.head()["ledger_offset"])


def used(b, m):
    return meters(b).level(m)[0]


# ---------- counting (4.1) ----------

def test_T19_a_subject_in_three_cases_counts_once():
    b = town(values=SMALL | {"cap.total.min": "100"})
    cluster(b, "ent:A", "p0", "p1")
    cluster(b, "ent:B", "p0", "p2")
    cluster(b, "ent:C", "p0", "p3")
    for i, c in enumerate("ABC"):
        open_case(b, f"case:{i}", f"ent:{c}")
    assert used(b, (TOTAL, None)) == 4                      # p0 once, p1, p2, p3


def test_4_1_a_cluster_member_account_counts_as_its_holder():
    b = town(values=SMALL | {"cap.total.min": "100"})
    ms = [{"ref": r, "c": "0.95", "tier": "core", "basis_families": ["identity"]} for r in ("acc:p0", "party:p0")]
    b.led.append([Submission("EntityResolved", {"resolved_entity_id": "ent:A", "version": 1, "members": ms,
                                                "confidence": "0.95"}, b.now(), "inferred", confidence="0.95",
                             derived_from=[first_event(b)])], SYS)
    open_case(b, "case:1", "ent:A")
    assert meters(b).used[(TOTAL, None)] == {"party:p0"}


def read(b, case_id, refs):
    b.led.append([Submission("RecordAccessed", {"case_id": case_id, "reader": "u:1", "purpose": "review", "refs": refs},
                             b.now(), "observed")], SYS, {case_id: b.led.case_head(case_id)})


def reviewed(b, cid, case_id="case:1"):
    """A case on `cid` taken through the lifecycle to under_review, where people read it."""
    life = Life(bank=b, cluster=cid, case_id=case_id)
    life.to_review()
    return life


def test_T20_a_pseudonymous_read_does_not_count_and_a_revealed_one_does():
    b = town(values=SMALL | {"cap.total.min": "100"})
    cluster(b, "ent:A", "p0")
    reviewed(b, "ent:A")
    before = set(meters(b).used[(TOTAL, None)])
    read(b, "case:1", [f"alias:{i}" for i in range(400)])
    assert meters(b).used[(TOTAL, None)] == before
    read(b, "case:1", ["party:p7", "acc:p7"])
    assert meters(b).used[(TOTAL, None)] == before | {"party:p7"}
    b.pay("vcb:123", "acc:p0", 10)                               # an account at another bank
    read(b, "case:1", ["vcb:123"])
    assert meters(b).used[(TOTAL, None)] == before | {"party:p7", "vcb:123"}


def test_4_1_an_account_added_to_the_scope_counts_its_holder():
    b = town(values=SMALL | {"cap.total.min": "100"})
    cluster(b, "ent:A", "p0")
    open_case(b, "case:1", "ent:A")
    scope(b, "case:1", ["acc:p5"], 1)
    assert "party:p5" in meters(b).used[(TOTAL, None)]


def test_4_1_a_new_member_of_an_open_case_cluster_counts():
    b = town(values=SMALL | {"cap.total.min": "100"})
    cluster(b, "ent:A", "p0")
    open_case(b, "case:1", "ent:A")
    rev = {"resolved_entity_id": "ent:A", "previous_version": 1, "new_version": 2, "removed_members": [],
           "added_members": [{"ref": "party:p9", "c": "0.9", "tier": "extended", "basis_families": ["identity"]}],
           "tier_changes": [], "reason_code": "new_link"}
    b.led.append([Submission("EntityResolutionRevised", rev, b.now(), "inferred", confidence="0.9",
                             derived_from=[first_event(b)])], SYS)
    assert "party:p9" in meters(b).used[(TOTAL, None)]


def test_4_1_a_case_carried_into_a_new_period_counts_again_at_its_first_read():
    b = town(values=SMALL | {"cap.total.min": "100"})
    cluster(b, "ent:A", "p0", "p1")
    reviewed(b, "ent:A")
    b.days(30)
    b.people("march")                                            # the ledger's time is now in March
    assert used(b, (TOTAL, None)) == 0
    read(b, "case:1", [])
    assert used(b, (TOTAL, None)) == 2


def test_4_1_closing_a_case_gives_nothing_back():
    b = town()
    cluster(b, "ent:A", "p0", "p1")
    open_case(b, "case:1", "ent:A", read_mode="sealed", trigger="human_request")
    close = {"case_id": "case:1", "close_reason": "scored_unread", "closed_by": "coordinator", "sealed": True,
             "key_ref": "key:case:1", "retention_until": b.now()}
    b.led.append([Submission("CaseClosed", close, b.now(), "observed")], COORD, {"case:1": b.led.case_head("case:1")})
    assert used(b, (SEALED, None)) == used(b, (SEALED, WEAK)) == 2


# ---------- the caps (4.3) ----------

def test_4_3_active_customers_are_fixed_at_the_period_start():
    b = town(n=12)
    assert active_customers(b.led, "2026-02", b.led.head()["ledger_offset"]) == 12
    b.pay("acc:p0", "acc:p1", 5)                                 # in February: not before the start
    b.people("late")
    b.pay("acc:late", "acc:p1", 5)
    assert active_customers(b.led, "2026-02", b.led.head()["ledger_offset"]) == 12
    assert active_customers(b.led, "2026-01", b.led.head()["ledger_offset"]) == 0


def test_4_3_active_customers_kept_per_window():
    """The count is kept once worked out; a different window is counted for itself, not served the kept one."""
    b = town(n=12)
    head = b.led.head()["ledger_offset"]
    assert active_customers(b.led, "2026-02", head, 90) == 12
    assert active_customers(b.led, "2026-02", head, 1) == 0
    assert active_customers(b.led, "2026-02", head, 90) == 12


def test_4_3_a_cap_is_the_larger_of_its_floor_and_its_share():
    b = town(n=40, values={"cap.total.min": "3", "cap.total.share": "0.1"})
    assert meters(b).caps()[(TOTAL, None)] == 4                  # ceil(10% × 40)
    assert CapPolicy().total == (100, Fraction(2, 1000)) and CapPolicy().sealed == (300, Fraction(1, 100))
    m = meters(b)
    assert m.caps()[(HUMAN, None)] == 5 and m.caps()[(SEALED, None)] == 300 and m.caps()[(SEALED, WEAK)] == 100


# ---------- 7.C1, 7.C5, 7.C6 ----------

def test_T22_the_last_cluster_may_overshoot_and_the_next_case_is_sealed():
    b = town()                                                   # total cap 3
    cluster(b, "ent:A", "p0", "p1")
    cluster(b, "ent:B", *[f"p{i}" for i in range(2, 22)])
    cluster(b, "ent:C", "p25")
    open_case(b, "case:1", "ent:A")                              # 2 of 3
    open_case(b, "case:2", "ent:B")                              # one place left: the cluster is not cut
    assert used(b, (TOTAL, None)) == 22
    with pytest.raises(WriteRejected, match="population cap full: total"):
        open_case(b, "case:3", "ent:C")
    open_case(b, "case:3", "ent:C", read_mode="sealed")          # deferred: sealed scoring instead


def test_7_C5_a_sealed_escalation_is_not_stopped_by_a_full_meter():
    b = town()
    cluster(b, "ent:A", "p0", "p1", "p2")
    cluster(b, "ent:B", "p3")
    open_case(b, "case:1", "ent:A")
    first = open_case(b, "case:2", "ent:B", read_mode="sealed", trigger="human_request")
    open_case(b, "case:2:esc", "ent:B", trigger="sealed_escalation", trigger_ref=first)
    assert "party:p3" in meters(b).used[(TOTAL, None)]


def test_T27_a_sealed_escalation_counts_against_its_root_trigger_and_total():
    b = town(values=SMALL | {"cap.total.min": "100"})
    cluster(b, "ent:B", "p3", "p4")
    first = open_case(b, "case:2", "ent:B", read_mode="sealed", trigger="human_request")
    assert used(b, (HUMAN, None)) == 0 and used(b, (SEALED, WEAK)) == 2
    open_case(b, "case:2:esc", "ent:B", trigger="sealed_escalation", trigger_ref=first)
    m = meters(b)
    assert m.used[(HUMAN, None)] == m.used[(TOTAL, None)] == {"party:p3", "party:p4"}
    assert not any(k[0] == PER_PACK for k in m.used if m.used[k])


def test_7_C1_a_human_request_meter_full_stops_a_request_case_only():
    b = town(values=SMALL | {"cap.total.min": "100"})            # human_request cap 2
    for c, who in (("A", ("p0", "p1")), ("B", ("p2",)), ("C", ("p3",))):
        cluster(b, f"ent:{c}", *who)
    open_case(b, "case:1", "ent:A", trigger="human_request")
    with pytest.raises(WriteRejected, match="human_request"):
        open_case(b, "case:2", "ent:B", trigger="human_request")
    open_case(b, "case:3", "ent:C")                              # an alert case does not use that meter


def test_T28_weak_triggers_use_a_third_of_the_sealed_meter_and_the_sample_still_runs():
    b = town()                                                   # sealed 6, weak 2
    for c, who in (("A", ("p0", "p1")), ("B", ("p2",)), ("C", ("p3",)), ("D", ("p4",))):
        cluster(b, f"ent:{c}", *who)
    open_case(b, "case:1", "ent:A", read_mode="sealed", trigger="victim_report")
    with pytest.raises(WriteRejected, match="sealed:weak"):
        open_case(b, "case:2", "ent:B", read_mode="sealed", trigger="human_request")
    open_case(b, "case:3", "ent:C", read_mode="sealed", trigger="random_sample")
    open_case(b, "case:4", "ent:D", read_mode="sealed")          # deferred: only the whole sealed meter
    assert used(b, (SEALED, None)) == 4


def test_7_C6_a_full_sealed_meter_stops_deferred_but_not_the_sample():
    b = town(values=SMALL | {"cap.sealed.min": "2"})
    for c, who in (("A", ("p0", "p1")), ("B", ("p2",)), ("C", ("p3",))):
        cluster(b, f"ent:{c}", *who)
    open_case(b, "case:1", "ent:A", read_mode="sealed")
    with pytest.raises(WriteRejected, match="sealed"):
        open_case(b, "case:2", "ent:B", read_mode="sealed")
    open_case(b, "case:3", "ent:C", read_mode="sealed", trigger="random_sample")


def test_4_3_each_pack_has_a_floor_and_shares_the_rest():
    b = town(values=SMALL | {"cap.total.min": "10"})             # floors: 1 per pack, 1 unclassified; 7 shared
    big = [f"p{i}" for i in range(8)]
    cluster(b, "ent:A", *big)
    cluster(b, "ent:B", "p20")
    cluster(b, "ent:C", "p21")
    other = alert(b, "ent:C", "other")                           # two packs seen
    open_case(b, "case:1", "ent:A", typology="ponzi")            # 8 = floor 1 + all 7 shared
    m = meters(b)
    assert m.floors(10) == {"other": 1, "ponzi": 1, UNCLASSIFIED: 1}
    assert m.caps()[(PER_PACK, "other")] == 1 and m.caps()[(PER_PACK, "ponzi")] == 8
    open_case(b, "case:2", "ent:B", typology="other")            # its floor is still free
    with pytest.raises(WriteRejected, match="per_pack:other"):
        open_case(b, "case:3", "ent:C", trigger_ref=other)


def test_4_3_an_anomaly_alert_counts_against_unclassified():
    b = town(values=SMALL | {"cap.total.min": "100"})
    cluster(b, "ent:A", "p0")
    open_case(b, "case:1", "ent:A", typology=None)
    assert meters(b).used[(PER_PACK, UNCLASSIFIED)] == {"party:p0"}


# ---------- 7.C4, 7.C7, 7.C8 ----------

def test_7_C8_each_period_meter_and_level_is_recorded_once_without_references():
    b = town()                                                   # total 3
    cluster(b, "ent:A", "p0", "p1", "p2")
    open_case(b, "case:1", "ent:A")
    got = record_reached(b.led, b.now(), COORD)
    total = [p for p in got if p["cap_kind"] == TOTAL]
    assert [p["level"] for p in total] == ["80", "100"] and total[0]["used"] == 3 and total[0]["cap"] == 3
    assert all(set(p) <= {"period", "cap_kind", "cap_scope", "level", "used", "cap", "policy_version"} for p in got)
    assert record_reached(b.led, b.now(), COORD) == []
    b.days(30)
    assert record_reached(b.led, b.now(), COORD) == []           # a new period: nothing used yet


def test_T26_a_loosening_after_an_80_percent_warning_waits_two_periods():
    b = town()
    cluster(b, "ent:A", "p0", "p1", "p2")
    open_case(b, "case:1", "ent:A")
    looser = SMALL | {"cap.total.min": "50"}
    policy(b, looser, "policy:2", "loosen", effective="2026-03-01T00:00:00.000000Z")   # before any warning
    record_reached(b.led, b.now(), COORD)
    assert warned(b.led, b.led.head()["ledger_offset"])
    with pytest.raises(WriteRejected, match="7.C7"):
        policy(b, looser, "policy:3", "loosen", effective="2026-03-01T00:00:00.000000Z")
    policy(b, looser, "policy:3", "loosen", effective="2026-04-01T00:00:00.000000Z")
    policy(b, SMALL, "policy:4", "tighten", effective="2026-03-01T00:00:00.000000Z")


# ---------- section 7: widening the scope ----------

def scope(b, case_id, refs, cumulative, approved_by=None):
    p = {"case_id": case_id, "added_refs": [{"ref": r, "claim": {"stance": "supports", "expr": {"leaf": "x"}}} for r in refs], "removed_refs": [],
         "reason": "r", "cumulative_added": cumulative, "requested_by": "agent:inv"}
    if approved_by:
        p["approved_by"] = approved_by
    b.led.append([Submission("CaseScopeChanged", p, b.now(), "observed")], AGENT, {case_id: b.led.case_head(case_id)})


def test_7_scope_limit_is_the_larger_of_five_and_half_the_first_accounts():
    assert scope_limit(1, {}) == 5 and scope_limit(14, {}) == 7 and scope_limit(15, {}) == 8
    assert scope_limit(4, {"scope_auto_max.min": "2", "scope_auto_max.share": "0"}) == 2


def test_T36_three_widenings_under_the_limit_that_add_up_past_it_need_a_person():
    b = town(values=SMALL | {"cap.total.min": "100"})
    cluster(b, "ent:A", "p0")
    open_case(b, "case:1", "ent:A")
    scope(b, "case:1", ["acc:p1", "acc:p2"], 2)
    scope(b, "case:1", ["acc:p3", "acc:p4"], 4)
    with pytest.raises(WriteRejected, match="person other than the requester"):
        scope(b, "case:1", ["acc:p5", "acc:p6"], 6)
    with pytest.raises(WriteRejected, match="person other than the requester"):
        scope(b, "case:1", ["acc:p5", "acc:p6"], 6, approved_by="agent:inv")
    scope(b, "case:1", ["acc:p5", "acc:p6"], 6, approved_by="u:cao")


def test_7_cumulative_added_cannot_be_understated():
    b = town(values=SMALL | {"cap.total.min": "100"})
    cluster(b, "ent:A", "p0")
    open_case(b, "case:1", "ent:A")
    scope(b, "case:1", ["acc:p1", "acc:p2", "acc:p3"], 3)
    with pytest.raises(WriteRejected, match="cumulative_added must be 6"):
        scope(b, "case:1", ["acc:p4", "acc:p5", "acc:p6"], 3)


def test_7_a_sealed_case_does_not_widen_past_the_limit():
    b = town(values=SMALL | {"cap.total.min": "100"})
    cluster(b, "ent:A", "p0")
    open_case(b, "case:1", "ent:A", read_mode="sealed")
    scope(b, "case:1", [f"acc:p{i}" for i in range(1, 6)], 5)
    with pytest.raises(WriteRejected, match="sealed case does not widen"):
        scope(b, "case:1", ["acc:p6"], 6, approved_by="u:cao")


# ---------- 7.C4: the queue by harm alone ----------

def test_7_C4_an_entry_ranks_by_harm_alone_after_a_warning():
    from evidentia.review_queue import QueueSettings, merge_entries

    from .test_review_queue import _item
    qs = QueueSettings()
    loud, heavy = merge_entries([_item("c1", harm=10**7, band_=3, waited=30), _item("c2", harm=2 * 10**7)], qs)
    assert loud.priority(qs) > heavy.priority(qs)
    assert loud.priority(qs, True) < heavy.priority(qs, True)


def test_T23_after_a_cap_warning_the_ranking_drops_band_speed_and_waiting():
    from evidentia.review_queue import ReviewQueue, priority

    from .test_review_queue import POLICY, RUN, build, raise_alerts, resolve, scheme, set_policy
    r = build(lambda r: scheme(r, "boss", "v", weeks=1), opening=0)
    set_policy(r.b, POLICY)
    c = resolve(r, "boss")["boss"]
    raise_alerts(r, [(c, "0.95", None)])
    q = ReviewQueue(r.b.led, RUN)
    plain = q.rank(r.b.led.head()["ledger_offset"], 5)
    e = plain.order[0]
    assert plain.scores[e.id] > priority(e.harm, 0, Fraction(0), 0, 0, q.s)        # the speed bonus counts
    period = r.b.now()[:7]
    r.b.led.append([Submission("PopulationCapReached", {"period": period, "cap_kind": "total", "level": "80",
                                                        "used": 80, "cap": 100, "policy_version": "policy:1"},
                               r.b.now(), "observed")], COORD)
    warned_rank = q.rank(r.b.led.head()["ledger_offset"], 5)
    assert warned_rank.scores[e.id] == priority(e.harm, 0, Fraction(0), 0, 0, q.s)


def test_7_C4_a_shift_does_not_count_either():
    from evidentia.review_queue import QueueSettings, merge_entries

    from .test_review_queue import _item
    qs = QueueSettings()
    a, b = merge_entries([_item("c1", harm=10**7), _item("c2", harm=10**7)], qs)
    a.shift = 1
    assert a.priority(qs) > b.priority(qs) and a.priority(qs, True) == b.priority(qs, True)


def test_4_3_active_customers_look_back_90_days_and_leave_the_bank_out():
    b = Bank()
    b.people("p0", "p1")
    b.pay("acc:p0", "acc:p1", 10)
    b.pay("acc:p0", "acc:nostro", 10)                            # the bank's own internal account
    b.days(30)
    off = b.led.head()["ledger_offset"]
    assert active_customers(b.led, "2026-02", off) == 2
    assert active_customers(b.led, "2026-04", off) == 2          # 5 January is within 90 days of 1 April
    assert active_customers(b.led, "2026-05", off) == 0          # but not of 1 May


def test_4_3_pack_floors_shrink_when_there_are_many_packs():
    m = meters(town())
    m.packs = [f"k{i}" for i in range(6)]
    fl = m.floors(100)
    assert fl["k0"] == 8 and fl[UNCLASSIFIED] == 10              # min(10%; 50% ÷ 6)


def test_4_1_a_closed_case_counts_nothing_new():
    from .test_lifecycle import close_cleared
    b = town(values=SMALL | {"cap.total.min": "100"})
    cluster(b, "ent:A", "p0")
    life = reviewed(b, "ent:A")
    close_cleared(life)
    rev = {"resolved_entity_id": "ent:A", "previous_version": 1, "new_version": 2, "removed_members": [],
           "added_members": [{"ref": "party:p9", "c": "0.9", "tier": "extended", "basis_families": ["identity"]}],
           "tier_changes": [], "reason_code": "new_link"}
    b.led.append([Submission("EntityResolutionRevised", rev, b.now(), "inferred", confidence="0.9",
                             derived_from=[first_event(b)])], SYS)
    assert "party:p9" not in meters(b).used[(TOTAL, None)]


def test_3_4_a_deferred_case_released_to_people_counts_and_may_widen_with_approval():
    b = town(values=SMALL | {"cap.total.min": "100"})
    cluster(b, "ent:A", "p0", "p1")
    life = Life(bank=b, cluster="ent:A", read_mode="sealed", trigger="alert")
    assert used(b, (TOTAL, None)) == 0
    life.co.scored(life.case, "below")
    assert life.co.release([life.case], slots=1) == [life.case]  # Z2: open now
    assert meters(b).used[(TOTAL, None)] >= {"party:p0", "party:p1"}
    scope(b, life.case, [f"acc:p{i}" for i in range(2, 7)], 5)
    scope(b, life.case, ["acc:p7"], 6, approved_by="u:cao")
