"""The Ponzi pack's ring builder and cluster period (part 6, 4.1 and 4.4; 6.T10–T12, T15, T29, T33, T34).

The oracle is the core's gate of part 2 on rings labelled by hand: the builder has to find the same rings from the
money alone."""

from fractions import Fraction
from pathlib import Path

import pytest

from evidentia.packapi import View
from evidentia.packs import audit_source, load_code
from evidentia.rings import ring_gate

from .test_rings import TABLE, Rings, bid, fixed

ROOT = Path(__file__).resolve().parent.parent
CODE_PATH = ROOT / "packs/ponzi/code.py"
code = load_code(str(CODE_PATH))
S = 1000


def build(make, step=7, until=None, opening=1_000_000):
    r = Rings(opening=opening)
    make(r)
    base_run(r, step, until)
    return r


def base_run(r, step, until):
    from evidentia.world import period_of
    base = period_of(r.b.world().today, step)
    for week in range(max(r.weeks) + 1 if until is None else until):
        for fn in r.weeks.get(week, []):
            fn()
        r.b.days(step)
    r.b.people("later")
    from evidentia.rings import Ring
    r.list = [Ring(n, base + x["start"], step, S, frozenset(x["ids"]), x["merged"]) for n, x in r.rings.items()]
    return r


def rebuild(r, days=None):
    return code.reconstruct_rosca(View(r.net()), days)


def test_G8_the_pack_code_passes_its_own_audit():
    assert audit_source(CODE_PATH.read_text(encoding="utf-8")) == []


SAME_AS_HAND = [t for t in TABLE if t[0] not in ("three real rings", "the same among four")]


@pytest.mark.parametrize(("name", "make", "cross", "imb", "deficit", "on"), SAME_AS_HAND, ids=[t[0] for t in SAME_AS_HAND])
def test_4_4_the_builder_finds_what_was_labelled_by_hand(name, make, cross, imb, deficit, on):
    r = build(make)
    out = rebuild(r)
    hand = ring_gate(r.net(), [r.list])
    g = out["gate"]
    assert out["period_days"] == 7
    assert g["on"] == hand.on == on, (name, g["why_off"])
    assert len(out["readings"][0]) == len(r.list)
    built = out["readings"][0][0].transfers
    assert built == r.list[0].transfers, name
    assert (g["cross"], g["imbalance"], g["deficit"]) == (hand.now.cross, hand.now.imbalance, hand.now.deficit)


def test_4_4_rings_with_one_start_and_one_level_are_one_ring():
    """Step 3: they cannot be told apart. Three real rings of 10, 20 and 15 legs opened the same week at the same
    level are read as one ring. merged_rings is the median payouts per period: three for weeks 1–9, two for
    10–14, one for 15–19, so 2. Their pots differ, so the merged-ring rule switches the gate off
    (6.Q6). Labelled by hand, part 2 has them on."""
    r = build(lambda r: (fixed(r, "a", 10, op=True), fixed(r, "b", 20), bid(r, "c", 15)))
    out = rebuild(r)
    assert len(out["readings"][0]) == 1
    assert out["findings"][0]["attributes"]["merged_rings"] == 2
    assert "cross" in out["gate"]["why_off"]


def test_T10_two_real_rings_same_start_same_level_operator_first():
    for make in (lambda r: (fixed(r, "a", 10, op=True), fixed(r, "b", 10, op=True)),
                 lambda r: (bid(r, "a", 12), bid(r, "b", 12))):
        r = build(make)
        out = rebuild(r)
        assert out["findings"][0]["attributes"]["merged_rings"] == 2
        assert out["gate"]["on"], out["gate"]["why_off"]


