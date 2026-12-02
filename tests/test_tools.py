"""The tool contract on a real ledger (part 3 sections 1 and 2; 3.T1, T2, T13, T31, T34)."""

import pytest

from evidentia.canon import fmt_time
from evidentia.ledger import Identity, Submission
from evidentia.tools import ReplayMismatch, error_class

from .casekit import AGENT, call, ponzi


@pytest.fixture(scope="module")
def world():
    return ponzi(cash=500_000, supplier=200_000)


def step_events(b, case="case:1"):
    return [e["payload"] for e in b.led.scan(type_="AgentStepRecorded") if e["payload"]["case_id"] == case]


def test_C7_every_call_is_recorded_before_it_returns_even_an_error(world):
    b, tb, _ = world
    before = len(step_events(b))
    ok = call(tb, "growth_curve")
    bad = call(tb, "trace_funds", ref="acc:p1")
    recorded = {s["step_id"]: s for s in step_events(b)}
    assert len(recorded) == before + 2
    assert recorded[ok["step_id"]]["output_hash"] == ok["output_hash"] and recorded[ok["step_id"]]["status"] == "ok"
    assert recorded[bad["step_id"]]["status"] == "error" and recorded[bad["step_id"]]["error_class"] == "semantic"


def test_T2_account_outside_the_scope_is_out_of_scope(world):
    _, tb, _ = world
    r = call(tb, "trace_funds", ref="acc:p1")
    assert (r["status"], r["error_class"], r["error"]) == ("error", "semantic", "out_of_scope")
    assert call(tb, "growth_curve", cluster="ent:other")["error"] == "out_of_scope"


def test_C3_accounts_outside_the_scope_show_as_references_and_period_sums_only(world):
    _, tb, _ = world
    rows = call(tb, "trace_funds", ref="acc:boss")["rows"]
    out = [r for r in rows if r["to_unit"] == "acc:p0"]
    assert out and all(r["first_at"] is None and r["rail"] is None and r["period"] is not None for r in out)
    assert "acc:p0" in call(tb, "trace_funds", ref="acc:boss")["scope_gaps"]


def test_C9_window_longer_than_the_limit_is_refused(world):
    _, tb, _ = world
    assert call(tb, "growth_curve", window={"from": "2025-01-01", "to": "2026-06-01"})["error"] == "window_too_long"


def test_limits_on_hops_and_seeds(world):
    _, tb, _ = world
    assert call(tb, "trace_funds", ref="acc:boss", max_hops=5)["error"] == "limit"
    assert call(tb, "resolve_cluster", seed_refs=["acc:boss"] * 21)["error"] == "limit"


def test_Q6_agent_cannot_pick_the_peer_group(world):
    _, tb, _ = world
    assert call(tb, "counterparty_profile", peer_group={"account_type": "wallet"})["error"] == "peer_group_is_chosen_by_rule"


def test_C5_C6_view_is_the_largest_rows_plus_the_rest_and_handles_are_per_row():
    b, tb, _ = ponzi(view_rows=3)
    r = call(tb, "counterparty_profile")
    full = tb.replay(next(s for s in step_events(b) if s["step_id"] == r["step_id"])).rows
    assert r["truncated_view"] and len(r["rows"]) == 4 and r["rows"][-1]["rest"]
    shown = sorted((x["amount"] for x in r["rows"][:3]), reverse=True)
    assert shown == sorted((x["amount"] for x in full), reverse=True)[:3]
    assert r["rows"][-1]["amount"] == sum(x["amount"] for x in full) - sum(shown)
    assert len(set(r["handle"])) == 3 and all(h.startswith("ev_") for h in r["handle"])


def test_C6_empty_result_has_an_empty_handle(world):
    _, tb, _ = world
    r = call(tb, "find_shared_links", ref="acc:boss")
    assert r["rows"] == [] and r["handle"][0].startswith("ev_empty_")


def test_C4_columns_above_the_reader_label_are_dropped_not_blanked(world):
    _, tb, _ = world
    r = call(tb, "growth_curve", s_max=1)
    assert "new_payers" in r["rows"][0]
    r = call(tb, "counterparty_net_position", s_max=1)
    assert "unit" not in r["rows"][0] and "in" in r["rows"][0]


def test_C10_rows_follow_the_row_key(world):
    _, tb, _ = world
    rows = call(tb, "counterparty_net_position")["rows"]
    keys = [(r["unit"], r["period"]) for r in rows]
    assert keys == sorted(keys)


def test_C8_core_and_validator_calls_are_not_charged(world):
    _, tb, _ = world
    assert call(tb, "growth_curve")["charged"]
    assert not tb.call(agent_id="validator", agent_version="1", case_id="case:1", tool="growth_curve", params={})["charged"]


def test_T1_replay_after_30_days_of_new_data_gives_the_same_hash():
    b, tb, _ = ponzi()
    calls = [call(tb, t, **p) for t, p in (("trace_funds", {"ref": "acc:boss"}), ("source_of_funds", {}),
                                           ("counterparty_net_position", {}), ("growth_curve", {}), ("counterparty_profile", {}))]
    for _ in range(30):
        b.pay("acc:p1", "acc:boss", 123_000)
        b.pay("acc:boss", "acc:p2", 77_000)
        b.days(1)
    steps = {s["step_id"]: s for s in step_events(b)}
    for c in calls:
        assert tb.replay(steps[c["step_id"]]).step_id == c["step_id"]          # raises on a different hash
    now = tb.replay(steps[calls[3]["step_id"]], offset=b.led.head()["ledger_offset"])
    assert now.rows != tb.replay(steps[calls[3]["step_id"]]).rows                 # the new data is really there


