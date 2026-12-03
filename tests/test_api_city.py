"""Part 12 section 2.1 and 5.2: the city, Evi's state, and the event stream (/api/city, /api/events)."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from evidentia.api import Trial, create_app
from evidentia.api import city as ct
from evidentia.ledger import Identity
from evidentia.tools import Toolbox

from .bank import Bank
from .casekit import record_cluster
from .lifekit import Life
from .test_api_reviewer import as_role, client, is_error, trial, types, verdict
from .test_dossier import Case


def everything(got) -> str:
    return json.dumps(got, sort_keys=True)


# ---------- the city (2.1) ----------

def test_city_has_one_house_per_customer_under_opaque_names_and_writes_nothing():
    t, c = trial(Case(payers=6))
    cl = client(t)
    before = types(c)
    got = cl.get("/api/city").json()
    parties = c.tb.world(c.b.led.head()["ledger_offset"]).parties
    assert len(got["houses"]) == len(parties)
    assert {h["kind"] for h in got["houses"]} <= {"individual", "organization"}
    text = everything(got)
    assert "party:" not in text and "acc:" not in text and "case:" not in text and "ent:" not in text
    assert types(c) == before                                                      # 5.2: no record, no data
    assert cl.get("/api/city").json() == got                                       # the same names each time


def test_city_names_depend_on_the_trial_seed():
    t, _ = trial(Case(payers=6))
    a = client(t).get("/api/city").json()
    other = Trial(t.led, t.tb, t.co, t.people, b"another-seed")
    b = client(other).get("/api/city").json()
    assert {h["house"] for h in a["houses"]}.isdisjoint({h["house"] for h in b["houses"]})


def test_city_marks_the_houses_of_a_cluster_with_a_live_case():
    t, _ = trial(Case(payers=6, core=("boss", "p0")))
    got = client(t).get("/api/city").json()
    marked = [h for h in got["houses"] if h["cluster"]]
    assert len(marked) == 2 and len({h["cluster"] for h in marked}) == 1           # boss and p0, one cluster
    assert [x["cluster"] for x in got["clusters"]] == [marked[0]["cluster"]]


@pytest.mark.parametrize("kind, tone", [("typology", "suspicious"), ("unclassified", "unclassified"),
                                        ("look_alike", "legit"), ("novel_legit", "legit")])
def test_G5_the_colour_of_a_cluster_follows_the_agent_verdict_for_a_person_on_the_case(kind, tone):
    t, _ = trial(Case(payers=6, agent_verdict=verdict(kind)))
    assert client(t).get("/api/city").json()["clusters"][0]["tone"] == tone


def test_city_a_person_not_on_the_case_sees_the_cluster_but_not_its_colour():
    t, _ = trial(Case(payers=6, agent_verdict=verdict("typology")))
    cl = client(t)
    as_role(cl, "auditor")
    got = cl.get("/api/city").json()
    assert len(got["clusters"]) == 1 and got["clusters"][0]["tone"] is None


def test_H4_a_sealed_case_gives_its_cluster_no_colour(monkeypatch):
    t, c = trial(Case(payers=6, agent_verdict=verdict("typology")))
    life = c.b.led.life("case:1")
    life.counters["read_mode"] = "sealed"
    real = t.led.life
    monkeypatch.setattr(t.led, "life", lambda case_id: life if case_id == "case:1" else real(case_id))
    assert client(t).get("/api/city").json()["clusters"][0]["tone"] is None


def test_city_a_closed_case_marks_nothing(monkeypatch):
    t, c = trial(Case(payers=6))
    life = c.b.led.life("case:1")
    life.status = "closed"
    real = t.led.life
    monkeypatch.setattr(t.led, "life", lambda case_id: life if case_id == "case:1" else real(case_id))
    got = client(t).get("/api/city").json()
    assert got["clusters"] == [] and not any(h["cluster"] for h in got["houses"])


def test_city_is_not_on_a_real_ledger(monkeypatch):
    t, _ = trial(Case(payers=6))
    cl = client(t)
    monkeypatch.setattr(t.led, "ledger_kind", "real")
    is_error(cl.get("/api/city"), 404, "not_found")


def test_city_needs_a_session():
    t, _ = trial(Case(payers=6))
    cl = TestClient(create_app(lambda: t), base_url="https://testserver")
    is_error(cl.get("/api/city"), 401, "no_session")


# ---------- Evi (2.1) ----------

def agent_world(*steps: dict) -> tuple[Trial, Life]:
    """A case still with the agent, and the agent's steps on it."""
    b = Bank()
    b.people("boss", "p0", "p1")
    b.days(30)
    b.pay("acc:p0", "acc:boss", 1_000_000)
    record_cluster(b, ["boss"])
    life = Life(bank=b)
    for s in steps:
        life.step(**s)
    people = {"reviewer_1": "u:1", "reviewer_2": "u:2", "reviewer_3": "u:3", "auditor": "u:4"}
    return Trial(b.led, Toolbox(b.led), life.co, people, b"trial-seed"), life


