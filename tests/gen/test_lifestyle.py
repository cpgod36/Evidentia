"""Thu nhập theo chu kỳ, nhiều người nhận và chi từ tiền tích lũy (10.S1, S3, S8)."""

from collections import defaultdict
from dataclasses import replace
from itertools import pairwise
from unittest.mock import patch

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from evidentia.canon import parse_time
from evidentia.ledger import WriteRejected
from evidentia_gen.background import WEEK, IncomePolicy
from tests.gen.test_background import background, small_policy


@pytest.mark.parametrize("period", [1, 2, 4])
def test_S3_periodic_income_is_paid_on_schedule_and_keeps_source_identity(period):
    policy = replace(small_policy(), income_profiles=(IncomePolicy(1, period),),
                     background_weeks=4, scenario_weeks=4)
    ledger, population = background(policy=policy)
    try:
        population.advance(policy.end)
        by_account = defaultdict(list)
        start = parse_time(policy.baseline_start)
        for event in ledger.scan():
            if event["type"] == "InboundTransferReceived":
                by_account[event["payload"]["to_account_id"]].append(event)
        assert set(by_account) == {resident.account for resident in population.residents}
        phases = {r.account: phase for r, phase in zip(population.residents, population._income_phases)}
        openings = {e["payload"]["account_id"]: parse_time(e["occurred_at"])
                    for e in ledger.scan(type_="AccountOpened")}
        for account, events in by_account.items():
            weeks = [(parse_time(e["occurred_at"]) - start) // WEEK for e in events]
            assert [week for week in weeks if week >= 0] == [
                week for week in range(8) if (week + phases[account]) % period == 0
            ]
            assert all(parse_time(e["occurred_at"]) > openings[account] for e in events)
            assert len({e["payload"]["amount"] for e in events}) == 1
            assert events[0]["payload"]["amount"] % (policy.income_step * period) == 0
            assert len({e["payload"]["from_external_account"] for e in events}) == 1
            assert len({(parse_time(e["occurred_at"]) - start) % WEEK for e in events}) == 1
    finally:
        ledger.db.close()


def test_S3_each_resident_has_multiple_distinct_payees_in_first_week_without_self_payment():
    ledger, population = background()
    try:
        population.advance(parse_time(population.policy.baseline_start) + WEEK - 1)
        targets = defaultdict(set)
        for event in ledger.scan():
            if event["type"] == "TransferInitiated" and event["payload"]["rail"] == "internal":
                payload = event["payload"]
                assert payload["from_ref"] != payload["to_ref"]
                targets[payload["from_ref"]].add(payload["to_ref"])
        assert all(len(targets[r.account]) >= 2 for r in population.residents)
    finally:
        ledger.db.close()


def test_S3_population_contains_different_income_cadences_and_balances_can_decline_between_weeks():
    policy = replace(small_policy(), population=24, background_weeks=4, scenario_weeks=4)
    ledger, population = background(policy=policy)
    try:
        start = parse_time(policy.baseline_start)
        history = []
        for week in range(8):
            population.advance(start + (week + 1) * WEEK - 1)
            history.append({r.account: population.ops.balance(r.account) for r in population.residents})
        assert set(population._income_periods) == {1, 2, 4}
        assert all(balance >= 0 for snapshot in history for balance in snapshot.values())
        assert any(later[account] < earlier[account]
                   for earlier, later in pairwise(history) for account in earlier)
    finally:
        ledger.db.close()


@given(st.integers(min_value=0, max_value=2**32))
@settings(max_examples=12, deadline=None)
def test_W14_variable_spending_preserves_posting_sequences_and_never_overdraws(seed):
    ledger, population = background(seed=seed)
    try:
        population.advance(population.policy.end)
        accounts = {r.account for r in population.residents}
        balances, sequences, totals = {}, {}, {}
        for event in ledger.scan():
            if event["type"] != "PostingRecorded":
                continue
            p = event["payload"]
            account = p["account_id"]
            signed = p["amount"] * (1 if p["direction"] == "credit" else -1)
            balances[account] = balances.get(account, 0) + signed
            sequences[account] = sequences.get(account, 0) + 1
            totals[p["transfer_id"]] = totals.get(p["transfer_id"], 0) + signed
            assert p["posting_seq"] == sequences[account]
            assert p["balance_after"] == balances[account]
            if account in accounts:
                assert balances[account] >= 0
        assert set(totals.values()) == {0}
        assert ledger.verify_chain()
    finally:
        ledger.db.close()


def test_S4_spending_caps_to_balance_and_retries_after_rejection_without_replanning():
    ledger, population = background(policy=replace(small_policy(), income_profiles=(IncomePolicy(1, 1),)))
    try:
        population.advance(parse_time(population.policy.baseline_start) - 1)
        payer, payee = population.residents[:2]
        population.ops.deposit("test-fund", payer.account, 100, clearing=population._clearing, external_key="test")
        # SessionStarted is accepted; reject the money batch, as a source might do transiently.
        original = ledger.append

        def reject_money(batch, sender):
            if any(item.type == "TransferInitiated" for item in batch):
                raise WriteRejected("W1", "temporary")
            return original(batch, sender)

        with patch.object(ledger, "append", side_effect=reject_money), pytest.raises(WriteRejected):
            population._spend("test-expense", 0, payee.account, 150)
        assert population.ops.balance(payer.account) == 100
        population.ops.deposit("test-extra", payer.account, 100, clearing=population._clearing, external_key="test")
        population._spend("test-expense", 0, payee.account, 150)
        assert population.ops.balance(payer.account) == 100
        assert population.ops.balance(payee.account) == 100
        head = ledger.head()
        population._spend("test-expense", 0, payee.account, 150)
        assert ledger.head() == head
        population._spend("test-empty", 1, payer.account, 100)
        empty_head = ledger.head()
        population._spend("test-zero", 1, payer.account, 100)
        assert ledger.head() == empty_head
        assert population.ops.balance(payee.account) == 0
    finally:
        ledger.db.close()


@pytest.mark.parametrize("change", [
    {"income_profiles": ()}, {"income_profiles": (1,)}, {"income_profiles": []},
    {"spend_min_numerator": 0}, {"spend_max_numerator": 1}, {"spend_denominator": 0},
    {"payments_min": 0}, {"payments_max": 1}, {"payment_spacing_seconds": 0},
    {"payment_spacing_seconds": 7 * 86400},
])
def test_S8_invalid_lifestyle_policy_is_rejected_before_writing(change):
    with pytest.raises(ValueError):
        replace(small_policy(), **change)


@pytest.mark.parametrize("weight, period", [(0, 1), (True, 1), (1, 0), (1, 1.5), (1, True)])
def test_S8_income_profile_requires_positive_integer_parameters(weight, period):
    with pytest.raises(ValueError):
        IncomePolicy(weight, period)


def test_S3_four_week_income_is_staggered_across_all_four_weeks_on_tuning_seed():
    policy = replace(small_policy(), population=64, income_profiles=(IncomePolicy(1, 4),),
                     background_weeks=4, scenario_weeks=4)
    ledger, population = background(policy=policy, seed=31)
    try:
        start = parse_time(policy.baseline_start)
        population.advance(start + 4 * WEEK - 1)
        totals = [0, 0, 0, 0]
        for event in ledger.scan(type_="InboundTransferReceived"):
            week = (parse_time(event["occurred_at"]) - start) // WEEK
            if 0 <= week < 4:
                totals[week] += event["payload"]["amount"]
        assert all(total > 0 for total in totals)
        assert set(population._income_phases) == {0, 1, 2, 3}
        assert ledger.verify_chain()
    finally:
        ledger.db.close()


def test_S7_income_cannot_be_scheduled_before_account_opening():
    with pytest.raises(ValueError, match="after account opening"):
        replace(small_policy(), income_profiles=(IncomePolicy(1, 100),))
