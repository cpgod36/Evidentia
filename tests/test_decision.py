"""The decision function (part 5): 5.B1-B6, 5.T1-T4, T6-T8, T12-T18, T21-T26, T29, and 5.Q1-Q11 where they bite."""

import itertools
import random
from dataclasses import replace
from fractions import Fraction

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from evidentia.decision import (
    AMBIGUOUS,
    BLIND,
    DOWN,
    EXPLAINED,
    FAILED,
    FAILED_MANDATORY,
    INDICATOR,
    LOOK_ALIKE,
    MET,
    NE,
    NO_MATCH,
    NOT_RUN,
    NOVEL_LEGIT,
    REFUTED,
    STANDS,
    SUSPICION,
    TYPOLOGY,
    UNCLASSIFIED,
    UNSORTED,
    UP,
    ClaimFacts,
    DecisionPolicy,
    LookAlike,
    Override,
    Scoring,
    Situation,
    admit,
    apply,
    attempt_allowed,
    cell,
    challenge_verdict,
    challenger_error,
    decide,
    discriminates,
    indicator_table,
    mandatory,
    mixed_hypotheses,
    needs_two_to_clear,
    objection_valid,
    operators,
    override_id,
    override_key,
    positive_evidence,
    predicates,
    rounded,
    settle,
    sigma,
    status,
    suspect,
    takes_effect,
    top_contradictions,
)

POL = DecisionPolicy()

# The illustrative weights of section 4: they give every g of the example table to three decimals.
W = {"I1": ("1.75", "0.55"), "I2": ("1.75", "0"), "I3": ("1.2", "0"), "I4": ("0.4", "0"), "I5": ("0.4", "0"),
     "I6": ("0.3", "0"), "I7": ("0.4", "0"), "I8": ("0.4", "0")}
P = Scoring("P", Fraction(-3), {i: (Fraction(w), Fraction(u)) for i, (w, u) in W.items()}, frozenset({"I1", "I2"}))


def c(i, t="P"):
    return cell(t, i)


LA = {"hui": LookAlike("hui", "P", frozenset({c("I3"), c("I4"), c("I7")})),
      "quy": LookAlike("quy", "P", frozenset({c("I3"), c("I4")})),
      "startup": LookAlike("startup", "P", frozenset({c("I1"), c("I2"), c("I3"), c("I5")}))}


def board(s, t="P", n=8):
    return {cell(t, f"I{k + 1}"): {"m": MET, "f": FAILED, "n": NE, "e": EXPLAINED}[ch] for k, ch in enumerate(s[:n])}


def sit(s, **kw):
    return Situation(board(s), (P,), LA, **kw)


def facts(cid, tools, cells, positive=True, ops=(">=",), tainted=False, preds=("p",), rare=False):
    return ClaimFacts(cid, frozenset(tools), frozenset(ops), frozenset(preds), tainted, positive, frozenset(cells), rare)


def novel(cells, oid="ov:n"):
    return Override(oid, NOVEL_LEGIT, NOVEL_LEGIT, DOWN, frozenset(cells), "hyp:n")


def run(situation, proposals, results=None, objections=None, ran=True):
    """The whole path: 5.2 checks, the mandatory test, the status, what takes effect, then section 4."""
    effective, statuses = [], []
    for o, claims in proposals:
        ok, _why = admit(o, claims, P.core_cells(), POL)
        if ok is None:
            continue
        st_ = status(o.direction, ran, (results or {}).get(o.id), (objections or {}).get(o.id, False))
        statuses.append((o.direction, st_))
        if takes_effect(o.direction, st_):
            effective.append(ok)
    return decide(situation, effective, POL), statuses


def remaining_of(situation, accepted):
    m = suspect(situation, POL)
    b = decide(situation, [], POL).c1.board
    return {i: (b[cell(m.typology_id, i)], i in m.core) for i in m.weights if cell(m.typology_id, i) not in accepted}


# ---------- g (section 3) ----------

def test_section3_the_illustrative_weights_respect_the_constraints():
    assert P.problems(POL) == []
    bad = Scoring("X", Fraction(0), {"a": (Fraction(1, 20), Fraction(0)), "b": (Fraction(1), Fraction(1)),
                                     "c": (Fraction(1, 2), Fraction(1))}, frozenset({"a", "b"}))
    assert bad.problems(POL) == ["core_weight:a", "core_weight:b", "w_u:c"]
    assert Scoring("Y", Fraction(0), {"a": (Fraction(1), Fraction(0))}, frozenset()).problems(POL) == ["no_core"]


