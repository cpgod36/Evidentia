"""Dân số nền phải có đời sống trước và trong ca, không chỉ tồn tại để mang nhãn."""

from dataclasses import replace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from evidentia.canon import canonical, parse_time
from evidentia.ledger import Ledger
from evidentia_gen import SimulatedClock
from evidentia_gen.background import DAY, WEEK, BackgroundPopulation, load_background_policy


def small_policy():
    return replace(load_background_policy(), population=8, background_weeks=2, scenario_weeks=2,
                   onboarding_points=3, external_sources=2)


def background(path=":memory:", seed=31, policy=None):
    policy = policy or small_policy()
    clock = SimulatedClock(policy.setup_start)
    ledger = Ledger(path, institution_id="inst:synthetic", ledger_kind="synthetic", clock=clock, seed=str(seed).encode())
    return ledger, BackgroundPopulation(seed, ledger, policy)


def test_S3_population_has_opening_kyc_device_and_transactions_before_and_during_scenario():
    ledger, population = background()
    policy = population.policy
    try:
        population.advance(policy.end)
        records = ledger.scan()
        accounts = {resident.account for resident in population.residents}
        party_refs = {resident.party for resident in population.residents}
        opened = [event for event in records if event["type"] == "AccountOpened"
                  and event["payload"]["account_id"] in accounts]
        assert len(opened) == policy.population
        assert len({event["occurred_at"] for event in opened}) > 1
        assert all(policy.opening_min_days * DAY <= parse_time(policy.baseline_start) - parse_time(e["occurred_at"])
                   <= policy.opening_max_days * DAY for e in opened)
        verified = {e["payload"]["party_id"] for e in records if e["type"] == "KYCVerified"}
        assert verified == party_refs
        bound = {e["payload"]["account_id"] for e in records if e["type"] == "DeviceBound"}
        assert bound == accounts
        for left, right in ((parse_time(policy.baseline_start), policy.scenario_start),
                            (policy.scenario_start, policy.end)):
            posts = [e for e in records if e["type"] == "PostingRecorded" and left <= parse_time(e["occurred_at"]) < right]
            assert {e["payload"]["account_id"] for e in posts if e["payload"]["account_id"] in accounts} == accounts
            assert {e["payload"]["account_id"] for e in posts if e["payload"]["direction"] == "debit"
                    and e["payload"]["account_id"] in accounts} == accounts
        assert all(ledger.cat.spec(e["type"])[0].family == "world" for e in records)
        assert ledger.verify_chain()
    finally:
        ledger.db.close()


def test_S3_selection_uses_existing_population_without_creating_accounts_or_leaking_labels():
    ledger, population = background()
    try:
        population.advance(population.policy.scenario_start)
        before = ledger.head()
        selected = population.select_members(4, "K1-private-selection")
        assert len(selected) == 4
        assert set(selected) <= set(population.residents)
        assert selected == population.select_members(4, "K1-private-selection")
        assert ledger.head() == before
        assert "K1" not in canonical([event["payload"] for event in ledger.scan()]).decode()
        assert "K1" not in canonical(population.describe()).decode()
        with pytest.raises(ValueError):
            population.select_members(population.policy.population + 1, "x")
    finally:
        ledger.db.close()


def test_W14_population_postings_balance_and_customers_never_overdraw():
    ledger, population = background()
    try:
        population.advance(population.policy.end)
        accounts = {resident.account for resident in population.residents}
        balances, sequences, transfers = {}, {}, {}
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
        assert all(population.ops.balance(ref) == balance for ref, balance in balances.items())
    finally:
        ledger.db.close()


def render(cuts, seed=31, path=":memory:"):
    ledger, population = background(seed=seed, path=path)
    try:
        start = parse_time(population.policy.baseline_start)
        for cut in sorted(cuts):
            population.advance(start + cut)
        population.advance(population.policy.end)
        return canonical(ledger.scan()), ledger.head()
    finally:
        ledger.db.close()


@given(st.lists(st.integers(min_value=0, max_value=4 * WEEK), max_size=8))
@settings(max_examples=8, deadline=None)
def test_S8_background_advance_is_partition_invariant(cuts):
    assert render(cuts) == render([])


def test_T2_background_database_and_keys_are_byte_identical(tmp_path):
    first, second = tmp_path / "one.db", tmp_path / "two.db"
    assert render([], path=first) == render([DAY, 2 * WEEK], path=second)
    assert first.read_bytes() == second.read_bytes()
    assert first.with_suffix(".db.keys").read_bytes() == second.with_suffix(".db.keys").read_bytes()
    assert render([]) != render([], seed=32)


@pytest.mark.parametrize("change", [
    {"population": True}, {"population": 1}, {"income_step": 0}, {"income_min": -1},
    {"opening_min_days": 0}, {"opening_max_days": 1}, {"spend_numerator": 0},
    {"cash_chance_denominator": 0}, {"cash_share_numerator": 0}, {"spend_max_delay_seconds": 7 * 86400},
    {"spend_min_delay_seconds": 1.5}, {"currency": ""},
])
def test_S8_invalid_policy_is_rejected_before_world_creation(change):
    with pytest.raises(ValueError):
        replace(small_policy(), **change)


def test_S7_population_stops_at_scenario_zero_and_rejects_past_or_beyond_horizon():
    ledger, population = background()
    try:
        meta = population.advance(population.policy.scenario_start)
        assert set(meta) == {"seed", "population", "background_weeks", "scenario_weeks", "current_time", "generator_version"}
        head = ledger.head()
        assert population.advance(population.policy.scenario_start) == meta
        assert ledger.head() == head
        with pytest.raises(ValueError):
            population.advance(population.policy.setup_start)
        with pytest.raises(ValueError):
            population.advance(population.policy.end + 1)
        assert ledger.head() == head
    finally:
        ledger.db.close()
