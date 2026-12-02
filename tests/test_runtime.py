"""The agent runtime (part 4 sections 4 to 7, part 8 sections 2 and 3.6, 10.T7): one turn through the gate."""

import pytest

from evidentia import run_core as rc
from evidentia.canon import content_hash
from evidentia.fakes import Silent
from evidentia.gate import Gate, Reply
from evidentia.projection import Projection
from evidentia.runtime import AGENT_IDS, REPLY, SAFE, Runtime, inbound, parse
from evidentia.tools import Toolbox, ToolError

from .test_fallback import SETUP as BASE
from .test_ponzi_predicates import ponzi
from .test_ponzi_rosca import build

FAKE = {"provider.fake.model": "silent", "provider.fake.endpoint": "https://fake.invalid/v1",
        "provider.fake.region": "vn", "provider.fake.retention_days": "0", "provider.fake.trains_on_data": "false",
        "provider.fake.contract_ref": "contract:fake", "provider.fake.roles": "investigator,challenger"}
SETUP = rc.Setup(BASE.runs, BASE.values | FAKE, BASE.g)


def key_of(case_id):
    return b"key|" + case_id.encode()


class Script:
    """Says what it is told, turn after turn, then nothing; keeps what it was sent."""

    name = "script"

    def __init__(self, *replies):
        self.replies, self.seen = list(replies), []

    def __call__(self, text, provider=None, thinking=(), messages=()):
        self.seen.append(messages)
        return Reply(self.replies.pop(0) if self.replies else "")

    def chat(self, messages):
        return self(None, messages=messages)


class World:
    """A plain Ponzi, the setup installed with a fake provider in force, a case opened on it; no agent yet."""

    def __init__(self, setup=SETUP, model=None, inside=None):
        self.r = r = build(lambda r: ponzi(r), opening=0)
        rc.install(r.b.led, setup)
        self.run = rc.CoreRun(r.b.led, setup)
        self.run.detection.run(r.b.now(), seeds=[["party:boss"]])
        [self.case] = [c["case_id"] for c in self.run.day(r.b.led.clock.now_us())["cases"]]
        self.model = model if model is not None else Silent()
        self.gate = Gate(r.b.led, Toolbox(r.b.led, packs=setup.by_version()), key_of, self.model)
        self.rt = Runtime(self.run.co, self.gate, inside=inside)

    @property
    def led(self):
        return self.r.b.led

    def steps(self, tool=None):
        return [s for s in self.gate.tb.steps(self.case) if tool is None or s["tool"] == tool]

    def say(self, *replies):
        self.model.replies = list(replies)

    def alias(self, ident):
        return self.gate.projection(self.case).ref(ident)

    def turn(self, role="investigator"):
        return self.rt.turn(self.case, role)


@pytest.fixture
def w():
    return World(model=Script())


def call(tool, **params):
    import json
    return json.dumps({"tool": tool, "params": params})


# ---------- 10.T7: the silent model ----------

def test_T7_a_silent_model_reaches_K_and_the_case_reaches_people_with_the_C1_dossier():
    w = World()
    w.run.runtime = w.rt
    out = w.run.day(w.led.clock.now_us())
    assert out["cases"][0]["status"] == "under_review" and out["blocked"] == {}
    d = [e["payload"] for e in w.led.case_events(w.case) if e["type"] == "DossierSubmitted"][-1]
    assert d["produced_by"] == "rule_fallback" and d["fallback_reason"] == "k_reached"
    sent = w.steps("model_call")
    assert len(sent) == 3 and all(s["gate_seq"] for s in sent)                   # each went out through the gate
    errs = [s for s in w.steps(REPLY)]
    assert [(s["error_class"], s["agent_version"].endswith(SAFE)) for s in errs] == \
        [("semantic", False)] * 3 + [("infra", True)]                            # three errors, then the safe run


