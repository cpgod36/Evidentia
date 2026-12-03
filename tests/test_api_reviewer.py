"""Part 12 sections 2 and 5: the reviewer API (12.A1-A5, 12.H2-H4, 12.T2-T6, 12.O8, the dashboard of 2.1)."""

from __future__ import annotations

import copy
import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from evidentia import dossier as ds
from evidentia.api import Trial, create_app
from evidentia.api import reviewer as rv
from evidentia.api.demo import DemoPolicy
from evidentia.ledger import WriteRejected

from .lifekit import human
from .test_dossier import Case

POOL = ("u:1", "u:2", "u:3", "u:4")


def trial(case: Case | None = None) -> tuple[Trial, Case]:
    c = case or Case()
    first = min(c.life.life.assignees)
    rest = [u for u in POOL if u != first]
    people = {"reviewer_1": first, "reviewer_2": rest[0], "reviewer_3": rest[1], "auditor": rest[2]}
    return Trial(c.b.led, c.tb, c.life.co, people, b"trial-seed"), c


def client(t: Trial) -> TestClient:
    cl = TestClient(create_app(lambda: t), base_url="https://testserver")
    assert cl.post("/api/sessions").status_code == 200
    return cl


def as_role(cl: TestClient, role: str) -> None:
    assert cl.put("/api/sessions/role", json={"role": role}).status_code == 200


def body(cl: TestClient, case="case:1", **over) -> dict:
    """A full batch on the dossier the caller just opened."""
    got = cl.get(f"/api/cases/{case}/dossier").json()
    b = {"version": got["latest_version"], "case_head": got["case_head"], "review_seconds": 120,
         "reviewed": {"outcome": "approved", "reason_codes": ["r:read"]},
         "disposition": {"outcome": "suspicious_report", "rationale": "đủ căn cứ"}}
    return b | over


def types(c: Case) -> list[str]:
    return [e["type"] for e in c.b.led.case_events("case:1")]


def is_error(r, status: int, code: str) -> None:
    assert r.status_code == status, (r.status_code, r.text)
    assert r.json() == {"code": code, "message_key": f"error.{code}"}


# ---------- sessions and trial roles (12.O8, section 5) ----------

def test_the_session_cookie_is_httponly_secure_and_strict():
    t, _ = trial()
    cl = TestClient(create_app(lambda: t), base_url="https://testserver")
    r = cl.post("/api/sessions")
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "secure" in cookie and "samesite=strict" in cookie
    assert r.json()["roles"] == list(rv.ROLES)


def test_no_session_no_answer():
    t, _ = trial()
    cl = TestClient(create_app(lambda: t), base_url="https://testserver")
    is_error(cl.get("/api/dashboard"), 401, "no_session")
    is_error(cl.get("/api/cases/case:1/dossier"), 401, "no_session")


def test_O8_switching_role_needs_no_password_and_unknown_roles_are_refused():
    t, _ = trial()
    cl = client(t)
    as_role(cl, "reviewer_2")
    is_error(cl.put("/api/sessions/role", json={"role": "admin"}), 422, "unknown_role")
    t.people["admin"] = "u:4"                                            # a person the world knows is still no role
    is_error(cl.put("/api/sessions/role", json={"role": "admin"}), 422, "unknown_role")


def test_O1_each_session_has_its_own_world():
    worlds = []

    def make():
        worlds.append(trial()[0])
        return worlds[-1]

    app = create_app(make, DemoPolicy(demo_sessions_max=2))              # the spec's 1 would refuse the second
    a, b = (TestClient(app, base_url="https://testserver") for _ in range(2))
    a.post("/api/sessions")
    b.post("/api/sessions")
    assert len(worlds) == 2 and worlds[0].led is not worlds[1].led
    a.post("/api/cases/case:1/review", json=body(a))
    assert worlds[0].led.life("case:1").signatures and not worlds[1].led.life("case:1").signatures


# ---------- 12.A1, 12.T2, 12.T3: no record, no data ----------

