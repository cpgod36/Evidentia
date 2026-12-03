"""The reference set (part 5 section 6.1, part 6 section 7): recipes, building, same age, a tenant apart."""

from pathlib import Path

import pytest
import yaml

from evidentia.refset import CASE, UNIT, RecipeError, RefCluster, ReferenceSet, RefType, build_cluster, load_recipes
from evidentia.tools import Toolbox

ROOT = Path(__file__).resolve().parents[1]
PACK = ROOT / "packs" / "ponzi" / "refset.yaml"


def one(name, periods=4, **params):
    return build_cluster(RefType("X", "legit", ((name, params),)), 0, periods)


def funded(name, periods=4, **params):
    """The part after one investor who paid 100 in and is paid nothing back: the operator has money to spend."""
    seed = ("investors", {"joins": 1, "until": 1, "deposit": 100, "rate": 0})
    return build_cluster(RefType("X", "legit", (seed, (name, params))), 0, periods)


def transfers(c):
    return [(e["payload"]["from_ref"], e["payload"]["to_ref"], e["payload"]["amount"])
            for e in c.led.scan(type_="TransferInitiated")]


def paid(c, frm=None, to=None):
    return [a for f, t, a in transfers(c) if (frm is None or f == frm) and (to is None or t == to)]


# ---------- the pack's types ----------

def test_6_7_the_pack_declares_nine_suspect_and_ten_legitimate_types():
    s = ReferenceSet(load_recipes(PACK), per_type=1, periods=1)
    assert s.side("suspect") == sorted(f"P{i}" for i in range(1, 10))
    assert sorted(t.split("_")[0] for t in s.side("legit")) == sorted(f"L{i}" for i in range(1, 11))   # 6.7's codes
    assert set(s.types) == set(s.side("suspect")) | set(s.side("legit"))          # nothing else (6.Q10)


def test_6_7_every_type_builds_and_no_account_ever_goes_below_zero():
    for t in load_recipes(PACK):
        c = build_cluster(t, 0, 8)
        posts = c.led.scan(type_="PostingRecorded")
        assert posts and min(e["payload"]["balance_after"] for e in posts) >= 0, t.id
        assert len(c.ends) == 8 and c.ends == sorted(c.ends)


@pytest.mark.parametrize("name", ["ponzi", "hui", "rosca", "P1", "L10"])
def test_N6_no_pack_or_type_name_in_the_builder(name):
    assert name.lower() not in (ROOT / "src" / "evidentia" / "refset.py").read_text(encoding="utf-8").lower()


@pytest.mark.parametrize("spec", [
    {"A": {"side": "maybe", "parts": [{"skim": {}}]}},
    {"A": {"side": "legit", "parts": [{"lottery": {}}]}},
    {"A": {"side": "legit", "parts": [{"skim": {"share": [1, 2, 3]}}]}},
    {"A": {"side": "legit", "parts": [{"skim": {"share": [5, 1]}}]}},
    {"A": {"side": "legit", "parts": [{"skim": {"share": [1, "x"]}}]}},
    {"A": {"side": "legit", "parts": []}},
    {"A": {"side": "legit", "parts": [{"skim": {}, "shop": {}}]}},
    {"A": {"side": "legit", "parts": ["skim"]}},
])
def test_5_6_1_a_bad_recipe_is_refused(tmp_path, spec):
    f = tmp_path / "r.yaml"
    f.write_text(yaml.safe_dump({"types": spec}), encoding="utf-8")
    with pytest.raises(RecipeError):
        load_recipes(f)


def test_5_6_1_a_recipe_keeps_its_ranges_and_draws_them_per_cluster(tmp_path):
    f = tmp_path / "r.yaml"
    f.write_text(yaml.safe_dump({"types": {"A": {"side": "suspect", "parts": [{"skim": {"share": [1, 99]}}]}}}),
                 encoding="utf-8")
    [t] = load_recipes(f)
    assert t == RefType("A", "suspect", (("skim", {"share": [1, 99]}),))
    drawn = {build_cluster(t, s, 1).params[0]["share"] for s in range(8)}
    assert len(drawn) > 1 and all(1 <= x <= 99 for x in drawn)


# ---------- frozen by seed ----------

