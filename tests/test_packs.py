"""Pack format, load checks 6.G1–G9, indicator reading (3.2), versions (3.4), write gate (part 6, section 3)."""

import copy
import re
from fractions import Fraction
from pathlib import Path

import pytest

from evidentia.catalog import load_catalog
from evidentia.claims import FALSE, NE, TOOL_ROWS, TRUE
from evidentia.ledger import Identity, Submission, WriteRejected
from evidentia.packapi import READ_TOOLS, NotAllowed, ReadTools
from evidentia.packs import (
    FAILED,
    MET,
    NOT_EVALUABLE,
    Environment,
    PackRejected,
    PackShelf,
    audit_source,
    change_kind,
    check_pack,
    covers_core,
    demoted,
    detector_payloads,
    leaves,
    load_pack,
    look_alike_state,
    matches,
    parse_expr,
    payload,
    read_indicator,
    read_pack_file,
    version_problems,
)
from evidentia.predicates import ALL_ROWS

from .support import BIG, T0, minimal_submission, new_ledger

ROOT = Path(__file__).resolve().parent.parent
PONZI_TEXT = (ROOT / "docs/dac-ta/goi-ponzi.yaml").read_text(encoding="utf-8")
CAT = load_catalog()
CORE_TOOLS = frozenset(ALL_ROWS) | frozenset(TOOL_ROWS)
# the policy values of part 6 section 9 and the ring tolerances of part 2 the hui tests name
POLICY = {
    "ponzi.others_share": "0.6", "ponzi.min_paid": 5, "ponzi.open_share_min": "0.2", "ponzi.imbalance_min": "0.2",
    "ponzi.productive_max": "0.05", "ponzi.growth_min": "0.1", "ponzi.new_recent_min": "20", "ponzi.fixed_share_min": "0.6",
    "ponzi.personal_min": "0.04", "ponzi.slow_ratio": "0.6", "ponzi.drain_min": "0.4", "ponzi.supplier_min": "0.3",
    "ponzi.margin_cover_min": "1", "ponzi.group_max": 30, "ponzi.ties_min": "0.5", "ponzi.purpose_min": "0.6",
    "ponzi.beneficiary_min": "0.7", "ponzi.linked_out_max": "0.05", "ring_cross_tol": "0.05",
    "ring_balance_tol": "0.05", "ring_deficit_tol": "0.01", "ring_coverage_min": "0.8", "ring_gate_periods": 2,
}
REF_TYPES = ["L1_hui_thuong", "L2_hui_bo_tham", "L3_hui_the_chan", "L4_hui_co_nguoi_vo", "L5_hui_nhieu_day",
             "L10_hui_vien_nhieu_day", "L6_startup", "L7_quy_nhom", "L8_tu_thien"]
HUMAN_A = Identity("human", "hum:a", "console")
HUMAN_B = Identity("human", "hum:b", "console")


def doc() -> dict:
    return read_pack_file(PONZI_TEXT)


def env(**over) -> Environment:
    base = {"core_tools": CORE_TOOLS, "registry_lists": frozenset(CAT.registry_lists),
                "gated_allocation": frozenset({"same_ring_period"}), "policy_values": dict(POLICY),
                "reference_counts": {t: 50 for t in REF_TYPES}, "ref_min_per_type": 50}
    return Environment(**(base | over))


def problems(d: dict, **over) -> list[str]:
    return check_pack(load_pack(d), env(**over))


def codes(ps: list[str]) -> set[str]:
    return {p.split(":")[0] for p in ps}


# ---------- 6.T1: the Ponzi pack loads ----------

def test_T1_the_ponzi_pack_passes_every_load_check():
    p = load_pack(doc())
    assert check_pack(p, env()) == []
    assert p.core_indicators() == ["I1", "I2"]
    assert set(p.look_alikes) == {"hui", "goi_von", "quy_nhom", "gay_quy"}
    assert p.look_alikes["gay_quy"].demote_to_unclassified == ("t3",)


def test_T1_no_float_survives_reading_the_file():
    d = doc()
    assert d["canonical_params"]["harm"]["lambda"] == "0.3"
    payload(load_pack(d), "pol:1", ["hum:a"])                         # canonical hashing refuses floats


# ---------- 6.T2–T4 ----------

