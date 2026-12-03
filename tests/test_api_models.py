"""Part 12 sections 4.1 and 4.2: the models of a trial world (12.C4, 12.C5, 12.O3-O7, 12.T15, 12.T16, 12.T21)."""

from __future__ import annotations

import pytest

from evidentia import fakes
from evidentia.api import create_app
from evidentia.api import models as md
from evidentia.api.demo import WorldRefused

from .test_api_demo import FakeWorld, demo_trial, is_error, opened
from .test_fakes import entry
from .test_runtime import FAKE, World

LIVE = FAKE | {"provider.keep.model": "free-model", "provider.keep.endpoint": "https://free.invalid/v1",
               "provider.keep.region": "us", "provider.keep.retention_days": "30",
               "provider.keep.trains_on_data": "true", "provider.keep.contract_ref": "contract:free",
               "provider.keep.roles": "investigator", "provider.keep.synthetic_only": "true"}
DAY = "2026-12-03"


def tape(scenario="s:1", seed=7, entries=()) -> md.Tape:
    return md.Tape.of({"provider": "fake", "model": "m-1", "recorded_on": "2026-12-01", "scenario": scenario,
                       "seed": seed, "entries": list(entries)})


class Sent:
    """A stand-in for the real transports: counts how often they were made."""

    def __init__(self):
        self.made = 0

    def __call__(self):
        self.made += 1
        return fakes.Silent()


def desk(tapes=(), per_day=20, per_session=2, transports=None) -> md.ModelDesk:
    return md.ModelDesk(LIVE, list(tapes), md.LiveRuns(per_day, per_session), transports, b"desk")


def panel(d: md.ModelDesk, built: list, refuse=False, day=DAY):
    """A trial app with the model desk; `built` gets each (scenario, model, data, seed) the generator was asked."""
    t, _ = demo_trial()

    def rebuild(scenario, model, data, seed):
        if refuse:
            raise WorldRefused(scenario)
        built.append((scenario, model, data, seed))
        new, _ = demo_trial(FakeWorld(scenario=scenario, seed=seed))
        return new
    return opened(create_app(lambda: t, rebuild=rebuild, models=d, today=lambda: day))


def ask(cl, model, scenario="s:1", seed=7):
    return cl.post("/api/world/rebuild", json={"scenario": scenario, "model": model, "data": "clean", "seed": seed})


# ---------- 12.C4: the list ----------

def test_C4_the_list_has_the_fake_models_each_tape_and_each_provider_row():
    t = tape()
    got = desk([t]).choices()
    assert [c["id"] for c in got] == ["silent", "random", "adversarial", f"recorded:{t.id}", "provider:fake",
                                      "provider:keep"]
    assert got[3]["recorded_on"] == "2026-12-01" and got[3]["name"] == "m-1"
    rows = {c["id"]: c for c in got}
    assert rows["provider:keep"]["keeps_data"] is True and rows["provider:fake"]["keeps_data"] is False
    assert rows["provider:fake"]["live"] is True and "live" not in rows[f"recorded:{t.id}"]   # 12.O4


def test_C4_the_panel_shows_the_list_and_the_live_runs_left():
    built = []
    cl = panel(desk([tape()], per_session=2, transports=Sent()), built)
    got = cl.get("/api/world").json()
    assert [c["id"] for c in got["models"]][:3] == ["silent", "random", "adversarial"]
    assert got["live_runs_left"] == 2


def test_C4_an_unknown_model_is_refused_and_no_world_is_built():
    built = []
    cl = panel(desk(), built)
    for m in ("gpt", "recorded:000000000000", "provider:none", "recorded"):
        is_error(ask(cl, m), 422, "unknown_model")
    assert built == []


# ---------- 12.C5, 12.O3, 12.O4, 12.T21: a recorded model ----------

def test_C5_a_tape_runs_only_on_the_scenario_and_seed_it_was_recorded_on():
    built, t = [], tape("s:1", 7)
    cl = panel(desk([t]), built)
    is_error(ask(cl, f"recorded:{t.id}", "s:2", 7), 422, "tape_locked")
    is_error(ask(cl, f"recorded:{t.id}", "s:1", 8), 422, "tape_locked")
    assert built == []
    assert ask(cl, f"recorded:{t.id}", "s:1", 7).status_code == 200
    [(_, model, _, _)] = built
    assert isinstance(model.transport, fakes.Recorded) and model.inside is model.transport   # 12.O7: inside too


def test_O4_T21_the_world_and_the_dossier_say_the_model_was_recorded_and_when():
    built, t = [], tape()
    cl = panel(desk([t]), built)
    got = ask(cl, f"recorded:{t.id}").json()
    assert got["model"] == f"recorded:{t.id}"
    assert got["model_label"] == {"name": "m-1", "provider": "fake", "recorded_on": "2026-12-01",
                                  "scenario": "s:1", "seed": 7}
    assert "live" not in got["model_label"]
    dossier = cl.get("/api/cases/case:1/dossier").json()
    assert dossier["model"] == got["model_label"]


@pytest.mark.parametrize("bad", [
    {"provider": "fake", "model": "m", "recorded_on": "01/12/2026", "scenario": "s", "seed": 1, "entries": []},
    {"provider": "fake", "model": "m", "recorded_on": "2026-12-01", "scenario": "s", "seed": -1, "entries": []},
    {"provider": "", "model": "m", "recorded_on": "2026-12-01", "scenario": "s", "seed": 1, "entries": []},
    {"provider": "fake", "model": "m", "recorded_on": "2026-12-01", "scenario": "s", "seed": 1, "entries": [{}]},
    {"provider": "fake", "model": "m", "recorded_on": "2026-12-01", "scenario": "s", "seed": 1, "entries": [],
     "prompts": []},
])
def test_O4_a_tape_without_who_when_and_which_world_is_refused(bad):
    with pytest.raises(ValueError):
        md.Tape.of(bad)


