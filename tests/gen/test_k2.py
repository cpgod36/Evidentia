"""Kiểm thử dòng tiền K2 (Ponzi khoác áo hụi) ở tầng nguồn world (10.S1–S4, 10.S7–S8)."""

from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import pytest

from evidentia.canon import canonical, parse_time
from evidentia.ledger import Ledger
from evidentia_gen import SimulatedClock
from evidentia_gen.background import SECOND, WEEK, BackgroundPopulation, load_background_policy
from evidentia_gen.k2 import K2Policy, K2Scenario, load_k2_policy, parse_k2_ops

SPEC_PATH = Path(__file__).resolve().parents[2] / "docs" / "dac-ta" / "kich-ban.yaml"


def _make_world(
    path=":memory:",
    seed: int = 31,
    *,
    population_size: int = 40,
    background_weeks: int = 2,
    scenario_weeks: int = 8,
):
    bg_policy = replace(
        load_background_policy(),
        population=population_size,
        background_weeks=background_weeks,
        scenario_weeks=scenario_weeks,
        external_sources=2,
    )
    clock = SimulatedClock(bg_policy.setup_start)
    ledger = Ledger(path, institution_id="inst:synthetic", ledger_kind="synthetic", clock=clock, seed=str(seed).encode())
    population = BackgroundPopulation(seed, ledger, bg_policy)
    return ledger, population


def _small_k2_policy(**overrides) -> K2Policy:
    base = load_k2_policy()
    defaults = {
        "members_per_ring": 3,
        "contribution_amount": 100_000,
        "min_member_weekly_income": 400_000,
    }
    defaults.update(overrides)
    return replace(base, **defaults)


def _payout_due_at(k2: K2Scenario, ring_index: int, payout_slot: int) -> int:
    policy = k2.policy
    due_period = k2.rings[ring_index].open_period + payout_slot + 1
    period_start = k2.start_at + due_period * k2.period_us
    base_time = period_start + (policy.ring_open_offset_seconds + policy.contribution_start_offset_seconds) * SECOND
    ring_offset = ring_index * policy.ring_open_spacing_seconds * SECOND
    return (
        base_time
        + ring_offset
        + (policy.members_per_ring * policy.contribution_spacing_seconds + policy.payout_delay_seconds) * SECOND
    )


def _assert_payout_transfers_in_ledger(ledger: Ledger, k2: K2Scenario) -> None:
    initiated_by_transfer = {
        event["payload"]["transfer_id"]: event["payload"]
        for event in ledger.scan(type_="TransferInitiated")
    }
    postings_by_transfer: dict[str, dict[str, tuple[str, int]]] = {}
    for event in ledger.scan(type_="PostingRecorded"):
        p = event["payload"]
        postings_by_transfer.setdefault(p["transfer_id"], {})[p["direction"]] = (p["account_id"], p["amount"])

    expected_payout = k2.payout_amount()
    seen_slots: set[tuple[int, int]] = set()
    for ring_index, payout_slot, transfer_id, amount in k2.payout_transfers:
        assert (ring_index, payout_slot) not in seen_slots
        seen_slots.add((ring_index, payout_slot))
        assert amount == expected_payout
        expected_recipient = k2.rings[ring_index].members[payout_slot].account
        initiated = initiated_by_transfer[transfer_id]
        assert initiated["from_ref"] == k2.operator.account
        assert initiated["to_ref"] == expected_recipient
        assert initiated["amount"] == expected_payout
        postings = postings_by_transfer[transfer_id]
        assert postings["debit"] == (k2.operator.account, expected_payout)
        assert postings["credit"] == (expected_recipient, expected_payout)