def test_section3_confidence_is_rounded_to_three_decimals_and_the_same_everywhere():
    assert rounded(sigma(Fraction(16, 5))) == "0.961"
    assert rounded(sigma(Fraction(0))) == "0.500"
    assert str(sigma(Fraction(1, 3))) == "0.5825702064623146768663946139"        # fixed context: byte for byte


def test_T1_exhaustive_tables_g_and_the_core_condition_are_monotone():
    """All 4^8 tables of the typology: raising one cell in suspicion never lowers g nor takes eligibility away;
    failed and explained score the same."""
    ids = list(P.weights)
    g = {}
    for states in itertools.product((MET, NE, FAILED, EXPLAINED), repeat=len(ids)):
        g[states] = P.z({c(i): s for i, s in zip(ids, states, strict=True)})
    up = {FAILED: NE, EXPLAINED: NE, NE: MET}
    bad = 0
    for states, z in g.items():
        for k, s in enumerate(states):
            if s == FAILED:
                bad += g[states[:k] + (EXPLAINED,) + states[k + 1:]] != z
            if s in up:
                raised = states[:k] + (up[s],) + states[k + 1:]
                b0 = {c(i): x for i, x in zip(ids, states, strict=True)}
                b1 = {c(i): x for i, x in zip(ids, raised, strict=True)}
                bad += g[raised] < z or (P.eligible(b0) and not P.eligible(b1))
    assert len(g) == 65_536 and bad == 0
    zs = sorted(set(g.values()))                                         # sigma keeps the order of z
    assert all(sigma(a) <= sigma(b) for a, b in itertools.pairwise(zs))


def test_T4_failed_to_not_evaluable_does_not_lower_g():
    for k in range(8):
        s = list("ffffffff")
        before = P.g(board("".join(s)))
        s[k] = "n"
        assert P.g(board("".join(s))) >= before


# ---------- the table (section 2) ----------

def test_B1_only_a_met_cell_is_explained_whoever_covers_it():
    s = sit("nmmmmmmf", standing=frozenset({"startup"}))
    d = decide(s, [Override("ov:i", INDICATOR, c("I1"), DOWN, frozenset({c("I1")})), novel({c("I1")})], POL)
    assert d.c1.board[c("I1")] == NE and d.agent.board[c("I1")] == NE
    assert d.c1.board[c("I2")] == EXPLAINED


def test_B2_a_standing_look_alike_covers_exactly_its_explains():
    d = decide(sit("mmmmmmmf", standing=frozenset({"quy"})), [], POL)
    assert {k for k, v in d.c1.board.items() if v == EXPLAINED} == {c("I3"), c("I4")}
    assert d.c1.explained_by == {c("I3"): "quy", c("I4"): "quy"}


def test_B3_raising_a_look_alike_puts_its_cells_back_and_raising_an_indicator_makes_it_met():
    s = sit("mmmmfmmf", standing=frozenset({"quy"}))
    d = decide(s, [Override("ov:q", LOOK_ALIKE, "quy", UP), Override("ov:5", INDICATOR, c("I5"), UP)], POL)
    assert d.agent.board == board("mmmmmmmf")


def test_B4_a_cell_covered_and_raised_is_met():
    d = decide(sit("mmmmmmmf", standing=frozenset({"quy"})), [Override("ov:3", INDICATOR, c("I3"), UP)], POL)
    assert d.agent.board[c("I3")] == MET and d.agent.board[c("I4")] == EXPLAINED


def test_B6_a_look_alike_refuted_by_the_data_makes_the_case_unsorted():
    d = decide(sit("ffffmfff", standing=frozenset({"quy"}), detectors_on=frozenset({"P"}), demoted=frozenset({"tt"})),
               [], POL)
    assert d.c1.verdict == UNSORTED and d.agent.verdict == UNSORTED


ALL_OVERRIDES = [Override("ov:i1", INDICATOR, c("I1"), DOWN, frozenset({c("I1")})),
                 Override("ov:i2", INDICATOR, c("I2"), UP), Override("ov:i3", INDICATOR, c("I3"), DOWN, frozenset({c("I3")})),
                 Override("ov:i5", INDICATOR, c("I5"), UP), Override("ov:la", LOOK_ALIKE, "quy", DOWN, LA["quy"].explains),
                 Override("ov:lu", LOOK_ALIKE, "hui", UP), Override("ov:n", NOVEL_LEGIT, NOVEL_LEGIT, DOWN,
                                                                     frozenset({c("I6"), c("I7")}))]
