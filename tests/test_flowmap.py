"""Part 12 section 2.3 and section 5.2: the money map of a dossier and the transfers behind a ref."""

from __future__ import annotations

import pytest

from evidentia import flowmap as fm
from evidentia.flowmap import MapRefused, flows, transactions
from evidentia.ledger import WriteRejected

from .test_whatif import CORE, Pyramid, api, is_error

S = 1_000_000
INVESTED = 40 * 10 * S                                                    # 4 a week for 10 weeks, 10 each
INTEREST = sum(4 * (k - 1) for k in range(2, 10)) * S * 12 // 10          # paid from week 2, 12% a week


@pytest.fixture(scope="module")
def scheme() -> Pyramid:
    """Read-only uses share one ledger; a test that counts events builds its own."""
    return Pyramid()


def total(out: dict, frm=None, to=None) -> int:
    return sum(e["amount"]["v"] for e in out["edges"] if (frm is None or frm(e["from"])) and (to is None or to(e["to"])))


def outside(n: str) -> bool:
    return n not in CORE


def news(p: Pyramid, n: int) -> list[dict]:
    return p.events()[n:]


# ---------- the map (2.3) ----------

def test_2_3_nodes_are_the_members_the_top_counterparty_groups_and_the_rest_in_one(scheme):
    out = flows(scheme.tb, "case:1", "u:1")
    kinds = {n["id"]: n["kind"] for n in out["nodes"]}
    assert [n for n, k in kinds.items() if k == "member"] == CORE
    assert sum(k == "counterparty" for k in kinds.values()) == fm.TOP_COUNTERPARTIES
    assert kinds["others"] == "others"


def test_2_3_an_extended_member_in_the_case_is_a_member_node():
    out = flows(Pyramid(extended=("v0",)).tb, "case:1", "u:1")
    assert [n["id"] for n in out["nodes"] if n["kind"] == "member"] == [*CORE, "acc:v0"]


def test_2_3_the_named_groups_moved_more_money_than_any_group_folded_into_the_rest(scheme):
    out = flows(scheme.tb, "case:1", "u:1")
    named: dict[str, int] = {}
    for e in out["edges"]:
        for n in (e["from"], e["to"]):
            if n.startswith("tg:"):
                named[n] = named.get(n, 0) + e["amount"]["v"]
    refs = [r for e in out["edges"] if "others" in (e["from"], e["to"]) for r in e["refs"]]
    folded: dict[str, int] = {}
    for row in transactions(scheme.tb, "case:1", "u:1", refs)["rows"]:
        for n in (row["from"], row["to"]):
            if n.startswith("tg:"):
                folded[n] = folded.get(n, 0) + row["amount"]["v"]
    assert len(named) == fm.TOP_COUNTERPARTIES and folded and not set(named) & set(folded)
    assert min(named.values()) >= max(folded.values())


def test_2_3_the_edges_add_up_to_the_money_of_the_scheme(scheme):
    out = flows(scheme.tb, "case:1", "u:1")
    assert total(out, frm=outside, to=lambda n: n == "acc:boss") == INVESTED
    assert total(out, frm=lambda n: n == "acc:boss", to=lambda n: n == "acc:deputy") == INTEREST
    assert total(out, frm=lambda n: n == "acc:deputy", to=outside) == INTEREST
    assert all(e["count"] == len(e["refs"]) and e["amount"]["ref"] == e["refs"] for e in out["edges"])


def test_2_3_a_week_cuts_the_edges_and_keeps_the_nodes(scheme):
    full = flows(scheme.tb, "case:1", "u:1")
    assert full["week"] == full["weeks"][-1] and len(full["weeks"]) == 10
    for w in full["weeks"]:
        cut = flows(scheme.tb, "case:1", "u:1", week=w)
        assert cut["nodes"] == full["nodes"] and cut["week"] == w
        assert cut["edges"] == [e for e in full["edges"] if e["week"] <= w]