def test_O4_a_tape_id_follows_its_content():
    assert tape().id == tape().id
    assert tape().id != tape(entries=[entry("a", "b")]).id
    assert tape().id != tape(seed=8).id


# ---------- 12.O6, 12.T16: live runs ----------

def test_T16_past_the_runs_of_a_session_the_api_refuses_and_nothing_is_sent():
    built, sent = [], Sent()
    cl = panel(desk(per_session=2, transports=sent), built)
    assert ask(cl, "provider:fake").status_code == 200
    assert cl.get("/api/world").json()["live_runs_left"] == 1
    assert ask(cl, "provider:fake").status_code == 200
    is_error(ask(cl, "provider:fake"), 429, "live_quota")
    assert len(built) == 2 and sent.made == 2 and cl.get("/api/world").json()["live_runs_left"] == 0
    assert ask(cl, "silent").status_code == 200                                    # the fakes are not live runs


def test_O6_the_day_count_is_shared_by_every_session_and_a_new_day_starts_again():
    sent = Sent()
    d = desk(per_day=1, per_session=5, transports=sent)
    assert ask(panel(d, []), "provider:fake").status_code == 200
    is_error(ask(panel(d, []), "provider:fake"), 429, "live_quota")
    assert ask(panel(d, [], day="2026-12-04"), "provider:fake").status_code == 200
    assert sent.made == 2


def test_O6_no_transports_on_the_server_means_no_live_run():
    is_error(ask(panel(desk(transports=None), []), "provider:fake"), 429, "live_quota")


def test_O6_a_world_the_generator_refuses_does_not_use_up_a_run():
    d = desk(per_session=1, transports=Sent())
    is_error(ask(panel(d, [], refuse=True), "provider:fake"), 422, "bad_world")
    assert d.live.days == {} and d.live.sessions == {}


def test_O6_left_is_the_smaller_of_the_day_and_the_session():
    live = md.LiveRuns(per_day=3, per_session=2)
    live.take("a", DAY)
    live.take("b", DAY)
    assert (live.left("a", DAY), live.left("c", DAY), live.left("c", "2026-12-04")) == (1, 1, 2)


# ---------- fake models are seeded by the world ----------

def test_fake_models_are_seeded_by_the_world_seed():
    d = desk()

    def picks(seed):
        m = d.resolve("random", "s:1", seed, "sid", DAY).transport
        return [m("Account acc_abcdefghij is in the scope of the case.").text for _ in range(5)]
    assert picks(1) == picks(1) and picks(1) != picks(2)
    assert isinstance(d.resolve("silent", "s", 1, "sid", DAY).transport, fakes.Silent)
    assert isinstance(d.resolve("adversarial", "s", 1, "sid", DAY).transport, fakes.Adversarial)


# ---------- 12.O5, 12.T15: a send that is not on the tape ----------

def test_T15_with_sends_not_on_the_tape_the_case_gets_the_fallback_dossier_and_nothing_goes_out():
    w = World()
    d = desk([tape()])
    model = d.resolve(f"recorded:{tape().id}", "s:1", 7, "sid", DAY)
    w.run.runtime = md.agent(w.led, w.gate.tb, w.run.co, model)
    out = w.run.day(w.led.clock.now_us())
    assert out["cases"][0]["status"] == "under_review"
    dossier = [e["payload"] for e in w.led.case_events(w.case) if e["type"] == "DossierSubmitted"][-1]
    assert dossier["produced_by"] == "rule_fallback"
    rec = model.transport
    assert rec.missed >= 3 and rec.answered == 0                                  # every send went to the tape only


def test_O3_a_recorded_run_replays_on_the_same_world_through_the_trial_gate():
    a = World()
    rec = fakes.Recorder(fakes.Adversarial(0))
    a.run.runtime = md.agent(a.led, a.gate.tb, a.run.co, md.Model("x", rec, rec, False))
    a.run.day(a.led.clock.now_us())
    b = World()
    t = md.Tape.of({"provider": "fake", "model": "adv", "recorded_on": "2026-12-01", "scenario": "s", "seed": 0,
                    "entries": rec.tape})
    model = desk([t]).resolve(f"recorded:{t.id}", "s", 0, "sid", DAY)
    b.run.runtime = md.agent(b.led, b.gate.tb, b.run.co, model)
    b.run.day(b.led.clock.now_us())
    assert model.transport.answered == len(rec.tape) and model.transport.missed == 0
    strip = ("recorded_at",)
    assert [{k: v for k, v in e.items() if k not in strip} for e in a.led.case_events(a.case)] == \
        [{k: v for k, v in e.items() if k not in strip} for e in b.led.case_events(b.case)]


def test_the_projection_key_is_the_ledgers_own_and_per_case():
    w = World()
    key = md.projection_key(w.led)
    assert key("case:a") == key("case:a") != key("case:b")
    assert len(key("case:a")) == 32


def test_core_step_runs_the_agents_turns_when_a_runtime_is_given():
    from evidentia.api.demo import core_step

    from .test_runtime import SETUP

    class Turns:
        def __init__(self):
            self.cases = []

        def run(self, case_id, turns):
            self.cases.append(case_id)
            return []
    w = World()
    rt = Turns()

    class T:
        led, co = w.led, w.run.co
    core_step(T, SETUP, runtime=rt)(w.led.clock.now_us())
    assert rt.cases == [w.case]
