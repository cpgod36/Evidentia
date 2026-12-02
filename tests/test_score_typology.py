"""score_typology (part 3 section 2, part 5 section 1) and the pack version a case uses (6.Q13, 6.T27)."""

from fractions import Fraction

import pytest

from evidentia.canon import content_hash
from evidentia.cluster import ClusterService
from evidentia.detect import PackRun
from evidentia.ledger import Submission
from evidentia.network import recorded_clusters
from evidentia.packs import load_pack, payload, read_pack_file
from evidentia.scoring import indicator_rows, look_alike_rows
from evidentia.tools import Toolbox, ToolError, typology_versions

from .lifekit import Life
from .test_detect import CAO, PACK, POLICY, RUN
from .test_ponzi_predicates import ponzi
from .test_ponzi_rosca import ROOT, build, code

FULL = POLICY | {"ponzi.open_share_min": "0.2", "ponzi.imbalance_min": "0.2", "ponzi.productive_max": "0.05",
                 "ponzi.personal_min": "0.04", "ponzi.supplier_min": "0.3", "ponzi.margin_cover_min": "1",
                 "ponzi.group_max": "30", "ponzi.ties_min": "0.5", "ponzi.purpose_min": "0.6",
                 "ponzi.beneficiary_min": "0.7", "ponzi.linked_out_max": "0.05", "ring_cross_tol": "0.05",
                 "ring_balance_tol": "0.05", "ring_deficit_tol": "0.01", "ring_coverage_min": "0.8",
                 "ring_gate_periods": "2", "coverage_positive": "0.9"}


def policy(b, version, values):
    q = {"policy_version": version, "values": dict(values), "values_hash": content_hash(values),
         "change_kind": "neutral", "activated_by": ["u:cao"], "effective_from": b.now()}
    b.led.append([Submission("PolicyVersionActivated", q, b.now(), "attested")], CAO)


def publish(b, pack):
    b.led.append([Submission("TypologyPublished", payload(pack, "policy:1", ["u:cao"]), b.now(), "attested")], CAO)


def v2(i1_threshold="0.95"):
    d = read_pack_file((ROOT / "docs/dac-ta/goi-ponzi.yaml").read_text(encoding="utf-8"))
    d["version"] = 2
    d["indicators"]["I1"]["expr"] = f"ponzi:paid_by_others >= {i1_threshold}"
    return load_pack(d)


PACKS = {("ponzi", 1): RUN["ponzi@1"]}


def world(publish_pack=True, values=FULL, make=None, earlier=None):
    """A plain Ponzi, the policy, the pack published, the cluster resolved and a case opened on it."""
    r = build(make or (lambda r: ponzi(r)), opening=0)
    if earlier is not None:
        policy(r.b, "policy:0", earlier)
    policy(r.b, "policy:1", values)
    if publish_pack:
        publish(r.b, PACK)
    ClusterService(r.b.led).run([["party:boss"]], r.b.now())
    cid = next(iter(recorded_clusters(r.b.led, r.b.led.head()["ledger_offset"])))
    life = Life(bank=r.b, cluster=cid)
    return r, life, cid


def score(r, packs=PACKS, **params):
    tb = Toolbox(r.b.led, packs=packs)
    out = tb.call(agent_id="agent:inv", agent_version="v1", case_id="case:1", tool="score_typology",
                  params={"typology_id": "ponzi"} | params)
    return tb, out


def board(out):
    return {x["indicator_id"]: x for x in out["rows"]}


def look_alikes(tb):
    return {(x["look_alike_id"], x["test_id"]): x["state"] for x in tb.replay(tb.steps("case:1")[-1]).meta["look_alikes"]}


def test_score_typology_reads_every_indicator_of_a_plain_ponzi():
    r, _, _ = world()
    tb, out = score(r)
    b = board(out)
    assert sorted(b) == [f"ponzi:I{i}" for i in range(1, 9)]
    assert b["ponzi:I1"]["state"] == "met" and b["ponzi:I1"]["is_core"] and b["ponzi:I1"]["threshold"] == "0.6"
    assert b["ponzi:I6"]["state"] == "met" and not b["ponzi:I6"]["is_core"]
    assert b["ponzi:I3"]["state"] == "met" and b["ponzi:I3"]["value"] == "71/125" and b["ponzi:I3"]["threshold"] == "0.2"
    assert b["ponzi:I8"]["state"] == "failed"                                # inflow has not fallen off its peak
    la = look_alikes(tb)
    assert la[("quy_nhom", "q3")] == "failed" and la[("quy_nhom", "q5")] == "met"   # new people join; no one wins
    assert la[("quy_nhom", "all")] == "failed" and la[("goi_von", "all")] == "failed"
    assert {k for k in la if k[1] == "all"} == {(x, "all") for x in PACK.look_alikes}
    assert la[("quy_nhom", "q1")] == "met"                                   # count_distinct(unit): 20 ≤ 30
    assert len(b["ponzi:I5"]["value"]) == 10                                 # new_payer_series, one point a week
    assert tb.replay(tb.steps("case:1")[-1]).meta["age_periods"] == 10


def test_3_C1_replaying_the_step_gives_the_same_hash():
    r, _, _ = world()
    tb, out = score(r)
    step = tb.steps("case:1")[-1]
    assert tb.replay(step).rows and step["output_hash"] == out["output_hash"]


