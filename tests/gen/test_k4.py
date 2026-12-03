"""Kiểm thử bộ sinh nguồn cho dây góp vốn nhiều kỳ mở mỗi kỳ thêm chân ở kỳ 2."""

import re
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import pytest
import yaml

from evidentia.canon import canonical, parse_time
from evidentia.ledger import Ledger
from evidentia_gen import SimulatedClock
from evidentia_gen.background import SECOND, WEEK, BackgroundPopulation, load_background_policy
from evidentia_gen.commerce import load_commerce_policy
from evidentia_gen.k4 import (
    K4Policy,
    K4Scenario,
    RingTimingMoneyPolicy,
    load_k4_policy,
    parse_ring_ops,
)
from evidentia_gen.population import PopulationComposition
from tests.gen.test_fault_operations import assert_bookkeeping

SPEC = Path(__file__).resolve().parents[2] / "docs/dac-ta/kich-ban.yaml"


def build_k4_world(path=":memory:", *, seed: int = 41, population: int = 45,
                   background_weeks: int = 2, scenario_weeks: int = 7,
                   timing_money: RingTimingMoneyPolicy | None = None,
                   attach: bool = True):
    policy = replace(
        load_background_policy(),
        population=population,
        background_weeks=background_weeks,
        scenario_weeks=scenario_weeks,
    )
    composition = PopulationComposition(
        population=population,
        shops=1,
        startups=1,
        declared_individuals=population - 2,
    )
    clock = SimulatedClock(policy.setup_start)
    ledger = Ledger(
        path,
        institution_id="inst:synthetic",
        ledger_kind="synthetic",
        clock=clock,
        seed=str(seed).encode(),
    )
    world = BackgroundPopulation(
        seed,
        ledger,
        policy,
        composition=composition,
        commerce=load_commerce_policy(),
    )
    k4_policy = load_k4_policy(SPEC)
    if timing_money is not None:
        k4_policy = K4Policy(ops=k4_policy.ops, timing_money=timing_money)
    scenario = K4Scenario(world, k4_policy) if attach else None
    return ledger, world, k4_policy, scenario


def test_S8_load_k4_policy_reads_normative_ops_and_versioned_yaml():
    policy = load_k4_policy(SPEC)
    assert policy.strangers is True
    assert policy.initial_legs == 5
    assert policy.ring_periods == 6
    assert policy.open_every_periods == 1
    assert policy.added_legs == 1
    assert policy.add_leg_at_period == 2
    assert policy.host_fee_rate == Fraction(3, 100)
    assert policy.timing_money.version == 1
    assert policy.period_days == 7
    assert policy.contribution_amount == 5000


def test_S1_S8_first_ring_six_periods_hand_counts_and_unique_recipients():
    ledger, world, _, scenario = build_k4_world()
    try:
        with ledger.group():
            world.advance(world.policy.end)

        ring0 = scenario.rings[0]
        host = scenario.host.account
        initial_accounts = {r.account for r in ring0.initial_members}
        late_accounts = {r.account for r in ring0.late_members}
        cohort0 = initial_accounts | late_accounts
        assert len(initial_accounts) == 5 and len(late_accounts) == 1 and len(cohort0) == 6
        assert host not in cohort0

        in_ids = {
            scenario._receipts[f"ring-in/0/{p}/{m.account}"]: (p, m.account)
            for p in range(1, 7)
            for m in (ring0.initial_members if p < 2 else ring0.initial_members + ring0.late_members)
        }
        out_ids = {
            scenario._receipts[f"ring-out/0/{p}/{ring0.winners[p - 1].account}"]: (
                p, ring0.winners[p - 1].account,
            )
            for p in range(1, 7)
        }

        transfers = {e["payload"]["transfer_id"]: e["payload"] for e in ledger.scan(type_="TransferInitiated")}
        in_by_member = {acc: [] for acc in cohort0}
        gross_by_period = {p: 0 for p in range(1, 7)}
        for tid, (period, member) in in_ids.items():
            tx = transfers[tid]
            assert tx["from_ref"] == member and tx["to_ref"] == host and tx["amount"] == 5000
            in_by_member[member].append(tx["amount"])
            gross_by_period[period] += tx["amount"]

        assert gross_by_period == {1: 25000, 2: 30000, 3: 30000, 4: 30000, 5: 30000, 6: 30000}
        assert sum(gross_by_period.values()) == 175000
        for acc in initial_accounts:
            assert in_by_member[acc] == [5000] * 6
        for acc in late_accounts:
            assert in_by_member[acc] == [5000] * 5

        recipients = []
        net_total = 0
        for tid, (period, winner) in sorted(out_ids.items(), key=lambda item: item[1][0]):
            tx = transfers[tid]
            expected_net = 24250 if period == 1 else 29100
            assert tx["from_ref"] == host and tx["to_ref"] == winner and tx["amount"] == expected_net
            recipients.append(winner)
            net_total += tx["amount"]

        assert len(recipients) == 6 and set(recipients) == cohort0
        assert recipients[-1] in late_accounts
        assert net_total == 169750
        assert scenario.host_fee_total(0) == 5250
        assert 175000 - net_total == 5250
        assert all(scenario.pool_balance(r.index) == 0 for r in scenario.rings)
        assert all(
            scenario.remaining_dues(m.account) == 0
            for r in scenario.rings
            for m in r.initial_members + r.late_members
        )
    finally:
        ledger.db.close()


