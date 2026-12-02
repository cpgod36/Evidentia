"""Part 12 section 3: leave one account out (12.B1-B8, 12.T7-T11) and its route (section 5.2)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from evidentia import dossier as ds
from evidentia import whatif as wi
from evidentia.api import Trial, create_app
from evidentia.cluster import ClusterService
from evidentia.ledger import Submission, WriteRejected
from evidentia.network import recorded_clusters
from evidentia.tools import Toolbox
from evidentia.whatif import WhatIfRefused, core_accounts, what_if

from .bank import SYS
from .casekit import first_event
from .lifekit import AGENT, Life
from .test_ponzi_rosca import build
from .test_score_typology import FULL, PACK, PACKS, policy, publish

S = 1_000_000
TYP = {"top": {"hypothesis_kind": "typology", "id": "ponzi"}, "ranking": ["ponzi"]}
CORE = ["acc:boss", "acc:deputy"]


def scheme(r, deputy=True):
    """Four new investors a week pay `boss`; from two weeks on, `boss` hands `deputy` the interest and `deputy`
    alone pays every investor 12% a week. Without `deputy`, nobody ever pays an investor."""
    r.at(0, lambda: r.who("deputy"))
    joined: list[tuple[str, int]] = []
    for k in range(10):
        new = [f"v{len(joined) + i}" for i in range(4)]
        joined += [(u, k) for u in new]

        def go(new=new):
            for u in new:
                r.who(u)
                r.b.pay(f"acc:{u}", "acc:boss", 10 * S)
        r.at(k, go)
        due = [u for u, j in joined if k >= j + 2]
        if due and deputy:
            r.at(k, lambda due=due: r.b.pay("acc:boss", "acc:deputy", len(due) * S * 12 // 10))
            for u in due:
                r.at(k, lambda u=u: r.b.pay("acc:deputy", f"acc:{u}", S * 12 // 10))


class Pyramid:
    """The scheme, its cluster {boss, deputy}, the pack and policy published, and a case on both accounts."""

    def __init__(self, deputy=True, dossier=True, decisive=("ponzi:I1", "ponzi:I5"), c1=TYP, agent=TYP, claims=(),
                 extended=()):
        r = build(lambda r: scheme(r, deputy), opening=0)
        self.b = r.b
        policy(r.b, "policy:1", FULL)
        publish(r.b, PACK)
        ClusterService(r.b.led).run([["party:boss", "party:deputy"]], r.b.now())
        cid, c = next(iter(recorded_clusters(r.b.led, r.b.led.head()["ledger_offset"]).items()))
        if extended:                                                      # a later version with outer members
            ms = [{"ref": ref, "c": conf, "tier": tier, "basis_families": ["identity"]} for ref, conf, tier in c.members]
            ms += [{"ref": f"party:{x}", "c": "0.6", "tier": "extended", "basis_families": ["identity"]} for x in extended]
            r.b.led.append([Submission("EntityResolved", {"resolved_entity_id": cid, "version": 2, "members": ms,
                                                          "confidence": "0.9"}, r.b.now(), "inferred", confidence="0.9",
                                       derived_from=[first_event(r.b)])], SYS)
        self.life = Life(bank=r.b, cluster=cid, scope=CORE + [f"acc:{x}" for x in extended])
        self.tb = Toolbox(r.b.led, packs=PACKS)
        if dossier:
            life = self.life
            life.hypothesis(new=True)
            life.submit()
            life.tick()
            life.challenge("pass")
            self.offset = r.b.led.head()["ledger_offset"]
            refs = [{"ref": x, "kind": k, "stance": "supports", "state": "met"}
                    for k, xs in (("indicator", decisive), ("claim", claims)) for x in xs]
            life.put("DossierSubmitted", life.dossier_payload(1) | {
                "dossier_offset": self.offset, "agent_verdict": agent, "c1_verdict": c1,
                "typology_versions": {"ponzi": 1}, "decisive_refs": refs}, AGENT)
            life.tick()
            assert life.status == "under_review"

    @property
    def led(self):
        return self.b.led

    def events(self) -> list[dict]:
        return self.led.scan(1, self.led.head()["ledger_offset"])

    def board(self) -> list[dict]:
        off = self.led.head()["ledger_offset"]
        return self.tb._t_score_typology(self.tb.case("case:1", off), {"typology_id": "ponzi"}, off)[0]


@pytest.fixture(scope="module")
def without_deputy() -> list[dict]:
    """The board of the same scheme built with no transfer of `deputy` at all: what 12.B2 must read."""
    return Pyramid(deputy=False, dossier=False).board()


def by_id(out: dict) -> dict[str, dict]:
    return {x["indicator_id"]: x for x in out["indicators"]}


# ---------- 12.B1, 12.T10: core members only, one at a time ----------

def test_B1_every_core_member_may_be_dropped_one_at_a_time():
    p = Pyramid()
    assert core_accounts(p.tb, "case:1", p.offset) == CORE
    for acc in CORE:
        assert what_if(p.tb, "case:1", acc, "u:1")["account"] == acc


@pytest.mark.parametrize("account", ["acc:v0", "acc:v39", "acc:nobody", "party:deputy"])
def test_T10_a_depositor_or_anything_but_a_core_account_is_refused_and_nothing_written(account):
    p = Pyramid()
    before = len(p.events())
    with pytest.raises(WhatIfRefused) as e:
        what_if(p.tb, "case:1", account, "u:1")
    assert e.value.code == "not_core_member"
    assert len(p.events()) == before


def test_B1_an_extended_member_in_the_case_scope_is_not_a_core_member():
    p = Pyramid(extended=("v0",))
    off = p.led.head()["ledger_offset"]
    assert "acc:v0" in p.tb.case("case:1", off).accounts
    assert p.tb.network(p.tb.case("case:1", off), off).tier["acc:v0"] == "extended"
    assert core_accounts(p.tb, "case:1", p.offset) == CORE
    with pytest.raises(WhatIfRefused):
        what_if(p.tb, "case:1", "acc:v0", "u:1")


def test_a_case_without_a_dossier_is_refused():
    p = Pyramid(dossier=False)
    with pytest.raises(WhatIfRefused) as e:
        what_if(p.tb, "case:1", "acc:deputy", "u:1")
    assert e.value.code == "no_dossier"


def test_a_dossier_whose_verdicts_name_no_pack_is_refused():
    other = {"top": {"hypothesis_kind": "unclassified", "id": "unclassified"}, "ranking": []}
    p = Pyramid(c1=other, agent=other)
    with pytest.raises(WhatIfRefused) as e:
        what_if(p.tb, "case:1", "acc:deputy", "u:1")
    assert e.value.code == "no_pack"


# ---------- 12.B2, 12.T7: the same score_typology, as if the account had never moved money ----------

def test_T7_dropping_the_deputy_reads_as_the_same_scheme_built_without_the_deputy(without_deputy):
    """The oracle is not the drop: it is a second ledger where `deputy` never paid nor was paid."""
    got = by_id(what_if(Pyramid().tb, "case:1", "acc:deputy", "u:1"))
    want = {r["indicator_id"]: {k: r[k] for k in ("state", "value", "threshold", "coverage")} for r in without_deputy}
    assert {i: x["after"] for i, x in got.items()} == want


def test_B2_before_is_the_board_the_dossier_was_built_on():
    p = Pyramid()
    want = {r["indicator_id"]: {k: r[k] for k in ("state", "value", "threshold", "coverage")}
            for r in p.tb._t_score_typology(p.tb.case("case:1", p.offset), {"typology_id": "ponzi"}, p.offset)[0]}
    assert {i: x["before"] for i, x in by_id(what_if(p.tb, "case:1", "acc:boss", "u:1")).items()} == want


def test_B2_the_agent_pack_first_then_another_pack_of_c1_once():
    def v(kind, id_):
        return {"top": {"hypothesis_kind": kind, "id": id_}}
    assert wi._packs({"agent_verdict": v("typology", "a"), "c1_verdict": v("typology", "b")}) == ["a", "b"]
    assert wi._packs({"agent_verdict": v("typology", "a"), "c1_verdict": v("typology", "a")}) == ["a"]
    assert wi._packs({"agent_verdict": v("look_alike", "x"), "c1_verdict": v("typology", "b")}) == ["b"]


# ---------- 12.B3, 12.T11: the only account of a role ----------

def test_T11_without_the_only_account_that_pays_investors_paid_by_others_is_insufficient_with_a_reason():
    i1 = by_id(what_if(Pyramid().tb, "case:1", "acc:deputy", "u:1"))["ponzi:I1"]
    assert i1["before"]["state"] == "met"
    assert i1["after"]["state"] == "not_evaluable" and i1["why"] == "too_little_without_account"


# ---------- 12.B4, 12.B5: the conclusion line and the numbers ----------

@pytest.mark.parametrize("decisive, holds, moved", [
    (("ponzi:I1", "ponzi:I5"), False, ["ponzi:I1", "ponzi:I5"]),
    (("ponzi:I7",), True, []),                                            # failed before and after
    ((), True, []),
])
def test_B4_the_conclusion_weakens_only_when_a_decisive_indicator_changes(decisive, holds, moved):
    out = what_if(Pyramid(decisive=decisive).tb, "case:1", "acc:deputy", "u:1")
    assert out["conclusion"] == {"holds": holds, "decisive_changed": moved}
    assert {i for i, x in by_id(out).items() if x["decisive"]} == set(decisive)


def test_B4_only_indicator_refs_are_decisive_signs():
    """A decisive claim is not a sign of the board, even if its id read like one."""
    out = what_if(Pyramid(decisive=(), claims=("ponzi:I1",)).tb, "case:1", "acc:deputy", "u:1")
    assert out["conclusion"] == {"holds": True, "decisive_changed": []}


def test_B5_every_indicator_before_and_after_the_changed_ones_with_a_reason_and_the_count_unchanged():
    out = what_if(Pyramid().tb, "case:1", "acc:deputy", "u:1")
    rows = out["indicators"]
    assert [x["indicator_id"] for x in rows] == [f"ponzi:I{i}" for i in range(1, 9)]
    changed = [x["indicator_id"] for x in rows if x["before"]["state"] != x["after"]["state"]]
    assert out["changed"] == changed and out["unchanged"] == len(rows) - len(changed) == 1
    assert all(("why" in x) == (x["indicator_id"] in changed) for x in rows)
    assert by_id(out)["ponzi:I2"]["why"] == "crossed_threshold"


def test_B5_the_reason_follows_the_change_of_state():
    assert wi._why("met", "not_evaluable") == "too_little_without_account"
    assert wi._why("not_evaluable", "met") == "now_evaluable"
    assert wi._why("met", "failed") == wi._why("failed", "met") == "crossed_threshold"


# ---------- 12.B6, 12.B7, 12.T8, 12.T9: a reading, not a fact ----------

def test_T8_the_dossier_and_its_confidence_do_not_change():
    p = Pyramid()
    before = ds.to_bytes(ds.build(p.tb, "case:1"))
    life = p.led.life("case:1").clone()
    for acc in CORE:
        what_if(p.tb, "case:1", acc, "u:1")
    assert ds.to_bytes(ds.build(p.tb, "case:1")) == before
    after = p.led.life("case:1")
    assert (after.status, after.dossier, after.disposition()) == (life.status, life.dossier, life.disposition())


def test_T9_one_record_accessed_of_the_account_and_nothing_else():
    p = Pyramid()
    n = len(p.events())
    what_if(p.tb, "case:1", "acc:deputy", "u:2")
    new = p.events()[n:]
    assert [e["type"] for e in new] == ["RecordAccessed"]
    q = new[0]["payload"]
    assert (q["case_id"], q["reader"], q["refs"], q["purpose"]) == ("case:1", "u:2", ["acc:deputy"], "review")


def test_A1_no_record_no_result(monkeypatch):
    p = Pyramid()

    def refuse(*a, **k):
        raise WriteRejected("W0", "down", 0)
    monkeypatch.setattr(wi, "_accessed", refuse)
    monkeypatch.setattr(wi, "_board", lambda *a: pytest.fail("read before the record"))
    with pytest.raises(WriteRejected):
        what_if(p.tb, "case:1", "acc:deputy", "u:1")


# ---------- 12.B8: blind mode ----------

def test_B8_blind_hides_the_conclusion_line_and_which_indicators_are_decisive():
    out = what_if(Pyramid().tb, "case:1", "acc:deputy", "u:1", blind=True)
    assert "conclusion" not in out
    assert not any("decisive" in x for x in out["indicators"])
    assert out["changed"] and out["unchanged"] == 1                       # the numbers and indicators stay


# ---------- the route (section 5.2) ----------

def api(p: Pyramid) -> tuple[TestClient, str]:
    first = min(p.led.life("case:1").assignees)
    rest = [u for u in ("u:1", "u:2", "u:3", "u:4") if u != first]
    t = Trial(p.led, p.tb, p.life.co, {"reviewer_1": first, "reviewer_2": rest[0], "reviewer_3": rest[1],
                                       "auditor": rest[2]}, b"trial-seed")
    cl = TestClient(create_app(lambda: t), base_url="https://testserver")
    assert cl.post("/api/sessions").status_code == 200
    return cl, rest[0]


def is_error(r, status: int, code: str) -> None:
    assert r.status_code == status, (r.status_code, r.text)
    assert r.json() == {"code": code, "message_key": f"error.{code}"}


def test_route_returns_the_reading_for_a_person_on_the_case():
    p = Pyramid()
    cl, _ = api(p)
    r = cl.post("/api/cases/case:1/what-if", json={"account": "acc:deputy"})
    assert r.status_code == 200
    assert r.json() == what_if(p.tb, "case:1", "acc:deputy", "x")


def test_route_refuses_a_depositor_without_naming_it_A5():
    cl, _ = api(Pyramid())
    r = cl.post("/api/cases/case:1/what-if", json={"account": "acc:v0"})
    is_error(r, 422, "not_core_member")
    assert "v0" not in r.text


def test_route_refuses_a_person_not_on_the_case_and_writes_nothing():
    p = Pyramid()
    cl, other = api(p)
    assert other not in p.led.life("case:1").assignees
    assert cl.put("/api/sessions/role", json={"role": "reviewer_2"}).status_code == 200
    n = len(p.events())
    is_error(cl.post("/api/cases/case:1/what-if", json={"account": "acc:deputy"}), 403, "not_assigned")
    assert len(p.events()) == n


def test_route_answers_503_and_no_data_when_the_record_cannot_be_written(monkeypatch):
    p = Pyramid()
    cl, _ = api(p)

    def refuse(*a, **k):
        raise WriteRejected("W0", "down", 0)
    monkeypatch.setattr(wi, "_accessed", refuse)
    is_error(cl.post("/api/cases/case:1/what-if", json={"account": "acc:deputy"}), 503, "write_failed")


@pytest.mark.parametrize("body", [{}, {"account": ""}, {"account": "acc:deputy", "extra": 1}])
def test_route_refuses_a_malformed_body(body):
    cl, _ = api(Pyramid())
    is_error(cl.post("/api/cases/case:1/what-if", json=body), 422, "bad_request")


def test_route_reads_a_sealed_case_blind_B8(monkeypatch):
    p = Pyramid()
    cl, _ = api(p)
    life = p.led.life("case:1")
    life.counters["read_mode"], life.counters["sealed_kind"] = "sealed", "sample"
    monkeypatch.setattr(p.led, "life", lambda case_id: life if case_id == "case:1" else None)
    got = cl.post("/api/cases/case:1/what-if", json={"account": "acc:deputy"}).json()
    assert "conclusion" not in got and got["changed"]
