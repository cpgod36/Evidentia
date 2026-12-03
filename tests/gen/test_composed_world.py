"""Ghép đúng tổng khách, đời sống shop/startup và người từ các pool có sẵn (10.S1–S8)."""

import re
from collections import Counter, defaultdict
from dataclasses import replace
from unittest.mock import patch

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from evidentia.canon import canonical, parse_time
from evidentia.ledger import Ledger, WriteRejected
from evidentia_gen import SimulatedClock
from evidentia_gen.background import WEEK, BackgroundPopulation, load_background_policy
from evidentia_gen.commerce import load_commerce_policy
from evidentia_gen.population import PopulationComposition
from tests.gen.test_fault_operations import assert_bookkeeping
from tests.gen.test_foundation import customers, source


def composed(path=":memory:", seed=31):
    policy = replace(load_background_policy(), population=12, background_weeks=2, scenario_weeks=2)
    composition = PopulationComposition(policy.population, shops=3, startups=1, declared_individuals=7)
    clock = SimulatedClock(policy.setup_start)
    ledger = Ledger(path, institution_id="inst:synthetic", ledger_kind="synthetic", clock=clock, seed=str(seed).encode())
    world = BackgroundPopulation(seed, ledger, policy, composition=composition, commerce=load_commerce_policy())
    return ledger, world


def test_S3_composed_world_registers_every_customer_once_and_uses_correct_business_context():
    ledger, world = composed()
    try:
        world.advance(world.policy.end)
        customer_accounts = {r.account for r in world.residents}
        openings = [e["payload"] for e in ledger.scan(type_="AccountOpened")
                    if e["payload"]["account_id"] in customer_accounts]
        party_kinds = {e["payload"]["party_id"]: e["payload"]["party_kind"]
                       for e in ledger.scan(type_="PartyRegistered")}
        assert len(openings) == len(customer_accounts) == 12
        assert Counter(p["account_type"] for p in openings) == {"wallet": 8, "merchant_settlement": 3, "current": 1}
        assert Counter(party_kinds[p["holder_party_id"]] for p in openings) == {"individual": 8, "organization": 4}
        merchants = ledger.scan(type_="MerchantOnboarded")
        assert {e["payload"]["settlement_account_id"] for e in merchants} == {
            world.residents[i].account for i in world.layout.shops} | set(world.settlements.values())
        declarations = ledger.scan(type_="BusinessProfileDeclared")
        verifications = ledger.scan(type_="BusinessProfileVerified")
        assert len(declarations) == len(verifications) == 4
        assert {e["payload"]["profile_ref"] for e in verifications} == {e["id"] for e in declarations}
        assert all(e["assertion"] == "attested" for e in verifications)
        accounts_by_type = {p["account_id"]: p["account_type"] for p in openings}
        assert all(world.ops.balance(account) >= 0 for account in accounts_by_type)
        assert all(ledger.cat.spec(e["type"])[0].family == "world" for e in ledger.scan())
        assert_bookkeeping(ledger)
    finally:
        ledger.db.close()


def test_S3_all_people_and_organizations_live_before_and_during_scenario_zero():
    ledger, world = composed()
    try:
        world.advance(world.policy.end)
        accounts = {r.account for r in world.residents}
        for left, right in ((parse_time(world.policy.baseline_start), world.policy.scenario_start),
                            (world.policy.scenario_start, world.policy.end)):
            posts = [e for e in ledger.scan(type_="PostingRecorded") if left <= parse_time(e["occurred_at"]) < right]
            assert {e["payload"]["account_id"] for e in posts if e["payload"]["account_id"] in accounts} == accounts
            assert {e["payload"]["account_id"] for e in posts if e["payload"]["direction"] == "debit"
                    and e["payload"]["account_id"] in accounts} == accounts
        head = ledger.head()
        selected = world.select_members(8, "K1-private")
        assert {r.account for r in selected} == {world.residents[i].account for i in world.layout.individuals}
        with pytest.raises(ValueError):
            world.select_members(9, "K1-private")
        assert ledger.head() == head
        assert "K1" not in canonical(world.describe()).decode()
        # ULID ngẫu nhiên có thể chứa hai ký tự K1; kiểm token ca, không khớp đoạn trong mã mờ.
        assert re.search(r"(?<![A-Za-z0-9])K1(?![A-Za-z0-9])", canonical(ledger.scan()).decode()) is None
    finally:
        ledger.db.close()


