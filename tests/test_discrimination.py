"""Discriminating power on the reference set (part 5 section 6): normalising a claim (6.2), the same age (6.1) and the
counts per reference type (6.3)."""

from dataclasses import replace
from datetime import date, timedelta
from fractions import Fraction
from pathlib import Path

import pytest

from evidentia import run_core as rc
from evidentia.claims import FALSE, NE, TRUE, Step
from evidentia.decision import DecisionPolicy
from evidentia.discrimination import (
    Frame,
    NotNormal,
    Template,
    age_of,
    counts,
    discriminating,
    indicator_met,
    instantiate,
    normalise,
    state_on,
)
from evidentia.ledger import Submission
from evidentia.predicates import Registry
from evidentia.refset import CASE, CLUSTER, DAY_S, SYS, UNIT, ReferenceSet, RefType, Writer, _case, build_cluster
from evidentia.tools import Toolbox

ROOT = Path(__file__).resolve().parents[1]
REG = Registry()


def inv(seed=0, periods=6, **kw):
    p = {"joins": 2, "deposit": 100, "rate": 10, "lag": 1} | kw
    return build_cluster(RefType("I", "suspect", (("investors", p),)), seed, periods)


def frame(c, age, packs=None):
    return Frame(Toolbox(c.led, packs=packs), c.case_id, c.at_age(age), 7)


def calls(*specs):
    """step id -> Step, as the checker's light index gives them: tool and params, no rows."""
    out = {f"s{i}": Step(f"s{i}", "case:ref", tool, params, 0, "ok") for i, (tool, params) in enumerate(specs)}
    return out.get


def leaf(pred, op, th, ref="s0", **extra):
    return {"predicate": pred, "tool_call_ref": ref, "args": extra.pop("args", {}), "operator": op, "threshold": th,
            **extra}


def claim(expr):
    return {"stance": "supports", "expr": expr}


def hand(build):
    """A cluster written by hand around an operator `acc:op`, read one day after `build(w, op)` ran."""
    w = Writer("hand")
    op = w.party("op")
    w.watch = op
    _case(w, op, w.clock.now_us() + 30 * DAY_S * 1_000_000, "policy:ref")
    build(w, op)
    w.days(1)
    return Frame(Toolbox(w.led), CASE, w.led.head()["ledger_offset"], 7)


def kin_of_op(w, name):
    """A party sharing the operator's phone: linked to the cluster (3.2)."""
    pid = f"party:{name}"
    w._write([("PartyRegistered", {"party_id": pid, "party_kind": "individual", "display_name": name,
                                   "phone_token": "tok:op"}, "observed"),
              ("KYCVerified", {"party_id": pid, "level": "full", "method": "nfc_chip"}, "attested")])
    w._write([("AccountOpened", {"account_id": f"acc:{name}", "account_type": "current", "holder_party_id": pid,
                                 "currency": "VND", "opened_channel": "app", "onboarding_point_id": "pt:x"}, "observed")])
    w.bal[f"acc:{name}"], w.seq[f"acc:{name}"] = 0, 0
    return f"acc:{name}"


def pay_out(w, frm, to, amount):
    """To an account at another institution."""
    w.n += 1
    tid = f"t:{w.n}"
    w.clock.advance(seconds=60)
    w._write([("TransferInitiated", {"transfer_id": tid, "rail": "interbank_fast", "from_ref": frm, "to_ref": to,
                                     "amount": amount, "currency": "VND", "end_to_end_id": f"e:{tid}"}, "observed"),
              ("TransferCompleted", {"transfer_id": tid, "completed_at": w.now()}, "observed"),
              w._posting(tid, frm, "debit", amount)])


GROWTH = calls(("growth_curve", {}))
NETPOS = calls(("counterparty_net_position", {}))


# ---------- 6.2: to the common form ----------

def test_5_6_2_money_becomes_a_share_of_what_unlinked_payers_paid_in():
    fr = frame(inv(), 3)                                        # 2 payers a period, 4 periods: 800 paid in
    assert fr.scale({}) == (800 * UNIT, 8)
    tpl = normalise(claim(leaf("sum_amount", ">=", 400 * UNIT, args={"column": "in"})), GROWTH, fr, REG)
    assert tpl.claim["expr"]["threshold"] == {"$share": "1/2"}
    big = frame(inv(joins=4), 3)                                # twice as many payers
    c, _ = instantiate(tpl, big, REG)
    assert c["expr"]["threshold"] == str(800 * UNIT)


