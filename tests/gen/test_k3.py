"""Kiểm thử K3 dùng lại RotatingGroup trên dân số nền; chỉ kiểm sổ thô."""

from dataclasses import replace
from fractions import Fraction

import pytest
import yaml

from evidentia.canon import fmt_time, parse_time
from evidentia.ledger import Ledger
from evidentia_gen import SimulatedClock
from evidentia_gen.background import WEEK, BackgroundPopulation, IncomePolicy, load_background_policy
from evidentia_gen.commerce import load_commerce_policy
from evidentia_gen.groups import GroupOperations
from evidentia_gen.k3 import K3Policy, K3Scenario, load_k3_policy
from evidentia_gen.population import PopulationComposition
from evidentia_gen.rotation_background import RotationBackground, load_rotation_policy


def build(
    path=":memory:",
    *,
    seed=31,
    background_weeks=8,
    scenario_weeks=10,
    population=18,
    policy=None,
    groups=None,
    attach=True,
    income_profiles=None,
    rotations=(),
):
    base_world_policy = load_background_policy()
    world_policy = replace(
        base_world_policy,
        population=population,
        background_weeks=background_weeks,
        scenario_weeks=scenario_weeks,
        income_profiles=base_world_policy.income_profiles if income_profiles is None else income_profiles,
    )
    ledger = Ledger(
        path,
        institution_id="inst:synthetic",
        ledger_kind="synthetic",
        clock=SimulatedClock(world_policy.setup_start),
        seed=str(seed).encode(),
    )
    composition = PopulationComposition(population, 1, 1, groups=rotations)
    world = BackgroundPopulation(
        seed,
        ledger,
        world_policy,
        commerce=load_commerce_policy(),
        composition=composition,
    )
    if rotations:
        RotationBackground(world, load_rotation_policy())
    k3_policy = load_k3_policy() if policy is None else policy
    k3 = K3Scenario(world, k3_policy, groups=groups) if attach else None
    return ledger, world, k3


def _bidirectional_prior_ties(ledger: Ledger, world: BackgroundPopulation, k3: K3Scenario):
    baseline = parse_time(world.policy.baseline_start)
    scenario_start = world.policy.scenario_start
    member_accounts = {m.account for m in k3.members}
    completed = {e["payload"]["transfer_id"] for e in ledger.scan(type_="TransferCompleted")}
    counts: dict[tuple[str, str], int] = {}
    matched_amounts: dict[tuple[str, str], int] = {}
    for event in ledger.scan(type_="TransferInitiated"):
        payload = event["payload"]
        if payload["transfer_id"] not in completed:
            continue
        occurred = parse_time(event["occurred_at"])
        if not baseline <= occurred < scenario_start:
            continue
        src, dst = payload["from_ref"], payload["to_ref"]
        if src in member_accounts and dst in member_accounts:
            counts[(src, dst)] = counts.get((src, dst), 0) + 1
            if k3.policy.acquaintance_amount_min <= payload["amount"] <= k3.policy.acquaintance_amount_max:
                matched_amounts[(src, dst)] = matched_amounts.get((src, dst), 0) + 1
    covered = set()
    bidirectional_pairs = set()
    for (src, dst), count in counts.items():
        if (
            src < dst
            and count >= k3.policy.acquaintance_transfers
            and counts.get((dst, src), 0) >= k3.policy.acquaintance_transfers
            and matched_amounts.get((src, dst), 0) >= k3.policy.acquaintance_transfers
            and matched_amounts.get((dst, src), 0) >= k3.policy.acquaintance_transfers
        ):
            bidirectional_pairs.add((src, dst))
            covered.update((src, dst))
    return covered, bidirectional_pairs


