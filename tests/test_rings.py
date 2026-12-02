"""Rings, their gate and same_ring_period (part 2 section 7; 2.T7, 2.T28, 2.T29, 10.Q1, 10.Q2)."""

from fractions import Fraction

import pytest

from evidentia.funded_by import all_methods, funded_by
from evidentia.rings import Ring, attach, books, measure, plan, ring_gate
from evidentia.world import period_of

from .bank import Bank

S = 1000


class Rings:
    """Writes rings week by week. Every step of a week is a function of (week)."""

    def __init__(self, opening=0):
        self.b = Bank(hours=0.01)
        self.b.people("boss", "boss2")
        if opening:
            self.b.pay("ext:own", "acc:boss", opening)
        self.weeks: dict[int, list] = {}
        self.rings: dict[str, dict] = {}
        self.known: set[str] = set()

    def at(self, week, fn):
        self.weeks.setdefault(week, []).append(fn)

    def add(self, name, legs, start=0, length=None, merged=1):
        """legs: week -> [(payer, amount)], wins: week -> [(winner, amount)]."""
        self.rings[name] = {"start": start, "ids": set(), "merged": merged}
        return name

    def who(self, *names):
        new = [n for n in names if n not in self.known]
        self.known |= set(new)
        self.b.people(*new)

    def pay_in(self, ring, week, who, amount, to="boss"):
        def go():
            self.who(who)
            self.rings[ring]["ids"].add(self.b.pay(f"acc:{who}", f"acc:{to}", amount))
        self.at(week, go)

    def pay_out(self, ring, week, who, amount, frm="boss"):
        def go():
            self.who(who)
            self.rings[ring]["ids"].add(self.b.pay(f"acc:{frm}", f"acc:{who}", amount))
        self.at(week, go)

    def run(self, until=None):
        base = period_of(self.b.world().today)
        for week in range(max(self.weeks) + 1 if until is None else until):
            for fn in self.weeks.get(week, []):
                fn()
            self.b.days(7)
        self.b.people("later")                                     # something is recorded in the week after
        self.list = [Ring(n, base + r["start"], 7, S, frozenset(r["ids"]), r["merged"]) for n, r in self.rings.items()]
        return self

    def net(self, **kw):
        return self.b.net("boss", **kw)

    def gate(self, rings=None):
        return ring_gate(self.net(), [rings or self.list])


def fixed(r, name, n, op=False, fee=3, start=0, quits=None, prem=None, extra=None, swap=None, length=None):
    """Everybody pays S every week, the winner too; the pot less the fee goes out. Legs are <name>0..n-1; with op the
    first leg is the operator's and wins the first week."""
    r.add(name, n, start)
    legs = [f"{name}{i}" for i in range(n)]
    for k in range(length or n):
        for i, who in enumerate(legs):
            if (op and i == 0) or (quits is not None and i == n - 1 and k >= quits):
                continue
            if swap and i == n - 1 and k >= swap:
                who += "s"
            r.pay_in(name, start + k, who, S)
        for e in range(extra[1] if extra and k >= extra[0] else 0):
            r.pay_in(name, start + k, f"{name}e{e}", S)
        if op and k == 0:
            continue
        pot = n * S * (100 - fee if prem is None else 100 + prem) // 100
        w = legs[k % n] + ("s" if swap and k % n == n - 1 and k >= swap else "")
        r.pay_out(name, start + k, w, pot)
    return name


