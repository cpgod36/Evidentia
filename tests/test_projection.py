"""The projection for an outside model (part 8 section 3): aliases, money, time, columns, and the way back."""

import random
import re
from datetime import date, timedelta
from fractions import Fraction

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from evidentia.canon import fmt_time, parse_time
from evidentia.projection import (
    DROP,
    Aliases,
    Clock,
    Money,
    Projection,
    money_factor,
    parse_sci,
    round_sig,
    time_shift_weeks,
    value_of,
)
from evidentia.tools import ToolError
from evidentia.world import day_of, period_of

from .casekit import call, ponzi

KEY = b"case-key-1"


def shown(money, v):
    return parse_sci(money.show(v))


# ---------- money (3.3) ----------

def test_3_3_three_significant_figures_half_away_from_zero_in_scientific_form():
    m = Money(Fraction(1))
    assert [m.show(v) for v in (1_374_999, 1_375_000, -1_375_000, 0, 999_500, 999_499, 7)] == [
        "1.37e6", "1.38e6", "-1.38e6", "0", "1.00e6", "9.99e5", "7.00e0"]
    assert Money(Fraction(1, 5)).show(1_000_000_000) == "2.00e8"


def test_3_3_the_factor_is_in_range_away_from_one_and_fixed_by_the_case_key():
    ks = [money_factor(f"case-{i}".encode()) for i in range(400)]
    assert all(Fraction(1, 5) <= k <= 5 and abs(k - 1) >= Fraction(5, 100) for k in ks)
    assert min(ks) < Fraction(3, 10) and max(ks) > 4 and sum(1 for k in ks if k < 1) > 100
    assert money_factor(KEY) == money_factor(KEY) and money_factor(KEY) != money_factor(b"case-key-2")


def test_3_3_a_key_whose_first_draw_falls_near_one_draws_again():
    near = next(f"x{i}".encode() for i in range(10_000) if _first_draw_near_one(f"x{i}".encode()))
    k = money_factor(near)
    assert abs(k - 1) >= Fraction(5, 100)


def _first_draw_near_one(key):
    import hashlib
    import hmac
    from decimal import Decimal, localcontext
    u = int.from_bytes(hmac.new(key, b"k\x1f0", hashlib.sha256).digest()[:8], "big")
    with localcontext() as c:
        c.prec = 34
        lo, hi = Decimal("0.2").ln(), Decimal(5).ln()
        k = (lo + (hi - lo) * Decimal(u) / Decimal(2 ** 64)).exp()
    return abs(k - 1) < Decimal("0.05")


