"""Nguồn K6: chỉ đọc sổ thô và đặc tả; không gọi thuật toán điều tra của lõi."""

import re
from dataclasses import FrozenInstanceError, replace
from fractions import Fraction
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from evidentia.canon import fmt_time
from evidentia.ledger import Ledger, WriteRejected
from evidentia_gen import SimulatedClock
from evidentia_gen.background import DAY, WEEK, BackgroundPopulation, load_background_policy
from evidentia_gen.commerce import load_commerce_policy
from evidentia_gen.k6 import K6Source, load_k6_policy
from evidentia_gen.population import PopulationComposition

SPEC = Path(__file__).resolve().parents[2] / "docs/dac-ta/kich-ban.yaml"
PEOPLE = 60


def build(path=":memory:", *, seed=31, attach=True, weeks=4, people=PEOPLE, background=None, **changes):
    policy = replace(load_background_policy(), **({"population": people, "background_weeks": 2,
                                                   "scenario_weeks": weeks} | (background or {})))
    ledger = Ledger(path, institution_id="inst:synthetic", ledger_kind="synthetic",
                    clock=SimulatedClock(policy.setup_start), seed=str(seed).encode())
    world = BackgroundPopulation(seed, ledger, policy, composition=PopulationComposition(people, 2, 1),
                                 commerce=load_commerce_policy())
    config = replace(load_k6_policy(SPEC), **({"payers_min": 2, "payers_max": 4, "amount_min": 1000,
                                               "amount_max": 5000, "amount_step": 1000} | changes))
    source = K6Source(world, config, key="source/6") if attach else None
    return ledger, world, source, config


def moves(ledger, after=0, until=None):
    return [e for e in ledger.scan(after + 1, until, "TransferInitiated")]


def test_S1_K6_each_period_strangers_pay_once_and_98_percent_leaves_in_the_same_period():
    ledger, world, source, config = build()
    try:
        mine = world.residents[source.collector].account
        start = world.policy.scenario_start
        seen: set[str] = set()
        for k in range(world.policy.scenario_weeks):
            before = ledger.head()["ledger_offset"]
            world.advance(start + (k + 1) * WEEK - 1)
            period = [e["payload"] for e in moves(ledger, before)]
            incoming = [p for p in period if p["to_ref"] == mine]
            payers = {world.residents[i].account for i in source.payers[k]}
            assert config.payers_min <= len(source.payers[k]) == source.count(k) <= config.payers_max
            got = [p for p in incoming if p["from_ref"] in payers]
            assert sorted(p["from_ref"] for p in got) == sorted(payers)                      # each once
            assert {p["amount"] for p in got} <= set(range(1000, 5001, 1000))
            assert not payers & seen
            seen |= payers
            collected = sum(p["amount"] for p in got)
            assert collected == source.collected(k) > 0
            cash, outside = source.drained(k)
            assert cash + outside == int(collected * Fraction(98, 100))
            assert cash == int(cash + outside) // 2
            out_cash = [p for p in period if p["from_ref"] == mine and p["rail"] == "cash"]
            assert sum(p["amount"] for p in out_cash) >= cash
            out_ext = [p for p in period if p["from_ref"] == mine and p["rail"] == "interbank_fast"]
            assert sum(p["amount"] for p in out_ext) == outside and len(out_ext) == config.destinations
        assert ledger.verify_chain()
    finally:
        ledger.db.close()


def test_S1_K6_a_payer_had_never_moved_money_with_the_collector_before_paying():
    ledger, world, source, _ = build()
    try:
        world.advance(world.policy.end)
        mine = world.residents[source.collector].account
        scanned = moves(ledger)
        for k, chosen in enumerate(source.payers):
            plan = fmt_time(world.policy.scenario_start + k * WEEK + 3600 * 10**6)
            for i in chosen:
                acc = world.residents[i].account
                assert not [e for e in scanned if e["occurred_at"] < plan and
                            {e["payload"]["from_ref"], e["payload"]["to_ref"]} == {acc, mine}], (k, i)
    finally:
        ledger.db.close()


def test_S1_K6_the_number_of_payers_varies_over_the_whole_range():
    ledger, _, source, config = build()
    try:
        assert {source.count(k) for k in range(60)} == set(range(config.payers_min, config.payers_max + 1))
    finally:
        ledger.db.close()


