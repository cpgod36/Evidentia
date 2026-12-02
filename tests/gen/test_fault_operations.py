"""Hoàn tiền, đến muộn và đính chính: kiểm từ sự kiện thô, không đọc phép chiếu lõi."""

from dataclasses import replace
from unittest.mock import patch

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from evidentia.canon import canonical, fmt_time, parse_time
from evidentia.ledger import Identity, WriteRejected
from evidentia_gen import EventSchedule, WorldWriter
from tests.gen.test_foundation import START, customers, source

DAY = 86400 * 1_000_000


def funded(path=":memory:"):
    ledger, clock, ops = source(path)
    bank, payer, payee = customers(ops)
    deposit = ops.deposit("fund", payer, 100, clearing=bank, external_key="outside")
    return ledger, clock, ops, bank, payer, payee, deposit


def assert_bookkeeping(ledger):
    balances, sequences, totals = {}, {}, {}
    for event in ledger.scan():
        if event["type"] != "PostingRecorded":
            continue
        p = event["payload"]
        ref = p["account_id"]
        sign = 1 if p["direction"] == "credit" else -1
        balances[ref] = balances.get(ref, 0) + sign * p["amount"]
        sequences[ref] = sequences.get(ref, 0) + 1
        totals[p["transfer_id"]] = totals.get(p["transfer_id"], 0) + sign * p["amount_base"]
        assert p["balance_after"] == balances[ref]
        assert p["posting_seq"] == sequences[ref]
    assert set(totals.values()) == {0}
    assert sum(balances.values()) == 0
    assert ledger.verify_chain()


def test_S4_partial_then_remaining_refund_has_atomic_reversal_links_and_idempotency():
    ledger, _, ops, bank, payer, payee, _ = funded()
    try:
        original = ops.transfer("pay", payer, payee, 100)
        with patch.object(ledger, "append", wraps=ledger.append) as append:
            first = ops.refund("refund-part", original, 40, reason_code="customer_request")
            second = ops.refund("refund-rest", original, reason_code="customer_request")
            assert [len(call.args[0]) for call in append.call_args_list] == [5, 5]
        after = ledger.head()
        assert ops.refund("refund-rest", original, reason_code="customer_request") == second
        assert ops.refund("refund-part", original, 40, reason_code="customer_request") == first
        assert ledger.head() == after
        assert [ops.balance(a) for a in (bank, payer, payee)] == [-100, 100, 0]
        reversals = [e["payload"] for e in ledger.scan() if e["type"] == "TransferReversed"]
        assert {p["reversal_transfer_id"] for p in reversals} == {first, second}
        assert all(p["transfer_id"] == original for p in reversals)
        with pytest.raises(ValueError):
            ops.refund("excess", original, 1, reason_code="customer_request")
        assert_bookkeeping(ledger)
    finally:
        ledger.db.close()


@given(st.lists(st.integers(min_value=1, max_value=50), min_size=1, max_size=8))
@settings(max_examples=25, deadline=None)
def test_W14_many_partial_refunds_preserve_total_and_posting_sequence(parts):
    ledger, _, ops = source()
    try:
        bank, payer, payee = customers(ops)
        total = sum(parts)
        ops.deposit("fund", payer, total, clearing=bank, external_key="outside")
        original = ops.transfer("pay", payer, payee, total)
        for i, part in enumerate(parts):
            ops.refund(f"refund-{i}", original, part, reason_code="test")
        assert ops.balance(payer) == total and ops.balance(payee) == 0
        assert_bookkeeping(ledger)
    finally:
        ledger.db.close()


@pytest.mark.parametrize("amount", [0, -1, True, 1.5, "5", 101])
def test_W14_invalid_refunds_do_not_change_state(amount):
    ledger, _, ops, _, payer, payee, _ = funded()
    try:
        original = ops.transfer("pay", payer, payee, 100)
        head = ledger.head()
        with pytest.raises(ValueError):
            ops.refund("bad", original, amount, reason_code="test")
        assert ledger.head() == head
        assert ops.balance(payee) == 100 and ops.balance(payer) == 0
    finally:
        ledger.db.close()


def test_S4_refund_of_inbound_deposit_targets_original_external_counterparty():
    ledger, _, ops, bank, payer, _, original = funded()
    try:
        original_event = next(e for e in ledger.scan() if e["type"] == "InboundTransferReceived")
        refund = ops.refund("return-outside", original, reason_code="test")
        start = next(e["payload"] for e in ledger.scan() if e["type"] == "TransferInitiated"
                     and e["payload"]["transfer_id"] == refund)
        assert start["from_ref"] == payer
        assert start["to_ref"] == original_event["payload"]["from_external_account"]
        assert start["rail"] == "interbank_fast" and start["end_to_end_id"]
        assert ops.balance(bank) == ops.balance(payer) == 0
        assert_bookkeeping(ledger)
    finally:
        ledger.db.close()


