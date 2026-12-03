"""Chỉ đọc sổ thô và đặc tả; không gọi thuật toán điều tra của lõi."""

from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import pytest
import yaml
from hypothesis import given, settings
from hypothesis import strategies as st

from evidentia.ledger import Ledger
from evidentia_gen import SimulatedClock
from evidentia_gen.background import DAY, WEEK, BackgroundPopulation, load_background_policy
from evidentia_gen.commerce import load_commerce_policy
from evidentia_gen.k1 import K1Source, K1SourceSnapshot, load_k1_policy
from evidentia_gen.population import PopulationComposition

SPEC = Path(__file__).resolve().parents[2] / "docs/dac-ta/kich-ban.yaml"


def build(path=":memory:", *, seed=31, attach=True):
    policy = replace(load_background_policy(), population=12, background_weeks=2, scenario_weeks=5)
    ledger = Ledger(path, institution_id="inst:synthetic", ledger_kind="synthetic",
                    clock=SimulatedClock(policy.setup_start), seed=str(seed).encode())
    world = BackgroundPopulation(seed, ledger, policy, composition=PopulationComposition(12, 1, 1),
                                 commerce=load_commerce_policy())
    config = replace(load_k1_policy(SPEC), initial_payers=1, principal=100,
                     growth=Fraction(1), collapse_period=4)
    source = K1Source(world, config, key="source/0") if attach else None
    return ledger, world, source, config


def test_S1_S4_K1_hand_calculated_intake_interest_and_collapse():
    ledger, world, source, _ = build()
    try:
        assert [len(c) for c in source._cohorts] == [1, 2, 4]
        assert {i for c in source._cohorts for i in c} <= set(world.layout.individuals)
        assert source._host not in {i for c in source._cohorts for i in c}
        for index, count in enumerate((1, 2, 4)):
            start = world.policy.scenario_start + index * WEEK
            world.advance(start + 5 * DAY - 1)
            before = ledger.head()["ledger_offset"]
            world.advance(start + 5 * DAY)
            incoming = ledger.scan(before + 1, type_="TransferInitiated")
            assert len(incoming) == count
            assert all(e["payload"]["amount"] == 100 for e in incoming)
            assert {e["payload"]["from_ref"] for e in incoming} == {
                world.residents[i].account for i in source._cohorts[index]}
            before = ledger.head()["ledger_offset"]
            world.advance(start + 6 * DAY)
            outgoing = ledger.scan(before + 1, type_="TransferInitiated")
            assert len(outgoing) == (0, 1, 3)[index]
            assert all(e["payload"]["amount"] == 3 for e in outgoing)
            assert {e["payload"]["to_ref"] for e in outgoing} == {
                world.residents[i].account for c in source._cohorts[:index] for i in c}
        assert source.groups.balance(source._pool) == 688  # 700 gốc - (3 + 9) lãi.
        assert not source._pending
        world.advance(world.policy.end)
        assert source._collapsed and source.groups.balance(source._pool) == 688
        assert source._collected == source._paid == {0, 1, 2}
        assert ledger.verify_chain()
        assert len(ledger.scan(type_="AccountOpened")) == 13
        assert all(ledger.cat.spec(e["type"])[0].family == "world" for e in ledger.scan())
        postings = ledger.scan(type_="PostingRecorded")
        assert sum(e["payload"]["amount"] * (1 if e["payload"]["direction"] == "credit" else -1)
                   for e in postings) == 0
        people = {r.account for r in world.residents}
        assert all(e["payload"]["balance_after"] >= 0 for e in postings if e["payload"]["account_id"] in people)
        # Chân có thu nhập, chi bình thường trước và trong kịch bản, không tạo khách chuyên dụng.
        for cohort in source._cohorts:
            for i in cohort:
                account = world.residents[i].account
                transfers = [e for e in ledger.scan(type_="TransferInitiated")
                             if e["payload"]["from_ref"] == account]
                assert any(e["occurred_at"] < "2026-01-19" for e in transfers)
                assert any(e["occurred_at"] >= "2026-02-09" for e in transfers)
        assert all("K1" not in str(e["payload"]) and "ponzi" not in str(e["payload"]).lower()
                   for e in ledger.scan())
    finally:
        ledger.db.close()