def test_S4_K6_a_retried_plan_keeps_the_payers_it_chose():
    ledger, world, source, _ = build(weeks=1)
    try:
        world.advance(world.policy.scenario_start + DAY)
        chosen = list(source.payers)
        source._plan(0)
        assert source.payers == chosen
        world.advance(world.policy.end)
        assert source.payers == chosen
    finally:
        ledger.db.close()


def test_S3_K6_everyone_in_the_case_has_a_background_life_before_and_during():
    ledger, world, source, _ = build()
    try:
        world.advance(world.policy.end)
        start = fmt_time(world.policy.scenario_start)
        case = {source.collector, *(i for c in source.payers for i in c)}
        assert case <= set(world.layout.individuals)
        scanned = moves(ledger)
        for i in case:
            account = world.residents[i].account
            own = [e for e in scanned if e["payload"]["from_ref"] == account]
            assert any(e["occurred_at"] < start for e in own), i
            assert any(e["occurred_at"] >= start for e in own), i
        assert len(ledger.scan(type_="AccountOpened")) == PEOPLE + 1
    finally:
        ledger.db.close()


def test_S2_S4_K6_writes_world_events_only_and_names_no_case():
    ledger, world, _, _ = build()
    try:
        world.advance(world.policy.end)
        events = ledger.scan()
        assert all(ledger.cat.spec(e["type"])[0].family == "world" for e in events)
        text = str([e["payload"] for e in events]).lower()
        assert not re.search(r"\bk6\b|source/6|elsewhere|collector|stranger", text)    # ids are hex or ULIDs
        people = {r.account for r in world.residents}
        assert all(e["payload"]["balance_after"] >= 0 for e in ledger.scan(type_="PostingRecorded")
                   if e["payload"]["account_id"] in people)
    finally:
        ledger.db.close()


@given(seed=st.integers(0, 20))
@settings(max_examples=3, deadline=None)
def test_S8_K6_advance_partition_matches(seed):
    heads = []
    for split in (False, True):
        ledger, world, _, _ = build(seed=seed, weeks=2)
        try:
            if split:
                world.advance(world.policy.scenario_start + 2 * DAY + 7)
            world.advance(world.policy.end)
            heads.append(ledger.head())
        finally:
            ledger.db.close()
    assert heads[0] == heads[1]


def test_S8_K6_repeated_sqlite_and_keys_bytes(tmp_path):
    for name in ("a", "b"):
        ledger, world, _, _ = build(tmp_path / name, weeks=2)
        try:
            with ledger.group():
                if name == "b":
                    world.advance(world.policy.scenario_start + WEEK + 3 * DAY)
                world.advance(world.policy.end)
        finally:
            ledger.db.close()
    assert (tmp_path / "a").read_bytes() == (tmp_path / "b").read_bytes()
    assert (tmp_path / "a.keys").read_bytes() == (tmp_path / "b.keys").read_bytes()


def test_S4_K6_reads_the_specification_numbers_and_rejects_a_changed_sentence(tmp_path):
    policy = load_k6_policy(SPEC)
    assert (policy.payers_min, policy.payers_max, policy.out_share) == (8, 20, Fraction(98, 100))
    text = SPEC.read_text(encoding="utf-8")
    path = tmp_path / "spec.yaml"
    path.write_text(text.replace("8–20 người lạ", "5–9 người lạ").replace("98% ra", "90% ra"), encoding="utf-8")
    changed = load_k6_policy(path)
    assert (changed.payers_min, changed.payers_max, changed.out_share) == (5, 9, Fraction(9, 10))
    path.write_text(text.replace("trả một lần", "trả nhiều lần"), encoding="utf-8")
    with pytest.raises(ValueError, match="K6 ops"):
        load_k6_policy(path)


@pytest.mark.parametrize("changes", [{"amount_min": 0}, {"version": 2}, {"payers_min": 30},
                                     {"amount_min": 9000, "amount_max": 1000}, {"drain_day": 3},
                                     {"plan_hour": 24}, {"cash_share": Fraction(3, 2)}, {"out_share": 0.98}])
def test_S4_K6_invalid_policy_rejected(changes):
    with pytest.raises(ValueError):
        replace(load_k6_policy(SPEC), **changes)


def test_S4_K6_attaches_once_before_the_background_runs_and_needs_enough_people():
    ledger, world, _, config = build()
    try:
        with pytest.raises(ValueError, match="already"):
            K6Source(world, config, key="source/7")
    finally:
        ledger.db.close()
    ledger, world, _, config = build(attach=False)
    try:
        world.advance(world.policy.setup_start + DAY)
        with pytest.raises(ValueError, match="before background"):
            K6Source(world, config, key="source/6")
    finally:
        ledger.db.close()
    with pytest.raises(ValueError, match="not enough"):
        build(payers_min=20, payers_max=20)


