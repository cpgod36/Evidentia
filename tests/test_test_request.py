"""The challenger's test request (part 5 section 7.2): an objection measured as the claim "indicator j is met with
these params", on the Ponzi case of test_submit and the down flip of test_mandatory; and the "j is met there" filter
of the discrimination measure, which every objection and every down flip uses (6.3)."""

from types import SimpleNamespace

import pytest

from evidentia import discrimination as ds
from evidentia import override as ov
from evidentia import submit as sm
from evidentia import tools as tl
from evidentia.claims import FALSE, NE, TRUE
from evidentia.decision import STANDS
from evidentia.override import OverrideDesk
from evidentia.tools import Toolbox, ToolError, indicator_state

from .test_mandatory import challenge_of, down_flip, mandatory_steps
from .test_override import Counts, Ref, raw, via_runtime
from .test_submit import Case

REFUTES = {"L1_hui_thuong": (0, 30), "L6_startup": (0, 30), "P1": (20, 30), "P2": (0, 30)}
TOOL = {"ponzi:I3": "counterparty_net_position", "ponzi:I4": "trace_funds"}


@pytest.fixture
def c():
    return Case()


@pytest.fixture
def desk(c, monkeypatch):
    monkeypatch.setattr(ov, "counts", Counts())
    d = OverrideDesk(c.writer.ck, c.writer.fb.g, Ref())
    c.writer.desk = d
    return d


class Tally:
    """Stands in for discrimination.tally: (true, evaluable) per type from `table`, and every call kept."""

    def __init__(self, table=None):
        self.table, self.calls = table or {}, []

    def __call__(self, state, clusters, age, keep=None):
        self.calls.append((sorted(clusters), keep is not None))
        return {t: self.table.get(t, (0, 0)) for t in clusters}