def test_2_3_edges_are_summed_per_week_and_direction(scheme):
    out = flows(scheme.tb, "case:1", "u:1")
    keys = [(e["week"], e["from"], e["to"]) for e in out["edges"]]
    assert len(keys) == len(set(keys)) and keys == sorted(keys)


def test_9_H5_a_counterparty_is_a_pseudonym_of_the_reader(scheme):
    one, two = (flows(scheme.tb, "case:1", u) for u in ("u:1", "u:2"))
    names = [{n["id"] for n in o["nodes"] if n["kind"] == "counterparty"} for o in (one, two)]
    assert all(n.startswith("tg:") for n in names[0]) and not names[0] & names[1]
    assert "acc:v" not in repr(one) and "party:v" not in repr(one)


def test_10_N2_the_same_map_twice(scheme):
    assert flows(scheme.tb, "case:1", "u:1", week=2925) == flows(scheme.tb, "case:1", "u:1", week=2925)


@pytest.mark.parametrize("week", [0, 2921, 2932])
def test_a_week_outside_the_case_is_refused_and_nothing_written(week):
    p = Pyramid()
    n = len(p.events())
    with pytest.raises(MapRefused) as e:
        flows(p.tb, "case:1", "u:1", week=week)
    assert e.value.code == "bad_week" and not news(p, n)


def test_12_A1_the_map_writes_one_record_of_the_dossier_first():
    p = Pyramid()
    n = len(p.events())
    flows(p.tb, "case:1", "u:3")
    (ev,) = news(p, n)
    dossier = next(e for e in p.led.case_events("case:1") if e["type"] == "DossierSubmitted")
    assert ev["type"] == "RecordAccessed"
    assert (ev["payload"]["reader"], ev["payload"]["refs"], ev["payload"]["purpose"]) == ("u:3", [dossier["id"]],
                                                                                          "review")


def test_12_A1_no_record_no_map(monkeypatch):
    p = Pyramid()

    def refuse(*a, **k):
        raise WriteRejected("W0", "down", 0)
    monkeypatch.setattr(fm, "_accessed", refuse)
    with pytest.raises(WriteRejected):
        flows(p.tb, "case:1", "u:1")
    with pytest.raises(WriteRejected):
        transactions(p.tb, "case:1", "u:1", ["t:2"])


def test_a_case_without_a_dossier_has_no_map():
    p = Pyramid(dossier=False)
    for read in (lambda: flows(p.tb, "case:1", "u:1"), lambda: transactions(p.tb, "case:1", "u:1", ["t:2"])):
        with pytest.raises(MapRefused) as e:
            read()
        assert e.value.code == "no_dossier"


# ---------- the transfers behind a ref ----------

def test_the_transfers_of_an_edge_add_up_to_the_edge_and_name_the_same_ends(scheme):
    out = flows(scheme.tb, "case:1", "u:1")
    edge = next(e for e in out["edges"] if e["from"] == "others" and e["count"] > 1)
    got = transactions(scheme.tb, "case:1", "u:1", edge["refs"])
    assert sum(r["amount"]["v"] for r in got["rows"]) == edge["amount"]["v"]
    assert sorted(r["transfer"]["v"] for r in got["rows"]) == sorted(edge["refs"])
    assert {r["to"] for r in got["rows"]} == {"acc:boss"}
    named = {n["id"] for n in out["nodes"]}
    assert all(r["from"].startswith("tg:") and r["from"] not in named for r in got["rows"])   # folded into others
    assert [r["date"]["v"] for r in got["rows"]] == sorted(r["date"]["v"] for r in got["rows"])


def test_the_transfers_come_oldest_first_whatever_their_ids(scheme):
    out = flows(scheme.tb, "case:1", "u:1", week=2925)
    refs = [r for e in out["edges"] for r in e["refs"]]
    assert sorted(refs) != sorted(refs, key=lambda r: int(r.split(":")[1]))   # "t:10" sorts before "t:9"
    rows = transactions(scheme.tb, "case:1", "u:1", refs)["rows"]
    assert [r["date"]["v"] for r in rows] == sorted(r["date"]["v"] for r in rows)
    assert len({r["date"]["v"] for r in rows}) > 1