STATE = st.sampled_from([MET, FAILED, NE])


@settings(max_examples=300, deadline=None)
@given(st.lists(STATE, min_size=8, max_size=8), st.lists(st.sampled_from(range(len(ALL_OVERRIDES))), unique=True),
       st.randoms(use_true_random=False))
def test_B5_T2_order_does_not_matter_down_never_raises_up_never_lowers(states, picked, rnd):
    raw = {c(f"I{k + 1}"): s for k, s in enumerate(states)}
    s = Situation(raw, (P,), LA, standing=frozenset({"hui"}))
    ovs = [ALL_OVERRIDES[k] for k in picked]
    base = decide(s, ovs, POL)
    shuffled = ovs[:]
    rnd.shuffle(shuffled)
    again = decide(s, shuffled, POL)
    assert again.agent.board == base.agent.board and again.agent.verdict == base.agent.verdict
    for o in ALL_OVERRIDES:
        if o in ovs:
            continue
        g1 = decide(s, ovs + [o], POL).agent.g["P"]
        assert g1 <= base.agent.g["P"] if o.direction == DOWN else g1 >= base.agent.g["P"]


def test_T2_twenty_thousand_random_tables_and_override_sets():
    rnd = random.Random(5)
    for _ in range(20_000):
        raw = {c(f"I{k + 1}"): rnd.choice((MET, FAILED, NE)) for k in range(8)}
        ovs = rnd.sample(ALL_OVERRIDES, rnd.randint(0, len(ALL_OVERRIDES)))
        cover = {x for o in ovs if o.direction == DOWN for x in o.explains}
        raised = {o.target_id for o in ovs if o.direction == UP and o.target_kind == INDICATOR}
        b = apply(raw, cover, raised)
        assert apply(raw, sorted(cover, reverse=True), sorted(raised, reverse=True)) == b
        z = P.z(raw)
        assert P.z(apply(raw, cover, ())) <= z <= P.z(apply(raw, (), raised))
        assert all(SUSPICION[b[k]] <= SUSPICION[raw[k]] or k in raised for k in raw)


# ---------- the ranking (section 4) ----------

CLAIMS_BOTH = [facts("cl:1", {"t1"}, {c("I1")}), facts("cl:2", {"t2"}, {c("I2")})]
CLAIMS_ONE = [facts("cl:1", {"t1"}, {c("I1")}), facts("cl:2", {"t2"}, {c("I2")}, positive=False)]


def test_T3_every_row_of_the_example_table():
    rows = []
    # Ponzi rõ
    s = sit("mmmmmmmf")
    rows.append((s, [], None, "0.961", (TYPOLOGY, "P"), (TYPOLOGY, "P")))
    # Hụi thật, cổng bật, ca hụi đứng
    s = sit("fffmffmf", standing=frozenset({"hui"}), detectors_on=frozenset({"P"}))
    rows.append((s, [], None, "0.100", (LOOK_ALIKE, "hui"), (LOOK_ALIKE, "hui")))
    # Hụi online: novel_legit che 1, 2, đủ bằng chứng dương
    s = sit("mmfmffmf")
    rows.append((s, [(novel({c("I1"), c("I2")}), CLAIMS_BOTH)], "v0", "0.786", (TYPOLOGY, "P"), (NOVEL_LEGIT, NOVEL_LEGIT)))
    # như trên, chỉ lõi 1 có bằng chứng dương
    rows.append((s, [(novel({c("I1"), c("I2")}), CLAIMS_ONE)], "v0", "0.786", (TYPOLOGY, "P"), (UNCLASSIFIED, UNCLASSIFIED)))
    # như trên, phép thử bắt buộc trượt
    rows.append((s, [(novel({c("I1"), c("I2")}), CLAIMS_BOTH)], "false", "0.786", (TYPOLOGY, "P"), (TYPOLOGY, "P")))
    # một lõi mù, ca quỹ nhóm đứng
    s = sit("nmmmmmmf", standing=frozenset({"quy"}))
    rows.append((s, [], None, "0.881", (UNCLASSIFIED, UNCLASSIFIED), (UNCLASSIFIED, UNCLASSIFIED)))
    # một lõi mù, agent lật tăng lõi đó
    up = Override("ov:u1", INDICATOR, c("I1"), UP)
    rows.append((s, [(up, [facts("cl:u", {"t1"}, {c("I1")})])], None, "0.881", (UNCLASSIFIED, UNCLASSIFIED),
                 (TYPOLOGY, "P")))
    # kiểu mới, ca quỹ nhóm đứng, unclassified đứng
    s = sit("ffffmfff", standing=frozenset({"quy"}), detectors_on=frozenset({"P"}))
    unc = Override("ov:x", UNCLASSIFIED, UNCLASSIFIED, UP)
    rare = [facts("cl:a", {"t1"}, {UNCLASSIFIED}, rare=True), facts("cl:b", {"t2"}, {UNCLASSIFIED}, rare=True)]
    rows.append((s, [(unc, rare)], None, "0.069", (LOOK_ALIKE, "quy"), (UNCLASSIFIED, UNCLASSIFIED)))
    # ca đứng không liên quan, còn cảnh báo
    s = sit("fffffmff", standing=frozenset({"hui"}), alert_open=True)
    rows.append((s, [], None, "0.063", (UNCLASSIFIED, UNCLASSIFIED), (UNCLASSIFIED, UNCLASSIFIED)))

    for s, proposals, test, g_raw, want_c1, want_agent in rows:
        assert rounded(P.g(s.raw)) == g_raw
        results = {}
        for o, _cl in proposals:
            if test is not None:
                ok, _ = admit(o, _cl, P.core_cells(), POL)
                v0 = ["false" if test == "false" else "true"] * 2
                results[o.id] = mandatory(v0, [["true", "true"]] * 2, remaining_of(s, ok.measured))
        d, _st = run(s, proposals, results)
        assert (d.c1.verdict.kind, d.c1.verdict.id) == want_c1, (g_raw, d.c1.verdict)
        assert (d.agent.verdict.kind, d.agent.verdict.id) == want_agent, (g_raw, d.agent.verdict)
    assert decide(rows[-1][0], [], POL).c1.excluded == ("hui",)          # standing but unrelated: shown as excluded