def _assert_ledger_conservation(ledger: Ledger, population: BackgroundPopulation, k2: K2Scenario) -> None:
    accounts = {resident.account for resident in population.residents}
    balances: dict[str, int] = {}
    sequences: dict[str, int] = {}
    transfers: dict[str, int] = {}
    for event in ledger.scan():
        if event["type"] != "PostingRecorded":
            continue
        p = event["payload"]
        ref = p["account_id"]
        signed = p["amount"] * (1 if p["direction"] == "credit" else -1)
        balances[ref] = balances.get(ref, 0) + signed
        sequences[ref] = sequences.get(ref, 0) + 1
        transfers[p["transfer_id"]] = transfers.get(p["transfer_id"], 0) + signed
        assert p["balance_after"] == balances[ref]
        assert p["posting_seq"] == sequences[ref]
        if ref in accounts:
            assert p["balance_after"] >= 0
    assert set(transfers.values()) == {0}
    assert sum(balances.values()) == 0

    in_by_transfer = {tid: amt for _, _, tid, amt in k2.contribution_transfers}
    out_by_transfer = {tid: amt for _, _, tid, amt in k2.payout_transfers}
    event_in = 0
    event_out = 0
    for event in ledger.scan():
        if event["type"] != "TransferCompleted":
            continue
        tid = event["payload"]["transfer_id"]
        if tid in in_by_transfer:
            event_in += in_by_transfer[tid]
        if tid in out_by_transfer:
            event_out += out_by_transfer[tid]
    assert event_in == sum(r.contributed for r in k2.rings)
    assert event_out == sum(r.paid_out for r in k2.rings)
    assert k2.pool_cash == event_in - event_out >= 0
    assert population.ops.balance(k2.operator.account) >= k2.pool_cash
    _assert_payout_transfers_in_ledger(ledger, k2)
    assert ledger.verify_chain()


def test_k2_parses_normative_ops_and_rejects_invalid_config(tmp_path):
    spec = parse_k2_ops(SPEC_PATH)
    assert spec.default_open_every_periods == 2
    assert spec.default_bonus_rate == Fraction(15, 100)
    assert spec.variant_open_every_periods == (1, 2, 3)
    assert spec.variant_bonus_rates == (Fraction(15, 100), Fraction(3, 100))
    assert spec.first_alert == 5

    policy = load_k2_policy()
    assert policy.version == 1
    assert policy.members_per_ring == 10
    assert policy.contribution_amount == 1_000_000

    bad_yaml = tmp_path / "bad.yaml"
    bad_yaml.write_text(
        'version: 1\nscenarios:\n  K2:\n    ops: "khong dung dinh dang"\n    first_alert: 5\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="cannot parse"):
        parse_k2_ops(bad_yaml)

    with pytest.raises(ValueError, match="members_per_ring"):
        _small_k2_policy(members_per_ring=1)
    with pytest.raises(ValueError, match="positive integer"):
        _small_k2_policy(contribution_amount=0)
    with pytest.raises(ValueError, match="fit inside period_days"):
        _small_k2_policy(ring_open_offset_seconds=7 * 86400)

    ledger, population = _make_world()
    try:
        population.advance(population.policy.scenario_start)
        with pytest.raises(ValueError, match="open_every_periods"):
            K2Scenario(population, _small_k2_policy(), open_every_periods=0)
        with pytest.raises(TypeError, match="Fraction"):
            K2Scenario(population, _small_k2_policy(), bonus_rate=0.15)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="Fraction"):
            K2Scenario(population, _small_k2_policy(), bonus_rate=Fraction(0, 1))
    finally:
        ledger.db.close()


