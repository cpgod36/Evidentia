"""Part 5 section 1 on the ledger: the checker's verdicts for a dossier from score_typology (5.T26, T28, T29)."""

from fractions import Fraction

import pytest

from evidentia.cluster import ClusterService
from evidentia.decision import DOWN, INDICATOR, UP, DecisionPolicy, Override, Scoring
from evidentia.detect import Alert, Detection, PackRun
from evidentia.network import recorded_clusters
from evidentia.tools import Toolbox, ToolError
from evidentia.verdict import GModel, situation, verdicts

from .test_decision import W
from .test_ponzi_predicates import charity, startup
from .test_ponzi_rosca import code
from .test_score_typology import PACKS, publish, v2, world

G = GModel("g:demo", {"ponzi": Scoring("ponzi", Fraction(-3), {i: (Fraction(w), Fraction(u)) for i, (w, u) in W.items()},
                                       frozenset({"I1", "I2"}))})
POL = DecisionPolicy()


def run(r, payload=None, overrides=(), g=G, packs=PACKS):
    tb = Toolbox(r.b.led, packs=packs)
    return verdicts(tb, "case:1", r.b.led.head()["ledger_offset"], payload or {}, overrides, g, POL)


def sit(r, g=G):
    return situation(Toolbox(r.b.led, packs=PACKS), "case:1", r.b.led.head()["ledger_offset"], g)


def top(v):
    return v["top"]["hypothesis_kind"], v["top"]["id"]


def alert(r, cid, typology_id):
    """An alert on the case's cluster, written by the detection layer: a pack rule, or a core anomaly."""
    det, kind = ("ponzi.d1_tra_nguoi_nap", "rule") if typology_id else ("core.a2_nhieu_vao_mot", "anomaly")
    a = Alert(f"alert:{det}", det, 1, kind, typology_id, Fraction(1, 2), cid, 1, ("x",))
    Detection(r.b.led).write([a], r.b.now(), r.b.led.head()["ledger_offset"])


def test_T29_a_plain_ponzi_without_overrides_both_verdicts_agree():
    r, _, _ = world()
    out, d = run(r)
    assert top(out["c1_verdict"]) == top(out["agent_verdict"]) == ("typology", "ponzi")
    assert out["confidence"] == "0.943" and not d.second_person
    assert out["typology_versions"] == {"ponzi": 1} and out["g_version"] == "g:demo"
    states = {r["indicator_id"]: r["state"] for r in out["indicator_table"]}
    assert states == {f"I{i}": s for i, s in zip(range(1, 9), ["met", "met", "met", "met", "met", "met", "failed", "failed"])}


def test_T26_the_agent_verdicts_and_confidence_are_overwritten():
    r, _, _ = world()
    fake = {"top": {"hypothesis_kind": "no_match", "id": "no_match"}, "ranking": []}
    out, _ = run(r, {"c1_verdict": fake, "agent_verdict": fake, "confidence": "0.1", "typology_versions": {"ponzi": 9},
                     "g_version": "g:mine"})
    assert top(out["agent_verdict"]) == top(out["c1_verdict"]) == ("typology", "ponzi")
    assert out["confidence"] == "0.943" and out["typology_versions"] == {"ponzi": 1} and out["g_version"] == "g:demo"


def test_an_override_moves_the_agent_verdict_only():
    r, _, _ = world()
    down = Override("ov:1", INDICATOR, "ponzi:I1", DOWN, frozenset({"ponzi:I1"}))
    out, d = run(r, overrides=[down])
    assert top(out["c1_verdict"]) == ("typology", "ponzi")
    assert top(out["agent_verdict"]) == ("unclassified", "unclassified")      # no skipped core: I2 still met
    assert "confidence" not in out and d.second_person
    row = next(x for x in out["indicator_table"] if x["indicator_id"] == "I1")
    assert row["state"] == "explained" and row["explained_by"] == "ov:1"


def test_T28_a_charity_paying_its_own_side_is_unclassified():
    r, _, _ = world(make=lambda r: charity(r, to="cousin", linked=True))
    assert sit(r).demoted == {"gay_quy"}
    out, _ = run(r)
    assert top(out["c1_verdict"]) == top(out["agent_verdict"]) == ("unclassified", "unclassified")


def test_5_B2_a_real_charity_stands_on_core_coverage_and_is_excluded_when_unrelated():
    r, _, _ = world(make=charity)
    s = sit(r)
    assert "gay_quy" in s.standing and not s.demoted                          # covers I2: needs coverage on t1 too
    out, d = run(r)
    assert top(out["c1_verdict"]) == ("no_match", "no_match") and "gay_quy" in d.c1.excluded