def test_Q1_a_legitimate_hypothesis_stands_first_only_when_every_core_is_failed_or_explained():
    s = sit("mmmmmmmf", standing=frozenset({"startup"}))
    assert decide(s, [], POL).c1.verdict.kind == LOOK_ALIKE
    s = sit("mmmmmmmf", standing=frozenset({"quy"}))                    # covers no core: Ponzi stays first
    assert decide(s, [], POL).c1.verdict.id == "P"
    half = LookAlike("half", "P", frozenset({c("I1"), c("I3")}))
    s = Situation(board("mmmmmmmf"), (P,), LA | {"half": half}, standing=frozenset({"half"}))
    assert decide(s, [], POL).c1.verdict == UNSORTED


def test_section4_ties_follow_the_fixed_order():
    q = Scoring("Q", Fraction(-3), {i: w for i, w in P.weights.items()}, P.core)
    raw = board("mmmmmmmf") | board("mmmmmmmf", t="Q")
    s = Situation(raw, (P, q), {})
    assert decide(s, [], DecisionPolicy(typology_order=("Q", "P"))).c1.verdict.ranking == ("Q", "P")
    assert decide(s, [], DecisionPolicy(typology_order=("P", "Q"))).c1.verdict.ranking == ("P", "Q")


def test_section4_the_related_look_alike_that_covers_most_weight_wins():
    s = sit("fffmffmf", standing=frozenset({"hui", "quy"}), detectors_on=frozenset({"P"}))
    assert decide(s, [], POL).c1.verdict.id == "hui"                    # I4 + I7 against I4
    s = sit("ffffffff", alert_open=False)
    assert decide(s, [], POL).c1.verdict.kind == NO_MATCH


def test_T29_without_overrides_the_agent_verdict_is_the_deterministic_one():
    for s in (sit("mmmmmmmf"), sit("fffmffmf", standing=frozenset({"hui"})), sit("nmmmmmmf", standing=frozenset({"quy"}))):
        d = decide(s, [], POL)
        assert d.agent.verdict == d.c1.verdict and d.agent.board == d.c1.board


def test_Q10_no_eligible_typology_no_confidence():
    assert decide(sit("mmmmmmmf"), [], POL).confidence == "0.961"
    d = decide(sit("nmmmmmmf"), [], POL)
    assert d.confidence is None and rounded(d.agent.g["P"]) == "0.881"


# ---------- overrides (section 5) ----------