def test_S1_hand_calculated_multi_ring_cross_funding_and_nonnegative_balances():
    ledger, population = _make_world(seed=31, population_size=50, background_weeks=2, scenario_weeks=6)
    policy = _small_k2_policy(members_per_ring=3, contribution_amount=100_000, min_member_weekly_income=400_000)
    try:
        population.advance(population.policy.scenario_start)
        k2 = K2Scenario(population, policy, open_every_periods=2, bonus_rate=Fraction(15, 100))
        # Mỗi dây 3 chân, góp 100_000/kỳ (2 người góp = 200_000/kỳ), trả trội 15% = 230_000/lần hốt.
        assert k2.payout_amount() == 230_000

        population.advance(population.policy.end)

        # Với 6 kỳ và mở dây mỗi 2 kỳ (kỳ 0, 2, 4): có 3 dây liên tiếp.
        assert len(k2.rings) == 3
        assert [ring.open_period for ring in k2.rings] == [0, 2, 4]
        # Dây 0 (kỳ 0,1,2 góp; kỳ 1,2,3 trả): góp 3*200k = 600k, trả 3*230k = 690k (âm ròng 90k).
        assert k2.rings[0].contributed == 600_000
        assert k2.rings[0].paid_out == 690_000
        # Dây 1 (mở kỳ 2: kỳ 2,3,4 góp; kỳ 3,4,5 trả): góp 600k, trả 690k (âm ròng 90k).
        assert k2.rings[1].contributed == 600_000
        assert k2.rings[1].paid_out == 690_000
        # Dây 2 (mở kỳ 4: kỳ 4,5 góp 2*200k = 400k; kỳ 5 đến hạn trả 230k nhưng quỹ chỉ còn 220k).
        # Không dừng khi thiếu quỹ: nghĩa vụ được giữ lại trong unpaid_payouts và các kỳ sau vẫn chạy.
        assert k2.rings[2].contributed == 400_000
        assert k2.rings[2].paid_out == 0
        assert k2.unpaid_payouts == ((2, 0, k2.rings[2].members[0].account, 230_000),)
        # Tổng thu 1_600_000, tổng chi thực tế 1_380_000, còn lại 220_000 >= 0; thiếu 10_000 cho nghĩa vụ 230_000.
        assert k2.pool_cash == sum(r.contributed - r.paid_out for r in k2.rings) == 220_000
        assert k2.unpaid_payouts[0][3] - k2.pool_cash == 10_000
        assert k2.pool_cash >= 0

        _assert_ledger_conservation(ledger, population, k2)
        assert sum(r.contributed for r in k2.rings) == 1_600_000
        assert sum(r.paid_out for r in k2.rings) == 1_380_000
    finally:
        ledger.db.close()


def test_S1_hand_calculated_cross_funding_deficit_covered_by_new_ring():
    # Kiểm chứng 7 kỳ với M=3, C=100k, bonus=15%, mở mỗi 2 kỳ:
    # kỳ 5 thiếu 10k nên (2, 0) chưa trả; kỳ 6 vẫn mở dây 3, thu thêm 400k để trả muộn (2, 0) và (2, 1).
    ledger, population = _make_world(seed=31, population_size=50, background_weeks=2, scenario_weeks=7)
    policy = _small_k2_policy(members_per_ring=3, contribution_amount=100_000, min_member_weekly_income=400_000)
    try:
        population.advance(population.policy.scenario_start)
        k2 = K2Scenario(population, policy, open_every_periods=2, bonus_rate=Fraction(15, 100))
        population.advance(population.policy.end)

        assert len(k2.rings) == 4
        assert [ring.open_period for ring in k2.rings] == [0, 2, 4, 6]
        assert k2.unpaid_payouts == ()
        assert k2.rings[0].contributed == 600_000 and k2.rings[0].paid_out == 690_000
        assert k2.rings[1].contributed == 600_000 and k2.rings[1].paid_out == 690_000
        assert k2.rings[2].contributed == 600_000 and k2.rings[2].paid_out == 460_000
        assert k2.rings[3].contributed == 200_000 and k2.rings[3].paid_out == 0
        assert k2.pool_cash == 160_000
        _assert_ledger_conservation(ledger, population, k2)
    finally:
        ledger.db.close()


