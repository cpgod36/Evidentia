from dataclasses import replace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from evidentia.ledger import Ledger
from evidentia_gen import SimulatedClock
from evidentia_gen.background import DAY, WEEK, BackgroundPopulation, load_background_policy
from evidentia_gen.commerce import load_commerce_policy
from evidentia_gen.population import PopulationComposition
from evidentia_gen.rotation_background import RotationBackground, load_rotation_policy


def build(path=":memory:", *, seed=31, attach=True, variants=False):
    population = 40 if variants else 30
    policy = replace(load_background_policy(), population=population, background_weeks=8, scenario_weeks=8)
    ledger = Ledger(path, institution_id="inst:synthetic", ledger_kind="synthetic",
                    clock=SimulatedClock(policy.setup_start), seed=str(seed).encode())
    counts = (("L1_hui_thuong", 1), ("L2_hui_bo_tham", 1), ("L5_hui_nhieu_day", 2)) if variants else (
        ("L1_hui_thuong", 2),)
    world = BackgroundPopulation(seed, ledger, policy, commerce=load_commerce_policy(),
                                 composition=PopulationComposition(population, 1, 1, groups=counts))
    policies = tuple(load_rotation_policy(k) for k in ("ordinary", "auction", "overlap")) if variants else (
        load_rotation_policy())
    rotation = RotationBackground(world, policies) if attach else None
    return ledger, world, rotation


def test_S1_S3_rotations_continue_with_normal_income_and_protect_next_dues():
    ledger, world, rotation = build()
    try:
        baseline = world.policy.scenario_start - 8 * WEEK
        world.advance(baseline + 4 * DAY)
        plan = rotation._plans[0]
        assigned = [i for p in rotation._plans for i in (p.host, *p.members)]
        assert len(assigned) == len(set(assigned))
        assert set(assigned) <= set(world.layout.individuals)
        member = plan.members[0]
        account = world.residents[member].account
        reserve = min(rotation._reserve_periods, plan.remaining) * rotation.policy.stake
        assert rotation.groups.available(account) >= reserve
        donor = max((r for i, r in enumerate(world.residents) if i not in assigned),
                    key=lambda r: world.ops.balance(r.account))
        pool = rotation.groups.create("other-held", account, (donor.account,))
        rotation.groups.contribute("other-held-in", pool, donor.account, 1)
        world._spend("forced-personal", member, world.residents[plan.host].account, world.ops.balance(account))
        assert rotation.groups.available(account) == reserve
        assert world.ops.balance(account) == reserve + 1
        world.advance(world.policy.end)
        assert all(p.remaining == 0 and len(p.rings) == p.cycles for p in rotation._plans)
        assert all(r.completed_rounds == len(p.members) for p in rotation._plans for r in p.rings.values())
        assert any(p.cycles > 1 for p in rotation._plans)
        assert len(ledger.scan(type_="AccountOpened")) == 31
        assert rotation.groups.balance(pool) == 1
        assert ledger.verify_chain()
        postings = ledger.scan(type_="PostingRecorded")
        assert sum(p["payload"]["amount"] * (1 if p["payload"]["direction"] == "credit" else -1)
                   for p in postings) == 0
        people = {r.account for r in world.residents}
        assert all(e["payload"]["balance_after"] >= 0 for e in postings if e["payload"]["account_id"] in people)
        assert [p.key for p in rotation._plans] == ["L1_hui_thuong/0", "L1_hui_thuong/1"]
        assert [len(p.members) for p in rotation._plans] == [
            p.policy.members_min + int(world.ids.ref("rotation-size", "L1_hui_thuong", i)[3:], 16) % (
                p.policy.members_max - p.policy.members_min + 1)
            for i, p in enumerate(rotation._plans)
        ]
        assert all(r._key == f"rotation/{p.key}/{c}" for p in rotation._plans for c, r in p.rings.items())
        for p in rotation._plans:
            assert world.residents[p.members[0]].account in rotation._accounts
            assert rotation.available(world.residents[p.members[0]].account) == rotation.groups.available(
                world.residents[p.members[0]].account)
    finally:
        ledger.db.close()


@given(seed=st.integers(0, 20))
@settings(max_examples=4, deadline=None)
def test_S8_seed_and_advance_partition_match(seed):
    heads = []
    for split in (False, True):
        ledger, world, _ = build(seed=seed)
        try:
            if split:
                world.advance(world.policy.scenario_start)
            world.advance(world.policy.end)
            heads.append(ledger.head())
        finally:
            ledger.db.close()
    assert heads[0] == heads[1]