def test_S2_S3_S4_raw_ledger_invariants_no_negatives_and_no_public_labels():
    ledger, world, _, scenario = build_k4_world(background_weeks=8)
    try:
        with ledger.group():
            world.advance(world.policy.end)

        assert_bookkeeping(ledger)
        assert len(ledger.scan(type_="AccountOpened")) == world.policy.population + 1
        assert all(ledger.cat.spec(e["type"])[0].family == "world" for e in ledger.scan())

        internal_accounts = {
            e["payload"]["account_id"]
            for e in ledger.scan(type_="AccountOpened")
            if e["payload"]["account_type"] == "internal"
        }
        for event in ledger.scan(type_="PostingRecorded"):
            p = event["payload"]
            if p["account_id"] not in internal_accounts:
                assert p["balance_after"] >= 0

        role_accounts = {scenario.host.account}
        for ring in scenario.rings:
            role_accounts.update(m.account for m in ring.initial_members + ring.late_members)
        # Mọi dây rời nhau từng đôi một và không trùng với host.
        assert len(role_accounts) == 1 + len(scenario.rings) * 6

        for left, right in (
            (parse_time(world.policy.baseline_start), world.policy.scenario_start),
            (world.policy.scenario_start, world.policy.end),
        ):
            posts = [e for e in ledger.scan(type_="PostingRecorded") if left <= parse_time(e["occurred_at"]) < right]
            debits = {e["payload"]["account_id"] for e in posts if e["payload"]["direction"] == "debit"}
            credits = {e["payload"]["account_id"] for e in posts if e["payload"]["direction"] == "credit"}
            assert role_accounts <= debits and role_accounts <= credits

        ledger_text = canonical(ledger.scan()).decode().lower()
        describe_text = canonical(world.describe()).decode().lower()
        for text in (ledger_text, describe_text):
            assert re.search(r"(?<![a-z0-9])k4(?![a-z0-9])", text) is None
            assert "hui online" not in text and "hui_online" not in text
            assert "ponzi" not in text
    finally:
        ledger.db.close()


def test_S1_protects_member_dues_and_host_pools_under_forced_personal_spending():
    ledger, world, policy, scenario = build_k4_world()
    try:
        resident_indices = {r.account: i for i, r in enumerate(world.residents)}
        host = scenario.host.account
        ring0 = scenario.rings[0]
        member0 = ring0.initial_members[0].account
        member_idx = resident_indices[member0]
        host_idx = resident_indices[host]
        outside = next(
            r.account for r in world.residents
            if r.account not in {host, member0} and scenario.remaining_dues(r.account) == 0
        )

        # Trước kịch bản: tiền góp sắp tới của thành viên được bảo vệ khỏi chi tiêu thường.
        world.advance(world.policy.scenario_start)
        member_bal = world.ops.balance(member0)
        expected_reserve = policy.contribution_amount * min(4, scenario.remaining_dues(member0))
        assert world.available_balance(member0) == max(0, member_bal - expected_reserve)
        world._spend("forced-member-spend", member_idx, outside, member_bal + 1000)
        assert world.ops.balance(member0) >= expected_reserve

        # Dây 0 đã thu xong kỳ 1 (trước giờ chi): phần 25000 giữ cho dây 0 không bị rút mất.
        ring0_collect_done = (
            world.policy.scenario_start
            + policy.first_ring_delay_seconds * SECOND
            + 4 * policy.contribution_spacing_seconds * SECOND
        )
        world.advance(ring0_collect_done)
        assert scenario.pool_balance(0) == 25000
        host_bal = world.ops.balance(host)
        assert world.available_balance(host) == host_bal - 25000

        world._spend("forced-host-spend", host_idx, outside, host_bal + 1000)
        assert world.ops.balance(host) == 25000

        with ledger.group():
            world.advance(world.policy.end)
        assert all(scenario.pool_balance(r.index) == 0 for r in scenario.rings)
        assert_bookkeeping(ledger)
    finally:
        ledger.db.close()