def test_T2_a_predicate_the_pack_does_not_declare_is_refused():
    d = doc()
    d["indicators"]["I3"]["expr"] = "ponzi:invented >= policy.ponzi.imbalance_min"
    assert any(p.startswith("G1: predicate ponzi:invented") for p in problems(d))


def test_T2_redeclaring_a_core_predicate_is_refused():
    d = doc()
    d["predicates"]["ponzi:net_winners"] = {"tools": ["counterparty_net_position"], "value": "count", "n_min": 5,
                                            "direction": "both", "khuon": "Q"}
    assert "G2" in codes(problems(d))


def test_T3_explains_pointing_at_a_missing_indicator_is_refused():
    d = doc()
    d["look_alikes"]["hui"]["explains"].append("ponzi:I9")
    assert any(p.startswith("G3: look-alike hui explains ponzi:I9") for p in problems(d))
    d = doc()
    d["look_alikes"]["hui"]["explains"].append("other:I1")
    assert "G3" in codes(problems(d))


def test_T4_lowering_the_label_of_a_derived_field_is_refused():
    d = doc()
    d["labels"]["component_refs"] = "S1 T1"
    assert any(p.startswith("G6: component_refs labelled S1") for p in problems(d))
    d = doc()
    d["labels"]["finding_attributes"] = "S0 T1"
    assert "G6" in codes(problems(d))


# ---------- the typology's short name (12 section 2.1, 12.G4) ----------

def test_2_1_the_pack_has_a_short_name_and_publishes_it():
    p = load_pack(doc())
    assert p.name == doc()["name"] and p.name.strip()
    assert payload(p, "pv:1", ["hum:a"])["name"] == p.name


@pytest.mark.parametrize("name", [None, "", "   ", 7, "x" * 41, "Đường dây lừa đảo", "Nhóm Tội Phạm"])
def test_G4_a_missing_long_or_forbidden_name_is_refused(name):
    d = doc()
    if name is None:
        del d["name"]
    else:
        d["name"] = name
    with pytest.raises(PackRejected):
        load_pack(d)


def test_G4_a_name_of_forty_characters_loads():
    d = doc()
    d["name"] = "x" * 40
    assert load_pack(d).name == "x" * 40


def test_2_1_a_renamed_pack_no_longer_matches_what_the_ledger_pinned():
    p = load_pack(doc())
    pinned = payload(p, "pv:1", ["hum:a"])
    d = doc()
    d["name"] = "Tên khác"
    assert not matches(load_pack(d), pinned)


# ---------- 6.T5: the core names no pack ----------

def pack_names(d: dict) -> set[str]:
    """Every name the pack defines in its own namespace. Bare indicator and test codes (I1, h1) are left out:
    they collide with the step codes of the case state machine, which are core. same_ring_period is a core
    allocation step of part 2 that the pack only switches on."""
    out = {"ponzi", "hui", "rosca", d["typology_id"], d["name"]}
    out |= set(d["predicates"]) | {f"{d['typology_id']}:{i}" for i in d["indicators"]} | set(d["look_alikes"])
    out |= set(d["tool_refs"]) | set(d["finding_kinds"]) | set(d["package"]["detectors"])
    out |= {x["reason_code"] for x in d["package"]["detectors"].values()}
    out |= {v for vs in d["registry_values"].values() for v in vs}
    return out


def core_hits(names: set[str], files: dict[str, str]) -> list[str]:
    out = []
    for f, text in files.items():
        for n in names:
            if re.search(r"(?<![\w:.])" + re.escape(n) + r"(?![\w:])", text, re.IGNORECASE):
                out.append(f"{f}: {n}")
    return sorted(out)


def test_T5_no_name_of_the_pack_is_in_the_core():
    files = {p.name: p.read_text(encoding="utf-8") for p in (ROOT / "src/evidentia").glob("*.py")}
    assert core_hits(pack_names(doc()), files) == []


def test_T5_the_search_would_find_a_name_that_slipped_in():
    names = pack_names(doc())
    assert core_hits(names, {"x.py": "if typ == 'Ponzi':"}) == ["x.py: ponzi"]
    assert core_hits(names, {"x.py": "run('reconstruct_rosca')"}) != []
    assert core_hits(names, {"x.py": "step = 'I1'  # chui"}) == []


# ---------- 6.T7: a second pack ----------

