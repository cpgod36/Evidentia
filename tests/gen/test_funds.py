from dataclasses import replace
from fractions import Fraction

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from evidentia.canon import parse_time
from evidentia.ledger import Ledger
from evidentia_gen import SimulatedClock
from evidentia_gen.background import DAY, WEEK, BackgroundPopulation, IncomePolicy, load_background_policy
from evidentia_gen.commerce import load_commerce_policy
from evidentia_gen.funds import FundBackground, FundPolicy, load_fund_policy
from evidentia_gen.population import PopulationComposition


def build(
    path=":memory:",
    seed=31,
    *,
    population=20,
    background_weeks=4,
    scenario_weeks=2,
    shops=2,
    startups=1,
    funds_count=3,
    income_profiles=None,
):
    policy = replace(
        load_background_policy(),
        population=population,
        background_weeks=background_weeks,
        scenario_weeks=scenario_weeks,
    )
    if income_profiles is not None:
        policy = replace(policy, income_profiles=income_profiles)
    clock = SimulatedClock(policy.setup_start)
    ledger = Ledger(
        path,
        institution_id="inst:synthetic",
        ledger_kind="synthetic",
        clock=clock,
        seed=str(seed).encode(),
    )
    world = BackgroundPopulation(
        seed,
        ledger,
        policy,
        composition=PopulationComposition(
            population, shops, startups, groups=(("L7_quy_nhom", funds_count),)
        ),
        commerce=load_commerce_policy(),
    )
    funds = FundBackground(world, load_fund_policy())
    return ledger, world, funds


def _assert_single_account_per_device(ledger: Ledger) -> None:
    device_accounts: dict[str, set[str]] = {}
    for event in ledger.scan(type_="DeviceBound"):
        p = event["payload"]
        device_accounts.setdefault(p["device_id"], set()).add(p["account_id"])
    assert all(len(accs) == 1 for accs in device_accounts.values())


def _assert_balanced_postings(ledger: Ledger, world: BackgroundPopulation) -> None:
    postings = ledger.scan(type_="PostingRecorded")
    assert sum(e["payload"]["amount"] * (1 if e["payload"]["direction"] == "credit" else -1) for e in postings) == 0
    resident_accounts = {r.account for r in world.residents}
    assert all(
        e["payload"]["balance_after"] >= 0
        for e in postings
        if e["payload"]["account_id"] in resident_accounts
    )


def _assert_fund_ledger_payouts(ledger: Ledger, world: BackgroundPopulation, funds: FundBackground) -> None:
    parties = {e["payload"]["party_id"]: e["payload"]["party_kind"] for e in ledger.scan(type_="PartyRegistered")}
    accounts = {
        e["payload"]["account_id"]: e["payload"]["holder_party_id"] for e in ledger.scan(type_="AccountOpened")
    }
    verified_at: dict[str, int] = {}
    for event in ledger.scan(type_="BusinessProfileVerified"):
        if event["payload"]["result"] == "match":
            party_id = event["payload"]["party_id"]
            when = parse_time(event["occurred_at"])
            verified_at[party_id] = min(when, verified_at.get(party_id, when))
    transfers = ledger.scan(type_="TransferInitiated")
    start_at = parse_time(world.policy.baseline_start) + funds.policy.start_week * WEEK
    total_weeks = world.policy.background_weeks + world.policy.scenario_weeks

    for index, fund in enumerate(funds._funds):
        host_acc = world.residents[fund.host].account
        member_accs = {world.residents[m].account for m in fund.members}
        recipient_accs = {world.residents[r].account for r in fund.recipients}
        fund_in_ids = {
            world.ids.ref("transfer", world.ids.ref("group-payment", f"fund-in/{index}/{week}/{m}"))
            for week in range(funds.policy.start_week, total_weeks)
            for m in fund.members
        }
        fund_out_ids = {
            world.ids.ref("transfer", world.ids.ref("group-payment", f"fund-out/{index}/{week}/{slot}"))
            for week in range(funds.policy.start_week, total_weeks)
            for slot in range(len(fund.recipients))
        }
        contributed = 0
        paid_total = 0
        paid_verified_org = 0
        paid_to_members = 0
        seen_recipients: set[str] = set()
        for event in transfers:
            p = event["payload"]
            tid = p["transfer_id"]
            when = parse_time(event["occurred_at"])
            if tid in fund_in_ids:
                assert when >= start_at
                assert p["from_ref"] in member_accs and p["to_ref"] == host_acc
                contributed += p["amount"]
            elif tid in fund_out_ids:
                assert when >= start_at
                assert p["from_ref"] == host_acc and p["to_ref"] in recipient_accs
                paid_total += p["amount"]
                seen_recipients.add(p["to_ref"])
                holder = accounts[p["to_ref"]]
                if parties.get(holder) == "organization" and verified_at.get(holder, when + 1) < when:
                    paid_verified_org += p["amount"]
                if p["to_ref"] in member_accs:
                    paid_to_members += p["amount"]
        assert contributed > 0
        assert paid_total == contributed
        assert 1 <= len(seen_recipients) <= 3
        assert Fraction(paid_verified_org, paid_total) >= Fraction(3, 5)
        assert paid_to_members == 0
        assert funds.ops.balance(fund.pool) == 0


