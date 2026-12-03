"""The C1+ package and the system's own dossier (part 4 section 5.3, part 9 sections 1.2–1.3, 10.T7)."""

import contextlib
import types
from fractions import Fraction

import pytest

from evidentia import fallback as fb
from evidentia import run_core as rc
from evidentia.canon import fmt_time
from evidentia.ledger import Identity, Submission, WriteRejected
from evidentia.packapi import View
from evidentia.rows import ratio_text
from evidentia.tools import Toolbox

from .test_ponzi_predicates import ponzi
from .test_ponzi_rosca import ROOT, build

SETUP = rc.load_setup([(ROOT / "docs/dac-ta/goi-ponzi.yaml", ROOT / "packs/ponzi/code.py")],
                      ROOT / "packs/ponzi/policy.yaml", ROOT / "packs/ponzi/g.yaml")
AGENT = Identity("agent", "agent:inv", "agent-runtime")


class World:
    """A plain Ponzi with the setup installed and a case opened on it by the triage agent."""

    def __init__(self):
        self.r = r = build(lambda r: ponzi(r), opening=0)
        rc.install(r.b.led, SETUP)
        self.run = rc.CoreRun(r.b.led, SETUP)
        self.run.detection.run(r.b.now(), seeds=[["party:boss"]])
        [self.case] = [c["case_id"] for c in self.run.day(self.now())["cases"]]

    @property
    def led(self):
        return self.r.b.led

    def now(self):
        return self.led.clock.now_us()

    def next_day(self):
        self.r.b.days(1)
        return self.run.day(self.now())

    def events(self, t):
        return [e for e in self.led.case_events(self.case) if e["type"] == t and e.get("payload")]

    def dossier(self):
        return self.events("DossierSubmitted")[-1]["payload"]

    def propose(self, **p):
        q = {"hypothesis_id": "hyp:agent", "case_id": self.case, "statement_template": "t1"} | p
        first = self.led.case_events(self.case)[0]["id"]
        self.led.append([Submission("HypothesisProposed", q, self.r.b.now(), "inferred", derived_from=[first])],
                        AGENT, {self.case: self.led.case_head(self.case)})


@pytest.fixture
def w():
    return World()


# ---------- 10.T7, 4 section 5.3: the case reaches people ----------

def test_T7_a_case_with_no_agent_work_reaches_people_with_the_C1_dossier(w):
    out = w.next_day()
    assert out["cases"][0]["status"] == "under_review" and out["blocked"] == {}
    d = w.dossier()
    assert d["produced_by"] == "rule_fallback" and d["fallback_reason"] == "budget"
    assert d["challenge_status"] == "not_run" and d["version"] == 1 and d["overrides"] == []
    assert d["c1_verdict"]["top"] == d["agent_verdict"]["top"] == {"hypothesis_kind": "typology", "id": "ponzi"}
    assert d["confidence"] == "0.943" and d["g_version"] == "g:minh-hoa:1"
    assert w.events("DossierSubmitted")[-1]["actor"]["kind"] == "system"


def test_4_5_3_the_core_proposes_C1s_top_as_system_with_no_statement(w):
    w.next_day()
    [h] = w.events("HypothesisProposed")
    p = h["payload"]
    assert h["actor"] == {"kind": "system", "id": "core"} and p["statement_template"] == fb.TEMPLATE
    assert "statement" not in p and p["hypothesis_kind"] == "typology" and p["typology_id"] == "ponzi"
    assert w.dossier()["top_hypothesis"] == p["hypothesis_id"]


def test_4_5_3_an_agent_hypothesis_that_is_C1s_top_is_used_and_none_is_added(w):
    w.propose(hypothesis_kind="typology", typology_id="ponzi")
    w.next_day()
    assert [h["payload"]["hypothesis_id"] for h in w.events("HypothesisProposed")] == ["hyp:agent"]
    assert w.dossier()["top_hypothesis"] == "hyp:agent"


def test_4_5_3_an_agent_hypothesis_of_another_kind_does_not_stand_for_C1(w):
    w.propose(hypothesis_kind="unclassified")
    w.next_day()
    ids = [h["payload"]["hypothesis_id"] for h in w.events("HypothesisProposed")]
    assert ids[0] == "hyp:agent" and len(ids) == 2 and w.dossier()["top_hypothesis"] == ids[1]