def test_5_6_2_a_count_becomes_a_share_of_the_unlinked_payers():
    fr = frame(inv(), 3)
    tpl = normalise(claim(leaf("net_winners", ">=", 2)), NETPOS, fr, REG)
    assert tpl.claim["expr"]["threshold"] == {"$share": "1/4"}
    c, _ = instantiate(tpl, frame(inv(joins=4), 3), REG)
    assert c["expr"]["threshold"] == "4"


def test_5_6_2_net_winners_by_amount_is_money():
    fr = frame(inv(), 3)
    tpl = normalise(claim(leaf("net_winners", ">=", 80 * UNIT, args={"measure": "amount"})), NETPOS, fr, REG)
    assert tpl.claim["expr"]["threshold"] == {"$share": "1/10"}


def test_5_6_2_the_threshold_changes_with_the_quantity():
    """The spec's own example: "≥ 12 people" on a cluster of 60 payers is "≥ 20%"."""
    fr = frame(inv(joins=15), 3)
    assert fr.scale({})[1] == 60
    tpl = normalise(claim(leaf("count_distinct", ">=", 12, args={"column": "unit"})), NETPOS, fr, REG)
    assert Fraction(tpl.claim["expr"]["threshold"]["$share"]) == Fraction(20, 100)


@pytest.mark.parametrize("expr", [
    leaf("round_share", ">=", "1/2"),
    {"op": "ratio", "num": {"predicate": "sum_amount", "tool_call_ref": "s0", "args": {"column": "out"}},
     "den": {"predicate": "sum_amount", "tool_call_ref": "s0", "args": {"column": "in"}}, "operator": ">=",
     "threshold": "3/10"},
    leaf("sum_amount", ">=", "policy.big", args={"column": "in"}),
    leaf("new_payer_series", "trend_up", "0"),
])
def test_5_6_2_ratios_policy_parameters_and_trends_are_kept(expr):
    fr = frame(inv(), 3)
    tool = "counterparty_profile" if expr.get("predicate") == "round_share" else "growth_curve"
    tpl = normalise(claim(expr), calls((tool, {})), fr, REG)
    assert tpl.claim["expr"] == expr


@pytest.mark.parametrize("op,th", [("=", 100), ("in", [1, 2])])
def test_5_6_2_equality_on_an_absolute_quantity_is_not_normalisable(op, th):
    with pytest.raises(NotNormal) as e:
        normalise(claim(leaf("sum_amount", op, th, args={"column": "in"})), GROWTH, frame(inv(), 3), REG)
    assert e.value.why == "absolute_equality"


def test_5_6_2_equality_on_a_ratio_is_kept():
    expr = leaf("round_share", "=", "1/2")
    assert normalise(claim(expr), calls(("counterparty_profile", {})), frame(inv(), 3), REG).claim["expr"] == expr


def test_5_6_2_a_predicate_marked_K_is_not_normalisable():
    with pytest.raises(NotNormal) as e:
        normalise(claim(leaf("external_category", ">=", "1/2", args={"category": "x"})),
                  calls(("counterparty_profile", {})), frame(inv(), 3), REG)
    assert e.value.why == "K"


def test_5_6_2_no_payer_no_scale():
    c = build_cluster(RefType("S", "legit", (("skim", {}),)), 0, 3)
    assert c.at_age(1) is None                                  # never live: no age to read it at
    fr = Frame(Toolbox(c.led), c.case_id, c.ends[1], 7)
    with pytest.raises(NotNormal) as e:
        normalise(claim(leaf("sum_amount", ">=", 1, args={"column": "in"})), GROWTH, fr, REG)
    assert e.value.why == "no_payers"


# identifiers

def test_5_6_2_the_case_cluster_in_a_parameter_is_the_core_role_and_comes_back_as_the_others():
    a, b = inv(), inv(seed=1)
    fa = frame(a, 3)
    get = calls(("trace_funds", {"ref": "acc:op"}), ("growth_curve", {"cluster": fa.case.cluster_id}))
    expr = {"op": "all", "args": [leaf("path_exists", "exists", None), leaf("sum_amount", ">=", 1, ref="s1",
                                                                             args={"column": "in"})]}
    tpl = normalise(claim(expr), get, fa, REG)
    assert tpl.calls["s0"][1]["ref"] == {"$role": "core", "$as": "account"}
    assert tpl.calls["s1"][1]["cluster"] == {"$role": "core", "$as": "cluster"}
    _, cs = instantiate(tpl, frame(b, 3), REG)
    assert cs["s0"][1]["ref"] == "acc:op" and cs["s1"][1]["cluster"] == frame(b, 3).case.cluster_id