def bid(r, name, n, disc=15, fee=3, start=0):
    """Bidding ring, the operator holds a leg and wins first. A leg that has won pays in full, the others at a discount."""
    r.add(name, n, start)
    legs = [f"{name}{i}" for i in range(n)]
    for k in range(n):
        pot = S if k else 0
        for i in range(1, n):
            if k and i == k:
                continue
            a = S if 0 < i < k else S * (100 - disc) // 100
            r.pay_in(name, start + k, legs[i], a)
            pot += a
        if k:
            r.pay_out(name, start + k, legs[k], pot * (100 - fee) // 100)


def three(r):
    fixed(r, "a", 10, op=True)
    fixed(r, "b", 20)
    bid(r, "c", 15)


def four(r):
    fixed(r, "a", 10, quits=5)
    fixed(r, "b", 20)
    fixed(r, "c", 15, op=True)
    fixed(r, "d", 10)


def fakes(prem):
    return lambda r: fixed(r, "a", 12, prem=prem)


TABLE = [
    ("10 legs", lambda r: fixed(r, "a", 10), 0, 0, 0, True),
    ("10 legs, operator first", lambda r: fixed(r, "a", 10, op=True), 0, 0, 0, True),
    ("bidding 15, operator first", lambda r: bid(r, "a", 15), 0.3, 0.9, 0, True),
    ("three real rings", three, 0.1, 0.3, 0, True),
    ("20 legs, one quits", lambda r: fixed(r, "a", 20, quits=10), 1.0, 2.6, 0, True),
    ("10 legs, one quits", lambda r: fixed(r, "a", 10, quits=5), 3.6, 5.3, 2.1, False),
    ("the same among four", four, 0.4, 0.6, 0, True),
    ("fake, 3% over", fakes(3), 2.9, 3.0, 2.9, False),
    ("fake, 5% over", fakes(5), 4.8, 5.0, 4.8, False),
    ("fake, 10% over", fakes(10), 9.1, 10.0, 9.1, False),
]


@pytest.mark.parametrize(("name", "make", "cross", "imb", "deficit", "on"), TABLE, ids=[t[0] for t in TABLE])
def test_T7_table_of_section_7_3(name, make, cross, imb, deficit, on):
    r = Rings(opening=1_000_000)
    make(r)
    r.run()
    f = measure(r.net(), r.list, r.b.world().today)
    got = [float(x) * 100 for x in (f.cross, f.imbalance, f.deficit)]
    assert all(abs(a - b) <= 0.1 for a, b in zip(got, (cross, imb, deficit), strict=True)), (name, got)
    assert f.on == on, (name, f.why_off)


def test_T7_without_the_operator_rule_the_gate_is_wrongly_off():
    r = Rings(opening=1_000_000)
    fixed(r, "a", 10, op=True)
    r.run()
    ring = r.list[0]
    f = measure(r.net(), [Ring(ring.id, ring.start, 7, S, ring.transfers, merged=0)], r.b.world().today)
    assert abs(float(f.cross) * 100 - 7.2) <= 0.1 and abs(float(f.imbalance) * 100 - 17.0) <= 0.1 and not f.on


def test_T28_a_fake_ring_adds_legs():
    r = Rings(opening=1_000_000)
    fixed(r, "a", 10, extra=(2, 2))
    r.run()
    g = r.gate()
    assert not g.on and "added_legs" in g.now.why_off and g.now.added_legs == 2


def test_T29_a_leg_really_changes_hands():
    r = Rings(opening=1_000_000)
    fixed(r, "a", 10, swap=4)
    r.run()
    g = r.gate()
    assert g.on and g.now.added_legs == 0
    assert books(r.net(), r.list)[0].replaced == 1


def test_10Q1_the_winner_of_a_week_has_not_stopped():
    """A newcomer who starts in the week a leg wins did not take its place."""
    r = Rings(opening=1_000_000)
    r.add("a", 5)
    for k in range(5):
        for i in range(5):
            if i != k:
                r.pay_in("a", k, f"a{i}", S)
        if k == 4:
            r.pay_in("a", k, "new", S)
        r.pay_out("a", k, f"a{k}", 4 * S * 97 // 100)
    r.run()
    assert books(r.net(), r.list)[0].added == 1


def test_winner_who_does_not_pay_in_its_own_week_is_still_a_leg():
    r = Rings()
    r.add("a", 6)
    for k in range(6):
        for i in range(6):
            if i != k:
                r.pay_in("a", k, f"a{i}", S)
        r.pay_out("a", k, f"a{k}", 5 * S * 97 // 100)
    r.run()
    b = books(r.net(), r.list)[0]
    assert (b.added, b.replaced) == (0, 0) and r.gate().on


def test_paying_late_is_not_a_new_leg_but_paying_twice_for_good_is():
    r = Rings(opening=1_000_000)
    r.add("a", 5)
    for k in range(5):
        for i in range(5):
            if (k, i) != (1, 3):
                r.pay_in("a", k, f"a{i}", S)
        if k == 2:
            r.pay_in("a", k, "a3", S)                              # last week's money
        r.pay_out("a", k, f"a{k}", 5 * S * 97 // 100)
    r.run()
    assert books(r.net(), r.list)[0].added == 0
    r2 = Rings(opening=1_000_000)
    fixed(r2, "a", 5)
    r2.pay_in("a", 2, "a3", S)
    r2.run()
    assert books(r2.net(), r2.list)[0].added == 1


def test_10Q2_one_good_week_is_transient():
    """Money beside the ring: coverage was under 80% a week ago, over it now."""
    r = Rings(opening=1_000_000)
    r.add("a", 5)
    for k in range(6):
        for i in range(6):
            r.pay_in("a", k, f"a{i}", S)
        r.pay_out("a", k, f"a{k}", 6 * S * 98 // 100)
    r.at(0, lambda: r.b.pay("acc:a0", "acc:boss", 16_000))
    r.run()
    g = r.gate()
    assert g.now.on and g.before.why_off == ["coverage"] and g.transient and not g.on


def test_one_payout_per_leg_and_only_to_legs():
    r = Rings(opening=1_000_000)
    fixed(r, "a", 10, length=10)
    for k in range(10):
        r.pay_out("a", k, "a0", 5 * S)                             # a0 wins again and again
        r.pay_out("a", k, "friend", 4 * S)                         # never paid in
    r.run()
    b = books(r.net(), r.list)[0]
    assert len([u for rows in b.won.values() for u, _ in rows if u == "party:a0"]) == 1
    assert not any(u == "party:friend" for rows in b.won.values() for u, _ in rows)
    g = r.gate()
    assert not g.on and "coverage" in g.now.why_off


def test_money_beside_the_rings_lowers_coverage():
    r = Rings(opening=1_000_000)
    fixed(r, "a", 10)
    for k in range(10):
        for i in range(10):
            r.at(k, lambda i=i: r.b.pay(f"acc:a{i}", "acc:boss", 700))
    r.run()
    g = r.gate()
    assert not g.on and g.now.why_off == ["coverage"]


def test_regular_customers_are_not_a_ring():
    r = Rings()
    r.add("a", 5)
    for k in range(6):
        for i in range(5):
            r.pay_in("a", k, f"a{i}", S)
    r.pay_out("a", 3, "a0", 3 * S)
    r.run()
    g = r.gate()
    assert not g.on and "not_a_ring" in g.now.why_off


def test_two_equal_readings_count_at_their_worse_side():
    r = Rings(opening=1_000_000)
    fixed(r, "a", 10)
    fixed(r, "b", 10, prem=9)
    r.run()
    a, b = r.list
    good = ring_gate(r.net(), [[a]])
    assert good.on
    both = ring_gate(r.net(), [[a], [a, b]])
    assert not both.on and both.now.cross == ring_gate(r.net(), [[a, b]]).now.cross


def test_merged_rings_show_money_moved_between_them():
    """Two rings read as one; 25% of one pot is paid out of the other."""
    r = Rings(opening=1_000_000)
    r.add("a", 20, merged=2)
    for k in range(10):
        for i in range(20):
            r.pay_in("a", k, f"a{i}", S)
        r.pay_out("a", k, f"a{k}", 10 * S * 72 // 100)
        r.pay_out("a", k, f"a{10 + k}", 10 * S * 122 // 100)
    r.run()
    f = measure(r.net(), r.list, r.b.world().today)
    assert f.cross == Fraction(25, 194) and "cross" in f.why_off


def test_merged_rings_allow_one_operator_leg_each():
    r = Rings()
    r.add("a", 20, merged=2)
    for k in range(10):
        for i in range(2, 20):
            r.pay_in("a", k, f"a{i}", S)
        if k:
            for j in (2 * k, 2 * k + 1):
                r.pay_out("a", k, f"a{j}", 10 * S * 97 // 100)
    r.run()
    g = r.gate()
    assert g.on and g.now.cross == 0


def test_the_running_week_is_not_judged():
    r = Rings()
    fixed(r, "a", 10)
    r.run(until=6)
    for i in range(10):
        r.b.pay(f"acc:a{i}", "acc:boss", S)                        # week 7 has begun: money in, nothing out yet
    assert r.gate().on


# ---------- allocation ----------

def test_gate_on_winners_are_paid_by_their_own_week_in_every_method():
    r = Rings(opening=50_000)
    three(r)
    for k in range(1, 14):
        r.at(k, lambda: r.b.pay("acc:boss", "ext:shop", 700))       # the operator's own spending
    r.run()
    net = r.net()
    assert attach(net, [r.list]).on
    pl = plan(net, r.list)
    res = all_methods(net, rings=pl, pack="ponzi@1", finding_version=1)
    seen = []
    for m in res.values():
        seen.append({i: sorted((x["source"], x["amount"]) for x in p.rows() if x["allocation_method"]) for i, p in m.payments.items()})
        for i, p in m.payments.items():
            if i in pl.payouts and pl.payouts[i][0] == "b":
                assert all(e.ring and pl.tag[e.src.id] == pl.payouts[i] for e in p.edges)
    assert seen[0] == seen[1] == seen[2]                            # steps 1 and 2 are shared
    plain = all_methods(net)
    assert all(res[m].key != plain[m].key for m in res)


def test_step_2_conserves_balances_and_sources():
    r = Rings(opening=50_000)
    fixed(r, "a", 10, op=True)
    bid(r, "b", 8)
    for k in range(10):                                             # ring money is moved to the second account of the cluster
        r.at(k, lambda: r.b.pay("acc:boss", "acc:boss2", 3 * S))
        r.at(k, lambda: r.b.pay("acc:boss2", "acc:boss", 2 * S))
        r.pay_in("a", k, f"a{1 + k % 9}", 1, to="boss2")
    r.run()
    net = r.b.net("boss", "boss2")
    pl = plan(net, r.list)
    for m in all_methods(net, rings=pl).values():
        for a, lots in m.lots.items():
            assert sum(x.amount for x in lots) == r.b.bal[a]
        used = {s: 0 for s in m.sources}
        for p in m.payments.values():
            assert sum(e.amount for e in p.edges) == p.amount
            for e in p.edges:
                used[e.src.id] += e.amount
        for lots in m.lots.values():
            for x in lots:
                used[x.src.id] += x.amount
        assert used == m.sources


def test_ring_money_in_another_account_is_swapped_not_lost():
    r = Rings(opening=50_000)
    r.add("a", 5)
    for k in range(5):
        for i in range(5):
            r.pay_in("a", k, f"a{i}", S, to="boss2")
        r.pay_out("a", k, f"a{k}", 5 * S * 97 // 100, frm="boss")
    r.run()
    net = r.b.net("boss", "boss2")
    pl = plan(net, r.list)
    for m in all_methods(net, rings=pl).values():
        for i, tag in pl.payouts.items():
            assert all(e.ring and pl.tag[e.src.id] == tag for e in m.payments[i].edges)
        assert {a: sum(x.amount for x in lots) for a, lots in m.lots.items()} == {a: r.b.bal[a] for a in m.lots}


def test_a_payout_before_any_contribution_is_not_matched():
    r = Rings(opening=50_000)
    r.add("a", 5)
    for k in range(5):
        r.pay_out("a", k, f"a{k}", 5 * S * 97 // 100)
        for i in range(5):
            r.pay_in("a", k, f"a{i}", S)
    r.run()
    net = r.net()
    pl = plan(net, r.list)
    res = funded_by(net, "fifo", rings=pl)
    first = next(p for i, p in res.payments.items() if pl.payouts.get(i, (0, 0))[1] == r.list[0].start)
    assert not any(e.ring for e in first.edges)


def test_2Q13_the_first_winner_of_a_large_ring_is_a_depositor():
    r = Rings()
    fixed(r, "a", 30, length=2)
    r.run()
    net = r.net()
    assert not net.positions["party:a0"]["depositor"]
    attach(net, [r.list])
    assert net.positions["party:a0"]["depositor"]


def test_ring_of_a_finding():
    p = {"finding_id": "f:1", "finding_kind": "rotating_group", "component_refs": ["t:1", "t:2"],
         "attributes": {"start_period": "2922", "period_days": "7", "leg_amount": "1000", "merged_rings": "2"}}
    assert Ring.of_finding(p) == Ring("f:1", 2922, 7, 1000, frozenset({"t:1", "t:2"}), 2)


def test_a_leg_changes_hands_once_and_only_at_the_same_level():
    r = Rings(opening=1_000_000)
    fixed(r, "a", 8, quits=4, length=7)
    r.pay_in("a", 4, "n1", S)
    for k in range(5, 7):
        r.pay_in("a", k, "n1", S)
        r.pay_in("a", k, "n2", S)
    r.run()
    b = books(r.net(), r.list)[0]
    assert (b.replaced, b.added) == (1, 1)
    r = Rings(opening=1_000_000)
    fixed(r, "a", 8, quits=4, length=7)
    for k in range(4, 7):
        r.pay_in("a", k, "n1", 1400)
    r.run()
    assert (books(r.net(), r.list)[0].replaced, books(r.net(), r.list)[0].added) == (0, 1)


def test_two_newcomers_in_one_week_for_one_leg_that_stopped():
    r = Rings(opening=1_000_000)
    fixed(r, "a", 8, quits=4, length=7)
    for k in range(4, 7):
        r.pay_in("a", k, "n1", S)
        r.pay_in("a", k, "n2", S)
    r.run()
    b = books(r.net(), r.list)[0]
    assert (b.replaced, b.added) == (1, 1)


def test_a_fee_above_the_cap_is_an_imbalance():
    r = Rings()
    fixed(r, "a", 10, fee=12)
    r.run()
    f = measure(r.net(), r.list, r.b.world().today)
    assert f.imbalance == Fraction(7, 100) and f.why_off == ["imbalance"]


def test_money_before_the_ring_starts_is_not_its_money():
    r = Rings()
    r.add("a", 5, start=1)
    for k in range(6):
        for i in range(5):
            r.pay_in("a", k, f"a{i}", S)
        if k:
            r.pay_out("a", k, f"a{k - 1}", 5 * S * 97 // 100)
    r.run()
    b = books(r.net(), r.list)[0]
    assert b.periods[0] == r.list[0].start and b.operator_legs == 0


def test_verified_capital_covers_a_premium():
    r = Rings()
    r.b.company("firm")
    r.at(0, lambda: r.b.pay("acc:firm", "acc:boss", 10 * S))
    fixed(r, "a", 12, prem=3)
    r.run()
    f = measure(r.net(), r.list, r.b.world().today)
    assert f.deficit == 0 and f.on


def test_what_is_left_of_a_finished_week_is_free_again():
    r = Rings()
    fixed(r, "a", 5)

    def spend():
        r.b.pay("acc:boss", "ext:shop", 100, "spend")
    r.weeks[1].insert(5, spend)                                     # after week 1's money came in, before its payout
    r.run()
    net = r.net()
    pl = plan(net, r.list)
    spent = funded_by(net, "pro_rata", rings=pl).payments["spend"]
    assert {pl.tag[e.src.id][1] for e in spent.edges} == {r.list[0].start}


def test_the_operators_own_leg_covers_no_more_than_its_share():
    r = Rings(opening=100_000)
    fixed(r, "a", 10, op=True, prem=10)                             # 9 legs paid in 9000, the pot that goes out is 11000
    r.run()
    net = r.net()
    pl = plan(net, r.list)
    res = funded_by(net, "fifo", rings=pl)
    i, tag = min(pl.payouts.items(), key=lambda x: x[1])
    by = {}
    for e in res.payments[i].edges:
        k = pl.tag.get(e.src.id, (None, None))[1] if e.ring else None
        by[k] = by.get(k, 0) + e.amount
    assert by == {tag[1]: 9 * S, r.list[0].start: S, None: S}


def test_a_week_without_a_payout_is_not_kept():
    r = Rings(opening=2 * S)
    r.add("a", 5)
    for k in range(4):
        for i in range(5):
            r.pay_in("a", k, f"a{i}", S)
        if k != 1:
            r.pay_out("a", k, f"a{k}", 5 * S)
    r.at(1, lambda: r.b.pay("acc:boss", "ext:shop", 700, "spend"))
    r.run()
    net = r.net()
    spent = funded_by(net, "pro_rata", rings=plan(net, r.list)).payments["spend"]
    assert {e.src.unit for e in spent.edges} == {"ext:own", *(f"party:a{i}" for i in range(5))}