def test_S1_blocks_cross_ring_payout_when_target_pool_empty_and_other_pool_funded():
    ledger, world, policy, scenario = build_k4_world()
    try:
        ring0_collect_done = (
            world.policy.scenario_start
            + policy.first_ring_delay_seconds * SECOND
            + 4 * policy.contribution_spacing_seconds * SECOND
        )
        world.advance(ring0_collect_done)
        assert scenario.pool_balance(0) == 25000
        assert scenario.pool_balance(1) == 0

        head_before = ledger.head()
        with pytest.raises(ValueError, match="insufficient ring pool funds"):
            scenario._payout(1, 1, scenario.rings[1].winners[0], 25000, 750, 24250, "resident/0")
        assert ledger.head() == head_before
        assert scenario.pool_balance(0) == 25000
        assert scenario.pool_balance(1) == 0

        world.advance(world.policy.end)
        assert all(scenario.pool_balance(r.index) == 0 for r in scenario.rings)
        assert_bookkeeping(ledger)
    finally:
        ledger.db.close()


def test_S4_S8_retry_after_accepted_ring_in_and_ring_out_matches_uninterrupted_head():
    ledger_ref, world_ref, _, _ = build_k4_world(seed=41)
    try:
        with ledger_ref.group():
            world_ref.advance(world_ref.policy.end)
        expected_head = ledger_ref.head()
        expected_events = canonical(ledger_ref.scan())
    finally:
        ledger_ref.db.close()

    ledger, world, _, scenario = build_k4_world(seed=41)
    try:
        real_transfer = world.ops.transfer
        raised_prefixes: set[str] = set()
        accepted_balances: dict[str, int] = {}

        def flaky_after_accept(key, source, target, amount, *, rail="internal", complete=True):
            tid = real_transfer(key, source, target, amount, rail=rail, complete=complete)
            prefix = key.split("/", 1)[0]
            if key.startswith(("ring-in/0/1/", "ring-out/0/1/")) and prefix not in raised_prefixes:
                raised_prefixes.add(prefix)
                accepted_balances[prefix] = world.ops.balance(source)
                raise RuntimeError("simulated post-accept wrapper failure")
            return tid

        world.ops.transfer = flaky_after_accept
        with pytest.raises(RuntimeError, match="post-accept"):
            world.advance(world.policy.end)
        assert "ring-in" in accepted_balances

        with pytest.raises(RuntimeError, match="post-accept"):
            world.advance(world.policy.end)
        assert "ring-out" in accepted_balances

        world.advance(world.policy.end)
        assert ledger.head() == expected_head
        assert canonical(ledger.scan()) == expected_events
        assert scenario.pool_balance(0) == 0
        assert scenario.host_fee_total(0) == 5250
    finally:
        ledger.db.close()


def test_S8_T2_sqlite_bytes_match_across_partitioned_advance_with_ledger_group(tmp_path):
    heads = []
    for tag, cuts in (("one", ()), ("split", (0, WEEK, 3 * WEEK, 5 * WEEK))):
        path = tmp_path / f"{tag}.db"
        ledger, world, _, _ = build_k4_world(path=path, seed=41)
        try:
            with ledger.group():
                for cut in cuts:
                    world.advance(world.policy.scenario_start + cut)
                world.advance(world.policy.end)
            heads.append(ledger.head())
            assert_bookkeeping(ledger)
        finally:
            ledger.db.close()

    assert heads[0] == heads[1]
    assert (tmp_path / "one.db").read_bytes() == (tmp_path / "split.db").read_bytes()
    assert (tmp_path / "one.db.keys").read_bytes() == (tmp_path / "split.db.keys").read_bytes()


def test_S8_truncated_horizon_keeps_cohort_size_and_partial_round_pool():
    # Chân trời 3 tuần: dây 0..2 vẫn đủ 6 người rời nhau, không co quy mô dây.
    ledger, world, _, scenario = build_k4_world(population=30, background_weeks=2, scenario_weeks=3)
    try:
        assert len(scenario.rings) == 3
        assert all(len(r.initial_members) == 5 and len(r.late_members) == 1 for r in scenario.rings)
        with ledger.group():
            world.advance(world.policy.end)
        assert all(scenario.pool_balance(r.index) == 0 for r in scenario.rings)
        assert scenario.host_fee_total(0) == 750 + 900 + 900
        assert scenario.host_fee_total(1) == 750 + 900
        assert scenario.host_fee_total(2) == 750
        assert_bookkeeping(ledger)
    finally:
        ledger.db.close()

    # Chân trời cắt ngang giữa vòng chi khi payout vượt quá world.policy.end.
    timing = RingTimingMoneyPolicy(
        version=1,
        period_days=8,
        contribution_amount=5000,
        first_ring_delay_seconds=6 * 86400 + 70000,
        contribution_spacing_seconds=600,
        payout_delay_seconds=15000,
    )
    ledger_p, world_p, _, scenario_p = build_k4_world(
        population=15, background_weeks=2, scenario_weeks=1, timing_money=timing,
    )
    try:
        with ledger_p.group():
            world_p.advance(world_p.policy.end)
        # Tất cả 5 khoản góp kỳ 1 xong trước end, nhưng payout (6d + 70000 + 2400 + 15000 > 7d) bị cắt.
        assert scenario_p.pool_balance(0) == 25000
        assert scenario_p.host_fee_total(0) == 0
        host_acc = scenario_p.host.account
        assert world_p.available_balance(host_acc) == world_p.ops.balance(host_acc) - 25000
        assert_bookkeeping(ledger_p)
    finally:
        ledger_p.db.close()