def test_3_C8_the_validator_runs_score_typology_at_no_cost_to_the_case(w):
    w.next_day()
    steps = [e["payload"] for e in w.events("AgentStepRecorded")]
    mine = [s for s in steps if s["agent_id"] == fb.VALIDATOR]
    assert [s["tool"] for s in mine] == ["score_typology"] and mine[0]["phase"] == "investigating"
    assert w.dossier()["validator_report"] == mine[0]["step_id"]
    assert w.events("AgentStepRecorded")[0]["actor"]["kind"] == "system"
    assert w.run.co.used(w.led.life(w.case), "investigator").tool_calls == 0


# ---------- 9 section 1.3: the front page with no agent to choose ----------

def test_9_1_3_the_three_met_indicators_with_the_largest_w_and_the_failed_ones(w):
    w.next_day()
    d = w.dossier()
    sup = [x["ref"] for x in d["decisive_refs"] if x["stance"] == "supports"]
    con = [x["ref"] for x in d["decisive_refs"] if x["stance"] == "contradicts"]
    assert sup == ["I1", "I2", "I3"]                                     # w 1.75, 1.75, 1.2; then 0.4s
    assert con == ["I7", "I8"] and d["top_contradictions"] == ["ponzi:I7", "ponzi:I8"]
    assert all(x["kind"] == "indicator" for x in d["decisive_refs"])
    assert d["suspicious_transfer_refs"] == []                           # no claim, so no leaves (9 section 1.4)


def test_9_1_3_amount_at_risk_is_the_packs_harm_of_the_case(w):
    w.next_day()
    tb = Toolbox(w.led, packs=SETUP.by_version())
    off = w.dossier()["dossier_offset"]
    h = SETUP.runs["ponzi@1"].code.harm(View(tb.network(tb.case(w.case, off), off)))
    assert w.dossier()["amount_at_risk"] == (h["E_victim"] or h["E_other"]) > 0


@pytest.mark.parametrize(("harm", "want"), [({"E_victim": 5, "E_other": 9}, 5), ({"E_victim": 0, "E_other": 9}, 9)])
def test_9_1_3_E_victim_first_E_other_when_there_is_none(w, monkeypatch, harm, want):
    monkeypatch.setattr(SETUP.runs["ponzi@1"].code, "harm", lambda view: harm)
    maker = w.run.co.dossier_maker.fb
    off = w.led.head()["ledger_offset"]
    assert maker._amounts(w.case, {"hypothesis_kind": "typology", "id": "ponzi"}, off)[0] == want
    assert maker._amounts(w.case, {"hypothesis_kind": "unclassified", "id": "unclassified"}, off)[0] == 0


def test_9_1_3_inflow_7d_counts_the_last_seven_days_less_circulating_money(w):
    w.r.b.people("fresh")
    w.r.b.days(1)
    w.r.b.pay("acc:fresh", "acc:boss", 7_000_000)                         # never got money from the cluster
    w.r.b.days(1)
    maker = w.run.co.dossier_maker.fb
    top = {"hypothesis_kind": "typology", "id": "ponzi"}
    off = w.led.head()["ledger_offset"]
    got = maker._amounts(w.case, top, off)[1]
    assert got >= 7_000_000
    w.r.b.pay("acc:v0", "acc:boss", 1_000_000)                            # v0 got money from boss before
    off = w.led.head()["ledger_offset"]
    assert got < maker._amounts(w.case, top, off)[1] < got + 1_000_000
    w.r.b.days(8)
    off = w.led.head()["ledger_offset"]
    assert maker._amounts(w.case, top, off)[1] == 0


def test_9_1_3_with_no_typology_on_top_there_is_no_front_page_choice(w):
    maker = w.run.co.dossier_maker.fb
    assert maker._decisive({"hypothesis_kind": "unclassified", "id": "unclassified"}, {}, None) == ([], [])


# ---------- the order of things (1.W12) ----------