@pytest.mark.parametrize("variants", [False, True])
def test_S8_rotation_world_repeated_sqlite_bytes(tmp_path, variants):
    for name in ("a", "b"):
        ledger, world, _ = build(tmp_path / name, variants=variants)
        try:
            with ledger.group():
                if name == "b":
                    world.advance(world.policy.scenario_start)
                world.advance(world.policy.end)
        finally:
            ledger.db.close()
    assert (tmp_path / "a").read_bytes() == (tmp_path / "b").read_bytes()
    assert (tmp_path / "a.keys").read_bytes() == (tmp_path / "b.keys").read_bytes()


def test_S4_duplicate_install_rejected():
    ledger, world, _ = build()
    try:
        with pytest.raises(ValueError, match="already"):
            RotationBackground(world, load_rotation_policy())
    finally:
        ledger.db.close()


@pytest.mark.parametrize("changes", [{"stake": True}, {"stake": 0}, {"members_min": 1}, {"due_day": 7},
                                    {"bid_max": True}, {"bid_max": 10000}, {"overlap_members": 3}])
def test_S4_invalid_rotation_policy_rejected(changes):
    with pytest.raises(ValueError):
        replace(load_rotation_policy(), **changes)


def test_S4_unsupported_income_budget_rejected_before_install():
    ledger, world, _ = build(attach=False)
    try:
        head = ledger.head()
        with pytest.raises(ValueError, match="income cadence"):
            RotationBackground(world, replace(load_rotation_policy(), stake=world.policy.income_min))
        assert ledger.head() == head and not hasattr(world, "_rotation_background")
    finally:
        ledger.db.close()


def test_S1_S3_overlapping_dues_add_and_pools_balance_without_new_income():
    ledger, world, rotation = build(variants=True)
    try:
        overlap = [p for p in rotation._plans if p.policy.count_key == "L5_hui_nhieu_day"]
        assert [p.key for p in rotation._plans] == [
            "L1_hui_thuong/0", "L2_hui_bo_tham/0", "L5_hui_nhieu_day/0", "L5_hui_nhieu_day/1"]
        assert len(overlap) == 2 and overlap[0].host == overlap[1].host
        shared = set(overlap[0].members) & set(overlap[1].members)
        assert len(shared) == 2
        member = min(shared)
        account = world.residents[member].account
        world.advance(world.policy.scenario_start - 8 * WEEK + 4 * DAY)
        # Hai dây, mỗi dây dành 4 kỳ * 5.000; giữ cả tiền của quỹ khác trong ví.
        host = world.residents[overlap[0].host]
        pool = rotation.groups.create("held-by-shared-member", account, (host.account,))
        rotation.groups.contribute("held-by-shared-member/in", pool, host.account, 1)
        world._spend("drain-shared-personal", member, host.account, world.ops.balance(account))
        assert rotation.groups.available(account) == 40000
        assert world.ops.balance(account) == 40001 and rotation.available(account) == 0
        world.advance(world.policy.end)
        assert all(p.remaining == 0 for p in rotation._plans)
        assert all(rotation.groups.balance(r._pool) == 0 for p in rotation._plans for r in p.rings.values())
        assert rotation.groups.balance(pool) == 1
        assert rotation.available(account) == rotation.groups.available(account)
        assert len(ledger.scan(type_="AccountOpened")) == 41
        people = {r.account for r in world.residents}
        postings = ledger.scan(type_="PostingRecorded")
        assert all(e["payload"]["balance_after"] >= 0 for e in postings if e["payload"]["account_id"] in people)
        assert sum(e["payload"]["amount"] * (1 if e["payload"]["direction"] == "credit" else -1)
                   for e in postings) == 0
        assert ledger.verify_chain()
    finally:
        ledger.db.close()


def test_S4_combined_overlapping_budget_rejected_before_install():
    ledger, world, _ = build(attach=False, variants=True)
    try:
        policy = replace(load_rotation_policy("overlap"), stake=30000)
        before = ledger.head(), tuple(world.schedule._queue), world.available_balance
        # Mỗi dây riêng 120.000 đủ, hai dây chung 240.000 vượt thu nhập tối thiểu.
        with pytest.raises(ValueError, match="income cadence"):
            RotationBackground(world, policy)
        assert (ledger.head(), tuple(world.schedule._queue), world.available_balance) == before
        assert not hasattr(world, "_rotation_background")
    finally:
        ledger.db.close()