def test_T7_run_stops_when_the_case_leaves_the_agent():
    w = World()
    got = w.rt.run(w.case, 20)
    assert [t.outcome for t in got] == ["semantic", "semantic", "semantic", "infra"]
    assert "I4" in [h["step"] for h in w.led.life(w.case).history]               # K: fallback_delivered


# ---------- 4 section 5.2: the safe run ----------

def test_4_5_2_the_safe_run_on_the_inside_model_reads_originals_and_clears_the_run():
    inside = Script(call("get_entity", ref="acc:boss"))                         # an original: no alias inside (8.P4)
    w = World(model=Silent(), inside=inside)
    got = w.rt.run(w.case, 4)
    assert [t.outcome for t in got] == ["semantic", "semantic", "semantic", "ok"]
    safe = [s for s in w.steps() if s["agent_version"].endswith(SAFE)]
    assert [s["tool"] for s in safe] == ["model_call", "get_entity"]
    assert "gate_seq" not in safe[0] and w.gate.tb.decode(safe[0]["input"]) == {"model": "inside/script"}
    assert w.gate.tb.decode(safe[1]["input"]) == {"ref": "acc:boss"}
    assert w.led.life(w.case).status == "investigating"
    assert w.run.co.k_state(w.led.life(w.case), "investigator").consec == 0


def test_4_5_2_an_inside_model_that_is_down_fails_the_safe_run():
    class Down:
        def chat(self, messages):
            raise ConnectionError
    w = World(model=Silent(), inside=Down())
    got = w.rt.run(w.case, 4)
    assert got[-1].outcome == "infra" and got[-1].code == "inside_down"
    assert "I4" in [h["step"] for h in w.led.life(w.case).history]


# ---------- 8 section 3.6: the way back ----------

def test_3_6_an_alias_the_model_was_shown_comes_back_as_the_original(w):
    w.say(call("get_entity", ref=w.alias("acc:boss")))
    t = w.turn()
    assert t.outcome == "ok" and t.tool == "get_entity"
    [s] = w.steps("get_entity")
    assert w.gate.tb.decode(s["input"]) == {"ref": "acc:boss"} and s["agent_id"] == AGENT_IDS["investigator"]


def test_8_T11_an_alias_the_case_does_not_hold_is_a_semantic_error_never_a_guess(w):
    w.say(call("get_entity", ref="acc_" + "a" * 10))
    t = w.turn()
    assert (t.outcome, t.tool, t.code) == ("semantic", "get_entity", "unknown_alias")
    [s] = w.steps("get_entity")
    assert s["status"] == "error" and s["error_class"] == "semantic"
    assert s["output_hash"] == content_hash({"error": "unknown_alias"})


def test_3_6_windows_are_moved_back_and_aliases_inside_lists_too():
    proj = Projection(b"k")
    a = proj.ref("acc:x")
    w = {"from": "2020-01-06", "to": "2020-02-03"}
    assert inbound({"window": w, "refs": [a], "n": 3}, proj) == {"window": proj.clock.back_window(w), "refs": ["acc:x"], "n": 3}
    inside = Projection(b"k", outside=False)
    assert inbound({"window": w, "ref": "acc:x"}, inside) == {"window": w, "ref": "acc:x"}


@pytest.mark.parametrize("reply", [
    "", "not json", '["get_entity"]', '{"tool": "get_entity"}', '{"tool": "get_entity", "params": {}, "note": "hi"}',
    '{"tool": "get_entity", "params": {"n": 1.5}}', '{"tool": "Get Entity", "params": {}}',
    '{"tool": "get_entity", "params": []}', '{"tool": "get_entity", "params": {"n": NaN}}'])
def test_3_1_3_an_answer_that_is_not_one_typed_call_is_a_semantic_error(w, reply):
    w.say(reply)
    t = w.turn()
    assert (t.outcome, t.tool, t.code) == ("semantic", REPLY, "schema")
    [s] = w.steps(REPLY)
    assert s["error_class"] == "semantic" and s["phase"] == "investigating"
    assert s["output_hash"] == content_hash({"error": "schema"})