def test_3_2_the_agent_cannot_change_the_pack_parameters():
    r, _, _ = world()
    _, plain = score(r)
    _, tried = score(r, period=30, window={"from": "2026-01-01"}, others_share="0.1")
    assert tried["output_hash"] == plain["output_hash"]


def test_1_Q13_the_case_scores_with_the_policy_it_was_opened_under():
    r, _, _ = world(earlier=FULL | {"ponzi.others_share": "0.95"})
    policy(r.b, "policy:2", FULL | {"ponzi.others_share": "0.95"})
    _, out = score(r)
    assert board(out)["ponzi:I1"]["state"] == "met" and board(out)["ponzi:I1"]["threshold"] == "0.6"


def test_T27_a_pack_published_mid_case_applies_from_the_next_submission():
    r, life, _ = world()
    packs = PACKS | {("ponzi", 2): PackRun(v2(), code)}
    publish(r.b, v2())
    _, before = score(r, packs)
    assert board(before)["ponzi:I1"]["state"] == "met"                      # the dossier being drafted keeps v1
    assert typology_versions(Toolbox(r.b.led), "case:1", r.b.led.head()["ledger_offset"]) == {"ponzi": 1}
    life.submit()
    life.tick()
    life.challenge("pass")
    life.dossier()
    tb, after = score(r, packs)
    assert board(after)["ponzi:I1"]["state"] == "failed" and board(after)["ponzi:I1"]["threshold"] == "0.95"
    assert tb.replay(tb.steps("case:1")[-1]).meta["version"] == 2
    old = next(s for s in tb.steps("case:1") if s["step_id"] == before["step_id"])
    assert tb.replay(old).rows == [{k: v for k, v in x.items() if k != "handle"} for x in before["rows"]]


def test_score_typology_needs_a_published_pack_and_its_code():
    r, _, _ = world(publish_pack=False)
    _, out = score(r)
    assert out["status"] == "error" and out["error"] == "no_pack"
    r, _, _ = world()
    with pytest.raises(ToolError):                                           # the shelf lacks the file: infra
        score(r, packs={})


def test_score_typology_stays_on_the_case_cluster():
    r, _, _ = world()
    _, out = score(r, cluster="ent:other")
    assert out["status"] == "error" and out["error"] == "out_of_scope"


# ---------- the board from given values (scoring.py) ----------

V = code.Value
N = {"payees": 100, "periods": 100, "payouts": 100, "depositors": 100}


def rows_of(values, policy_values=FULL, pack=PACK):
    return {r["indicator_id"]: r for r in indicator_rows(pack, values, policy_values)}


def test_3_4_a_touchy_indicator_needs_the_policy_coverage():
    vals = {"ponzi:productive_share": V(Fraction(1, 100), N, Fraction(3, 4))}
    assert rows_of(vals)["ponzi:I4"]["state"] == "met"                       # coverage_min 0.7
    assert rows_of(vals, FULL | {"coverage_min": "0.8"})["ponzi:I4"]["state"] == "not_evaluable"


def test_the_coverage_column_is_the_lowest_over_the_leaves():
    series = [(k, k) for k in range(6)]
    vals = {"new_payer_series": V(series, N, Fraction(1, 2)), "ponzi:out_over_new_in": V(series, N, Fraction(9, 10))}
    assert rows_of(vals)["ponzi:I5"]["coverage"] == "1/2"


def test_the_value_column_follows_a_field():
    d = read_pack_file((ROOT / "docs/dac-ta/goi-ponzi.yaml").read_text(encoding="utf-8"))
    d["indicators"]["I3"]["expr"] = "ponzi:ring_gate.coverage >= 0.5"
    vals = {"ponzi:ring_gate": V({"coverage": Fraction(3, 5), "on": False}, N, Fraction(1))}
    assert rows_of(vals, pack=load_pack(d))["ponzi:I3"]["value"] == "3/5"


def _capital(cov):
    return {"ponzi:verified_activity": V(True, N, cov), "ponzi:supplier_over_customer": V(Fraction(1, 2), N, cov),
            "ponzi:margin_cover": V(Fraction(2), N, cov)}


def test_6_G9_a_look_alike_covering_a_core_indicator_needs_coverage_positive():
    def state(cov, policy_values=FULL, age=10):
        rows, _ = look_alike_rows(PACK, _capital(cov), policy_values, age)
        return {(x["look_alike_id"], x["test_id"]): x["state"] for x in rows}[("goi_von", "all")]
    assert state(Fraction(1)) == "met"
    assert state(Fraction(8, 10)) == "not_evaluable"                          # covers I1, I2: needs 90%
    assert state(Fraction(8, 10), FULL | {"coverage_positive": "0.75"}) == "met"
    assert state(Fraction(1), age=7) == "failed"                              # min_age_periods 8 (6.Q3)


def test_5_B6_a_failed_demote_test_sends_the_cluster_to_unclassified():
    vals = {"ponzi:linked_out_share": V(Fraction(1, 2), N, Fraction(1))}
    _, demote = look_alike_rows(PACK, vals, FULL, 10)
    assert demote == ["gay_quy"]
    vals = {"ponzi:linked_out_share": V(Fraction(0), N, Fraction(1))}
    assert look_alike_rows(PACK, vals, FULL, 10)[1] == []
