"""The trial server (part 12 section 4.2): a generated world per viewer, the packs installed, the core and the model.

A tiny world (12 customers, 2 background weeks, 2 scenario weeks) stands for the `demo` size so the tests run fast.
"""

from __future__ import annotations

import json
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from evidentia import fakes
from evidentia import run_core as rc
from evidentia.api import models as md
from evidentia.api.demo import DAY_US, WorldRefused
from evidentia.canon import canonical, parse_time
from evidentia_gen.background import load_background_policy
from evidentia_gen.population import PopulationComposition
from evidentia_server import compose as cp
from evidentia_server import main as mn
from evidentia_server import worlds as ws

TINY = ws.Size(replace(load_background_policy(), population=12, background_weeks=2, scenario_weeks=2),
               PopulationComposition(12, shops=3, startups=1, declared_individuals=7))
SETUP = rc.load_setup(mn.PACKS, mn.POLICY, mn.G)


def desk(tapes=()) -> md.ModelDesk:
    return md.ModelDesk(SETUP.values, list(tapes), md.LiveRuns(20, 2), None, b"desk")


def composer(d=None, model="silent", seed=7) -> cp.Composer:
    return cp.Composer(SETUP, d or desk(), ws.background(TINY), cp.Default("background", "clean", seed, model))


def client(app) -> TestClient:
    cl = TestClient(app, base_url="https://testserver")
    assert cl.post("/api/sessions").status_code == 200
    return cl


def body(led) -> bytes:
    return canonical(led.scan())


# ---------- the world ----------

def test_C2_the_same_seed_gives_the_same_ledger_byte_for_byte_and_another_seed_another():
    a, b, c = composer().first(), composer().first(), composer(seed=8).first()
    assert body(a.led) == body(b.led) != body(c.led)
    assert a.led is not b.led                                                    # 12.O1: a ledger per viewer


def test_the_world_stops_at_the_time_0_of_the_scenario_with_the_packs_installed():
    t = composer().first()
    got = t.world.describe()
    assert got["now"] == TINY.policy.scenario_start and got["weeks"] == 4
    assert (got["seed"], got["scenario"], got["data"]) == (7, "background", "clean")
    assert t.led.ledger_kind == "synthetic"
    assert t.led.scan(type_="PolicyVersionActivated") and t.led.scan(type_="TypologyPublished")


def test_advance_stops_at_the_end_of_the_world():
    t = composer().first()
    assert t.world.advance(TINY.policy.end + 10 * DAY_US)["now"] == TINY.policy.end
    assert t.world.advance(TINY.policy.end + 20 * DAY_US)["now"] == TINY.policy.end


@pytest.mark.parametrize(("scenario", "data", "seed"), [("K1", "clean", 7), ("random", "clean", 7),
                                                        ("background", "faulty", 7), ("background", "clean", -1)])
def test_a_world_the_generator_cannot_make_yet_is_refused_never_faked(scenario, data, seed):
    with pytest.raises(WorldRefused):
        ws.background(TINY)(scenario, data, seed)


def test_no_incident_until_the_generator_has_them():
    with pytest.raises(WorldRefused):
        composer().first().world.inject("K8")


def test_a_day_of_the_world_then_a_pass_of_the_core_runs():
    t = composer().first()
    until = t.world.describe()["now"] + DAY_US
    t.world.advance(until)
    t.step(until)
    assert t.led.verify_chain()


# ---------- who is who (12.O8) ----------

def test_O8_the_four_trial_roles_and_the_auditor_is_never_drawn():
    t = composer().first()
    assert set(t.people) == {"reviewer_1", "reviewer_2", "reviewer_3", "auditor"}
    assert len(set(t.people.values())) == 4
    assert t.people["auditor"] not in t.co.pool and set(t.co.pool) == set(cp.REVIEWERS)


def test_each_trial_has_its_own_seed_for_the_order_of_conclusions():
    assert composer().first().seed == composer().first().seed != composer(seed=8).first().seed


# ---------- the model (12.O3, 12.O7) ----------

def tape(seed=7) -> md.Tape:
    return md.Tape.of({"provider": "fake", "model": "m-1", "recorded_on": "2026-12-01", "scenario": "background",
                       "seed": seed, "entries": []})


def test_O3_the_default_model_is_the_tape_of_the_default_world_when_there_is_one():
    t = tape()
    d = desk([tape(seed=9), t])
    assert cp.default_model(d, "background", 7) == f"recorded:{t.id}"
    assert cp.default_model(desk([tape(seed=9)]), "background", 7) == "silent"
    trial = composer(d, cp.default_model(d, "background", 7)).first()
    assert trial.model == f"recorded:{t.id}" and trial.model_label["recorded_on"] == "2026-12-01"
    assert isinstance(trial.qa.inside, fakes.Recorded)                           # 12.O7: the tape stands inside


