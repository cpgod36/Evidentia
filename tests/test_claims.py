"""Claims on made-up tool results (part 3 sections 3, 4, 5; 3.T5-T8, T10, T14-T16, T32)."""

from fractions import Fraction

import pytest
import yaml
from hypothesis import given
from hypothesis import strategies as st

from evidentia.catalog import CATALOG_PATH
from evidentia.claims import (
    NE,
    TRUE,
    Context,
    Evaluator,
    Step,
    claim_id,
    combine,
    coverage,
    kendall_p_up,
    theil_sen,
    trend,
    validate,
)
from evidentia.predicates import PackRejected, Registry

REG = Registry()


def steps(**by_id):
    return lambda sid: by_id.get(sid)


def flow(to, amount, count=1, circ=0, resolved=True):
    return {"from_unit": "ent:S", "to_unit": to, "hop": 1, "amount": amount, "count": count, "first_at": None, "last_at": None,
            "rail": "internal", "resolved": resolved, "circular_amount": circ, "post_action": None, "period": None}


def trace(rows, visible=None, blind=0, sid="s1", case="case:1", window=None, hops=3):
    vis = visible if visible is not None else {r["to_unit"]: r["amount"] for r in rows}
    return Step(sid, case, "trace_funds", {"ref": "acc:boss", "window": window or {"from": "2026-01-01", "to": "2026-03-01"},
                                           "max_hops": hops}, 10, "ok", rows, {"coverage": {"visible": vis, "blind": blind}})


def leaf(sid, predicate, op=None, th=None, **kw):
    x = {"predicate": predicate, "tool_call_ref": sid, "args": kw.get("args", {})}
    if "filter" in kw:
        x["filter"] = kw["filter"]
    if op:
        x["operator"] = op
    if th is not None:
        x["threshold"] = th
    return x


def run(claim, so, ctx=None):
    return Evaluator(REG, so).claim(claim, ctx)


# ---------- schema ----------

def test_T5_five_leaves_three_levels_and_not_are_refused():
    so = steps(s1=trace([flow("u", 1)]))
    lf = leaf("s1", "sum_amount", ">=", "1")
    five = {"stance": "supports", "expr": {"op": "all", "args": [lf] * 5}}
    deep = {"stance": "supports", "expr": {"op": "all", "args": [{"op": "any", "args": [{"op": "all", "args": [lf]}]}]}}
    neg = {"stance": "supports", "expr": {"op": "not", "args": [lf]}}
    assert "V1:too_many_leaves" in validate(five, so, REG, "case:1")
    assert "V1:too_deep" in validate(deep, so, REG, "case:1")
    assert validate(neg, so, REG, "case:1") == ["V1:operator:not"]
    two = {"stance": "supports", "expr": {"op": "all", "args": [{"op": "ratio", "num": leaf("s1", "sum_amount"),
                                                                  "den": leaf("s1", "sum_amount"), "operator": ">=", "threshold": "1"}]}}
    assert validate(two, so, REG, "case:1") == []                  # all with a ratio inside is two levels


def test_agent_cannot_write_what_the_checker_computes():
    so = steps(s1=trace([flow("u", 1)]))
    c = {"stance": "supports", "expr": leaf("s1", "sum_amount", ">=", "1"), "coverage": "1", "external_tainted": False}
    assert set(validate(c, so, REG, "case:1")) == {"V1:computed_field:coverage", "V1:computed_field:external_tainted"}


def test_leaf_in_a_ratio_has_no_operator_and_ratio_has_one():
    so = steps(s1=trace([flow("u", 1)]))
    bad = {"stance": "supports", "expr": {"op": "ratio", "num": leaf("s1", "sum_amount", ">=", "1"), "den": leaf("s1", "sum_amount"),
                                          "operator": ">=", "threshold": "1"}}
    assert validate(bad, so, REG, "case:1") == ["V1:leaf_in_ratio_has_operator"]


def test_V2_call_of_another_case_or_a_failed_call_or_a_wrong_tool():
    other = trace([flow("u", 1)], sid="s2", case="case:2")
    failed = Step("s3", "case:1", "trace_funds", {}, 1, "error")
    wrong = Step("s4", "case:1", "find_shared_links", {}, 1, "ok", [])
    so = steps(s2=other, s3=failed, s4=wrong)
    for sid in ("s2", "s3", "s4", "nope"):
        assert validate({"stance": "supports", "expr": leaf(sid, "sum_amount", ">=", "1")}, so, REG, "case:1") == ["V2:tool_call_ref"]


def test_filter_and_args_name_real_columns():
    so = steps(s1=trace([flow("u", 1)]))
    c = {"stance": "supports", "expr": leaf("s1", "count_distinct", ">=", "1", args={"column": "nope"},
                                            filter=[{"column": "made_up", "operator": "=", "value": 1}])}
    assert set(validate(c, so, REG, "case:1")) == {"V1:filter", "V1:args.column"}


