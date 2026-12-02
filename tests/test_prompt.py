"""What the agent's model reads (part 8 sections 2 and 3.1, part 3 section 1.1, part 4 section 6) and the random fake
model of the scenario layer C (10 section 5.1)."""

import itertools
from collections import Counter

import pytest

from evidentia import fakes
from evidentia import prompt as pr
from evidentia.gate import Refused, Segment, Value
from evidentia.projection import Projection
from evidentia.runtime import KEEP_RESULTS, RESUME_STEPS, Runtime, parse
from evidentia.templates import TEMPLATES
from evidentia.tools import Toolbox, ToolError

from .test_runtime import Script, World, call


@pytest.fixture
def w():
    return World(model=Script())


def text_of(w, segs):
    w.gate.open_session(session="probe", case_id=w.case, role="investigator")
    return w.gate.build(w.case, w.gate.sessions["probe"], segs)[0]


def run_tool(w, tool, **params):
    return w.gate.tb.call(agent_id="agent:investigator", agent_version="v", case_id=w.case, tool=tool, params=params)


# ---------- the opening (8 section 2, 3.1) ----------

def test_8_2_the_opening_names_the_scope_by_alias_and_the_packs_by_name(w):
    segs = w.rt.prompt.opening(w.case)
    assert [s.template_id for s in segs] == ["case.account", "case.window", "pack.typology"]
    text = text_of(w, segs)
    assert f"Account {w.alias('acc:boss')} is in" in text and "acc:" not in text
    assert "Typology ponzi version 1 is published" in text                    # S0 goes as it is (3.1)
    opened = w.led.case_events(w.case)[0]["payload"]["scope"]["window"]["from"]
    assert w.gate.projection(w.case).clock.show(opened) in text and opened[:16] not in text


def test_3_1_an_S0_reference_goes_as_it_is_and_an_S2_one_by_alias(w):
    pub = w.led.scan(type_="TypologyPublished")[0]["id"]
    assert w.gate.value(w.case, "pack", Value("enum", pub, "typology_id")) == ("ponzi", "enum")
    with pytest.raises(Refused):
        w.gate.value(w.case, "pack", Value("alias", pub, "typology_id"))
    opened = w.led.case_events(w.case)[0]["id"]
    assert w.gate.value(w.case, "case", Value("alias", opened, "scope.accounts.0")) == (w.alias("acc:boss"), "alias")
    assert w.gate.value(w.case, "case", Value("enum", opened, "policy_version"))[0] == "policy:demo:1"


@pytest.mark.parametrize("bad", ["Ponzi", "ponzi typology", "a" * 41, "x:" * 5 + "y"])
def test_3_1_an_S0_reference_that_is_not_a_plain_name_is_refused(w, bad):
    from evidentia.catalog import T
    with pytest.raises(Refused):
        w.gate._leaf(w.case, 0, T("ref", "Typology"), bad)


def test_3_1_indicator_ids_are_a_packs_own_names():
    p = Projection(b"k")
    assert p.cell("R_indicator", "indicator_id", "ponzi:I1") == "ponzi:I1"
    for bad in ("ponzi I1", "ponzi:I1:x", "Ponzi:I1", "ponzi:1"):
        with pytest.raises(ToolError):
            p.cell("R_indicator", "indicator_id", bad)


# ---------- what a call gave (3.C5, 3.C6) ----------

def test_3_C5_a_result_shows_its_largest_rows_by_money_each_with_its_handle(w):
    got = run_tool(w, "trace_funds", ref="acc:boss")
    rows = w.gate.rows_of(w.case)
    mine = [h for h in rows if h.startswith("ev_") and h in {Toolbox.handle(got["step_id"], i) for i in range(500)}]
    assert len(mine) > pr.PROMPT_ROWS
    named, *segs = w.rt.prompt.result(w.case, got["step_id"])
    assert named.template_id == "returns.step"
    assert len(segs) == pr.PROMPT_ROWS and {s.template_id for s in segs} == {"rows.flow"}
    shown = [s.values[-1].ref for s in segs]
    assert all(s.values[-1].column == "handle" for s in segs)
    kept = min(rows[h][1]["amount"] for h in shown)
    assert all(rows[h][1]["amount"] <= kept for h in mine if h not in shown)
    place = [Toolbox.handle(got["step_id"], i) for i in range(500)]
    assert shown == sorted(shown, key=place.index)                              # in the result's own order