def test_S1_S3_k3_10_members_balances_each_period_and_everyone_receives_once():
    spec_policy = load_k3_policy()
    assert spec_policy.members_min == 10 and spec_policy.members_max == 15
    policy = replace(spec_policy, members_min=10, members_max=10)
    ledger, world, k3 = build(policy=policy)
    try:
        assert len(k3.members) == 10
        assert k3.treasurer not in k3.members
        assert len({k3.treasurer.account, *(m.account for m in k3.members)}) == 11
        assert {k3.treasurer.party, *(m.party for m in k3.members)} <= {
            world.residents[i].party for i in world.layout.individuals
        }
        world.advance(world.policy.scenario_start)
        assert k3.ring is None and k3.completed_rounds == 0
        member_accounts = {m.account for m in k3.members}
        assert any(
            e["payload"]["from_ref"] in member_accounts
            for e in ledger.scan(type_="TransferInitiated")
        )
        covered, pairs = _bidirectional_prior_ties(ledger, world, k3)
        assert pairs
        assert Fraction(len(covered), len(k3.members)) >= Fraction(
            policy.acquaintance_share_numerator, policy.acquaintance_share_denominator
        )
        assert Fraction(len(covered), len(k3.members)) >= Fraction(1, 2)
        recipients = []
        discounts_seen = False
        for i in range(10):
            due = k3.start_time + i * WEEK
            world.advance(due - 1)
            before = ledger.head()["ledger_offset"]
            world.advance(due)
            events = ledger.scan(before + 1, type_="TransferInitiated")
            assert len(events) == 11
            incoming = [e["payload"] for e in events[:-1]]
            out = events[-1]["payload"]
            assert {p["from_ref"] for p in incoming} == member_accounts
            assert all(p["to_ref"] == k3.treasurer.account for p in incoming)
            assert all(0 < p["amount"] <= policy.stake for p in incoming)
            if i < 9 and any(p["amount"] < policy.stake for p in incoming):
                discounts_seen = True
            assert out["from_ref"] == k3.treasurer.account
            assert out["to_ref"] in member_accounts
            assert out["amount"] == sum(p["amount"] for p in incoming)
            recipients.append(out["to_ref"])
            assert k3.groups.balance(k3.ring._pool) == 0
        world.advance(world.policy.end)
        assert discounts_seen
        assert k3.completed_rounds == 10 and k3.remaining == 0
        assert len(recipients) == 10 and set(recipients) == member_accounts
        assert len(ledger.scan(type_="AccountOpened")) == 19
        assert all(ledger.cat.spec(e["type"])[0].family == "world" for e in ledger.scan())
        postings = ledger.scan(type_="PostingRecorded")
        assert sum(
            p["payload"]["amount"] * (1 if p["payload"]["direction"] == "credit" else -1)
            for p in postings
        ) == 0
        people = {r.account for r in world.residents}
        assert all(
            e["payload"]["balance_after"] >= 0
            for e in postings if e["payload"]["account_id"] in people
        )
        assert ledger.verify_chain()
    finally:
        ledger.db.close()


@pytest.mark.parametrize("seed", [31, 37])
def test_S1_S3_k3_prior_bidirectional_ties_coverage_and_timing_in_ledger(seed):
    policy = load_k3_policy()
    ledger, world, k3 = build(seed=seed, policy=policy)
    try:
        world.advance(world.policy.scenario_start)
        assert k3.ring is None
        covered, pairs = _bidirectional_prior_ties(ledger, world, k3)
        assert len(pairs) >= 1
        assert Fraction(len(covered), len(k3.members)) >= Fraction(
            policy.acquaintance_share_numerator, policy.acquaintance_share_denominator
        )
        assert Fraction(len(covered), len(k3.members)) >= Fraction(1, 2)
        assert Fraction(len(covered), 1 + len(k3.members)) >= Fraction(1, 2)
        scenario_iso = fmt_time(world.policy.scenario_start)
        start_iso = fmt_time(k3.start_time)
        assert all(e["occurred_at"] < scenario_iso < start_iso for e in ledger.scan(type_="TransferInitiated"))
        world.advance(world.policy.end)
        assert ledger.verify_chain()
    finally:
        ledger.db.close()