def test_5_6_2_any_other_identifier_in_a_parameter_is_not_normalisable():
    with pytest.raises(NotNormal) as e:
        normalise(claim(leaf("path_exists", "exists", None)), calls(("trace_funds", {"ref": "party:i00"})),
                  frame(inv(), 3), REG)
    assert e.value.why == "identifier_in_params"


def test_5_6_2_an_identifier_in_a_filter_becomes_its_role_and_the_members_of_that_role():
    fr = frame(inv(rate=40), 3)                                 # 120 back on 100 paid in
    assert fr.roles()["party:i00"] == "net_winner"
    f = [{"column": "unit", "operator": "=", "value": "party:i00"}]
    tpl = normalise(claim(leaf("count_distinct", ">=", 1, args={"column": "unit"}, filter=f)), NETPOS, fr, REG)
    assert tpl.claim["expr"]["filter"] == [{"column": "unit", "operator": "in", "value": ["$net_winner"]}]
    other = frame(inv(seed=1, joins=3, rate=40), 3)
    c, _ = instantiate(tpl, other, REG)
    assert c["expr"]["filter"][0]["value"] == other.members("net_winner") and len(other.members("net_winner")) > 1


@pytest.mark.parametrize("cond,why", [
    ({"column": "unit", "operator": "=", "value": "party:nobody"}, "no_role"),
    ({"column": "unit", "operator": "!=", "value": "party:i00"}, "identifier"),
])
def test_5_6_2_an_identifier_with_no_role_or_a_negated_one_is_not_normalisable(cond, why):
    with pytest.raises(NotNormal) as e:
        normalise(claim(leaf("count_distinct", ">=", 1, args={"column": "unit"}, filter=[cond])), NETPOS,
                  frame(inv(), 3), REG)
    assert e.value.why == why


def test_5_6_2_roles_of_a_cluster():
    shop = build_cluster(RefType("S", "legit", (("shop", {"buyers": 3, "spend": 10, "supplier": 50}),)), 0, 3)
    r = frame(shop, 2).roles()
    assert r["party:op"] == "core" and r["acc:op"] == "core" and r["party:s0sup"] == "verified_org"
    assert r["party:s0b2_0"] == "depositor"                       # the narrowest role that fits
    r = frame(inv(lag=9), 3).roles()                              # paid nothing back yet: depositors, not winners
    assert r["party:i00"] == "depositor"
    assert frame(inv(rate=40), 3).roles()["party:i00"] == "net_winner"


def test_5_6_2_a_payer_who_is_not_a_depositor_is_a_new_or_returning_payer():
    """The leg that took a 40-leg pot first got back more than ten times what it paid: not a depositor."""
    ring = build_cluster(RefType("R", "legit", (("ring", {"legs": 40, "level": 10, "fee": 3}),)), 0, 3)
    assert frame(ring, 0).roles()["party:r00_0"] == "new_payer"
    assert frame(ring, 1).roles()["party:r00_0"] == "returning_payer"
    assert frame(ring, 1).roles()["party:r00_5"] == "depositor"


def test_5_6_2_money_paid_in_by_the_cluster_itself_is_not_in_the_scale():
    c = build_cluster(RefType("X", "legit", (("investors", {"joins": 2, "deposit": 100, "rate": 0}),)), 0, 3)
    assert frame(c, 1).scale({}) == (400 * UNIT, 4)


def test_5_6_2_outside_accounts_are_external_in_or_out():
    def build(w, op):
        w.pay("ext:far", op, 100)
        pay_out(w, op, "ext:away", 50)
    r = hand(build).roles()
    assert r["ext:far"] == "external_in_network" and r["ext:away"] == "external_out"


def test_5_6_2_a_member_of_the_cluster_outside_its_core_is_extended():
    def build(w, op):
        x = w.party("x")
        w.pay("ext:x", x, 100)
        w.pay(x, op, 100)
        m = [{"ref": "party:op", "c": "0.95", "tier": "core", "basis_families": ["identity"]},
             {"ref": "party:x", "c": "0.6", "tier": "extended", "basis_families": ["identity"]}]
        first = w.led.scan(1, 1)[0]["id"]
        w.led.append([Submission("EntityResolved", {"resolved_entity_id": CLUSTER, "version": 2, "members": m,
                                                    "confidence": "0.9"}, w.now(), "inferred", confidence="0.9",
                                 derived_from=[first])], SYS)
    assert hand(build).roles()["party:x"] == "extended"