def test_T15_a_fourth_attempt_on_one_key_is_refused_whatever_the_wording():
    key = override_key("case:1", INDICATOR, c("I3"), DOWN)
    a = {"target_kind": INDICATOR, "target_id": c("I3"), "direction": DOWN, "explains": [c("I3")], "claims": [{"x": 1}]}
    b = a | {"claims": [{"x": 2}]}
    assert override_id(a) != override_id(b)                             # new content, a new override
    assert override_key("case:1", INDICATOR, c("I3"), DOWN) == key      # but the same key
    assert attempt_allowed([key, key], key, POL) and not attempt_allowed([key] * 3, key, POL)
    assert attempt_allowed([key] * 3, override_key("case:1", INDICATOR, c("I3"), UP), POL)


def test_T16_a_core_flipped_with_a_sensitive_claim_at_80_percent_keeps_its_value():
    assert not positive_evidence(False, Fraction(80, 100), True, POL)
    assert positive_evidence(False, Fraction(90, 100), True, POL) and positive_evidence(True, None, True, POL)
    assert not positive_evidence(True, None, False, POL)                # round trips not removed
    o = Override("ov:1", INDICATOR, c("I1"), DOWN, frozenset({c("I1")}), "hyp:1")
    ok, why = admit(o, [facts("cl:1", {"t1"}, {c("I1")}, positive=False)], P.core_cells(), POL)
    assert ok is None and why == [f"no_positive_evidence:{c('I1')}"]
    assert decide(sit("mmmmmmmf"), [], POL).agent.board[c("I1")] == MET


def test_T17_two_cores_flipped_only_one_with_positive_evidence_is_unsorted():
    ok, why = admit(novel({c("I1"), c("I2")}), CLAIMS_ONE, P.core_cells(), POL)
    assert ok.explains == {c("I1")} and why == [f"no_positive_evidence:{c('I2')}"]
    assert decide(sit("mmfmffmf"), [ok], POL).agent.verdict == UNSORTED


def test_section5_a_cell_without_a_discriminating_claim_is_not_covered():
    o = novel({c("I1"), c("I2"), c("I4")})
    ok, why = admit(o, CLAIMS_BOTH, P.core_cells(), POL)
    assert ok.explains == {c("I1"), c("I2")} and why == [f"not_discriminating:{c('I4')}"]
    assert admit(o, [facts("cl:1", {"t1"}, {c("I1")}, tainted=True), CLAIMS_BOTH[1]], P.core_cells(), POL) == \
        (None, ["tainted"])


def test_T18_down_flips_from_two_hypotheses_return_the_dossier():
    a = Override("ov:a", INDICATOR, c("I3"), DOWN, frozenset({c("I3")}), "hyp:1")
    b = Override("ov:b", INDICATOR, c("I4"), DOWN, frozenset({c("I4")}), "hyp:2")
    up = Override("ov:u", INDICATOR, c("I5"), UP, hypothesis_id="hyp:3")
    assert mixed_hypotheses([a, b]) and not mixed_hypotheses([a, up])


def claim(op, threshold=None, pred="counterparty_net_position"):
    leaf = {"predicate": pred, "tool_call_ref": "step:1", "operator": op}
    if threshold is not None:
        leaf["threshold"] = threshold
    return {"stance": "supports", "expr": leaf}


def test_T12_two_claims_from_one_tool_are_not_enough_for_novel_legit():
    same = [facts("cl:1", {"t1"}, {c("I1")}), facts("cl:2", {"t1"}, {c("I2")})]
    assert admit(novel({c("I1"), c("I2")}), same, P.core_cells(), POL)[0] is None
    assert admit(novel({c("I1"), c("I2")}), CLAIMS_BOTH, P.core_cells(), POL)[0] is not None


def test_T13_novel_legit_with_an_interval_is_refused():
    ratio = {"stance": "supports", "expr": {"op": "ratio", "operator": "in", "threshold": ["0.2", "0.4"],
                                            "num": {"predicate": "a", "tool_call_ref": "s"},
                                            "den": {"predicate": "b", "tool_call_ref": "s"}}}
    assert operators(ratio) == {"in"} and operators(claim(">=", "1")) == {">="}
    two = [facts("cl:1", {"t1"}, {c("I1")}, ops=operators(ratio)), facts("cl:2", {"t2"}, {c("I2")})]
    assert admit(novel({c("I1"), c("I2")}), two, P.core_cells(), POL)[0] is None


