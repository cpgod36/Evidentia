"""The investigator's write tools through the runtime (3 sections 2.4 and 6.2, 8 section 3.6) and the dossier built
from its submit (9 section 1, 4.Q12)."""

import json

import pytest

from evidentia.canon import fmt_time
from evidentia.checker import Verdict
from evidentia.claims import FALSE
from evidentia.coordinator import counting_return
from evidentia.fakes import Silent
from evidentia.ledger import Identity, Submission
from evidentia.projection import Projection
from evidentia.runtime import claims_back, hypothesis_params
from evidentia.submit import Submitter, registry_of, shape
from evidentia.tools import ToolError

from .test_prompt import text_of
from .test_runtime import Script, World

VALIDATOR = Identity("system", "validator", "core")


def call(tool, **params):
    return json.dumps({"tool": tool, "params": params})


class Case:
    """The Ponzi case of test_runtime with a scripted investigator: one growth_curve call to cite."""

    def __init__(self):
        self.w = w = World(model=Script())
        w.say(call("growth_curve"))
        self.call = w.turn().step_id
        rows = w.gate.tb.replay(next(s for s in w.steps() if s["step_id"] == self.call)).rows
        self.total = sum(r["in"] for r in rows)

    @property
    def led(self):
        return self.w.led

    @property
    def writer(self) -> Submitter:
        return self.w.rt.writer

    def shown(self, amount):
        return self.w.gate.projection(self.w.case).money.show(amount)

    def claim(self, amount, stance="supports", op=">="):
        return {"stance": stance, "expr": {"predicate": "sum_amount", "tool_call_ref": self.w.alias(self.call),
                                           "args": {"column": "in"}, "operator": op, "threshold": self.shown(amount)}}

    def turn(self, tool, role="investigator", **params):
        self.w.say(call(tool, **params))
        return self.w.turn(role)

    def events(self, etype):
        return [e for e in self.led.case_events(self.w.case) if e["type"] == etype]

    def hyp(self, kind="typology"):
        return [e["payload"]["hypothesis_id"] for e in self.events("HypothesisProposed")
                if e["payload"]["hypothesis_kind"] == kind][-1]

    def propose_both(self):
        """A typology and a legitimate explanation, both on true claims (3.V8 needs the second)."""
        self.turn("propose_hypothesis", kind="typology", typology_id="ponzi", claims=[self.claim(self.total // 2)])
        self.turn("propose_hypothesis", kind="novel_legit", explains=["ponzi:I1"], claims=[self.claim(self.total // 3)])

    def submit(self, **params):
        return self.turn("submit_dossier", top_hypothesis=self.w.alias(self.hyp()), **params)

    @property
    def status(self):
        return self.led.life(self.w.case).status

    def text(self, step_id):
        return text_of(self.w, self.w.rt.prompt.result(self.w.case, step_id))


@pytest.fixture
def c():
    return Case()


# ---------- propose_hypothesis (3 section 2.4) ----------

def test_3_2_4_a_hypothesis_on_a_true_claim_is_written_with_its_evidence(c):
    t = c.turn("propose_hypothesis", kind="typology", typology_id="ponzi", claims=[c.claim(c.total // 2)])
    assert t.outcome == "ok" and t.tool == "propose_hypothesis"
    [h] = [e["payload"] for e in c.events("HypothesisProposed")]
    assert h["hypothesis_kind"] == "typology" and h["typology_id"] == "ponzi" and h["statement_template"] == "tpl:default"
    [ev] = [e["payload"] for e in c.events("EvidenceAttached")]
    assert ev["hypothesis_id"] == h["hypothesis_id"] and ev["ref"] == c.call            # the alias came back
    assert [s.template_id for s in c.w.rt.prompt.result(c.w.case, t.step_id)] == ["returns.hypothesis"]


def test_8_3_6_a_money_threshold_goes_back_to_the_original_scale(c):
    c.turn("propose_hypothesis", kind="typology", typology_id="ponzi", claims=[c.claim(c.total // 2)])
    [ev] = [e["payload"] for e in c.events("EvidenceAttached")]
    th = ev["claim"]["expr"]["threshold"]
    assert isinstance(th, int) and th <= c.total // 2 and th > c.total // 3            # not the scaled figure


def test_3_Q3_a_claim_that_does_not_hold_is_not_written_and_is_no_error(c):
    t = c.turn("propose_hypothesis", kind="typology", typology_id="ponzi", claims=[c.claim(c.total * 3)])
    assert t.outcome == "ok"
    assert not c.events("HypothesisProposed") and not c.events("EvidenceAttached")
    [step] = c.w.steps("propose_hypothesis")
    assert step["status"] == "ok"
    assert [s.template_id for s in c.w.rt.prompt.result(c.w.case, t.step_id)] == ["returns.not_written"]


@pytest.mark.parametrize("params", [
    {"kind": "typology", "typology_id": "ponzi", "claims": []},                          # nothing to check
    {"kind": "typology", "claims": [{}]},                                                 # typology_id it needs
    {"kind": "typology", "typology_id": 5, "claims": [{}]},
    {"kind": "look_alike", "claims": [{}]},
    {"kind": "typology", "typology_id": "ponzi", "claims": [{}], "statement": "x"},       # no prose (3.V7)
    {"kind": "look_alike", "typology_id": "ponzi", "claims": [{}]},                        # look_alike_id it needs
    {"kind": "novel_legit", "claims": [{}]},                                              # explains it needs
    {"kind": "guilty", "claims": [{}]},
])
def test_3_1_3_a_hypothesis_off_its_schema_is_a_semantic_error(c, params):
    t = c.turn("propose_hypothesis", **params)
    assert (t.outcome, t.code) == ("semantic", "schema")
    assert c.w.steps("propose_hypothesis")[-1]["status"] == "error"
    assert not c.events("HypothesisProposed")


def test_8_3_6_a_bound_the_model_cannot_see_exactly_is_a_semantic_error(c):
    claim = c.claim(c.total // 2)
    claim["expr"]["filter"] = [{"column": "in", "operator": "=", "value": c.shown(5)}]
    t = c.turn("propose_hypothesis", kind="typology", typology_id="ponzi", claims=[claim])
    assert (t.outcome, t.code) == ("semantic", "bound_needed")


def test_5_7_the_challenger_does_not_write_hypotheses(c):
    c.propose_both()
    c.submit()
    c.w.run.co.tick(c.w.case)
    assert c.status == "challenging"
    t = c.turn("propose_hypothesis", role="challenger", kind="typology", typology_id="ponzi",
               claims=[c.claim(c.total // 2)])
    assert (t.outcome, t.code) == ("semantic", "not_allowed")
    assert len(c.events("HypothesisProposed")) == 2


def test_8_3_6_claims_back_moves_times_and_periods_and_leaves_the_inside_model_alone():
    proj = Projection(b"key|case:x")
    reg = registry_of(World().gate.tb)
    claim = {"stance": "supports", "expr": {"op": "all", "args": [
        {"predicate": "count_distinct", "tool_call_ref": "step:1", "args": {}, "operator": ">=", "threshold": "2",
         "filter": [{"column": "first_in", "operator": ">=", "value": "2020-01-06T10:05Z"},
                    {"column": "period", "operator": "in", "value": [3, 4]}]},
        {"predicate": "sum_amount", "tool_call_ref": "step:1", "args": {"column": "in"}, "operator": "in",
         "threshold": ["1.00e3", "2.00e3"]}]}}
    [got] = claims_back([claim], proj, lambda ref: "counterparty_net_position", reg)
    first, money = got["expr"]["args"]
    assert first["filter"][0]["value"] == fmt_time(proj.clock.back(">=", "2020-01-06T10:05Z"))
    assert first["filter"][1]["value"] == [3 + proj.clock.weeks, 4 + proj.clock.weeks]
    assert money["threshold"] == list(proj.money.back("in", ["1.00e3", "2.00e3"]))
    assert first["threshold"] == "2"                                                     # a count is not scaled
    inside = Projection(b"key|case:x", outside=False)
    assert claims_back([claim], inside, lambda ref: "counterparty_net_position", reg) == [claim]


def test_8_3_6_claims_back_reaches_the_parts_of_a_ratio():
    proj = Projection(b"key|case:x")
    reg = registry_of(World().gate.tb)
    part = {"predicate": "count_distinct", "tool_call_ref": "step:1", "args": {},
            "filter": [{"column": "in", "operator": ">=", "value": "1.00e3"}]}
    claim = {"stance": "supports", "expr": {"op": "ratio", "num": part, "den": dict(part), "operator": ">=",
                                            "threshold": "1/2"}}
    [got] = claims_back([claim], proj, lambda ref: "counterparty_net_position", reg)
    want = proj.money.back(">=", "1.00e3")
    assert got["expr"]["num"]["filter"][0]["value"] == want == got["expr"]["den"]["filter"][0]["value"]
    assert got["expr"]["threshold"] == "1/2"


def test_I2_resubmits_only_a_challenged_case_on_the_same_overrides(c, monkeypatch):
    from types import SimpleNamespace
    co = c.w.run.co
    monkeypatch.setattr(co, "_overrides_challenged", lambda life: "[]")
    step = {"input": {"override_ids": "[]"}}
    life = SimpleNamespace(status="investigating", counters={"challenged": True})
    assert co.resubmits(life, step)
    assert not co.resubmits(SimpleNamespace(status="investigating", counters={"challenged": False}), step)
    assert not co.resubmits(SimpleNamespace(status="revising", counters={"challenged": True}), step)
    assert not co.resubmits(life, {"input": {"override_ids": '["ov:1"]'}})


def test_3_2_4_hypothesis_params_keeps_only_its_fields():
    p = hypothesis_params({"kind": "novel_legit", "explains": ["b", "a", "a"], "claims": [{}]})
    assert p == {"kind": "novel_legit", "explains": ["a", "b"], "claims": [{}]}
    with pytest.raises(ToolError):
        hypothesis_params({"kind": "unclassified", "typology_id": "ponzi", "claims": [{}]})


# ---------- submit_dossier: the checks (3 section 6.2) ----------

def test_3_V8_a_dossier_with_no_legitimate_hypothesis_is_returned(c):
    c.turn("propose_hypothesis", kind="typology", typology_id="ponzi", claims=[c.claim(c.total // 2)])
    t = c.submit()
    assert t.outcome == "returned"
    [r] = [e["payload"] for e in c.events("DossierReturned")]
    assert r["return_kind"] == "dossier" and r["attempt"] == 1 and r["phase"] == "investigating"
    assert [f["check"] for f in r["failed_checks"]] == ["v8"]
    c.w.run.co.tick(c.w.case)
    assert c.status == "investigating"                                    # a returned submit is no hand-in
    assert counting_return(r)
    assert "check v8 failed at " in c.text(t.step_id)


def test_6_2_one_return_lists_every_failure(c):
    c.turn("propose_hypothesis", kind="typology", typology_id="ponzi", claims=[c.claim(c.total // 2)])
    t = c.submit(override_ids=["ov:a", "ov:b"])
    assert t.outcome == "returned"
    [r] = [e["payload"] for e in c.events("DossierReturned")]
    assert sorted((f["check"], f["at"]) for f in r["failed_checks"]) == [
        ("v11", "ov:a"), ("v11", "ov:b"), ("v8", "hypothesis_kind")]
    c.submit()
    assert [e["payload"]["attempt"] for e in c.events("DossierReturned")] == [1, 2]


def test_3_V4_a_claim_that_no_longer_holds_on_replay_is_returned_at_its_claim(c, monkeypatch):
    c.propose_both()
    real = c.writer.ck.at_dossier
    bad = c.events("EvidenceAttached")[0]["payload"]["claim_id"]

    def at_dossier(case_id, claim, offset, ctx=None):
        v = real(case_id, claim, offset, ctx)
        return Verdict(FALSE, v.claim_id) if v.claim_id == bad else v
    monkeypatch.setattr(c.writer.ck, "at_dossier", at_dossier)
    c.submit()
    [r] = [e["payload"] for e in c.events("DossierReturned")]
    assert r["failed_checks"] == [{"check": "v4", "at": bad}]


def test_3_V1_errors_of_a_claim_are_named_by_their_check(c, monkeypatch):
    c.propose_both()
    monkeypatch.setattr(c.writer.ck, "at_dossier",
                        lambda case_id, claim, offset, ctx=None: Verdict(None, "x", errors=["V1:filter", "V2:tool_call_ref"]))
    c.submit()
    r = c.events("DossierReturned")[-1]["payload"]
    assert {f["check"] for f in r["failed_checks"]} == {"v1", "v2"}


def test_3_Q7_a_replay_mismatch_is_the_systems_fault_not_a_return(c, monkeypatch):
    c.propose_both()
    monkeypatch.setattr(c.writer.ck, "at_dossier",
                        lambda case_id, claim, offset, ctx=None: Verdict(None, "x", ["replay_mismatch"], system_fault=True))
    with pytest.raises(ToolError) as e:
        c.submit()
    assert e.value.error_class == "infra"
    assert not c.events("DossierReturned")


def stale(c, monkeypatch):
    monkeypatch.setattr(c.writer.ck, "at_dossier",
                        lambda case_id, claim, offset, ctx=None: Verdict(FALSE, "x", errors=["stale_data"]))


def test_3_T20_a_return_for_stale_data_only_does_not_count_towards_K(c, monkeypatch):
    c.propose_both()
    stale(c, monkeypatch)
    life = c.led.life(c.w.case)
    before = c.w.run.co.k_state(life, "investigator", c.w.run.co.steps(life)).total
    assert c.submit().outcome == "returned"
    [r] = [e["payload"] for e in c.events("DossierReturned")]
    assert {f["check"] for f in r["failed_checks"]} == {"stale_data"} and not counting_return(r)
    life = c.led.life(c.w.case)
    assert c.w.run.co.k_state(life, "investigator", c.w.run.co.steps(life)).total == before


def test_3_T21_past_the_free_stale_returns_the_stale_claims_are_dropped_and_the_dossier_goes_in(c, monkeypatch):
    c.propose_both()
    stale(c, monkeypatch)
    for _ in range(c.writer.ck.stale_returns):
        assert c.submit().outcome == "returned"
    assert c.submit().outcome == "ok"
    c.w.run.co.tick(c.w.case)
    assert c.status == "challenging"
    c.w.model = c.w.gate.model = Silent()
    c.w.rt.run(c.w.case, 10)
    c.w.run.co.tick(c.w.case)
    [d] = [e["payload"] for e in c.events("DossierSubmitted")]
    assert "stale_claims_dropped" in d["flags"] and d["produced_by"] == "agent"


def test_3_V5_stale_data_after_an_ordinary_failure_counts(c, monkeypatch):
    c.turn("propose_hypothesis", kind="typology", typology_id="ponzi", claims=[c.claim(c.total // 2)])
    stale(c, monkeypatch)
    c.submit()
    [r] = [e["payload"] for e in c.events("DossierReturned")]
    assert {f["check"] for f in r["failed_checks"]} == {"stale_data", "v8"} and counting_return(r)


def test_3_1_3_a_submit_off_its_schema_is_a_semantic_error_not_a_return(c):
    c.propose_both()
    t = c.turn("submit_dossier", top_hypothesis=c.w.alias(c.hyp()), summary="all fine")
    assert (t.outcome, t.code) == ("semantic", "schema")
    assert not c.events("DossierReturned")


@pytest.mark.parametrize("params", [
    {}, {"top_hypothesis": ""}, {"top_hypothesis": "h", "confidence": "high"}, {"top_hypothesis": "h", "confidence": "3/2"},
    {"top_hypothesis": "h", "override_ids": ["a", "a"]}, {"top_hypothesis": "h", "draft_action_ids": "a"},
    {"top_hypothesis": "h", "confidence": 1},
])
def test_3_2_4_shape_refuses_what_is_not_a_typed_field(params):
    with pytest.raises(ToolError):
        shape(params)


def test_3_2_4_shape_normalises():
    assert shape({"top_hypothesis": "h", "confidence": "0.50", "override_ids": ["b", "a"],
                  "decisive_refs": ["t:I3", "t:I1"]}) == {
        "top_hypothesis": "h", "confidence": "1/2", "override_ids": ["a", "b"], "decisive_refs": ["t:I3", "t:I1"],
        "draft_action_ids": []}


# ---------- what the checker fills in (3.V9, 3.V12, 3.V13) ----------

def test_3_V9_the_validator_scores_every_pack_of_the_round_at_the_submit(c):
    c.propose_both()
    before = len([s for s in c.w.steps("score_typology") if s["agent_id"] == "validator"])
    c.submit()
    assert len([s for s in c.w.steps("score_typology") if s["agent_id"] == "validator"]) > before


def submit_direct(c, **params):
    return c.writer.submit_dossier(agent_id="agent:investigator", agent_version="v", case_id=c.w.case,
                                   params={"top_hypothesis": c.hyp()} | params)


def test_3_T18_confidence_and_decisive_refs_said_otherwise_are_reported(c):
    c.propose_both()
    got = submit_direct(c, confidence="1/2", decisive_refs=["ponzi:I7"], draft_action_ids=["act:1"])
    assert not got["returned"]
    fields = {r["field"]: r for r in got["report"]}
    assert set(fields) == {"confidence", "decisive_refs", "draft_action_ids"}
    assert fields["decisive_refs"]["set"] == ["I1", "I2", "I3"] and fields["draft_action_ids"]["set"] == []


def test_3_V12_a_true_confidence_and_met_picks_are_kept(c):
    c.propose_both()
    said = next(r for r in submit_direct(c, confidence="1/2")["report"] if r["field"] == "confidence")
    out = submit_direct(c, decisive_refs=["ponzi:I2"], confidence=said["set"])
    assert out["report"] == []


def test_9_1_3_more_than_three_picks_give_way_even_when_met(c):
    c.propose_both()
    got = submit_direct(c, decisive_refs=["ponzi:I1", "ponzi:I2", "ponzi:I4", "ponzi:I5"])
    assert [r["field"] for r in got["report"]] == ["decisive_refs"]


def test_3_V12_a_hypothesis_of_another_kind_is_not_the_top(c):
    c.propose_both()
    assert c.writer._is_top(c.w.case, c.hyp(), {"hypothesis_kind": "typology", "id": "ponzi"})
    assert not c.writer._is_top(c.w.case, c.hyp(), {"hypothesis_kind": "no_match", "id": "no_match"})
    assert not c.writer._is_top(c.w.case, "hyp:none", {"hypothesis_kind": "typology", "id": "ponzi"})


def test_3_V8_a_legitimate_hypothesis_of_the_system_does_not_count(c):
    c.turn("propose_hypothesis", kind="typology", typology_id="ponzi", claims=[c.claim(c.total // 2)])
    p = {"hypothesis_id": "hyp:c1:x", "case_id": c.w.case, "statement_template": "c1.top",
         "hypothesis_kind": "look_alike", "look_alike_id": "ponzi:hui"}
    c.led.append([Submission("HypothesisProposed", p, fmt_time(c.led.clock.now_us()), "inferred",
                             derived_from=[c.led.case_events(c.w.case)[0]["id"]])], Identity("system", "core", "core"),
                 {c.w.case: c.led.case_head(c.w.case)})
    c.submit()
    [r] = [e["payload"] for e in c.events("DossierReturned")]
    assert [f["check"] for f in r["failed_checks"]] == ["v8"]


def test_6_4_a_return_with_other_failures_is_not_one_of_the_free_ones(c, monkeypatch):
    c.turn("propose_hypothesis", kind="typology", typology_id="ponzi", claims=[c.claim(c.total // 2)])
    stale(c, monkeypatch)
    c.submit()                                                         # stale_data and v8: counts
    c.turn("propose_hypothesis", kind="novel_legit", explains=["ponzi:I1"], claims=[c.claim(c.total // 3)])
    for _ in range(c.writer.ck.stale_returns):
        assert c.submit().outcome == "returned"                        # the free ones
    assert c.submit().outcome == "ok"


def test_6_4_only_a_claim_that_went_stale_is_dropped_at_the_hand_in(c, monkeypatch):
    c.propose_both()
    assert c.submit().outcome == "ok"
    monkeypatch.setattr(c.writer.ck, "at_dossier", lambda case_id, claim, offset, ctx=None: Verdict(FALSE, "x"))
    assert c.writer.build(c.led.life(c.w.case), "not_run")["flags"] == []


def test_3_V12_a_top_hypothesis_that_is_not_the_top_is_replaced(c):
    c.propose_both()
    got = submit_direct(c, top_hypothesis=c.hyp("novel_legit"))
    [r] = got["report"]
    assert r == {"field": "top_hypothesis", "said": c.hyp("novel_legit"), "set": c.hyp()}


# ---------- the dossier (9 section 1, 4.Q12, I2) ----------

def to_c5(c, **params):
    c.propose_both()
    assert c.submit(**params).outcome == "ok"
    c.w.run.co.tick(c.w.case)
    assert c.status == "challenging"
    c.w.model = c.w.gate.model = Silent()
    c.w.rt.run(c.w.case, 10)
    c.w.run.co.tick(c.w.case)
    [d] = [e["payload"] for e in c.events("DossierSubmitted")]
    return d


def test_4_Q12_when_the_challenger_cannot_run_the_investigators_dossier_goes_in(c):
    d = to_c5(c, decisive_refs=["ponzi:I2"], confidence="1/2")
    assert d["produced_by"] == "agent" and d["challenge_status"] == "not_run"
    assert d["top_hypothesis"] == c.hyp()
    [rep] = [x for x in c.w.steps("validator_report") if x["step_id"] == d["validator_report"]]
    filled = c.writer.tb.decode(rep["input"])["filled_in"]
    assert rep["agent_id"] == "validator" and [x["field"] for x in filled] == ["confidence"]      # 3.T18
    assert [r["ref"] for r in d["decisive_refs"] if r["stance"] == "supports"] == ["I2"]     # 9 section 1.3
    assert d["confidence"] != "1/2" and d["confidence"] is not None                        # 3.V12: g's, not the agent's
    assert d["flags"] == [] and "fallback_reason" not in d
    assert [h["step"] for h in c.led.life(c.w.case).history][1:3] == ["I1", "C5"]


def test_9_1_3_picks_that_are_not_met_give_way_to_the_three_largest(c):
    d = to_c5(c, decisive_refs=["ponzi:I7"])
    assert [r["ref"] for r in d["decisive_refs"] if r["stance"] == "supports"] == ["I1", "I2", "I3"]


def test_I2_a_challenged_case_on_the_same_overrides_goes_in_on_its_submit(c):
    c.propose_both()
    c.submit()
    c.w.run.co.tick(c.w.case)
    assert c.status == "challenging"
    ret = {"case_id": c.w.case, "return_kind": "dossier", "phase": "challenging", "attempt": 1,
           "failed_checks": [{"check": "v4", "at": "x"}]}
    c.led.append([Submission("DossierReturned", ret, fmt_time(c.led.clock.now_us()), "observed")], VALIDATOR,
                 {c.w.case: c.led.case_head(c.w.case)})
    c.w.run.co.tick(c.w.case)
    life = c.led.life(c.w.case)
    assert life.status == "investigating" and life.counters["challenged"]
    assert c.submit().outcome == "ok"
    [d] = [e for e in c.events("DossierSubmitted")]
    assert d["actor"] == {"kind": "agent", "id": "agent:investigator"}
    assert d["payload"]["produced_by"] == "agent" and d["payload"]["challenge_status"] == "run"
    c.w.run.co.tick(c.w.case)
    steps = [h["step"] for h in c.led.life(c.w.case).history]
    assert steps[steps.index("C6"):steps.index("C6") + 2] == ["C6", "I2"]


def test_I2_not_on_the_first_submit():
    w = Case()
    w.propose_both()
    w.submit()
    assert not w.events("DossierSubmitted")


def test_C5_with_no_accepted_submit_the_systems_dossier_is_used(c):
    life = c.led.life(c.w.case)
    assert c.writer.accepted(c.w.case) is None
    with pytest.raises(RuntimeError):
        c.writer(life, "not_run")                                 # the fallback's own rule: no dossier to keep


def test_a_returned_submit_is_not_the_accepted_one(c):
    c.turn("propose_hypothesis", kind="typology", typology_id="ponzi", claims=[c.claim(c.total // 2)])
    c.submit()
    assert c.writer.accepted(c.w.case) is None
    c.turn("propose_hypothesis", kind="novel_legit", explains=["ponzi:I1"], claims=[c.claim(c.total // 2)])
    c.submit()
    assert c.writer.accepted(c.w.case)["step_id"] == c.w.steps("submit_dossier")[-1]["step_id"]


def test_3_T32_registry_of_takes_the_predicates_of_every_pack_loaded():
    tb = World().gate.tb
    reg = registry_of(tb)
    want = {name for run in tb.packs.values() for name in run.pack.predicates}
    assert want and want <= set(reg.specs)