def test_S8_K6_a_different_seed_picks_a_different_case():
    picks = []
    for seed in (31, 32):
        ledger, world, source, _ = build(seed=seed, weeks=1)
        world.advance(world.policy.scenario_start + DAY)
        picks.append((source.collector, source.payers))
        ledger.db.close()
    assert picks[0] != picks[1]


def test_S1_K6_too_few_strangers_for_a_period_stops_the_source_instead_of_choosing_fewer():
    # Cấu hình Long dựng ở #101: 41 cá nhân sống 8 tuần nền, 6 khoản chi mỗi tuần, kỳ 0 cần 9 người lạ.
    ledger, world, source, _ = build(people=44, weeks=2, payers_min=9, payers_max=9,
                                     background={"background_weeks": 8, "payments_min": 6, "payments_max": 6})
    try:
        assert len(world.layout.individuals) == 41
        with pytest.raises(ValueError, match="K6 period 0 needs 9 strangers"):
            world.advance(world.policy.end)
        assert source.payers == []
        assert not [e for e in moves(ledger) if e["payload"]["to_ref"] == world.residents[source.collector].account
                    and e["occurred_at"] >= fmt_time(world.policy.scenario_start)]
    finally:
        ledger.db.close()


def test_S1_K6_the_payers_chosen_have_the_money_when_chosen():
    ledger, world, source, _ = build()
    try:
        start = world.policy.scenario_start
        for k in range(world.policy.scenario_weeks):
            world.advance(start + k * WEEK + 2 * 3600 * 10**6 - 1)          # ngay sau giờ chọn, trước giờ trả
            assert all(world.ops.balance(world.residents[i].account) >= source.amount(i) for i in source.payers[k])
    finally:
        ledger.db.close()


def paid_in(ledger, world, source, period=0):
    """Người thực trả cho người gom trong kỳ, đọc từ sổ: chuyển khoản mang khóa thao tác góp của nguồn."""
    ours = {world.ids.ref("transfer", f"source/6/in/{period}/{i}") for i in range(world.policy.population)}
    mine = world.residents[source.collector].account
    got = [e["payload"] for e in moves(ledger) if e["payload"]["transfer_id"] in ours]
    assert all(p["to_ref"] == mine for p in got)
    return [p["from_ref"] for p in got]


def test_S1_K6_one_who_cannot_pay_is_replaced_so_the_ledger_has_the_period_count_of_payers():
    ledger, world, source, _ = build(weeks=1)
    try:
        world.advance(world.policy.scenario_start + 2 * 3600 * 10**6)
        first = source.payers[0][0]
        # Như thể lúc tới giờ trả người này đã tiêu hết: số chốt ở lần thử đầu là 0.
        world._expense_amounts[f"source/6/in/0/{first}"] = 0
        world.advance(world.policy.end)
        stand_in = source._instead[0, first]
        assert first not in source.payers[0] and stand_in in source.payers[0]
        payers = paid_in(ledger, world, source)
        assert len(payers) == len(set(payers)) == source.count(0) == len(source.payers[0])
        assert sorted(payers) == sorted(world.residents[i].account for i in source.payers[0])
        assert world.residents[first].account not in payers
        snap = source.snapshot()
        assert sorted(h.account_id for h in snap.payers[0]) == sorted(payers) == sorted(snap.intake_transfers[0])
    finally:
        ledger.db.close()


def test_S4_K6_a_retried_payment_keeps_the_stand_in_it_picked():
    ledger, world, source, _ = build(weeks=1)
    original, failed = ledger.append, []

    def once(batch, sender, expected=None):
        if not failed and any(s.type == "TransferInitiated" and s.payload.get("to_ref") == collector
                              and s.payload.get("from_ref") != first_account for s in batch) and picked():
            failed.append(True)
            raise WriteRejected("W1", "temporary source failure")
        return original(batch, sender, expected)

    try:
        world.advance(world.policy.scenario_start + 2 * 3600 * 10**6)
        first = source.payers[0][0]
        first_account = world.residents[first].account
        collector = world.residents[source.collector].account

        def picked():
            return (0, first) in source._instead

        world._expense_amounts[f"source/6/in/0/{first}"] = 0
        ledger.append = once
        with pytest.raises(WriteRejected):
            world.advance(world.policy.end)
        stand_in = source._instead[0, first]
        ledger.append = original
        world.advance(world.policy.end)
        assert failed and source._instead == {(0, first): stand_in}
        payers = paid_in(ledger, world, source)
        assert payers.count(world.residents[stand_in].account) == 1
        assert len(payers) == source.count(0)
    finally:
        ledger.db.close()