def test_a_predicate_not_built_yet_is_refused_not_guessed():
    so = steps(s1=trace([flow("u", 1)]))
    assert validate({"stance": "supports", "expr": leaf("s1", "dwell_time", ">=", "1")}, so, REG, "case:1") == \
        ["V1:predicate_not_available:dwell_time"]


# ---------- claim_id ----------

def test_T6_order_of_branches_and_number_form_do_not_change_claim_id():
    a = trace([flow("u", 5)], sid="a")
    b = Step("b", "case:1", "trace_funds", dict(a.params), 99, "ok", [])          # same tool and params, called again
    so = steps(a=a, b=b)
    x = {"stance": "supports", "expr": {"op": "all", "args": [leaf("a", "sum_amount", ">=", "0.50"), leaf("a", "count_distinct", ">=", "1",
                                                                                                         args={"column": "to_unit"})]}}
    y = {"stance": "supports", "expr": {"op": "all", "args": [leaf("b", "count_distinct", ">=", "1", args={"column": "to_unit"}),
                                                              leaf("b", "sum_amount", ">=", "1/2")]}}
    assert claim_id(x, so) == claim_id(y, so)
    z = {"stance": "supports", "expr": {"op": "all", "args": [leaf("a", "sum_amount", ">=", "0.6"), leaf("a", "count_distinct", ">=", "1",
                                                                                                        args={"column": "to_unit"})]}}
    assert claim_id(z, so) != claim_id(x, so)


# ---------- three values ----------

@given(st.lists(st.sampled_from(["true", "false", NE]), min_size=1, max_size=4))
def test_three_valued_logic(states):
    a, o = combine("all", states), combine("any", states)
    assert a == ("false" if "false" in states else NE if NE in states else "true")
    assert o == ("true" if "true" in states else NE if NE in states else "false")


def test_T16_empty_result_is_not_evaluable_except_for_existence():
    so = steps(s1=trace([]))
    assert run({"stance": "supports", "expr": leaf("s1", "sum_amount", "<=", "0")}, so).state == NE
    assert run({"stance": "supports", "expr": leaf("s1", "path_absent", "absent", args={"to": "x"})}, so).state == TRUE


def test_T4_predicate_runs_on_every_row_not_the_ones_quoted():
    rows = [flow(f"u{i}", 10) for i in range(500)]
    so = steps(s1=trace(rows))
    assert run({"stance": "supports", "expr": leaf("s1", "sum_amount", ">=", "5000")}, so).state == TRUE
    assert run({"stance": "supports", "expr": leaf("s1", "sum_amount", ">=", "5001")}, so).state == "false"


def test_filter_keeps_only_matching_rows():
    so = steps(s1=trace([flow("a", 10), flow("b", 30)]))
    c = {"stance": "supports", "expr": leaf("s1", "sum_amount", "=", "30", filter=[{"column": "to_unit", "operator": "=", "value": "b"}])}
    assert run(c, so).state == TRUE


def test_ratio_of_two_calls():
    so = steps(a=trace([flow("x", 60)], sid="a"), b=trace([flow("y", 100)], sid="b"))
    e = {"op": "ratio", "num": leaf("a", "sum_amount"), "den": leaf("b", "sum_amount"), "operator": ">=", "threshold": "0.6"}
    assert run({"stance": "supports", "expr": e}, so).state == TRUE
    zero = steps(a=trace([flow("x", 60)], sid="a"), b=trace([flow("y", 0)], sid="b"))
    assert run({"stance": "supports", "expr": e}, zero).state == NE


# ---------- coverage (4.1, 4.2) ----------

def test_T7_the_three_worked_examples():
    assert coverage({"a": 50, **{f"b{i}": 5 for i in range(9)}}, 5) == Fraction(50, 55)
    assert coverage({f"u{i}": 2 for i in range(20)}, 60) == Fraction(40, 100)
    assert coverage({"a": 95}, 5) == Fraction(5, 10)


@given(st.dictionaries(st.text(min_size=1, max_size=3), st.integers(1, 10**6), max_size=30), st.integers(0, 10**6))
def test_blind_money_is_never_capped(vis, blind):
    c = coverage(vis, blind)
    if c is not None and blind:
        a = sum(vis.values()) + blind
        assert c <= Fraction(sum(vis.values()), a) or c <= 1
        assert c < 1


def _half_blind():
    rows = [flow(f"u{i}", 10) for i in range(12)]
    return steps(s1=trace(rows, blind=120))


