"""Overrides, step 1 (3 sections 2.4 and 6.3, 5 sections 5.1, 5.2 and 6.3): `propose_override` on the Ponzi case of
test_submit, with the reference-set counts stubbed where a test needs a given measurement."""

import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from evidentia import override as ov
from evidentia.coordinator import counting_return
from evidentia.override import CHECK, OverrideDesk
from evidentia.packs import read_pack_file
from evidentia.refset import load_recipes
from evidentia.runtime import AGENT_IDS

from .test_submit import Case

ROOT = Path(__file__).resolve().parents[1]
INV = AGENT_IDS["investigator"]
SUSPECT, LEGIT = ["P1", "P2"], ["L1_hui_thuong", "L6_startup"]


class Ref:
    """Only what the desk reads of a reference set; `counts` is stubbed."""
    period_days = 7

    def side(self, s):
        return {"suspect": SUSPECT, "legit": LEGIT}[s]

    def clusters(self, t):
        return [t]

    def version(self):
        return "refset:test"


class Counts:
    """Stands in for discrimination.counts: (true, evaluable) per type from `table`, and every call kept."""

    def __init__(self, table=None):
        self.table, self.calls = table or {}, []

    def __call__(self, tpl, clusters, age, reg, period, policy=None, keep=None, packs=None):
        self.calls.append((sorted(clusters), keep is not None))
        return {t: self.table.get(t, (0, 0)) for t in clusters}


@pytest.fixture
def c():
    return Case()


@pytest.fixture
def desk(c, monkeypatch):
    monkeypatch.setattr(ov, "counts", Counts())                     # nothing measured unless a test says so
    return OverrideDesk(c.writer.ck, c.writer.fb.g, Ref())


def raw(c, amount, op=">="):
    return {"stance": "supports", "expr": {"predicate": "sum_amount", "tool_call_ref": c.call,
                                           "args": {"column": "in"}, "operator": op, "threshold": amount}}


