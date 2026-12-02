"""Entity resolution (part 2 section 2; 2.T14-T20)."""

import random
from fractions import Fraction

from hypothesis import given
from hypothesis import strategies as st

from evidentia.cluster import FAMILIES, ClusterService, Resolver, calibrated, tier_of
from evidentia.ledger import Submission
from evidentia.network import recorded_clusters
from evidentia.params import Params

from .bank import SYS, Bank

P = Params()
RANK = {None: 0, "reference": 1, "extended": 2, "core": 3}


def run(b, *seeds, params=None):
    return Resolver(b.world(), params or P).resolve([f"party:{s}" for s in seeds])


def tiers(res):
    return {p.removeprefix("party:"): m.tier for p, m in res.members.items()}


def nominees(b, weeks=3, device=True, used=False, payers=None, count=2):
    """A boss, two people whose accounts share the boss's phone, eight payers: gathered to the boss every week."""
    ns = range(1, count + 1)
    who = ["boss", *[f"n{n}" for n in ns]]
    b.people(*who, *[f"p{i}" for i in range(8)])
    devs = b.device("dev:1", *who) if device else []
    for _ in range(weeks):
        for i in range(8):
            for n in payers(i) if payers else ns:
                b.pay(f"acc:p{i}", f"acc:n{n}", 100 + i)
        for n in ns:
            b.pay(f"acc:n{n}", "acc:boss", b.bal[f"acc:n{n}"])
        if used:
            for x in who:
                b.session("dev:1", x)
        b.days(7)
    return devs


LEVELS = st.fixed_dictionaries({f: st.integers(0, 3) for f in FAMILIES})


@given(LEVELS, st.sampled_from(FAMILIES))
def test_T14_more_evidence_never_lowers_c_or_tier(levels, f):
    more = dict(levels, **{f: min(3, levels[f] + 1)})
    assert calibrated(more) >= calibrated(levels)
    assert RANK[tier_of(more, P)] >= RANK[tier_of(levels, P)]


def test_T15_order_of_seeds_and_candidates_does_not_matter():
    b = Bank()
    nominees(b)
    base = run(b, "boss", "n1")
    for seed in range(5):
        r = Resolver(b.world(), P)
        rng = random.Random(seed)
        plain = r.candidates
        r.candidates = lambda core, plain=plain, rng=rng: rng.sample(plain(core), len(plain(core)))
        got = r.resolve(["party:n1", "party:boss"])
        assert tiers(got) == tiers(base) and got.core == base.core


def test_T16_shared_office_address_is_nothing():
    b = Bank()
    names = [f"w{i}" for i in range(500)]
    b.people(*names, point="pt:big")                     # same point, but half the bank opened there
    for n in names[:60]:
        b.session(f"dev:{n}", n)                          # every session from the same ip
    assert tiers(run(b, "w0")) == {"w0": "core"}


def test_public_machine_is_not_a_person():
    b = Bank()
    names = [f"w{i}" for i in range(9)]
    b.people(*names, point="pt:1")
    b.people(*[f"z{i}" for i in range(30)], point="pt:2")
    b.device("dev:kiosk", *names)
    assert "technical" not in run(b, "w0").members.get("party:w1", run(b, "w0").members["party:w0"]).levels


def test_T17_couple_sharing_a_phone_and_money_is_not_one_core():
    b = Bank()
    b.people("wife", "husband", "shop")
    b.device("dev:1", "wife", "husband")
    for _ in range(10):
        b.pay("ext:job", "acc:husband", 1000)
        b.pay("acc:husband", "acc:wife", 500)
        b.pay("acc:wife", "acc:shop", 300)
        b.session("dev:1", "wife")
        b.session("dev:1", "husband")
        b.days(7)
    res = run(b, "wife")
    assert res.members["party:husband"].tier in ("extended", "reference")
    assert "coordinated_flow" not in res.members["party:husband"].levels