def second_pack() -> dict:
    d = copy.deepcopy(doc())
    d["typology_id"] = "demo"
    d["indicators"] = {
        "A1": {"is_core": True, "tools": ["growth_curve"], "expr": "new_payer_series trend_up policy.demo.g",
               "n_min": {"periods": 4}, "short_is": "not_evaluable", "coverage_basis": "x", "source": "test"},
        "A2": {"is_core": False, "tools": ["counterparty_net_position"], "expr": "net_winners >= 1",
               "n_min": {}, "short_is": "failed", "coverage_basis": "x", "source": "test"}}
    d["look_alikes"] = {"la": {"tests": {"x1": {"expr": "net_winners <= 0", "coverage_basis": "x"}},
                               "explains": ["demo:A2"], "reference_types": ["L7_quy_nhom"]}}
    d["predicates"], d["tool_refs"], d["finding_kinds"], d["allocation_methods"] = {}, {}, {}, {}
    d["registry_values"] = {"complaint_kind": ["demo:late"], "action_kind": []}
    d["detector_refs"] = ["demo.d1"]
    d["package"] = {"detectors": {"demo.d1": {"kind": "rule", "indicators": ["A1"], "reason_code": "demo_growth"}}}
    return d


def test_T7_a_second_pack_loads_beside_ponzi_without_clashing():
    ponzi = load_pack(doc())
    demo = load_pack(second_pack())
    e = env(policy_values=POLICY | {"demo.g": "0.1"}, packs={"ponzi": ponzi})
    assert check_pack(demo, e) == []
    assert check_pack(ponzi, env(packs={"demo": demo})) == []


def test_G2_a_name_another_pack_owns_is_refused():
    d = second_pack()
    d["registry_values"]["complaint_kind"] = ["ponzi:stopped_paying"]
    d["typology_id"] = "ponzi2"
    d["registry_values"]["complaint_kind"] = ["ponzi2:x"]
    d["tool_refs"] = {"reconstruct_rosca": 1}
    e = env(policy_values=POLICY | {"demo.g": "0.1"}, packs={"ponzi": load_pack(doc())})
    assert any("reconstruct_rosca is already defined by pack ponzi" in p for p in check_pack(load_pack(d), e))


# ---------- the other G-checks ----------

def test_G1_an_unknown_tool_is_refused():
    d = doc()
    d["indicators"]["I7"]["tools"] = ["peek_at_answers"]
    assert any("uses tool peek_at_answers" in p for p in problems(d))


def test_G1_an_unknown_registry_list_and_a_detector_on_a_missing_indicator_are_refused():
    d = doc()
    d["registry_values"]["secret_list"] = ["ponzi:x"]
    d["package"]["detectors"]["ponzi.d1_tra_nguoi_nap"]["indicators"] = ["I9"]
    ps = problems(d)
    assert any("registry list secret_list" in p for p in ps)
    assert any("reads indicator I9" in p for p in ps)


def test_G1_an_allocation_step_the_core_cannot_switch_on_is_refused():
    d = doc()
    d["allocation_methods"] = {"guess_payers": {"gate": "ponzi:ring_gate", "uses_finding": "rotating_group"}}
    assert any("allocation method guess_payers" in p for p in problems(d))
    d = doc()
    d["allocation_methods"]["same_ring_period"]["uses_finding"] = "loan_book"
    assert any("finding kind loan_book" in p for p in problems(d))


def test_G2_names_outside_the_pack_namespace_are_refused():
    d = doc()
    d["registry_values"]["complaint_kind"] = ["stopped_paying"]
    d["package"]["detectors"]["d9"] = {"kind": "rule", "indicators": ["I1"], "reason_code": "x"}
    d["detector_refs"].append("d9")
    d["tool_refs"]["trace_funds"] = 1
    ps = problems(d)
    assert any("registry value stopped_paying" in p for p in ps)
    assert any("detector d9" in p for p in ps)
    assert any("tool trace_funds redefines" in p for p in ps)


def test_G4_a_pack_needs_a_core_indicator_and_a_look_alike():
    d = doc()
    for x in d["indicators"].values():
        x["is_core"] = False
    d["look_alikes"] = {}
    ps = problems(d)
    assert "G4: the pack has no core indicator" in ps
    assert "G4: the pack has no look-alike" in ps


def test_G5_a_policy_value_missing_from_the_policy_version_is_refused():
    pol = dict(POLICY)
    del pol["ponzi.drain_min"]
    assert problems(doc(), policy_values=pol) == ["G5: policy.ponzi.drain_min has no value in the policy version"]