def test_S3_k3_normative_income_periods_and_phases_all_achieve_actual_prior_coverage():
    base_policy = load_k3_policy()
    full_tie_policy = replace(
        base_policy,
        members_min=10,
        members_max=10,
        acquaintance_share_numerator=1,
        acquaintance_share_denominator=1,
    )
    seen_four_week_phases = set()
    for seed in range(31, 41):
        ledger, world, k3 = build(
            seed=seed,
            policy=full_tie_policy,
            income_profiles=(IncomePolicy(weight=1, period_weeks=4),),
        )
        try:
            member_indices = [
                i for i, r in enumerate(world.residents) if r in k3.members
            ]
            seen_four_week_phases.update(world._income_phases[i] for i in member_indices)
            world.advance(world.policy.scenario_start)
            covered, _ = _bidirectional_prior_ties(ledger, world, k3)
            assert covered == {m.account for m in k3.members}
            world.advance(world.policy.end)
            assert k3.completed_rounds == 10
            assert ledger.verify_chain()
        finally:
            ledger.db.close()
        if seen_four_week_phases == {0, 1, 2, 3}:
            break
    assert seen_four_week_phases == {0, 1, 2, 3}

    seen_normative = set()
    for seed in range(31, 45):
        ledger, world, k3 = build(seed=seed, policy=full_tie_policy)
        try:
            member_indices = [
                i for i, r in enumerate(world.residents) if r in k3.members
            ]
            for i in member_indices:
                seen_normative.add((world._income_periods[i], world._income_phases[i]))
            world.advance(world.policy.scenario_start)
            covered, _ = _bidirectional_prior_ties(ledger, world, k3)
            assert covered == {m.account for m in k3.members}
            assert ledger.verify_chain()
        finally:
            ledger.db.close()
        if seen_normative == {(1, 0), (2, 0), (2, 1), (4, 0), (4, 1), (4, 2), (4, 3)}:
            break
    assert seen_normative == {(1, 0), (2, 0), (2, 1), (4, 0), (4, 1), (4, 2), (4, 3)}


def test_S1_S2_k3_no_shared_device_linkage_or_extra_accounts_introduced():
    ledger_base, world_base, _ = build(attach=False)
    ledger_k3, world_k3, _ = build(attach=True)
    try:
        world_base.advance(world_base.policy.end)
        world_k3.advance(world_k3.policy.end)
        for event_type in ("PartyRegistered", "AccountOpened", "KYCVerified", "DeviceBound"):
            base_payloads = [e["payload"] for e in ledger_base.scan(type_=event_type)]
            k3_payloads = [e["payload"] for e in ledger_k3.scan(type_=event_type)]
            assert base_payloads == k3_payloads

        bindings = [e["payload"] for e in ledger_k3.scan(type_="DeviceBound")]
        device_to_accounts: dict[str, set[str]] = {}
        account_to_devices: dict[str, set[str]] = {}
        for item in bindings:
            device_to_accounts.setdefault(item["device_id"], set()).add(item["account_id"])
            account_to_devices.setdefault(item["account_id"], set()).add(item["device_id"])
        assert all(len(accounts) == 1 for accounts in device_to_accounts.values())
        assert all(len(devices) == 1 for devices in account_to_devices.values())

        for event in ledger_k3.scan(type_="SessionStarted"):
            payload = event["payload"]
            assert account_to_devices[payload["account_id"]] == {payload["device_id"]}

        for event in ledger_k3.scan():
            text = yaml.safe_dump(event["payload"], allow_unicode=True).lower()
            for token in ("k3", "hui", "ponzi", "acquaintance"):
                assert token not in text
    finally:
        ledger_base.db.close()
        ledger_k3.db.close()