def test_S1_shortage_retains_unpaid_and_pays_late_fifo_on_cadence():
    # M=4, C=100k, bonus=50% (payout=450k), mở mỗi 1 kỳ, 7 kỳ (kỳ 0..6):
    # - Kỳ 4 còn 150k, giữ lại (3, 0).
    # - Kỳ 5 thu góp trả muộn (3, 0), rồi giữ lại 2 nghĩa vụ đồng thời: (3, 1) và (4, 0).
    # - Kỳ 6 mở dây 6, trả muộn theo đúng thứ tự FIFO hạn trả: (3, 1) trước, (4, 0) sau.
    ledger, population = _make_world(seed=31, population_size=120, background_weeks=2, scenario_weeks=7)
    policy = _small_k2_policy(members_per_ring=4, contribution_amount=100_000, min_member_weekly_income=400_000)
    try:
        population.advance(population.policy.scenario_start)
        k2 = K2Scenario(population, policy, open_every_periods=1, bonus_rate=Fraction(1, 2))
        assert k2.payout_amount() == 450_000

        start = population.policy.scenario_start
        population.advance(start + 5 * WEEK)
        assert len(k2.rings) == 5
        assert [ring.open_period for ring in k2.rings] == [0, 1, 2, 3, 4]
        assert k2.pool_cash == 150_000
        assert k2.unpaid_payouts == ((3, 0, k2.rings[3].members[0].account, 450_000),)

        population.advance(start + 6 * WEEK)
        assert len(k2.rings) == 6
        assert [ring.open_period for ring in k2.rings] == [0, 1, 2, 3, 4, 5]
        assert k2.pool_cash == 0
        assert k2.unpaid_payouts == (
            (3, 1, k2.rings[3].members[1].account, 450_000),
            (4, 0, k2.rings[4].members[0].account, 450_000),
        )

        population.advance(population.policy.end)
        assert len(k2.rings) == 7
        assert [ring.open_period for ring in k2.rings] == [0, 1, 2, 3, 4, 5, 6]
        assert k2.pool_cash == 300_000
        assert k2.unpaid_payouts == (
            (2, 3, k2.rings[2].members[3].account, 450_000),
            (3, 2, k2.rings[3].members[2].account, 450_000),
            (4, 1, k2.rings[4].members[1].account, 450_000),
            (5, 0, k2.rings[5].members[0].account, 450_000),
        )

        paid_slots = [(r_idx, slot) for r_idx, slot, _, _ in k2.payout_transfers]
        assert paid_slots == [
            (0, 0),
            (0, 1), (1, 0),
            (0, 2), (1, 1), (2, 0),
            (0, 3), (1, 2), (2, 1),
            (3, 0),
            (1, 3), (2, 2),
            (3, 1), (4, 0),
        ]

        transfer_times = {
            event["payload"]["transfer_id"]: parse_time(event["occurred_at"])
            for event in ledger.scan(type_="TransferCompleted")
        }
        late_set = {(3, 0), (3, 1), (4, 0)}
        for r_idx, slot, tid, _ in k2.payout_transfers:
            due_at = _payout_due_at(k2, r_idx, slot)
            if (r_idx, slot) in late_set:
                assert transfer_times[tid] > due_at
            else:
                assert transfer_times[tid] == due_at
        assert transfer_times[k2.payout_transfers[-2][2]] < transfer_times[k2.payout_transfers[-1][2]]

        _assert_ledger_conservation(ledger, population, k2)
    finally:
        ledger.db.close()


def test_S1_payout_transfers_in_ledger_reach_scheduled_ring_members():
    # Kiểm chứng ở mức sổ cái cho cả hốt đúng hạn và trả muộn FIFO:
    # mọi giao dịch trong payout_transfers phải xuất phát từ chủ hụi tới đúng rings[r].members[slot].account.
    ledger, population = _make_world(seed=31, population_size=120, background_weeks=2, scenario_weeks=7)
    policy = _small_k2_policy(members_per_ring=4, contribution_amount=100_000, min_member_weekly_income=400_000)
    try:
        population.advance(population.policy.scenario_start)
        k2 = K2Scenario(population, policy, open_every_periods=1, bonus_rate=Fraction(1, 2))
        population.advance(population.policy.end)

        assert k2.payout_transfers
        assert k2.unpaid_payouts
        _assert_payout_transfers_in_ledger(ledger, k2)

        completed_times = {
            event["payload"]["transfer_id"]: parse_time(event["occurred_at"])
            for event in ledger.scan(type_="TransferCompleted")
        }
        on_time_count = 0
        late_count = 0
        for ring_index, payout_slot, transfer_id, _ in k2.payout_transfers:
            due_at = _payout_due_at(k2, ring_index, payout_slot)
            if completed_times[transfer_id] == due_at:
                on_time_count += 1
            else:
                assert completed_times[transfer_id] > due_at
                late_count += 1
        assert on_time_count > 0
        assert late_count > 0
        _assert_ledger_conservation(ledger, population, k2)
    finally:
        ledger.db.close()