def test_T3_the_access_is_written_before_the_dossier_is_built(monkeypatch):
    t, c = trial()
    cl = client(t)
    seen = []
    real = ds.Builder.build

    def build(self):
        seen.append([e["payload"] for e in c.b.led.case_events("case:1") if e["type"] == "RecordAccessed"])
        return real(self)

    monkeypatch.setattr(ds.Builder, "build", build)
    r = cl.get("/api/cases/case:1/dossier")
    assert r.status_code == 200 and r.json()["dossier"]["sections"]
    dossier_event = next(e for e in c.b.led.case_events("case:1") if e["type"] == "DossierSubmitted")
    assert seen[0][-1] | {"queue_ref": None} == {"case_id": "case:1", "reader": "u:1", "refs": [dossier_event["id"]],
                                                  "purpose": "review", "queue_ref": None}


@pytest.mark.parametrize("fail", [WriteRejected("W1", "acc:boss 1000000"), sqlite3.OperationalError("disk")])
def test_T2_when_the_write_layer_fails_there_is_no_data(monkeypatch, fail):
    t, c = trial()
    cl = client(t)
    built = []
    monkeypatch.setattr(ds.Builder, "build", lambda self: built.append(1) or {"sections": ["leak"]})

    def append(*a, **k):
        raise fail

    monkeypatch.setattr(c.b.led, "append", append)
    is_error(cl.get("/api/cases/case:1/dossier"), 503, "write_failed")
    assert built == []


def test_a_person_not_on_the_case_gets_nothing_and_nothing_is_written():
    t, c = trial()
    cl = client(t)
    as_role(cl, "auditor")
    before = types(c)
    is_error(cl.get("/api/cases/case:1/dossier"), 403, "not_assigned")
    is_error(cl.get("/api/cases/case:9/dossier"), 404, "not_found")
    assert types(c) == before


# ---------- 12.A2, 12.T6: one batch, checked by the core, all or nothing ----------

def test_A2_a_full_batch_is_written_at_once():
    t, c = trial()
    cl = client(t)
    r = cl.post("/api/cases/case:1/review", json=body(cl))
    assert r.json() == {"written": 2}
    life = c.b.led.life("case:1")
    assert life.signatures["u:1"].outcome == "suspicious_report" and life.reviewed["u:1"] == ["r:read"]
    assert life.history[-1]["step"] == "U4"                             # the coordinator ran after the write
    seconds = [e["payload"]["review_seconds"] for e in c.b.led.case_events("case:1") if e["type"] == "DossierReviewed"]
    assert seconds == [120]


def test_T6_signing_without_the_review_is_refused_by_the_core():
    t, c = trial()
    cl = client(t)
    b = body(cl, reviewed=None)
    before = types(c)
    is_error(cl.post("/api/cases/case:1/review", json=b), 422, "W11")
    assert types(c) == before


def test_T6_reviewing_without_opening_the_dossier_is_refused():
    t, c = trial()
    cl = client(t)
    b = {"version": 1, "case_head": c.b.led.case_head("case:1"), "review_seconds": 5,
         "reviewed": {"outcome": "approved", "reason_codes": ["r:read"]}}
    is_error(cl.post("/api/cases/case:1/review", json=b), 422, "W11")
    assert "DossierReviewed" not in types(c)


def test_A2_one_bad_part_and_nothing_is_written():
    t, c = trial()
    cl = client(t)
    b = body(cl, votes=[{"action_id": "act:nowhere", "approve": True}])
    before = types(c)
    r = cl.post("/api/cases/case:1/review", json=b)
    assert r.status_code == 422
    assert types(c) == before


def test_A2_a_batch_that_contradicts_itself_is_refused():
    t, c = trial()
    L = c.life
    L.request("act:s", "suspicious_activity_report")
    cl = client(t)
    b = body(cl, votes=[{"action_id": "act:s", "approve": True}],
             disposition={"outcome": "not_suspicious", "rationale": "x"})
    before = types(c)
    is_error(cl.post("/api/cases/case:1/review", json=b), 422, "W11")
    assert types(c) == before