def test_the_transfers_go_into_the_record_with_the_dossier():
    p = Pyramid()
    edge = flows(p.tb, "case:1", "u:1")["edges"][5]
    n = len(p.events())
    transactions(p.tb, "case:1", "u:1", list(reversed(edge["refs"])) + edge["refs"][:1])
    (ev,) = news(p, n)
    dossier = next(e for e in p.led.case_events("case:1") if e["type"] == "DossierSubmitted")
    assert ev["payload"]["refs"] == [dossier["id"], *sorted(set(edge["refs"]))]


@pytest.mark.parametrize("refs, code", [
    ([], "not_in_case"),
    (["t:999999"], "not_in_case"),
    (["acc:boss"], "not_in_case"),
    (["t:2", "t:999999"], "not_in_case"),                                 # one stranger refuses the whole list
    ([f"t:{i}" for i in range(fm.REFS_MAX + 1)], "too_many_refs"),
])
def test_only_transfers_of_the_case_are_opened_and_a_refusal_writes_nothing(refs, code):
    p = Pyramid()
    n = len(p.events())
    with pytest.raises(MapRefused) as e:
        transactions(p.tb, "case:1", "u:1", refs)
    assert e.value.code == code and not news(p, n)


def test_a_transfer_after_the_dossier_is_not_in_its_map():
    p = Pyramid()
    p.b.pay("acc:v1", "acc:boss", 7 * S, tid="t:late")
    with pytest.raises(MapRefused):
        transactions(p.tb, "case:1", "u:1", ["t:late"])
    assert "t:late" not in repr(flows(p.tb, "case:1", "u:1"))


# ---------- the routes (5.2) ----------

def test_route_flows_and_transactions_answer_as_the_core():
    p = Pyramid()
    cl, _ = api(p)
    me = min(p.led.life("case:1").assignees)
    got = cl.get("/api/cases/case:1/flows", params={"week": 2925})
    assert got.status_code == 200 and got.json() == flows(p.tb, "case:1", me, week=2925)
    refs = got.json()["edges"][0]["refs"] + got.json()["edges"][1]["refs"]
    rows = cl.get("/api/cases/case:1/transactions", params={"refs": refs})
    assert rows.status_code == 200 and rows.json() == transactions(p.tb, "case:1", me, refs)


def test_route_refusals_carry_no_data_A5():
    cl, _ = api(Pyramid())
    r = cl.get("/api/cases/case:1/flows", params={"week": 2999})
    is_error(r, 422, "bad_week")
    assert "2999" not in r.text
    r = cl.get("/api/cases/case:1/transactions", params={"refs": ["t:999999"]})
    is_error(r, 422, "not_in_case")
    assert "999999" not in r.text
    is_error(cl.get("/api/cases/case:1/flows", params={"week": "w1"}), 422, "bad_request")


def test_route_a_person_not_on_the_case_reads_nothing():
    p = Pyramid()
    cl, other = api(p)
    assert other not in p.led.life("case:1").assignees
    assert cl.put("/api/sessions/role", json={"role": "reviewer_2"}).status_code == 200
    n = len(p.events())
    is_error(cl.get("/api/cases/case:1/flows"), 403, "not_assigned")
    is_error(cl.get("/api/cases/case:1/transactions", params={"refs": ["t:2"]}), 403, "not_assigned")
    assert not news(p, n)


def test_route_503_when_the_record_cannot_be_written(monkeypatch):
    cl, _ = api(Pyramid())

    def refuse(*a, **k):
        raise WriteRejected("W0", "down", 0)
    monkeypatch.setattr(fm, "_accessed", refuse)
    is_error(cl.get("/api/cases/case:1/flows"), 503, "write_failed")
    is_error(cl.get("/api/cases/case:1/transactions", params={"refs": ["t:2"]}), 503, "write_failed")