@pytest.mark.parametrize(
    ("cadence", "bonus"),
    [
        (1, Fraction(15, 100)),
        (2, Fraction(15, 100)),
        (3, Fraction(15, 100)),
        (1, Fraction(3, 100)),
        (2, Fraction(3, 100)),
        (3, Fraction(3, 100)),
    ],
)
def test_k2_variants_cadence_and_bonus_rates(cadence, bonus):
    ledger, population = _make_world(seed=17, population_size=120, background_weeks=2, scenario_weeks=17)
    policy = _small_k2_policy(members_per_ring=4, contribution_amount=100_000, min_member_weekly_income=400_000)
    try:
        population.advance(population.policy.scenario_start)
        k2 = K2Scenario(population, policy, open_every_periods=cadence, bonus_rate=bonus)
        population.advance(population.policy.end)

        expected_rings = (17 + cadence - 1) // cadence
        assert len(k2.rings) == expected_rings
        assert [ring.open_period for ring in k2.rings] == list(range(0, 17, cadence))
        assert (17 - 1) - k2.rings[0].open_period == 16
        expected_due = sum(
            max(0, min(ring.open_period + policy.members_per_ring, 16) - ring.open_period)
            for ring in k2.rings
        )
        assert len(k2.payout_transfers) + len(k2.unpaid_payouts) == expected_due
        for ring in k2.rings:
            assert len({m.account for m in ring.members}) == policy.members_per_ring
            assert k2.operator.account not in {m.account for m in ring.members}
        _assert_ledger_conservation(ledger, population, k2)
    finally:
        ledger.db.close()


@pytest.mark.parametrize(
    ("cadence", "bonus"),
    [
        (1, Fraction(15, 100)),
        (2, Fraction(15, 100)),
        (3, Fraction(15, 100)),
        (1, Fraction(3, 100)),
        (2, Fraction(3, 100)),
        (3, Fraction(3, 100)),
    ],
)
def test_k2_default_source_reaches_age_16_for_all_t12_variants(cadence, bonus):
    bg_policy = replace(load_background_policy(), population=1000, scenario_weeks=17)
    k2_policy = load_k2_policy()
    clock = SimulatedClock(bg_policy.setup_start)
    ledger = Ledger(":memory:", institution_id="inst:synthetic", ledger_kind="synthetic", clock=clock, seed=b"31")
    population = BackgroundPopulation(31, ledger, bg_policy)
    try:
        with ledger.group():
            population.advance(population.policy.scenario_start)
            k2 = K2Scenario(population, k2_policy, open_every_periods=cadence, bonus_rate=bonus)
            population.advance(population.policy.end)

        expected_rings = (17 + cadence - 1) // cadence
        assert len(k2.rings) == expected_rings
        assert [ring.open_period for ring in k2.rings] == list(range(0, 17, cadence))
        assert (17 - 1) - k2.rings[0].open_period == 16
        expected_due = sum(
            max(0, min(ring.open_period + k2_policy.members_per_ring, 16) - ring.open_period)
            for ring in k2.rings
        )
        assert len(k2.payout_transfers) + len(k2.unpaid_payouts) == expected_due

        transfer_times = {
            event["payload"]["transfer_id"]: parse_time(event["occurred_at"])
            for event in ledger.scan(type_="TransferCompleted")
        }
        late_payouts = 0
        for r_idx, slot, tid, _ in k2.payout_transfers:
            due_at = _payout_due_at(k2, r_idx, slot)
            assert transfer_times[tid] >= due_at
            if transfer_times[tid] > due_at:
                late_payouts += 1
        if bonus == Fraction(15, 100):
            assert late_payouts > 0
        _assert_ledger_conservation(ledger, population, k2)
    finally:
        ledger.db.close()


def test_k2_default_policy_runs_with_background_population():
    ledger, population = _make_world(seed=31, population_size=300, background_weeks=2, scenario_weeks=12)
    policy = load_k2_policy()
    try:
        population.advance(population.policy.scenario_start)
        k2 = K2Scenario(population, policy, open_every_periods=2, bonus_rate=Fraction(15, 100))
        population.advance(population.policy.end)
        assert len(k2.rings) == 6
        assert [ring.open_period for ring in k2.rings] == [0, 2, 4, 6, 8, 10]
        expected_due = sum(
            max(0, min(ring.open_period + policy.members_per_ring, 11) - ring.open_period)
            for ring in k2.rings
        )
        assert len(k2.payout_transfers) + len(k2.unpaid_payouts) == expected_due
        assert len(k2.payout_transfers) > 0
        _assert_ledger_conservation(ledger, population, k2)
    finally:
        ledger.db.close()