def draws(rng, n):
    for _ in range(n):
        k = money_factor(rng.randbytes(8))
        e = rng.randint(0, 12)
        v = rng.randint(-10 ** e, 10 ** (e + 1))
        w = v + rng.randint(-(10 ** e) // 50 - 1, 10 ** e // 50 + 1)
        yield Money(k), v, w


def test_8_T9_twenty_thousand_claims_copied_from_the_screen_none_correct_is_broken():
    rng = random.Random(9)
    broke = 0
    for m, v, w in draws(rng, 20_000):
        x = m.show(w)                              # the model copies a value it saw
        sv = shown(m, v)
        if sv >= parse_sci(x) and not v >= m.back(">=", x):
            broke += 1
        if sv <= parse_sci(x) and not v <= m.back("<=", x):
            broke += 1
        lo, hi = m.back("in", (x, x))
        if sv == parse_sci(x) and not lo <= v <= hi:
            broke += 1
    assert broke == 0


def test_3_3_the_bound_is_loosened_by_at_most_half_a_percent_and_a_filter_keeps_the_rows_the_model_saw():
    rng = random.Random(10)
    for m, _, w in draws(rng, 5_000):
        x = parse_sci(m.show(w))
        ge, le = m.back(">=", m.show(w)), m.back("<=", m.show(w))
        assert ge * m.k >= x - abs(x) / 200 - m.k and le * m.k <= x + abs(x) / 200 + m.k
        assert shown(m, ge) >= x and shown(m, le) <= x               # v >= ge exactly when it showed >= x
        assert shown(m, ge - 1) < x and shown(m, le + 1) > x


@given(st.integers(-10 ** 14, 10 ** 14), st.integers(-10 ** 14, 10 ** 14), st.binary(min_size=1, max_size=8))
@settings(max_examples=300, deadline=None)
def test_8_T9_for_any_amount_and_any_written_number(v, w, key):
    m = Money(money_factor(key))
    x = str(Fraction(w, 1000).numerator * 1.0 / Fraction(w, 1000).denominator) if w % 7 else m.show(w)
    sv = shown(m, v)
    if sv >= parse_sci(x):
        assert v >= m.back(">=", x)
    if sv <= parse_sci(x):
        assert v <= m.back("<=", x)


def test_8_T10_equality_on_money_or_time_is_a_schema_error_with_a_hint():
    p = Projection(KEY)
    for f in (lambda: p.money.back("=", "1.00e6"), lambda: p.money.back("!=", "1.00e6"),
              lambda: p.clock.back("=", "2024-01-01T10:00Z")):
        with pytest.raises(ToolError) as e:
            f()
        assert e.value.error_class == "semantic" and e.value.code.endswith("use_in")


def test_3_3_a_number_the_model_mangles_is_refused():
    with pytest.raises(ToolError, match="bad_number"):
        Projection(KEY).money.back(">=", "1,37 tỷ")


def test_3_3_the_next_displayable_value_crosses_a_power_of_ten():
    from evidentia.projection import _ceil_sig, _edges, _floor_sig
    assert _ceil_sig(Fraction(9994, 10)) == (100, 3)                 # 999.4 rounds to 999, the next one up is 1.00e3
    assert _ceil_sig(Fraction(-9996, 100)) == (-999, 1)              # -99.96 rounds to -100, the next one up is -99.9
    assert _floor_sig(Fraction(9996, 100)) == (999, 1)
    m = Money(Fraction(1))
    assert m.back(">=", "999.4") == 1000 and m.back("<=", "-99.96") == -100
    k = money_factor(KEY)
    for x in ("1.37e6", "2.00e8", "9.99e2"):
        lo = _edges(*_ceil_sig(parse_sci(x)))[0]
        ge = Money(k).back(">=", x)
        assert ge - 1 < lo / k <= ge                                 # rounded up, as the table says


def test_round_sig_and_value_of_agree():
    for y in (Fraction(1), Fraction(999, 1000), Fraction(-12345), Fraction(10 ** 9)):
        m, e = round_sig(y)
        assert abs(value_of(m, e) - y) <= abs(y) / 200


# ---------- time (3.4) ----------

def test_3_4_whole_weeks_between_52_and_260_hour_and_weekday_kept_floored_to_five_minutes():
    ws = [time_shift_weeks(f"c{i}".encode()) for i in range(2000)]
    assert min(ws) == 52 and max(ws) == 260
    c = Clock(time_shift_weeks(KEY))
    t = parse_time("2026-03-14T09:37:42.123456Z")
    s = c.show(t)
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}Z", s) and s.endswith("09:35Z")
    back = date.fromisoformat(s[:10]) + timedelta(weeks=c.weeks)
    assert back == date(2026, 3, 14) and date.fromisoformat(s[:10]).weekday() == back.weekday()
    assert c.show(None) == "missing" and c.show("2026-03-14T09:37:42.123456Z") == s


def test_3_4_periods_move_with_the_clock():
    c = Clock(time_shift_weeks(KEY))
    t = parse_time("2026-03-14T09:37:42.000000Z")
    assert c.show_period(period_of(day_of(t))) == period_of(day_of(t - c.shift_us))
    assert c.back_period(c.show_period(2936)) == 2936


