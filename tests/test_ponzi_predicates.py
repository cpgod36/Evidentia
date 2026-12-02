"""The Ponzi pack's predicates (part 6, 4.2 and 4.5; 6.T9, T13, T14, T17, T18).

Each scenario writes money through the bank helper; the predicates read it only through the View. Thresholds are
the spec's (part 6 section 9); comparing them is the core's job, so the tests compare by hand."""

from datetime import date, timedelta
from fractions import Fraction

from evidentia.claims import FALSE, NE, TRUE
from evidentia.packapi import Money, View
from evidentia.packs import FAILED, MET, NOT_EVALUABLE, load_pack, look_alike_state, read_pack_file
from evidentia.scoring import indicator_rows

from .test_ponzi_rosca import ROOT, S, build, code
from .test_rings import fixed

POLICY = {"others_share": Fraction(60, 100), "min_paid": 5, "open_share_min": Fraction(20, 100),
          "productive_max": Fraction(5, 100), "fixed_share_min": Fraction(60, 100), "personal_min": Fraction(4, 100),
          "slow_ratio": Fraction(60, 100), "drain_min": Fraction(40, 100), "supplier_min": Fraction(30, 100),
          "margin_cover_min": Fraction(1), "beneficiary_min": Fraction(70, 100), "linked_out_max": Fraction(5, 100),
          "purpose_min": Fraction(60, 100), "ties_min": Fraction(50, 100)}
I3_POLICY = {"ponzi.imbalance_min": "0.2"}
PACK = load_pack(read_pack_file((ROOT / "docs/dac-ta/goi-ponzi.yaml").read_text(encoding="utf-8")))


# ---------- scenarios ----------