def test_8_2_indicators_go_as_states(w):
    got = run_tool(w, "score_typology", typology_id="ponzi")
    _, *segs = w.rt.prompt.result(w.case, got["step_id"])
    assert {s.template_id for s in segs} == {"indicators.state"} and len(segs) == 8
    assert "Indicator ponzi:I1 is " in text_of(w, segs)


@pytest.mark.parametrize(("tool", "params", "want"), [
    ("find_shared_links", {"ref": "acc:boss"}, "returns.empty"),
    ("get_entity", {"ref": "acc:boss"}, "returns.hidden"),
    ("get_entity", {"ref": "acc:nobody"}, "returns.call")])
def test_8_2_a_call_with_nothing_to_show_says_why(w, tool, params, want):
    got = run_tool(w, tool, **params)
    named = [] if want == "returns.call" else ["returns.step"]                    # a failed call has no rows to cite
    assert [s.template_id for s in w.rt.prompt.result(w.case, got["step_id"])] == [*named, want]


def test_8_2_an_answer_that_called_nothing_says_so(w):
    assert [s.template_id for s in w.rt.prompt.result(w.case, None)] == ["returns.none"]
    assert [s.template_id for s in w.rt.prompt.result(w.case, "step:nothing")] == ["returns.none"]


def test_8_G3_a_row_the_gate_would_refuse_is_left_out_not_the_whole_send(w, monkeypatch):
    got = run_tool(w, "growth_curve")
    full = w.rt.prompt.result(w.case, got["step_id"])
    bad = full[1].values[-1].ref
    real = w.gate.value

    def value(case_id, kind, v):
        if v.ref == bad:
            raise Refused("not_projectable")
        return real(case_id, kind, v)
    monkeypatch.setattr(w.gate, "value", value)
    assert w.rt.prompt.result(w.case, got["step_id"]) == [full[0], *full[2:]]


def test_8_G3_a_result_with_no_row_that_fits_is_hidden(w, monkeypatch):
    got = run_tool(w, "growth_curve")
    monkeypatch.setattr(w.gate, "value", lambda *a: (_ for _ in ()).throw(Refused("x")))
    assert [s.template_id for s in w.rt.prompt.result(w.case, got["step_id"])] == ["returns.hidden"]


def test_every_row_segment_fills_its_template():
    for rt, (tid, cols) in pr.ROW_SEGMENTS.items():
        assert TEMPLATES[tid].slots == len(cols), rt


# ---------- the conversation (8.E1, 4 section 6) ----------

def test_8_E1_each_answer_is_followed_by_what_it_gave_and_old_results_are_dropped(w):
    w.say(*[call("growth_curve", period=7)] * 4)
    for _ in range(4):
        w.turn()
    session = next(iter(w.rt.sessions.values()))
    segs = w.rt._segments(w.case, session, "investigator")
    echoes = [i for i, s in enumerate(segs) if not isinstance(s, Segment)]
    after = [segs[i + 1].template_id for i in echoes]
    assert after == ["returns.dropped"] * (4 - KEEP_RESULTS) + ["returns.step"] * KEEP_RESULTS
    assert [segs[i + 2].template_id for i in echoes[-KEEP_RESULTS:]] == ["rows.period"] * KEEP_RESULTS
    roles = [m.role for m in w.model.seen[-1]]
    assert roles[0] == roles[-1] == "user" and all(a != b for a, b in itertools.pairwise(roles))


def test_4_6_a_new_session_starts_from_the_ledger_with_no_echo(w):
    w.say(call("growth_curve", period=7), call("counterparty_net_position", period=7), call("growth_curve", period=30))
    for _ in range(3):
        w.turn()
    fresh = Runtime(w.run.co, w.gate)
    segs = fresh._segments(w.case, "new", "investigator")
    assert all(isinstance(s, Segment) for s in segs)
    kinds = [s.template_id for s in segs if s.template_id.startswith("rows.")]
    assert kinds[0] == "rows.netpos" and kinds[-1] == "rows.period" and "rows.netpos" in kinds
    assert len(fresh._resume(w.case, "investigator")) == RESUME_STEPS