def test_S3_S4_reserved_balance_protects_from_background_and_rejects_insufficient():
    ledger, population = _make_world(seed=31, population_size=40, background_weeks=2, scenario_weeks=4)
    policy = _small_k2_policy(members_per_ring=3, contribution_amount=100_000, min_member_weekly_income=400_000)
    try:
        population.advance(population.policy.scenario_start)
        k2 = K2Scenario(population, policy, open_every_periods=2, bonus_rate=Fraction(15, 100))
        # Tiến tới ngay sau khi mở dây 0 ở kỳ 0.
        open_at = population.policy.scenario_start + policy.ring_open_offset_seconds * 1_000_000
        population.advance(open_at)
        ring0 = k2.rings[0]
        for member in ring0.members:
            assert population.available_balance(member.account) <= population.ops.balance(member.account) - 100_000
        population.advance(population.policy.end)
        assert population.available_balance(k2.operator.account) == (
            population.ops.balance(k2.operator.account) - k2.pool_cash
        )
    finally:
        ledger.db.close()

    # Từ chối khi dân số quá nhỏ không đủ thành viên thỏa điều kiện.
    small_ledger, small_pop = _make_world(seed=31, population_size=6, background_weeks=2, scenario_weeks=4)
    try:
        small_pop.advance(small_pop.policy.scenario_start)
        with pytest.raises(ValueError, match="insufficient eligible"):
            K2Scenario(small_pop, load_k2_policy())
    finally:
        small_ledger.db.close()

    # Từ chối khi thành viên không đủ tiền góp hoặc quỹ không đủ trả.
    bad_ledger, bad_pop = _make_world(seed=31, population_size=40, background_weeks=2, scenario_weeks=4)
    try:
        bad_pop.advance(bad_pop.policy.scenario_start)
        impossible = _small_k2_policy(
            members_per_ring=3, contribution_amount=10_000_000, min_member_weekly_income=400_000
        )
        K2Scenario(bad_pop, impossible, open_every_periods=2, bonus_rate=Fraction(15, 100))
        with pytest.raises(ValueError, match="insufficient"):
            bad_pop.advance(bad_pop.policy.end)
    finally:
        bad_ledger.db.close()


def test_S1_shortage_retains_unpaid_without_stopping_or_negative_balances():
    # M=3, C=100k, bonus=15%, mở mỗi 2 kỳ, 6 kỳ: tổng thu 1.6M nhưng hứa chi 1.61M -> giữ lại nghĩa vụ thiếu 10k.
    ledger, population = _make_world(seed=31, population_size=50, background_weeks=2, scenario_weeks=6)
    policy = _small_k2_policy(members_per_ring=3, contribution_amount=100_000, min_member_weekly_income=400_000)
    try:
        population.advance(population.policy.scenario_start)
        k2 = K2Scenario(population, policy, open_every_periods=2, bonus_rate=Fraction(15, 100))
        population.advance(population.policy.end)

        assert len(k2.rings) == 3
        assert [ring.open_period for ring in k2.rings] == [0, 2, 4]
        assert k2.unpaid_payouts == ((2, 0, k2.rings[2].members[0].account, 230_000),)
        assert sum(r.contributed for r in k2.rings) == 1_600_000
        assert sum(r.paid_out for r in k2.rings) == 1_380_000
        assert k2.pool_cash == 220_000
        _assert_ledger_conservation(ledger, population, k2)
    finally:
        ledger.db.close()