def test_S1_S3_k3_respects_existing_rotation_and_group_reserves():
    policy = replace(load_k3_policy(), members_min=10, members_max=10)
    ledger, world, k3 = build(population=30, policy=policy, rotations=(("L1_hui_thuong", 1),))
    try:
        world.advance(world.policy.scenario_start)
        covered, _ = _bidirectional_prior_ties(ledger, world, k3)
        assert Fraction(len(covered), len(k3.members)) >= Fraction(1, 2)
        world.advance(world.policy.end)
        assert k3.completed_rounds == 10
        postings = ledger.scan(type_="PostingRecorded")
        assert sum(
            p["payload"]["amount"] * (1 if p["payload"]["direction"] == "credit" else -1)
            for p in postings
        ) == 0
        people = {r.account for r in world.residents}
        assert all(
            e["payload"]["balance_after"] >= 0
            for e in postings if e["payload"]["account_id"] in people
        )
        assert ledger.verify_chain()
    finally:
        ledger.db.close()


def test_S8_k3_split_advance_sqlite_bytes_match(tmp_path):
    policy = replace(load_k3_policy(), members_min=10, members_max=10)
    heads = []
    for name in ("a", "b"):
        ledger, world, k3 = build(tmp_path / name, policy=policy)
        try:
            with ledger.group():
                if name == "b":
                    world.advance(parse_time(world.policy.baseline_start) + 4 * WEEK)
                    world.advance(world.policy.scenario_start)
                    world.advance(k3.start_time + 2 * WEEK)
                world.advance(world.policy.end)
            heads.append(ledger.head())
        finally:
            ledger.db.close()
    assert heads[0] == heads[1]
    assert (tmp_path / "a").read_bytes() == (tmp_path / "b").read_bytes()
    assert (tmp_path / "a.keys").read_bytes() == (tmp_path / "b.keys").read_bytes()


def test_S1_S4_k3_12_week_horizon_leaves_15_member_circle_untruncated():
    policy = replace(load_k3_policy(), members_min=15, members_max=15)
    ledger, world, k3 = build(scenario_weeks=12, policy=policy)
    try:
        assert len(k3.members) == 15
        world.advance(world.policy.scenario_start)
        covered, _ = _bidirectional_prior_ties(ledger, world, k3)
        assert Fraction(len(covered), len(k3.members)) >= Fraction(1, 2)
        world.advance(world.policy.end)
        assert k3.completed_rounds == 12 and k3.remaining == 3
        assert k3.groups.balance(k3.ring._pool) == 0
        assert len(k3.ring._received) == 12
        assert len(ledger.scan(type_="AccountOpened")) == 19
        assert all(ledger.cat.spec(e["type"])[0].family == "world" for e in ledger.scan())
        assert ledger.verify_chain()
    finally:
        ledger.db.close()