def test_S1_K6_no_stranger_left_to_stand_in_stops_the_source():
    ledger, world, source, _ = build(weeks=1)
    try:
        world.advance(world.policy.scenario_start + 2 * 3600 * 10**6)
        first = source.payers[0][0]
        world._expense_amounts[f"source/6/in/0/{first}"] = 0
        source._candidates = [i for i in source._candidates if i in source.payers[0]]
        with pytest.raises(ValueError, match="no stranger"):
            world.advance(world.policy.end)
    finally:
        ledger.db.close()


def test_K6_snapshot_names_real_ledger_ids_and_only_what_was_written():
    ledger, world, source, config = build()
    try:
        assert source.snapshot().payers == () and not source.snapshot().intake_transfers
        world.advance(world.policy.scenario_start + WEEK + 2 * 3600 * 10**6)
        early = source.snapshot()
        assert sorted(early.intake_transfers) == [0] and sorted(early.cash_transfers) == [0]
        assert len(early.payers) == 2 and early.payers[1] == ()              # kỳ 1 đã chọn nhưng chưa ai trả
        world.advance(world.policy.end)
        snap = source.snapshot()
        assert snap.intake_transfers[0] == early.intake_transfers[0]
        parties = {e["payload"]["account_id"]: e["payload"]["holder_party_id"]
                   for e in ledger.scan(type_="AccountOpened")}
        assert snap.key == "source/6" and snap.starts_at == world.policy.scenario_start
        for h in (snap.collector, *(h for period in snap.payers for h in period)):
            assert parties[h.account_id] == h.party_id
        started = {e["payload"]["transfer_id"]: e["payload"] for e in ledger.scan(type_="TransferInitiated")}
        mine = snap.collector.account_id
        weeks = world.policy.scenario_weeks
        assert sorted(snap.intake_transfers) == sorted(snap.cash_transfers) == sorted(snap.outside_transfers) == list(
            range(weeks))
        for k in range(weeks):
            assert sorted(snap.intake_transfers[k]) == sorted(h.account_id for h in snap.payers[k])
            assert len(snap.payers[k]) == source.count(k)
            for account, t in snap.intake_transfers[k].items():
                assert (started[t]["from_ref"], started[t]["to_ref"]) == (account, mine)
            assert sum(started[t]["amount"] for t in snap.intake_transfers[k].values()) == source.collected(k)
            cash, outside = source.drained(k)
            c = started[snap.cash_transfers[k]]
            assert (c["from_ref"], c["rail"], c["amount"]) == (mine, "cash", cash)
            assert sorted(snap.outside_transfers[k]) == list(range(config.destinations))
            assert sum(started[t]["amount"] for t in snap.outside_transfers[k].values()) == outside
            assert all(started[t]["from_ref"] == mine and started[t]["rail"] == "interbank_fast"
                       for t in snap.outside_transfers[k].values())
        with pytest.raises(FrozenInstanceError):
            snap.key = "other"
        with pytest.raises(TypeError):
            snap.intake_transfers[0] = {}
        with pytest.raises(TypeError):
            snap.outside_transfers[0][0] = "x"
    finally:
        ledger.db.close()


def test_S1_K6_with_little_money_left_over_the_ledger_still_has_every_period_count_of_payers():
    # Cấu hình biên Long dựng ở #101: 100 cá nhân, 2 tuần nền, chi và rút tiền mặt lớn; số người và số trả của đặc tả.
    spec = load_k6_policy(SPEC)
    ledger, world, source, _ = build(
        people=103, payers_min=spec.payers_min, payers_max=spec.payers_max, amount_min=spec.amount_min,
        amount_max=spec.amount_max, amount_step=spec.amount_step,
        background={"spend_min_numerator": 6, "spend_max_numerator": 6, "cash_chance_numerator": 4,
                    "cash_share_numerator": 4})
    try:
        world.advance(world.policy.end)
        for k in range(world.policy.scenario_weeks):
            payers = paid_in(ledger, world, source, k)
            assert len(payers) == len(set(payers)) == source.count(k) >= spec.payers_min, k
            assert sorted(payers) == sorted(world.residents[i].account for i in source.payers[k])
    finally:
        ledger.db.close()