def test_G7_a_thin_reference_type_is_refused():
    counts = {t: 50 for t in REF_TYPES} | {"L6_startup": 49}
    assert problems(doc(), reference_counts=counts) == [
        "G7: reference type L6_startup of goi_von has 49 clusters, needs 50"]
    assert "G7" in codes(problems(doc(), reference_counts=None))


def test_G9_a_look_alike_covering_a_core_indicator_needs_a_coverage_basis_on_every_test():
    d = doc()
    del d["look_alikes"]["goi_von"]["tests"]["g2"]["coverage_basis"]
    assert problems(d) == ["G9: look-alike goi_von covers a core indicator; test g2 has no coverage_basis"]
    d = doc()                                             # hui covers no core indicator: no basis needed (6.Q2)
    assert not covers_core(load_pack(d).look_alikes["hui"], load_pack(d))
    assert covers_core(load_pack(d).look_alikes["goi_von"], load_pack(d))


def test_G8_pack_code_may_only_compute_and_use_the_read_tools():
    ok = "from fractions import Fraction\nfrom evidentia.packapi import ReadTools\n\ndef f(t):\n    return 1\n"
    assert audit_source(ok) == []
    bad = ("import os\nimport socket\nfrom evidentia.ledger import Ledger\nfrom . import x\n"
           "def f(t):\n    open('a')\n    t._run('x', {})\n    return ().__class__\n")
    got = audit_source(bad)
    for want in ("G8: imports os", "G8: imports socket", "G8: imports from evidentia.ledger", "G8: imports from .",
                 "G8: uses open", "G8: reaches _run", "G8: reaches __class__"):
        assert want in got


def test_G8_the_read_tools_refuse_anything_but_a_read_tool():
    calls = []
    t = ReadTools(lambda tool, params: calls.append(tool) or [{"a": 1}])
    assert t.call("trace_funds", {"ref": "acc:1"}) == [{"a": 1}]
    for tool in ("propose_override", "submit_dossier", "draft_action", "score_typology", "cluster_sensitivity"):
        with pytest.raises(NotAllowed):
            t.call(tool, {})
    assert calls == ["trace_funds"]
    assert "propose_hypothesis" not in READ_TOOLS


# ---------- format ----------

def test_format_faults_are_refused_before_the_checks():
    for change in (lambda d: d.pop("labels"), lambda d: d["indicators"]["I1"].pop("short_is"),
                   lambda d: d["indicators"]["I1"].update(short_is="maybe"),
                   lambda d: d["look_alikes"]["hui"].pop("tests"),
                   lambda d: d["predicates"]["ponzi:open_share"].pop("khuon"),
                   lambda d: d["look_alikes"]["gay_quy"].update(demote_to_unclassified=["t9"]),
                   lambda d: d["detector_refs"].append("ponzi.d9")):
        d = doc()
        change(d)
        with pytest.raises(PackRejected):
            load_pack(d)


def test_the_expression_language():
    e = parse_expr("any(new_payer_series trend_up policy.ponzi.growth_min, ponzi:out_over_new_in trend_up 0.1)")
    assert e.op == "any" and [c.term.predicate for c in leaves(e)] == ["new_payer_series", "ponzi:out_over_new_in"]
    c = parse_expr("ponzi:ring_gate.transient exists")
    assert (c.term.predicate, c.term.field, c.op, c.threshold) == ("ponzi:ring_gate", "transient", "exists", None)
    c = parse_expr("count_distinct(unit) <= policy.ponzi.group_max")
    assert c.term.args == ("unit",) and c.policy_name() == "ponzi.group_max"
    for bad in ("ponzi:x >=", "ponzi:x exists 3", "ponzi:x >= someone", "any(ponzi:x exists)", "drop table"):
        with pytest.raises(PackRejected):
            parse_expr(bad)


# ---------- 3.2 reading an indicator ----------