def test_A2_the_disposition_claims_as_many_people_as_part_7_needs():
    t, c = trial()
    cl = client(t)
    cl.post("/api/cases/case:1/review", json=body(cl, disposition={"outcome": "not_suspicious", "rationale": "x"}))
    sig = c.b.led.life("case:1").signatures["u:1"]
    assert sig.outcome == "not_suspicious" and sig.need == 2


def test_a_review_written_from_a_stale_page_is_refused():
    t, c = trial()
    cl = client(t)
    b = body(cl)
    c.life.request("act:new", "contact_customer")                       # the case moved since the page was opened
    before = types(c)
    is_error(cl.post("/api/cases/case:1/review", json=b), 422, "stale_case")
    assert types(c) == before


# ---------- 12.A4: older versions read, only the latest takes a review ----------

def test_A4_an_older_version_reads_but_does_not_take_a_review():
    t, c = trial()
    L = c.life
    u = "u:1"
    ds.open_dossier(c.tb, "case:1", u)
    L.review(u, "more_requested", access=False)
    L.put("CaseBudgetGranted", {"case_id": L.case, "granted_by": u, "round": 1,
                                "budget_delta": {"tool_calls": 30, "tokens": 200_000, "deadline": L.now(0.5)}}, human(u))
    assert L.tick() == ["U1"]
    L.to_review()
    t.people["reviewer_1"] = min(L.life.assignees)                       # round 2 drew its own people
    cl = client(t)
    old = cl.get("/api/cases/case:1/dossier", params={"version": 1}).json()
    assert old["dossier"]["version"] == 1 and old["latest_version"] == 2
    b = {"version": 1, "case_head": c.b.led.case_head("case:1"), "review_seconds": 5,
         "reviewed": {"outcome": "approved", "reason_codes": ["r:read"]}}
    before = types(c)
    is_error(cl.post("/api/cases/case:1/review", json=b), 409, "stale_version")
    assert types(c) == before


# ---------- 12.A5: errors carry no data ----------

def test_A5_a_malformed_request_is_not_echoed():
    t, _ = trial()
    cl = client(t)
    bad = {"version": "acc:boss", "case_head": 1, "review_seconds": 1, "note": "chuyển 5000000 cho acc:p1"}
    r = cl.post("/api/cases/case:1/review", json=bad)
    is_error(r, 422, "bad_request")
    assert "acc:" not in r.text and "5000000" not in r.text


def test_A5_a_refusal_by_the_core_carries_only_its_code(monkeypatch):
    t, c = trial()
    cl = client(t)
    b = body(cl)

    def append(*a, **k):
        raise WriteRejected("W11", "acc:boss sent 1000000 to acc:p1")

    monkeypatch.setattr(c.b.led, "append", append)
    r = cl.post("/api/cases/case:1/review", json=b)
    is_error(r, 422, "W11")
    assert "acc:" not in r.text and "1000000" not in r.text


# ---------- 12.H2, 12.T4: the three conclusions in an order of the person ----------

def test_T4_the_order_of_the_three_conclusions_differs_between_people():
    t, c = trial()
    life = c.b.led.life("case:1")
    orders = {u: rv.conclusions(t, u, life) for u in (f"u:{i}" for i in range(40))}
    assert all(sorted(o) == sorted(rv.OUTCOMES) for o in orders.values())
    pairs = [(f"u:{i}", f"u:{i + 20}") for i in range(20)]
    assert any(orders[a] != orders[b] for a, b in pairs)
    assert rv.conclusions(t, "u:7", life) == orders["u:7"]                # the same person keeps the same order


def test_H2_the_order_reaches_the_screen():
    t, _ = trial()
    cl = client(t)
    got = cl.get("/api/cases/case:1/dossier").json()["conclusions"]
    assert got == rv.conclusions(t, "u:1", t.led.life("case:1"))


# ---------- 12.H3, 12.T5: the second person reads on their own ----------