def test_T8_eq_zero_and_in_range_instead_of_absent_are_not_evaluable_at_half_coverage():
    so = _half_blind()
    no_circ = leaf("s1", "sum_amount", "=", "0", args={"column": "circular_amount"})
    share = {"op": "ratio", "num": leaf("s1", "sum_amount", args={"column": "circular_amount"}), "den": leaf("s1", "sum_amount"),
             "operator": "in", "threshold": ["0", "0.05"]}
    for e in (no_circ, share):
        c = {"stance": "contradicts", "expr": e}
        assert run(c, so).state == TRUE
        assert run(c, so, Context(clearing=True)).state == NE


def test_T10_positive_existence_holds_at_half_coverage():
    so = _half_blind()
    c = {"stance": "supports", "expr": leaf("s1", "path_exists", "exists", args={"to": "u3"})}
    assert run(c, so, Context(clearing=True, positive=True)).state == TRUE


def test_sensitive_leaf_needs_ten_counterparties_and_the_standard_window():
    few = steps(s1=trace([flow(f"u{i}", 10) for i in range(5)]))
    c = {"stance": "contradicts", "expr": leaf("s1", "sum_amount", "<=", "100")}
    r = run(c, few, Context(clearing=True))
    assert r.state == NE and "coverage" in r.why
    many = steps(s1=trace([flow(f"u{i}", 5) for i in range(12)], window={"from": "2026-02-01", "to": "2026-03-01"}))
    std = {"trace_funds": {"window": {"from": "2026-01-01", "to": "2026-03-01"}, "max_hops": 3}}
    assert run(c, many, Context(clearing=True, standard=std)).why == ["narrower_than_standard"]
    assert run(c, many, Context(clearing=True)).state == TRUE


def test_coverage_70_is_enough_to_clear_but_positive_evidence_needs_90():
    rows = [flow(f"u{i}", 10) for i in range(20)]
    so = steps(s1=trace(rows, blind=60))                           # 200 seen, each capped at 13: 200 / 260
    c = {"stance": "contradicts", "expr": leaf("s1", "sum_amount", "<=", "1000")}
    assert run(c, so, Context(clearing=True)).state == TRUE
    assert run(c, so, Context(clearing=True, positive=True)).why == ["coverage_positive"]


def test_suspicion_is_not_held_to_coverage():
    so = _half_blind()
    assert run({"stance": "supports", "expr": leaf("s1", "sum_amount", "<=", "1000")}, so).state == TRUE


# ---------- funded_by_share (3.T14, 3.T15) ----------

def funding(method_shares):
    rows = []
    for m, (yes, unknown) in method_shares.items():
        for i in range(10):
            kind = "unresolved" if i < unknown else "in_network"
            dep = i < unknown + yes
            rows.append({"payout": f"p{i}", "payee_unit": f"u{i % 4}", "method": m, "source": f"t{i}", "source_kind": kind,
                         "source_unit": f"s{i}", "amount": 10, "share": "1", "reassigned": False, "source_at": None,
                         "source_is_payee": False, "source_is_depositor": dep})
    return steps(s1=Step("s1", "case:1", "source_of_funds", {}, 1, "ok", rows, {}))


SHARE = {"stance": "supports", "expr": leaf("s1", "funded_by_share", ">=", "0.6",
                                            args={"source": [{"column": "source_is_depositor", "operator": "=", "value": True}]})}


def test_T14_methods_that_disagree_are_not_evaluable():
    assert run(SHARE, funding({"pro_rata": (7, 0), "fifo": (5, 0)})).state == NE
    assert run(SHARE, funding({"pro_rata": (7, 0), "fifo": (7, 0)})).state == TRUE
    assert run(SHARE, funding({"pro_rata": (2, 0), "fifo": (3, 0)})).state == "false"


def test_T15_unresolved_money_pulls_the_low_end_down():
    assert run(SHARE, funding({"pro_rata": (5, 2), "fifo": (5, 2)})).state == NE    # 0.5 .. 0.7


# ---------- trends (3.Q10) ----------

def test_theil_sen_and_kendall():
    pts = [(i, Fraction(v)) for i, v in enumerate([1, 2, 3, 4, 5])]
    assert theil_sen(pts) == 1
    assert kendall_p_up([Fraction(x) for x in [1, 2, 3, 4, 5]]) == Fraction(1, 120)
    assert kendall_p_up([Fraction(x) for x in [5, 4, 3, 2, 1]]) == 1


def test_trend_needs_five_periods_significance_and_size():
    up = [(i, Fraction(10 + 3 * i)) for i in range(6)]
    assert trend(up[:4], True, Fraction(0)) == NE
    assert trend(up, True, Fraction(1, 10)) == TRUE
    assert trend(up, True, Fraction(1, 2)) == "false"              # rises, but less than half the median per period
    assert trend(up, False, Fraction(0)) == "false"
    zigzag = [(i, Fraction(v)) for i, v in enumerate([3, 1, 4, 1, 5, 2])]
    assert trend(zigzag, True, Fraction(0)) == "false"


