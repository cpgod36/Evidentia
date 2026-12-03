"""The challenger's mandatory test (part 5 section 7.1) and the status the core computes for each override of the
dossier (7.3), on the Ponzi case of test_submit; the worst staging itself on the small bank of casekit."""

from dataclasses import replace

import pytest

from evidentia import override as ov
from evidentia import submit as sm
from evidentia.checker import Checker, Verdict
from evidentia.claims import FALSE, TRUE, Context
from evidentia.decision import AMBIGUOUS, BLIND, FAILED_MANDATORY, NOT_RUN, STANDS, LookAlike
from evidentia.ledger import Submission
from evidentia.override import OverrideDesk
from evidentia.tools import Toolbox
from evidentia.verdict import situation

from .bank import SYS, Bank
from .casekit import call, claim, first_event, leaf, open_case
from .test_override import Counts, Ref, board, up_ready, via_runtime
from .test_submit import Case


@pytest.fixture
def c():
    return Case()


@pytest.fixture
def desk(c, monkeypatch):
    monkeypatch.setattr(ov, "counts", Counts())
    d = OverrideDesk(c.writer.ck, c.writer.fb.g, Ref())
    c.writer.desk = d
    return d


def down_flip(c, monkeypatch):
    """hui explains a met cell of the plain Ponzi; the indicator down flip passes step 1."""
    monkeypatch.setattr(ov, "counts", Counts({"P1": (0, 30), "P2": (0, 30), "L1_hui_thuong": (15, 30)}))
    met = [x for x in ("ponzi:I3", "ponzi:I4", "ponzi:I7") if board(c)[x] == "met"]
    c.turn("propose_hypothesis", kind="look_alike", look_alike_id="hui", claims=[c.claim(c.total // 3)])
    t = via_runtime(c, met[0], "down", hid=c.hyp("look_alike"))
    assert t.outcome == "ok"
    return met[0], t


def challenged(c, ids):
    c.turn("propose_hypothesis", kind="typology", typology_id="ponzi", claims=[c.claim(c.total // 2)])
    assert c.submit(override_ids=ids).outcome == "ok"
    c.w.run.co.tick(c.w.case)
    assert c.status == "challenging"
    return c.turn("challenge", role="challenger")


def challenge_of(c):
    return [e["payload"] for e in c.events("HypothesisChallenged")][-1]


def mandatory_steps(c):
    return {s["step_id"]: c.writer.tb.decode(s["input"]) for s in c.w.steps(sm.MANDATORY)}


def submitted(c):
    return [e["payload"] for e in c.events("DossierSubmitted")]


def row(d, x):
    return next(r for r in d["indicator_table"] if f"{r['typology_id']}:{r['indicator_id']}" == x)


# ---------- 7.1 (b) and 7.3 on the case ----------

def test_7_1_b_a_down_flip_on_a_plain_ponzi_fails_on_the_core_indicators_it_leaves(desk, c, monkeypatch):
    cell, t = down_flip(c, monkeypatch)
    challenged(c, [c.w.alias(t.step_id)])
    p = challenge_of(c)
    [v] = p["override_verdicts"]
    rec = mandatory_steps(c)[v["mandatory_test_ref"]]
    assert v["status"] == FAILED_MANDATORY and rec["result"] == "failed" and v["objection_refs"] == []
    assert cell not in rec["remaining"]                                          # the cell it passed 5.2.4 on
    assert rec["remaining"]["ponzi:I1"] == ["met", True]                         # a core indicator, still met
    assert rec["v0"] == [TRUE] and rec["shifted"] == [[TRUE, TRUE]]
    assert p["tests_run"] == [v["mandatory_test_ref"]] and p["verdict"] == "fail"
    assert not submitted(c)
    c.w.run.co.tick(c.w.case)
    assert c.status == "revising"                                                # a first fail goes to revising (C2)


def test_7_1_b_the_remaining_indicators_are_read_on_the_deterministic_board(desk, c, monkeypatch):
    """A look-alike that stands covers the two cores on the deterministic board: they are explained there, so (b)
    does not fail on them."""
    _, t = down_flip(c, monkeypatch)
    real = sm.situation

    def standing(tb, case_id, offset, g):
        sit = real(tb, case_id, offset, g)
        la = LookAlike("staged", "ponzi", frozenset({"ponzi:I1", "ponzi:I2"}))
        return replace(sit, look_alikes=sit.look_alikes | {"staged": la}, standing=sit.standing | {"staged"})
    monkeypatch.setattr(sm, "situation", standing)
    challenged(c, [c.w.alias(t.step_id)])
    [v] = challenge_of(c)["override_verdicts"]
    rec = mandatory_steps(c)[v["mandatory_test_ref"]]
    assert rec["remaining"]["ponzi:I1"] == ["explained", True] and rec["result"] != "failed"


@pytest.mark.parametrize("result,want,verdict,state", [
    ("pass", STANDS, "pass", "explained"),
    ("ambiguous", AMBIGUOUS, "unresolved", "explained"),
    ("blind", BLIND, "unresolved", "met"),
])
def test_7_3_7_4_the_core_computes_the_status_and_only_stands_or_ambiguous_down_flips_apply(
        desk, c, monkeypatch, result, want, verdict, state):
    cell, t = down_flip(c, monkeypatch)
    seen = []
    monkeypatch.setattr(sm, "mandatory", lambda v0, shifted, rem: seen.append((v0, shifted, rem)) or result)
    challenged(c, [c.w.alias(t.step_id)])
    p = challenge_of(c)
    assert [v["status"] for v in p["override_verdicts"]] == [want] and p["verdict"] == verdict
    [(v0, shifted, rem)] = seen
    assert v0 == [TRUE] and shifted == [[TRUE, TRUE]] and cell not in rem
    [d] = submitted(c)
    assert row(d, cell)["state"] == state


def test_7_3_a_claim_the_core_cannot_replay_leaves_the_test_not_run(desk, c, monkeypatch):
    cell, t = down_flip(c, monkeypatch)
    monkeypatch.setattr(c.writer.ck, "worst_staging", lambda *a, **k: Verdict(None, errors=["replay_mismatch"]))
    challenged(c, [c.w.alias(t.step_id)])
    p = challenge_of(c)
    assert [v["status"] for v in p["override_verdicts"]] == [NOT_RUN] and p["verdict"] == "unresolved"
    [d] = submitted(c)
    assert row(d, cell)["state"] == "met"                                        # 7.4: not applied


def test_7_1_an_up_flip_shows_the_look_alikes_that_explain_its_cell_and_is_not_held_back(desk, c, monkeypatch):
    cell = up_ready(c, desk, monkeypatch)
    t = via_runtime(c, cell)
    c.turn("propose_hypothesis", kind="novel_legit", explains=["ponzi:I1"], claims=[c.claim(c.total // 3)])
    monkeypatch.setattr(sm, "mandatory", lambda *a: pytest.fail("an up flip has no worst staging"))
    challenged(c, [c.w.alias(t.step_id)])
    p = challenge_of(c)
    [v] = p["override_verdicts"]
    rec = mandatory_steps(c)[v["mandatory_test_ref"]]
    sit = situation(c.writer.tb, c.w.case, c.led.head()["ledger_offset"], c.writer.fb.g)
    assert rec["look_alikes"] == {la.id: la.id in sit.standing for la in sit.look_alikes.values()
                                  if cell in la.explains}
    assert v["status"] == STANDS and p["verdict"] == "pass"
    [d] = submitted(c)
    assert row(d, cell)["state"] == "met"


# ---------- 7.1 (a): the worst staging, on a small bank ----------

def bank_case(extended=(), linked=(), outside=0, supplier=0, spend=0):
    """boss takes 500,000 a week from twelve payers. `extended` members get `outside` a week from people of their
    own and pay `spend` of it on to q2; boss pays `supplier` a week to each of `linked`, who shares a device with
    boss."""
    b = Bank()
    b.people("boss", *extended, *linked, *[f"p{i}" for i in range(12)], *[f"q{i}" for i in range(3)])
    for x in linked:
        b.device("dev:1", "boss", x)
    b.days(100)
    start = b.now()
    for _ in range(6):
        for i in range(12):
            b.pay(f"acc:p{i}", "acc:boss", 500_000)
        for x in extended:
            for i in range(2):
                b.pay(f"acc:q{i}", f"acc:{x}", outside)
            if spend:
                b.pay(f"acc:{x}", "acc:q2", spend)
        for x in linked:
            b.pay("acc:boss", f"acc:{x}", supplier)
        b.days(7)
    ms = [{"ref": "party:boss", "c": "0.95", "tier": "core", "basis_families": ["identity"]}]
    ms += [{"ref": f"party:{x}", "c": "0.7", "tier": "extended", "basis_families": ["identity"]} for x in extended]
    b.led.append([Submission("EntityResolved", {"resolved_entity_id": "ent:S", "version": 1, "members": ms,
                                                "confidence": "0.95"}, b.now(), "inferred", confidence="0.95",
                             derived_from=[first_event(b)])], SYS)
    open_case(b, "case:1", ["acc:boss", *[f"acc:{x}" for x in extended]], start, b.now())
    tb = Toolbox(b.led)
    return tb, Checker(tb)


def test_5_T19_a_claim_true_on_the_core_and_false_on_the_broad_cluster(monkeypatch):
    tb, ck = bank_case(extended=["ext"], outside=2_000_000)
    g = call(tb, "growth_curve")
    small = claim(leaf(g, "sum_amount", "<=", str(36_000_000), args={"column": "in"}))
    assert ck.check("case:1", small, Context(clearing=True)).state == TRUE                  # boss alone
    v = ck.worst_staging("case:1", small, Context(clearing=True), period_days=7)
    assert v.state == FALSE                                                               # boss and ext
    assert v.shifted == [FALSE, FALSE]                                     # the shifted windows: staged too
    assert sm.mandatory([v.state], [v.shifted], {}) == "failed"                           # -> failed_mandatory


def test_5_T20_a_supplier_linked_to_the_cluster_drops_out_of_the_worst_staging():
    tb, ck = bank_case(linked=["sup"], supplier=400_000)
    g = call(tb, "growth_curve")
    spent = claim(leaf(g, "sum_amount", ">=", str(6 * 400_000), args={"column": "out"}))
    assert ck.check("case:1", spent, Context(clearing=True)).state == TRUE
    assert ck.worst_staging("case:1", spent, Context(clearing=True), period_days=7).state == FALSE


def test_7_1_a_the_worst_staging_leaves_the_recorded_step_and_its_hash_alone():
    tb, ck = bank_case(extended=["ext"], linked=["sup"], outside=2_000_000, supplier=400_000)
    g = call(tb, "growth_curve")
    c = claim(leaf(g, "sum_amount", ">=", "1", args={"column": "in"}))
    ck.worst_staging("case:1", c, Context(clearing=True), period_days=7)
    assert tb._staging is False
    step = next(s for s in tb.steps("case:1") if s["step_id"] == g["step_id"])
    plain = tb.replay(step)                                                               # still the recorded hash
    staged = tb.replay(step, worst=True)                                                  # no hash to hold to
    assert sum(r["in"] for r in staged.rows) > sum(r["in"] for r in plain.rows)


def test_7_1_a_funded_by_under_the_worst_staging_traces_the_payouts_of_the_broad_cluster():
    tb, _ = bank_case(extended=["ext"], outside=2_000_000, spend=1_000_000)
    s = call(tb, "source_of_funds")
    kept = tb.led.db.execute("SELECT COUNT(*), MAX(version) FROM projections").fetchone()
    step = next(x for x in tb.steps("case:1") if x["step_id"] == s["step_id"])
    plain, staged = tb.replay(step), tb.replay(step, worst=True)
    assert "party:q2" not in {r["payee_unit"] for r in plain.rows}
    assert "party:q2" in {r["payee_unit"] for r in staged.rows}                         # ext's payouts too
    assert tb.led.db.execute("SELECT COUNT(*), MAX(version) FROM projections").fetchone() == kept


# ---------- 7.2: objections ----------

def objected(c, monkeypatch, table, amount=None, mandatory="pass", target=None):
    """A down flip past step 1 and a mandatory test that passes; then the challenger objects with one claim,
    measured on `table`."""
    cell, t = down_flip(c, monkeypatch)
    monkeypatch.setattr(sm, "mandatory", lambda *a: mandatory)
    counted = Counts(table)
    monkeypatch.setattr(ov, "counts", counted)
    c.turn("propose_hypothesis", kind="typology", typology_id="ponzi", claims=[c.claim(c.total // 2)])
    assert c.submit(override_ids=[c.w.alias(t.step_id)]).outcome == "ok"
    c.w.run.co.tick(c.w.case)
    o = {"override": target or c.w.alias(t.step_id), "claim": c.claim(amount or c.total // 4)}
    return cell, counted, c.turn("challenge", role="challenger", objections=[o])


REFUTES = {"L1_hui_thuong": (0, 30), "L6_startup": (0, 30), "P1": (20, 30), "P2": (0, 30)}


def test_7_2_a_valid_objection_refutes_the_down_flip(desk, c, monkeypatch):
    cell, counted, t = objected(c, monkeypatch, REFUTES)
    assert t.outcome == "ok"
    p = challenge_of(c)
    [v] = p["override_verdicts"]
    [obj] = p["objections"]
    assert v["status"] == "refuted" and v["objection_refs"] == [obj["id"]] and p["verdict"] == "fail"
    th = obj["claim"]["expr"]["threshold"]
    assert obj["kind"] == "claim" and isinstance(th, int) and c.total // 5 < th <= c.total // 4   # the real scale
    assert (["L1_hui_thuong", "L6_startup"], True) in counted.calls          # legitimate, where j is met
    assert (["P1", "P2"], False) in counted.calls                             # the types of m
    rec = mandatory_steps(c)[v["mandatory_test_ref"]]
    assert [x["valid"] for x in rec["objections"]] == [True] and rec["objections"][0]["cells"][cell]["ok"]


def test_5_T22_an_objection_that_replays_true_but_does_not_discriminate_has_no_effect(desk, c, monkeypatch):
    cell, _, t = objected(c, monkeypatch, {})
    assert t.outcome == "ok"
    p = challenge_of(c)
    [v] = p["override_verdicts"]
    assert v["status"] == STANDS and v["objection_refs"] == [] and len(p["objections"]) == 1
    [d] = submitted(c)
    assert row(d, cell)["state"] == "explained"


def test_5_T8_an_objection_true_on_every_hui_ring_does_not_refute_a_hui_down_flip(desk, c, monkeypatch):
    table = {"L1_hui_thuong": (30, 30), "L6_startup": (1, 30), "P1": (30, 30), "P2": (30, 30)}
    _, _, t = objected(c, monkeypatch, table)
    [v] = challenge_of(c)["override_verdicts"]
    assert t.outcome == "ok" and v["status"] == STANDS                       # measured per type: hui at 100%


def test_5_T21_an_objection_that_does_not_hold_is_refused_and_counts_against_the_challenger(desk, c, monkeypatch):
    _, _, t = objected(c, monkeypatch, REFUTES, amount=c.total * 2)
    assert t.outcome == "semantic" and t.code == "objection_false"
    assert not c.events("HypothesisChallenged") and c.status == "challenging"


def test_7_2_an_objection_names_a_down_flip_of_the_dossier(desk, c, monkeypatch):
    _, _, t = objected(c, monkeypatch, REFUTES, target="nothing")
    assert t.outcome == "semantic" and t.code == "objection_target"


def test_7_3_a_failed_mandatory_test_comes_before_a_refuting_objection(desk, c, monkeypatch):
    objected(c, monkeypatch, REFUTES, mandatory="failed")
    [v] = challenge_of(c)["override_verdicts"]
    assert v["status"] == FAILED_MANDATORY and v["objection_refs"]           # still shown


def test_7_2_an_objection_to_an_up_flip_is_not_taken(desk, c, monkeypatch):
    t = via_runtime(c, up_ready(c, desk, monkeypatch))
    c.turn("propose_hypothesis", kind="novel_legit", explains=["ponzi:I1"], claims=[c.claim(c.total // 3)])
    c.turn("propose_hypothesis", kind="typology", typology_id="ponzi", claims=[c.claim(c.total // 2)])
    assert c.submit(override_ids=[c.w.alias(t.step_id)]).outcome == "ok"
    c.w.run.co.tick(c.w.case)
    o = {"override": c.w.alias(t.step_id), "claim": c.claim(c.total // 4)}
    got = c.turn("challenge", role="challenger", objections=[o])
    assert got.outcome == "semantic" and got.code == "objection_target"


def test_7_2_the_same_objection_twice_is_one_objection(desk, c, monkeypatch):
    _, t = down_flip(c, monkeypatch)
    monkeypatch.setattr(sm, "mandatory", lambda *a: "pass")
    monkeypatch.setattr(ov, "counts", Counts(REFUTES))
    c.turn("propose_hypothesis", kind="typology", typology_id="ponzi", claims=[c.claim(c.total // 2)])
    assert c.submit(override_ids=[c.w.alias(t.step_id)]).outcome == "ok"
    c.w.run.co.tick(c.w.case)
    o = {"override": c.w.alias(t.step_id), "claim": c.claim(c.total // 4)}
    c.turn("challenge", role="challenger", objections=[o, dict(o)])
    p = challenge_of(c)
    [v] = p["override_verdicts"]
    assert len(p["objections"]) == 1 and len(v["objection_refs"]) == 1
    assert len(mandatory_steps(c)[v["mandatory_test_ref"]]["objections"]) == 1