def hui(c):
    c.turn("propose_hypothesis", kind="look_alike", look_alike_id="hui", claims=[c.claim(c.total // 3)])
    return c.hyp("look_alike")


def flip(c, cell="ponzi:I3", direction="down", amount=None, op=">="):
    return {"target_kind": "indicator", "target_id": cell, "direction": direction,
            "explains": [cell] if direction == "down" else [], "claims": [raw(c, amount or c.total // 3, op)]}


def propose(desk, c, o, hid=None):
    return desk.propose_override(agent_id=INV, agent_version="v1", case_id=c.w.case, override=o, hypothesis_id=hid)


def checks(desk, c):
    return [desk.tb.decode(s["input"]) for s in desk.tb.steps(c.w.case) if s["tool"] == CHECK]


def returns(c):
    return [e["payload"] for e in c.events("DossierReturned") if e["payload"]["return_kind"] == "override"]


# ---------- schema (5.1) ----------

def test_6_3_a_schema_error_lists_every_error_and_returns_the_override(desk, c):
    o = {"target_kind": "novel_legit", "target_id": "x", "direction": "up", "explains": [], "claims": []}
    out = propose(desk, c, o)
    assert out["failed_group"] == "schema" and not out["passed"]
    assert set(out["errors"]) == {"direction", "target_id", "explains", "claims"}
    [r] = checks(desk, c)
    assert r["passed"] is False and r["failed_group"] == "schema"          # written whether or not it passed
    [ret] = returns(c)
    assert ret["failed_checks"] == [{"check": f"schema_{e}", "at": "override"} for e in out["errors"]]
    assert ret["attempt"] == 1


def test_5_1_only_the_four_kinds_and_their_explains(desk, c):
    o = {"target_kind": "typology", "target_id": "ponzi", "direction": "down", "explains": [], "claims": []}
    assert propose(desk, c, o)["errors"] == ["target_kind"]
    claims = [raw(c, c.total // 3)]
    o = {"target_kind": "novel_legit", "target_id": "novel_legit", "direction": "down", "explains": ["other:I9"],
         "claims": claims}
    assert "explains" in propose(desk, c, o)["errors"]                           # a cell of no pack in force
    o = {"target_kind": "unclassified", "target_id": "unclassified", "direction": "up", "explains": ["ponzi:I3"],
         "claims": claims}
    assert propose(desk, c, o)["errors"] == ["explains"]                          # unclassified explains nothing


def test_5_1_a_look_alike_carries_the_explains_of_its_pack(desk, c):
    h = hui(c)
    o = {"target_kind": "look_alike", "target_id": "hui", "direction": "down", "explains": ["ponzi:I3"],
         "claims": [raw(c, c.total // 3)]}
    assert propose(desk, c, o, h)["errors"] == ["explains"]
    o["explains"] = ["ponzi:I7", "ponzi:I4", "ponzi:I3"]
    assert "errors" not in propose(desk, c, o, h)


def test_5_1_an_indicator_down_flip_explains_exactly_its_indicator(desk, c):
    h = hui(c)
    o = flip(c) | {"explains": ["ponzi:I3", "ponzi:I4"]}
    assert propose(desk, c, o, h)["errors"] == ["explains"]


def test_5_2_1_a_down_flip_belongs_to_a_legitimate_hypothesis_that_explains_it(desk, c):
    assert propose(desk, c, flip(c))["errors"] == ["hypothesis_id"]             # none named
    c.turn("propose_hypothesis", kind="typology", typology_id="ponzi", claims=[c.claim(c.total // 2)])
    assert propose(desk, c, flip(c), c.hyp("typology"))["errors"] == ["hypothesis_id"]   # not legitimate
    h = hui(c)
    assert propose(desk, c, flip(c, "ponzi:I1"), h)["errors"] == ["hypothesis_id"]  # hui does not explain I1
    assert "errors" not in propose(desk, c, flip(c), h)


def test_5_2_1_a_suspicious_hypothesis_that_lists_explains_is_still_not_legitimate(desk, c):
    got = c.writer.ck.propose_hypothesis(agent_id=INV, agent_version="v1", case_id=c.w.case, kind="typology",
                                         typology_id="ponzi", explains=["ponzi:I3"], claims=[raw(c, c.total // 3)])
    assert propose(desk, c, flip(c), got["hypothesis_id"])["errors"] == ["hypothesis_id"]


def test_5_2_an_up_flip_names_no_hypothesis(desk, c):
    h = hui(c)
    assert propose(desk, c, flip(c, direction="up"), h)["errors"] == ["hypothesis_id"]


def test_V1_a_claim_out_of_schema_is_listed_with_its_place(desk, c):
    h = hui(c)
    o = flip(c)
    o["claims"][0]["expr"]["predicate"] = "no_such_predicate"
    out = propose(desk, c, o, h)
    assert out["failed_group"] == "schema" and all(e.startswith("claims[0]:") for e in out["errors"])
    assert {f["check"] for f in returns(c)[-1]["failed_checks"]} == {"claim0_v1"}      # a code the agent can read


# ---------- attempts (5.1) ----------

def test_5_1_three_attempts_per_key_and_new_wording_opens_none(desk, c):
    h = hui(c)
    for n in range(3):
        assert propose(desk, c, flip(c, amount=c.total * (3 + n)), h)["failed_group"] == "value"
    assert propose(desk, c, flip(c, amount=c.total * 9), h)["failed_group"] == "attempts"
    assert propose(desk, c, flip(c, "ponzi:I4", amount=c.total * 9), h)["failed_group"] == "value"   # another key


# ---------- the claim groups (3 section 4, 6.3) ----------

def test_6_3_past_the_schema_the_agent_learns_the_group_name_and_no_number(desk, c):
    h = hui(c)
    out = propose(desk, c, flip(c, amount=c.total * 3), h)
    assert set(out) == {"passed", "failed_group", "override_id", "step_id"} and out["failed_group"] == "value"
    [r] = checks(desk, c)
    assert r["claims"][0]["state"] == "false"                                 # the validator keeps what it found


def test_4_1_a_clearing_claim_on_a_sensitive_operator_runs_on_the_standard_window(desk, c):
    h = hui(c)
    assert propose(desk, c, flip(c, amount=c.total * 3, op="<="), h)["failed_group"] != "coverage"
    w = desk._standard(c.w.case, [raw(c, 1)])["growth_curve"]["window"]
    start = date.fromisoformat(w["from"]) + timedelta(days=14)
    narrow = desk.tb.call(agent_id=INV, agent_version="v1", case_id=c.w.case, tool="growth_curve",
                          params={"window": {"from": start.isoformat(), "to": w["to"]}})["step_id"]
    o = flip(c, amount=c.total * 3, op="<=")
    o["claims"][0]["expr"]["tool_call_ref"] = narrow
    assert propose(desk, c, o, h)["failed_group"] == "coverage"
    assert "narrower_than_standard" in checks(desk, c)[-1]["claims"][0]["why"]


def test_6_3_a_failed_override_is_returned_without_counting_towards_K(desk, c):
    h = hui(c)
    propose(desk, c, flip(c, amount=c.total * 3), h)
    [e] = [e for e in c.events("DossierReturned") if e["payload"]["return_kind"] == "override"]
    assert not counting_return(e["payload"]) and c.status == "investigating"


# ---------- discriminating power (5.6.3) ----------

def test_5_6_3_a_down_flip_counts_the_typology_where_the_cell_is_met_against_its_look_alike(desk, c, monkeypatch):
    h = hui(c)
    la = read_pack_file((ROOT / "docs/dac-ta/goi-ponzi.yaml").read_text(encoding="utf-8"))["look_alikes"]["hui"]
    cnt = Counts({"P1": (1, 30), "P2": (0, 30), "L1_hui_thuong": (12, 30)})
    monkeypatch.setattr(ov, "counts", cnt)
    out = propose(desk, c, flip(c), h)
    assert out["passed"] and out["explains"] == ["ponzi:I3"]
    assert cnt.calls[0] == (SUSPECT, True)                                     # the typology, only where I3 is met
    assert cnt.calls[1] == (sorted(la["reference_types"]), False)              # the look-alike's own types
    [r] = checks(desk, c)
    assert r["passed"] and r["discrimination"][0]["cells"]["ponzi:I3"]["opposite"] == {"P1": [1, 30], "P2": [0, 30]}
    assert list(desk.passed(c.w.case)) == [out["override_id"]]
    assert not returns(c)


def test_5_6_3_a_claim_true_on_too_many_of_the_typology_does_not_discriminate(desk, c, monkeypatch):
    h = hui(c)
    monkeypatch.setattr(ov, "counts", Counts({"P1": (7, 30), "P2": (0, 30), "L1_hui_thuong": (30, 30)}))
    out = propose(desk, c, flip(c), h)
    assert out["failed_group"] == "discrimination" and not desk.passed(c.w.case)


def test_5_6_3_an_up_flip_counts_every_legitimate_type_against_the_typology(desk, c, monkeypatch):
    cnt = Counts({"L1_hui_thuong": (0, 30), "L6_startup": (1, 30), "P1": (20, 30)})
    monkeypatch.setattr(ov, "counts", cnt)
    assert propose(desk, c, flip(c, direction="up"))["failed_group"] == "look_alikes"   # 5.2: no look-alike tried
    c.turn("score_typology", typology_id="ponzi")
    out = propose(desk, c, flip(c, direction="up"))
    assert out["passed"]
    assert cnt.calls[:2] == [(LEGIT, False), (SUSPECT, False)]


def two_tools(desk, c):
    """The growth_curve claim and one on counterparty_net_position: two tools, one-way operators."""
    step = desk.tb.call(agent_id=INV, agent_version="v1", case_id=c.w.case, tool="counterparty_net_position",
                        params={})["step_id"]
    return [raw(c, c.total // 3), {"stance": "supports", "expr": {"predicate": "count_distinct", "tool_call_ref": step,
                                                                  "args": {"column": "unit"}, "operator": ">=",
                                                                  "threshold": 1}}]


def test_5_2_novel_legit_needs_two_claims_from_two_tools_and_has_no_supported_side(desk, c, monkeypatch):
    c.turn("propose_hypothesis", kind="novel_legit", explains=["ponzi:I3"], claims=[c.claim(c.total // 3)])
    h = c.hyp("novel_legit")
    cnt = Counts({"P1": (0, 30), "P2": (0, 30)})
    monkeypatch.setattr(ov, "counts", cnt)
    o = {"target_kind": "novel_legit", "target_id": "novel_legit", "direction": "down", "explains": ["ponzi:I3"],
         "claims": [raw(c, c.total // 3)]}
    assert propose(desk, c, o, h)["failed_group"] == "discrimination"           # one tool only
    assert cnt.calls == [(SUSPECT, True)]                                      # no supported side is counted
    o["claims"] = two_tools(desk, c)
    assert propose(desk, c, o, h)["passed"]


def test_5_2_unclassified_needs_claims_rare_among_legitimate_clusters(desk, c, monkeypatch):
    o = {"target_kind": "unclassified", "target_id": "unclassified", "direction": "up", "explains": [],
         "claims": two_tools(desk, c)}
    monkeypatch.setattr(ov, "counts", Counts({"L1_hui_thuong": (0, 30), "L6_startup": (0, 30)}))
    assert propose(desk, c, o)["failed_group"] == "look_alikes"                # 5.2: every look-alike run first
    c.turn("score_typology", typology_id="ponzi")
    assert propose(desk, c, o)["passed"]
    monkeypatch.setattr(ov, "counts", Counts({"L1_hui_thuong": (0, 30), "L6_startup": (13, 30)}))
    assert propose(desk, c, o)["failed_group"] == "discrimination"            # 13/60 pooled is above 20%


def test_4_3_a_claim_that_fails_at_the_standard_params_has_no_effect(desk, c, monkeypatch):
    monkeypatch.setattr(ov, "counts", Counts({"L1_hui_thuong": (0, 30), "L6_startup": (0, 30), "P1": (20, 30)}))
    c.turn("score_typology", typology_id="ponzi")
    w = desk._standard(c.w.case, [raw(c, 1)])["growth_curve"]["window"]
    start = date.fromisoformat(w["to"]) - timedelta(days=14)
    narrow = desk.tb.call(agent_id=INV, agent_version="v1", case_id=c.w.case, tool="growth_curve",
                          params={"window": {"from": start.isoformat(), "to": w["to"]}})["step_id"]
    o = flip(c, direction="up", amount=c.total // 2, op="<=")             # true on two weeks, not on the whole case
    o["claims"][0]["expr"]["tool_call_ref"] = narrow
    out = propose(desk, c, o)
    assert out["failed_group"] == "robustness", checks(desk, c)[-1]["claims"]
    assert checks(desk, c)[-1]["robustness"] == ["not_effective"]
    assert propose(desk, c, flip(c, direction="up", amount=c.total // 3))["passed"]


def test_5_6_3_a_look_alike_is_counted_on_its_own_reference_types(desk, c, monkeypatch):
    h = hui(c)
    cnt = Counts({"P1": (0, 30), "P2": (0, 30), "L1_hui_thuong": (15, 30)})
    monkeypatch.setattr(ov, "counts", cnt)
    o = {"target_kind": "look_alike", "target_id": "hui", "direction": "down",
         "explains": ["ponzi:I3", "ponzi:I4", "ponzi:I7"], "claims": [raw(c, c.total // 3)]}
    assert propose(desk, c, o, h)["passed"]
    la = read_pack_file((ROOT / "docs/dac-ta/goi-ponzi.yaml").read_text(encoding="utf-8"))["look_alikes"]["hui"]
    supported = [k for k, keep in cnt.calls if not keep]
    assert len(supported) == 3 and all(k == sorted(la["reference_types"]) for k in supported)   # one per cell


def test_5_6_3_unclassified_needs_a_legitimate_type_with_enough_clusters(desk, c, monkeypatch):
    c.turn("score_typology", typology_id="ponzi")
    o = {"target_kind": "unclassified", "target_id": "unclassified", "direction": "up", "explains": [],
         "claims": two_tools(desk, c)}
    monkeypatch.setattr(ov, "counts", Counts({"L1_hui_thuong": (0, 29), "L6_startup": (0, 29)}))
    assert propose(desk, c, o)["failed_group"] == "discrimination"            # rare, but measured on too few


# ---------- the reference set names what the pack names (6.G7) ----------

def test_6_G7_every_reference_type_of_the_pack_is_a_type_of_the_reference_set():
    pack = read_pack_file((ROOT / "docs/dac-ta/goi-ponzi.yaml").read_text(encoding="utf-8"))
    ids = {t.id for t in load_recipes(ROOT / "packs/ponzi/refset.yaml")}
    named = {rt for la in pack["look_alikes"].values() for rt in la["reference_types"]}
    assert named <= ids and json.dumps(sorted(named))


# ---------- through the runtime, and step 2 at the hand-in (3 sections 2.4, 6.3) ----------

def board(c):
    from evidentia.verdict import situation
    return situation(c.writer.tb, c.w.case, c.led.head()["ledger_offset"], c.writer.fb.g).raw


def up_ready(c, desk, monkeypatch):
    """A failed cell of the case, the look-alikes run, and counts that let an up flip through."""
    c.writer.desk = desk
    monkeypatch.setattr(ov, "counts", Counts({"L1_hui_thuong": (0, 30), "L6_startup": (0, 30), "P1": (20, 30)}))
    c.turn("score_typology", typology_id="ponzi")
    return min(x for x, s in board(c).items() if s == "failed")


def via_runtime(c, cell, direction="up", amount=None, hid=None):
    o = {"target_kind": "indicator", "target_id": cell, "direction": direction,
         "explains": [cell] if direction == "down" else [], "claims": [c.claim(amount or c.total // 3)]}
    params = {"override": o} | ({"hypothesis_id": c.w.alias(hid)} if hid else {})
    return c.turn("propose_override", **params)


def test_3_2_4_without_a_reference_set_no_override_is_taken(c):
    t = via_runtime(c, "ponzi:I3")
    assert t.outcome == "semantic" and t.code == "not_allowed"


def test_3_2_4_an_override_through_the_runtime_answers_with_the_call_to_cite(desk, c, monkeypatch):
    cell = up_ready(c, desk, monkeypatch)
    t = via_runtime(c, cell)
    assert t.outcome == "ok" and t.tool == "propose_override"
    assert [s.template_id for s in c.w.rt.prompt.result(c.w.case, t.step_id)] == ["returns.override"]
    bad = via_runtime(c, cell, amount=c.total * 3)
    assert bad.outcome == "returned"
    assert [s.template_id for s in c.w.rt.prompt.result(c.w.case, bad.step_id)] == ["returns.override_check"]
    assert "value" in c.text(bad.step_id) and not any(ch.isdigit() for ch in c.text(bad.step_id))
    assert [s.template_id for s in c.w.rt.prompt.result(c.w.case, t.step_id)] == ["returns.override"]   # not the later one


def test_3_V11_a_dossier_names_only_overrides_that_passed_step_1(desk, c, monkeypatch):
    cell = up_ready(c, desk, monkeypatch)
    good = via_runtime(c, cell).step_id
    bad = via_runtime(c, cell, amount=c.total * 3).step_id
    c.propose_both()
    t = c.submit(override_ids=[c.w.alias(good), c.w.alias(bad)])
    assert t.outcome == "returned"
    [ret] = [e["payload"] for e in c.events("DossierReturned") if e["payload"]["return_kind"] == "dossier"]
    assert ret["failed_checks"] == [{"check": "v11", "at": bad}]
    assert c.submit(override_ids=[c.w.alias(good)]).outcome == "ok"


def test_5_2_1_down_flips_from_two_legitimate_hypotheses_send_the_dossier_back(desk, c, monkeypatch):
    c.writer.desk = desk
    monkeypatch.setattr(ov, "counts", Counts({"P1": (0, 30), "P2": (0, 30), "L1_hui_thuong": (15, 30)}))
    c.turn("propose_hypothesis", kind="look_alike", look_alike_id="hui", claims=[c.claim(c.total // 3)])
    h1 = c.hyp("look_alike")
    c.turn("propose_hypothesis", kind="look_alike", look_alike_id="hui", claims=[c.claim(c.total // 4)])
    h2 = c.hyp("look_alike")
    assert h1 != h2
    a = via_runtime(c, "ponzi:I3", "down", hid=h1).step_id
    b = via_runtime(c, "ponzi:I4", "down", hid=h2).step_id
    c.turn("propose_hypothesis", kind="typology", typology_id="ponzi", claims=[c.claim(c.total // 2)])
    c.submit(override_ids=[c.w.alias(a), c.w.alias(b)])
    [ret] = [e["payload"] for e in c.events("DossierReturned") if e["payload"]["return_kind"] == "dossier"]
    assert {"check": "mixed_hypotheses", "at": "override_ids"} in ret["failed_checks"]


def test_6_3_step_2_an_up_flip_reaches_the_dossier_and_a_down_flip_waits_for_the_challenger(desk, c, monkeypatch):
    cell = up_ready(c, desk, monkeypatch)
    up = via_runtime(c, cell).step_id
    c.propose_both()
    assert c.submit(override_ids=[c.w.alias(up)]).outcome == "ok"
    d = c.writer.build(c.led.life(c.w.case), "not_run")
    [o] = d["overrides"]
    assert o["target_id"] == cell and o["direction"] == "up" and o["id"] in desk.passed(c.w.case)
    row = next(r for r in d["indicator_table"] if f"{r['typology_id']}:{r['indicator_id']}" == cell)
    assert row["state"] == "met"                                                 # 7.4: an up flip takes effect
    assert board(c)[cell] == "failed"                                            # C1 keeps the deterministic table


def test_6_3_step_2_an_override_whose_claim_went_stale_leaves_the_cell_as_it_was(desk, c, monkeypatch):
    from evidentia.checker import Verdict
    from evidentia.claims import FALSE
    cell = up_ready(c, desk, monkeypatch)
    up = via_runtime(c, cell).step_id
    c.propose_both()
    assert c.submit(override_ids=[c.w.alias(up)]).outcome == "ok"
    monkeypatch.setattr(c.writer.ck, "at_dossier",
                        lambda case_id, claim, offset, ctx=None: Verdict(FALSE, "x", errors=["stale_data"]))
    d = c.writer.build(c.led.life(c.w.case), "not_run")                         # built, not returned
    assert [o["direction"] for o in d["overrides"]] == ["up"]
    row = next(r for r in d["indicator_table"] if f"{r['typology_id']}:{r['indicator_id']}" == cell)
    assert row["state"] == "failed"


def test_3_2_4_the_core_takes_overrides_only_with_a_reference_set():
    from evidentia.run_core import with_reference_set

    from .test_runtime import SETUP, World
    w = World(setup=with_reference_set(SETUP, ROOT / "packs/ponzi/refset.yaml", per_type=1, periods=2))
    assert isinstance(w.rt.writer.desk, OverrideDesk) and w.rt.writer.desk.refset.per_type == 1
    assert World().rt.writer.desk is None


def test_7_4_a_down_flip_that_passed_step_1_has_no_effect_until_the_challenger_lets_it_stand(desk, c, monkeypatch):
    c.writer.desk = desk
    monkeypatch.setattr(ov, "counts", Counts({"P1": (0, 30), "P2": (0, 30), "L1_hui_thuong": (15, 30)}))
    met = [x for x in ("ponzi:I3", "ponzi:I4", "ponzi:I7") if board(c)[x] == "met"]
    assert met, "the plain Ponzi has a met cell that hui explains"
    c.turn("propose_hypothesis", kind="look_alike", look_alike_id="hui", claims=[c.claim(c.total // 3)])
    down = via_runtime(c, met[0], "down", hid=c.hyp("look_alike"))
    assert down.outcome == "ok"
    c.turn("propose_hypothesis", kind="typology", typology_id="ponzi", claims=[c.claim(c.total // 2)])
    assert c.submit(override_ids=[c.w.alias(down.step_id)]).outcome == "ok"
    d = c.writer.build(c.led.life(c.w.case), "not_run")
    assert [o["direction"] for o in d["overrides"]] == ["down"]
    row = next(r for r in d["indicator_table"] if f"{r['typology_id']}:{r['indicator_id']}" == met[0])
    assert row["state"] == "met"                                                 # not_run: it does not take effect


def test_5_T27_an_agent_reading_the_case_does_not_see_the_checkers_measurements(desk, c, monkeypatch):
    via_runtime(c, up_ready(c, desk, monkeypatch))
    for role in ("investigator", "challenger"):
        got = c.w.gate.tb.call(agent_id=f"agent:{role}", agent_version="v1", case_id=c.w.case, tool="get_case",
                               params={}, role=role)
        mine = [r["payload"] for r in got["rows"] if r["type"] == "AgentStepRecorded"]
        checks = [p for p in mine if p["tool"] == CHECK]
        assert checks and all("input" not in p for p in checks)                   # 5.Q7: only the checker reads it
        assert any("input" in p for p in mine if p["agent_id"] not in ("validator", "core"))   # the agents' own stay
