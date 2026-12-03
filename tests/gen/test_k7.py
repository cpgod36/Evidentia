"""Nguồn K7: chỉ đọc sổ thô và đặc tả; không gọi thuật toán điều tra của lõi."""

import re
from dataclasses import FrozenInstanceError, replace
from fractions import Fraction
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from evidentia.canon import fmt_time
from evidentia.ledger import Ledger
from evidentia_gen import SimulatedClock
from evidentia_gen.background import DAY, WEEK, BackgroundPopulation, load_background_policy
from evidentia_gen.commerce import load_commerce_policy
from evidentia_gen.k7 import K7Source, load_k7_policy
from evidentia_gen.population import PopulationComposition

SPEC = Path(__file__).resolve().parents[2] / "docs/dac-ta/kich-ban.yaml"
PEOPLE = 30


def build(path=":memory:", *, seed=31, attach=True, weeks=4, **changes):
    policy = replace(load_background_policy(), population=PEOPLE, background_weeks=2, scenario_weeks=weeks)
    ledger = Ledger(path, institution_id="inst:synthetic", ledger_kind="synthetic",
                    clock=SimulatedClock(policy.setup_start), seed=str(seed).encode())
    world = BackgroundPopulation(seed, ledger, policy, composition=PopulationComposition(PEOPLE, 2, 1),
                                 commerce=load_commerce_policy())
    config = replace(load_k7_policy(SPEC), **({"initial_depositors": 1, "growth": Fraction(1), "deposit_min": 1000,
                                               "deposit_max": 5000, "deposit_step": 1000} | changes))
    source = K7Source(world, config, key="source/7") if attach else None
    return ledger, world, source, config


def payloads(ledger, after=0):
    return [e["payload"] for e in ledger.scan(after + 1, type_="TransferInitiated")]