def test_T18_nominee_accounts_join_the_core_and_fall_back_without_flow():
    b = Bank()
    nominees(b, used=True)
    res = run(b, "boss")
    for n in ("n1", "n2"):
        m = res.members[f"party:{n}"]
        assert m.tier == "core" and m.levels == {"technical": 2, "coordinated_flow": 2}
        assert m.tier_noflow == "extended" and Fraction(m.c_noflow) < Fraction(m.c)
    assert not any(p.startswith("party:p") and m.tier == "core" for p, m in res.members.items())


def test_four_payers_are_too_few():
    b = Bank()
    nominees(b, used=True, payers=lambda i: (1, 2) if i < 4 else ())
    assert run(b, "boss").core == {"party:boss"}


def test_splitting_payers_between_nominees_does_not_hide_them():
    b = Bank()
    nominees(b, used=True, payers=lambda i: (1 + i % 2,))         # four payers each, eight together
    assert run(b, "boss").core == {"party:boss", "party:n1", "party:n2"}


def test_payers_are_pooled_only_over_a_shared_device():
    b = Bank()
    b.people("boss", "n1", "n2", *[f"p{i}" for i in range(8)])
    b.device("dev:1", "boss", "n1")
    b.device("dev:2", "n2", "p0")                                 # n2 sends to the boss but shares nothing with the core
    for _ in range(3):
        for i in range(8):
            b.pay(f"acc:p{i}", f"acc:n{1 + i % 2}", 100)
        for n in ("n1", "n2"):
            b.pay(f"acc:{n}", "acc:boss", b.bal[f"acc:{n}"])
        b.session("dev:1", "boss")
        b.session("dev:1", "n1")
        b.days(7)
    r = Resolver(b.world(), P)
    assert r._device_mates("party:n1", {"party:boss"}) == {"party:n1"}
    assert r._device_mates("party:n2", {"party:boss"}) == {"party:n2"}
    assert "party:n1" not in run(b, "boss").core


def test_four_weeks_is_the_top_level_and_one_week_is_nothing():
    for weeks, level in ((1, None), (2, 2), (3, 2), (4, 3)):
        b = Bank()
        nominees(b, weeks=weeks)
        assert run(b, "boss").members["party:n1"].levels.get("coordinated_flow") == level


def test_flow_alone_never_makes_core():
    b = Bank()
    nominees(b, device=False)
    assert run(b, "boss").core == {"party:boss"}


def test_salary_from_one_place_is_not_coordinated():
    b = Bank()
    b.people("boss", "n1", "firm")
    b.device("dev:1", "boss", "n1")
    for _ in range(5):
        b.pay("acc:firm", "acc:n1", 1000)
        b.pay("acc:n1", "acc:boss", 900)
        b.days(7)
    assert run(b, "boss").core == {"party:boss"}


def test_payers_found_one_hop_further_back():
    b = Bank()
    b.people("boss", "n1", "n2", "mid", *[f"p{i}" for i in range(6)])
    b.device("dev:1", "boss", "n1", "n2")
    for _ in range(3):
        for i in range(6):
            b.pay(f"acc:p{i}", "acc:mid", 100)
        b.pay("acc:mid", "acc:n1", 600)
        b.pay("acc:n1", "acc:boss", 600)
        b.pay("acc:n2", "acc:boss", 1)
        b.days(7)
    assert "party:n1" in run(b, "boss").core


def test_T19_a_chain_of_weak_ties_is_not_one_cluster():
    b = Bank()
    b.people(*[f"c{i}" for i in range(6)])
    for i in range(5):
        b.device(f"dev:{i}", f"c{i}", f"c{i + 1}")
    res = run(b, "c0")
    assert res.core == {"party:c0"}
    assert set(tiers(res)) <= {"c0", "c1"}


def test_same_person_holds_two_accounts():
    b = Bank()
    b.people("a")
    b.account("acc:a2", "a")
    assert {m["ref"] for m in run(b, "a").rows(b.world())} == {"party:a", "acc:a", "acc:a2"}