@pytest.mark.parametrize("step, state", [
    ({"tool": "model_call"}, ct.THINKING),
    ({"tool": "model_call", "status": "error", "error_class": "infra"}, ct.MODEL_ERROR),
    ({"tool": "trace_funds"}, ct.TRACING),
    ({"tool": "submit_dossier"}, ct.FILING),
    ({"tool": "challenge"}, ct.FILING),
    ({"tool": "growth_curve"}, ct.FOCUS),
])
def test_evi_state_is_read_from_the_agents_last_step(step, state):
    t, life = agent_world({"tool": "growth_curve"}, step)
    assert life.status in ("investigating", "revising", "challenging")
    got = ct.evi(t)
    assert got["state"] == state and got["cluster"].startswith("c:")


def test_evi_ignores_the_validators_and_the_cores_own_steps():
    t, life = agent_world({"tool": "trace_funds"})
    life.step(tool="validator_report", who=Identity("system", "validator", "core"))
    assert ct.evi(t)["state"] == ct.TRACING


def test_evi_is_idle_with_no_step_or_once_the_case_is_with_people():
    t, _ = agent_world()
    assert ct.evi(t) == {"state": ct.IDLE, "cluster": None}
    t, c = trial(Case(payers=6))                                                   # under review, steps behind it
    assert c.b.led.life("case:1").status == "under_review"
    assert ct.evi(t) == {"state": ct.IDLE, "cluster": None}


def test_evi_is_in_the_city_answer():
    t, _ = agent_world({"tool": "trace_funds"})
    got = client(t).get("/api/city").json()
    assert got["evi"]["state"] == ct.TRACING
    assert got["evi"]["cluster"] in {x["cluster"] for x in got["clusters"]}


# ---------- the event stream (5.2) ----------

def stream(t: Trial, looks: int, monkeypatch=None, between=None, role=None) -> list[tuple[str, dict]]:
    """Read /api/events for `looks` looks; `between` runs once, after the first look."""
    cl = TestClient(create_app(lambda: t, poll_seconds=0, event_looks=looks), base_url="https://testserver")
    assert cl.post("/api/sessions").status_code == 200
    if role is not None:
        as_role(cl, role)
    if between is not None:
        real, seen = ct.snapshot, []

        def snap(trial, person):
            if len(seen) == 1:
                between()
            seen.append(1)
            return real(trial, person)
        monkeypatch.setattr(ct, "snapshot", snap)
    out, kind = [], None
    with cl.stream("GET", "/api/events") as r:
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
        for line in r.iter_lines():
            if line.startswith("event: "):
                kind = line[7:]
            elif line.startswith("data: "):
                out.append((kind, json.loads(line[6:])))
    return out


def test_events_say_nothing_when_nothing_changed():
    t, _ = trial(Case(payers=6))
    assert stream(t, 3) == []


def test_events_tell_a_new_dossier_version(monkeypatch):
    t, c = trial(Case(payers=6))
    life = c.b.led.life("case:1")
    version = life.dossier[1]
    real = t.led.life

    def new_version():
        life.dossier = (life.dossier[0], version + 1)
        monkeypatch.setattr(t.led, "life", lambda case_id: life if case_id == "case:1" else real(case_id))
    got = stream(t, 2, monkeypatch, new_version)
    assert ("dossier", {"case_id": "case:1", "version": version + 1}) in got


def test_events_tell_only_the_cases_this_person_is_on(monkeypatch):
    t, c = trial(Case(payers=6))
    life = c.b.led.life("case:1")
    real = t.led.life

    def new_version():
        life.dossier = (life.dossier[0], life.dossier[1] + 1)
        monkeypatch.setattr(t.led, "life", lambda case_id: life if case_id == "case:1" else real(case_id))
    got = stream(t, 2, monkeypatch, new_version, role="auditor")
    assert not [k for k, _ in got if k == "dossier"]


def test_events_tell_the_dashboard_changed(monkeypatch):
    t, c = trial(Case(payers=6))
    got = stream(t, 2, monkeypatch, lambda: c.b.led.clock.advance(seconds=3 * 86400))   # less time left
    assert ("dashboard", {}) in got


def test_events_tell_evi_changed(monkeypatch):
    t, life = agent_world({"tool": "growth_curve"})
    got = stream(t, 2, monkeypatch, lambda: life.step(tool="trace_funds"))
    assert ("evi", {"state": ct.TRACING, "cluster": ct.evi(t)["cluster"]}) in got


def test_events_carry_no_data_of_a_case(monkeypatch):
    t, life = agent_world({"tool": "growth_curve"})
    got = stream(t, 2, monkeypatch, lambda: life.step(tool="trace_funds"))
    text = everything(got)
    assert "party:" not in text and "acc:" not in text and "ent:" not in text


def test_events_need_a_session():
    t, _ = trial(Case(payers=6))
    cl = TestClient(create_app(lambda: t, poll_seconds=0, event_looks=1), base_url="https://testserver")
    is_error(cl.get("/api/events"), 401, "no_session")


def test_changes_between_snapshots():
    a = {"dashboard": {"rows": []}, "evi": {"state": "idle", "cluster": None}, "dossiers": {"case:2": 1}}
    b = {"dashboard": {"rows": [1]}, "evi": {"state": "focus", "cluster": "c:x"},
         "dossiers": {"case:2": 1, "case:1": 1, "case:3": 2}}
    assert ct.changes(None, b) == []
    assert ct.changes(a, a) == []
    assert ct.changes(a, b) == [("dashboard", {}), ("evi", {"state": "focus", "cluster": "c:x"}),
                                ("dossier", {"case_id": "case:1", "version": 1}),
                                ("dossier", {"case_id": "case:3", "version": 2})]
