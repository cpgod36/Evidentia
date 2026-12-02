"""Vòng góp đều: người cũ tự cân bằng tiền, mỗi người lĩnh một lần; không đọc lõi điều tra."""

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from evidentia_gen import EventSchedule, SimulatedClock
from evidentia_gen.background import DAY, WEEK, Resident
from evidentia_gen.groups import GroupOperations
from evidentia_gen.rotation import RotatingGroup
from tests.gen.test_foundation import source


def build(path=":memory:", *, seed=31, count=3, stake=50, bid_max=0):
    ledger, clock, ops = source(path, seed=seed)
    point = ops.onboarding_point("point")
    bank = ops.account("clearing", ops.party("bank", kind="organization"), point, kind="internal")
    residents = []
    for i in range(count + 1):
        party = ops.party(f"person/{i}")
        account = ops.account(f"person/{i}", party, point)
        device = ops.bind_device(f"person/{i}", account, f"device/{i}")
        residents.append(Resident(account, party, device))
        if i:
            ops.deposit(f"income/{i}", account, count * stake, clearing=bank, external_key="income")
    schedule = EventSchedule(clock)
    groups = GroupOperations(ops)
    start = clock.now_us() + DAY
    ring = RotatingGroup(schedule, groups, key="shared", treasurer=residents[0], members=tuple(residents[1:]),
                         stake=stake, start=start, interval=WEEK, bid_max=bid_max)
    return ledger, clock, ops, bank, residents, schedule, groups, ring, start


@given(seed=st.integers(0, 50), count=st.integers(2, 5), stake=st.integers(1, 10000))
@settings(max_examples=8, deadline=None)
def test_S1_fixed_members_balance_each_period_and_everyone_receives_once(seed, count, stake):
    ledger, _, ops, _, residents, schedule, groups, ring, start = build(seed=seed, count=count, stake=stake)
    try:
        recipients = []
        for i in range(count):
            before = ledger.head()["ledger_offset"]
            schedule.advance(start + i * WEEK)
            events = ledger.scan(before + 1, type_="TransferInitiated")
            assert len(events) == count + 1
            incoming = [e["payload"] for e in events[:-1]]
            out = events[-1]["payload"]
            assert {p["from_ref"] for p in incoming} == {r.account for r in residents[1:]}
            assert all(p["to_ref"] == residents[0].account and p["amount"] == stake for p in incoming)
            assert out["from_ref"] == residents[0].account and out["amount"] == count * stake
            recipients.append(out["to_ref"])
            assert groups.balance(ring._pool) == 0 and ops.balance(residents[0].account) == 0
        assert set(recipients) == {r.account for r in residents[1:]} and len(set(recipients)) == count
        assert ring.completed_rounds == count
        assert all(ops.balance(r.account) == count * stake for r in residents[1:])
        assert len(ledger.scan(type_="AccountOpened")) == count + 2
        head = ledger.head()
        schedule.advance(start + count * WEEK)
        assert ledger.head() == head  # Không tự mở vòng mới hoặc tìm chân mới.
        assert ledger.verify_chain()
        assert all(ledger.cat.spec(e["type"])[0].family == "world" for e in ledger.scan())
    finally:
        ledger.db.close()


def test_S4_unfunded_round_writes_nothing_and_can_retry_after_real_income():
    ledger, _, ops, bank, residents, schedule, _, ring, start = build()
    try:
        ops.transfer("spent", residents[1].account, residents[0].account, 150)
        head = ledger.head()
        with pytest.raises(ValueError, match="unfunded"):
            schedule.advance(start)
        assert ledger.head() == head and ring.completed_rounds == 0
        ops.deposit("new-income", residents[1].account, 150, clearing=bank, external_key="income")
        schedule.advance(start + 2 * WEEK)
        assert ring.completed_rounds == 3
        assert ops.balance(residents[0].account) == 150  # Tiền riêng không bị dùng để bù.
    finally:
        ledger.db.close()


@pytest.mark.parametrize("method", ["contribute", "pay"])
@pytest.mark.parametrize("bid_max", [0, 20])
def test_S4_retry_after_accepted_transfer_matches_uninterrupted_head(monkeypatch, method, bid_max):
    heads = []
    for fail in (False, True):
        ledger, _, _, _, _, schedule, groups, ring, start = build(bid_max=bid_max)
        try:
            if fail:
                original = getattr(groups, method)
                fired = False

                def interrupt(*args, _original=original, **kwargs):
                    nonlocal fired
                    result = _original(*args, **kwargs)
                    if not fired:
                        fired = True
                        raise RuntimeError("after accepted transfer")
                    return result

                monkeypatch.setattr(groups, method, interrupt)
                with pytest.raises(RuntimeError):
                    schedule.advance(start + 2 * WEEK)
            schedule.advance(start + 2 * WEEK)
            head = ledger.head()
            ring._round(0)
            assert ledger.head() == head
            heads.append(head)
        finally:
            ledger.db.close()
    assert heads[0] == heads[1]