def test_oversize_core_stops_and_is_flagged():
    b = Bank()
    nominees(b)
    res = run(b, "boss", params=Params(cluster_max=2))
    assert res.oversize


def current(b, offset=None):
    return recorded_clusters(b.led, offset or b.led.head()["ledger_offset"])


def test_service_writes_once_and_stays_silent_when_nothing_changes():
    b = Bank()
    nominees(b)
    svc = ClusterService(b.led)
    svc.run([["party:boss"]], b.now())
    (c,) = current(b).values()
    assert {"party:boss", "party:n1", "party:n2"} <= c.refs("core")
    ev = b.led.scan()[-1]
    assert ev["type"] == "EntityResolved" and ev["confidence"] == ev["payload"]["confidence"] and not ev["compartment"]
    head = b.led.head()["ledger_offset"]
    svc.run([["party:boss"]], b.now())
    assert b.led.head()["ledger_offset"] == head


def test_T20_a_corrected_binding_splits_the_cluster_and_the_past_still_replays():
    b = Bank()
    devs = nominees(b, count=3)
    svc = ClusterService(b.led)
    svc.run([["party:boss"]], b.now())
    before = b.led.head()["ledger_offset"]
    (cid, old), = current(b).items()
    ev = b.led.get(devs[1])                               # n1 was on another phone all along
    p = dict(ev["payload"], device_id="dev:9", corrects_id=ev["id"], correction_reason="wrong_device")
    b.led.append([Submission("DeviceBoundCorrected", p, b.now(), "observed")], SYS)
    svc.run([], b.now())
    rev = next(e for e in b.led.scan() if e["type"] == "EntityResolutionRevised" and e["payload"]["resolved_entity_id"] == cid)
    assert rev["payload"]["reason_code"] == "split" and len(rev["payload"]["successor_ids"]) == 1
    now = current(b)
    assert "party:n1" not in now[cid].refs("core") and {"party:boss", "party:n2", "party:n3"} <= now[cid].refs("core")
    assert "party:n1" in now[rev["payload"]["successor_ids"][0]].refs("core")
    assert now[cid].version == old.version + 1
    assert current(b, before) == {cid: old}


def test_two_clusters_that_meet_become_one_and_keep_the_larger_id():
    b = Bank()
    nominees(b, device=False)
    svc = ClusterService(b.led)
    svc.run([["party:boss"], ["party:n1"]], b.now())
    assert len(current(b)) == 2
    b.device("dev:1", "boss", "n1", "n2")
    svc.run([], b.now())
    now = current(b)
    assert len(now) == 1
    (cid, c), = now.items()
    assert {"party:boss", "party:n1", "party:n2"} <= c.refs("core")
    gone = [e for e in b.led.scan(type_="EntityResolutionRevised") if e["payload"]["reason_code"] == "merged"]
    assert gone and gone[0]["payload"]["successor_ids"] == [cid]


def test_five_weeks_of_flow_alone_stay_extended():
    """Everything the flow family asks for, at its top level, and the money goes back to the payers: one family is not core."""
    b = Bank()
    b.people("boss", "n1", *[f"p{i}" for i in range(8)])
    for _ in range(5):
        for i in range(8):
            b.pay(f"acc:p{i}", "acc:n1", 100)
        b.pay("acc:n1", "acc:boss", 800)
        for i in range(8):
            b.pay("acc:boss", f"acc:p{i}", 40)
        b.days(7)
    m = run(b, "boss").members["party:n1"]
    assert m.levels == {"coordinated_flow": 3} and m.tier == "extended" and Fraction(m.c) >= Fraction(9, 10)


def test_one_collector_whose_money_stops_at_the_boss_is_not_coordinated():
    b = Bank()
    nominees(b, count=1, used=True)
    assert run(b, "boss").members["party:n1"].levels == {"technical": 2}