def ready(c, monkeypatch):
    """A down flip past step 1 whose mandatory test passes, in a dossier the challenger now holds."""
    cell, t = down_flip(c, monkeypatch)
    monkeypatch.setattr(sm, "mandatory", lambda *a: "pass")
    c.turn("propose_hypothesis", kind="typology", typology_id="ponzi", claims=[c.claim(c.total // 2)])
    assert c.submit(override_ids=[c.w.alias(t.step_id)]).outcome == "ok"
    c.w.run.co.tick(c.w.case)
    return cell, c.w.alias(t.step_id)


def request(cell, **over):
    tool = TOOL[cell]
    params = {"period": "30"} if tool != "trace_funds" else {"max_hops": "2"}
    return {"target_kind": "typology", "target_id": "ponzi", "tool": tool, "params": params} | over


def objected(c, monkeypatch, table, **over):
    cell, target = ready(c, monkeypatch)
    tallied = Tally(table)
    monkeypatch.setattr(ov, "tally", tallied)
    tr = request(cell, **over)
    return cell, tr, tallied, c.turn("challenge", role="challenger", objections=[{"override": target,
                                                                                 "test_request": tr}])


# ---------- 7.2: a test request is an objection ----------

def test_7_2_a_test_request_that_holds_and_discriminates_the_other_way_refutes_the_down_flip(desk, c, monkeypatch):
    cell, tr, tallied, t = objected(c, monkeypatch, REFUTES)
    assert t.outcome == "ok"
    p = challenge_of(c)
    [v] = p["override_verdicts"]
    [obj] = p["objections"]
    assert obj["kind"] == "test_request" and obj["test_request"] == tr and "claim" not in obj
    assert v["status"] == "refuted" and v["objection_refs"] == [obj["id"]] and p["verdict"] == "fail"
    assert (["L1_hui_thuong", "L6_startup"], True) in tallied.calls        # legitimate, where j is met
    assert (["P1", "P2"], False) in tallied.calls                           # the suspicious types
    rec = mandatory_steps(c)[v["mandatory_test_ref"]]
    [x] = rec["objections"]
    assert x["valid"] and x["cells"][cell]["ok"] and x["knobs"] == {"period": 30}


def test_5_T22_a_test_request_that_holds_but_does_not_discriminate_has_no_effect(desk, c, monkeypatch):
    _, _, _, t = objected(c, monkeypatch, {})
    assert t.outcome == "ok"
    p = challenge_of(c)
    [v] = p["override_verdicts"]
    assert v["status"] == STANDS and v["objection_refs"] == [] and len(p["objections"]) == 1


def test_5_T21_a_test_request_that_does_not_hold_on_the_case_is_refused(desk, c, monkeypatch):
    seen = []

    def state(tb, case_id, offset, tid, j, knobs):
        seen.append((offset, j, knobs))
        return "failed"
    monkeypatch.setattr(ov, "indicator_state", state)
    cell, _, _, t = objected(c, monkeypatch, REFUTES)
    assert (t.outcome, t.code) == ("semantic", "objection_false")
    assert not c.events("HypothesisChallenged") and c.status == "challenging"
    assert [(j, k) for _, j, k in seen] == [(cell, {"period": 30})]


@pytest.mark.parametrize("over,code", [
    ({"target_kind": "look_alike", "target_id": "hui"}, "objection_kind"),
    ({"target_id": "other"}, "objection_target"),                          # not the typology of the flipped cell
    ({"tool": "growth_curve", "params": {"period": "30"}}, "objection_target"),   # not a tool j rests on
    ({"params": {}}, "objection_schema"),
    ({"params": {"window": "30"}}, "objection_schema"),
    ({"params": {"max_hops": "2"}}, "objection_schema"),                  # not a param of that tool
    ({"params": {"period": "7.5"}}, "objection_schema"),
    ({"params": {"period": "0"}}, "objection_schema"),
    ({"params": {"period": "401"}}, "objection_schema"),                  # past window_max_days
    ({"params": {"period": "x"}}, "objection_schema"),
])
def test_7_2_a_test_request_off_its_indicator_is_refused(desk, c, monkeypatch, over, code):
    _, _, _, t = objected(c, monkeypatch, REFUTES, **over)
    assert (t.outcome, t.code) == ("semantic", code)
    assert not c.events("HypothesisChallenged")


@pytest.mark.parametrize("obj", [
    {"test_request": {"target_kind": "typology", "target_id": "ponzi", "tool": "x"}},
    {"test_request": {"target_kind": "typology", "target_id": "ponzi", "tool": "x", "params": {"period": 30}}},
    {"test_request": {"target_kind": "typology", "target_id": "ponzi", "tool": "x", "params": []}},
    {"test_request": {"target_kind": 1, "target_id": "ponzi", "tool": "x", "params": {}}},
    {"test_request": "x"},
    {"claim": {}, "test_request": {"target_kind": "typology", "target_id": "ponzi", "tool": "x", "params": {}}},
])
def test_7_2_an_objection_is_a_claim_or_a_test_request_of_its_shape(desk, c, monkeypatch, obj):
    _, target = ready(c, monkeypatch)
    t = c.turn("challenge", role="challenger", objections=[{"override": target} | obj])
    assert (t.outcome, t.code) == ("semantic", "schema")


def test_7_2_the_same_test_request_twice_is_one_objection(desk, c, monkeypatch):
    cell, target = ready(c, monkeypatch)
    monkeypatch.setattr(ov, "tally", Tally(REFUTES))
    o = {"override": target, "test_request": request(cell)}
    c.turn("challenge", role="challenger", objections=[o, {"override": target, "test_request": request(cell)}])
    p = challenge_of(c)
    [v] = p["override_verdicts"]
    assert len(p["objections"]) == 1 and len(v["objection_refs"]) == 1


# ---------- what is measured ----------

@pytest.mark.parametrize("knobs", [{"period": 30}, {"max_hops": 2}, {}])
def test_7_2_the_params_reach_the_network_the_pack_measures(c, monkeypatch, knobs):
    real, got = tl.Network, []

    def network(w, members, clusters, p, **kw):
        got.append((p.period_days, p.k_hops))
        return real(w, members, clusters, p, **kw)
    monkeypatch.setattr(tl, "Network", network)
    tb = c.writer.tb
    std = (tb.s.params.period_days, tb.s.params.k_hops)
    assert indicator_state(tb, c.w.case, c.led.head()["ledger_offset"], "ponzi", "ponzi:I3", knobs) == "met"
    assert got[0] == (knobs.get("period", std[0]), knobs.get("max_hops", std[1]))   # the network the pack measures


def test_3_2_score_typology_as_a_tool_stays_at_the_standard_params(c, monkeypatch):
    real, got = Toolbox.network, []

    def network(self, case, offset, period=None, hops=None):
        got.append((period, hops))
        return real(self, case, offset, period=period, hops=hops)
    monkeypatch.setattr(Toolbox, "network", network)
    t = c.turn("score_typology", typology_id="ponzi", period=30)
    assert t.outcome == "ok" and got and all(p != 30 for p, _ in got)          # the agent cannot move it


@pytest.mark.parametrize("state,want", [("met", TRUE), ("failed", FALSE), ("not_evaluable", NE), (None, NE)])
def test_7_2_a_test_request_reads_met_as_true(monkeypatch, state, want):
    monkeypatch.setattr(ds, "indicator_state", lambda *a: state)
    monkeypatch.setattr(ds, "Toolbox", lambda led, packs=None: None)
    assert ds.indicator_at({}, "t", "t:I1", {"period": 7})(SimpleNamespace(led=None, case_id="c"), 0) == want


def test_6_3_the_filter_where_j_is_met_finds_the_cell_on_a_cluster_where_it_is_met(c):
    off = c.led.head()["ledger_offset"]
    here = SimpleNamespace(led=c.led, case_id=c.w.case)
    assert ds.indicator_met(c.writer.tb.packs, "ponzi", "ponzi:I3")(here, off)
    assert not ds.indicator_met(c.writer.tb.packs, "ponzi", "ponzi:I7")(here, off)       # failed there


class Keeps(Counts):
    """Counts that also keep every `keep` filter they were given."""

    def __init__(self, table=None):
        super().__init__(table)
        self.keeps = []

    def __call__(self, tpl, clusters, age, reg, period, policy=None, keep=None, packs=None):
        if keep is not None:
            self.keeps.append(keep)
        return super().__call__(tpl, clusters, age, reg, period, policy, keep, packs)


def test_6_3_a_down_flip_and_a_claim_objection_keep_the_clusters_where_the_flipped_cell_is_met(desk, c, monkeypatch):
    """The filter is built from the whole cell id: built from the bare indicator id it matched no row, and the
    opposite side was always empty, so no down flip passed step 1 and no objection refuted on a real reference set."""
    k = Keeps({"P1": (0, 30), "P2": (0, 30), "L1_hui_thuong": (15, 30)})
    monkeypatch.setattr(ov, "counts", k)
    cell = "ponzi:I3"
    c.turn("propose_hypothesis", kind="look_alike", look_alike_id="hui", claims=[c.claim(c.total // 3)])
    assert via_runtime(c, cell, "down", hid=c.hyp("look_alike")).outcome == "ok"
    here = SimpleNamespace(led=c.led, case_id=c.w.case)
    off = c.led.head()["ledger_offset"]
    assert k.keeps and all(keep(here, off) for keep in k.keeps)                 # step 1 (6.3)
    n = len(k.keeps)
    c.writer.desk.refutes(c.w.case, raw(c, c.total // 4), [cell])
    assert len(k.keeps) == n + 1 and k.keeps[-1](here, off)                     # an objection (7.2)


# ---------- the core writes the visit (the key of HypothesisChallenged) ----------

def test_1_W5_the_core_challenges_the_same_hypothesis_again_after_more_was_requested(c):
    from evidentia.canon import fmt_time
    from evidentia.ledger import Submission

    from .bank import CAT, SYS
    from .lifekit import human
    from .support import minimal_payload

    def put(name, over, who, a):
        p = {k: v for k, v in (minimal_payload(CAT.events[name]) | over).items() if v is not None}
        c.led.append([Submission(name, p, fmt_time(c.led.clock.now_us()), a)], who,
                     {c.w.case: c.led.case_head(c.w.case)})

    c.propose_both()
    assert c.submit().outcome == "ok"
    c.w.run.co.tick(c.w.case)
    assert c.turn("challenge", role="challenger").outcome == "ok"
    c.w.run.co.tick(c.w.case)
    life = c.led.life(c.w.case)
    assert life.status == "under_review"
    [u] = sorted(life.assignees)
    d, v = life.dossier
    dossier_event = next(e["id"] for e in c.events("DossierSubmitted") if e["payload"]["dossier_id"] == d)
    put("RecordAccessed", {"case_id": c.w.case, "reader": u, "refs": [dossier_event], "purpose": "review",
                           "queue_ref": None}, SYS, "observed")
    put("DossierReviewed", {"dossier_id": d, "version": v, "outcome": "more_requested",
                            "reason_codes": ["r:read"]}, human(u), "attested")
    later = fmt_time(c.led.clock.now_us() + 3_600_000_000)
    put("CaseBudgetGranted", {"case_id": c.w.case, "granted_by": u, "round": 1,
                              "budget_delta": {"tool_calls": 10, "tokens": 1000, "deadline": later}}, human(u),
        "attested")
    c.w.run.co.tick(c.w.case)
    assert c.status == "investigating"
    assert c.submit().outcome == "ok"                                    # the same typology hypothesis
    c.w.run.co.tick(c.w.case)
    assert c.turn("challenge", role="challenger").outcome == "ok"
    got = [(e["payload"]["hypothesis_id"], e["payload"]["visit"], e["payload"]["round"])
           for e in c.events("HypothesisChallenged")]
    assert len(got) == 2 and got[0][0] == got[1][0] and [g[1:] for g in got] == [(0, 1), (1, 1)]


def test_7_2_only_the_cells_of_the_named_typology_are_measured(desk, c):
    off = c.led.head()["ledger_offset"]
    tr = {"target_kind": "typology", "target_id": "ponzi", "tool": "counterparty_net_position",
          "params": {"period": "30"}}
    with pytest.raises(ToolError) as e:
        desk.test_request(c.w.case, off, tr, ["other:I3"])
    assert e.value.code == "objection_target"


def test_7_2_the_period_of_a_test_request_is_the_period_the_pack_is_scored_on(c):
    from evidentia.tools import _score_typology
    tb = c.writer.tb
    off = c.led.head()["ledger_offset"]

    def values(knobs):
        rows = _score_typology(tb, tb.case(c.w.case, off), {"typology_id": "ponzi"}, off, knobs)[0]
        return {r["indicator_id"]: r["value"] for r in rows}
    assert values({"period": 30})["ponzi:I5"] != values({})["ponzi:I5"]            # the pack's own period is 7
