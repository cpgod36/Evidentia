"""Kiểm chứng nền bộ sinh trên sổ thật, không dùng thuật toán điều tra của lõi."""

from dataclasses import replace
from unittest.mock import patch

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from evidentia.canon import canonical, fmt_time, parse_time
from evidentia.ledger import Identity, Ledger, WriteRejected
from evidentia_gen import EventSchedule, Operations, SeededIds, SimulatedClock, SourcePolicy, WorldWriter

START = "2026-01-05T00:00:00.000000Z"


def source(path=":memory:", seed=17):
    clock = SimulatedClock(START)
    ledger = Ledger(path, institution_id="inst:synthetic", ledger_kind="synthetic", clock=clock,
                    seed=str(seed).encode())
    ops = Operations(WorldWriter(ledger, Identity("system", "source", "source")), SeededIds(seed),
                     SourcePolicy(currency="VND", fx_source="unit_vnd"))
    return ledger, clock, ops


def customers(ops):
    point = ops.onboarding_point("shared")
    bank = ops.account("clearing", ops.party("bank", kind="organization"), point, kind="internal")
    payer = ops.account("payer", ops.party("payer"), point)
    payee = ops.account("payee", ops.party("payee"), point)
    return bank, payer, payee


@given(st.integers(min_value=0, max_value=2**64), st.text(min_size=1, max_size=30))
def test_S2_ids_are_hmac_and_do_not_depend_on_call_order(seed, label):
    first, second = SeededIds(seed), SeededIds(seed)
    expected = first.ref("account", label)
    second.ref("account", "unrelated")
    assert second.ref("account", label) == expected
    assert expected.startswith("id:") and len(expected) == 67
    assert SeededIds(seed + 1).ref("account", label) != expected
    assert first.ref("party", label) != expected


@pytest.mark.parametrize("seed", [True, -1, 1.5, "17", b"17"])
def test_S2_seed_type_is_explicit(seed):
    with pytest.raises(ValueError):
        SeededIds(seed)


def test_S2_coordinates_are_framed_and_typed():
    ids = SeededIds(1)
    assert ids.ref("x", "a", "b") != ids.ref("x", "a|b")
    assert ids.ref("x", 1) != ids.ref("x", "1")
    with pytest.raises(TypeError):
        ids.ref("x", 1.0)


def test_S7_clock_uses_only_explicit_integer_time():
    clock = SimulatedClock(START)
    clock.advance_to(parse_time(START) + 1)
    assert clock.now_us() == parse_time(START) + 1
    with pytest.raises(ValueError):
        clock.advance_to(START)
    for value in (True, 1.0):
        with pytest.raises(TypeError):
            clock.advance_to(value)


def test_S7_schedule_orders_equal_times_by_key_and_retries_failed_action():
    clock, seen = SimulatedClock(START), []
    schedule = EventSchedule(clock)
    schedule.schedule(START, "b", lambda: seen.append("b"))
    schedule.schedule(START, "a", lambda: seen.append("a"))
    schedule.advance(START)
    assert seen == ["a", "b"]
    with pytest.raises(ValueError):
        schedule.schedule(START, "a", lambda: None)
    attempts = []

    def transient():
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("temporary")
        seen.append("c")

    schedule.schedule(clock.now_us() + 1, "c", transient)
    with pytest.raises(RuntimeError):
        schedule.advance(clock.now_us() + 2)
    schedule.advance(clock.now_us() + 1)
    assert seen == ["a", "b", "c"]
    with pytest.raises(ValueError):
        schedule.schedule(START, "past", lambda: None)


def test_S4_writer_rejects_real_ledgers_and_non_world_before_append():
    ledger, _, ops = source()
    try:
        with patch.object(ledger, "append", wraps=ledger.append) as append:
            with pytest.raises(ValueError, match="world"):
                ops.writer.append([("CaseClosed", {})])
            append.assert_not_called()
        # Đổi nhãn trong danh mục nạp từ YAML phải đổi quyền ghi, không dùng danh sách chép tay.
        ledger.cat.events["PartyRegistered"] = replace(ledger.cat.events["PartyRegistered"], family="derived")
        with pytest.raises(ValueError, match="world"):
            ops.party("x")
        assert ledger.head()["ledger_offset"] == 0
        ledger.ledger_kind = "real"
        with pytest.raises(ValueError, match="synthetic"):
            WorldWriter(ledger, ops.writer.sender)
    finally:
        ledger.db.close()


