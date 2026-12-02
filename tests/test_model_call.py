"""A turn with an outside model leaves a model_call step that the gate log can be checked against (4.Q1, 8.L4, 8.D5),
and the ledger takes model_call fields only where the catalogue's rule lines allow them (1.W11)."""

import pytest

from evidentia.canon import content_hash
from evidentia.gate import Echo, Reply
from evidentia.gatelog import AUDIT, cross_check, mac
from evidentia.models import model_turn
from evidentia.tools import ToolError

from .test_gate import SYSTEM, AutoGate, Echoer, key_of, world

AGENT = {"agent_id": "agent:inv", "agent_version": "v1"}


@pytest.fixture
def w():
    b, tb = world()
    out = Echoer()
    return b, tb, AutoGate(b.led, tb, key_of, out), out


def turn(g, tb, *segs, session="s"):
    return model_turn(g, tb, session=session, case_id="case:1", segments=list(segs), **AGENT)


def calls(tb):
    return [s for s in tb.steps("case:1") if s["tool"] == "model_call"]


def base_step(tb):
    p = {k: v for k, v in tb.steps("case:1")[0].items() if not k.startswith("_")}
    return p | {"step_id": "step:" + content_hash([len(tb.steps("case:1"))])[:32]}


# ---------- one turn ----------

def test_8_L4_a_sent_turn_leaves_a_step_with_the_line_it_went_on(w):
    b, tb, g, _ = w
    got = turn(g, tb, SYSTEM)
    [st] = calls(tb)
    [ln] = g.log.lines(AUDIT)
    assert st["step_id"] == got["step_id"] and st["status"] == "ok" and st.get("error_class") is None
    assert st["gate_seq"] == ln["seq"] == 1 and st["prompt_hmac"] == ln["content_hmac"]
    assert st["tokens_in"] == ln["tokens"] and st["tokens_out"] == 1          # "ok": 2 bytes, one token
    assert st["output_hash"] == got["reply_hmac"] and st["agent_id"] == "agent:inv" and st["phase"] == "investigating"
    assert got["reply_hmac"] == mac(key_of("case:1"), "ok") != got["prompt_hmac"]
    assert tb.decode(st["input"]) == {"model": "test/model-x"}                  # 8.D5
    assert cross_check(b.led, g.log) == {"missing_in_log": [], "missing_in_ledger": [], "mismatch": []}


def test_4_Q1_the_providers_own_token_count_wins_over_the_estimate(w):
    _, tb, g, _ = w
    g.transport = lambda text, provider, thinking=(): Reply("x" * 40, tokens_in=123, tokens_out=7)
    turn(g, tb, SYSTEM)
    g.transport = lambda text, provider, thinking=(): Reply("x" * 40)
    turn(g, tb, SYSTEM)
    a, c = calls(tb)
    assert (a["tokens_in"], a["tokens_out"]) == (123, 7)
    assert c["tokens_out"] == 10 and c["tokens_in"] == g.log.lines(AUDIT)[1]["tokens"]


def test_8_L4_a_provider_that_fails_leaves_an_error_step_with_no_tokens_out(w):
    b, tb, g, _ = w

    def down(text, provider, thinking=()):
        raise TimeoutError
    g.transport = down
    got = turn(g, tb, SYSTEM)
    [st] = calls(tb)
    assert got["decision"] == "failed" and st["step_id"] == got["step_id"]
    assert st["status"] == "error" and st["error_class"] == "infra" and st["tokens_out"] == 0
    assert st["output_hash"] == content_hash({"error": "provider_error"}) and st["tokens_in"] > 0
    assert cross_check(b.led, g.log) == {"missing_in_log": [], "missing_in_ledger": [], "mismatch": []}


def test_8_L4_a_denied_send_called_no_model_and_leaves_no_step(w):
    b, tb, g, out = w
    got = turn(g, tb, Echo(3))
    assert got == {"decision": "denied", "code": "unknown_turn"} and calls(tb) == [] and out.sent == []
    assert cross_check(b.led, g.log) == {"missing_in_log": [], "missing_in_ledger": [], "mismatch": []}


def test_8_T21_a_step_the_ledger_never_got_shows_in_the_cross_check(w, monkeypatch):
    b, tb, g, _ = w
    turn(g, tb, SYSTEM)

    def refuse(payload, agent_id):
        raise ToolError("infra", "W2")
    monkeypatch.setattr(tb, "_record", refuse)
    with pytest.raises(ToolError):
        turn(g, tb, SYSTEM)
    assert cross_check(b.led, g.log)["missing_in_ledger"] == [2]


def test_4_the_budget_counts_model_tokens_from_the_ledger_and_not_as_tool_calls(w):
    _, tb, g, _ = w
    for _ in range(3):
        turn(g, tb, SYSTEM)
    steps = calls(tb)
    assert len(steps) == 3 and len({s["step_id"] for s in steps}) == 3
    assert sum(s["tokens_in"] + s["tokens_out"] for s in steps) == sum(ln["tokens"] + 1 for ln in g.log.lines(AUDIT))


# ---------- 1.W11: the rule lines of AgentStepRecorded ----------

@pytest.mark.parametrize("drop", ["tokens_in", "tokens_out", "prompt_hmac"])
def test_1_W11_a_model_call_without_its_fields_is_refused(w, drop):
    _, tb, _, _ = w
    p = base_step(tb) | {"tool": "model_call", "tokens_in": 5, "tokens_out": 1, "prompt_hmac": "a" * 64}
    del p[drop]
    with pytest.raises(ToolError, match="W11"):
        tb._record(p, "agent:inv")


@pytest.mark.parametrize("field,value", [("tokens_in", 5), ("tokens_out", 0), ("prompt_hmac", "a" * 64),
                                         ("gate_seq", 1)])
def test_1_W11_no_other_step_carries_model_call_fields(w, field, value):
    _, tb, _, _ = w
    with pytest.raises(ToolError, match="W11"):
        tb._record(base_step(tb) | {field: value}, "agent:inv")


def test_1_W11_a_failed_model_call_produced_no_tokens(w):
    _, tb, _, _ = w
    p = base_step(tb) | {"tool": "model_call", "tokens_in": 5, "tokens_out": 3, "prompt_hmac": "a" * 64,
                         "status": "error", "error_class": "infra"}
    with pytest.raises(ToolError, match="W11"):
        tb._record(p, "agent:inv")
    tb._record(p | {"tokens_out": 0}, "agent:inv")


def test_1_W11_an_inside_model_call_has_no_gate_seq_and_is_taken(w):
    _, tb, _, _ = w
    tb.record_model_call(case_id="case:1", phase="investigating", prompt_hmac="b" * 64, tokens_in=9, tokens_out=2,
                         status="ok", error_class=None, output_hash="c" * 64, gate_seq=None, model="inside/llama",
                         **AGENT)
    [st] = calls(tb)
    assert "gate_seq" not in st and st["tokens_in"] == 9
