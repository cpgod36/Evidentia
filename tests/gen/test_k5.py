"""Nguồn K5: chỉ đọc sổ thô và đặc tả; không gọi thuật toán điều tra của lõi."""

from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from evidentia.ledger import Ledger
from evidentia_gen import SimulatedClock
from evidentia_gen.background import DAY, WEEK, BackgroundPopulation, load_background_policy
from evidentia_gen.commerce import load_commerce_policy
from evidentia_gen.k5 import K5Source, load_k5_policy, shares
from evidentia_gen.population import PopulationComposition

SPEC = Path(__file__).resolve().parents[2] / "docs/dac-ta/kich-ban.yaml"


def build(path=":memory:", *, seed=31, attach=True, **changes):
    policy = replace(load_background_policy(), population=20, background_weeks=2, scenario_weeks=7)
    ledger = Ledger(path, institution_id="inst:synthetic", ledger_kind="synthetic",
                    clock=SimulatedClock(policy.setup_start), seed=str(seed).encode())
    world = BackgroundPopulation(seed, ledger, policy, composition=PopulationComposition(20, 1, 1),
                                 commerce=load_commerce_policy())
    config = replace(load_k5_policy(SPEC), **({"investors": 3, "ticket_min": 1000, "ticket_max": 1000, "initial_customers": 1,
                                               "customer_growth": Fraction(0), "price": 100} | changes))
    source = K5Source(world, config, key="source/5") if attach else None
    return ledger, world, source, config


def transfers(ledger, after=0, **match):
    return [e["payload"] for e in ledger.scan(after + 1, type_="TransferInitiated")
            if all(e["payload"].get(k) == v for k, v in match.items())]


def test_S1_K5_hand_calculated_investment_sales_supplier_and_dividends():
    ledger, world, source, _ = build()
    try:
        startup = world.residents[source.startup].account
        world.advance(world.policy.end)
        invested = transfers(ledger, to_ref=startup, amount=1000)
        assert sorted(p["from_ref"] for p in invested) == sorted(world.residents[i].account for i in source.investors)
        # một khách mới mỗi kỳ, khách cũ mua lại: kỳ k bán k lần, 100 mỗi lần
        assert [source.revenue(k) for k in range(7)] == [100 * (k + 1) for k in range(7)]
        assert [source.supplier_cost(k) for k in range(7)] == [40 * (k + 1) for k in range(7)]
        sales = transfers(ledger, to_ref=startup, amount=100)
        assert len(sales) == 1 + 2 + 3 + 4 + 5 + 6 + 7
        assert {p["from_ref"] for p in sales} == {world.residents[i].account for c in source.cohorts for i in c}
        # cổ tức từ kỳ 6: nửa lãi gộp kỳ trước (kỳ 5: 500 - 200; kỳ 6: 600 - 240), chia đều cho ba người góp đều
        assert [source.dividend_total(k) for k in (5, 6)] == [150, 180]
        paid = transfers(ledger, from_ref=startup)
        to_investors = [p for p in paid if p["to_ref"] in {world.residents[i].account for i in source.investors}]
        assert sorted(p["amount"] for p in to_investors) == [50, 50, 50, 60, 60, 60]
        assert ledger.verify_chain()
    finally:
        ledger.db.close()


def test_S1_K5_investment_is_spread_over_the_first_periods():
    ledger, world, source, config = build()
    try:
        startup = world.residents[source.startup].account
        start = world.policy.scenario_start
        got = []
        for period in range(config.invest_periods + 1):
            before = ledger.head()["ledger_offset"]
            world.advance(start + period * WEEK + config.invest_day * DAY)
            got.append(sorted(p["from_ref"] for p in transfers(ledger, before, to_ref=startup, amount=1000)))
        accounts = [world.residents[i].account for i in source.investors]
        assert got == [sorted(accounts[0::2]), sorted(accounts[1::2]), []]
    finally:
        ledger.db.close()


def test_S1_K5_dividends_follow_what_each_investor_put_in():
    ledger, world, source, config = build(ticket_min=1000, ticket_max=9000, ticket_step=1000)
    try:
        world.advance(world.policy.end)
        invested = [source.invested(i) for i in source.investors]
        assert len(set(invested)) == len(invested)
        assert invested == [source.ticket(i) for i in source.investors]
        assert all(1000 <= x <= 9000 and x % 1000 == 0 for x in invested)
        startup = world.residents[source.startup].account
        for k in range(config.dividend_from - 1, world.policy.scenario_weeks):
            want = shares(source.dividend_total(k), invested)
            paid = [source._amount(f"dividend/{k}/{i}") for i in source.investors]
            assert paid == want and sum(paid) == source.dividend_total(k) > 0
        assert sum(p["amount"] for p in transfers(ledger, from_ref=startup)
                   if p["to_ref"] in {world.residents[i].account for i in source.investors}) == sum(
            source.dividend_total(k) for k in range(config.dividend_from - 1, world.policy.scenario_weeks))
    finally:
        ledger.db.close()


def test_S1_K5_no_dividend_before_the_period_the_specification_names():
    ledger, world, source, config = build()
    try:
        investors = {world.residents[i].account for i in source.investors}
        startup = world.residents[source.startup].account
        before = world.policy.scenario_start + (config.dividend_from - 1) * WEEK
        world.advance(before)
        assert not [p for p in transfers(ledger, from_ref=startup) if p["to_ref"] in investors]
        world.advance(before + config.dividend_day * DAY)
        assert len([p for p in transfers(ledger, from_ref=startup) if p["to_ref"] in investors]) == 3
    finally:
        ledger.db.close()