@pytest.mark.parametrize("bad_ops", [
    "",
    "người quen; dây 5 chân, 6 kỳ; mở mỗi kỳ; thêm một chân ở kỳ 2; chủ lấy 3%",
    "người lạ; dây 5 chân, 6 kỳ; mở mỗi kỳ; thêm một chân ở kỳ 1; chủ lấy 3%",
    "người lạ; dây 5 chân, 6 kỳ; mở mỗi kỳ; thêm một chân ở kỳ 2; chủ lấy 0%",
    "người lạ; dây 5 chân, 6 kỳ; mở mỗi kỳ; thêm một chân ở kỳ 2; chủ lấy 3%; dư",
])
def test_S8_malformed_ops_rejected(bad_ops):
    with pytest.raises(ValueError):
        parse_ring_ops(bad_ops)


def test_S8_spec_drift_unaffordable_insufficient_pop_and_duplicate_attach_leave_world_untouched(tmp_path):
    spec_data = yaml.safe_load(SPEC.read_text(encoding="utf-8"))
    spec_data["scenarios"]["K4"]["ops"] = "người lạ; dây 5 chân, 5 kỳ; mở mỗi kỳ; thêm một chân ở kỳ 2; chủ lấy 3%"
    bad_spec = tmp_path / "bad_spec.yaml"
    bad_spec.write_text(yaml.safe_dump(spec_data), encoding="utf-8")
    with pytest.raises(ValueError, match="total legs"):
        load_k4_policy(bad_spec)

    # Mức góp không chia hết 3% ra nguyên đồng bị từ chối.
    base_policy = load_k4_policy(SPEC)
    with pytest.raises(ValueError, match="exact integer fee"):
        K4Policy(ops=base_policy.ops, timing_money=replace(base_policy.timing_money, contribution_amount=5050))

    # Mức góp vượt thu nhập nền tối thiểu bị từ chối trước khi sửa hook hay lịch.
    ledger_u, world_u, _, _ = build_k4_world(population=45, attach=False)
    try:
        hook_before = world_u.available_balance
        keys_before = set(world_u.schedule._keys)
        unaffordable = K4Policy(
            ops=base_policy.ops,
            timing_money=replace(base_policy.timing_money, contribution_amount=150000),
        )
        with pytest.raises(ValueError, match="income"):
            K4Scenario(world_u, unaffordable)
        assert world_u.available_balance == hook_before
        assert set(world_u.schedule._keys) == keys_before
    finally:
        ledger_u.db.close()

    # Dân số thiếu cho 7 tuần (cần 43 cá nhân, chỉ có 20) bị từ chối sạch.
    ledger_s, world_s, _, _ = build_k4_world(population=22, attach=False)
    try:
        hook_before = world_s.available_balance
        keys_before = set(world_s.schedule._keys)
        with pytest.raises(ValueError, match="population"):
            K4Scenario(world_s, base_policy)
        assert world_s.available_balance == hook_before
        assert set(world_s.schedule._keys) == keys_before
    finally:
        ledger_s.db.close()

    # Gắn lần hai hoặc gắn sau setup_start bị từ chối mà không phá bản đã gắn.
    ledger_d, world_d, k4_pol, first = build_k4_world(population=45, attach=True)
    try:
        hook_first = world_d.available_balance
        keys_first = set(world_d.schedule._keys)
        with pytest.raises(ValueError, match="duplicate"):
            K4Scenario(world_d, k4_pol)
        assert world_d.available_balance is hook_first
        assert set(world_d.schedule._keys) == keys_first
        assert first.pool_balance(0) == 0

        world_d.advance(world_d.policy.scenario_start)
        with pytest.raises(ValueError, match="setup_start"):
            K4Scenario(world_d, k4_pol)
    finally:
        ledger_d.db.close()