def test_T14_unclassified_before_every_look_alike_ran_is_refused():
    unc = Override("ov:x", UNCLASSIFIED, UNCLASSIFIED, UP)
    rare = [facts("cl:a", {"t1"}, {UNCLASSIFIED}, rare=True), facts("cl:b", {"t2"}, {UNCLASSIFIED}, rare=True)]
    assert admit(unc, rare, P.core_cells(), POL, ran_all_look_alikes=False) == (None, ["look_alikes_not_all_run"])
    assert admit(unc, rare, P.core_cells(), POL)[0] is unc
    common = [rare[0], facts("cl:b", {"t2"}, {UNCLASSIFIED}, rare=False)]
    assert admit(unc, common, P.core_cells(), POL)[0] is None
    unmeasured = [rare[0], facts("cl:b", {"t2"}, set(), rare=True)]          # rare, but its power was not measured
    assert admit(unc, unmeasured, P.core_cells(), POL)[0] is None


def test_T25_an_up_flip_resting_only_on_external_category_is_refused():
    only = facts("cl:e", {"t1"}, {c("I3")}, preds=predicates(claim("exists", pred="external_category")))
    up = Override("ov:u", INDICATOR, c("I3"), UP)
    assert admit(up, [only], P.core_cells(), POL) == (None, ["external_category_only"])
    assert admit(up, [only, facts("cl:o", {"t2"}, {c("I3")})], P.core_cells(), POL)[0] is up
    assert admit(up, [facts("cl:o", {"t2"}, {c("I3")})], P.core_cells(), POL, tried_look_alike=False)[1] == \
        ["look_alike_not_tried"]


# ---------- discriminating power (section 6) ----------

LEGIT = {f"L{k}": (0, 50) for k in range(1, 9)}
SUSP = {"P1": (0, 50), "P2": (0, 50)}


def test_T6_true_in_ninety_percent_of_every_type_does_not_discriminate():
    assert not discriminates({t: (45, 50) for t in SUSP}, {t: (45, 50) for t in LEGIT}, POL)


def test_T7_true_in_one_percent_of_every_type_does_not_discriminate():
    assert not discriminates({t: (1, 100) for t in SUSP}, {t: (1, 100) for t in LEGIT}, POL)


def test_T8_measured_per_type_a_type_at_100_percent_is_caught():
    """Refuting a down flip made for the rotating-savings look-alike: the opposite side is every legitimate type."""
    opposite = {t: (2, 40) for t in LEGIT} | {"L1": (50, 50)}
    assert not discriminates(opposite, {t: (40, 50) for t in SUSP}, POL)
    pooled = sum(k for k, _ in opposite.values()), sum(n for _, n in opposite.values())
    assert Fraction(*pooled) < Fraction(20, 100)                        # pooled, it would have passed


def test_section6_a_claim_that_separates_the_two_sides_discriminates():
    assert discriminates({t: (2, 50) for t in SUSP}, {"L1": (30, 50)}, POL)
    assert not discriminates({t: (8, 50) for t in SUSP}, {"L1": (15, 50)}, POL)      # 30 % is under 2 × 16 %
    assert not discriminates({t: (0, 29) for t in SUSP}, {"L1": (30, 50)}, POL)      # no type with 30 clusters
    assert discriminates({"P1": (0, 30), "P2": (29, 29)}, {"L1": (30, 50)}, POL)     # a thin type is left out
    assert discriminates({t: (2, 50) for t in SUSP}, None, POL)                       # novel_legit: no supported side


# ---------- the challenge (section 7) ----------

def test_section7_mandatory_results_in_order():
    core_met = {"I1": (MET, True)}
    assert mandatory(["true", "false"], [["true", "true"]] * 2, {}) == "failed"
    assert mandatory(["true"], [["true", "true"]], core_met) == "failed"
    assert mandatory(["not_evaluable"], [["true", "true"]], {}) == "blind"
    assert mandatory(["true"], [["true", "true"]], {"I1": (NE, True)}) == "blind"
    assert mandatory(["true"], [["true", "false"]], {}) == "ambiguous"
    assert mandatory(["true"], [["true", "true"]], {"I4": (MET, False)}) == "ambiguous"
    assert mandatory(["true"], [["true", "true"]], {"I4": (NE, False)}) == "ambiguous"         # 5.Q3
    assert mandatory(["true"], [["true", "true"]], {"I4": (EXPLAINED, False), "I1": (FAILED, True)}) == "pass"