def second_person(t: Trial, c: Case) -> str:
    """A clearing of this dossier needs two people, so the coordinator drew a second one before anyone signed;
    u:1 signs first."""
    cl = client(t)
    b = body(cl, reviewed={"outcome": "rejected", "reason_codes": ["r:own-reason-1"], "questions": ["câu hỏi riêng"]},
             disposition={"outcome": "not_suspicious", "rationale": "lý do riêng của người một"})
    assert cl.post("/api/cases/case:1/review", json=b).status_code == 200
    (second,) = c.b.led.life("case:1").assignees - {"u:1"}
    t.people["reviewer_2"] = second
    return second


def test_T5_the_second_person_does_not_see_the_first_ones_review():
    t, c = trial()
    second_person(t, c)
    cl = client(t)
    as_role(cl, "reviewer_2")
    r = cl.get("/api/cases/case:1/dossier")
    assert r.status_code == 200
    got = r.json()
    for secret in ("r:own-reason-1", "câu hỏi riêng", "lý do riêng", "disp:", "rejected"):
        assert secret not in r.text, secret
    assert got["independent"] is True and got["signed"] is False
    assert sorted(got["conclusions"]) == sorted(rv.OUTCOMES)


def test_H3_the_first_person_is_not_in_independent_mode():
    t, _ = trial()
    cl = client(t)
    got = cl.get("/api/cases/case:1/dossier").json()
    assert got["independent"] is False


def test_H2_the_third_person_sees_only_the_two_outcomes_in_dispute():
    t, c = trial()
    L = c.life
    L.decide("u:1", "not_suspicious", need="2")
    L.add_people("u:2")
    L.decide("u:2", "monitor", need="2", until_days=10)
    L.add_people("u:3")
    life = c.b.led.life("case:1")
    assert life.disagree() and life.disposition() is None
    t.people["reviewer_3"] = "u:3"
    cl = client(t)
    as_role(cl, "reviewer_3")
    r = cl.get("/api/cases/case:1/dossier")
    assert sorted(r.json()["conclusions"]) == ["monitor", "not_suspicious"]
    assert r.json()["independent"] is True
    assert sorted(rv.conclusions(t, "u:1", life)) == sorted(rv.OUTCOMES)    # who signed keeps all three


def test_A2_monitoring_runs_for_the_days_the_person_chose():
    t, c = trial()
    cl = client(t)
    now = c.b.clock.now_us()
    b = body(cl, disposition={"outcome": "monitor", "rationale": "theo dõi", "monitor_days": 10})
    assert cl.post("/api/cases/case:1/review", json=b).status_code == 200
    sig = c.b.led.life("case:1").signatures["u:1"]
    assert sig.outcome == "monitor" and sig.until == now + 10 * rv.DAY_US


# ---------- 12.H4: a sealed case is read blind ----------

@pytest.mark.parametrize("kind", ["typology", "unclassified", "look_alike"])
def test_H4_a_sealed_case_opens_blind_and_its_row_hides_the_verdict(monkeypatch, kind):
    t, c = trial(Case(fallback=True, agent_verdict=verdict(kind)))
    life = c.b.led.life("case:1")
    life.counters["read_mode"], life.counters["sealed_kind"] = "sealed", "sample"
    monkeypatch.setattr(t.led, "life", lambda case_id: life if case_id == "case:1" else None)
    cl = client(t)
    got = cl.get("/api/cases/case:1/dossier").json()["dossier"]
    assert got["blind"] is True and "produced_by" not in got
    row = cl.get("/api/dashboard").json()["rows"][0]
    assert row["verdict"] is None and row["typology"] is None
    assert "random_sample_sealed" in row["labels"]
    assert not {"ai_interrupted", "legit_explanation", "never_seen"} & set(row["labels"])


# ---------- names and fixed texts of the dossier (12.G4, 12.H4) ----------

PONZI = {"top": {"hypothesis_kind": "typology", "id": "ponzi"}, "ranking": ["ponzi"]}


