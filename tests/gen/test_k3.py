"""Kiểm thử K3 dùng lại RotatingGroup trên dân số nền nhỏ; chỉ kiểm sổ thô."""

from dataclasses import replace

import pytest
import yaml

from evidentia.ledger import Ledger
from evidentia_gen import SimulatedClock
from evidentia_gen.background import WEEK, BackgroundPopulation, load_background_policy
from evidentia_gen.commerce import load_commerce_policy
from evidentia_gen.groups import GroupOperations
from evidentia_gen.k3 import K3Policy, K3Scenario, load_k3_policy
from evidentia_gen.population import PopulationComposition


def build(path=":memory:", *, seed=31, background_weeks=2, scenario_weeks=10,
          population=18, policy=None, groups=None, attach=True):
    world_policy = replace(
        load_background_policy(),
        population=population,
        background_weeks=background_weeks,
        scenario_weeks=scenario_weeks,
    )
    ledger = Ledger(
        path,
        institution_id="inst:synthetic",
        ledger_kind="synthetic",
        clock=SimulatedClock(world_policy.setup_start),
        seed=str(seed).encode(),
    )
    world = BackgroundPopulation(
        seed,
        ledger,
        world_policy,
        commerce=load_commerce_policy(),
        composition=PopulationComposition(population, 1, 1),
    )
    k3_policy = load_k3_policy() if policy is None else policy
    k3 = K3Scenario(world, k3_policy, groups=groups) if attach else None
    return ledger, world, k3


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
        member_accounts = {m.account for m in k3.members}
        assert any(
            e["payload"]["from_ref"] in member_accounts
            for e in ledger.scan(type_="TransferInitiated")
        )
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


def test_S8_k3_split_advance_sqlite_bytes_match(tmp_path):
    policy = replace(load_k3_policy(), members_min=10, members_max=10)
    heads = []
    for name in ("a", "b"):
        ledger, world, k3 = build(tmp_path / name, policy=policy)
        try:
            with ledger.group():
                if name == "b":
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
    {"version": 2},
    {"members_min": 1},
    {"members_max": 9},
])
def test_S4_invalid_k3_policy_rejected(changes):
    base = load_k3_policy()
    with pytest.raises(ValueError):
        K3Policy(**{**base.__dict__, **changes})


def test_S4_bad_budget_or_cadence_rejected_before_changing_hook_or_schedule():
    ledger, world, _ = build(attach=False)
    try:
        before = ledger.head(), tuple(world.schedule._queue), world.available_balance
        for bad in (
            replace(load_k3_policy(), stake=world.policy.income_min),
            replace(load_k3_policy(), due_day=world.policy.inflow_jitter_days),
        ):
            with pytest.raises(ValueError, match="income cadence"):
                K3Scenario(world, bad)
            assert (ledger.head(), tuple(world.schedule._queue), world.available_balance) == before
            assert not hasattr(world, "_k3_scenario")
    finally:
        ledger.db.close()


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