def _assert_fund_ledger_prior(
    world: BackgroundPopulation,
    funds: FundBackground,
    before_as_of_transfers: list[dict],
    all_transfers: list[dict],
    as_of: int,
) -> None:
    baseline = parse_time(world.policy.baseline_start)
    prior_cutoff = baseline + funds.policy.start_week * WEEK
    total_weeks = world.policy.background_weeks + world.policy.scenario_weeks
    before_ids = {e["payload"]["transfer_id"] for e in before_as_of_transfers}
    later_ids = {e["payload"]["transfer_id"] for e in all_transfers} - before_ids
    for event in all_transfers:
        if event["payload"]["transfer_id"] in later_ids:
            assert parse_time(event["occurred_at"]) >= as_of

    for index, fund in enumerate(funds._funds):
        host_acc = world.residents[fund.host].account
        member_accs = {world.residents[m].account for m in fund.members}
        fund_in_ids = {
            world.ids.ref("transfer", world.ids.ref("group-payment", f"fund-in/{index}/{week}/{m}"))
            for week in range(funds.policy.start_week, total_weeks)
            for m in fund.members
        }
        fund_in_times = [
            parse_time(e["occurred_at"])
            for e in before_as_of_transfers
            if e["payload"]["transfer_id"] in fund_in_ids
        ]
        assert fund_in_times
        first_fund_at = min(fund_in_times)
        assert first_fund_at >= prior_cutoff

        prior_ids = {
            world.ids.ref("transfer", f"fund-prior/{index}/{r}/{p}/{d}")
            for r in range(funds.policy.prior_transfer_rounds)
            for p in range(len(fund.prior_pairs))
            for d in (0, 1)
        }
        prior_events = [e for e in before_as_of_transfers if e["payload"]["transfer_id"] in prior_ids]
        assert {e["payload"]["transfer_id"] for e in prior_events} == prior_ids
        assert all(
            e["payload"]["amount"] == funds.policy.prior_transfer_amount
            and e["payload"]["from_ref"] in member_accs
            and e["payload"]["to_ref"] in member_accs
            and e["payload"]["to_ref"] != host_acc
            and baseline <= parse_time(e["occurred_at"]) < prior_cutoff
            and parse_time(e["occurred_at"]) < first_fund_at
            for e in prior_events
        )

        directed_from_prior = {(e["payload"]["from_ref"], e["payload"]["to_ref"]) for e in prior_events}
        bidirectional_from_prior = {
            acc
            for acc in member_accs
            if any(
                (acc, other) in directed_from_prior and (other, acc) in directed_from_prior
                for other in member_accs
                if other != acc
            )
        }
        assert Fraction(len(bidirectional_from_prior), len(member_accs)) >= Fraction(1, 2)
        assert Fraction(len(bidirectional_from_prior), len(member_accs) + 1) >= Fraction(1, 2)

        directed_all_prior: set[tuple[str, str]] = set()
        for event in before_as_of_transfers:
            p = event["payload"]
            when = parse_time(event["occurred_at"])
            if p["from_ref"] in member_accs and p["to_ref"] in member_accs and when < prior_cutoff:
                assert baseline <= when < first_fund_at
                directed_all_prior.add((p["from_ref"], p["to_ref"]))
        assert directed_from_prior <= directed_all_prior