def test_two_weeks_far_apart_are_not_a_repeat():
    for gap, level in ((6, 2), (7, None)):
        b = Bank()
        nominees(b, weeks=1)
        b.days(7 * (gap - 1))
        for i in range(8):
            b.pay(f"acc:p{i}", "acc:n1", 100)
        b.pay("acc:n1", "acc:boss", 800)
        assert run(b, "boss").members["party:n1"].levels.get("coordinated_flow") == level


def test_payers_who_share_a_phone_count_as_one():
    b = Bank()
    b.people("boss", "n1", "n2", *[f"p{i}" for i in range(6)], *[f"q{i}" for i in range(5)])
    b.device("dev:1", "boss", "n1", "n2")
    b.device("dev:2", *[f"p{i}" for i in range(6)])
    for _ in range(3):
        for n in ("n1", "n2"):
            for i in range(6):
                b.pay(f"acc:p{i}", f"acc:{n}", 1000)
            for i in range(5):
                b.pay(f"acc:q{i}", f"acc:{n}", 10)                  # five unlinked payers, but of little money
            b.pay(f"acc:{n}", "acc:boss", 6050)
        b.days(7)
    assert "coordinated_flow" not in run(b, "boss").members["party:n1"].levels


def test_technical_levels():
    b = Bank()
    b.people("a", "c")
    b.device("dev:1", "a", "c")
    for day in range(3):
        assert run(b, "a").members["party:c"].levels["technical"] == 1
        b.session("dev:1", "a")
        b.session("dev:1", "c")
        b.days(1)
    assert run(b, "a").members["party:c"].levels["technical"] == 2
    b2 = Bank()
    b2.person("a", phone="tok:same")
    b2.person("c", phone="tok:same")
    for n in ("a", "c"):
        b2.account(f"acc:{n}", n)
    b2.device("dev:1", "a", "c")
    assert run(b2, "a").members["party:c"].levels["technical"] == 3


def branch(b, point, kind="branch"):
    b.ev("OnboardingPointRegistered", {"onboarding_point_id": point, "point_kind": kind})


def test_2_2_only_a_branch_agent_or_staff_point_is_an_onboarding_basis():
    """A digital point, or one not on record, is shared by everyone who opened in the app: never a basis."""
    for kind, level in (("branch", 3), ("agent", 3), ("staff", 3), ("digital", None), (None, None)):
        b = Bank()
        if kind:
            branch(b, "pt:rare", kind)
        b.people("a", "c", point="pt:rare")
        b.people(*[f"z{i}" for i in range(300)], point="pt:big")
        b.device("dev:1", "a", "c")
        assert run(b, "a").members["party:c"].levels.get("onboarding") == level, kind


def test_a_rare_onboarding_point_is_a_basis_and_a_common_one_is_not():
    for others, level in ((8, None), (30, 1), (80, 2), (300, 3)):
        b = Bank()
        branch(b, "pt:rare")
        b.people("a", "c", point="pt:rare")
        b.people(*[f"z{i}" for i in range(others)], point="pt:big")
        b.device("dev:1", "a", "c")
        assert run(b, "a").members["party:c"].levels.get("onboarding") == level, others


def test_rounds_run_out_before_the_chain_does():
    """a-b and b-c are strong. With one round c meets the core's test too late: extended, not core."""
    b = Bank()
    branch(b, "pt:rare")
    b.people("a", phone="tok:p", point="pt:rare")
    b.people("b", phone="tok:p", email="tok:e", point="pt:rare")
    b.people("c", phone="tok:q", email="tok:e", point="pt:rare")
    b.device("dev:1", "a", "b")
    b.device("dev:2", "b", "c")
    b.people(*[f"z{i}" for i in range(300)], point="pt:big")
    assert run(b, "a").core == {"party:a", "party:b", "party:c"}
    res = run(b, "a", params=Params(er_rounds=1))
    assert res.core == {"party:a", "party:b"} and res.members["party:c"].tier == "extended"