def test_S1_retail_payroll_and_external_suppliers_use_shared_money_operations():
    ledger, world = composed()
    try:
        world.advance(world.policy.end)
        people = {world.residents[i].account for i in world.layout.individuals}
        shops = {world.residents[i].account for i in world.layout.shops}
        businesses = shops | {world.residents[i].account for i in world.layout.startups}
        purchases, payroll, suppliers = [], [], []
        repeated = defaultdict(set)
        start = parse_time(world.policy.baseline_start)
        for event in ledger.scan(type_="TransferInitiated"):
            p = event["payload"]
            if p["from_ref"] in people and p["to_ref"] in shops:
                purchases.append(p)
                repeated[p["from_ref"], p["to_ref"]].add((parse_time(event["occurred_at"]) - start) // WEEK)
            if p["from_ref"] in businesses and p["to_ref"] in people:
                payroll.append(p)
            if p["from_ref"] in businesses and p["rail"] == "interbank_fast":
                suppliers.append(p)
                assert p["to_ref"] not in businesses | people
                assert p["end_to_end_id"]
        assert purchases and payroll and suppliers
        assert any(len(weeks) > 1 for weeks in repeated.values())
        assert_bookkeeping(ledger)
    finally:
        ledger.db.close()


def test_S4_organization_onboarding_retries_without_duplicate_accounts_or_profiles():
    ledger, world = composed()
    original = ledger.append
    rejected = False

    def transient(batch, sender, expected=None):
        nonlocal rejected
        if not rejected and any(s.type == "MerchantOnboarded" for s in batch):
            rejected = True
            raise WriteRejected("W1", "temporary source failure")
        return original(batch, sender, expected)

    try:
        with patch.object(ledger, "append", side_effect=transient), pytest.raises(WriteRejected):
            world.advance(world.policy.scenario_start)
        assert rejected
        world.advance(world.policy.scenario_start)
        # gồm clearing nội bộ và tài khoản merchant của startup
        assert len(ledger.scan(type_="AccountOpened")) == world.policy.population + 2
        assert len(ledger.scan(type_="MerchantOnboarded")) == 4
        assert len(ledger.scan(type_="BusinessProfileDeclared")) == 4
        assert len(ledger.scan(type_="BusinessProfileVerified")) == 4
        assert_bookkeeping(ledger)
    finally:
        ledger.db.close()


def render(cuts, path=":memory:"):
    ledger, world = composed(path)
    try:
        start = parse_time(world.policy.baseline_start)
        for cut in sorted(cuts):
            world.advance(start + cut)
        world.advance(world.policy.end)
        assert_bookkeeping(ledger)
        return canonical(ledger.scan()), ledger.head()
    finally:
        ledger.db.close()


@given(st.lists(st.integers(min_value=0, max_value=4 * WEEK), max_size=8))
@settings(max_examples=8, deadline=None)
def test_S8_composed_world_is_invariant_under_partitioned_advance(cuts):
    assert render(cuts) == render([])


def test_T2_composed_database_and_keys_match_bytes(tmp_path):
    first, second = tmp_path / "one.db", tmp_path / "two.db"
    assert render([], first) == render([WEEK, 2 * WEEK], second)
    assert first.read_bytes() == second.read_bytes()
    assert first.with_suffix(".db.keys").read_bytes() == second.with_suffix(".db.keys").read_bytes()


def test_S1_external_payment_targets_external_counterparty_and_balances_clearing():
    ledger, _, ops = source()
    try:
        bank, payer, payee = customers(ops)
        ops.deposit("fund", payer, 100, clearing=bank, external_key="employer")
        payment = ops.pay_external("goods", payer, 40, clearing=bank, external_key="supplier")
        p, = [e["payload"] for e in ledger.scan(type_="TransferInitiated") if e["payload"]["transfer_id"] == payment]
        assert p["to_ref"] == ops.ids.ref("external", "supplier") and p["from_ref"] == payer
        assert [ops.balance(a) for a in (bank, payer)] == [-60, 60]
        head = ledger.head()
        assert ops.pay_external("goods", payer, 40, clearing=bank, external_key="supplier") == payment
        with pytest.raises(ValueError, match="different inputs"):
            ops.pay_external("goods", payer, 41, clearing=bank, external_key="supplier")
        with pytest.raises(ValueError, match="insufficient"):
            ops.pay_external("too-much", payer, 61, clearing=bank, external_key="supplier")
        with pytest.raises(ValueError, match="internal"):
            ops.pay_external("bad-clearing", payer, 1, clearing=payee, external_key="supplier")
        assert ledger.head() == head
        assert_bookkeeping(ledger)
    finally:
        ledger.db.close()


def test_S4_external_payment_retry_after_rejection_does_not_consume_balance():
    ledger, _, ops = source()
    try:
        bank, payer, _ = customers(ops)
        ops.deposit("fund", payer, 100, clearing=bank, external_key="employer")
        head = ledger.head()
        with patch.object(ledger, "append", side_effect=WriteRejected("W1", "temporary")), pytest.raises(WriteRejected):
            ops.pay_external("goods", payer, 40, clearing=bank, external_key="supplier")
        assert ledger.head() == head and ops.balance(payer) == 100
        ops.pay_external("goods", payer, 40, clearing=bank, external_key="supplier")
        assert ops.balance(payer) == 60
        assert_bookkeeping(ledger)
    finally:
        ledger.db.close()


@pytest.mark.parametrize("change", [{"volume_min": True}, {"volume_max": 1}, {"volume_step": 0},
                                    {"shopping_numerator": 5}, {"supplier_numerator": 2},
                                    {"payroll_numerator": 3}, {"supplier_count": 0}])
def test_S8_invalid_commerce_parameters_are_rejected(change):
    with pytest.raises(ValueError):
        replace(load_commerce_policy(), **change)


def test_S8_composition_and_activity_policy_must_match_before_any_events():
    policy = replace(load_background_policy(), population=12)
    ledger = Ledger(":memory:", institution_id="inst:synthetic", ledger_kind="synthetic",
                    clock=SimulatedClock(policy.setup_start), seed=b"31")
    try:
        composition = PopulationComposition(11, shops=2, startups=1)
        with pytest.raises(ValueError, match="together"):
            BackgroundPopulation(31, ledger, policy, composition=composition)
        with pytest.raises(ValueError, match="match population"):
            BackgroundPopulation(31, ledger, policy, composition=composition, commerce=load_commerce_policy())
        assert ledger.head()["ledger_offset"] == 0
    finally:
        ledger.db.close()