def test_S4_rejected_refund_does_not_consume_original_remaining_amount():
    ledger, _, ops, _, payer, payee, _ = funded()
    try:
        original = ops.transfer("pay", payer, payee, 100)
        spec = ledger.cat.events["TransferReversed"]
        ledger.cat.events["TransferReversed"] = replace(spec, family="derived")
        head = ledger.head()
        with pytest.raises(ValueError, match="world"):
            ops.refund("return", original, reason_code="test")
        assert ledger.head() == head
        assert ops.balance(payer) == 0 and ops.balance(payee) == 100
        ledger.cat.events["TransferReversed"] = spec
        refund = ops.refund("return", original, reason_code="test")
        with pytest.raises(ValueError):
            ops.refund("reverse-refund", refund, reason_code="test")
        assert ops.balance(payer) == 100
        assert_bookkeeping(ledger)
    finally:
        ledger.db.close()


def test_W14_refund_checks_available_balance_and_retry_after_source_is_funded():
    ledger, _, ops, bank, payer, payee, _ = funded()
    try:
        original = ops.transfer("pay", payer, payee, 100)
        ops.transfer("spent", payee, bank, 90, rail="cash")
        head = ledger.head()
        with pytest.raises(ValueError, match="insufficient"):
            ops.refund("return", original, 30, reason_code="test")
        assert ledger.head() == head
        ops.deposit("more", payee, 20, clearing=bank, external_key="other")
        ops.refund("return", original, 30, reason_code="test")
        assert ops.balance(payer) == 30 and ops.balance(payee) == 0
        with pytest.raises(ValueError, match="different inputs"):
            ops.refund("return", original, 31, reason_code="test")
        assert_bookkeeping(ledger)
    finally:
        ledger.db.close()


def test_S7_late_completion_preserves_true_time_and_source_posting_order():
    ledger, clock, ops, _, payer, payee, _ = funded()
    try:
        original = ops.transfer("late", payer, payee, 40, complete=False)
        clock.advance_to(parse_time(START) + 1_000_000)
        cut = ledger.as_of(clock.now_us())
        ops.transfer("while-waiting", payee, payer, 10)
        before = (ops.balance(payer), ops.balance(payee))
        posts = len([e for e in ledger.scan() if e["type"] == "PostingRecorded"])
        clock.advance_to(parse_time(START) + 2 * DAY)
        ops.complete(original)
        old = ledger.scan(end=cut)
        assert not any(e["type"] == "TransferCompleted" and e["payload"]["transfer_id"] == original for e in old)
        completion = next(e for e in ledger.scan() if e["type"] == "TransferCompleted"
                          and e["payload"]["transfer_id"] == original)
        assert completion["occurred_at"] == completion["payload"]["completed_at"] == START
        assert completion["recorded_at"] == fmt_time(clock.now_us())
        assert (ops.balance(payer), ops.balance(payee)) == before == (70, 30)
        assert len([e for e in ledger.scan() if e["type"] == "PostingRecorded"]) == posts
        head = ledger.head()
        assert ops.complete(original) == original
        assert ledger.head() == head
        assert_bookkeeping(ledger)
    finally:
        ledger.db.close()


def test_S4_pending_deposit_completion_can_retry_then_be_refunded():
    ledger, clock, ops = source()
    try:
        bank, payer, _ = customers(ops)
        original = ops.deposit("late", payer, 100, clearing=bank, external_key="outside", complete=False)
        with pytest.raises(ValueError, match="completed"):
            ops.refund("return", original, reason_code="test")
        spec = ledger.cat.events["TransferCompleted"]
        ledger.cat.events["TransferCompleted"] = replace(spec, family="derived")
        head = ledger.head()
        clock.advance_to(parse_time(START) + DAY)
        with pytest.raises(ValueError, match="world"):
            ops.complete(original)
        assert ledger.head() == head
        ledger.cat.events["TransferCompleted"] = spec
        ops.complete(original)
        ops.refund("return", original, reason_code="test")
        assert ops.balance(bank) == ops.balance(payer) == 0
        assert_bookkeeping(ledger)
    finally:
        ledger.db.close()


def test_W1_repeated_corrections_keep_complete_payload_and_reference_original():
    ledger, clock, ops = source()
    try:
        ops.party("person")
        original = ledger.scan()[0]
        clock.advance_to(parse_time(START) + DAY)
        cut = ledger.as_of(clock.now_us())
        clock.advance_to(clock.now_us() + 1)
        first_payload = {**original["payload"], "display_name": "Tên tổng hợp A"}
        first = ops.writer.correct(original["id"], first_payload, reason_code="name_fix")
        second_payload = {**original["payload"], "display_name": "Tên tổng hợp B"}
        second = ops.writer.correct(first["id"], second_payload, reason_code="name_fix")
        records = ledger.scan()
        assert len(ledger.scan(end=cut)) == 1
        assert records[0] == original
        assert all(e["payload"]["corrects_id"] == original["id"] for e in records[1:])
        assert all(e["occurred_at"] == START for e in records)
        head = ledger.head()
        assert ops.writer.correct(first["id"], second_payload, reason_code="name_fix")["id"] == second["id"]
        assert ledger.head() == head
        with pytest.raises(WriteRejected):
            ops.writer.correct(original["id"], {"display_name": "incomplete"}, reason_code="test")
        assert ledger.head() == head
        other = WorldWriter(ledger, Identity("system", "other", "other"))
        with pytest.raises(WriteRejected):
            other.correct(original["id"], first_payload, reason_code="test")
        assert ledger.head() == head
        assert ledger.verify_chain()
    finally:
        ledger.db.close()