def test_S1_S3_funds_hold_across_weeks_and_pay_only_collected_money():
    ledger, world, funds = build()
    try:
        baseline = parse_time(world.policy.baseline_start)
        start_week = funds.policy.start_week
        world.advance(baseline + start_week * WEEK + 6 * DAY)
        held = sum(funds.ops.balance(f.pool) for f in funds._funds)
        assert held > 0
        fund = next(f for f in funds._funds if funds.ops.balance(f.pool))
        host = world.residents[fund.host].account
        reserved = world.ops.balance(host) - funds.ops.available(host)
        # Ép chi hết tiền tài khoản: phải giữ lại mọi quỹ đang do người này giữ.
        world._spend("forced-personal-spend", fund.host, world.residents[fund.recipients[0]].account,
                     world.ops.balance(host))
        assert world.ops.balance(host) == reserved
        assert funds.ops.available(host) == 0
        for f in funds._funds:
            assert set(f.recipients).isdisjoint({f.host, *f.members})
            assert f.host not in f.members
            assert {f.host, *f.members} <= set(world.layout.individuals)
            assert 1 <= len(f.recipients) <= 3
            assert set(f.recipients) <= set(world._businesses)
        world.advance(baseline + (start_week + 1) * WEEK + 5 * DAY - 1)
        assert sum(funds.ops.balance(f.pool) for f in funds._funds) == held
        world.advance(world.policy.end)
        assert all(funds.ops.balance(f.pool) == 0 for f in funds._funds)
        transfers = {e["payload"]["transfer_id"]: e["payload"] for e in ledger.scan(type_="TransferInitiated")}
        for index, fund in enumerate(funds._funds):
            for week in (3, 5):
                for slot, recipient in enumerate(fund.recipients):
                    transfer = world.ids.ref(
                        "transfer", world.ids.ref("group-payment", f"fund-out/{index}/{week}/{slot}"),
                    )
                    if transfer in transfers:
                        assert transfers[transfer]["to_ref"] == world.residents[recipient].account
                        assert transfers[transfer]["from_ref"] == world.residents[fund.host].account
        assert len(ledger.scan(type_="AccountOpened")) == 21
        assert ledger.verify_chain()
        _assert_balanced_postings(ledger, world)
    finally:
        ledger.db.close()


def test_L7_ledger_ratios_and_verified_org_recipients():
    ledger, world, funds = build(background_weeks=8, scenario_weeks=4, shops=3, startups=1, funds_count=3)
    try:
        world.advance(world.policy.end)
        assert ledger.verify_chain()
        _assert_fund_ledger_payouts(ledger, world, funds)
    finally:
        ledger.db.close()


def test_L7_ledger_prior_bidirectional_ties_and_timing():
    ledger, world, funds = build(background_weeks=8, scenario_weeks=4, shops=3, startups=1, funds_count=3)
    try:
        baseline = parse_time(world.policy.baseline_start)
        as_of = baseline + (funds.policy.start_week + 2) * WEEK
        world.advance(as_of)
        before_as_of_transfers = ledger.scan(type_="TransferInitiated")
        world.advance(world.policy.end)
        all_transfers = ledger.scan(type_="TransferInitiated")
        assert ledger.verify_chain()
        _assert_single_account_per_device(ledger)
        _assert_fund_ledger_prior(world, funds, before_as_of_transfers, all_transfers, as_of)
    finally:
        ledger.db.close()