# ---------- packs (3.T32) ----------

def test_T32_pack_predicate_without_a_column_or_with_a_core_name_does_not_load():
    reg = Registry()
    with pytest.raises(PackRejected):
        reg.add_pack("x", {"x:a": {"tools": ["trace_funds"], "value": "ratio", "n_min": 1, "khuon": "T"}})
    with pytest.raises(PackRejected):
        reg.add_pack("x", {"x:sum_amount": {"tools": ["trace_funds"], "value": "money", "n_min": 1, "direction": "up_only", "khuon": "Q"}})
    with pytest.raises(PackRejected):
        reg.add_pack("x", {"y:b": {"tools": ["trace_funds"], "value": "money", "n_min": 1, "direction": "up_only", "khuon": "Q"}})
    assert "x:a" not in reg.specs


def test_the_ponzi_pack_predicates_load():
    pack = yaml.safe_load((CATALOG_PATH.parent / "goi-ponzi.yaml").read_text(encoding="utf-8"))
    reg = Registry()
    reg.add_pack("ponzi", pack["predicates"])
    assert reg.get("ponzi:paid_by_others").direction == "both_ends"


# ---------- holes found by mutation ----------

def cp(rows, visible=None, blind=0):
    vis = visible if visible is not None else {r["unit"]: r["amount"] for r in rows}
    return Step("c1", "case:1", "counterparty_profile", {}, 1, "ok", rows, {"coverage": {"visible": vis, "blind": blind}})


def cp_row(u, amount=100, count=10, rnd=5, cat=None):
    return {"unit": u, "role": "payer", "amount": amount, "count": count, "round_count": rnd, "is_new": False, "is_repeat": True,
            "round_share": Fraction(rnd, count), "verified_org": False, "linked": False, "purpose_category": cat}


def test_Q5_a_predicate_that_moves_both_ways_is_sensitive_under_any_operator():
    so = steps(c1=cp([cp_row(f"u{i}") for i in range(12)], blind=1200))
    c = {"stance": "contradicts", "expr": leaf("c1", "round_share", ">=", "0.1")}
    assert run(c, so).state == TRUE
    assert run(c, so, Context(clearing=True)).state == NE


def test_a_tainted_claim_does_not_clear_even_before_the_checker_sees_it():
    so = steps(c1=cp([cp_row(f"u{i}", cat="mua_hang") for i in range(12)]))
    c = {"stance": "contradicts", "expr": leaf("c1", "sum_amount", ">=", "1",
                                               filter=[{"column": "purpose_category", "operator": "=", "value": "mua_hang"}])}
    r = run(c, so, Context(clearing=True))
    assert r.tainted and r.state == NE and "tainted_clearing" in r.why
    assert run(c, so).state == TRUE


def test_ratio_whose_denominator_can_still_grow_is_sensitive():
    so = steps(a=trace([flow(f"u{i}", 10) for i in range(12)], blind=120, sid="a"))
    e = {"op": "ratio", "num": leaf("a", "sum_amount"), "den": leaf("a", "sum_amount"), "operator": ">=", "threshold": "1"}
    assert run({"stance": "contradicts", "expr": e}, so).state == TRUE
    assert run({"stance": "contradicts", "expr": e}, so, Context(clearing=True)).state == NE


def test_money_flagged_after_an_action_is_left_out():
    rows = [flow("a", 10), {**flow("b", 90), "post_action": {"action_kind": "user_warning"}}]
    so = steps(s1=trace(rows))
    assert run({"stance": "supports", "expr": leaf("s1", "sum_amount", "=", "10")}, so).state == TRUE


def test_ratio_of_a_series_is_not_evaluable():
    rows = [{"period": k, "in": 10, "out": 5, "new_payers": 1, "returning_payers": 0, "out_over_new_in": None, "net": 5} for k in range(6)]
    so = steps(g=Step("g", "case:1", "growth_curve", {}, 1, "ok", rows, {}))
    e = {"op": "ratio", "num": leaf("g", "new_payer_series"), "den": leaf("g", "sum_amount", args={"column": "in"}),
         "operator": ">=", "threshold": "0"}
    assert run({"stance": "supports", "expr": e}, so).state == NE


def test_funded_by_share_needs_five_payouts_and_three_payees():
    rows = [r for r in funding({"fifo": (9, 0)})("s1").rows if r["payout"] in ("p0", "p1", "p2", "p3")]
    so = steps(s1=Step("s1", "case:1", "source_of_funds", {}, 1, "ok", rows, {}))
    assert run(SHARE, so).state == NE