def test_3_2_reading_an_indicator_in_order():
    p = load_pack(doc())
    i1, i2, i3, i7 = (p.indicators[k] for k in ("I1", "I2", "I3", "I7"))
    # 1. not_evaluable_when holds and the indicator would be met
    assert read_indicator(i1, expr=TRUE, ne_when=TRUE, covered=True) == NOT_EVALUABLE
    assert read_indicator(i1, expr=FALSE, ne_when=TRUE, covered=True) == FAILED
    #    precondition false: failed with coverage, not_evaluable without
    assert read_indicator(i2, expr=TRUE, precondition=FALSE, covered=True) == FAILED
    assert read_indicator(i2, expr=TRUE, precondition=FALSE, covered=False) == NOT_EVALUABLE
    assert read_indicator(i2, expr=TRUE, precondition=NE, covered=True) == NOT_EVALUABLE
    # 2. short of n_min: by short_is (6.Q8)
    assert read_indicator(i1, expr=TRUE, enough=False, covered=True) == FAILED
    assert read_indicator(i1, expr=TRUE, enough=False, covered=False) == NOT_EVALUABLE
    assert read_indicator(i3, expr=TRUE, enough=False, covered=True) == NOT_EVALUABLE
    assert read_indicator(i7, expr=TRUE, enough=False, covered=False) == FAILED
    # 3. by the expression; a sensitive leaf needs coverage
    assert read_indicator(i1, expr=TRUE, covered=True) == MET
    assert read_indicator(i1, expr=FALSE, covered=True) == FAILED
    assert read_indicator(i1, expr=NE, covered=True) == NOT_EVALUABLE
    assert read_indicator(i3, expr=TRUE, covered=False, sensitive_leaf=True) == NOT_EVALUABLE
    assert read_indicator(i3, expr=TRUE, covered=False, sensitive_leaf=False) == MET


# ---------- 4.5 look-alikes ----------

def test_T16_a_look_alike_covering_the_cores_needs_coverage_of_90_percent():
    p = load_pack(doc())
    gv = p.look_alikes["goi_von"]
    tests = {"g1": TRUE, "g2": TRUE, "g3": TRUE}
    low = {"g1": Fraction(1), "g2": Fraction(1), "g3": Fraction(80, 100)}
    full = {"g1": Fraction(1), "g2": Fraction(1), "g3": Fraction(90, 100)}
    kw = {"covers_core_ind": True, "coverage_core_min": Fraction(9, 10), "age_periods": 10}
    assert look_alike_state(gv, tests, coverages=low, **kw) == NOT_EVALUABLE
    assert look_alike_state(gv, tests, coverages=full, **kw) == MET
    assert look_alike_state(gv, tests | {"g2": FALSE}, coverages=full, **kw) == FAILED


def test_T13_the_funding_look_alike_does_not_stand_below_eight_periods():
    gv = load_pack(doc()).look_alikes["goi_von"]
    tests, cov = {"g1": TRUE, "g2": TRUE, "g3": TRUE}, {"g1": Fraction(1), "g2": Fraction(1), "g3": Fraction(1)}
    kw = {"coverages": cov, "covers_core_ind": True, "coverage_core_min": Fraction(9, 10)}
    assert look_alike_state(gv, tests, age_periods=6, **kw) == FAILED
    assert look_alike_state(gv, tests, age_periods=7, **kw) == FAILED
    assert look_alike_state(gv, tests, age_periods=8, **kw) == MET


def test_T18_a_charity_paying_its_own_side_goes_to_unclassified():
    gq = load_pack(doc()).look_alikes["gay_quy"]
    assert demoted(gq, {"t1": TRUE, "t2": TRUE, "t3": FALSE})
    assert not demoted(gq, {"t1": TRUE, "t2": FALSE, "t3": TRUE})
    assert not demoted(gq, {"t1": TRUE, "t2": TRUE, "t3": NE})


def test_T17_a_charity_paying_out_in_cash_is_not_evaluable_and_covers_nothing():
    gq = load_pack(doc()).look_alikes["gay_quy"]
    state = look_alike_state(gq, {"t1": TRUE, "t2": NE, "t3": TRUE}, coverages={}, covers_core_ind=False,
                             coverage_core_min=Fraction(9, 10))
    assert state == NOT_EVALUABLE


# ---------- 3.4 versions ----------

def bumped(change) -> tuple:
    old = load_pack(doc())
    d = doc()
    d["version"] = 2
    change(d)
    return old, load_pack(d)