@pytest.mark.parametrize("method", ["contribute", "pay"])
def test_S4_K1_retry_after_accepted_transfer_matches_head(monkeypatch, method):
    heads = []
    for fail in (False, True):
        ledger, world, source, _ = build()
        try:
            if fail:
                original = getattr(source.groups, method)
                fired = False

                def interrupt(*args, _original=original, **kwargs):
                    nonlocal fired
                    result = _original(*args, **kwargs)
                    if not fired:
                        fired = True
                        raise RuntimeError("after accepted transfer")
                    return result

                monkeypatch.setattr(source.groups, method, interrupt)
                with pytest.raises(RuntimeError):
                    world.advance(world.policy.end)
            world.advance(world.policy.end)
            heads.append(ledger.head())
            assert source.groups.balance(source._pool) == 688
        finally:
            ledger.db.close()
    assert heads[0] == heads[1]


@given(seed=st.integers(0, 20))
@settings(max_examples=3, deadline=None)
def test_S8_K1_advance_partition_matches(seed):
    heads = []
    for split in (False, True):
        ledger, world, _, _ = build(seed=seed)
        try:
            if split:
                world.advance(world.policy.scenario_start)
            world.advance(world.policy.end)
            heads.append(ledger.head())
        finally:
            ledger.db.close()
    assert heads[0] == heads[1]


def test_S8_K1_repeated_sqlite_and_keys_bytes(tmp_path):
    for name in ("a", "b"):
        ledger, world, _, _ = build(tmp_path / name)
        try:
            with ledger.group():
                if name == "b":
                    world.advance(world.policy.scenario_start + WEEK)
                world.advance(world.policy.end)
        finally:
            ledger.db.close()
    assert (tmp_path / "a").read_bytes() == (tmp_path / "b").read_bytes()
    assert (tmp_path / "a.keys").read_bytes() == (tmp_path / "b.keys").read_bytes()


def test_S1_K1_personal_spending_protects_principal_and_collected_pool():
    ledger, world, source, _ = build()
    try:
        member = source._cohorts[0][0]
        account = world.residents[member].account
        host = world.residents[source._host].account
        first_due = world.policy.scenario_start + 5 * DAY
        world.advance(first_due - 1)
        world._spend("drain-before-intake", member, host, world.ops.balance(account))
        assert world.ops.balance(account) == 100 and world.available_balance(account) == 0
        world.advance(first_due)
        assert account not in source._pending and source.groups.balance(source._pool) == 100
        world._spend("drain-host-personal", source._host, account, world.ops.balance(host))
        assert world.ops.balance(host) == source.groups.balance(source._pool) == 100
        assert world.available_balance(host) == 0
        world.advance(world.policy.end)
        assert source.groups.balance(source._pool) == 688
    finally:
        ledger.db.close()


def test_S9_K1_normative_parameters_and_profile_prefix_not_scaled():
    policy = load_k1_policy(SPEC)
    assert (policy.interest, policy.growth, policy.collapse_period) == (Fraction(3, 100), Fraction(1, 5), 16)
    profiles = yaml.safe_load(SPEC.read_text(encoding="utf-8"))["profiles"]
    counts = {}
    for profile in ("full", "demo"):
        bg = replace(load_background_policy(), **profiles[profile])
        ledger = Ledger(":memory:", institution_id="inst:synthetic", ledger_kind="synthetic",
                        clock=SimulatedClock(bg.setup_start), seed=b"31")
        try:
            world = BackgroundPopulation(31, ledger, bg)
            source = K1Source(world, policy, key="source/0")
            counts[profile] = [len(c) for c in source._cohorts]
            assert all(world._weekly_income(i) * 7 >= policy.principal
                       for c in source._cohorts for i in c)
        finally:
            ledger.db.close()
    assert counts["full"][:5] == [5, 6, 8, 9, 11]
    assert len(counts["full"]) == 15 and len(counts["demo"]) == 12
    assert counts["full"][:12] == counts["demo"]


def test_S4_K1_insufficient_savers_and_duplicate_install_do_not_change_world():
    ledger, world, _, policy = build(attach=False)
    try:
        before = ledger.head(), tuple(world.schedule._queue), world.available_balance
        with pytest.raises(ValueError, match="not enough"):
            K1Source(world, replace(policy, principal=100000000), key="source/0")
        assert (ledger.head(), tuple(world.schedule._queue), world.available_balance) == before
        K1Source(world, policy, key="source/0")
        with pytest.raises(ValueError, match="already"):
            K1Source(world, policy, key="source/1")
    finally:
        ledger.db.close()


@pytest.mark.parametrize("changes", [{"principal": True}, {"initial_payers": 0}, {"interest": 0.03},
                                    {"growth": Fraction(0)}, {"collapse_period": 1}, {"collect_day": 6},
                                    {"principal": 101}])