def test_W12_the_C1_package_is_written_before_the_case_leaves_the_agent(w):
    w.next_day()
    types = [e["type"] for e in w.led.case_events(w.case)]
    left = types.index("CaseStatusChanged", types.index("CaseStatusChanged") + 1)   # investigating -> insufficient
    assert types.index("AgentStepRecorded") < left and types.index("HypothesisProposed") < left
    assert types.index("DossierSubmitted") > left


def test_the_coordinator_prepares_only_on_the_way_to_a_fallback_state(w):
    seen = []

    class Maker:
        def prepare(self, life):
            seen.append(life.status)

        def __call__(self, life, kind):
            raise AssertionError("not reached")
    w.run.co.dossier_maker = Maker()
    w.run.co.move(w.led.life(w.case), "I3")
    assert seen == ["investigating"]
    seen.clear()
    with pytest.raises(AssertionError):
        w.run.co.tick(w.case)                                            # S2 hands in: no prepare on the way
    assert seen == []


def test_prepare_does_nothing_outside_an_agents_state(w):
    life = w.led.life(w.case).clone()
    life.status = "under_review"
    before = w.led.head()["ledger_offset"]
    w.run.co.dossier_maker.fb.prepare(life)
    assert w.led.head()["ledger_offset"] == before


def test_without_the_C1_package_the_dossier_is_not_made(w):
    with pytest.raises(RuntimeError, match="not prepared"):
        w.run.co.dossier_maker.fb._validator_step(w.case)


# ---------- not_run (C5, 4.Q12) ----------

def test_Q12_not_run_hands_in_the_investigators_dossier_again(w):
    w.next_day()
    d = w.dossier()
    life = w.led.life(w.case)
    again = w.run.co.dossier_maker.fb(life, "not_run")
    assert again == d | {"version": d["version"] + 1, "challenge_status": "not_run"}


def test_Q12_not_run_needs_a_dossier(w):
    with pytest.raises(RuntimeError, match="investigator"):
        w.run.co.dossier_maker.fb(w.led.life(w.case), "not_run")


# ---------- 1.W11: what the system may propose ----------

@pytest.mark.parametrize("bad", [{"statement_template": "t1"}, {"statement": "it is a ponzi"}])
def test_W11_the_system_proposes_only_c1_top_with_no_statement(w, bad):
    q = {"hypothesis_id": "hyp:x", "case_id": w.case, "statement_template": fb.TEMPLATE,
         "hypothesis_kind": "unclassified"} | bad
    first = w.led.case_events(w.case)[0]["id"]
    with pytest.raises(WriteRejected) as e:
        w.led.append([Submission("HypothesisProposed", q, fmt_time(w.now()), "inferred", derived_from=[first])],
                     fb.CORE, {w.case: w.led.case_head(w.case)})
    assert e.value.code == "W11"


# ---------- which hypothesis stands for C1+ ----------

def test_4_5_3_matching_takes_the_same_kind_only(w):
    w.propose(hypothesis_kind="typology", typology_id="ponzi")
    maker = w.run.co.dossier_maker.fb
    assert maker._matching(w.case, {"hypothesis_kind": "typology", "id": "ponzi"}) == "hyp:agent"
    assert maker._matching(w.case, {"hypothesis_kind": "no_match", "id": "no_match"}) is None


def test_4_5_3_matching_takes_the_same_typology_only(w):
    w.propose(hypothesis_kind="typology", typology_id="ponzi")
    assert w.run.co.dossier_maker.fb._matching(w.case, {"hypothesis_kind": "typology", "id": "hui"}) is None


def test_4_5_3_matching_takes_the_latest_hypothesis(w):
    w.propose(hypothesis_kind="typology", typology_id="ponzi")
    w.propose(hypothesis_id="hyp:agent2", hypothesis_kind="typology", typology_id="ponzi")
    assert w.run.co.dossier_maker.fb._matching(w.case, {"hypothesis_kind": "typology", "id": "ponzi"}) == "hyp:agent2"


def test_4_5_3_in_challenging_the_core_proposes_nothing(w):
    life = w.led.life(w.case).clone()
    life.status = "challenging"
    w.run.co.dossier_maker.fb.prepare(life)
    assert w.events("HypothesisProposed") == [] and len(w.events("AgentStepRecorded")) == 1


