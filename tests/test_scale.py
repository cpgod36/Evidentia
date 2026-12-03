"""The core on a ledger of millions of events (part 10: 10,000 customers over 32 weeks): writing in groups, reading
by type, parsing time, building the world once per offset, reading only what is new. Each speed-up must give the same
answer as the slow way."""

import ast
import inspect
import textwrap

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from evidentia import caps
from evidentia.canon import content_hash, fmt_time, parse_time
from evidentia.catalog import load_catalog
from evidentia.gate import Gate
from evidentia.ledger import Identity, Ledger, SimClock, Submission, WriteRejected
from evidentia.world import World

from .bank import SYS as BANK
from .support import T0, registry_for
from .test_caps import AGENT, scope
from .test_detect import S
from .test_gate import Echoer, key_of, world

CAT = load_catalog()
SYS = Identity("system", "core", "sys-system")


def party(n: int) -> Submission:
    return Submission("PartyRegistered", {"party_id": f"party:{n}", "party_kind": "individual",
                                          "display_name": f"P{n}", "phone_token": f"tok:{n}"}, T0, "observed")


def ledger(path=":memory:", seed=b"7"):
    return Ledger(path, institution_id="inst:a", ledger_kind="synthetic", clock=SimClock(T0), catalog=CAT,
                  registry=registry_for(CAT), seed=seed)


def rows(led):
    return led.db.execute("SELECT ledger_offset, id, type, recorded_at, header, content, hash FROM events").fetchall()


# ---------- writing in groups ----------

def test_a_group_writes_the_same_ledger_as_one_append_at_a_time():
    one, grouped = ledger(), ledger()
    for i in range(6):
        one.append([party(i), party(i + 100)], SYS)
    with grouped.group():
        for i in range(6):
            grouped.append([party(i), party(i + 100)], SYS)
    assert rows(one) == rows(grouped)
    assert grouped.verify_chain()
    assert len({r[3] for r in rows(grouped)}) == 6                  # each append its own recorded_at (1.W2)


def test_a_refused_append_in_a_group_takes_back_only_itself():
    led = ledger()
    bad = party(2)
    bad.payload["party_kind"] = "robot"
    with led.group():
        led.append([party(1)], SYS)
        with pytest.raises(WriteRejected):
            led.append([party(3), bad], SYS)                         # all or nothing, still
        assert led.head()["ledger_offset"] == 1
        led.append([party(3)], SYS)
    assert [e["payload"]["party_id"] for e in led.scan()] == ["party:1", "party:3"]
    assert led.db.execute("SELECT COUNT(*) FROM oplog").fetchone()[0] == 1


def test_a_group_reaches_the_disk_when_it_ends_with_the_ledger_and_its_keys_together(tmp_path):
    path = tmp_path / "l.db"
    led = ledger(path)
    other = ledger(path)                                             # another connection reads only what is committed
    with led.group():
        led.append([party(1)], SYS)
        assert led.head()["ledger_offset"] == 1
        assert other.head()["ledger_offset"] == 0
    assert other.head()["ledger_offset"] == 1
    led.db.close()
    other.db.close()
    again = ledger(path)
    assert again.head()["ledger_offset"] == 1 and again.verify_chain()
    again.db.close()


def test_an_error_out_of_a_group_keeps_what_was_appended(tmp_path):
    path = tmp_path / "l.db"
    led = ledger(path)
    with pytest.raises(KeyError), led.group():
        led.append([party(1)], SYS)
        with led.group():                                        # nested: one group
            led.append([party(2)], SYS)
        raise KeyError("the caller fails")
    assert not led.db.in_transaction
    led.db.close()
    assert ledger(path).head()["ledger_offset"] == 2


def test_keys_are_not_destroyed_inside_a_group():
    led = ledger()
    with led.group(), pytest.raises(RuntimeError):
        led.destroy_expired()
    assert led.destroy_expired() == []


def test_as_of_inside_a_group_still_fences_later_appends():
    led = ledger()
    with led.group():
        led.append([party(1)], SYS)
        led.clock.advance(seconds=10)
        t = led.clock.now_us()
        assert led.as_of(t) == 1
        led.append([party(2)], SYS)
    assert parse_time(led.scan(2, 2)[0]["recorded_at"]) > t           # 1.W2: nothing new lands at or before t


# ---------- reading by type ----------