def test_5_6_2_money_from_a_payer_linked_to_the_cluster_is_not_in_the_scale():
    def build(w, op):
        kin = kin_of_op(w, "kin")
        w.pay("ext:kin", kin, 500)
        w.pay(kin, op, 500)
        x = w.party("x")
        w.pay("ext:x", x, 100)
        w.pay(x, op, 100)
    assert hand(build).scale({}) == (100, 1)


# periods

def test_5_6_2_a_window_becomes_periods_back_from_the_current_one():
    a, b = inv(periods=8), inv(seed=1, periods=8)
    fa = frame(a, 6)
    start = fa.date_back(2, "from")
    get = calls(("growth_curve", {"window": {"from": start, "to": fa.date_back(0, "to")}}))
    tpl = normalise(claim(leaf("sum_amount", ">=", 1, args={"column": "in"})), get, fa, REG)
    assert tpl.calls["s0"][1]["window"] == {"from": {"$back": 2}, "to": {"$back": 0}}
    fb = frame(b, 4)
    _, cs = instantiate(tpl, fb, REG)
    assert cs["s0"][1]["window"] == {"from": fb.date_back(2, "from"), "to": fb.date_back(0, "to")}
    assert fb.date_back(2, "from") < start
    assert date.fromisoformat(fb.date_back(0, "to")) - date.fromisoformat(fb.date_back(0, "from")) == timedelta(days=6)
    assert date.fromisoformat(fb.date_back(0, "to")).weekday() == 6                    # a period ends on a Sunday


def test_5_6_2_the_scale_is_taken_in_the_window_of_the_call():
    fr = frame(inv(periods=8), 6)
    assert fr.scale({"window": {"from": fr.date_back(1, "from"), "to": fr.date_back(0, "to")}}) == (400 * UNIT, 4)


def test_5_6_2_filters_on_money_counts_dates_and_periods():
    fr = frame(inv(periods=8), 6)
    f = [{"column": "in", "operator": ">=", "value": 140 * UNIT},
         {"column": "period", "operator": ">=", "value": fr.current - 2},
         {"column": "first_in", "operator": ">=", "value": fr.date_back(3, "from")},
         {"column": "in", "operator": "<=", "value": "policy.x"},
         {"column": "first_in", "operator": "<=", "value": fr.date_back(1, "to")}]
    tpl = normalise(claim(leaf("count_distinct", ">=", 1, args={"column": "unit"}, filter=f)), NETPOS, fr, REG)
    assert tpl.claim["expr"]["filter"] == [
        {"column": "in", "operator": ">=", "value": {"$share": "1/10"}},
        {"column": "period", "operator": ">=", "value": {"$period": 2}},
        {"column": "first_in", "operator": ">=", "value": {"$back": 3, "$edge": "from"}},
        f[3],
        {"column": "first_in", "operator": "<=", "value": {"$back": 1, "$edge": "to"}}]
    other = frame(inv(seed=1, periods=8, joins=4), 4)
    c, _ = instantiate(tpl, other, REG)
    assert [x["value"] for x in c["expr"]["filter"]] == [str(200 * UNIT), other.current - 2,
                                                          other.date_back(3, "from"), "policy.x",
                                                          other.date_back(1, "to")]


def test_5_6_2_count_columns_scale_by_payers_and_equality_on_money_is_refused():
    fr = frame(inv(), 3)
    f = [{"column": "new_payers", "operator": ">=", "value": 4}]
    tpl = normalise(claim(leaf("count_distinct", ">=", 1, args={"column": "period"}, filter=f)), GROWTH, fr, REG)
    assert tpl.claim["expr"]["filter"][0]["value"] == {"$share": "1/2"}
    with pytest.raises(NotNormal):
        normalise(claim(leaf("count_distinct", ">=", 1, args={"column": "period"},
                             filter=[{"column": "in", "operator": "=", "value": 100}])), GROWTH, fr, REG)


# ---------- 6.1: the same age ----------