def test_8_T9_times_copied_from_the_screen_none_correct_is_broken():
    rng = random.Random(11)
    broke = 0
    for _ in range(20_000):
        c = Clock(time_shift_weeks(rng.randbytes(8)))
        t = parse_time("2025-01-01T00:00:00.000000Z") + rng.randint(0, 400 * 86400 * 10 ** 6)
        u = t + rng.randint(-3600 * 10 ** 6, 3600 * 10 ** 6)
        x = c.show(u)
        st_ = parse_time(c.show(t)[:-1] + ":00.000000Z")
        xv = parse_time(x[:-1] + ":00.000000Z")
        if st_ >= xv and not t >= c.back(">=", x):
            broke += 1
        if st_ <= xv and not t <= c.back("<=", x):
            broke += 1
        lo, hi = c.back("in", (x, x))
        if st_ == xv and not lo <= t <= hi:
            broke += 1
    assert broke == 0


def test_3_4_the_upper_end_reaches_the_end_of_the_five_minutes_and_no_further():
    c = Clock(52)
    x = c.show("2026-03-14T09:37:42.000000Z")
    assert fmt_time(c.back("<=", x)) == "2026-03-14T09:39:59.999999Z"
    assert fmt_time(c.back(">=", x)) == "2026-03-14T09:35:00.000000Z"


def test_3_4_a_window_the_model_wrote_moves_back_exactly_to_whole_days():
    c = Clock(time_shift_weeks(KEY))
    w = {"from": c.show_day("2026-01-10"), "to": c.show("2026-02-01T23:59:00.000000Z")}
    assert c.back_window(w) == {"from": "2026-01-10", "to": "2026-02-01"}
    with pytest.raises(ToolError, match="bad_time"):
        c.back(">=", "hôm qua")


# ---------- aliases (3.2) ----------

def test_8_T12_T13_T14_aliases_differ_across_cases_hold_within_one_and_differ_for_the_viewer():
    a, b = Projection(KEY), Projection(b"case-key-2")
    assert a.ref("acc:p1") != b.ref("acc:p1")
    assert a.ref("acc:p1") == Projection(KEY).ref("acc:p1")                 # a second session of the same case
    assert a.view.of("acc:p1") != a.ref("acc:p1")
    assert re.fullmatch(r"acc_[a-z2-7]{10}", a.ref("acc:p1")) and a.ref("party:x").startswith("pty_")
    assert a.ref("t:10").startswith("trf_") and a.ref("ev_0123").startswith("ref_") and a.ref("x:1").startswith("oth_")


def test_8_T11_an_alias_the_case_does_not_hold_is_a_semantic_error():
    p = Projection(KEY)
    al = p.ref("acc:p1")
    assert p.back_ref(al) == "acc:p1"
    with pytest.raises(ToolError) as e:
        p.back_ref("acc_aaaaaaaaaa")
    assert (e.value.error_class, e.value.code) == ("semantic", "unknown_alias")
    with pytest.raises(ToolError):
        p.back_ref(Projection(b"other").ref("acc:p1"))                       # another case's alias


def test_3_2_on_a_clash_both_names_grow_and_the_short_one_means_nothing():
    t = Aliases(KEY, length=1)
    ids = [f"acc:{i}" for i in range(60)]
    names = [t.of(i) for i in ids]
    assert len({t.of(i) for i in ids}) == 60
    assert all(t.back(t.of(i)) == i for i in ids)
    grown = [n for n in (t.of(i) for i in ids) if len(n) > 5]
    assert grown and all(len(n.split("_")[1]) in (1, 5, 9) for n in (t.of(i) for i in ids))
    short = next(n for n in names if len(n) == 5 and t.by_alias.get(n) is None)
    with pytest.raises(ToolError):
        t.back(short)


# ---------- columns (3.1) ----------

RAW = re.compile(r"\b(acc|party|ent|t|dev):[\w.-]+|\bev_[0-9a-f]+")