def test_scan_by_several_types_is_scan_filtered_and_uses_the_type_index():
    b, _ = world()
    led = b.led
    for want in ({"PartyRegistered"}, ("AccountOpened", "TransferCompleted"), frozenset({"CaseOpened", "EntityResolved"})):
        got = led.scan(1, None, want)
        assert got and got == [e for e in led.scan() if e["type"] in want]
    assert led.scan(1, None, "AccountOpened") == led.scan(1, None, ("AccountOpened",))
    assert led.scan(1, None, ()) == []
    plan = " ".join(r[3] for r in led.db.execute(
        "EXPLAIN QUERY PLAN SELECT header FROM events WHERE ledger_offset >= 1 AND type IN ('AlertRaised')"))
    assert "ev_type" in plan


# ---------- time ----------

@settings(max_examples=300)
@given(st.integers(min_value=-62_135_596_800_000_000, max_value=253_402_300_799_999_999))
def test_time_round_trips_on_every_microsecond_from_year_1_to_9999(us):
    s = fmt_time(us)
    assert len(s) == 27 and parse_time(s) == us


@pytest.mark.parametrize("s", ["2026-01-31T08:00:00. 00000Z", "2026-01-31T08:00:00.+00000Z", "2026-01-31T24:00:00.000000Z",
                               "2026-01-31T08:60:00.000000Z", "2026-01-31T08:00:60.000000Z", "2023-02-29T00:00:00.000000Z",
                               "2026-13-01T00:00:00.000000Z", "0000-01-01T00:00:00.000000Z", "2026-01-31 08:00:00.000000Z",
                               "２026-01-31T08:00:00.000000Z", "2026-01-31T08:00:00.000000z", "2026-01-31T08:00:00Z",
                               "2026-01-31T08:00:00.000000Z\n", 1769846400])
def test_time_is_exactly_the_one_format(s):
    with pytest.raises(ValueError):
        parse_time(s)


def test_known_times():
    assert parse_time("1970-01-01T00:00:00.000000Z") == 0
    assert parse_time("2026-01-31T08:00:00.000001Z") == 1_769_846_400_000_001
    assert parse_time("2024-02-29T23:59:59.999999Z") == 1_709_251_199_999_999
    assert fmt_time(-1) == "1969-12-31T23:59:59.999999Z"


# ---------- the world, once per offset ----------

def test_the_world_at_an_offset_is_built_once_and_is_the_world_built_fresh():
    b, _ = world()
    led = b.led
    head = led.head()["ledger_offset"]
    w = World.at(led)
    assert World.at(led, head) is w
    fresh = World(led, head)
    assert (w.transfers, w.accounts, w.parties, w.today) == (fresh.transfers, fresh.accounts, fresh.parties, fresh.today)
    assert World.at(led, head, frozenset({"acc:p1"})) is not w
    assert World.at(led, head, frozenset({"acc:p1"})).dropped
    b.pay("acc:p1", "acc:boss", S)
    assert World.at(led) is not w and len(World.at(led).transfers) == len(w.transfers) + 1
    assert World.at(led, head).transfers == w.transfers              # an old offset still answers the same


def dump(w):
    return [(k, sorted(v) if isinstance(v, set) else
             [(a, sorted(x) if isinstance(x, set) else x) for a, x in v.items()] if isinstance(v, dict) else v)
            for k, v in sorted(vars(w).items())]


def test_P1_a_world_kept_from_before_case_events_is_the_world_read_fresh():
    """Writes that are not world events leave the world as it was; only its offset and its date move (2.P1)."""
    from .test_caps import HUMAN_ID
    b, _ = world()
    led = b.led
    w = World.at(led)
    b.days(2)
    q = [Submission("PolicyVersionActivated", {"policy_version": f"policy:{v}", "values": {}, "values_hash": content_hash({}),
                                               "change_kind": "neutral", "activated_by": ["u:cao", "u:long"],
                                               "effective_from": b.now()}, b.now(), "attested") for v in (8, 9)]
    led.append(q, HUMAN_ID)                                         # one batch of two events, none of the world
    head = led.head()["ledger_offset"]
    later = World.at(led)
    assert later is not w and later.offset == head and later.today > w.today
    assert dump(later) == dump(World(led, head))
    assert dump(World.at(led, head, frozenset({"acc:p1"}))) == dump(World(led, head, frozenset({"acc:p1"})))
    with pytest.raises(ValueError, match="2.P2"):
        World.at(led, head - 1)                                     # inside that batch
    b.pay("acc:p1", "acc:boss", S)
    assert dump(World.at(led)) == dump(World(led, led.head()["ledger_offset"]))


def test_only_a_few_worlds_are_kept():
    b, _ = world()
    first = World.at(b.led)
    for _ in range(3):
        b.pay("acc:p1", "acc:boss", S)
        World.at(b.led)
    assert World.at(b.led, first.offset) is not first


# ---------- the S2 strings of a case, read once ----------