def test_S8_retry_after_transfer_succeeded_but_wrapper_raises(monkeypatch):
    clean_ledger, clean_pop = _make_world(seed=31, population_size=60, background_weeks=2, scenario_weeks=6)
    retry_ledger, retry_pop = _make_world(seed=31, population_size=60, background_weeks=2, scenario_weeks=6)
    policy = _small_k2_policy(members_per_ring=4, contribution_amount=100_000, min_member_weekly_income=400_000)
    try:
        clean_pop.advance(clean_pop.policy.scenario_start)
        clean_k2 = K2Scenario(clean_pop, policy, open_every_periods=2, bonus_rate=Fraction(15, 100))
        clean_pop.advance(clean_pop.policy.end)

        retry_pop.advance(retry_pop.policy.scenario_start)
        retry_k2 = K2Scenario(retry_pop, policy, open_every_periods=2, bonus_rate=Fraction(15, 100))

        original_record = retry_k2._record_contribution
        calls = {"count": 0}

        def fail_after_transfer(*args, **kwargs):
            calls["count"] += 1
            if calls["count"] == 2:
                raise RuntimeError("wrapper failure after transfer")
            return original_record(*args, **kwargs)

        monkeypatch.setattr(retry_k2, "_record_contribution", fail_after_transfer)
        with pytest.raises(RuntimeError, match="wrapper failure after transfer"):
            retry_pop.advance(retry_pop.policy.end)
        monkeypatch.setattr(retry_k2, "_record_contribution", original_record)
        retry_pop.advance(retry_pop.policy.end)

        assert retry_ledger.head() == clean_ledger.head()
        assert retry_k2.pool_cash == clean_k2.pool_cash
        assert retry_k2.contribution_transfers == clean_k2.contribution_transfers
        assert retry_k2.payout_transfers == clean_k2.payout_transfers
    finally:
        clean_ledger.db.close()
        retry_ledger.db.close()


def test_S8_retry_after_append_failure_is_idempotent(monkeypatch):
    clean_ledger, clean_pop = _make_world(seed=31, population_size=50, background_weeks=2, scenario_weeks=6)
    retry_ledger, retry_pop = _make_world(seed=31, population_size=50, background_weeks=2, scenario_weeks=6)
    policy = _small_k2_policy(members_per_ring=3, contribution_amount=100_000, min_member_weekly_income=400_000)
    try:
        clean_pop.advance(clean_pop.policy.scenario_start)
        clean_k2 = K2Scenario(clean_pop, policy, open_every_periods=2, bonus_rate=Fraction(15, 100))
        clean_pop.advance(clean_pop.policy.end)

        retry_pop.advance(retry_pop.policy.scenario_start)
        retry_k2 = K2Scenario(retry_pop, policy, open_every_periods=2, bonus_rate=Fraction(15, 100))

        original_append = retry_ledger.append
        calls = {"count": 0}

        def fail_once(batch, sender):
            calls["count"] += 1
            if calls["count"] == 5:
                raise RuntimeError("transient append failure")
            return original_append(batch, sender)

        monkeypatch.setattr(retry_ledger, "append", fail_once)
        with pytest.raises(RuntimeError, match="transient append failure"):
            retry_pop.advance(retry_pop.policy.end)
        monkeypatch.setattr(retry_ledger, "append", original_append)
        retry_pop.advance(retry_pop.policy.end)

        assert retry_ledger.head() == clean_ledger.head()
        assert retry_k2.pool_cash == clean_k2.pool_cash
        assert retry_k2.contribution_transfers == clean_k2.contribution_transfers
        assert retry_k2.payout_transfers == clean_k2.payout_transfers
    finally:
        clean_ledger.db.close()
        retry_ledger.db.close()