def test_4_5_3_from_challenging_the_dossier_keeps_the_investigators_hypothesis(w, monkeypatch):
    w.next_day()
    maker = w.run.co.dossier_maker.fb
    monkeypatch.setattr(maker, "_last_dossier", lambda case_id: {"version": 1, "top_hypothesis": "hyp:inv"})
    monkeypatch.setattr(maker, "_matching", lambda case_id, top: None)
    life = w.led.life(w.case).clone()
    life.history = [{"from": "challenging", "reason": "budget"}]
    assert maker._c1(life, "budget")["top_hypothesis"] == "hyp:inv"
    life.history = [{"from": "investigating", "reason": "budget"}]
    with pytest.raises(RuntimeError, match="not proposed"):
        maker._c1(life, "budget")


def test_3_C8_the_dossier_cites_the_latest_validator_report(w):
    maker = w.run.co.dossier_maker.fb
    maker.prepare(w.led.life(w.case))
    maker.prepare(w.led.life(w.case))
    steps = [e["payload"]["step_id"] for e in w.events("AgentStepRecorded")]
    assert len(steps) == 2 and maker._validator_step(w.case) == steps[-1]


def test_Q12_not_run_sets_the_challenge_status(w, monkeypatch):
    maker = w.run.co.dossier_maker.fb
    monkeypatch.setattr(maker, "_last_dossier", lambda case_id: {"version": 2, "challenge_status": "run"})
    assert maker(w.led.life(w.case), "not_run") == {"version": 3, "challenge_status": "not_run"}


def test_9_1_3_supports_are_ordered_by_w_not_by_place(w):
    maker = w.run.co.dossier_maker.fb
    off = w.led.head()["ledger_offset"]
    sit = fb.situation(maker.tb, w.case, off, maker.g)
    board = {f"ponzi:I{i}": "met" if i in (4, 5, 6, 7) else "failed" for i in range(1, 9)}   # I6: w 0.3, rest 0.4
    sup, _ = maker._decisive({"hypothesis_kind": "typology", "id": "ponzi"}, board, sit)
    assert [x["ref"] for x in sup if x["stance"] == "supports"] == ["I4", "I5", "I7"]


def test_3_4_2_a_leaf_with_no_coverage_saw_everything(w, monkeypatch):
    board = types.SimpleNamespace(rows=[{"indicator_id": "ponzi:I1", "coverage": None},
                                        {"indicator_id": "ponzi:I2", "coverage": "1/2"}])
    monkeypatch.setattr(fb, "boards", lambda tb, case_id, offset: [board])
    rows = w.run.co.dossier_maker.fb._rows(w.case, 0)
    assert [r["coverage"] for r in rows] == ["1", "0.5"]                         # a decimal, as the catalogue writes it


def test_the_coordinator_does_not_prepare_on_a_move_that_stays_with_an_agent(w):
    seen = []

    class Maker:
        def prepare(self, life):
            seen.append(life.status)
    w.run.co.dossier_maker = Maker()
    with contextlib.suppress(Exception):
        w.run.co.move(w.led.life(w.case), "I1")                          # investigating -> challenging
    assert seen == []


# ---------- coverage goes into the ledger as a decimal (catalogue: IndicatorRow.coverage is a ratio) ----------

def test_a_partial_coverage_from_score_typology_is_written_as_a_decimal(w, monkeypatch):
    """Found on a generated world: score_typology gives coverage as "n/d" and the write layer refused the dossier."""
    real = fb.boards

    def partial(*a, **k):
        out = real(*a, **k)
        for bd in out:
            for r in bd.rows:
                r["coverage"] = "2/3"
        return out
    monkeypatch.setattr(fb, "boards", partial)
    out = w.next_day()
    assert out["cases"][0]["status"] == "under_review"
    assert {r["coverage"] for r in w.dossier()["indicator_table"]} == {"0.666"}


@pytest.mark.parametrize(("v", "want"), [(Fraction(2, 3), "0.666"), (Fraction(1), "1"), (Fraction(0), "0"),
                                         (Fraction(1, 2), "0.5"), (Fraction(999, 1000), "0.999"),
                                         (Fraction(9999, 10000), "0.999"), (Fraction(1, 1000), "0.001")])
def test_ratio_text_cuts_down_to_three_places(v, want):
    assert ratio_text(v) == want