def test_the_secrets_read_since_last_time_are_the_secrets_read_from_the_start():
    b, tb = world()
    g = Gate(b.led, tb, key_of, Echoer())
    before = g.secrets("case:1")
    b.pay("acc:p1", "acc:boss", S, text="chuyển gấp cho bà Tư")
    b.pay("acc:q1", "acc:far", S, text="không thuộc vụ này")
    after = g.secrets("case:1")
    assert after == Gate(b.led, tb, key_of, Echoer()).secrets("case:1")
    assert "chuyển gấp cho bà Tư" in after and "chuyển gấp cho bà Tư" not in before
    assert "không thuộc vụ này" not in after


def test_a_wider_case_reads_its_secrets_again_from_the_start():
    b, tb = world()
    g = Gate(b.led, tb, key_of, Echoer())
    assert "không thuộc vụ này" not in g.secrets("case:1")
    b.pay("acc:q1", "acc:far", S, text="không thuộc vụ này")
    g.secrets("case:1")
    scope(b, "case:1", ["acc:far"], 1)
    got = g.secrets("case:1")
    assert "không thuộc vụ này" in got
    assert got == Gate(b.led, tb, key_of, Echoer()).secrets("case:1")


# ---------- the meters read only the events they move on ----------

def test_the_meters_read_every_type_their_replay_looks_at():
    src = textwrap.dedent(inspect.getsource(caps.Meters._replay))
    named = {node.comparators[0].value for node in ast.walk(ast.parse(src))
             if isinstance(node, ast.Compare) and isinstance(node.left, ast.Name) and node.left.id == "t"
             and isinstance(node.comparators[0], ast.Constant)}
    assert named == caps.REPLAYED


def test_a_narrower_case_drops_the_secrets_of_what_it_no_longer_names():
    b, tb = world()
    g = Gate(b.led, tb, key_of, Echoer())
    assert "Investigate One Case" in g.secrets("case:1")              # the holder of acc:odd
    p = {"case_id": "case:1", "added_refs": [], "removed_refs": ["acc:odd"], "reason": "r", "cumulative_added": 0,
         "requested_by": "agent:inv"}
    b.led.append([Submission("CaseScopeChanged", p, b.now(), "observed")], AGENT, {"case:1": b.led.case_head("case:1")})
    got = g.secrets("case:1")
    assert "Investigate One Case" not in got
    assert got == Gate(b.led, tb, key_of, Echoer()).secrets("case:1")


def test_the_secrets_read_only_the_events_after_the_last_read():
    b, tb = world()
    g = Gate(b.led, tb, key_of, Echoer())
    g.secrets("case:1")
    head = b.led.head()["ledger_offset"]
    b.pay("acc:p1", "acc:boss", S)
    starts, scan = [], b.led.scan
    b.led.scan = lambda start=1, end=None, type_=None: starts.append((start, type_)) or scan(start, end, type_)
    g.secrets("case:1")
    assert (head + 1, None) in starts and (1, None) not in starts


# ---------- the facts under the world, grown with the ledger ----------

TIMES = ["2026-01-05T08:00:00.000000Z", "2026-01-05T09:00:00.000000Z", "2026-01-04T23:00:00.000000Z"]


def reference(led, offset):
    """2.P3 read from the start: originals in ledger order, each replaced by its latest correction, then a stable
    sort by occurred_at and the key of the payload."""
    by_id = {}
    for e in led.scan(1, offset, ("PartyRegistered", "PartyRegisteredCorrected")):
        p = e["payload"]
        if e["type"].endswith("Corrected"):
            t = by_id[p["corrects_id"]]
            t.update(payload={k: v for k, v in p.items() if k not in ("corrects_id", "correction_reason")},
                     occurred_at=e["occurred_at"], event=e["id"])
        else:
            by_id[e["id"]] = {"payload": p, "occurred_at": e["occurred_at"], "event": e["id"]}
    key = lambda e: (e["occurred_at"], "|".join(str(e["payload"].get(k)) for k in sorted(e["payload"])))
    return [(e["payload"], parse_time(e["occurred_at"]), e["event"]) for e in sorted(by_id.values(), key=key)]


writes = st.lists(st.one_of(
    st.tuples(st.just("new"), st.sampled_from("ZAMB"), st.sampled_from(TIMES)),
    st.tuples(st.just("fix"), st.sampled_from("QXC"), st.sampled_from([*TIMES, None]))), min_size=1, max_size=14)