def test_4_6_resume_reads_only_the_roles_own_good_calls_of_this_visit(w):
    w.say(call("growth_curve", period=7), call("get_entity", ref="acc_" + "b" * 10))
    w.turn()
    w.turn()
    [good] = [s["step_id"] for s in w.steps("growth_curve")]
    assert Runtime(w.run.co, w.gate)._resume(w.case, "investigator") == [good]
    assert Runtime(w.run.co, w.gate)._resume(w.case, "challenger") == []


# ---------- the random fake (10 section 5.1, layer C) ----------

def test_C_the_random_model_answers_with_schema_valid_calls_on_what_it_read():
    m = fakes.Random(7)
    text = "Account acc_abcdefghij is in the scope. Typology ponzi version 1 is published"
    calls = [parse(m(text).text) for _ in range(200)]
    tools = Counter(c["tool"] for c in calls)
    assert set(tools) == set(fakes.Random.TOOLS)
    refs = {c["params"].get("ref") for c in calls} - {None}
    assert refs == {"acc_abcdefghij"}
    assert {c["params"]["typology_id"] for c in calls if c["tool"] == "score_typology"} == {"ponzi"}


def test_C_the_random_model_is_seeded():
    a, b = fakes.Random(3), fakes.Random(3)
    assert [a("x").text for _ in range(20)] == [b("x").text for _ in range(20)]
    c = fakes.Random(4)
    assert [c("x").text for _ in range(20)] != [fakes.Random(3)("x").text for _ in range(20)]


@pytest.mark.parametrize("seed", [0, 1, 2])
def test_C_on_a_plain_ponzi_the_random_model_reads_and_the_case_reaches_people(seed):
    w = World(model=fakes.Random(seed))
    got = w.rt.run(w.case, 80)
    assert "denied" not in {t.outcome for t in got}                             # every prompt passed the gate
    assert any(t.outcome == "ok" for t in got)
    w.run.co.tick(w.case)
    assert w.led.life(w.case).status == "under_review"
    assert [e for e in w.led.case_events(w.case) if e["type"] == "DossierSubmitted"]


def test_3_C5_with_more_rows_than_shown_the_largest_by_money_are_kept_in_their_own_order(w, monkeypatch):
    monkeypatch.setattr(pr, "PROMPT_ROWS", 3)
    got = run_tool(w, "counterparty_profile")
    amounts = [1, 9, 5, 7, 3]
    rows = {Toolbox.handle(got["step_id"], i): ("R_cp", {"unit": "acc:boss", "role": "payer", "amount": a,
                                                         "count": 1, "round_share": "0"})
            for i, a in enumerate(amounts)}
    monkeypatch.setattr(w.gate, "rows_of", lambda case_id: rows)
    shown = [s.values[-1].ref for s in w.rt.prompt.result(w.case, got["step_id"])[1:]]
    assert shown == [Toolbox.handle(got["step_id"], i) for i in (1, 2, 3)]                # 9, 5, 7 in place order


def test_8_G3_an_opening_segment_the_gate_would_refuse_is_left_out(w, monkeypatch):
    real = w.gate.value

    def value(case_id, kind, v):
        if kind == "pack":
            raise Refused("not_t3")
        return real(case_id, kind, v)
    monkeypatch.setattr(w.gate, "value", value)
    assert [s.template_id for s in w.rt.prompt.opening(w.case)] == ["case.account", "case.window"]


def test_6_Q13_the_opening_names_the_pack_version_of_the_round_only(w):
    from evidentia.ledger import Identity, Submission
    pub = w.led.scan(type_="TypologyPublished")[0]
    w.led.append([Submission("TypologyPublished", pub["payload"] | {"version": 2}, w.r.b.now(), "attested")],
                 Identity("human", "u:demo:1", "u:demo:1"))
    text = text_of(w, w.rt.prompt.opening(w.case))
    assert "Typology ponzi version 1 is" in text and "version 2" not in text


def test_4_6_a_running_session_does_not_start_again_from_the_ledger(w):
    w.say(call("growth_curve", period=7), call("growth_curve", period=30))
    w.turn()
    w.turn()
    session = next(iter(w.rt.sessions.values()))
    segs = w.rt._segments(w.case, session, "investigator")
    first_echo = next(i for i, s in enumerate(segs) if not isinstance(s, Segment))
    assert [s.template_id for s in segs[:first_echo]] == ["system.investigate", "case.account", "case.window",
                                                          "pack.typology"]
