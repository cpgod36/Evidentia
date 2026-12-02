"""Ledger behaviour: batches, as_of, idempotency, stale_case, hash chain (part 1 sections 2, 10; 8.D1)."""

import queue
import sqlite3
import threading

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from evidentia.canon import fmt_time, parse_time
from evidentia.catalog import load_catalog
from evidentia.ledger import Identity, Ledger, SimClock, Submission, WriteRejected

from .support import BIG, T0, access, minimal_submission, new_ledger, registry_for

CAT = load_catalog()
SYS = Identity("system", "core", "sys-system")


def party(n: int, occurred: str = T0) -> Submission:
    return Submission("PartyRegistered", {"party_id": f"party:{n}", "party_kind": "individual",
                                          "display_name": f"P{n}", "phone_token": f"tok:{n}"}, occurred, "observed")


def test_batch_shares_one_recorded_at_and_batches_never_share():
    led = new_ledger(CAT)
    a = led.append([party(1), party(2)], SYS)
    b = led.append([party(3)], SYS)
    evs = led.scan()
    assert [e["ledger_offset"] for e in evs] == [1, 2, 3]
    assert evs[0]["recorded_at"] == evs[1]["recorded_at"] != evs[2]["recorded_at"]
    assert a[1]["ledger_offset"] + 1 == b[0]["ledger_offset"]


def test_batch_is_all_or_nothing():
    led = new_ledger(CAT)
    bad = party(2)
    bad.payload["party_kind"] = "robot"
    with pytest.raises(WriteRejected):
        led.append([party(1), bad], SYS)
    assert led.head()["ledger_offset"] == 0


@pytest.mark.parametrize("name", sorted(CAT.events))
def test_T10_resending_does_not_grow_the_ledger(name):
    led = new_ledger(CAT)
    sub, who = minimal_submission(led, CAT.events[name])
    exp = {"case:1": led.head()["ledger_offset"]}       # what a real sender has seen
    first = led.append([sub], who, exp)
    off = led.head()["ledger_offset"]
    again = led.append([sub], who, exp)
    assert again[0]["id"] == first[0]["id"] and again[0]["duplicate"]
    assert led.head()["ledger_offset"] == off


def test_T10_resending_a_whole_batch_with_in_batch_references():
    led = new_ledger(CAT)
    sub, who = minimal_submission(led, CAT.events["AlertRaised"])
    sub.derived_from = ["@1"]
    first = led.append([sub, party(5)], who)
    assert [r["id"] for r in led.append([sub, party(5)], who)] == [r["id"] for r in first]
    sub.derived_from = [first[1]["id"]]                   # the same fact named by its real id
    assert led.append([sub], who)[0]["id"] == first[0]["id"]


def test_two_reviewers_of_one_dossier_version_do_not_collide():
    led = new_ledger(CAT)
    sub, _ = minimal_submission(led, CAT.events["DossierReviewed"])
    access(led, "case:1", "human:2")
    a = led.append([sub], Identity("human", "human:1", "ui"), BIG)
    b = led.append([sub], Identity("human", "human:2", "ui"), BIG)
    assert a[0]["id"] != b[0]["id"] and "duplicate" not in b[0]


def test_same_fact_from_another_person_is_not_a_resend():
    led = new_ledger(CAT)
    sub, _ = minimal_submission(led, CAT.events["ActionApproved"])
    led.append([sub], Identity("human", "human:1", "ui"), BIG)
    with pytest.raises(WriteRejected) as e:
        led.append([sub], Identity("human", "u:b", "ui"), BIG)
    assert e.value.code == "conflict"


def _race(path, system, barrier, out):
    led = Ledger(path, institution_id="inst:a", ledger_kind="synthetic", clock=SimClock(T0), catalog=CAT,
                 registry=registry_for(CAT))
    sub, who = minimal_submission(led, CAT.events["DossierReturned"])
    who = Identity(who.kind, f"{who.kind}:{system}", system)   # two writers, two different facts
    seen = led.head()["ledger_offset"]
    barrier.wait()
    try:
        led.append([sub], who, {"case:1": seen})
        out.put("ok")
    except WriteRejected as e:
        out.put(e.code)
    except Exception as e:                                # noqa: BLE001 - the test reports whatever leaked out
        out.put(type(e).__name__)
    led.db.close()