def test_S4_K1_invalid_policy_rejected(changes):
    with pytest.raises(ValueError):
        replace(load_k1_policy(SPEC), **changes)


def test_S4_K1_reads_changed_normative_numbers_and_rejects_unknown_format(tmp_path):
    data = yaml.safe_load(SPEC.read_text(encoding="utf-8"))
    data["scenarios"]["K1"]["ops"] = "lãi 4%/kỳ; người nạp mới tăng 30%/kỳ; sụp ở kỳ 12"
    path = tmp_path / "spec.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    policy = load_k1_policy(path)
    assert (policy.interest, policy.growth, policy.collapse_period) == (Fraction(1, 25), Fraction(3, 10), 12)
    data["scenarios"]["K1"]["ops"] = "unknown"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(ValueError, match="unsupported K1 ops"):
        load_k1_policy(path)


def test_S4_S8_K1_public_snapshot_immutable_and_records_actual_transfer_ids():
    ledger, world, source, _ = build()
    try:
        initial = source.snapshot()
        assert isinstance(initial, K1SourceSnapshot)
        assert initial.key == "source/0"
        assert initial.collected_periods == ()
        assert initial.paid_periods == ()
        assert initial.pool_ref is None
        assert initial.collapsed is False
        assert dict(initial.intake_transfers) == {}
        assert dict(initial.payout_transfers) == {}

        world.advance(world.policy.end)
        snap = source.snapshot()
        assert snap.host_index == source._host
        assert snap.cohorts == tuple(source._cohorts)
        assert snap.collected_periods == (0, 1, 2)
        assert snap.paid_periods == (0, 1, 2)
        assert snap.pending_accounts == frozenset()
        assert snap.pool_ref == source._pool
        assert snap.collapsed is True

        # Bản chụp bất biến; không thể sửa qua thuộc tính hay mapping.
        with pytest.raises(AttributeError):
            snap.collapsed = False  # type: ignore[misc]
        with pytest.raises(TypeError):
            snap.intake_transfers[99] = {}  # type: ignore[index]
        with pytest.raises(TypeError):
            snap.intake_transfers[0][99] = "bad"  # type: ignore[index]

        # Mã chuyển khoản ghi nhận phải khớp các sự kiện TransferInitiated thực tế trên sổ.
        ledger_transfers = {
            e["payload"]["transfer_id"]: e["payload"]
            for e in ledger.scan(type_="TransferInitiated")
        }
        host_acc = world.residents[snap.host_index].account
        assert set(snap.intake_transfers) == {0, 1, 2}
        for period_idx, cohort in enumerate(snap.cohorts):
            assert set(snap.intake_transfers[period_idx]) == set(cohort)
            for member_idx in cohort:
                tid = snap.intake_transfers[period_idx][member_idx]
                payload = ledger_transfers[tid]
                assert payload["from_ref"] == world.residents[member_idx].account
                assert payload["to_ref"] == host_acc
                assert payload["amount"] == 100

        assert set(snap.payout_transfers) == {0, 1, 2}
        assert dict(snap.payout_transfers[0]) == {}
        for period_idx in (1, 2):
            expected_recipients = {m for c in snap.cohorts[:period_idx] for m in c}
            assert set(snap.payout_transfers[period_idx]) == expected_recipients
            for member_idx in expected_recipients:
                tid = snap.payout_transfers[period_idx][member_idx]
                payload = ledger_transfers[tid]
                assert payload["from_ref"] == host_acc
                assert payload["to_ref"] == world.residents[member_idx].account
                assert payload["amount"] == 3
    finally:
        ledger.db.close()


@pytest.mark.parametrize("method", ["contribute", "pay"])
def test_S4_K1_retry_preserves_recorded_snapshot_transfer_ids(monkeypatch, method):
    snapshots = []
    for fail in (False, True):
        ledger, world, source, _ = build()
        try:
            if fail:
                original = getattr(source.groups, method)
                fired = False

                def interrupt(*args, _original=original, **kwargs):
                    nonlocal fired
                    result = _original(*args, **kwargs)
                    if not fired:
                        fired = True
                        raise RuntimeError("after accepted transfer")
                    return result

                monkeypatch.setattr(source.groups, method, interrupt)
                with pytest.raises(RuntimeError):
                    world.advance(world.policy.end)
            world.advance(world.policy.end)
            snapshots.append(source.snapshot())
        finally:
            ledger.db.close()
    assert snapshots[0] == snapshots[1]