def test_W1_correction_can_change_occurred_time_but_not_rename_entity():
    ledger, clock, ops = source()
    try:
        ops.party("person")
        original = ledger.scan()[0]
        clock.advance_to(parse_time(START) + DAY)
        corrected_time = parse_time(START) + 1
        result = ops.writer.correct(original["id"], original["payload"], reason_code="time_fix",
                                    occurred_at=corrected_time)
        assert ledger.get(result["id"])["occurred_at"] == fmt_time(corrected_time)
        head = ledger.head()
        with pytest.raises(ValueError, match="natural-key"):
            ops.writer.correct(original["id"], {**original["payload"], "party_id": "other"}, reason_code="test")
        with pytest.raises(ValueError):
            ops.writer.correct(original["id"], original["payload"], reason_code="")
        with pytest.raises(ValueError):
            ops.writer.correct("missing", original["payload"], reason_code="test")
        assert ledger.head() == head
    finally:
        ledger.db.close()


@pytest.mark.parametrize("timestamp", [True, 1.5, "invalid"])
def test_S7_invalid_occurrence_time_is_rejected_without_writing(timestamp):
    ledger, _, ops = source()
    try:
        head = ledger.head()
        with pytest.raises((TypeError, ValueError)):
            ops.writer.append([("PartyRegistered", {})], occurred_at=timestamp)
        assert ledger.head() == head
    finally:
        ledger.db.close()


def test_S4_correction_refuses_non_world_and_reserved_metadata_before_writing():
    ledger, _, ops = source()
    try:
        ops.party("person")
        original = ledger.scan()[0]
        head = ledger.head()
        with pytest.raises(ValueError, match="metadata"):
            ops.writer.correct(original["id"], {**original["payload"], "corrects_id": "other"}, reason_code="test")
        spec = ledger.cat.events["PartyRegistered"]
        ledger.cat.events["PartyRegistered"] = replace(spec, family="derived")
        with pytest.raises(ValueError, match="world"):
            ops.writer.correct(original["id"], original["payload"], reason_code="test")
        assert ledger.head() == head
    finally:
        ledger.db.close()


@pytest.mark.parametrize("complete", [0, 1, None, "false"])
def test_S4_completion_mode_must_be_a_boolean(complete):
    ledger, _, ops, _, payer, payee, _ = funded()
    try:
        head = ledger.head()
        with pytest.raises(TypeError):
            ops.transfer("invalid", payer, payee, 1, complete=complete)
        assert ledger.head() == head
        assert ops.balance(payer) == 100 and ops.balance(payee) == 0
    finally:
        ledger.db.close()


def fault_world(path, cuts):
    ledger, clock, ops, _, payer, payee, _ = funded(path)
    try:
        start = clock.now_us()
        schedule = EventSchedule(clock)
        state = {}

        def book():
            state["transfer"] = ops.transfer("late", payer, payee, 80, complete=False)

        schedule.schedule(start + 1, "a", book)
        schedule.schedule(start + DAY, "b", lambda: ops.complete(state["transfer"]))
        schedule.schedule(start + DAY + 1, "c", lambda: ops.refund("part", state["transfer"], 30, reason_code="test"))
        schedule.schedule(start + 2 * DAY, "d", lambda: ops.refund("rest", state["transfer"], reason_code="test"))
        original_party = next(e for e in ledger.scan() if e["type"] == "PartyRegistered")
        schedule.schedule(start + 3 * DAY, "e", lambda: ops.writer.correct(
            original_party["id"], {**original_party["payload"], "display_name": "Tên mô phỏng"}, reason_code="test"))
        for cut in cuts:
            schedule.advance(start + cut)
        schedule.advance(start + 4 * DAY)
        assert_bookkeeping(ledger)
        return canonical(ledger.scan()), ledger.head()
    finally:
        ledger.db.close()


@given(st.lists(st.integers(min_value=0, max_value=4 * DAY), max_size=10))
@settings(max_examples=12, deadline=None)
def test_S8_fault_operation_schedule_is_partition_invariant(cuts):
    assert fault_world(":memory:", sorted(cuts)) == fault_world(":memory:", [])


def test_T2_fault_operation_schedule_matches_database_and_keys_bytes(tmp_path):
    first, second = tmp_path / "one.db", tmp_path / "two.db"
    assert fault_world(first, []) == fault_world(second, [1, DAY, 2 * DAY, 3 * DAY])
    assert first.read_bytes() == second.read_bytes()
    assert first.with_suffix(".db.keys").read_bytes() == second.with_suffix(".db.keys").read_bytes()
