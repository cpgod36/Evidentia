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


# ---------- the clock moves the world (10.S7, section 4.1) ----------

DAY = 86_400


class DayWorld(FakeWorld):
    """Remembers every `advance` and moves `now` there, as the generator would."""

    def __init__(self):
        super().__init__()
        self.untils: list[int] = []

    def advance(self, until: int) -> dict:
        self.untils.append(until)
        return super().advance(until)


def running(policy=None, speed=1440, step=True):
    """A session on a DayWorld whose clock runs at `speed`; `now` is the server clock in seconds."""
    now = Clock()
    t, _ = demo_trial(DayWorld())
    stepped: list[int] = []
    t.step = stepped.append if step else None
    cl = opened(create_app(lambda: t, policy or DemoPolicy(), rebuild=lambda *a: pytest.fail("rebuilt"), now=now))
    assert cl.post("/api/world/clock", json={"running": True, "speed": speed}).status_code == 200
    return cl, t, now, stepped


def test_S7_a_paused_world_never_moves():
    now = Clock()
    t, _ = demo_trial(DayWorld())
    cl = opened(create_app(lambda: t, rebuild=lambda *a: pytest.fail("rebuilt"), now=now))
    now.t = 10 ** 9
    cl.get("/api/dashboard")
    assert t.world.untils == []


def test_S7_a_paused_clock_never_moves_the_world_whatever_it_still_holds():
    from evidentia.api import demo
    t, _ = demo_trial(DayWorld())
    stepped: list[int] = []
    t.step = stepped.append
    t.clock = demo.Clock(running=False, speed=1440, since=0.0, carry=demo.DAY_US - 1)
    assert demo.catch_up(t, 10.0 ** 6, DemoPolicy(demo_days_per_call=10)) == 0
    assert t.world.untils == stepped == []


def test_S7_the_world_moves_one_whole_day_at_a_time_then_the_core_passes_over_it():
    cl, t, now, stepped = running(speed=1440)                             # one simulated day a minute
    now.t = 59
    cl.get("/api/dashboard")
    assert t.world.untils == [] and stepped == []                         # not a whole day yet
    now.t = 61
    cl.get("/api/dashboard")
    assert t.world.untils == stepped == [DAY * 1_000_000]
    now.t = 121
    cl.get("/api/world")
    assert t.world.untils == stepped == [DAY * 1_000_000, 2 * DAY * 1_000_000]


def test_S7_the_ledger_depends_on_the_days_gone_by_not_on_when_the_screens_called():
    a = running(DemoPolicy(demo_days_per_call=10))
    b = running(DemoPolicy(demo_days_per_call=10))
    for x in range(1, 301):                                               # a calls every second
        a[2].t = x
        a[0].get("/api/dashboard")
    b[2].t = 300                                                          # b once at the end
    b[0].get("/api/dashboard")
    assert a[1].world.untils == b[1].world.untils == [d * DAY * 1_000_000 for d in range(1, 6)]


def test_S7_a_backlog_beyond_the_policy_is_dropped_not_queued():
    cl, t, now, stepped = running(DemoPolicy(demo_days_per_call=3, demo_idle_minutes=10 ** 6))
    now.t = 60 * 100                                                      # a hundred days owed
    cl.get("/api/dashboard")
    assert len(t.world.untils) == len(stepped) == 3
    now.t += 60                                                           # one more day: one more step only
    cl.get("/api/dashboard")
    assert len(t.world.untils) == 4


def test_S7_without_a_core_pass_the_generator_still_moves():
    cl, t, now, _ = running(step=False)
    now.t = 61
    cl.get("/api/dashboard")
    assert t.world.untils == [DAY * 1_000_000]


def test_S7_a_pause_forgets_the_part_of_a_day():
    cl, t, now, _ = running()
    now.t = 40
    assert cl.post("/api/world/clock", json={"running": False, "speed": 1440}).status_code == 200
    now.t = 1000
    cl.get("/api/dashboard")
    assert t.world.untils == []
    cl.post("/api/world/clock", json={"running": True, "speed": 1440})
    now.t = 1040
    cl.get("/api/dashboard")
    assert t.world.untils == []                                           # 40 s + 40 s are two parts, not a day
    now.t = 1061
    cl.get("/api/dashboard")
    assert t.world.untils == [DAY * 1_000_000]


def test_S7_time_before_a_change_of_speed_counts_at_the_old_speed():
    cl, t, now, _ = running(DemoPolicy(demo_days_per_call=10), speed=720)
    now.t = 60                                                            # half a day at 720
    cl.post("/api/world/clock", json={"running": True, "speed": 1440})
    now.t = 90                                                            # half a day at 1440
    cl.get("/api/dashboard")
    assert t.world.untils == [DAY * 1_000_000]


def test_S7_a_rebuilt_world_starts_from_its_own_time():
    now = Clock()
    old, _ = demo_trial(DayWorld())
    new, _ = demo_trial(DayWorld())
    new.world.desc["now"] = 5 * DAY * 1_000_000
    cl = opened(create_app(lambda: old, rebuild=lambda *a: new, now=now))
    cl.post("/api/world/rebuild", json=PANEL[1][2])
    cl.post("/api/world/clock", json={"running": True, "speed": 1440})
    now.t = 61
    cl.get("/api/dashboard")
    assert old.world.untils == [] and new.world.untils == [6 * DAY * 1_000_000]


def test_core_step_detects_then_ticks_every_case_not_closed(monkeypatch):
    from evidentia.api import demo

    calls: list = []

    class Detect:
        def __init__(self, led, packs):
            calls.append(("packs", packs))

        def run(self, now):
            calls.append(("detect", now))
    from evidentia import run_core
    monkeypatch.setattr(run_core, "Detection", Detect)
    monkeypatch.setattr(run_core, "triage", lambda led, co: calls.append(("triage", led is t.led, co is t.co)))
    t, _ = demo_trial()
    closed = t.led.life("case:1").clone()
    closed.status = "closed"
    real_life, real_scan = t.led.life, t.led.scan
    opened_ = [{"payload": {"case_id": "case:1"}}, {"payload": None}, {"payload": {"case_id": "case:2"}}]
    monkeypatch.setattr(t.led, "scan", lambda *a, type_=None, **k: opened_ if type_ == "CaseOpened"
                        else real_scan(*a, type_=type_, **k))
    monkeypatch.setattr(t.led, "life", lambda cid: closed if cid == "case:2" else real_life(cid))
    monkeypatch.setattr(t.co, "tick", lambda cid: calls.append(("tick", cid)))
    demo.core_step(t, run_core.Setup({"p": 1}, {}))(DAY * 1_000_000)
    assert calls == [("packs", {"p": 1}), ("detect", "1970-01-02T00:00:00.000000Z"), ("triage", True, True),
                     ("tick", "case:1")]


def test_core_step_runs_on_a_real_ledger():
    from evidentia.api import demo

    t, c = demo_trial()
    before = t.led.life("case:1").status
    demo.core_step(t, demo.Setup({}, {}))(c.b.clock.now_us())
    assert t.led.life("case:1").status == before


def test_S7_the_core_passes_over_a_day_the_generator_has_already_written():
    cl, t, now, _ = running()
    seen: list[int] = []
    t.step = lambda until: seen.append((until, t.world.describe()["now"]))
    now.t = 61
    cl.get("/api/dashboard")
    assert seen == [(DAY * 1_000_000, DAY * 1_000_000)]