@pytest.mark.parametrize("bad_ops", [
    "hai dây 10–15 chân; bỏ thăm có lãi; người quen",
    "một dây 10–15 chân; không lãi; người quen",
    "một dây 10–15 chân; bỏ thăm có lãi",
    "một dây 15–10 chân; bỏ thăm có lãi; người quen",
    "một dây 1–15 chân; bỏ thăm có lãi; người quen",
])
def test_S4_invalid_k3_ops_rejected(tmp_path, bad_ops):
    spec_path = tmp_path / "kich-ban.yaml"
    spec_path.write_text(
        yaml.safe_dump({"version": 1, "scenarios": {"K3": {"ops": bad_ops}}}, allow_unicode=True),
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        load_k3_policy(spec_path)


@pytest.mark.parametrize("changes", [
    {"bid_max": 0},
    {"bid_max": 20000},
    {"bid_max": True},
    {"stake": 0},
    {"due_day": 0},
    {"due_day": 7},
    {"version": 1},
    {"version": 3},
    {"members_min": 1},
    {"members_max": 9},
    {"acquaintance_share_numerator": 2, "acquaintance_share_denominator": 5},
    {"acquaintance_share_numerator": 6, "acquaintance_share_denominator": 5},
    {"acquaintance_transfers": 0},
    {"acquaintance_amount_min": 0},
    {"acquaintance_amount_min": 35000, "acquaintance_amount_max": 30000},
    {"acquaintance_amount_min": 11000, "acquaintance_amount_max": 14000, "acquaintance_amount_step": 5000},
])
def test_S4_invalid_k3_policy_rejected(changes):
    base = load_k3_policy()
    with pytest.raises(ValueError):
        K3Policy(**{**base.__dict__, **changes})


def test_S4_k3_created_after_warmup_fails_closed_without_writing_past_events():
    for target in ("baseline", "scenario"):
        ledger, world, _ = build(attach=False)
        try:
            until = (
                parse_time(world.policy.baseline_start)
                if target == "baseline"
                else world.policy.scenario_start
            )
            world.advance(until)
            before = ledger.head(), tuple(world.schedule._queue), world.available_balance
            with pytest.raises(ValueError, match="before advance"):
                K3Scenario(world, load_k3_policy())
            assert (ledger.head(), tuple(world.schedule._queue), world.available_balance) == before
            assert not hasattr(world, "_k3_scenario")
        finally:
            ledger.db.close()


def test_S4_bad_budget_or_cadence_rejected_before_changing_hook_or_schedule():
    ledger, world, _ = build(attach=False)
    try:
        before = ledger.head(), tuple(world.schedule._queue), world.available_balance
        for bad in (
            replace(load_k3_policy(), stake=world.policy.income_min),
            replace(load_k3_policy(), due_day=world.policy.inflow_jitter_days),
            replace(
                load_k3_policy(),
                acquaintance_amount_min=150000,
                acquaintance_amount_max=150000,
                acquaintance_amount_step=50000,
            ),
        ):
            with pytest.raises(ValueError, match="income cadence"):
                K3Scenario(world, bad)
            assert (ledger.head(), tuple(world.schedule._queue), world.available_balance) == before
            assert not hasattr(world, "_k3_scenario")
    finally:
        ledger.db.close()


def test_S4_k3_retry_after_accepted_acquaintance_transfer_matches_uninterrupted_head(monkeypatch):
    policy = replace(load_k3_policy(), members_min=10, members_max=10)
    heads = []
    for fail in (False, True):
        ledger, world, k3 = build(policy=policy)
        try:
            if fail:
                original = world.ops.transfer
                fired = False

                def interrupt(*args, _original=original, **kwargs):
                    nonlocal fired
                    result = _original(*args, **kwargs)
                    if not fired and args[0].startswith("id:"):
                        fired = True
                        raise RuntimeError("after accepted acquaintance transfer")
                    return result

                monkeypatch.setattr(world.ops, "transfer", interrupt)
                with pytest.raises(RuntimeError):
                    world.advance(world.policy.scenario_start)
                monkeypatch.setattr(world.ops, "transfer", original)
            world.advance(world.policy.end)
            assert k3.completed_rounds == 10
            assert ledger.verify_chain()
            heads.append(ledger.head())
        finally:
            ledger.db.close()
    assert heads[0] == heads[1]


@pytest.mark.parametrize("method", ["contribute", "pay"])
def test_S4_k3_retry_after_accepted_transfer_matches_uninterrupted_head(monkeypatch, method):
    policy = replace(load_k3_policy(), members_min=10, members_max=10)
    heads = []
    for fail in (False, True):
        ledger, world, _ = build(policy=policy, attach=False)
        try:
            shared_groups = GroupOperations(world.ops)
            k3 = K3Scenario(world, policy, groups=shared_groups)
            assert k3.groups is shared_groups
            if fail:
                original = getattr(shared_groups, method)
                fired = False

                def interrupt(*args, _original=original, **kwargs):
                    nonlocal fired
                    result = _original(*args, **kwargs)
                    if not fired:
                        fired = True
                        raise RuntimeError("after accepted transfer")
                    return result

                monkeypatch.setattr(shared_groups, method, interrupt)
                with pytest.raises(RuntimeError):
                    world.advance(world.policy.end)
            world.advance(world.policy.end)
            assert k3.completed_rounds == 10
            assert ledger.verify_chain()
            heads.append(ledger.head())
        finally:
            ledger.db.close()
    assert heads[0] == heads[1]