def test_3_4_what_counts_as_loosening():
    loosen = [lambda d: d["look_alikes"]["hui"]["explains"].append("ponzi:I5"),
              lambda d: d["indicators"]["I2"].update(is_core=False),
              lambda d: d["look_alikes"]["quy_nhom"]["tests"].pop("q2"),
              lambda d: d["look_alikes"].update(new={"tests": {}, "explains": ["ponzi:I3"], "reference_types": []}),
              lambda d: d["indicators"]["I1"].update(expr="ponzi:paid_by_others >= policy.ponzi.other"),
              lambda d: d["look_alikes"]["quy_nhom"]["tests"]["q3"].update(expr="ponzi:late_joiners <= 0")]
    for i, ch in enumerate(loosen[:5]):
        assert change_kind(*bumped(ch)) == "loosen", i
    d0 = doc()
    d0["indicators"]["I7"]["expr"] = "ponzi:personal_share >= 0.04"
    old = load_pack(d0)
    for thr, want in (("0.03", "loosen"), ("0.05", "tighten")):
        d = copy.deepcopy(d0)
        d["version"] = 2
        d["indicators"]["I7"]["expr"] = f"ponzi:personal_share >= {thr}"
        assert change_kind(old, load_pack(d)) == want
    d0["indicators"]["I4"]["expr"] = "ponzi:productive_share <= 0.05"
    old = load_pack(d0)
    for thr, want in (("0.06", "loosen"), ("0.04", "tighten")):
        d = copy.deepcopy(d0)
        d["version"] = 2
        d["indicators"]["I4"]["expr"] = f"ponzi:productive_share <= {thr}"
        assert change_kind(old, load_pack(d)) == want
    tighten = [lambda d: d["look_alikes"]["hui"]["explains"].remove("ponzi:I7"),
               lambda d: d["look_alikes"].update(new={"tests": {}, "explains": [], "reference_types": []}),
               lambda d: d["indicators"]["I3"].update(is_core=True), loosen[5]]
    for i, ch in enumerate(tighten):
        assert change_kind(*bumped(ch)) == "tighten", i


def test_3_4_versions_go_up_by_one_and_need_their_approvers():
    old, new = bumped(lambda d: d["look_alikes"]["hui"]["explains"].append("ponzi:I5"))
    assert version_problems(old, new, ["hum:a"]) == ["approvers: 2 needed, 1 given"]
    assert version_problems(old, new, ["hum:a", "hum:a"]) == ["approvers: 2 needed, 1 given"]
    assert version_problems(old, new, ["hum:a", "hum:b"]) == []
    old, new = bumped(lambda d: d["look_alikes"]["hui"]["explains"].remove("ponzi:I7"))
    assert version_problems(old, new, ["hum:a"]) == []
    d = doc()
    d["version"] = 3
    assert version_problems(old, load_pack(d), ["hum:a"]) == ["version: expected 2, got 3"]
    assert version_problems(None, load_pack(doc()), []) == ["approvers: 1 needed, 0 given"]


# ---------- publishing through the ledger ----------

def shelf_ledger():
    shelf = PackShelf(env())
    led = new_ledger(CAT)
    led.gates["TypologyPublished"] = shelf.gate
    sub, who = minimal_submission(led, CAT.events["PolicyVersionActivated"], {"policy_version": "pol:1"})
    led.append([sub], who, BIG)
    return shelf, led


def publish(led, pack, who=HUMAN_A, approvers=("hum:a",)):
    pl = payload(pack, "pol:1", list(approvers))
    return led.append([Submission("TypologyPublished", pl, T0, "attested")], who)


def test_T1_the_ledger_accepts_the_pack_the_shelf_holds():
    shelf, led = shelf_ledger()
    p = load_pack(doc())
    shelf.add(p)
    publish(led, p)
    assert shelf.in_force(led) == {"ponzi": p}
    assert matches(p, led.scan(type_="TypologyPublished")[0]["payload"])
    for d in detector_payloads(p, "pol:1", "hum:a"):
        led.append([Submission("DetectorRuleActivated", d, T0, "attested")], HUMAN_A)


def test_T1_the_ledger_refuses_a_pack_that_fails_a_check_or_is_not_on_the_shelf():
    shelf, led = shelf_ledger()
    p = load_pack(doc())
    with pytest.raises(WriteRejected, match="not on the shelf"):
        publish(led, p)
    d = doc()
    d["look_alikes"]["hui"]["explains"].append("ponzi:I9")
    bad = load_pack(d)
    shelf.add(bad)
    with pytest.raises(WriteRejected, match="G3"):
        publish(led, bad)
    shelf.add(p)
    with pytest.raises(WriteRejected, match="publisher is not one of the approvers"):
        publish(led, p, approvers=("hum:b",))