def test_G4_the_dossier_names_the_pack_things_it_shows_by_id():
    t, _ = trial(Case(agent_verdict=PONZI, typology_versions={"ponzi": 1}))
    pack = t.tb.packs[("ponzi", 1)].pack
    got = client(t).get("/api/cases/case:1/dossier").json()
    assert got["names"] == {"typologies": {"ponzi": pack.name},
                            "indicators": {"ponzi": {i: x.name for i, x in pack.indicators.items()}},
                            "look_alikes": {"ponzi": {i: x.name for i, x in pack.look_alikes.items()}}}
    assert all(got["names"]["indicators"]["ponzi"].values())
    assert got["texts"] == ds.TEXTS


def test_G4_a_pack_the_case_did_not_use_is_not_named():
    t, _ = trial(Case(agent_verdict=PONZI, typology_versions={"ponzi": 2}))
    assert client(t).get("/api/cases/case:1/dossier").json()["names"] == {"indicators": {}, "typologies": {},
                                                                          "look_alikes": {}}


def test_H4_a_sealed_case_names_its_indicators_but_not_the_pattern_or_a_look_alike(monkeypatch):
    t, c = trial(Case(agent_verdict=PONZI, typology_versions={"ponzi": 1}))
    life = c.b.led.life("case:1")
    life.counters["read_mode"], life.counters["sealed_kind"] = "sealed", "sample"
    monkeypatch.setattr(t.led, "life", lambda case_id: life if case_id == "case:1" else None)
    got = client(t).get("/api/cases/case:1/dossier").json()["names"]
    assert set(got) == {"indicators"} and got["indicators"]["ponzi"]


# ---------- the dashboard (2.1) ----------

def verdict(kind: str) -> dict:
    return {"top": {"hypothesis_kind": kind, "id": f"h:{kind}"}, "ranking": [f"h:{kind}"]}


@pytest.mark.parametrize("kind, label", [("unclassified", "never_seen"), ("look_alike", "legit_explanation"),
                                         ("novel_legit", "legit_explanation"), ("typology", None)])
def test_dashboard_labels_follow_the_agent_verdict(kind, label):
    t, _ = trial(Case(agent_verdict=verdict(kind)))
    row = client(t).get("/api/dashboard").json()["rows"][0]
    got = set(row["labels"]) & {"never_seen", "legit_explanation"}
    assert got == ({label} if label else set())
    assert row["verdict"] == kind and row["typology"] == ("h:typology" if kind == "typology" else None)


@pytest.mark.parametrize("kind, top_id", [("typology", "ponzi"), ("look_alike", "hui"), ("look_alike", "gay_quy"),
                                          ("typology", "id:1"), ("look_alike", "khong_co"), ("novel_legit", "hui"),
                                          ("unclassified", "unclassified")])
def test_2_1_dashboard_names_the_kind_with_the_short_name_of_the_pack(kind, top_id):
    t, _ = trial(Case(agent_verdict={"top": {"hypothesis_kind": kind, "id": top_id}, "ranking": [top_id]},
                      typology_versions={"ponzi": 1}))
    pack = t.tb.packs[("ponzi", 1)].pack
    want = {"ponzi": pack.name, "hui": pack.look_alikes["hui"].name, "gay_quy": pack.look_alikes["gay_quy"].name}
    expected = want.get(top_id) if kind in ("typology", "look_alike") else None       # no pack names the others
    assert client(t).get("/api/dashboard").json()["rows"][0]["name"] == expected


def test_2_1_a_sealed_case_has_no_name_on_the_dashboard(monkeypatch):
    t, c = trial(Case(agent_verdict={"top": {"hypothesis_kind": "typology", "id": "ponzi"}, "ranking": ["ponzi"]},
                      typology_versions={"ponzi": 1}))
    life = c.b.led.life("case:1")
    life.counters["read_mode"], life.counters["sealed_kind"] = "sealed", "sample"
    monkeypatch.setattr(t.led, "life", lambda case_id: life if case_id == "case:1" else None)
    assert client(t).get("/api/dashboard").json()["rows"][0]["name"] is None


def test_2_1_a_pack_version_the_case_did_not_use_names_nothing():
    t, _ = trial(Case(agent_verdict={"top": {"hypothesis_kind": "typology", "id": "ponzi"}, "ranking": ["ponzi"]},
                      typology_versions={"ponzi": 2}))
    assert client(t).get("/api/dashboard").json()["rows"][0]["name"] is None