def two_fakes_trading(r, share):
    """Two rings opened the same week at the same level; each winner of ring a is paid `share` more, taken from
    the winner of ring b in the same week."""
    for name in ("a", "b"):
        r.add(name, 10)
    for k in range(10):
        for i in range(10):
            r.pay_in("a", k, f"a{i}", S)
            r.pay_in("b", k, f"b{i}", S)
        pot = 10 * S * 97 // 100
        r.pay_out("a", k, f"a{k}", pot + pot * share // 100)
        r.pay_out("b", k, f"b{k}", pot - pot * share // 100)


def test_T11_two_fake_rings_moving_12_percent_between_them_are_off():
    r = build(lambda r: two_fakes_trading(r, 12))
    out = rebuild(r)
    assert not out["gate"]["on"]
    assert "cross" in out["gate"]["why_off"]
    assert Fraction(6, 100) <= out["gate"]["cross"] <= Fraction(10, 100)


def test_T12_one_player_in_three_rings_of_different_levels():
    def make(r):
        for name, level in (("a", S), ("b", 2 * S), ("c", 5 * S)):
            r.add(name, 10)
            for k in range(6):
                for i in range(10):
                    who = "p" if i == 0 else f"{name}{i}"
                    r.pay_in(name, k, who, level)
                r.pay_out(name, k, "p" if k == 0 else f"{name}{k}", 10 * level * 97 // 100)
    r = build(make)
    ss = [s for s in code.streams(View(r.net()).money(), 7) if s.unit == "party:p"]
    assert sorted(s.level for s in ss) == [S, 2 * S, 5 * S]
    out = rebuild(r)
    assert len(out["readings"][0]) == 3
    assert out["gate"]["on"], out["gate"]["why_off"]


def test_T15_steady_monthly_buyers_are_not_a_ring():
    def make(r):
        r.add("shop", 0)
        for k in range(8):
            for i in range(12):
                r.pay_in("shop", k, f"c{i}", 500 * S)
            r.pay_out("shop", k, "supplier", 4_000 * S)
    r = build(make, step=30)
    out = rebuild(r)
    assert out["period_days"] == 30
    assert out["readings"][0] == []
    assert not out["gate"]["on"]


def test_T29_a_monthly_ring_has_a_30_day_period_and_its_gate_is_on():
    r = build(lambda r: fixed(r, "a", 12), step=30)
    out = rebuild(r)
    assert code.cluster_period(View(r.net())) == 30
    assert out["period_days"] == 30
    assert out["gate"]["on"], out["gate"]["why_off"]
    r = build(lambda r: fixed(r, "a", 12), step=14)
    assert code.cluster_period(View(r.net())) == 14


def test_4_1_too_few_repeat_payers_means_a_7_day_period():
    r = build(lambda r: fixed(r, "a", 9), step=30)
    assert code.cluster_period(View(r.net())) == 7


def test_T33_a_gate_on_now_but_not_a_period_ago_is_transient():
    """One early overpay keeps cross above 5% until enough payouts dilute it; the period it first drops below,
    the gate is transient and still off (10.Q2)."""
    def make(over):
        def go(r):
            r.add("a", 10)
            for k in range(10):
                for i in range(10):
                    r.pay_in("a", k, f"a{i}", S)
                pot = 10 * S * 97 // 100
                r.pay_out("a", k, f"a{k}", pot + (over if k == 1 else 0))
        return go
    seen = []
    for until in range(4, 11):
        r = build(make(2_000), until=until)
        g = rebuild(r)["gate"]
        seen.append((g["on"], g["transient"]))
    assert (False, True) in seen
    first = seen.index((False, True))
    assert all(not on for on, _ in seen[:first])
    assert seen[first + 1][0]


def test_T34_a_real_change_of_hands_keeps_the_gate_on():
    r = build(lambda r: fixed(r, "a", 10, swap=4))
    out = rebuild(r)
    assert out["gate"]["on"], out["gate"]["why_off"]
    assert out["findings"][0]["attributes"]["replaced_legs"] == 1
    assert out["findings"][0]["attributes"]["added_legs"] == 0


def test_4_4_a_ring_that_adds_legs_is_off():
    r = build(lambda r: fixed(r, "a", 10, extra=(2, 2)))
    out = rebuild(r)
    assert not out["gate"]["on"] and out["findings"][0]["attributes"]["added_legs"] == 2


def test_4_4_findings_carry_the_figures_and_the_unexplained_money():
    r = build(lambda r: (fixed(r, "a", 10), r.pay_in("a", 3, "stranger", 7 * S)))
    out = rebuild(r)
    f = out["findings"][0]
    assert f["kind"] == "rotating_group"
    a = f["attributes"]
    assert a["legs"] == 10 and a["leg_amount"] == S and a["period_days"] == 7 and a["merged_rings"] == 1
    assert a["unmatched_amount"] >= 7 * S
    assert not a["ambiguous"]


# ---------- each step on hand-made money (no ledger) ----------

from datetime import date, timedelta

from evidentia.packapi import Money

D0 = date(2026, 1, 5)                                     # a Monday: period boundaries fall on it
N = [0]


def mv(way, unit, amount, week, day=0):
    N[0] += 1
    d = D0 + timedelta(days=7 * week + day)
    return Money(f"t:{N[0]}", way, unit, amount, d, N[0])


class FakeView:
    def __init__(self, money):
        self._m = money
        self.readings = None

    def money(self, cutoff=None):
        return list(self._m)

    def ring_gate(self, readings):
        self.readings = readings
        return {"on": True, "transient": False, "cross": 0, "imbalance": 0, "deficit": 0, "coverage": 1,
                "added_legs": 0, "periods_on": 2, "why_off": [], "no_added_leg": True}

    def ring_books(self, drafts):
        return {d.id: {"legs": 0, "added_legs": 0, "replaced_legs": 0, "operator_legs": 0, "is_ring": True,
                       "periods": 0} for d in drafts}


def ring_money(n=10, level=S, weeks=10, start=0, prefix="u", fee=97):
    out = []
    for k in range(weeks):
        for i in range(n):
            out.append(mv("in", f"{prefix}{i}", level, start + k))
        out.append(mv("out", f"{prefix}{k % n}", n * level * fee // 100, start + k, day=1))
    return out


def one_stream(pays, wins=(), level=S):
    st = code.Stream("u", level)
    for k in pays:
        st.pays[k].append(mv("in", "u", level, k))
    st.wins |= set(wins)
    return st


def test_4_4_step_1_a_stream_is_one_unit_at_one_level_once_a_period():
    ms = [mv("in", "u", S, 0), mv("in", "u", 1500, 1), mv("in", "u", 600, 2), mv("in", "u", 1700, 3),
          mv("in", "u", S, 4), mv("in", "u", S, 4), mv("in", "v", 5 * S, 0)]
    ss = code.streams(ms, 7)
    k0 = code.period_of(D0, 7)
    mine = sorted((s.level, [k - k0 for k in sorted(s.pays)]) for s in ss if s.unit == "u")
    # 1500 fits 1000 (≤ 1.6×); 600 is under 0.62×; 1700 over 1.6×; two payments in week 4 are two legs
    assert mine == [(600, [2]), (S, [0, 1, 4]), (S, [4]), (1700, [3])]
    ms = [mv("in", "u", S, 0), mv("in", "u", 5 * S, 1)]
    assert sorted(s.level for s in code.streams(ms, 7)) == [S, 5 * S]
    assert code.streams([mv("out", "u", S, 0)], 7) == []


def test_4_4_step_2_a_regular_stream():
    assert one_stream([0, 1, 2, 4, 5, 7, 8, 9]).regular()              # 8 of 10
    assert not one_stream([0, 1, 4, 5, 8, 9]).regular()                # 6 of 10
    assert not one_stream([3]).regular()                               # one period is not a stream
    assert one_stream([0, 1, 4], wins=[2, 3]).regular()                # a win inside the span counts as paid
    assert not one_stream([0, 4], wins=[6, 7, 8]).regular()            # wins after the last payment do not
    assert one_stream([0, 1, 2, 3, 4], wins=[19]).regular()            # a leg that quit, then took its turn


def test_4_4_wins_are_payouts_of_two_levels_or_more():
    ss = code.streams([mv("in", "u", S, 0), mv("in", "u", S, 1)], 7)
    code._mark_wins(ss, {"u": [mv("out", "u", 1500, 0), mv("out", "u", 2 * S, 1)]}, 7)
    assert ss[0].wins == {code.period_of(D0 + timedelta(days=7), 7)}


def test_4_4_step_3_four_streams_at_one_start_and_level_make_a_ring():
    def st(unit, level, pays):
        s = one_stream(pays, level=level)
        s.unit = unit
        return s
    four = [st(f"u{i}", S + 100 * i, [0, 1]) for i in range(4)]       # 1000..1300: within 1.3×
    assert [len(g.members) for g in code._group(four)] == [4]
    wide = [st(f"u{i}", S + 200 * i, [0, 1]) for i in range(4)]       # 1000..1600: not
    assert code._group(wide) == []
    assert code._group(four[:3]) == []


def test_4_4_step_5_later_legs_join_at_the_ring_level_while_it_runs():
    ring = [one_stream(range(10)) for _ in range(4)]
    g = code.Group(0, S, ring)
    near, far, after, same = (one_stream(range(3, 10), level=1200), one_stream(range(3, 10), level=1300),
                              one_stream(range(12, 15)), one_stream(range(10)))
    code._late_legs([g], [near, far, after, same], {}, 7)
    assert near in g.members and far not in g.members and after not in g.members and same not in g.members


def test_4_4_step_6_a_leg_wins_once_and_only_a_pot_of_two_levels():
    money = ring_money(n=5, weeks=4) + [mv("in", f"u{i}", S, 4) for i in range(5)]
    money += [mv("out", "u0", 5 * S * 97 // 100, 4, day=2), mv("out", "u4", 1500, 4, day=2)]
    ss = code.streams(money, 7)
    g = code.Group(code.period_of(D0, 7), S, ss)
    won, tie = code._assign([g], code._wins_of(money, 7), 7, flip=False)
    # u0 already won; u4 still has its turn, but 1500 is under two levels
    assert sorted(m.unit for m in won[0]) == ["u0", "u1", "u2", "u3"] and not tie


def test_4_4_step_6_two_equally_near_rings_give_two_readings():
    """Unit p holds a leg in ring a (level 1000) and in ring b (level 2000). Its one pot of 7500 in week 0 is
    2500 from what each ring has to pay out that week (5000 and 10000)."""
    money = ring_money(n=5, weeks=5, prefix="a") + ring_money(n=5, level=2 * S, weeks=5, prefix="b")
    k0 = code.period_of(D0, 7)
    money = [Money(m.id, m.way, "p" if m.unit in ("a0", "b0") else m.unit, m.amount, m.date, m.at) for m in money
             if not (m.way == "out" and code.period_of(m.date, 7) == k0)]
    money.append(mv("out", "p", 7500, 0, day=1))
    view = FakeView(money)
    out = code.reconstruct_rosca(view, 7)
    assert len(view.readings) == 2
    assert out["findings"][0]["attributes"]["ambiguous"]


def test_4_4_step_7_payouts_in_60_percent_of_periods_after_the_first():
    def group_with_wins(win_weeks):
        money = [mv("in", f"u{i}", S, k) for k in range(6) for i in range(4)]
        ss = code.streams(money, 7)
        k0 = code.period_of(D0, 7)
        return code.Group(k0, S, ss), [mv("out", "u0", 4 * S, k) for k in win_weeks]
    g, won = group_with_wins([1, 2, 3])                                 # 3 of the 5 later periods
    assert code._is_ring(g, won, 7)
    g, won = group_with_wins([1, 2])                                    # 2 of 5
    assert not code._is_ring(g, won, 7)
    g, won = group_with_wins([0, 1, 2])                                 # the first period does not count
    assert not code._is_ring(g, won, 7)


def test_4_4_merged_rings_is_the_median_after_the_first_period():
    money = [mv("in", f"u{i}", S, k) for k in range(4) for i in range(4)]
    g = code.Group(code.period_of(D0, 7), S, code.streams(money, 7))
    won = [mv("out", "u0", 4 * S, 1), mv("out", "u1", 4 * S, 1), mv("out", "u2", 4 * S, 2),
           mv("out", "u3", 4 * S, 2), mv("out", "u0", 4 * S, 3)]
    assert code._merged(g, won, 7) == 2                                 # [2, 2, 1]; with week 0: [0, 2, 2, 1] -> 1


def test_4_4_sporadic_payers_at_the_ring_level_are_not_legs():
    money = ring_money() + [mv("in", f"x{i}", S, w) for i in range(4) for w in (0, 6)]
    out = code.reconstruct_rosca(FakeView(money), 7)
    (ring,) = out["readings"][0]
    assert not any(m.id in ring.transfers for m in money if m.unit.startswith("x"))


def test_4_1_only_payments_into_the_cluster_set_the_period():
    money = [mv("in", f"u{i}", S, 5 * k) for k in range(4) for i in range(10)]          # every 35 days
    money += [mv("out", f"u{i}", S, k) for k in range(20) for i in range(10)]          # paid every week
    assert code.cluster_period(FakeView(money)) == 30