def test_5_6_1_the_age_of_a_cluster_counts_periods_from_the_first_unlinked_payer():
    c = inv(periods=8)
    assert [age_of(Toolbox(c.led), c.case_id, c.at_age(k), 7) for k in (0, 3, 7)] == [0, 3, 7]


def test_5_6_1_counts_read_every_cluster_at_the_case_age():
    tpl = normalise(claim(leaf("count_distinct", ">=", 1, args={"column": "period"})), GROWTH, frame(inv(), 3), REG)
    young = [inv(seed=s, periods=3) for s in range(2)]           # too young for age 5 and still live: left out
    old = [inv(seed=s, periods=8) for s in range(3)]
    assert counts(tpl, {"Y": young, "O": old}, 5, REG, 7) == {"O": (3, 3), "Y": (0, 0)}


def test_5_6_1_the_count_threshold_follows_the_age():
    """"Periods with money in ≥ all of them" holds at any age only when read at that age."""
    fr = frame(inv(periods=8), 3)
    tpl = normalise(claim(leaf("count_distinct", ">=", 4, args={"column": "period"})), GROWTH, fr, REG)
    tpl = Template({**tpl.claim, "expr": {**tpl.claim["expr"], "threshold": "4"}}, tpl.calls)
    cs = {"A": [inv(seed=s, periods=8) for s in range(3)]}
    assert counts(tpl, cs, 3, REG, 7) == {"A": (3, 3)}
    assert counts(tpl, cs, 2, REG, 7) == {"A": (0, 3)}


# ---------- 6.3: counting ----------

def test_6_3_clusters_where_the_claim_is_not_evaluable_leave_the_denominator():
    fr = frame(inv(rate=40), 3)
    tpl = normalise(claim(leaf("net_winners", ">=", 2)), NETPOS, fr, REG)
    few = [inv(seed=s, joins=1, until=1, rate=40) for s in range(2)]       # one payer: below n_min
    many = [inv(seed=s, rate=40) for s in range(2)]
    assert state_on(tpl, frame(few[0], 3), REG) == NE
    assert counts(tpl, {"F": few, "M": many}, 3, REG, 7) == {"F": (0, 0), "M": (2, 2)}


def test_6_3_a_role_with_no_member_there_is_not_evaluable_there():
    fr = frame(inv(rate=40), 3)
    f = [{"column": "unit", "operator": "=", "value": "party:i00"}]
    tpl = normalise(claim(leaf("count_distinct", ">=", 1, args={"column": "unit"}, filter=f)), NETPOS, fr, REG)
    assert state_on(tpl, frame(inv(rate=0), 3), REG) == NE                # nobody wins where no interest is paid
    gone = normalise(claim(leaf("sum_amount", "absent", None, args={"column": "out"}, filter=f)), NETPOS, fr, REG)
    assert state_on(gone, frame(inv(rate=0), 3), REG) == NE                # not "absent": not comparable


def test_6_3_a_tool_that_refuses_on_the_cluster_is_not_evaluable_there():
    tpl = Template(claim(leaf("sum_amount", ">=", "1", args={"column": "in"})), {"s0": ("growth_curve", {"x": 1})})
    assert state_on(tpl, frame(inv(), 3), REG) in (NE, TRUE)
    tpl = Template(claim(leaf("sum_amount", ">=", "1", args={"column": "in"})), {"s0": ("no_such_tool", {})})
    assert state_on(tpl, frame(inv(), 3), REG) == NE


def test_6_3_a_false_claim_counts_in_the_denominator():
    tpl = Template(claim(leaf("sum_amount", ">=", str(10 ** 12), args={"column": "in"})),
                   {"s0": ("growth_curve", {})})
    assert state_on(tpl, frame(inv(), 3), REG) == FALSE
    assert counts(tpl, {"A": [inv()]}, 3, REG, 7) == {"A": (0, 1)}


SETUP = rc.load_setup([(ROOT / "docs/dac-ta/goi-ponzi.yaml", ROOT / "packs/ponzi/code.py")],
                      ROOT / "packs/ponzi/policy.yaml")