def test_T1_the_ledger_refuses_a_payload_that_is_not_the_file():
    shelf, led = shelf_ledger()
    p = load_pack(doc())
    shelf.add(p)
    pl = payload(p, "pol:1", ["hum:a"])
    pl["indicators"]["I1"] = pl["indicators"]["I3"]
    with pytest.raises(WriteRejected, match="not the pack file"):
        led.append([Submission("TypologyPublished", pl, T0, "attested")], HUMAN_A)


def test_T28_loosening_explains_with_one_approver_is_refused():
    shelf, led = shelf_ledger()
    old, new = bumped(lambda d: d["look_alikes"]["hui"]["explains"].append("ponzi:I5"))
    shelf.add(old)
    publish(led, old)
    shelf.add(new)
    with pytest.raises(WriteRejected, match="approvers: 2 needed"):
        publish(led, new)
    publish(led, new, HUMAN_B, approvers=("hum:a", "hum:b"))
    assert led.scan(type_="TypologyPublished")[-1]["payload"]["approved_by"] == ["hum:a", "hum:b"]
    assert shelf.in_force(led)["ponzi"].version == 2


# ---------- 6.T26 ----------

def triage(outcome: str, who: Identity):
    led = new_ledger(CAT)
    sub, _ = minimal_submission(led, CAT.events["AlertTriaged"], {"triage_outcome": outcome})
    if outcome == "dismiss":
        sub.payload.pop("case_id", None)
    sub.assertion = "inferred" if who.kind == "agent" else "attested"
    if who.kind == "agent" and not sub.derived_from:
        sub.derived_from = [led.scan()[-1]["id"]]
    return led, sub


def test_T26_the_triage_agent_may_not_dismiss_an_alert():
    agent = Identity("agent", "agent:triage", "core")
    led, sub = triage("dismiss", agent)
    with pytest.raises(WriteRejected, match="may not dismiss"):
        led.append([sub], agent, BIG)
    human = Identity("human", "hum:duty", "console")
    led, sub = triage("dismiss", human)
    led.append([sub], human, BIG)


def test_4_5_a_look_alike_that_covers_no_core_indicator_stands_without_the_90_percent():
    hui = load_pack(doc()).look_alikes["hui"]
    tests = {t.id: TRUE for t in hui.tests}
    thin = {t.id: Fraction(1, 2) for t in hui.tests}
    assert look_alike_state(hui, tests, coverages=thin, covers_core_ind=False,
                            coverage_core_min=Fraction(9, 10)) == MET


def test_1_2_a_detector_expr_is_checked_like_any_other_expression():
    d = doc()
    d["package"]["detectors"]["ponzi.d1_tra_nguoi_nap"]["expr"] = "ponzi:nobody >= policy.ponzi.unset"
    assert problems(d) == ["G1: predicate ponzi:nobody is not declared",
                           "G5: policy.ponzi.unset has no value in the policy version"]
    d["package"]["detectors"]["ponzi.d1_tra_nguoi_nap"]["expr"] = "not an expression"
    with pytest.raises(PackRejected):
        load_pack(d)


def test_1_2_the_pinned_definition_covers_the_detector_expr():
    a = {x["rule_id"]: x["definition"] for x in detector_payloads(load_pack(doc()), "p:1", "u:1")}
    d = doc()
    d["package"]["detectors"]["ponzi.d1_tra_nguoi_nap"]["expr"] = "ponzi:paid_depositors >= 6"
    b = {x["rule_id"]: x["definition"] for x in detector_payloads(load_pack(d), "p:1", "u:1")}
    assert a["ponzi.d1_tra_nguoi_nap"] != b["ponzi.d1_tra_nguoi_nap"]
    assert a["ponzi.d3_ty_le_co_dinh"] == b["ponzi.d3_ty_le_co_dinh"]
    assert a["ponzi.d3_ty_le_co_dinh"]["expr"] == "none"
    pk = load_pack(doc())
    assert pk.detectors["ponzi.d3_ty_le_co_dinh"].expr is None
    assert pk.detectors["ponzi.d1_tra_nguoi_nap"].expr_text == "ponzi:paid_depositors >= policy.ponzi.min_paid"
