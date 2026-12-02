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


def build(path=":memory:", *, seed=31, attach=True):
    policy = replace(load_background_policy(), population=30, background_weeks=8, scenario_weeks=8)
    ledger = Ledger(path, institution_id="inst:synthetic", ledger_kind="synthetic",
                    clock=SimulatedClock(policy.setup_start), seed=str(seed).encode())
    world = BackgroundPopulation(seed, ledger, policy, commerce=load_commerce_policy(),
                                 composition=PopulationComposition(30, 1, 1, groups=(("L1_hui_thuong", 2),)))
    rotation = RotationBackground(world, load_rotation_policy()) if attach else None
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


def test_S8_rotation_world_repeated_sqlite_bytes(tmp_path):
    for name in ("a", "b"):
        ledger, world, _ = build(tmp_path / name)
        try:
            with ledger.group():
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


@pytest.mark.parametrize("changes", [{"stake": True}, {"stake": 0}, {"members_min": 1}, {"due_day": 7}])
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