def test_T35_a_tool_that_answers_differently_is_a_replay_mismatch(world):
    b, tb, _ = world
    r = call(tb, "growth_curve")
    step = next(s for s in step_events(b) if s["step_id"] == r["step_id"])
    real = tb._t_growth_curve
    tb._t_growth_curve = lambda case, params, offset: (real(case, params, offset)[0][1:], {}, 0)
    try:
        with pytest.raises(ReplayMismatch):
            tb.replay(step)
    finally:
        tb._t_growth_curve = real


def test_T13_n_tried_counts_distinct_parameter_sets():
    b, tb, _ = ponzi(weeks=3)
    at = b.led.head()["ledger_offset"]
    for i in range(40):
        call(tb, "growth_curve", window={"from": f"2026-04-{1 + i % 28:02d}", "to": f"2026-06-{1 + i // 28:02d}"}, as_of=at)
    call(tb, "growth_curve", window={"from": "2026-04-01", "to": "2026-06-01"}, as_of=at)      # the same set again
    assert tb.n_tried("case:1", "growth_curve") == 40


def test_T31_overflow_on_a_huge_shop_is_external_induced_not_semantic():
    assert error_class("context_overflow", truncated=True, parties=4000) == "external_induced"
    assert error_class("context_overflow", truncated=True, parties=50) == "semantic"
    assert error_class("refused", external_input=True) == "external_induced"
    assert error_class("timeout") == error_class("stale_case") == "infra"
    assert error_class("out_of_scope") == "semantic"


def test_T34_the_challenger_does_not_get_the_investigators_prose(world):
    b, tb, _ = world
    first = b.led.scan(1, 1)[0]["id"]
    last = b.led.db.execute("SELECT MAX(ledger_offset) FROM ev_case WHERE case_id='case:1'").fetchone()[0]
    hyp = {"hypothesis_id": "hyp:x", "case_id": "case:1", "statement": "nguoi van hanh tra lai bang tien nguoi moi",
           "statement_template": "tpl:1", "hypothesis_kind": "typology", "typology_id": "typology:ponzi"}
    b.led.append([Submission("HypothesisProposed", hyp, fmt_time(b.clock.now_us()), "inferred", derived_from=[first])],
                 Identity("agent", AGENT["agent_id"], "agent-runtime"), {"case:1": last})

    def statement(role):
        rows = call(tb, "get_case", role=role)["rows"]
        h = next(r for r in rows if r["type"] == "HypothesisProposed")
        return h["payload"].get("statement")

    assert statement("investigator") == hyp["statement"]
    assert statement("challenger") is None


def test_funding_rows_cover_every_method_and_split_payouts(world):
    _, tb, _ = world
    sid = call(tb, "source_of_funds")["step_id"]
    rows = tb.replay(next(s for s in step_events(world[0]) if s["step_id"] == sid)).rows
    assert {r["method"] for r in rows} == {"pro_rata", "fifo", "operator_net_first"}
    by = {}
    for r in rows:
        by[(r["method"], r["payout"])] = by.get((r["method"], r["payout"]), 0) + r["amount"]
    payouts = {p for _, p in by}
    for m in ("pro_rata", "fifo", "operator_net_first"):           # every payout is split in full under every method
        assert {by[(m, p)] for p in payouts} <= {300_000, 500_000, 200_000}


def test_growth_curve_counts_new_payers_once(world):
    _, tb, _ = world
    rows = call(tb, "growth_curve")["rows"]
    assert [r["new_payers"] for r in rows] == [4, 1, 1, 1, 1, 1, 1, 1]
    assert sum(r["new_payers"] for r in rows) == 11


def test_netpos_matches_what_each_payer_paid_and_got(world):
    _, tb, _ = world
    rows = call(tb, "counterparty_net_position")["rows"]
    p0 = [r for r in rows if r["unit"] == "party:p0"]
    circ = sum(r["circular_in"] for r in p0)
    assert circ > 0                                                # p0 paid back in what it had received (part 2 section 5)
    assert sum(r["in"] for r in p0) + circ == 8 * 1_000_000 and sum(r["out"] for r in p0) + circ == 7 * 300_000
    assert p0[-1]["cum_net"] == sum(r["out"] - r["in"] for r in p0) and p0[0]["is_depositor"]


def test_cash_is_blind_money_in_the_coverage_of_a_trace(world):
    b, tb, _ = world
    sid = call(tb, "trace_funds", ref="acc:boss", max_hops=1)["step_id"]
    meta = tb.replay(next(s for s in step_events(b) if s["step_id"] == sid)).meta
    assert meta["coverage"]["blind"] == 8 * 500_000 and "cash:atm" not in meta["coverage"]["visible"]


def test_round_amounts_are_counted_by_the_round_unit():
    b, tb, _ = ponzi(weeks=2)
    from .casekit import open_case, record_cluster
    b.pay("acc:p0", "acc:boss", 123_456)
    record_cluster(b, ["boss"], cid="ent:T")
    open_case(b, "case:2", ["acc:boss"], b.led.scan(type_="CaseOpened")[0]["payload"]["scope"]["window"]["from"], b.now(), cid="ent:T")
    rows = {r["unit"]: r for r in call(tb, "counterparty_profile", case_id="case:2")["rows"]}
    assert rows["party:p0"]["count"] - rows["party:p0"]["round_count"] == 1