def ponzi(r, weeks=10, joins=2, deposit=10 * S, rate=12, lag=2, start=0, tag="v", grow=0):
    """`joins` new investors a week (plus `grow` more each week), each pays `deposit` once and is paid `rate`% of
    it every week from `lag` weeks after joining."""
    joined: list[tuple[str, int]] = []
    for k in range(weeks):
        new = [f"{tag}{len(joined) + i}" for i in range(joins + grow * k)]
        joined += [(u, k) for u in new]

        def go(new=new):
            for u in new:
                r.who(u)
                r.b.pay(f"acc:{u}", "acc:boss", deposit)
        r.at(start + k, go)
        for u, j in joined:
            if k >= j + lag:
                r.at(start + k, lambda u=u: r.b.pay("acc:boss", f"acc:{u}", deposit * rate // 100))
    return joined


def shop(r, weeks, per_week, buyers=10, supplier_share=50, start=0, tag="c", new_supplier=True):
    """A real shop: new buyers each week pay `per_week` in all; a verified supplier gets `supplier_share`%."""
    if new_supplier:
        r.at(start, lambda: r.b.company("sup"))
    for k in range(weeks):
        def go(k=k):
            for i in range(buyers):
                u = f"{tag}{k}_{i}"
                r.who(u)
                r.b.pay(f"acc:{u}", "acc:boss", per_week // buyers)
            r.b.pay("acc:boss", "acc:sup", per_week * supplier_share // 100)
        r.at(start + k, go)


def startup(r, weeks):
    """6.T13: five investors put 20 S in at the start and get 1 S a week each from week 2; the shop takes 30 S a
    week and pays half to its supplier, so the margin covers the dividends three times."""
    r.at(0, lambda: r.b.verify("boss"))
    for i in range(5):
        r.at(0, lambda i=i: (r.who(f"inv{i}"), r.b.pay(f"acc:inv{i}", "acc:boss", 20 * S)))
        for k in range(2, weeks):
            r.at(k, lambda i=i: r.b.pay("acc:boss", f"acc:inv{i}", S))
    shop(r, weeks, 30 * S)


def ponzi_with_shop(r, weeks, part):
    """6.T14: a Ponzi beside a real shop whose margin is `part` of the interest paid that week."""
    r.at(0, lambda: r.b.verify("boss"))
    joined = ponzi(r, weeks=weeks, joins=2, deposit=10 * S, rate=10, lag=1)
    r.at(0, lambda: r.b.company("sup"))
    for k in range(weeks):
        paid = sum(1 for _, j in joined if k >= j + 1) * S
        if paid:
            shop(r, 1, int(2 * paid * part), start=k, tag=f"c{k}x", new_supplier=False)


def measure(r, days=None):
    return code.measure(View(r.net()), days)


def at_least(v, x):
    return NE if v.value is None else TRUE if v.value >= x else FALSE


def at_most(v, x):
    return NE if v.value is None else TRUE if v.value <= x else FALSE


def funding_state(m):
    """The goi_von look-alike as the core will judge it (4.5); age = finished periods."""
    tests = {"g1": TRUE if m["ponzi:verified_activity"].value else FALSE,
             "g2": at_least(m["ponzi:supplier_over_customer"], POLICY["supplier_min"]),
             "g3": at_least(m["ponzi:margin_cover"], POLICY["margin_cover_min"])}
    cov = {"g1": m["ponzi:verified_activity"].coverage, "g2": m["ponzi:supplier_over_customer"].coverage,
           "g3": m["ponzi:margin_cover"].coverage}
    return look_alike_state(PACK.look_alikes["goi_von"], tests, coverages=cov, covers_core_ind=True,
                            coverage_core_min=Fraction(9, 10), age_periods=m["ponzi:open_share"].n["age"])


# ---------- I1, I2 ----------

def test_I1_I2_a_plain_ponzi_meets_both_core_indicators():
    m = measure(build(lambda r: ponzi(r), opening=0))
    i1 = m["ponzi:paid_by_others"]
    assert i1.value[0] >= POLICY["others_share"] and i1.n["payees"] >= 5 and i1.n["payouts"] >= 5
    assert i1.value[0] <= i1.value[1] <= 1
    assert m["ponzi:paid_depositors"].value >= POLICY["min_paid"]
    i2 = m["ponzi:open_share"]
    assert i2.value >= POLICY["open_share_min"]
    assert i2.n["new_units"] >= 3 and i2.n["periods_with_new"] >= 2


def ring_plus_ponzi(r):
    fixed(r, "a", 10, op=True)
    fixed(r, "b", 10, op=True)
    ponzi(r, joins=1, deposit=2 * S)


def test_T9_ninety_percent_real_rings_and_ten_percent_ponzi_age_10_meets_I1():
    r = build(ring_plus_ponzi, opening=0)
    m = measure(r)
    assert m["ponzi:ring_gate"].value["on"]
    i1 = m["ponzi:paid_by_others"]
    assert i1.value[0] >= POLICY["others_share"] and i1.n["payees"] >= 5


def young_rings_plus_ponzi(r):
    """Rings of 20 legs at age 10: early winners have got back more than they put in, so they are D+."""
    fixed(r, "a", 20, op=True, length=10)
    fixed(r, "b", 20, op=True, length=10)
    ponzi(r, joins=1, deposit=4 * S)


def test_4_3_I1_is_measured_on_what_the_ring_periods_leave():
    r = build(young_rings_plus_ponzi, opening=0)
    v = View(r.net())
    m = code.measure(v)
    assert m["ponzi:ring_gate"].value["on"]
    drafts = m["rosca"]["readings"][0]
    days = m["period_days"]
    pos = v.positions(code.last_done(v, days)[1])
    dplus = code.paid_depositors(pos, code.book_of(v, days))
    assert any("a" in u for u in dplus) and any("v" in u for u in dplus)
    rest = code._paid_by_others(v, drafts, pos, dplus, None)
    whole = code._paid_by_others(v, [], pos, dplus, None)
    assert rest.n["payees"] == sum(1 for u in dplus if "v" in u) < whole.n["payees"]
    assert rest.n["payouts"] < whole.n["payouts"]
    assert rest.value[0] >= POLICY["others_share"]


def test_I2_a_ring_leg_is_not_new_while_the_gate_is_on():
    r = build(ring_plus_ponzi, opening=0)
    m = measure(r)
    assert m["ponzi:ring_gate"].value["on"]
    v = View(r.net())
    bk = code.book_of(v, m["period_days"])
    legs = {u for u in bk.paid if u.split(":")[-1][0] in "ab"}
    window = m["ponzi:open_share"].n["age"]
    plain = code._open_share(bk, set(), window)
    hand = code._open_share(bk, legs, window)
    assert (m["ponzi:open_share"].value, m["ponzi:open_share"].n) == (hand.value, hand.n)
    assert m["ponzi:open_share"].coverage == 1
    assert m["ponzi:open_share"].n["new_units"] == plain.n["new_units"] - len(legs) > 0
    assert m["ponzi:open_share"].value < plain.value


def test_4_2_D_plus_back_more_than_put_in_or_paid_steadily():
    bk = code.Book(7, 10, {}, {"a": {1: 50, 2: 60}, "b": {1: 100, 2: 100, 3: 100}, "c": {1: 10, 2: 100, 3: 300},
                               "d": {1: 100, 2: 100, 3: 100}, "e": {}}, [], {}, {})
    pos = {"a": {"depositor": True, "paid": 100, "received": 110},
           "b": {"depositor": True, "paid": 1000, "received": 300},
           "c": {"depositor": True, "paid": 1000, "received": 410},
           "d": {"depositor": False, "paid": 0, "received": 300},
           "e": {"depositor": True, "paid": 100, "received": 0}}
    assert code.paid_depositors(pos, bk) == {"a", "b"}
    pos["a"]["received"] = 100
    assert code.paid_depositors(pos, bk) == {"b"}


def test_4_2_D_plus_needs_three_periods_and_cv_at_most_a_quarter():
    pos = {"x": {"depositor": True, "paid": 10_000, "received": 1}}
    for rows, want in (({1: 100, 2: 100}, set()), ({1: 100, 2: 100, 3: 100}, {"x"}),
                       ({1: 75, 2: 100, 3: 125}, {"x"}),     # CV = 0.204
                       ({1: 60, 2: 100, 3: 140}, set())):    # CV = 0.327
        bk = code.Book(7, 10, {}, {"x": rows}, [], {}, {})
        assert code.paid_depositors(pos, bk) == want, rows


def test_cv_is_exact_at_the_limit():
    assert code._cv2_ok([3, 5], Fraction(1, 16))          # CV = 1/4 exactly
    assert not code._cv2_ok([3, 5], Fraction(1, 17))
    assert not code._cv2_ok([0, 0, 0], Fraction(1))


# ---------- I4–I8 ----------

def test_I6_a_fixed_rate_is_seen_and_a_varying_one_is_not():
    m = measure(build(lambda r: ponzi(r), opening=0))
    i6 = m["ponzi:fixed_rate_share"]
    assert i6.value == 1 and i6.n["repeat_payees"] >= 5
    bk = code.Book(7, 10, {}, {"a": {1: 100, 2: 100, 3: 100}, "b": {1: 50, 2: 100, 3: 150}, "c": {1: 5, 2: 5}},
                   [], {}, {})
    assert code._fixed_rate(bk).value == Fraction(1, 2)
    assert code._fixed_rate(bk).n == {"repeat_payees": 2}


def test_I4_spend_on_a_verified_unlinked_supplier_is_productive():
    r = build(lambda r: startup(r, 10), opening=0)
    m = measure(r)
    assert m["ponzi:productive_share"].value > POLICY["productive_max"]
    m = measure(build(lambda r: ponzi(r), opening=0))
    assert m["ponzi:productive_share"].value == 0


def test_I5_money_out_over_new_money_in_grows_in_a_ponzi():
    m = measure(build(lambda r: ponzi(r), opening=0))
    pts = m["ponzi:out_over_new_in"].value
    assert len(pts) >= 5 and m["ponzi:out_over_new_in"].n["periods"] == len(pts)
    ks = [k for k, _ in pts]
    assert ks == sorted(ks)
    assert pts[-1][1] > pts[2][1] > 0


def test_I7_spending_on_a_person_who_put_nothing_in():
    def make(r):
        ponzi(r)
        for k in range(10):
            r.at(k, lambda: (r.who("wife"), r.b.pay("acc:boss", "acc:wife", 2 * S)))
    m = measure(build(make, opening=0))
    assert m["ponzi:personal_share"].value >= POLICY["personal_min"]
    assert measure(build(lambda r: ponzi(r), opening=0))["ponzi:personal_share"].value == 0


def collapse(r):
    """Inflow dries up after week 6; the money left goes out in cash."""
    ponzi(r, weeks=7)
    for k in range(7, 10):
        r.at(k, lambda: r.b.pay("acc:boss", "cash:atm", 20 * S, rail="cash"))


def test_I8_inflow_falls_and_the_rest_leaves_in_cash():
    m = measure(build(collapse, opening=0))
    assert m["ponzi:inflow_vs_peak"].value <= POLICY["slow_ratio"]
    assert m["ponzi:inflow_vs_peak"].n["periods"] >= 6
    assert m["ponzi:drain_share"].value >= POLICY["drain_min"]
    m = measure(build(lambda r: ponzi(r), opening=0))
    assert m["ponzi:inflow_vs_peak"].value > POLICY["slow_ratio"]
    assert m["ponzi:drain_share"].value < POLICY["drain_min"]


def test_cash_out_lowers_the_coverage_of_money_out():
    full = measure(build(lambda r: ponzi(r), opening=0))["ponzi:drain_share"].coverage
    thin = measure(build(collapse, opening=0))["ponzi:drain_share"].coverage
    assert full == 1 and thin < 1


def test_the_running_period_is_not_judged():
    r = build(lambda r: ponzi(r), opening=0)
    v = View(r.net())
    days = code.cluster_period(v)
    k, end = code.last_done(v, days)
    assert k == code.period_of(v.today, days) - 1
    assert code.period_of(end, days) == k and code.period_of(end + __import__("datetime").timedelta(days=1), days) == k + 1
    assert code.book_of(v, days).now == k
    assert all(m.date <= end for m in code.book_of(v, days).out)


# ---------- 4.5 look-alikes ----------

def test_T13_a_startup_paying_dividends_from_revenue_stands_at_ten_not_at_six():
    m = measure(build(lambda r: startup(r, 11), opening=0))
    assert m["ponzi:verified_activity"].value
    assert m["ponzi:supplier_over_customer"].value >= POLICY["supplier_min"]
    assert m["ponzi:margin_cover"].value >= POLICY["margin_cover_min"]
    assert funding_state(m) == MET
    assert funding_state(measure(build(lambda r: startup(r, 7), opening=0))) == FAILED


def test_T14_a_ponzi_with_a_shop_at_0_3_does_not_stand_from_period_8():
    for weeks in (9, 11, 14):
        m = measure(build(lambda r, w=weeks: ponzi_with_shop(r, w, Fraction(3, 10)), opening=0))
        assert m["ponzi:margin_cover"].value < POLICY["margin_cover_min"], weeks
        assert funding_state(m) == FAILED, weeks


def test_4_5_the_margin_is_a_sliding_window_not_a_running_total():
    """Customer money older than eight periods does not pay today's interest."""
    def make(r):
        r.at(0, lambda: r.b.verify("boss"))
        shop(r, 4, 200 * S)
        ponzi(r, weeks=14, joins=2, start=0, lag=2)
    m = measure(build(make, opening=0))
    assert m["ponzi:margin_cover"].value < POLICY["margin_cover_min"]


def charity(r, out_rail="internal", to="hospital", linked=False):
    """20 donors give once in weeks 0–1; the fund pays a hospital (or a party sharing the boss's phone)."""
    def setup():
        if linked:
            r.b.people(to, phone="tok:boss")
        else:
            r.b.company(to)
    r.at(0, setup)
    for i in range(20):
        r.at(i % 2, lambda i=i: (r.who(f"d{i}"), r.b.pay(f"acc:d{i}", "acc:boss", 5 * S)))
    for k in (2, 3):
        dest = f"acc:{to}" if out_rail == "internal" else "cash:atm"
        r.at(k, lambda dest=dest: r.b.pay("acc:boss", dest, 45 * S, rail=out_rail))


def test_4_5_a_charity_paying_a_hospital():
    m = measure(build(charity, opening=0))
    assert m["ponzi:beneficiary_share"].value >= POLICY["beneficiary_min"]
    assert m["ponzi:linked_out_share"].value <= POLICY["linked_out_max"]


def test_T17_a_charity_paying_out_in_cash_is_not_evaluable():
    m = measure(build(lambda r: charity(r, out_rail="cash"), opening=0))
    assert m["ponzi:beneficiary_share"].value is None
    assert m["ponzi:linked_out_share"].value is None
    gq = PACK.look_alikes["gay_quy"]
    tests = {"t1": TRUE, "t2": at_least(m["ponzi:beneficiary_share"], POLICY["beneficiary_min"]),
             "t3": at_most(m["ponzi:linked_out_share"], POLICY["linked_out_max"])}
    assert look_alike_state(gq, tests, coverages={}, covers_core_ind=False,
                            coverage_core_min=Fraction(9, 10)) == NOT_EVALUABLE


def test_T18_a_charity_paying_its_own_side_fails_t3():
    m = measure(build(lambda r: charity(r, to="cousin", linked=True), opening=0))
    assert m["ponzi:linked_out_share"].value > POLICY["linked_out_max"]
    assert m["ponzi:beneficiary_share"].value < POLICY["beneficiary_min"]


def group_fund(r, late=False):
    """Twelve colleagues, two to a shared phone, each pay 5 S in weeks 0–1; the fund pays a verified hotel."""
    r.at(0, lambda: r.b.company("hotel"))
    for i in range(12):
        def go(i=i):
            r.known.add(f"g{i}")
            r.b.people(f"g{i}", phone=f"tok:desk{i // 2}")
            r.b.pay(f"acc:g{i}", "acc:boss", 5 * S)
        r.at(4 if late and i == 11 else i % 2, go)
    r.at(5, lambda: r.b.pay("acc:boss", "acc:hotel", 50 * S))


def test_4_5_a_group_fund():
    m = measure(build(group_fund, opening=0))
    assert m["ponzi:prior_ties_share"].value >= POLICY["ties_min"]
    assert m["ponzi:late_joiners"].value == 0
    assert m["ponzi:common_purpose_share"].value >= POLICY["purpose_min"]
    assert measure(build(lambda r: group_fund(r, late=True), opening=0))["ponzi:late_joiners"].value == 1


def test_4_5_interest_is_not_a_pro_rata_refund():
    m = measure(build(lambda r: ponzi(r), opening=0))
    assert m["ponzi:common_purpose_share"].value < POLICY["purpose_min"]
    assert m["ponzi:prior_ties_share"].value == 0


def test_measure_is_deterministic():
    a = measure(build(ring_plus_ponzi, opening=0))
    b = measure(build(ring_plus_ponzi, opening=0))
    assert {k: v for k, v in a.items() if k != "rosca"} == {k: v for k, v in b.items() if k != "rosca"}


# ---------- each measure on hand-made money (no ledger) ----------

D0 = date(2026, 1, 5)                      # a Monday, so weeks fall on the 7-day grid
K0 = code.period_of(D0, 7)


N = [0]


def mv(way, unit, amount, week, rail="internal", circular=0, day=0):
    N[0] += 1
    return Money(f"t:{N[0]}", way, unit, amount, D0 + timedelta(days=7 * week + day), N[0], rail, circular)


class Fake:
    """A View with the reads the measures use, set by hand."""

    def __init__(self, money=(), today_week=10, parties=None, linked=(), cluster=("boss",), funding=None,
                 blind_out=0):
        self._m = list(money)
        self.today = D0 + timedelta(days=7 * today_week + 2)
        self._parties = parties or {}
        self._linked = {frozenset(p) for p in linked}
        self._cluster = list(cluster)
        self._funding = funding or {}
        self._blind = blind_out

    def money(self, cutoff=None):
        return [m for m in self._m if cutoff is None or m.date <= cutoff]

    def blind_out(self, cutoff=None):
        return self._blind

    def party(self, unit):
        kind, verified, fields = self._parties.get(unit, ("individual", False, ()))
        return {"kind": kind, "verified": verified, "verified_fields": list(fields)}

    def cluster_parties(self):
        return self._cluster

    def linked(self, a, b):
        return a == b or frozenset((a, b)) in self._linked

    def funding(self, drafts):
        return self._funding


def book(paid=None, got=None, out=(), now=10):
    paid = {u: dict(per) for u, per in (paid or {}).items()}
    inflow: dict[int, int] = {}
    for per in paid.values():
        for k, v in per.items():
            inflow[k] = inflow.get(k, 0) + v
    first = {u: min(per) for u, per in paid.items()}
    return code.Book(7, now, paid, got or {}, list(out), inflow, first)


def test_book_takes_finished_periods_and_the_payer_own_money_back_out():
    v = Fake([mv("in", "u", 100, 1, circular=30), mv("in", "u", 50, 3), mv("out", "x", 40, 2),
              mv("in", "w", 70, 10)], today_week=10)
    bk = code.book_of(v, 7)
    assert bk.now == K0 + 9
    assert bk.paid == {"u": {K0 + 1: 70, K0 + 3: 50}}
    assert bk.first == {"u": K0 + 1}
    assert bk.inflow == {K0 + 1: 70, K0 + 3: 50}
    assert bk.got == {"x": {K0 + 2: 40}} and len(bk.out) == 1


def test_coverage_caps_each_visible_end_at_five_percent():
    assert code._cov({"a": 100, "b": 900}, 100) == Fraction(110, 210)
    assert code._cov({"a": 100, "b": 900}, 0) == 1
    assert code._cov({}, 0) is None
    v = Fake(blind_out=100)
    bk = book(out=[mv("out", "a", 100, 1)])
    assert code._out_cov(v, bk) == Fraction(10, 110)
    bk = book(out=[mv("out", "a", 100, 1), mv("out", "cash", 100, 1, rail="cash")])
    assert code._out_cov(Fake(), bk) == Fraction(10, 110)


def test_I1_by_hand_every_method_both_ends_the_payee_own_money_aside():
    def e(unit, amount, ring=False, blind=False):
        return {"unit": unit, "kind": "x", "amount": amount, "ring": ring, "blind": blind}
    m1 = [{"id": "p1", "unit": "x", "edges": [e("y", 50), e("x", 20), e("q", 10), e(None, 20, blind=True)]},
          {"id": "p2", "unit": "z", "edges": [e("y", 100)]},
          {"id": "p3", "unit": "x", "edges": [e("y", 100, ring=True)]}]
    m2 = [{"id": "p1", "unit": "x", "edges": [e("y", 40), e(None, 60, blind=True)]}]
    pos = {"x": {"depositor": True}, "y": {"depositor": True}, "z": {"depositor": True}, "q": {"depositor": False}}
    v = Fake(funding={"pro_rata": m1, "fifo": m2})
    out = code._paid_by_others(v, [], pos, {"x"}, Fraction(1))
    assert out.value == (Fraction(2, 5), Fraction(1))
    assert out.n == {"payees": 1, "payouts": 1}
    v = Fake(funding={"pro_rata": m1})
    assert code._paid_by_others(v, [], pos, {"x"}, None).value == (Fraction(1, 2), Fraction(7, 10))


def test_I2_by_hand():
    bk = book(paid={"a": {1: 10, 5: 10}, "b": {4: 10}, "c": {5: 10}, "d": {1: 10}, "e": {4: 10}}, now=5)
    out = code._open_share(bk, {"c"}, 2)
    assert out.value == Fraction(2, 4)                 # paying a, b, c, e; new b, e (c is a leg)
    assert out.n == {"new_units": 2, "periods_with_new": 1, "age": 5}


def test_ring_legs_count_only_while_the_gate_is_on():
    ms = [mv("in", "a", 10, 1), mv("in", "b", 10, 1), mv("out", "a", 20, 1)]
    d = code.RingDraft("r", K0 + 1, 7, 10, frozenset({ms[0].id, ms[2].id}))
    v = Fake(ms)
    assert code.ring_legs(v, [d], True) == {"a"}
    assert code.ring_legs(v, [d], False) == set()
    assert code.ring_legs(v, [], True) == set()


def test_I5_by_hand():
    bk = book(paid={"a": {1: 100, 2: 50}, "b": {2: 200}},
              out=[mv("out", "x", 40, 1 - K0), mv("out", "x", 100, 2 - K0), mv("out", "x", 30, 3 - K0)], now=3)
    out = code._out_over_new_in(bk)
    assert out.value == [(1, Fraction(40, 100)), (2, Fraction(100, 200))]
    assert out.n == {"periods": 2}


PARTIES = {"org": ("organization", True, ("activity_kind",)), "shell": ("organization", False, ()),
           "vip": ("individual", True, ("activity_kind",)), "sis": ("organization", True, ())}


def test_I4_I7_by_hand():
    bk = book(paid={"d": {1: 1000}},
              out=[mv("out", u, a, 1 - K0) for u, a in (("org", 50), ("shell", 40), ("vip", 30), ("sis", 20),
                                                       ("wife", 10), ("d", 5))] + [mv("out", "atm", 7, 1 - K0,
                                                                                         rail="cash")])
    pos = {"sis": {"linked": True}, "d": {"depositor": True}}
    v = Fake(parties=PARTIES)
    assert code._productive(v, bk, pos, None).value == Fraction(50, 1000)
    assert code._personal(v, bk, pos, None).value == Fraction(10, 1000)


def test_I8_by_hand():
    bk = book(paid={"a": {1: 100, 2: 300, 3: 60, 4: 30}}, now=5,
              out=[mv("out", u, a, w - K0, rail=r) for u, a, w, r in (
                  ("atm", 50, 3, "cash"), ("p1", 30, 4, "internal"), ("p2", 20, 4, "internal"),
                  ("p3", 10, 5, "internal"), ("p4", 5, 5, "internal"), ("org", 35, 5, "internal"),
                  ("p1", 100, 2, "internal"))])
    vs_peak, share = code._drain(Fake(parties=PARTIES), bk, None)
    assert vs_peak.value == Fraction(90, 900) and vs_peak.n == {"periods": 5}
    assert share.value == Fraction(50 + 60, 150) and share.n == {"payouts": 6}


def test_funding_look_alike_by_hand():
    """Customer c pays at 5 and 10, c2 at 7; investor i pays 1000 at 1 and gets 10 at 3 and 9–12; j pays 200 at 6.
    j got 10 at 2, so it is no customer. The supplier gets 30 at 6 and 50 at 10; a linked verified firm gets 99 at 6."""
    paid = {"c": {5: 100, 10: 100}, "c2": {7: 100}, "i": {1: 1000}, "j": {6: 200}}
    got = {"i": {3: 10, 9: 10, 10: 10, 11: 10, 12: 10}, "j": {2: 10}, "sup": {6: 30, 10: 50}, "sis": {6: 99}}
    out = [mv("out", u, a, k - K0) for u, per in got.items() for k, a in per.items()]
    bk = book(paid, got, out, now=12)
    pos = {"i": {"depositor": True}, "j": {"depositor": True}, "c": {"depositor": True}, "sis": {"linked": True}}
    parties = {"boss": ("individual", True, ("activity_kind",)), "boss2": ("individual", False, ()),
               "sup": ("organization", True, ()), "sis": ("organization", True, ())}
    g1, g2, g3 = code._business(Fake(parties=parties, cluster=["boss", "boss2"]), bk, pos, Fraction(1))
    assert g1.value is True and g1.coverage == Fraction(1, 2)
    assert g2.value == Fraction(30, 200)               # customer money up to period 8: c at 5, c2 at 7
    # window [4, 8): customers 200 of 400 in; supplier 30 → margin 200 − 30 × 200/400 = 185; depositors got 40
    assert g3.value == Fraction(185, 40)


def test_group_fund_by_hand():
    paid = {"a": {1: 100}, "b": {1: 200}, "c": {1: 100}, "d": {2: 100}, "e": {4: 100}}
    got = {"a": {5: 50}, "b": {5: 100}, "c": {5: 150}, "d": {5: 150}, "e": {5: 150},
           "o1": {5: 40}, "o2": {5: 30}, "o3": {5: 20}, "o4": {5: 10}}
    out = [mv("out", u, a, k - K0) for u, per in got.items() for k, a in per.items()]
    bk = book(paid, got, out, now=6)
    orgs = {f"o{i}": ("organization", True, ()) for i in range(1, 5)}
    v = Fake(parties=orgs, linked=[("a", "b")])
    ties, late, purpose = code._group_fund(v, bk, None)
    assert ties.value == Fraction(2, 5)
    assert late.value == 1                                # e joins at 4; d at 2 is the second period
    assert purpose.value == Fraction(90 + 150, 700)       # top three firms; a and b refunded at one half


def test_charity_by_hand():
    bk = book({"d": {1: 100}}, {}, [mv("out", u, a, 2 - K0, rail=r) for u, a, r in (
        ("hosp", 60, "internal"), ("sis", 10, "internal"), ("d", 20, "internal"), ("atm", 10, "cash"))])
    benef, linked = code._charity(bk, {"sis": {"linked": True}, "d": {"depositor": True}}, None)
    assert benef.value == Fraction(60, 100) and linked.value == Fraction(10, 100)
    assert benef.n == {"payouts": 3}


def test_I1_the_count_of_paid_depositors_is_D_plus():
    m = measure(build(lambda r: ponzi(r), opening=0))
    assert m["ponzi:paid_depositors"].value == len(m["paid_depositors"]) == 12


# ---------- I3 ----------

def test_I3_by_hand_gross_money_of_depositors_per_finished_period():
    ms = [mv("in", "d", 100, 1), mv("out", "d", 30, 1),               # period 1: |100 − 30| = 70
          mv("in", "e", 50, 2, circular=50), mv("out", "e", 50, 2),   # period 2: own money back, still 0 not 50
          mv("in", "x", 999, 2), mv("out", "x", 7, 3),                # x is not a depositor
          mv("out", "d", 20, 3),                                      # period 3: |0 − 20| = 20
          mv("in", "d", 500, 10)]                                     # the running period is not judged
    v = Fake(ms, today_week=10)
    bk = code.book_of(v, 7)
    pos = {"d": {"depositor": True}, "e": {"depositor": True}, "x": {"depositor": False}}
    out = code._imbalance(v, bk, pos, Fraction(1, 2))
    assert out.value == Fraction(70 + 0 + 20, 150)
    assert out.n == {"periods": 3} and out.coverage == Fraction(1, 2)
    assert code._imbalance(Fake([mv("out", "d", 5, 1)]), bk, pos, None).value is None   # nothing came in


def test_I3_a_ponzi_meets_it_and_a_real_ring_does_not():
    def i3(make):
        m = measure(build(make, opening=0))
        return {r["indicator_id"]: r for r in indicator_rows(PACK, m, I3_POLICY)}["ponzi:I3"]
    assert i3(lambda r: ponzi(r))["state"] == MET                            # 71/125: money in runs ahead of out
    ring = i3(lambda r: fixed(r, "a", 10))
    assert ring["state"] == FAILED and ring["value"] == "3/100"             # each week's pot ≈ that week's legs