def test_5_6_1_the_same_recipe_and_seed_give_the_same_ledger_byte_for_byte():
    [t] = [t for t in load_recipes(PACK) if t.id == "P8"]
    a, b, c = build_cluster(t, 3, 6), build_cluster(t, 3, 6), build_cluster(t, 4, 6)
    assert a.led.head() == b.led.head() and a.inflow == b.inflow and a.params == b.params
    assert a.led.head()["hash"] != c.led.head()["hash"]


def test_5_6_1_the_version_is_the_hash_of_what_built_it():
    ts = load_recipes(PACK)
    v = ReferenceSet(ts, 50, 17).version
    assert v == ReferenceSet(load_recipes(PACK), 50, 17).version and v.startswith("refset:")
    other = [RefType(t.id, t.side, ((t.parts[0][0], {**t.parts[0][1], "lag": 2}),) + t.parts[1:])
             if t.id == "P1" else t for t in ts]
    assert len({v, ReferenceSet(other, 50, 17).version, ReferenceSet(ts, 51, 17).version,
                ReferenceSet(ts, 50, 18).version, ReferenceSet(ts, 50, 17, period_days=14).version}) == 5


def test_5_6_1_clusters_are_built_once_from_seeds_zero_up():
    s = ReferenceSet([RefType("A", "legit", (("skim", {}),))], per_type=3, periods=1)
    first = s.clusters("A")
    assert [c.seed for c in first] == [0, 1, 2] and s.clusters("A") is first


# ---------- a tenant apart ----------

def test_5_6_1_each_cluster_is_a_ledger_of_its_own():
    a, b = one("skim"), one("skim")
    assert a.led is not b.led and a.led.db is not b.led.db
    assert (a.led.institution_id, a.led.ledger_kind) == ("inst:ref", "synthetic")


def test_5_6_1_the_tools_read_a_cluster_at_any_age():
    c = one("ring", periods=6, legs=8, level=10)
    tb = Toolbox(c.led)
    early, late = (tb.run(CASE, "growth_curve", {}, c.at_age(k))[0] for k in (1, 5))
    assert 0 < len(early) < len(late)
    assert tb.case(CASE, c.at_age(0)).accounts == frozenset({"acc:op"})


# ---------- same age ----------

def cluster(inflow):
    return RefCluster("A", 0, None, [10 * (k + 1) for k in range(len(inflow))], inflow)


def test_5_6_1_a_live_cluster_is_read_at_the_same_age():
    c = cluster([10, 10, 10, 10])
    assert [c.at_age(k) for k in range(4)] == [10, 20, 30, 40]
    assert c.at_age(4) is None and c.at_age(-1) is None


def test_5_6_1_a_cluster_that_stopped_is_read_at_its_last_live_period():
    c = cluster([10, 10, 10, 1, 0, 0])
    assert c.last_live() == 2 and c.at_age(5) == 30 and c.at_age(9) == 30 and c.at_age(1) == 20


def test_5_6_1_twenty_percent_of_the_median_still_counts_as_live():
    assert cluster([10, 10, 10, 2, 0]).last_live() == 3
    assert cluster([10, 10, 10, 1, 0]).last_live() == 2


def test_5_6_1_the_median_is_of_the_periods_that_had_an_inflow():
    assert cluster([10, 0, 0, 0, 10, 0, 0, 0, 10]).last_live() == 8
    assert cluster([0, 0]).last_live() == -1


def test_5_6_1_a_ring_that_ended_is_read_where_it_ended():
    c = one("ring", periods=6, legs=3, level=10)
    assert c.inflow[3:] == [0, 0, 0] and c.at_age(5) == c.ends[2]


# ---------- the money parts ----------

def test_investors_are_paid_interest_after_the_lag():
    c = one("investors", periods=3, joins=1, deposit=100, rate=10, lag=1)
    assert paid(c, "acc:i00", "acc:op") == [100 * UNIT] and paid(c, "acc:op", "acc:i00") == [10 * UNIT] * 2


def test_investors_after_a_lock_get_principal_and_interest_once():
    c = one("investors", periods=5, joins=1, deposit=100, rate=10, lock=2)
    assert paid(c, "acc:op", "acc:i00") == [120 * UNIT]