@pytest.mark.parametrize("bid_max", [0, 20])
def test_S8_partition_and_repeat_sqlite_bytes_match(tmp_path, bid_max):
    heads = []
    for tag in ("a", "b"):
        ledger, _, _, _, _, schedule, _, _, start = build(tmp_path / tag, bid_max=bid_max)
        try:
            with ledger.group():
                if tag == "b":
                    schedule.advance(start)
                schedule.advance(start + 2 * WEEK)
            heads.append(ledger.head())
        finally:
            ledger.db.close()
    assert heads[0] == heads[1]
    assert (tmp_path / "a").read_bytes() == (tmp_path / "b").read_bytes()
    assert (tmp_path / "a.keys").read_bytes() == (tmp_path / "b.keys").read_bytes()


@pytest.mark.parametrize("stake,interval", [(0, WEEK), (-1, WEEK), (True, WEEK), (1.5, WEEK), (50, 0)])
def test_S4_invalid_parameters_do_not_write(stake, interval):
    ledger, _, _, _, residents, schedule, groups, _, start = build()
    try:
        before = ledger.head()
        with pytest.raises(ValueError):
            RotatingGroup(schedule, groups, key="bad", treasurer=residents[0], members=tuple(residents[1:]),
                          stake=stake, start=start, interval=interval)
        assert ledger.head() == before
    finally:
        ledger.db.close()


def test_S7_wrong_clock_is_rejected():
    ledger, _, _, _, residents, _, groups, _, start = build()
    try:
        with pytest.raises(ValueError, match="clock"):
            RotatingGroup(EventSchedule(SimulatedClock(start)), groups, key="bad", treasurer=residents[0],
                          members=tuple(residents[1:]), stake=50, start=start, interval=WEEK)
    finally:
        ledger.db.close()


def test_S4_duplicate_schedule_and_invalid_members_leave_original_circle_intact():
    ledger, _, _, _, residents, schedule, groups, ring, start = build()
    try:
        head = ledger.head()
        for members in ((residents[1],), (residents[1], residents[1]), (residents[0], residents[1])):
            with pytest.raises(ValueError):
                RotatingGroup(schedule, groups, key="invalid", treasurer=residents[0], members=members,
                              stake=50, start=start, interval=WEEK)
        with pytest.raises(ValueError, match="unique"):
            RotatingGroup(schedule, groups, key="shared", treasurer=residents[0], members=tuple(residents[1:]),
                          stake=50, start=start, interval=WEEK)
        with pytest.raises(ValueError, match="order"):
            ring._round(1)
        assert ledger.head() == head
        schedule.advance(start + 2 * WEEK)
        assert ring.completed_rounds == 3
    finally:
        ledger.db.close()


def test_S1_auction_discount_hand_calculated_cashflows(monkeypatch):
    ledger, _, ops, _, residents, schedule, groups, ring, start = build(bid_max=20)
    try:
        original = ops.ids.ref
        monkeypatch.setattr(ops.ids, "ref", lambda domain, *args:
                            "id:9" if domain == "rotation-bid" else original(domain, *args))
        # Giá bằng nhau 10: chân đã lĩnh góp 50, chân sống khác người lĩnh góp 40.
        expected = [(50, 40, 40), (50, 50, 40), (50, 50, 50)]
        for i, amounts in enumerate(expected):
            before = ledger.head()["ledger_offset"]
            schedule.advance(start + i * WEEK)
            transfers = [e["payload"] for e in ledger.scan(before + 1, type_="TransferInitiated")]
            assert tuple(t["amount"] for t in transfers[:-1]) == amounts
            assert transfers[-1]["amount"] == (130, 140, 150)[i]
            assert transfers[-1]["to_ref"] == ring._members[i].account
            assert groups.balance(ring._pool) == ops.balance(residents[0].account) == 0
        assert [ops.balance(m.account) for m in ring._members] == [130, 150, 170]
        assert ledger.verify_chain()
        assert all(ledger.cat.spec(e["type"])[0].family == "world" for e in ledger.scan())
    finally:
        ledger.db.close()


@pytest.mark.parametrize("bid_max", [True, -1, 50, 1.5])
def test_S4_invalid_bid_does_not_write_or_schedule(bid_max):
    ledger, _, _, _, residents, schedule, groups, _, start = build()
    try:
        head, queue = ledger.head(), len(schedule._queue)
        with pytest.raises(ValueError, match="bid_max"):
            RotatingGroup(schedule, groups, key="bad-bid", treasurer=residents[0], members=tuple(residents[1:]),
                          stake=50, start=start, interval=WEEK, bid_max=bid_max)
        assert ledger.head() == head and len(schedule._queue) == queue
    finally:
        ledger.db.close()
