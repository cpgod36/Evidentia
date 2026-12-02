from dataclasses import replace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from evidentia.ledger import Ledger
from evidentia_gen import SimulatedClock
from evidentia_gen.background import DAY, WEEK, BackgroundPopulation, load_background_policy
from evidentia_gen.commerce import load_commerce_policy
from evidentia_gen.funds import FundBackground, load_fund_policy
from evidentia_gen.population import PopulationComposition


def build(path=":memory:", seed=31):
    policy = replace(load_background_policy(), population=20, background_weeks=2, scenario_weeks=2)
    clock = SimulatedClock(policy.setup_start)
    ledger = Ledger(path, institution_id="inst:synthetic", ledger_kind="synthetic", clock=clock, seed=str(seed).encode())
    world = BackgroundPopulation(seed, ledger, policy,
                                 composition=PopulationComposition(20, 1, 1, groups=(("L7_quy_nhom", 3),)),
                                 commerce=load_commerce_policy())
    funds = FundBackground(world, load_fund_policy())
    return ledger, world, funds


def test_S1_S3_funds_hold_across_weeks_and_pay_only_collected_money():
    ledger, world, funds = build()
    try:
        baseline = world.policy.scenario_start - 2 * WEEK
        world.advance(baseline + 6 * DAY)
        held = sum(funds.ops.balance(f.pool) for f in funds._funds)
        assert held > 0
        fund = next(f for f in funds._funds if funds.ops.balance(f.pool))
        host = world.residents[fund.host].account
        reserved = world.ops.balance(host) - funds.ops.available(host)
        # Ép chi hết tiền tài khoản: phải giữ lại mọi quỹ đang do người này giữ.
        world._spend("forced-personal-spend", fund.host, world.residents[fund.recipient].account,
                     world.ops.balance(host))
        assert world.ops.balance(host) == reserved
        assert funds.ops.available(host) == 0
        for f in funds._funds:
            assert f.recipient not in f.members and f.host not in f.members
            assert {f.host, f.recipient, *f.members} <= set(world.layout.individuals)
        world.advance(baseline + WEEK + 5 * DAY - 1)
        assert sum(funds.ops.balance(f.pool) for f in funds._funds) == held
        world.advance(world.policy.end)
        assert all(funds.ops.balance(f.pool) == 0 for f in funds._funds)
        transfers = {e["payload"]["transfer_id"]: e["payload"] for e in ledger.scan(type_="TransferInitiated")}
        for index, fund in enumerate(funds._funds):
            for week in (1, 3):
                transfer = world.ids.ref("transfer", world.ids.ref("group-payment", f"fund-out/{index}/{week}"))
                if transfer in transfers:
                    assert transfers[transfer]["to_ref"] == world.residents[fund.recipient].account
                    assert transfers[transfer]["from_ref"] == world.residents[fund.host].account
        assert len(ledger.scan(type_="AccountOpened")) == 21
        assert ledger.verify_chain()
        postings = ledger.scan(type_="PostingRecorded")
        assert sum(e["payload"]["amount"] * (1 if e["payload"]["direction"] == "credit" else -1)
                   for e in postings) == 0
        assert all(e["payload"]["balance_after"] >= 0 for e in postings
                   if e["payload"]["account_id"] in {r.account for r in world.residents})
    finally:
        ledger.db.close()


@given(seed=st.integers(0, 20))
@settings(max_examples=4, deadline=None)
def test_S8_advance_partition_matches(seed):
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


def test_S8_repeat_sqlite_and_keys_are_identical(tmp_path):
    for tag in ("a", "b"):
        ledger, world, _ = build(tmp_path / tag)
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
            FundBackground(world, load_fund_policy())
    finally:
        ledger.db.close()


@pytest.mark.parametrize("method", ["contribute", "pay"])
def test_S4_retry_after_accepted_payment_does_not_double_pay(monkeypatch, method):
    heads = []
    for fail in (False, True):
        ledger, world, funds = build()
        try:
            if fail:
                original = getattr(funds.ops, method)
                fired = False

                def interrupted(*args, _original=original, **kwargs):
                    nonlocal fired
                    result = _original(*args, **kwargs)
                    if not fired:
                        fired = True
                        raise RuntimeError("interrupted after accepted payment")
                    return result

                monkeypatch.setattr(funds.ops, method, interrupted)
                with pytest.raises(RuntimeError, match="accepted"):
                    world.advance(world.policy.end)
            world.advance(world.policy.end)
            heads.append(ledger.head())
        finally:
            ledger.db.close()
    assert heads[0] == heads[1]