def test_6_3_only_clusters_where_the_indicator_is_met_on_the_opposite_side():
    packs = SETUP.by_version()
    p = build_cluster(RefType("P", "suspect", (("investors", {"joins": 3, "deposit": 100, "rate": 15, "lag": 1}),
                                                ("skim", {"share": 20, "from": 2}))), 0, 10, setup=SETUP)
    ring = build_cluster(RefType("R", "legit", (("ring", {"legs": 10, "level": 10}),)), 0, 10, setup=SETUP)
    met = indicator_met(packs, "ponzi", "ponzi:I1")
    states = [next(r["state"] for r in Toolbox(c.led, packs=packs).run(c.case_id, "score_typology",
                                                                         {"typology_id": "ponzi"}, c.at_age(8))[0]
                   if r["indicator_id"] == "ponzi:I1") for c in (p, ring)]
    assert states[0] == "met" and states[1] != "met"
    assert met(p, p.at_age(8)) and not met(ring, ring.at_age(8))
    tpl = Template(claim(leaf("sum_amount", ">=", "1", args={"column": "in"})), {"s0": ("growth_curve", {})})
    assert counts(tpl, {"X": [p, ring]}, 8, REG, 7, keep=met, packs=packs) == {"X": (1, 1)}
    assert not indicator_met(packs, "nope", "nope:I1")(p, p.at_age(8))


def test_5_6_1_a_set_built_with_the_packs_installed_is_another_version():
    ts = [RefType("A", "legit", (("skim", {}),))]
    assert ReferenceSet(ts, 1, 1).version != ReferenceSet(ts, 1, 1, setup=SETUP).version
    other = replace(SETUP, runs={"x@1": next(iter(SETUP.runs.values()))})              # same values, other packs
    assert ReferenceSet(ts, 1, 1, setup=other).version != ReferenceSet(ts, 1, 1, setup=SETUP).version
    c = ReferenceSet(ts, 1, 1, setup=SETUP).clusters("A")[0]
    [opened] = [e["payload"] for e in c.led.scan(type_="CaseOpened")]
    [active] = [e["payload"] for e in c.led.scan(type_="PolicyVersionActivated")]
    assert opened["policy_version"] == active["policy_version"] == rc.POLICY_VERSION
    assert c.led.scan(type_="TypologyPublished")


def test_6_3_the_counts_go_through_the_rule_of_part_5():
    """A quarter of the payers already ahead: true on rings (the legs that took the pot), false on a young scheme
    paying 15% a period."""
    sus = RefType("P", "suspect", (("investors", {"joins": [2, 4], "deposit": 100, "rate": 15, "lag": 1}),))
    leg = RefType("L", "legit", (("ring", {"legs": [8, 10], "level": 10, "fee": 2}),))
    rs = ReferenceSet([sus, leg], per_type=3, periods=6)
    fr = frame(rs.clusters("L")[0], 4)
    tpl = normalise(claim(leaf("net_winners", ">=", 2)), NETPOS, fr, REG)
    assert tpl.claim["expr"]["threshold"] == {"$share": "1/4"}
    small = DecisionPolicy(disc_min_clusters=3)
    assert counts(tpl, {"P": rs.clusters("P"), "L": rs.clusters("L")}, 4, REG, 7) == {"L": (3, 3), "P": (0, 3)}
    assert discriminating(tpl, rs, ["P"], ["L"], 4, REG, small)
    assert not discriminating(tpl, rs, ["L"], ["P"], 4, REG, small)
    assert not discriminating(tpl, rs, ["P"], ["P"], 4, REG, small)                    # nothing on its own side

    def only_p(c, offset):
        return c.type_id == "P"
    assert discriminating(tpl, rs, ["P"], ["L"], 4, REG, small, keep_opposite=only_p)  # the filter: opposite only
    assert not discriminating(tpl, rs, ["P"], ["L"], 4, REG, DecisionPolicy())          # 3 clusters are too few
    assert discriminating(tpl, rs, ["P"], None, 4, REG, small)                         # novel_legit: no own side


# ---------- on the institution's own case ----------

def test_5_6_2_a_claim_of_a_real_case_is_normalised_and_measured():
    from .test_submit import Case
    c = Case()
    ck = c.writer.ck
    step_of = ck._light(ck._index())
    off = c.led.head()["ledger_offset"]
    fr = Frame(c.writer.tb, c.w.case, off, 7)
    raw = claim(leaf("sum_amount", ">=", c.total // 2, ref=c.call, args={"column": "in"}))
    tpl = normalise(raw, step_of, fr, REG)
    th = tpl.claim["expr"]["threshold"]
    assert set(th) == {"$share"} and Fraction(0) < Fraction(th["$share"]) <= 1
    assert counts(tpl, {"A": [inv(seed=s, periods=6) for s in range(2)]}, 3, REG, 7) == {"A": (2, 2)}