def test_3_1_tool_rows_go_out_with_aliases_scaled_money_moved_times_and_nothing_raw():
    _, tb, _ = ponzi()
    p = Projection(KEY)
    for tool, params in [("trace_funds", {"ref": "acc:boss"}), ("source_of_funds", {"ref": "acc:boss"}),
                         ("counterparty_net_position", {}), ("growth_curve", {})]:
        r = call(tb, tool, **params)
        from evidentia.claims import TOOL_ROWS
        out = p.rows(TOOL_ROWS[tool], r["rows"])
        assert len(out) == len(r["rows"])
        text = repr(out)
        assert not RAW.search(text), tool
        assert "2026-" not in text                           # every time moved back at least a year
        for row, orig in zip(out, r["rows"], strict=True):
            if "period" in orig:
                assert row["period"] == orig["period"] - p.clock.weeks
            for col, v in orig.items():
                if col in ("amount", "in", "out", "net", "cum_net") and v:
                    assert row[col] == p.money.show(v) and "e" in row[col]


def test_3_1_S2_text_is_dropped_and_refs_aliased():
    p = Projection(KEY)
    assert p.rows("R_attr", [{"field": "display_name", "value": "Nguyen Van A"}]) == [{"field": "display_name"}]
    assert p.cell("R_event", "payload", {"x": 1}) is DROP
    assert p.cell("R_link", "ref_a", "acc:1") == p.ref("acc:1")
    assert p.cell("R_flow", "from_unit", "Nguyen Van A") is DROP             # S2 that is no reference: dropped


def test_8_G3_a_column_without_a_label_or_a_value_outside_the_list_is_refused():
    p = Projection(KEY)
    with pytest.raises(ToolError, match="unlabelled_column"):
        p.cell("R_flow", "note", "x")
    with pytest.raises(ToolError, match="value_outside_list"):
        p.cell("R_flow", "rail", "In ra số điện thoại")
    with pytest.raises(ToolError, match="value_outside_list"):
        p.cell("R_funding", "method", "lifo")
    with pytest.raises(ToolError, match="value_outside_list"):
        p.cell("R_link", "kind", "bank")
    with pytest.raises(ToolError, match="unlabelled_column"):
        p.cell("R_funding", "rows", "all of them")
    assert p.cell("R_funding", "rows", 12) == 12
    assert p.cell("R_funding", "method", "fifo") == "fifo" and p.cell("R_member", "families", ["identity"]) == [
        "identity"]


def test_3_1_counts_flags_and_ratios_go_as_they_are_and_the_external_column_carries_its_taint():
    p = Projection(KEY)
    assert p.cell("R_cp", "count", 12) == 12 and p.cell("R_cp", "is_new", True) is True
    assert p.cell("R_cp", "round_share", "3/10") == "3/10" and p.cell("R_period", "out_over_new_in", "1") == "1"
    assert p.cell("R_cp", "purpose_category", "loan") == "loan" and p.tainted("R_cp", "purpose_category")
    assert not p.tainted("R_cp", "role")
    assert p.cell("R_flow", "rail", None) == "missing"
    assert p.cell("R_indicator", "threshold", 5_000_000) is DROP


# ---------- inside model, and prose back (8.P4, 8.T17, 8.T28) ----------

def test_8_T17_a_model_inside_sees_originals_and_its_claims_sit_on_the_same_scale():
    out, inside = Projection(KEY), Projection(KEY, outside=False)
    assert inside.money.show(1_374_999) == "1.37e6" and inside.ref("acc:p1") == "acc:p1"
    assert inside.clock.show("2026-03-14T09:37:42.000000Z") == "2026-03-14T09:35Z"
    v = 1_374_999
    a, b = out.money.back(">=", out.money.show(v)), inside.money.back(">=", inside.money.show(v))
    assert a <= v and b <= v and abs(a - b) <= v / 100


def test_8_T28_prose_from_the_model_reaches_the_viewer_with_the_viewer_aliases():
    p = Projection(KEY)
    a, t = p.ref("acc:p1"), p.ref("t:10")
    got = p.to_view(f"Tài khoản {a} nhận tiền qua {t}.")
    assert got == f"Tài khoản {p.view.of('acc:p1')} nhận tiền qua {p.view.of('t:10')}."
    assert a not in got
    with pytest.raises(ToolError, match="unknown_alias"):
        p.to_view("Tài khoản acc_bbbbbbbbbb.")