def test_S1_common_operations_create_real_schema_valid_world_events():
    ledger, _, ops = source()
    try:
        bank, payer, payee = customers(ops)
        party = ops.party("payer")
        ops.verify("kyc", party)
        device = ops.bind_device("device", payer, "shared-device")
        session = ops.session("session", payer, device, "shared-ip")
        assert session.startswith("id:")
        with patch.object(ledger, "append", wraps=ledger.append) as append:
            ops.deposit("fund", payer, 100, clearing=bank, external_key="outside")
            ops.transfer("spend", payer, payee, 30)
            ops.transfer("cash", payee, bank, 10, rail="cash")
            assert append.call_count == 3
            assert all(len(call.args[0]) == 4 for call in append.call_args_list)
        assert [ops.balance(a) for a in (bank, payer, payee)] == [-90, 70, 20]
        events = ledger.scan()
        assert all(ledger.cat.spec(event["type"])[0].family == "world" for event in events)
        assert all(event["occurred_at"] == START for event in events)
        assert ledger.verify_chain()
        for event in events:
            if event["type"] in ("PartyRegistered", "AccountOpened", "DeviceBound", "SessionStarted"):
                text = canonical(event["payload"]).decode()
                assert not any(word in text for word in ("payer", "payee", "clearing", "shared-device", "outside"))
    finally:
        ledger.db.close()


@given(st.lists(st.integers(min_value=1, max_value=10_000), min_size=1, max_size=12))
@settings(max_examples=30, deadline=None)
def test_W14_every_movement_balances_and_posting_sequences_are_contiguous(amounts):
    ledger, _, ops = source()
    try:
        bank, payer, payee = customers(ops)
        for i, amount in enumerate(amounts):
            ops.deposit(f"fund-{i}", payer, amount, clearing=bank, external_key="outside")
            ops.transfer(f"pay-{i}", payer, payee, amount)
        running, sequences, totals = {}, {}, {}
        for event in ledger.scan():
            if event["type"] != "PostingRecorded":
                continue
            p = event["payload"]
            account = p["account_id"]
            signed = p["amount"] * (1 if p["direction"] == "credit" else -1)
            running[account] = running.get(account, 0) + signed
            sequences[account] = sequences.get(account, 0) + 1
            totals[p["transfer_id"]] = totals.get(p["transfer_id"], 0) + signed
            assert p["balance_after"] == running[account]
            assert p["posting_seq"] == sequences[account]
            assert p["amount"] == p["amount_base"]
        assert set(totals.values()) == {0}
        assert running == {bank: -sum(amounts), payer: 0, payee: sum(amounts)}
        assert ledger.verify_chain()
    finally:
        ledger.db.close()


@pytest.mark.parametrize("amount", [True, 1.5, "5", 0, -1])
def test_W14_invalid_money_does_not_change_ledger_or_source_state(amount):
    ledger, _, ops = source()
    try:
        bank, payer, _ = customers(ops)
        before = ledger.head()
        with pytest.raises(ValueError):
            ops.deposit("invalid", payer, amount, clearing=bank, external_key="outside")
        assert ledger.head() == before
        assert ops.balance(payer) == ops.balance(bank) == 0
    finally:
        ledger.db.close()


def test_S4_rejection_keeps_state_and_retry_writes_once():
    ledger, _, ops = source()
    try:
        bank, payer, payee = customers(ops)
        ops.deposit("fund", payer, 100, clearing=bank, external_key="outside")
        before = ledger.head()
        with (
            patch.object(ledger, "append", side_effect=WriteRejected("W1", "test rejection")),
            pytest.raises(WriteRejected),
        ):
            ops.transfer("pay", payer, payee, 30)
        assert ledger.head() == before
        assert ops.balance(payer) == 100 and ops.balance(payee) == 0
        first = ops.transfer("pay", payer, payee, 30)
        after = ledger.head()
        assert ops.transfer("pay", payer, payee, 30) == first
        assert ledger.head() == after
        assert ops.balance(payer) == 70 and ops.balance(payee) == 30
        with pytest.raises(ValueError, match="different inputs"):
            ops.transfer("pay", payer, payee, 40)
        with pytest.raises(ValueError, match="insufficient"):
            ops.transfer("too-much", payer, payee, 71)
        with pytest.raises(ValueError, match="differ"):
            ops.transfer("self", payer, payer, 1)
        assert ledger.head() == after
    finally:
        ledger.db.close()


def test_S4_real_schema_rejection_does_not_consume_sequence_or_operation_key():
    ledger, _, ops = source()
    try:
        bank, payer, payee = customers(ops)
        ops.deposit("fund", payer, 100, clearing=bank, external_key="outside")
        before = ledger.head()
        with pytest.raises(WriteRejected):
            ops.transfer("pay", payer, payee, 30, rail="invalid_rail")
        assert ledger.head() == before
        assert ops.balance(payer) == 100 and ops.balance(payee) == 0
        ops.transfer("pay", payer, payee, 30)
        postings = [e["payload"] for e in ledger.scan() if e["type"] == "PostingRecorded"]
        assert [p["posting_seq"] for p in postings if p["account_id"] == payer] == [1, 2]
        assert ledger.verify_chain()
    finally:
        ledger.db.close()