def test_dashboard_lists_the_cases_of_the_person_with_numbers_and_refs():
    t, c = trial(Case(challenge_status="run"))                          # one person may clear it: one on the case
    cl = client(t)
    got = cl.get("/api/dashboard").json()
    assert got["pending"]["value"] == 1
    row = got["rows"][0]
    top = next(e for e in c.b.led.case_events("case:1") if e["type"] == "DossierSubmitted")["payload"]["agent_verdict"]
    assert row["case_id"] == "case:1" and row["verdict"] == "typology" and row["typology"] == top["top"]["id"]
    assert row["labels"] == ["new"]
    assert row["signatures"]["have"]["value"] == 0 and row["signatures"]["need"]["value"] == 1
    due = t.co.review_due(c.b.led.life("case:1"))
    assert row["remaining"]["value"] == (due - c.b.clock.now_us()) // rv.HOUR_US and row["remaining"]["ref"]
    assert row["overdue"] is False
    as_role(cl, "auditor")
    assert cl.get("/api/dashboard").json()["rows"] == []


def test_dashboard_a_review_without_a_signature_is_no_longer_new():
    t, _ = trial()
    cl = client(t)
    assert cl.post("/api/cases/case:1/review", json=body(cl, disposition=None)).json() == {"written": 1}
    row = cl.get("/api/dashboard").json()["rows"][0]
    assert "new" not in row["labels"]


def test_dashboard_stops_the_review_clock_once_the_case_is_decided():
    t, c = trial()
    cl = client(t)
    cl.post("/api/cases/case:1/review", json=body(cl))
    assert c.b.led.life("case:1").history[-1]["step"] == "U4"
    c.b.clock.advance(seconds=10 * 86_400)
    row = cl.get("/api/dashboard").json()["rows"][0]
    assert row["remaining"] is None and row["overdue"] is False


def test_dashboard_says_overdue_when_review_sla_has_run_out():
    t, c = trial()
    c.b.clock.advance(seconds=10 * 86_400)
    row = client(t).get("/api/dashboard").json()["rows"][0]
    assert row["overdue"] is True and row["remaining"]["value"] == 0


def test_dashboard_orders_by_deadline_then_by_the_case_opened_first(monkeypatch):
    t, c = trial()
    life = c.b.led.life("case:1")
    lives = {}
    for cid, at, off in (("case:a", 7, 9), ("case:b", 0, 9), ("case:c", 0, 2)):
        x = copy.deepcopy(life)
        x.case_id, x.opened_offset = cid, off
        x.history = [*life.history[:-1], life.history[-1] | {"at": life.history[-1]["at"] + at * 86_400_000_000}]
        lives[cid] = x
    monkeypatch.setattr(rv, "cases", lambda led: sorted(lives))
    monkeypatch.setattr(t.led, "life", lambda cid: lives.get(cid))
    monkeypatch.setattr(rv, "_latest_dossier", lambda led, cid: next(
        e for e in c.b.led.case_events("case:1") if e["type"] == "DossierSubmitted"))
    got = [r["case_id"] for r in client(t).get("/api/dashboard").json()["rows"]]
    assert got == ["case:c", "case:b", "case:a"]


def test_dashboard_labels_come_from_the_ledger():
    t, _ = trial(Case(fallback=True))
    row = client(t).get("/api/dashboard").json()["rows"][0]
    assert "ai_interrupted" in row["labels"]


def test_dashboard_writes_nothing():
    t, c = trial()
    before = c.b.led.head()
    client(t).get("/api/dashboard")
    assert c.b.led.head() == before


def test_the_api_returns_json_without_floats():
    t, _ = trial()
    cl = client(t)
    raw = cl.get("/api/cases/case:1/dossier").text
    assert not any(isinstance(v, float) for v in _walk(json.loads(raw)))


def _walk(x):
    if isinstance(x, dict):
        for v in x.values():
            yield from _walk(v)
    elif isinstance(x, list):
        for v in x:
            yield from _walk(v)
    else:
        yield x