def test_section_4_a_pack_rule_on_the_cluster_makes_a_standing_look_alike_related():
    r, _, cid = world(make=charity)
    alert(r, cid, "ponzi")
    assert sit(r).detectors_on == {"ponzi"}
    out, _ = run(r)
    assert top(out["c1_verdict"]) == ("look_alike", "gay_quy")


def test_section_4_step_5_an_alert_in_the_case_window_leaves_it_unclassified():
    r, _, cid = world(make=charity)
    alert(r, cid, None)
    s = sit(r)
    assert s.alert_open and s.detectors_on == frozenset()
    out, _ = run(r)
    assert top(out["c1_verdict"]) == ("unclassified", "unclassified")


def test_an_alert_on_another_cluster_does_not_count():
    r, _, cid = world(make=charity)
    ClusterService(r.b.led).run([["party:hospital"]], r.b.now())
    other = next(c for c in recorded_clusters(r.b.led, r.b.led.head()["ledger_offset"]) if c != cid)
    alert(r, other, "ponzi")
    s = sit(r)
    assert not s.alert_open and s.detectors_on == frozenset()


def test_5_B3_an_up_override_on_a_core_cell():
    r, _, _ = world(make=charity)
    ups = [Override(f"ov:{i}", INDICATOR, f"ponzi:I{i}", UP) for i in (1, 2, 3, 5)]
    out, _ = run(r, overrides=ups)
    assert top(out["agent_verdict"]) == ("typology", "ponzi") and top(out["c1_verdict"]) == ("no_match", "no_match")


def test_T27_the_dossier_records_the_pack_versions_of_its_round():
    r, _, _ = world()
    publish(r.b, v2())
    out, _ = run(r, packs=PACKS | {("ponzi", 2): PackRun(v2(), code)})
    assert out["typology_versions"] == {"ponzi": 1}


def test_a_pack_in_force_needs_its_g():
    r, _, _ = world()
    with pytest.raises(ToolError, match="g_missing"):
        run(r, g=GModel("g:empty", {}))
    stale = Scoring("ponzi", Fraction(-3), {i: (Fraction(w), Fraction(u)) for i, (w, u) in W.items() if i != "I8"},
                    frozenset({"I1", "I2"}))
    with pytest.raises(ToolError, match="g_stale"):
        run(r, g=GModel("g:old", {"ponzi": stale}))


def test_section_4_step_5_an_alert_after_the_case_window_is_not_open_but_the_rule_still_fired():
    r, _, cid = world(make=charity)
    r.b.days(3)                                                               # the window ends when the case opened
    alert(r, cid, "ponzi")
    s = sit(r)
    assert not s.alert_open and s.detectors_on == {"ponzi"}


def test_6_T13_a_startup_paying_from_revenue_stands_as_its_look_alike():
    r, _, _ = world(make=lambda r: startup(r, 10))
    out, d = run(r)
    assert top(out["c1_verdict"]) == top(out["agent_verdict"]) == ("look_alike", "goi_von")
    assert d.c1.explained_by["ponzi:I1"] == "goi_von"                        # both cores met, both explained
    assert {x["indicator_id"]: x["state"] for x in out["indicator_table"]}["I2"] == "explained"


def test_section9_look_alikes_tie_in_the_order_the_pack_declares_them():
    r, _, _ = world(make=charity)
    declared = tuple(PACKS[("ponzi", 1)].pack.look_alikes)
    assert sit(r).look_alike_rank == declared != tuple(sorted(declared))      # the pack's order, not by name
    r, _, _ = world(make=charity, publish_pack=False)
    assert sit(r).look_alike_rank == ()                                        # no pack in force: nothing declared


def test_section9_packs_tie_in_the_order_they_were_first_published():
    from types import SimpleNamespace as NS

    from evidentia.verdict import look_alike_rank

    class Led:
        def scan(self, a, b, type_):
            yield from ({"ledger_offset": o, "payload": {"typology_id": t}} for o, t in ((3, "zz"), (5, "aa"), (7, "zz")))

    packs = {("aa", 1): NS(pack=NS(look_alikes={"x": 0, "shared": 0})),
             ("zz", 2): NS(pack=NS(look_alikes={"shared": 0, "y": 0}))}
    bs = [NS(typology_id="aa", version=1), NS(typology_id="zz", version=2)]
    assert look_alike_rank(NS(led=Led(), packs=packs), bs, 9) == ("shared", "y", "x")   # zz first; shared once