def test_T14_two_connections_writing_one_case(tmp_path):
    """Two real connections, 30 rounds: exactly one write each time, the other gets stale_case."""
    for n in range(30):
        path = tmp_path / f"r{n}.db"
        led = Ledger(path, institution_id="inst:a", ledger_kind="synthetic", clock=SimClock(T0), catalog=CAT,
                     registry=registry_for(CAT))
        minimal_submission(led, CAT.events["DossierReturned"])   # opens the case
        led.db.close()
        barrier, out = threading.Barrier(2), queue.Queue()
        ts = [threading.Thread(target=_race, args=(path, w, barrier, out)) for w in ("w1", "w2")]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        got = sorted(out.get() for _ in ts)
        assert got == ["ok", "stale_case"], got
        led = Ledger(path, institution_id="inst:a", ledger_kind="synthetic", clock=SimClock(T0), catalog=CAT,
                     registry=registry_for(CAT))
        assert len(led.scan(type_="DossierReturned")) == 1
        assert led.verify_chain()
        led.db.close()


def test_same_key_different_content_is_conflict():
    led = new_ledger(CAT)
    led.append([party(1)], SYS)
    changed = party(1)
    changed.payload["display_name"] = "other"
    with pytest.raises(WriteRejected) as e:
        led.append([changed], SYS)
    assert e.value.code == "conflict"


def test_correction_by_another_system_is_refused():
    led = new_ledger(CAT)
    orig = led.append([party(1)], SYS)[0]["id"]
    fix = party(1)
    fix.type = "PartyRegisteredCorrected"
    fix.payload.update(corrects_id=orig, correction_reason="typo")
    with pytest.raises(WriteRejected) as e:
        led.append([fix], Identity("system", "core", "another-system"))
    assert e.value.code == "W3"
    assert led.append([fix], SYS)[0]["ledger_offset"] == 2


WORLD_KEYED = sorted(n for n, e in load_catalog().events.items()
                     if e.family == "world" and len([k for k in e.key if k != "occurred_at"]) == 1)


@pytest.mark.parametrize("name", WORLD_KEYED)
def test_T35_Q18_a_correction_keeps_the_key_of_its_original(name):
    """Renaming what the original identifies would leave every event that points to it hanging."""
    spec = CAT.events[name]
    led = new_ledger(CAT)
    sub, who = minimal_submission(led, spec)
    orig = led.append([sub], who)[0]["id"]
    field = next(k for k in spec.key if k != "occurred_at")
    fix = Submission(f"{name}Corrected", dict(sub.payload) | {"corrects_id": orig, "correction_reason": "typo"},
                     sub.occurred_at, sub.assertion, derived_from=sub.derived_from, confidence=sub.confidence)
    fix.payload[field] = str(sub.payload[field]) + "x"
    with pytest.raises(WriteRejected) as e:
        led.append([fix], who)
    assert e.value.code == "W1"
    fix.payload[field] = sub.payload[field]
    assert led.get(led.append([fix], who)[0]["id"])["type"] == f"{name}Corrected"


def test_T35_Q18_a_relation_may_move_one_end():
    """DeviceBound (account_id, device_id): the account was on another phone all along (2.T20)."""
    spec = CAT.events["DeviceBound"]
    assert WORLD_KEYED and "DeviceBound" not in WORLD_KEYED and "PartyRegistered" in WORLD_KEYED
    led = new_ledger(CAT)
    sub, who = minimal_submission(led, spec)
    orig = led.append([sub], who)[0]["id"]
    fix = Submission("DeviceBoundCorrected", dict(sub.payload) | {"corrects_id": orig, "correction_reason": "wrong",
                                                                  "device_id": "dev:other"}, sub.occurred_at, sub.assertion)
    assert led.get(led.append([fix], who)[0]["id"])["payload"]["device_id"] == "dev:other"


def test_T35_Q18_occurred_at_may_change_in_a_correction():
    spec = CAT.events["KYCVerified"]
    led = new_ledger(CAT)
    sub, who = minimal_submission(led, spec)
    orig = led.append([sub], who)[0]["id"]
    later = fmt_time(parse_time(sub.occurred_at) + 1)
    fix = Submission("KYCVerifiedCorrected", dict(sub.payload) | {"corrects_id": orig, "correction_reason": "time"},
                     later, sub.assertion)
    assert led.get(led.append([fix], who)[0]["id"])["occurred_at"] == later


def test_W15_one_start_event_per_transfer():
    spec = CAT.events["TransferInitiated"]
    led = new_ledger(CAT)
    sub, who = minimal_submission(led, spec)
    led.append([sub], who)
    other = Submission("InboundTransferReceived", dict(sub.payload), T0, "observed")
    other.payload = {k: v for k, v in other.payload.items() if k in CAT.events["InboundTransferReceived"].fields}
    from .support import minimal_payload
    p = minimal_payload(CAT.events["InboundTransferReceived"])
    p["transfer_id"] = sub.payload["transfer_id"]
    with pytest.raises(WriteRejected) as e:
        led.append([Submission("InboundTransferReceived", p, T0, "observed")], Identity("system", "x", "sys-system"))
    assert e.value.code == "W15"