def test_investors_grow_and_stop_joining():
    c = one("investors", periods=4, joins=1, grow=1, until=2, deposit=1)
    joined = [f for f, t, _ in transfers(c) if f.startswith("acc:i0") and t == "acc:op"]
    assert len(joined) == 1 + 2


def test_investors_pay_in_again():
    c = one("investors", periods=5, joins=1, deposit=100, rate=0, top_up_every=2, top_up=50)
    assert paid(c, "acc:i00", "acc:op") == [100 * UNIT, 50 * UNIT, 50 * UNIT]


def test_investors_through_an_intermediary_the_operator_pays_first():
    c = one("investors", periods=2, joins=1, deposit=100, rate=10, via=1)
    assert paid(c, "acc:op", "acc:i0via") == [10 * UNIT] and paid(c, "acc:i0via", "acc:i00") == [10 * UNIT]
    assert not paid(c, "acc:op", "acc:i00")
    assert c.led.scan(type_="BusinessProfileVerified")


def test_a_ring_pays_each_leg_the_pot_once():
    c = one("ring", periods=5, legs=3, level=10, fee=0)
    for i in range(3):
        assert paid(c, "acc:op", f"acc:r0{0}_{i}") == [30 * UNIT]
        assert paid(c, f"acc:r00_{i}", "acc:op") == [10 * UNIT] * 3


def test_a_ring_keeps_its_fee():
    c = one("ring", periods=1, legs=4, level=10, fee=5)
    assert paid(c, "acc:op", "acc:r00_0") == [38 * UNIT]


def test_a_bidding_ring_lets_the_legs_that_have_not_won_pay_less():
    c = one("ring", periods=2, legs=3, level=10, kind="bid", discount=10, fee=0)
    assert paid(c, "acc:r00_0", "acc:op") == [9 * UNIT, 10 * UNIT]
    assert paid(c, "acc:r00_2", "acc:op") == [9 * UNIT, 9 * UNIT]
    assert paid(c, "acc:op", "acc:r00_0") == [27 * UNIT]


def test_a_fake_ring_pays_a_premium_over_what_was_paid_in():
    c = funded("ring", periods=1, legs=3, level=10, premium=10)
    assert paid(c, "acc:op", "acc:r10_0") == [33 * UNIT]
    assert paid(one("ring", periods=1, legs=3, level=10, premium=10), "acc:op", "acc:r00_0") == [30 * UNIT]


def test_a_ring_whose_operator_holds_the_first_leg():
    c = one("ring", periods=3, legs=3, level=10, op_first=1, fee=0)
    assert not paid(c, "acc:r00_0", "acc:op") and not paid(c, "acc:op", "acc:r00_0")
    assert paid(c, "acc:op", "acc:r00_1") == paid(c, "acc:op", "acc:r00_2") == [30 * UNIT]   # its share goes in
    assert sum(paid(c, to="acc:op")) == sum(paid(c, "acc:op")) == 60 * UNIT    # over the cycle it is even


def test_an_investor_scheme_can_start_from_a_circle_bigger_than_who_joins_later():
    c = one("investors", periods=3, start=4, joins=1, deposit=10, rate=0)
    assert len(paid(c, to="acc:op")) == 4 + 1 + 1
    assert len(paid(one("investors", periods=3, joins=2, deposit=10, rate=0), to="acc:op")) == 2 * 3


def test_a_leg_that_stops_after_it_won():
    c = one("ring", periods=3, legs=3, level=10, stops=1, fee=0)
    assert paid(c, "acc:r00_2", "acc:op") == [10 * UNIT]
    assert paid(c, "acc:r00_1", "acc:op") == [10 * UNIT] * 3


def test_new_rings_open_on_a_schedule_up_to_a_number():
    c = one("ring", periods=4, legs=3, level=10, every=1, rings=2)
    accs = {t for _, t, _ in transfers(c) if t.startswith("acc:r0")}
    assert {a.split("_")[0] for a in accs} == {"acc:r00", "acc:r01"}