@pytest.mark.parametrize(
    ("seed", "period4_only"),
    [(7, False), (19, False), (31, False), (42, False), (31, True)],
)
def test_L7_small_world_prior_ties_timing_and_verified_payouts_with_period4_income(seed, period4_only):
    income_profiles = (IncomePolicy(1, 4),) if period4_only else None
    ledger, world, funds = build(
        population=48,
        background_weeks=8,
        scenario_weeks=4,
        shops=4,
        startups=2,
        funds_count=4,
        seed=seed,
        income_profiles=income_profiles,
    )
    try:
        periods = {world._income_periods[i] for i in world.layout.individuals}
        assert 4 in periods
        if period4_only:
            assert periods == {4}
            assert {world._income_phases[i] for i in world.layout.individuals} == {0, 1, 2, 3}
        baseline = parse_time(world.policy.baseline_start)
        as_of = baseline + (funds.policy.start_week + 2) * WEEK
        world.advance(as_of)
        before_as_of_transfers = ledger.scan(type_="TransferInitiated")
        world.advance(world.policy.end)
        all_transfers = ledger.scan(type_="TransferInitiated")
        assert ledger.verify_chain()
        _assert_single_account_per_device(ledger)
        _assert_fund_ledger_prior(world, funds, before_as_of_transfers, all_transfers, as_of)
        _assert_fund_ledger_payouts(ledger, world, funds)
        _assert_balanced_postings(ledger, world)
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


def test_S4_fund_policy_and_setup_validation():
    base = load_fund_policy()
    with pytest.raises(ValueError, match="unsupported"):
        FundPolicy(**{**base.__dict__, "version": 1})
    with pytest.raises(ValueError, match="1..3"):
        FundPolicy(**{**base.__dict__, "recipient_orgs_max": 4})
    with pytest.raises(ValueError, match="0.5"):
        FundPolicy(**{**base.__dict__, "prior_tie_numerator": 1, "prior_tie_denominator": 3})
    with pytest.raises(ValueError, match="start_week"):
        FundPolicy(**{**base.__dict__, "prior_transfer_rounds": base.start_week + 1})

    policy = replace(load_background_policy(), population=20, background_weeks=1, scenario_weeks=2)
    ledger = Ledger(":memory:", institution_id="inst:synthetic", ledger_kind="synthetic",
                    clock=SimulatedClock(policy.setup_start), seed=b"31")
    try:
        world = BackgroundPopulation(31, ledger, policy,
                                     composition=PopulationComposition(20, 1, 1, groups=(("L7_quy_nhom", 1),)),
                                     commerce=load_commerce_policy())
        with pytest.raises(ValueError, match="start_week"):
            FundBackground(world, base)
    finally:
        ledger.db.close()

    policy_ok = replace(load_background_policy(), population=20, background_weeks=4, scenario_weeks=2)
    ledger2 = Ledger(":memory:", institution_id="inst:synthetic", ledger_kind="synthetic",
                     clock=SimulatedClock(policy_ok.setup_start), seed=b"31")
    try:
        world2 = BackgroundPopulation(31, ledger2, policy_ok,
                                      composition=PopulationComposition(20, 0, 0, groups=(("L7_quy_nhom", 1),)),
                                      commerce=load_commerce_policy())
        with pytest.raises(ValueError, match="verified organizations"):
            FundBackground(world2, base)
    finally:
        ledger2.db.close()


@pytest.mark.parametrize("method", ["prior", "contribute", "pay"])
def test_S4_retry_after_accepted_payment_does_not_double_pay(monkeypatch, method):
    heads = []
    for fail in (False, True):
        ledger, world, funds = build()
        try:
            if fail:
                target_obj = world.ops if method == "prior" else funds.ops
                attr_name = "transfer" if method == "prior" else method
                original = getattr(target_obj, attr_name)
                fired = False

                def interrupted(*args, _original=original, _method=method, **kwargs):
                    nonlocal fired
                    result = _original(*args, **kwargs)
                    if not fired and (_method != "prior" or args[0].startswith("fund-prior/")):
                        fired = True
                        raise RuntimeError("interrupted after accepted payment")
                    return result

                monkeypatch.setattr(target_obj, attr_name, interrupted)
                with pytest.raises(RuntimeError, match="accepted"):
                    world.advance(world.policy.end)
            world.advance(world.policy.end)
            heads.append(ledger.head())
        finally:
            ledger.db.close()
    assert heads[0] == heads[1]