def test_parse_takes_exactly_one_call():
    assert parse('{"tool": "trace_funds", "params": {"max_hops": 2}}') == {"tool": "trace_funds",
                                                                            "params": {"max_hops": 2}}
    with pytest.raises(ToolError):
        parse('{"tool": "trace_funds", "params": {"max_hops": 2.0}}')


# ---------- 4 sections 4, 6, 7: whose turn ----------

def test_4_7_no_turn_outside_the_roles_state(w):
    assert w.turn("challenger").outcome == "not_its_turn"
    life = w.led.life(w.case)
    w.run.co.move(life, "I3")                                                    # investigating -> insufficient
    assert w.turn().outcome == "not_its_turn"
    assert w.steps("model_call") == []


def test_4_4_the_reserve_keeps_the_call_from_running_and_charges_nothing(w, monkeypatch):
    monkeypatch.setattr(w.run.co, "gate", lambda case_id, role, tool: "budget_reserved")
    w.say(call("get_entity", ref=w.alias("acc:boss")))
    t = w.turn()
    assert (t.outcome, t.tool) == ("budget_reserved", "get_entity")
    assert w.steps("get_entity") == [] and len(w.steps("model_call")) == 1


def test_4_4_a_spent_budget_stops_the_turn_before_the_model(w, monkeypatch):
    monkeypatch.setattr(w.run.co, "exhausted", lambda life, role: True)
    assert w.turn().outcome == "stopped" and w.steps() == []


def test_4_6_a_session_that_does_not_hold_the_lease_sends_nothing(w):
    assert w.run.co.acquire(w.case, "investigator", "someone-else")
    assert w.turn().outcome == "leased" and w.steps("model_call") == []


def test_8_G5_with_no_provider_in_force_no_session_opens():
    w = World(setup=BASE)
    assert w.turn().outcome == "no_model" and w.steps() == []


def test_8_G2_a_denied_send_leaves_no_step(w):
    w.turn()
    [name] = w.rt.sessions.values()
    w.gate.sessions[name].stopped = True
    before = len(w.steps())
    t = w.turn()
    assert (t.outcome, t.code) == ("denied", "session_stopped") and len(w.steps()) == before


def test_8_E1_the_next_turn_echoes_the_models_own_answers_in_order(w):
    w.say("first", "second", "")
    for _ in range(3):
        w.turn()
    turns = [[(m.role, m.text) for m in ms if m.role == "model"] for ms in w.model.seen]
    assert turns == [[], [("model", "first")], [("model", "first"), ("model", "second")]]


def test_8_G7_session_names_do_not_carry_the_case(w):
    w.turn()
    [name] = w.rt.sessions.values()
    assert w.case not in name and w.case.split(":", 1)[1] not in name


def test_4_6_one_session_per_role_is_kept_across_turns(w):
    w.turn()
    w.turn()
    assert len(w.rt.sessions) == 1 and len(w.gate.sessions) == 1


def test_8_P4_the_inside_model_gets_no_alias_back():
    w = World(model=Silent())
    alias = w.alias("acc:boss")
    w.rt.inside = Script(call("get_entity", ref=alias))                         # an alias means nothing inside
    got = w.rt.run(w.case, 4)
    assert (got[-1].outcome, got[-1].tool) == ("semantic", "get_entity")
    [s] = w.steps("get_entity")
    assert w.gate.tb.decode(s["input"]) == {"ref": alias} and s["status"] == "error"


def test_8_P4_inside_a_window_is_taken_as_written():
    w = {"from": "2020-01-06T10:00Z"}
    assert inbound({"window": w}, Projection(b"k", outside=False)) == {"window": w}


def test_run_stops_at_a_turn_that_could_not_run(w):
    assert w.run.co.acquire(w.case, "investigator", "someone-else")
    assert [t.outcome for t in w.rt.run(w.case, 5)] == ["leased"]