@settings(max_examples=60, deadline=None)
@given(writes, st.lists(st.integers(0, 30), max_size=4))
def test_facts_grown_in_steps_are_the_facts_read_from_the_start(ops, cuts):
    from evidentia.world import Facts
    led = ledger()
    led.clock.advance(seconds=86_400)                              # every time in TIMES is past
    ids, n = [], 0
    for kind, name, when in ops:
        if kind == "new" or not ids:
            n += 1
            sub = Submission("PartyRegistered", {"party_id": f"party:{n}", "party_kind": "individual",
                                                 "display_name": name, "phone_token": f"tok:{n}"}, when or TIMES[0],
                             "observed")
            ids.append((led.append([sub], SYS)[0]["id"], sub))
        else:
            orig, sub = ids[len(name) * 7 % len(ids)]
            fix = Submission("PartyRegisteredCorrected", dict(sub.payload) | {
                "display_name": name + str(n), "corrects_id": orig, "correction_reason": "typo"},
                when or sub.occurred_at, "observed")
            led.append([fix], SYS)
            n += 1
        led.clock.advance(seconds=1)
    head = led.head()["ledger_offset"]
    grown = Facts()
    for c in sorted({min(c, head) for c in cuts}) + [head]:
        grown.extend(led, c)
        assert list(grown.each("PartyRegistered")) == reference(led, c) == list(Facts().extend(led, c).each(
            "PartyRegistered"))


def test_same_time_reads_in_key_order_not_arrival_order():
    from evidentia.world import Facts
    led = ledger()
    for i, name in enumerate("ZA"):
        led.append([Submission("PartyRegistered", {"party_id": f"party:{i}", "party_kind": "individual",
                                                   "display_name": name, "phone_token": "tok"}, T0, "observed")], SYS)
    assert [p["display_name"] for p, _, _ in Facts().extend(led, 2).each("PartyRegistered")] == ["A", "Z"]


def test_facts_only_grow_and_one_behind_is_read_apart():
    from evidentia.world import Facts, facts_at
    b, _ = world()
    led = b.led
    head = led.head()["ledger_offset"]
    shared = facts_at(led, head)
    with pytest.raises(ValueError):
        shared.extend(led, head - 1)
    behind = facts_at(led, head - 40)
    assert behind is not shared and behind.upto == head - 40 and shared.upto == head
    assert facts_at(led, head) is shared
    assert list(behind.each("TransferInitiated")) == list(Facts().extend(led, head - 40).each("TransferInitiated"))


def test_the_world_built_from_grown_facts_is_the_world_read_from_the_start():
    b, _ = world()
    led = b.led
    ends = [r[0] for r in led.db.execute("SELECT MAX(ledger_offset) FROM events GROUP BY recorded_at ORDER BY 1")]

    for off in ends[::3] + [ends[-1]]:
        assert dump(World.at(led, off)) == dump(World(led, off))


def test_a_correction_changes_the_world_after_it_and_not_before():
    b, _ = world()
    led = b.led
    before = led.head()["ledger_offset"]
    orig = next(e for e in led.scan(1, None, "PartyRegistered") if e["payload"]["display_name"] == "Nguyễn Văn An")
    fix = Submission("PartyRegisteredCorrected", dict(orig["payload"]) | {
        "display_name": "Nguyễn Văn Ân", "corrects_id": orig["id"], "correction_reason": "typo"},
        orig["occurred_at"], "observed")
    led.append([fix], BANK)                                        # only the source system corrects (1.W3)
    pid = orig["payload"]["party_id"]
    assert World.at(led).parties[pid]["display_name"] == "Nguyễn Văn Ân"
    assert World.at(led, before).parties[pid]["display_name"] == "Nguyễn Văn An"
    assert World(led, before).parties[pid]["display_name"] == "Nguyễn Văn An"


def test_facts_keep_one_string_per_value():
    from evidentia.world import Facts
    b, _ = world()
    f = Facts().extend(b.led, b.led.head()["ledger_offset"])
    ps = [p for p, _, _ in f.each("PostingRecorded")]
    assert len(ps) > 2
    assert all(next(iter(p)) is next(iter(ps[0])) for p in ps)                   # the field names
    assert len({id(p["currency"]) for p in ps}) == 1                             # and repeated values


def test_the_world_reads_facts_only_at_its_own_offset_and_shares_them():
    from evidentia import world as wmod
    b, _ = world()
    led = b.led
    head = led.head()["ledger_offset"]
    ahead = wmod.Facts().extend(led, head)
    early = led.db.execute("SELECT MAX(o) FROM (SELECT MAX(ledger_offset) o FROM events GROUP BY recorded_at)"
                           " WHERE o <= ?", (head - 40,)).fetchone()[0]           # a batch end (2.P2)
    assert World(led, early, facts=ahead).transfers == World(led, early).transfers != World(led, head).transfers
    World.at(led, head)
    assert wmod._facts[led].upto == head                             # World.at grew the shared facts
    b.pay("acc:p1", "acc:boss", S)
    World.at(led)
    assert wmod._facts[led].upto == led.head()["ledger_offset"]