def test_O7_a_live_model_has_no_inside_model_so_questions_are_not_answered():
    c = composer()
    t = c.rebuild("background", md.Model("provider:x", fakes.Silent(), None, True), "clean", 7)
    assert t.qa is None
    assert c.first().qa is not None                                              # a fake stands for the inside one


# ---------- the app ----------

def test_the_app_serves_a_trial_world_and_its_panel():
    cl = client(mn.app(size=TINY))
    got = cl.get("/api/world").json()
    assert got["world"]["scenario"] == "background" and got["model"] == "silent"
    assert [m["id"] for m in got["models"]][:3] == ["silent", "random", "adversarial"]
    assert cl.get("/api/dashboard").status_code == 200


def test_the_panel_refuses_a_scenario_the_generator_does_not_have_yet():
    cl = client(mn.app(size=TINY))
    r = cl.post("/api/world/rebuild", json={"scenario": "K1", "model": "silent", "data": "clean", "seed": 7})
    assert (r.status_code, r.json()["code"]) == (422, "bad_world")


def test_O6_no_live_provider_is_wired_so_a_live_run_is_refused():
    cl = client(mn.app(size=TINY))
    live = [m["id"] for m in cl.get("/api/world").json()["models"] if m["kind"] == "live"]
    for m in live:
        r = cl.post("/api/world/rebuild", json={"scenario": "background", "model": m, "data": "clean", "seed": 7})
        assert (r.status_code, r.json()["code"]) == (429, "live_quota")


def test_O4_tapes_are_read_from_a_folder_and_a_bad_file_stops_the_server(tmp_path):
    t = tape()
    (tmp_path / "a.json").write_text(json.dumps({"provider": "fake", "model": "m-1", "recorded_on": "2026-12-01",
                                                 "scenario": "background", "seed": 7, "entries": []}))
    assert [x.id for x in mn.tapes(tmp_path)] == [t.id]
    assert mn.tapes(None) == []
    (tmp_path / "b.json").write_text(json.dumps({"provider": "fake"}))
    with pytest.raises(ValueError):
        mn.tapes(tmp_path)


def test_C5_the_projection_keys_follow_the_world_so_a_tape_fits_only_its_own():
    a, b, c = composer().first(), composer().first(), composer(seed=8).first()
    key = [md.projection_key(t.led)("case:x") for t in (a, b, c)]
    assert key[0] == key[1] != key[2]


def test_the_core_pass_runs_the_agents_on_the_chosen_model_through_the_trial_gate():
    model = md.Model("adversarial", fakes.Adversarial(1), None, False)
    t = composer().rebuild("background", model, "clean", 7)
    run = t.step.__self__
    assert run.co is t.co and run.runtime.gate.transport is model.transport and run.runtime.gate.led is t.led


def test_C1_the_panel_lists_only_what_the_generator_can_build():
    cl = client(mn.app(size=TINY, web=None))
    got = cl.get("/api/world").json()["choices"]
    assert got == {"scenarios": list(ws.SCENARIOS), "data": list(ws.DATA), "incidents": list(ws.INCIDENTS)}
    for scenario in got["scenarios"]:
        for data in got["data"]:
            r = cl.post("/api/world/rebuild", json={"scenario": scenario, "model": "silent", "data": data, "seed": 3})
            assert r.status_code == 200 and r.json()["choices"] == got
    for case in got["incidents"]:
        assert cl.post("/api/world/incidents", json={"case": case}).status_code == 200


def test_the_timeline_starts_at_the_first_background_week():
    w = composer().first().world.describe()
    assert w["start"] == parse_time(TINY.policy.baseline_start)
    assert w["background_weeks"] == 2
    assert w["now"] - w["start"] == w["background_weeks"] * 7 * DAY_US          # stopped at the time 0 of the scenario


def test_the_server_serves_the_built_screens_beside_the_api(tmp_path):
    (tmp_path / "index.html").write_text("<!doctype html><title>Evidentia</title>", encoding="utf-8")
    cl = client(mn.app(size=TINY, web=tmp_path))
    assert "<title>Evidentia</title>" in cl.get("/").text
    assert cl.get("/api/world").json()["world"]["scenario"] == "background"
    bare = client(mn.app(size=TINY, web=None))
    r = bare.get("/")
    assert r.status_code == 404 and r.json()["code"] == "not_found"