def test_rings_may_share_legs():
    c = one("ring", periods=2, legs=4, level=10, every=1, rings=2, shared=1)
    assert len(paid(c, "acc:r00_0", "acc:op")) == 2 + 1                   # its own ring twice, the new one once
    assert not paid(c, "acc:r01_0", "acc:op") and paid(c, "acc:r01_2", "acc:op")


def test_a_shop_pays_its_supplier_a_share():
    c = one("shop", periods=2, buyers=4, spend=10, supplier=50, verified=1)
    assert paid(c, "acc:op", "acc:s0sup") == [20 * UNIT] * 2
    assert {e["payload"]["party_id"] for e in c.led.scan(type_="BusinessProfileVerified")} == {"party:op",
                                                                                               "party:s0sup"}


def test_a_fund_collects_every_four_periods_and_pays_vendors_and_a_member():
    c = one("fund", periods=5, members=2, monthly=10, vendors=50, payout_every=4)
    assert paid(c, "acc:f00", "acc:op") == [10 * UNIT] * 2
    assert paid(c, "acc:op", "acc:f0vendor") == [10 * UNIT] * 2
    assert paid(c, "acc:op", "acc:f00") == [20 * UNIT]


def test_a_charity_pays_its_beneficiaries_a_share():
    c = one("charity", periods=1, donors=4, gift=10, beneficiaries=2, share=50)
    assert paid(c, "acc:op", "acc:c0ben0") == [10 * UNIT] and paid(c, "acc:op", "acc:c0ben1") == [10 * UNIT]


def test_a_skim_moves_a_share_of_the_balance_out_from_a_period():
    c = funded("skim", periods=3, share=10, **{"from": 1})
    assert paid(c, "acc:op", "acc:s1out") == [10 * UNIT, 9 * UNIT]


def test_an_account_pays_at_most_its_balance():
    c = one("investors", periods=3, joins=1, until=1, deposit=100, rate=2000, lag=1)
    out = paid(c, "acc:op", "acc:i00")
    assert out == [100 * UNIT]                                         # all it had; then nothing is left to pay


def test_the_inflow_counts_payments_into_the_operator_from_the_cluster_only():
    c = one("investors", periods=2, joins=1, until=1, deposit=100, rate=0)
    assert c.inflow == [100 * UNIT, 0]                                 # its own opening balance is not counted


# ---------- ties between people (builder version 2) ----------

def devices(c):
    out = {}
    for e in c.led.scan(type_="DeviceBound"):
        out.setdefault(e["payload"]["device_id"], set()).add(e["payload"]["account_id"])
    return out


def test_a_ring_operator_collects_every_ring_before_paying_out():
    """With all money in first, a fake ring pays its premium from the newer ring: the cap does not hide it."""
    c = one("ring", periods=2, legs=3, level=10, premium=10, every=1, rings=2)
    assert paid(c, "acc:op", "acc:r00_0") == [30 * UNIT]                   # period 0: one ring, nothing else in
    assert paid(c, "acc:op", "acc:r00_1") == [33 * UNIT]                   # period 1: ring 1's money pays the premium


def test_a_sham_intermediary_shares_the_operator_device():
    c = one("investors", periods=2, joins=1, deposit=100, rate=10, via=1)
    assert {"acc:op", "acc:i0via"} in devices(c).values()
    assert not devices(one("investors", periods=2, joins=1, deposit=100, rate=10))


def test_a_shop_owner_moves_part_of_the_margin_to_a_personal_account_on_the_same_device():
    c = one("shop", periods=1, buyers=4, spend=10, supplier=50, owner=50)
    assert paid(c, "acc:op", "acc:s0own") == [10 * UNIT]                   # half of the 20 left after the supplier
    assert {"acc:op", "acc:s0own"} in devices(c).values()
    assert not paid(one("shop", periods=1, buyers=4, spend=10), "acc:op", "acc:s0own")


@pytest.mark.parametrize("ties,pairs", [(100, 3), (50, 1), (0, 0)])
def test_fund_members_who_knew_one_another_share_a_device_in_pairs(ties, pairs):
    c = one("fund", periods=1, members=6, monthly=10, ties=ties)
    shared = [a for a in devices(c).values() if len(a) == 2]
    assert len(shared) == pairs
    assert all(a <= {f"acc:f0{i}" for i in range(6)} for a in shared)
