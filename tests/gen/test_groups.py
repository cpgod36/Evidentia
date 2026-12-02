"""Quỹ dùng tiền trong sổ, không vay chéo quỹ và thử lại sau từ chối (10.S1–S4)."""

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from evidentia_gen.groups import GroupOperations
from tests.gen.test_foundation import customers, source


def setup():
    ledger, clock, ops = source()
    bank, payer, host = customers(ops)
    ops.deposit("income", payer, 1000, clearing=bank, external_key="income")
    groups = GroupOperations(ops)
    return ledger, clock, ops, groups, payer, host


@given(first=st.integers(1, 400), second=st.integers(1, 400))
@settings(max_examples=12, deadline=None)
def test_S1_S4_pool_conservation_and_no_cross_funding(first, second):
    ledger, _, ops, groups, payer, host = setup()
    try:
        a = groups.create("a", host, (payer,))
        b = groups.create("b", host, (payer,))
        groups.contribute("a-in", a, payer, first)
        groups.contribute("b-in", b, payer, second)
        assert groups.available(host) == 0
        before = ledger.head()
        with pytest.raises(ValueError, match="pool funds"):
            groups.pay("too-much", a, payer, first + 1)
        assert ledger.head() == before
        groups.pay("a-out", a, payer, first)
        assert (groups.balance(a), groups.balance(b), ops.balance(host)) == (0, second, second)
        assert ops.balance(payer) == 1000 - second
        assert all(ledger.cat.spec(e["type"])[0].family == "world" for e in ledger.scan())
        assert ledger.verify_chain()
    finally:
        ledger.db.close()


def test_S8_retries_and_conflicting_keys_do_not_double_count():
    ledger, _, _, groups, payer, host = setup()
    try:
        pool = groups.create("pool", host, (payer,))
        assert groups.create("pool", host, (payer,)) == pool
        first = groups.contribute("in", pool, payer, 100)
        head = ledger.head()
        assert groups.contribute("in", pool, payer, 100) == first
        assert ledger.head() == head and groups.balance(pool) == 100
        with pytest.raises(ValueError, match="different inputs"):
            groups.contribute("in", pool, payer, 101)
        groups.pay("out", pool, payer, 100)
        head = ledger.head()
        groups.pay("out", pool, payer, 100)
        assert ledger.head() == head and groups.balance(pool) == 0
    finally:
        ledger.db.close()


def test_S4_rejected_append_keeps_pool_state_and_can_retry(monkeypatch):
    ledger, _, _, groups, payer, host = setup()
    try:
        pool = groups.create("pool", host, (payer,))
        append = ledger.append

        def reject(*args, **kwargs):
            raise RuntimeError("rejected test write")

        monkeypatch.setattr(ledger, "append", reject)
        with pytest.raises(RuntimeError):
            groups.contribute("in", pool, payer, 100)
        assert groups.balance(pool) == 0
        monkeypatch.setattr(ledger, "append", append)
        groups.contribute("in", pool, payer, 100)
        monkeypatch.setattr(ledger, "append", reject)
        with pytest.raises(RuntimeError):
            groups.pay("out", pool, payer, 100)
        assert groups.balance(pool) == 100
        monkeypatch.setattr(ledger, "append", append)
        groups.pay("out", pool, payer, 100)
        assert groups.balance(pool) == 0
    finally:
        ledger.db.close()


def test_S1_reserved_funds_cannot_be_contributed_to_another_pool():
    ledger, _, ops, groups, payer, host = setup()
    try:
        a = groups.create("a", host, (payer,))
        b = groups.create("b", payer, (host,))
        groups.contribute("a-in", a, payer, 100)
        with pytest.raises(ValueError, match="unreserved"):
            groups.contribute("b-in", b, host, 1)
        ops.transfer("outside", host, payer, 1)
        with pytest.raises(ValueError, match="outside"):
            groups.pay("out", a, payer, 1)
    finally:
        ledger.db.close()


def test_S8_group_payments_repeat_same_bytes_and_allow_nonmember_recipient(tmp_path):
    heads = []
    for tag in ("a", "b"):
        ledger, _, ops = source(tmp_path / tag)
        try:
            bank, payer, host = customers(ops)
            outside = ops.account("recipient", ops.party("recipient"), ops.onboarding_point("elsewhere"))
            ops.deposit("funding", payer, 100, clearing=bank, external_key="income")
            groups = GroupOperations(ops)
            pool = groups.create("pool", host, (payer,))
            groups.contribute("in", pool, payer, 100)
            groups.pay("aid", pool, outside, 80)
            assert (groups.balance(pool), ops.balance(outside), groups.available(host)) == (20, 80, 0)
            heads.append(ledger.head())
        finally:
            ledger.db.close()
    assert heads[0] == heads[1]
    assert (tmp_path / "a").read_bytes() == (tmp_path / "b").read_bytes()
    assert (tmp_path / "a.keys").read_bytes() == (tmp_path / "b.keys").read_bytes()


def test_S4_invalid_members_and_conflicting_pool_identity_do_not_write():
    ledger, _, _, groups, payer, host = setup()
    try:
        head = ledger.head()
        for members in ((), (payer, payer), (host,), [payer]):
            with pytest.raises(ValueError):
                groups.create("invalid", host, members)
        pool = groups.create("pool", host, (payer,))
        with pytest.raises(ValueError, match="different inputs"):
            groups.create("pool", payer, (host,))
        with pytest.raises(ValueError, match="not a member"):
            groups.contribute("outsider", pool, host, 10)
        with pytest.raises(ValueError, match="differ"):
            groups.pay("self", pool, host, 1)
        assert ledger.head() == head
    finally:
        ledger.db.close()


@pytest.mark.parametrize("amount", [0, -1, True, 1.5])
def test_S4_invalid_amount_does_not_write(amount):
    ledger, _, _, groups, payer, host = setup()
    try:
        pool = groups.create("pool", host, (payer,))
        head = ledger.head()
        with pytest.raises(ValueError):
            groups.contribute("in", pool, payer, amount)
        with pytest.raises(ValueError):
            groups.pay("out", pool, payer, amount)
        assert ledger.head() == head
    finally:
        ledger.db.close()