def test_section7_status_follows_the_order_of_the_table():
    assert status(DOWN, False, None, True) == NOT_RUN
    assert status(DOWN, True, "failed", True) == FAILED_MANDATORY
    assert status(DOWN, True, "blind", True) == REFUTED
    assert status(DOWN, True, "blind", False) == BLIND
    assert status(DOWN, True, "ambiguous", False) == AMBIGUOUS
    assert status(DOWN, True, "pass", False) == STANDS
    assert status(UP, True, "failed", False) == STANDS                  # the test of an up flip only shows


def test_section7_the_challenge_verdict_and_q11():
    assert challenge_verdict([(DOWN, STANDS), (UP, REFUTED)]) == "pass"                     # 5.Q11
    assert challenge_verdict([(DOWN, STANDS), (DOWN, AMBIGUOUS)]) == "unresolved"
    assert challenge_verdict([(DOWN, NOT_RUN), (DOWN, REFUTED)]) == "fail"
    assert challenge_verdict([]) == "pass"
    assert needs_two_to_clear([(DOWN, AMBIGUOUS)]) and not needs_two_to_clear([(UP, AMBIGUOUS), (DOWN, STANDS)])


def test_T21_refuted_without_a_valid_objection_is_not_refuted_and_counts_against_the_challenger():
    assert status(DOWN, True, "pass", objection_valid(False, True, False, True)) == STANDS
    assert challenger_error("fail", any_valid_objection=False, blind_with_gaps=False)
    assert not challenger_error("unresolved", any_valid_objection=False, blind_with_gaps=True)
    assert not challenger_error("pass", any_valid_objection=False, blind_with_gaps=False)


def test_T22_an_objection_that_replays_but_does_not_discriminate_has_no_effect():
    assert not objection_valid(True, False, False, False)
    assert not objection_valid(True, True, True, True)                  # tainted while defending the legitimate side
    assert objection_valid(True, False, True, True)


def test_T23_challenger_not_run_downs_not_applied_ups_applied():
    s = sit("mmmmmmmf", standing=frozenset({"quy"}))
    down = Override("ov:d", INDICATOR, c("I5"), DOWN, frozenset({c("I5")}), "hyp:1")
    up = Override("ov:u", LOOK_ALIKE, "quy", UP, LA["quy"].explains)        # explains copied from the pack
    d, sts = run(s, [(down, [facts("cl:d", {"t1"}, {c("I5")})]), (up, [facts("cl:u", {"t2"}, {c("I3")})])], ran=False)
    assert sts == [(DOWN, NOT_RUN), (UP, NOT_RUN)]
    assert d.agent.board[c("I5")] == MET and d.agent.board[c("I3")] == MET
    assert challenge_verdict(sts) == "unresolved"


def test_T24_an_up_flip_that_changes_the_top_keeps_the_actions_of_both_and_needs_a_second_person():
    q = Scoring("Q", Fraction(-3), {"J1": (Fraction(6), Fraction(1)), "J2": (Fraction(1), Fraction(0))}, frozenset({"J1"}))
    raw = board("mmmmmmmf") | {cell("Q", "J1"): NE, cell("Q", "J2"): MET}
    s = Situation(raw, (P, q), {})
    d = decide(s, [Override("ov:u", INDICATOR, cell("Q", "J1"), UP)], POL)
    assert d.c1.verdict.id == "P" and d.agent.verdict.id == "Q"
    assert d.action_typologies == ("P", "Q") and d.second_person
    assert not decide(s, [], POL).second_person


def test_section7_the_suspect_and_the_contradictions_without_a_challenger():
    s = sit("mmfmffmf")
    assert suspect(s, POL) is P
    assert top_contradictions(board("mmfmffmf"), P) == [c("I3"), c("I5"), c("I8")]
    assert top_contradictions(board("mmmmmmmm"), P) == []


# ---------- the dossier (section 1) ----------

def test_T26_the_verdicts_the_agent_wrote_are_written_over():
    s = sit("mmfmffmf")
    d = decide(s, [], POL)
    mine = {"agent_verdict": {"top": {"hypothesis_kind": "no_match", "id": "no_match"}, "ranking": []},
            "c1_verdict": {"top": {"hypothesis_kind": "no_match", "id": "no_match"}, "ranking": []},
            "confidence": "0.999", "indicator_table": [{"typology_id": "P", "indicator_id": "I1", "state": "failed",
                                                         "coverage": "0.9", "evidence": ["ev:1"]}]}
    out = settle(mine, d, (P,))
    assert out["agent_verdict"] == {"top": {"hypothesis_kind": "typology", "id": "P"}, "ranking": ["P"]}
    assert out["c1_verdict"] == out["agent_verdict"] and out["confidence"] == "0.786"
    assert out["indicator_table"] == [{"typology_id": "P", "indicator_id": "I1", "state": "met", "coverage": "0.9",
                                       "evidence": ["ev:1"]}]
    d = decide(sit("nmmmmmmf"), [], POL)
    assert "confidence" not in settle(mine, d, (P,))