def test_S1_K7_hand_calculated_deposits_forwarding_and_interest_from_the_supplier():
    ledger, world, source, config = build()
    try:
        assert [len(c) for c in source.cohorts] == [1, 2, 4, 8]
        op = world.residents[source.operator].account
        shop = world.residents[source.supplier].account
        start = world.policy.scenario_start
        for k in range(world.policy.scenario_weeks):
            before = ledger.head()["ledger_offset"]
            world.advance(start + k * WEEK + config.deposit_day * DAY)
            got = [p for p in payloads(ledger, before) if p["to_ref"] == op]
            accounts = {world.residents[i].account: i for i in source.cohorts[k]}
            mine = sorted((p["from_ref"], p["amount"]) for p in got if p["from_ref"] in accounts)
            assert mine == sorted((a, source.wanted(i)) for a, i in accounts.items())
            assert all(x in range(1000, 5001, 1000) for _, x in mine)
            before = ledger.head()["ledger_offset"]
            world.advance(start + k * WEEK + config.forward_day * DAY)
            fwd = [p for p in payloads(ledger, before) if p["from_ref"] == op and p["to_ref"] == shop]
            assert [p["amount"] for p in fwd] == [source.deposited(k) * 60 // 100] == [source.forwarded(k)]
            before = ledger.head()["ledger_offset"]
            world.advance(start + k * WEEK + config.payout_day * DAY)
            due = {world.residents[i].account: source.principal(j, i) * 3 // 100
                   for j in range(k) for i in source.cohorts[j]}
            out = [p for p in payloads(ledger, before) if p["from_ref"] == shop and p["to_ref"] in due]
            assert sorted((p["to_ref"], p["amount"]) for p in out) == sorted(due.items())
            fresh = {world.residents[i].account: source.principal(k, i) * 3 // 100 for i in source.cohorts[k]}
            assert not [p for p in payloads(ledger, before) if p["from_ref"] == shop
                        and fresh.get(p["to_ref"]) == p["amount"]]                    # no interest in the first period
            assert all(source.paid(k, i) == 0 for i in source.cohorts[k])
            assert not [p for p in payloads(ledger, before) if p["from_ref"] == op and p["to_ref"] in due]
        assert ledger.verify_chain()
    finally:
        ledger.db.close()


def test_S1_K7_interest_is_on_what_was_really_deposited():
    ledger, world, source, _ = build(weeks=2, deposit_min=10**12, deposit_max=10**12)     # all short of money
    try:
        world.advance(world.policy.end)
        shop = world.residents[source.supplier].account
        for i in source.cohorts[0]:
            put = source.principal(0, i)
            assert 0 < put < source.wanted(i)
            got = [p["amount"] for p in payloads(ledger) if p["from_ref"] == shop
                   and p["to_ref"] == world.residents[i].account]
            assert put * 3 // 100 in got and source.paid(1, i) == put * 3 // 100
    finally:
        ledger.db.close()


def test_S1_K7_deposits_spread_over_the_range_in_steps():
    ledger, _, source, _ = build(weeks=1)
    try:
        wanted = {source.wanted(i) for i in range(200)}
        assert wanted == set(range(1000, 5001, 1000))
    finally:
        ledger.db.close()


def test_S1_K7_the_supplier_is_a_registered_shop_with_its_activity_verified():
    ledger, world, source, _ = build(weeks=1)
    try:
        world.advance(world.policy.scenario_start)
        assert source.supplier in world.layout.shops
        account = world.residents[source.supplier].account
        party = world.residents[source.supplier].party
        assert [e for e in ledger.scan(type_="MerchantOnboarded") if e["payload"]["settlement_account_id"] == account]
        assert [e for e in ledger.scan(type_="BusinessProfileVerified") if e["payload"]["party_id"] == party
                and e["payload"]["result"] == "match" and "activity_kind" in e["payload"]["verified_fields"]]
    finally:
        ledger.db.close()


def test_S3_K7_everyone_in_the_case_has_a_background_life_before_and_during():
    ledger, world, source, _ = build()
    try:
        world.advance(world.policy.end)
        start = fmt_time(world.policy.scenario_start)
        case = {source.operator, source.supplier, *(i for c in source.cohorts for i in c)}
        assert case - {source.supplier} <= set(world.layout.individuals)
        assert source.operator not in {i for c in source.cohorts for i in c}
        scanned = ledger.scan(type_="TransferInitiated")
        for i in case:
            account = world.residents[i].account
            own = [e for e in scanned if e["payload"]["from_ref"] == account]
            assert any(e["occurred_at"] < start for e in own), i
            assert any(e["occurred_at"] >= start for e in own), i
        assert len(ledger.scan(type_="AccountOpened")) == PEOPLE + 1
    finally:
        ledger.db.close()


def test_S2_S4_K7_writes_world_events_only_and_names_no_case():
    ledger, world, _, _ = build()
    try:
        world.advance(world.policy.end)
        events = ledger.scan()
        assert all(ledger.cat.spec(e["type"])[0].family == "world" for e in events)
        text = str([e["payload"] for e in events]).lower()
        assert not re.search(r"\bk7\b|source/7|ponzi|supplier|operator|interest", text)
        people = {r.account for r in world.residents}
        assert all(e["payload"]["balance_after"] >= 0 for e in ledger.scan(type_="PostingRecorded")
                   if e["payload"]["account_id"] in people)
    finally:
        ledger.db.close()


@given(seed=st.integers(0, 20))
@settings(max_examples=3, deadline=None)
def test_S8_K7_advance_partition_matches(seed):
    heads = []
    for split in (False, True):
        ledger, world, _, _ = build(seed=seed, weeks=2)
        try:
            if split:
                world.advance(world.policy.scenario_start + WEEK + 3 * DAY + 11)
            world.advance(world.policy.end)
            heads.append(ledger.head())
        finally:
            ledger.db.close()
    assert heads[0] == heads[1]


def test_S8_K7_repeated_sqlite_and_keys_bytes(tmp_path):
    for name in ("a", "b"):
        ledger, world, _, _ = build(tmp_path / name, weeks=2)
        try:
            with ledger.group():
                if name == "b":
                    world.advance(world.policy.scenario_start + 2 * DAY)
                world.advance(world.policy.end)
        finally:
            ledger.db.close()
    assert (tmp_path / "a").read_bytes() == (tmp_path / "b").read_bytes()
    assert (tmp_path / "a.keys").read_bytes() == (tmp_path / "b.keys").read_bytes()


def test_S8_K7_a_different_seed_picks_a_different_case():
    picks = []
    for seed in (31, 32):
        ledger, _, source, _ = build(seed=seed)
        picks.append((source.operator, source.cohorts))
        ledger.db.close()
    assert picks[0] != picks[1]


def test_S4_K7_reads_the_specification_number_and_rejects_a_changed_sentence(tmp_path):
    assert load_k7_policy(SPEC).supplier_share == Fraction(60, 100)
    text = SPEC.read_text(encoding="utf-8")
    path = tmp_path / "spec.yaml"
    path.write_text(text.replace("60% tiền ra tới", "70% tiền ra tới"), encoding="utf-8")
    assert load_k7_policy(path).supplier_share == Fraction(70, 100)
    path.write_text(text.replace("nhà cung cấp trả lãi cho người nạp", "nhà cung cấp giữ tiền"), encoding="utf-8")
    with pytest.raises(ValueError, match="K7 ops"):
        load_k7_policy(path)


@pytest.mark.parametrize("changes", [{"deposit_min": 0}, {"version": 2}, {"deposit_min": 9000, "deposit_max": 1000},
                                     {"forward_day": 1}, {"payout_day": 7}, {"interest": Fraction(1)},
                                     {"supplier_share": Fraction(0)}, {"growth": Fraction(-1)}])
def test_S4_K7_invalid_policy_rejected(changes):
    with pytest.raises(ValueError):
        replace(load_k7_policy(SPEC), **changes)


def test_S4_K7_ratios_must_be_fractions():
    with pytest.raises(TypeError):
        replace(load_k7_policy(SPEC), interest=0.03)


def test_S4_K7_attaches_once_before_the_background_runs_and_needs_enough_people():
    ledger, world, _, config = build()
    try:
        with pytest.raises(ValueError, match="already"):
            K7Source(world, config, key="source/8")
    finally:
        ledger.db.close()
    ledger, world, _, config = build(attach=False)
    try:
        world.advance(world.policy.setup_start + DAY)
        with pytest.raises(ValueError, match="before background"):
            K7Source(world, config, key="source/7")
    finally:
        ledger.db.close()
    with pytest.raises(ValueError, match="not enough"):
        build(weeks=5)                                                  # 1 + 2 + 4 + 8 + 16 > 27 individuals


def test_K7_snapshot_names_real_ledger_ids_and_only_what_was_written():
    ledger, world, source, config = build()
    try:
        empty = source.snapshot()
        assert not (empty.deposit_transfers or empty.forward_transfers or empty.interest_transfers)
        assert empty.supplier_merchant_id is None                            # nền chưa mở merchant cho shop
        world.advance(world.policy.scenario_start + WEEK + config.forward_day * DAY)
        early = source.snapshot()
        assert sorted(early.deposit_transfers) == sorted(early.forward_transfers) == [0, 1]
        assert not early.interest_transfers                                  # lãi kỳ 1 chưa tới ngày trả
        world.advance(world.policy.end)
        snap = source.snapshot()
        assert snap.deposit_transfers[1] == early.deposit_transfers[1]
        parties = {e["payload"]["account_id"]: e["payload"]["holder_party_id"]
                   for e in ledger.scan(type_="AccountOpened")}
        assert snap.key == "source/7" and snap.starts_at == world.policy.scenario_start
        for h in (snap.operator, snap.supplier, *(h for c in snap.cohorts for h in c)):
            assert parties[h.account_id] == h.party_id
        assert snap.supplier.account_id == world.residents[source.supplier].account
        merchant, = [e["payload"] for e in ledger.scan(type_="MerchantOnboarded")
                     if e["payload"]["merchant_id"] == snap.supplier_merchant_id]
        assert merchant["settlement_account_id"] == snap.supplier.account_id
        assert [[h.account_id for h in c] for c in snap.cohorts] == [
            [world.residents[i].account for i in c] for c in source.cohorts]
        started = {e["payload"]["transfer_id"]: e["payload"] for e in ledger.scan(type_="TransferInitiated")}
        op, shop = snap.operator.account_id, snap.supplier.account_id
        by_account = {world.residents[i].account: i for i in range(len(world.residents))}
        weeks = world.policy.scenario_weeks
        assert sorted(snap.deposit_transfers) == sorted(snap.forward_transfers) == list(range(weeks))
        assert sorted(snap.interest_transfers) == list(range(1, weeks))
        for k in range(weeks):
            assert sorted(snap.deposit_transfers[k]) == sorted(h.account_id for h in snap.cohorts[k])
            for account, t in snap.deposit_transfers[k].items():
                p = started[t]
                assert (p["from_ref"], p["to_ref"], p["amount"]) == (account, op,
                                                                      source.principal(k, by_account[account]))
            f = started[snap.forward_transfers[k]]
            assert (f["from_ref"], f["to_ref"], f["amount"]) == (op, shop, source.forwarded(k))
            for account, t in snap.interest_transfers.get(k, {}).items():
                p = started[t]
                assert (p["from_ref"], p["to_ref"], p["amount"]) == (shop, account,
                                                                      source.paid(k, by_account[account]))
            assert sorted(snap.interest_transfers.get(k, {})) == sorted(
                h.account_id for c in snap.cohorts[:k] for h in c)
        with pytest.raises(FrozenInstanceError):
            snap.key = "other"
        with pytest.raises(TypeError):
            snap.deposit_transfers[0] = {}
        with pytest.raises(TypeError):
            snap.interest_transfers[1]["x"] = "y"
    finally:
        ledger.db.close()


def test_K7_snapshot_leaves_out_a_period_where_no_money_moved():
    ledger, world, source, _ = build(interest=Fraction(1, 10**6))          # lãi làm tròn xuống 0: không trả gì
    try:
        world.advance(world.policy.end)
        snap = source.snapshot()
        assert source._interest and not snap.interest_transfers
        assert snap.deposit_transfers and snap.forward_transfers
    finally:
        ledger.db.close()
