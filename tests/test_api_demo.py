"""Part 12 section 4: the online trial sessions (12.O1, 12.O2, 12.T17, 12.T18) and the demo control panel
(12.C1, 12.C2, 12.C6, 12.T12, 12.T13), with a stand-in for the generator's three ways in (contract L2)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from evidentia.api import create_app
from evidentia.api.demo import DemoPolicy, WorldRefused
from evidentia.ledger import Identity, Submission, WriteRejected

from .bank import CAT
from .support import minimal_payload
from .test_api_reviewer import body, trial
from .test_dossier import Case

SOURCE = Identity("system", "source", "source")                         # how the generator writes (L2)


class FakeWorld:
    """Knows one scenario code and one incident code; records what it was asked."""

    def __init__(self, scenario="s:1", data="clean", seed=7):
        self.desc = {"seed": seed, "scenario": scenario, "data": data, "weeks": 12, "now": 0, "generator_version": "g1"}
        self.injected: list[tuple] = []

    def describe(self) -> dict:
        return dict(self.desc)

    def advance(self, until: int) -> dict:
        self.desc["now"] = until
        return self.describe()

    def inject(self, case: str, target: str | None = None) -> dict:
        if case != "i:1":
            raise WorldRefused(case)
        self.injected.append((case, target))
        return self.describe()


def demo_trial(world=None):
    t, c = trial(Case(challenge_status="run"))
    t.world, t.model = world if world is not None else FakeWorld(), "m:silent"
    return t, c


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def client(app) -> TestClient:
    return TestClient(app, base_url="https://testserver")


def opened(app) -> TestClient:
    cl = client(app)
    assert cl.post("/api/sessions").status_code == 200
    return cl


def is_error(r, status: int, code: str) -> None:
    assert r.status_code == status, (r.status_code, r.text)
    assert r.json() == {"code": code, "message_key": f"error.{code}"}


# ---------- 12.O2, 12.T17: how many sessions, and for how long ----------

def test_T17_one_session_more_than_the_policy_is_refused_and_the_first_is_untouched():
    t, _ = demo_trial()
    app = create_app(lambda: t, DemoPolicy(demo_sessions_max=1))
    first = opened(app)
    before = first.get("/api/dashboard").json()
    is_error(client(app).post("/api/sessions"), 503, "sessions_full")
    assert first.get("/api/dashboard").json() == before


def test_O2_the_cap_is_the_policy_number():
    made = []
    app = create_app(lambda: made.append(demo_trial()[0]) or made[-1], DemoPolicy(demo_sessions_max=3))
    for _ in range(3):
        opened(app)
    is_error(client(app).post("/api/sessions"), 503, "sessions_full")
    assert len(made) == 3


def test_O2_an_idle_session_is_dropped_and_its_place_freed():
    now = Clock()
    app = create_app(lambda: demo_trial()[0], DemoPolicy(demo_sessions_max=1, demo_idle_minutes=60), now=now)
    old = opened(app)
    now.t = 60 * 60                                                       # exactly the limit: still alive
    assert old.get("/api/dashboard").status_code == 200
    now.t += 60 * 60 + 1
    new = opened(app)                                                     # the idle one made room
    is_error(old.get("/api/dashboard"), 401, "no_session")
    assert new.get("/api/dashboard").status_code == 200


def test_O2_a_call_keeps_a_session_alive():
    now = Clock()
    app = create_app(lambda: demo_trial()[0], DemoPolicy(demo_idle_minutes=1), now=now)
    cl = opened(app)
    for _ in range(5):
        now.t += 50
        assert cl.get("/api/dashboard").status_code == 200


def test_T18_what_one_viewer_signs_does_not_reach_another():
    worlds = []
    app = create_app(lambda: worlds.append(demo_trial()[0]) or worlds[-1], DemoPolicy(demo_sessions_max=2))
    a, b = opened(app), opened(app)
    head = worlds[1].led.head()
    seen = b.get("/api/dashboard").json()
    assert a.post("/api/cases/case:1/review", json=body(a)).status_code == 200
    assert worlds[1].led.head() == head and b.get("/api/dashboard").json() == seen


# ---------- 12.C6, 12.T12: no panel on a real ledger ----------

PANEL = [("get", "/api/world", None),
         ("post", "/api/world/rebuild", {"scenario": "s:1", "model": "m:silent", "data": "clean", "seed": 1}),
         ("post", "/api/world/clock", {"running": True, "speed": 2}),
         ("post", "/api/world/incidents", {"case": "i:1"})]


@pytest.mark.parametrize("method, path, json", PANEL)
def test_T12_the_panel_is_not_found_on_a_real_ledger(method, path, json, monkeypatch):
    t, _ = demo_trial()
    monkeypatch.setattr(t.led, "ledger_kind", "real")
    called = []
    cl = opened(create_app(lambda: t, rebuild=lambda *a: called.append(a)))
    is_error(getattr(cl, method)(path, **({"json": json} if json else {})), 404, "not_found")
    assert not called and not t.world.injected


@pytest.mark.parametrize("method, path, json", PANEL)
def test_C6_a_server_built_without_the_panel_has_no_panel_routes(method, path, json):
    t, _ = demo_trial()
    cl = opened(create_app(lambda: t))
    is_error(getattr(cl, method)(path, **({"json": json} if json else {})), 404, "not_found")


@pytest.mark.parametrize("method, path, json", PANEL)
def test_C6_a_world_with_no_generator_has_no_panel(method, path, json):
    t, _ = trial(Case(challenge_status="run"))
    cl = opened(create_app(lambda: t, rebuild=lambda *a: pytest.fail("rebuilt")))
    is_error(getattr(cl, method)(path, **({"json": json} if json else {})), 404, "not_found")


# ---------- 12.C1, 12.T13: the panel writes no decision ----------

DECISIONS = sorted(n for n, s in CAT.events.items() if s.group == "quyet_dinh")


def test_T13_there_are_decision_events_to_check():
    assert {"DispositionRecorded", "DossierReviewed"} <= set(DECISIONS)


@pytest.mark.parametrize("name", DECISIONS)
def test_T13_the_write_layer_refuses_a_decision_from_the_generator(name):
    t, c = demo_trial()
    head = t.led.head()
    with pytest.raises(WriteRejected):
        t.led.append([Submission(name, minimal_payload(CAT.events[name]), c.life.now(), CAT.events[name].assertions[0])],
                     SOURCE, {"case:1": t.led.case_head("case:1")})
    assert t.led.head() == head


def test_C1_an_incident_goes_to_the_generator_and_the_panel_writes_nothing_itself():
    t, _ = demo_trial()
    cl = opened(create_app(lambda: t, rebuild=lambda *a: pytest.fail("rebuilt")))
    head = t.led.head()
    r = cl.post("/api/world/incidents", json={"case": "i:1", "target": "acc:boss"})
    assert r.status_code == 200 and t.world.injected == [("i:1", "acc:boss")]
    assert t.led.head() == head                                          # the stand-in writes nothing either
    assert r.json()["world"] == t.world.describe()


def test_C1_an_incident_the_generator_does_not_know_is_refused_without_echo():
    t, _ = demo_trial()
    cl = opened(create_app(lambda: t, rebuild=lambda *a: pytest.fail("rebuilt")))
    r = cl.post("/api/world/incidents", json={"case": "zz:secret"})
    is_error(r, 422, "bad_incident")
    assert "secret" not in r.text and not t.world.injected


# ---------- 12.C2: rebuilding the world ----------

def test_C2_rebuild_while_paused_gives_the_session_a_new_world_from_exactly_what_was_chosen():
    old, _ = demo_trial()
    new, _ = demo_trial(FakeWorld(scenario="s:2", seed=42))
    asked = []

    def rebuild(*a):
        asked.append(a)
        return new
    cl = opened(create_app(lambda: old, rebuild=rebuild))
    assert cl.put("/api/sessions/role", json={"role": "reviewer_2"}).status_code == 200
    r = cl.post("/api/world/rebuild", json={"scenario": "s:2", "model": "m:x", "data": "faulty", "seed": 42})
    assert r.status_code == 200 and asked == [("s:2", "m:x", "faulty", 42)]
    assert r.json()["world"]["seed"] == 42 and cl.get("/api/world").json()["world"]["scenario"] == "s:2"
    assert cl.app.state.sessions.by_id[cl.cookies["sid"]] == [new, "reviewer_2"]          # the role stays


def test_C2_rebuild_is_refused_while_the_clock_runs():
    t, _ = demo_trial()
    cl = opened(create_app(lambda: t, rebuild=lambda *a: pytest.fail("rebuilt")))
    assert cl.post("/api/world/clock", json={"running": True, "speed": 3}).status_code == 200
    is_error(cl.post("/api/world/rebuild", json=PANEL[1][2]), 409, "clock_running")


def test_C2_a_world_the_generator_refuses_keeps_the_old_one():
    t, _ = demo_trial()

    def refuse(*a):
        raise WorldRefused("no such scenario")
    cl = opened(create_app(lambda: t, rebuild=refuse))
    is_error(cl.post("/api/world/rebuild", json=PANEL[1][2]), 422, "bad_world")
    assert cl.app.state.sessions.by_id[cl.cookies["sid"]][0] is t


def test_C2_the_panel_never_puts_a_real_ledger_in_a_session(monkeypatch):
    t, _ = demo_trial()
    real, _ = demo_trial()
    monkeypatch.setattr(real.led, "ledger_kind", "real")
    cl = opened(create_app(lambda: t, rebuild=lambda *a: real))
    is_error(cl.post("/api/world/rebuild", json=PANEL[1][2]), 500, "internal")
    assert cl.app.state.sessions.by_id[cl.cookies["sid"]][0] is t


def test_C2_a_rebuilt_world_starts_paused_at_the_same_speed():
    old, _ = demo_trial()
    new, _ = demo_trial()
    cl = opened(create_app(lambda: old, rebuild=lambda *a: new))
    cl.post("/api/world/clock", json={"running": False, "speed": 5})
    got = cl.post("/api/world/rebuild", json=PANEL[1][2]).json()
    assert got["clock"] == {"running": False, "speed": 5}


# ---------- the clock (10.S7) ----------

def test_the_clock_is_set_and_read_back():
    t, _ = demo_trial()
    cl = opened(create_app(lambda: t, rebuild=lambda *a: pytest.fail("rebuilt")))
    assert cl.get("/api/world").json() == {"world": t.world.describe(), "model": "m:silent",
                                           "clock": {"running": False, "speed": 1}}
    assert cl.post("/api/world/clock", json={"running": True, "speed": 60}).json()["clock"] == {"running": True,
                                                                                                "speed": 60}


@pytest.mark.parametrize("json", [{"running": True, "speed": 0}, {"running": True, "speed": 1441}, {"running": True},
                                  {"running": "yes", "speed": 2}, {"running": True, "speed": 2, "x": 1}])
def test_a_malformed_clock_is_refused(json):
    t, _ = demo_trial()
    cl = opened(create_app(lambda: t, rebuild=lambda *a: pytest.fail("rebuilt")))
    is_error(cl.post("/api/world/clock", json=json), 422, "bad_request")
    assert cl.get("/api/world").json()["clock"] == {"running": False, "speed": 1}


@pytest.mark.parametrize("json", [{"scenario": "s:1", "model": "m", "data": "dirty", "seed": 1},
                                  {"scenario": "", "model": "m", "data": "clean", "seed": 1},
                                  {"scenario": "s:1", "model": "m", "data": "clean", "seed": -1}])
def test_a_malformed_rebuild_is_refused(json):
    t, _ = demo_trial()
    cl = opened(create_app(lambda: t, rebuild=lambda *a: pytest.fail("rebuilt")))
    is_error(cl.post("/api/world/rebuild", json=json), 422, "bad_request")