def test_S8_retry_after_late_payout_wrapper_and_append_failure(monkeypatch):
    clean_ledger, clean_pop = _make_world(seed=31, population_size=50, background_weeks=2, scenario_weeks=8)
    retry_ledger, retry_pop = _make_world(seed=31, population_size=50, background_weeks=2, scenario_weeks=8)
    append_ledger, append_pop = _make_world(seed=31, population_size=50, background_weeks=2, scenario_weeks=8)
    policy = _small_k2_policy(members_per_ring=3, contribution_amount=100_000, min_member_weekly_income=400_000)
    try:
        clean_pop.advance(clean_pop.policy.scenario_start)
        clean_k2 = K2Scenario(clean_pop, policy, open_every_periods=2, bonus_rate=Fraction(15, 100))
        clean_pop.advance(clean_pop.policy.end)

        # Trường hợp 1: lỗi wrapper sau khi chuyển tiền trả muộn FIFO đã ghi vào sổ.
        retry_pop.advance(retry_pop.policy.scenario_start)
        retry_k2 = K2Scenario(retry_pop, policy, open_every_periods=2, bonus_rate=Fraction(15, 100))
        original_record = retry_k2._record_payout
        payout_calls = {"count": 0}

        def fail_late_payout_record(*args, **kwargs):
            payout_calls["count"] += 1
            if payout_calls["count"] == 7:
                raise RuntimeError("wrapper failure after late payout transfer")
            return original_record(*args, **kwargs)

        monkeypatch.setattr(retry_k2, "_record_payout", fail_late_payout_record)
        with pytest.raises(RuntimeError, match="wrapper failure after late payout transfer"):
            retry_pop.advance(retry_pop.policy.end)
        monkeypatch.setattr(retry_k2, "_record_payout", original_record)
        retry_pop.advance(retry_pop.policy.end)

        assert retry_ledger.head() == clean_ledger.head()
        assert retry_k2.pool_cash == clean_k2.pool_cash
        assert retry_k2.unpaid_payouts == clean_k2.unpaid_payouts
        assert retry_k2.payout_transfers == clean_k2.payout_transfers

        # Trường hợp 2: lỗi append đúng lúc thực hiện chuyển tiền trả muộn FIFO.
        append_pop.advance(append_pop.policy.scenario_start)
        append_k2 = K2Scenario(append_pop, policy, open_every_periods=2, bonus_rate=Fraction(15, 100))
        original_append = append_ledger.append
        failed = {"done": False}
        late_calls = {"count": 0}

        def fail_on_late_payout_append(batch, sender):
            if (
                not failed["done"]
                and append_k2.unpaid_payouts
                and append_k2.pool_cash >= append_k2.payout_amount()
            ):
                late_calls["count"] += 1
                if late_calls["count"] == 2:
                    failed["done"] = True
                    raise RuntimeError("transient late payout append failure")
            return original_append(batch, sender)

        monkeypatch.setattr(append_ledger, "append", fail_on_late_payout_append)
        with pytest.raises(RuntimeError, match="transient late payout append failure"):
            append_pop.advance(append_pop.policy.end)
        monkeypatch.setattr(append_ledger, "append", original_append)
        append_pop.advance(append_pop.policy.end)

        assert failed["done"] is True
        assert append_ledger.head() == clean_ledger.head()
        assert append_k2.pool_cash == clean_k2.pool_cash
        assert append_k2.unpaid_payouts == clean_k2.unpaid_payouts
        assert append_k2.payout_transfers == clean_k2.payout_transfers
    finally:
        clean_ledger.db.close()
        retry_ledger.db.close()
        append_ledger.db.close()


def test_S8_deterministic_sqlite_bytes_across_advance_splits(tmp_path):
    policy = _small_k2_policy(members_per_ring=3, contribution_amount=100_000, min_member_weekly_income=400_000)
    heads = []
    paths = [tmp_path / "single.db", tmp_path / "split.db"]
    for index, db_path in enumerate(paths):
        ledger, population = _make_world(db_path, seed=31, population_size=50, background_weeks=2, scenario_weeks=8)
        try:
            population.advance(population.policy.scenario_start)
            K2Scenario(population, policy, open_every_periods=2, bonus_rate=Fraction(15, 100))
            if index == 0:
                population.advance(population.policy.end)
            else:
                start = population.policy.scenario_start
                for step in range(1, 9):
                    population.advance(min(population.policy.end, start + step * WEEK))
            heads.append(ledger.head())
        finally:
            ledger.db.close()

    assert heads[0] == heads[1]
    assert paths[0].read_bytes() == paths[1].read_bytes()
    assert Path(f"{paths[0]}.keys").read_bytes() == Path(f"{paths[1]}.keys").read_bytes()


def test_S2_S4_only_world_events_and_no_k2_ponzi_leak_in_payload():
    ledger, population = _make_world(seed=31, population_size=50, background_weeks=2, scenario_weeks=8)
    policy = _small_k2_policy(members_per_ring=3, contribution_amount=100_000, min_member_weekly_income=400_000)
    try:
        population.advance(population.policy.scenario_start)
        K2Scenario(population, policy, open_every_periods=2, bonus_rate=Fraction(15, 100))
        population.advance(population.policy.end)

        records = ledger.scan()
        assert all(ledger.cat.spec(event["type"])[0].family == "world" for event in records)
        serialized = canonical([event["payload"] for event in records]).decode("utf-8").lower()
        assert "k2" not in serialized
        assert "ponzi" not in serialized
        assert "hui" not in serialized
        assert all(parse_time(event["occurred_at"]) <= population.policy.end for event in records)
        assert ledger.verify_chain()
    finally:
        ledger.db.close()