def test_T14_two_writers_on_one_case_one_gets_stale_case():
    spec = CAT.events["DossierReturned"]
    led = new_ledger(CAT)
    sub, who = minimal_submission(led, spec)
    case = sub.payload["case_id"]
    seen = led.head()["ledger_offset"]
    led.append([sub], who, {case: seen})                       # writer 1
    sub2, _ = minimal_submission(led, spec)
    with pytest.raises(WriteRejected) as e:
        led.append([sub2], Identity(who.kind, "other", "other"), {case: seen})   # writer 2 read the same offset
    assert e.value.code == "stale_case"


def test_case_event_without_expected_is_refused():
    led = new_ledger(CAT)
    sub, who = minimal_submission(led, CAT.events["DossierReturned"])
    with pytest.raises(WriteRejected) as e:
        led.append([sub], who)
    assert e.value.code == "stale_case"


def test_in_batch_references_resolve_in_any_order():
    led = new_ledger(CAT)
    spec = CAT.events["EntityResolved"]
    sub, who = minimal_submission(led, spec)
    sub.derived_from = ["@1"]                                     # points forward inside the batch
    r = led.append([sub, party(9)], Identity("system", "core", "sys-system")) if "system" in spec.by else None
    if r is None:
        r = led.append([sub, party(9)], who)
    ev = led.scan(r[0]["ledger_offset"], r[0]["ledger_offset"])[0]
    assert ev["derived_from"] == [r[1]["id"]]


def test_hash_chain_verifies_and_breaks_on_tampering():
    led = new_ledger(CAT)
    for n in range(5):
        led.append([party(n)], SYS)
    assert led.verify_chain()
    led.db.execute("UPDATE events SET content = replace(content, 'P3', 'PX') WHERE ledger_offset = 4")
    assert not led.verify_chain()


def test_T37_ledger_kind_is_fixed_in_the_genesis(tmp_path):
    path = tmp_path / "s.db"
    led = Ledger(path, institution_id="inst:a", ledger_kind="synthetic", clock=SimClock(T0), catalog=CAT,
                 registry=registry_for(CAT))
    led.append([party(1)], SYS)
    led.db.close()
    with pytest.raises(ValueError):
        Ledger(path, institution_id="inst:a", ledger_kind="real", clock=SimClock(T0), catalog=CAT)
    db = sqlite3.connect(str(path))
    db.execute("UPDATE meta SET v = replace(v, 'synthetic', 'real') WHERE k = 'genesis'")
    db.commit()
    db.close()
    with pytest.raises(ValueError):  # opening as synthetic no longer matches, and as real the chain fails
        Ledger(path, institution_id="inst:a", ledger_kind="synthetic", clock=SimClock(T0), catalog=CAT)
    led2 = Ledger(path, institution_id="inst:a", ledger_kind="real", clock=SimClock(T0), catalog=CAT)
    assert not led2.verify_chain()


def test_occurred_at_far_in_the_future_is_refused():
    led = new_ledger(CAT)
    future = fmt_time(parse_time(T0) + 60_000_000)
    with pytest.raises(WriteRejected):
        led.append([party(1, future)], SYS)


@settings(max_examples=60, deadline=None)
@given(st.lists(st.tuples(st.integers(1, 3), st.integers(0, 5_000_000)), min_size=1, max_size=12),
       st.lists(st.integers(0, 70_000_000), min_size=1, max_size=6))
def test_T7_as_of_is_stable_and_never_cuts_a_batch(batches, probes):
    clock = SimClock(T0)
    led = Ledger(":memory:", institution_id="inst:a", ledger_kind="synthetic", clock=clock, catalog=CAT,
                 registry=registry_for(CAT))
    n = 0
    answers: dict[int, int] = {}
    start = parse_time(T0)
    for size, step in batches:
        led.append([party(n + k) for k in range(size)], SYS)
        n += size
        clock.advance(us=step)
        for p in probes:
            t = start + p
            if t <= clock.now_us():
                off = led.as_of(t)
                if t in answers:
                    assert answers[t] == off            # same question, same answer
                answers[t] = off
                evs = led.scan(off + 1, off + 1)
                if off and evs:                          # the next event is a later batch
                    assert evs[0]["recorded_at"] != led.scan(off, off)[0]["recorded_at"]