def test_section1_the_indicator_table_says_who_explained_a_cell():
    d = decide(sit("mmmmmmmf", standing=frozenset({"quy"})), [], POL)
    rows = indicator_table(d.c1, (P,))
    assert [r["state"] for r in rows] == [MET, MET, EXPLAINED, EXPLAINED, MET, MET, MET, FAILED]
    assert rows[2]["explained_by"] == "quy" and "explained_by" not in rows[0]


@pytest.mark.parametrize("name", ["ponzi", "hui", "rosca"])
def test_N6_no_pack_name_in_the_decision_code(name):
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "src" / "evidentia" / "decision.py").read_text(encoding="utf-8")
    assert name not in src.lower()


# ---------- holes found by mutation ----------

def test_section4_an_eligible_typology_under_tau_does_not_stand_first():
    s = sit("mmffffff")                                                  # g = 0.622
    assert decide(s, [], POL).c1.verdict.id == "P"
    assert decide(s, [], DecisionPolicy(tau=Fraction(7, 10))).c1.verdict.kind == NO_MATCH


def test_Q1_a_blind_core_also_keeps_a_legitimate_hypothesis_from_first_place():
    s = sit("nmmmmmmf", standing=frozenset({"startup"}))                # I2 explained, I1 blind and not coverable
    d = decide(s, [], POL)
    assert d.c1.board[c("I1")] == NE and d.c1.board[c("I2")] == EXPLAINED
    assert d.c1.verdict == UNSORTED


def test_section4_weight_beats_name_when_two_look_alikes_are_related():
    las = {"aaa": LookAlike("aaa", "P", frozenset({c("I4")})), "zzz": LookAlike("zzz", "P", frozenset({c("I4"), c("I7")}))}
    s = Situation(board("fffmffmf"), (P,), las, standing=frozenset(las))
    assert decide(s, [], POL).c1.verdict.id == "zzz"
    assert decide(s, [], DecisionPolicy(look_alike_order=("aaa", "zzz"))).c1.verdict.id == "zzz"


def test_section9_a_tie_follows_the_order_the_packs_declare_when_the_policy_sets_none():
    las = {"aaa": LookAlike("aaa", "P", frozenset({c("I4")})), "zzz": LookAlike("zzz", "P", frozenset({c("I4")}))}
    tie = Situation(board("fffmffmf"), (P,), las, standing=frozenset(las), look_alike_rank=("zzz", "aaa"))
    assert decide(tie, [], POL).c1.verdict.id == "zzz"                            # declared first, not by name
    assert decide(tie, [], DecisionPolicy(look_alike_order=("aaa", "zzz"))).c1.verdict.id == "aaa"   # the policy wins
    assert decide(replace(tie, look_alike_rank=()), [], POL).c1.verdict.id == "aaa"  # nothing declared: by name


def test_section5_an_up_flip_needs_an_untainted_claim_that_discriminates_on_its_target():
    up = Override("ov:u", INDICATOR, c("I3"), UP)
    assert admit(up, [facts("cl:t", {"t1"}, {c("I3")}, tainted=True)], P.core_cells(), POL)[1] == ["tainted"]
    assert admit(up, [facts("cl:o", {"t1"}, {c("I4")})], P.core_cells(), POL)[1] == ["not_discriminating"]


def test_section6_each_of_the_three_conditions_is_needed():
    assert not discriminates({"P1": (13, 50)}, {"L1": (35, 50)}, POL)                 # opposite 26 % > 20 %
    assert not discriminates({"P1": (1, 50)}, {"L1": (5, 50)}, POL)                   # supported 10 % < 20 %
    assert discriminates({"P1": (1, 50)}, {"L1": (10, 50)}, POL)


def test_section7_the_suspect_is_the_typology_with_the_highest_g():
    q = Scoring("Q", Fraction(-3), {"J1": (Fraction(1), Fraction(0))}, frozenset({"J1"}))
    s = Situation(board("mmmmmmmf") | {cell("Q", "J1"): MET}, (P, q), {})
    assert suspect(s, POL) is P
    s = Situation(board("ffffffff") | {cell("Q", "J1"): MET}, (P, q), {})
    assert suspect(s, POL) is q