def test_S3_K5_everyone_in_the_case_has_a_background_life_before_and_during():
    ledger, world, source, _ = build()
    try:
        world.advance(world.policy.end)
        start = world.policy.scenario_start
        case = {source.startup, *source.investors, *(i for c in source.cohorts for i in c)}
        assert source.startup in world.layout.startups
        assert set(source.investors).isdisjoint(i for c in source.cohorts for i in c)
        assert case - {source.startup} <= set(world.layout.individuals)
        scanned = ledger.scan(type_="TransferInitiated")
        for i in case:
            account = world.residents[i].account
            own = [e for e in scanned if e["payload"]["from_ref"] == account]
            assert any(e["occurred_at"] < _fmt(start) for e in own), i
            assert any(e["occurred_at"] >= _fmt(start) for e in own), i
        assert len(ledger.scan(type_="AccountOpened")) == 21          # 20 khách và tài khoản clearing
    finally:
        ledger.db.close()


def _fmt(us):
    from evidentia.canon import fmt_time
    return fmt_time(us)


def test_S1_K5_the_startup_activity_was_verified_at_its_opening():
    ledger, world, source, _ = build()
    try:
        world.advance(world.policy.scenario_start)
        party = world.residents[source.startup].party
        declared = [e for e in ledger.scan(type_="BusinessProfileDeclared") if e["payload"]["party_id"] == party]
        verified = [e for e in ledger.scan(type_="BusinessProfileVerified")
                    if e["payload"]["party_id"] == party]
        assert len(declared) == 1 and verified
        assert all("activity_kind" in e["payload"]["verified_fields"] and e["payload"]["result"] == "match"
                   for e in verified)
    finally:
        ledger.db.close()


def test_S2_S4_K5_writes_world_events_only_and_names_no_case():
    ledger, world, _, _ = build()
    try:
        world.advance(world.policy.end)
        events = ledger.scan()
        assert all(ledger.cat.spec(e["type"])[0].family == "world" for e in events)
        text = str([e["payload"] for e in events]).lower()
        assert not any(word in text for word in ("k5", "startup", "source/5", "invest", "dividend", "customer"))
        people = {r.account for r in world.residents}
        assert all(e["payload"]["balance_after"] >= 0 for e in ledger.scan(type_="PostingRecorded")
                   if e["payload"]["account_id"] in people)
    finally:
        ledger.db.close()


@given(seed=st.integers(0, 20))
@settings(max_examples=3, deadline=None)
def test_S8_K5_advance_partition_matches(seed):
    heads = []
    for split in (False, True):
        ledger, world, _, _ = build(seed=seed)
        try:
            if split:
                world.advance(world.policy.scenario_start + 3 * WEEK + DAY)
            world.advance(world.policy.end)
            heads.append(ledger.head())
        finally:
            ledger.db.close()
    assert heads[0] == heads[1]


def test_S8_K5_repeated_sqlite_and_keys_bytes(tmp_path):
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


def test_S8_K5_a_different_seed_picks_a_different_case():
    picks = []
    for seed in (31, 32):
        ledger, _, source, _ = build(seed=seed)
        picks.append((source.investors, source.cohorts))
        ledger.db.close()
    assert picks[0] != picks[1]


def test_S4_K5_reads_the_specification_numbers_and_rejects_a_changed_sentence(tmp_path):
    policy = load_k5_policy(SPEC)
    assert (policy.investors, policy.dividend_from) == (30, 6)
    text = SPEC.read_text(encoding="utf-8")
    path = tmp_path / "spec.yaml"
    path.write_text(text.replace("30 nhà đầu tư", "40 nhà đầu tư").replace("cổ tức từ kỳ 6", "cổ tức từ kỳ 7"),
                    encoding="utf-8")
    assert (load_k5_policy(path).investors, load_k5_policy(path).dividend_from) == (40, 7)
    path.write_text(text.replace("cổ tức từ kỳ 6", "cổ tức sớm"), encoding="utf-8")
    with pytest.raises(ValueError, match="K5 ops"):
        load_k5_policy(path)


@pytest.mark.parametrize("changes", [{"ticket_min": 0}, {"ticket_min": 2000, "ticket_max": 1000}, {"version": 2}, {"dividend_from": 1}, {"sale_day": 1},
                                     {"supplier_share": Fraction(1)}, {"dividend_share": Fraction(0)},
                                     {"customer_growth": 0.2}])
def test_S4_K5_invalid_policy_rejected(changes):
    with pytest.raises(ValueError):
        replace(load_k5_policy(SPEC), **changes)


def test_S4_K5_attaches_once_before_the_background_runs():
    ledger, world, _, config = build()
    try:
        with pytest.raises(ValueError, match="already"):
            K5Source(world, config, key="source/6")
    finally:
        ledger.db.close()
    ledger, world, _, config = build(attach=False)
    try:
        world.advance(world.policy.setup_start + DAY)
        with pytest.raises(ValueError, match="before background"):
            K5Source(world, config, key="source/5")
    finally:
        ledger.db.close()
    with pytest.raises(ValueError, match="customers"):
        build(customer_growth=Fraction(1))                              # 1, 2, 4, … qua 7 kỳ vượt dân số


@given(st.integers(0, 10_000), st.lists(st.integers(0, 1_000), min_size=1, max_size=12))
def test_K5_dividend_shares_add_up_and_follow_the_weights(total, weights):
    got = shares(total, weights)
    if sum(weights) == 0:
        assert got == [0] * len(weights)
        return
    assert sum(got) == total
    for g, w in zip(got, weights, strict=True):
        exact = Fraction(total * w, sum(weights))
        assert exact - 1 < g < exact + 1
        if w == 0:
            assert g == 0