def test_S4_source_rejects_existing_ledgers_and_customer_clearing_accounts():
    ledger, _, ops = source()
    try:
        _, payer, payee = customers(ops)
        with pytest.raises(ValueError, match="new ledger"):
            Operations(ops.writer, SeededIds(17), ops.policy)
        before = ledger.head()
        with pytest.raises(ValueError, match="internal"):
            ops.deposit("bad", payer, 10, clearing=payee, external_key="outside")
        assert ledger.head() == before
    finally:
        ledger.db.close()


def test_W11_internal_account_cannot_be_opened_for_an_individual():
    ledger, _, ops = source()
    try:
        point, party = ops.onboarding_point("x"), ops.party("x")
        before = ledger.head()
        with pytest.raises(ValueError, match="organization"):
            ops.account("clearing", party, point, kind="internal")
        assert ledger.head() == before
    finally:
        ledger.db.close()


def test_S4_onboarding_options_are_schema_checked_and_part_of_retry_identity():
    ledger, _, ops = source()
    try:
        root = ops.onboarding_point("root", kind="branch")
        child = ops.onboarding_point("child", kind="staff", parent=root)
        party = ops.party("person")
        account = ops.account("person", party, child, channel="branch")
        head = ledger.head()
        assert ops.onboarding_point("child", kind="staff", parent=root) == child
        assert ops.account("person", party, child, channel="branch") == account
        assert ledger.head() == head
        with pytest.raises(ValueError, match="different inputs"):
            ops.onboarding_point("child", kind="agent", parent=root)
        with pytest.raises(ValueError, match="different inputs"):
            ops.account("person", party, child, channel="app")
        with pytest.raises(WriteRejected):
            ops.onboarding_point("bad", kind="unknown")
        with pytest.raises(WriteRejected):
            ops.account("bad", party, root, channel="unknown")
        assert ledger.head() == head
        ops.onboarding_point("bad", kind="agent", parent=root)
        ops.account("bad", party, root, channel="agent")
        assert ledger.verify_chain()
    finally:
        ledger.db.close()


def run_world(path, cuts, *, seed=17):
    ledger, clock, ops = source(path, seed)
    try:
        bank, payer, payee = customers(ops)
        schedule = EventSchedule(clock)
        start = clock.now_us()
        actions = [
            (2, "a", lambda: ops.deposit("fund", payer, 100, clearing=bank, external_key="outside")),
            (3, "a", lambda: ops.transfer("first", payer, payee, 30)),
            (3, "b", lambda: ops.transfer("second", payer, payee, 20)),
            (5, "a", lambda: ops.transfer("return", payee, payer, 10)),
        ]
        for delta, key, action in reversed(actions):
            schedule.schedule(start + delta, str(delta) + key, action)
        for cut in cuts:
            schedule.advance(start + cut)
        assert ledger.verify_chain()
        assert [ops.balance(a) for a in (bank, payer, payee)] == [-100, 60, 40]
        return canonical(ledger.scan()), ledger.head()
    finally:
        ledger.db.close()


@given(st.lists(st.integers(min_value=0, max_value=7), max_size=12))
@settings(max_examples=30, deadline=None)
def test_S8_12_C2_partitioning_advance_never_changes_event_bytes(cuts):
    actual = run_world(":memory:", sorted(cuts) + [8])
    expected = run_world(":memory:", [8])
    assert actual == expected


def test_T2_12_T14_same_seed_matches_database_and_key_file_bytes(tmp_path):
    first, second = tmp_path / "first.sqlite", tmp_path / "second.sqlite"
    assert run_world(first, [8]) == run_world(second, [0, 1, 2, 3, 4, 5, 8])
    assert first.read_bytes() == second.read_bytes()
    assert first.with_suffix(".sqlite.keys").read_bytes() == second.with_suffix(".sqlite.keys").read_bytes()
    other = run_world(":memory:", [8], seed=18)
    assert other != run_world(":memory:", [8])


def test_S7_pending_event_uses_its_time_instead_of_advance_target():
    ledger, clock, ops = source()
    try:
        schedule = EventSchedule(clock)
        occurred = clock.now_us() + 10
        schedule.schedule(occurred, "x", lambda: ops.party("x"))
        schedule.advance(clock.now_us() + 100)
        event = ledger.scan()[0]
        assert event["occurred_at"] == fmt_time(occurred)
        assert event["recorded_at"] == fmt_time(occurred)
    finally:
        ledger.db.close()
