"""FUNDED_BY and what it stands on (part 2 section 11; numbers are exact)."""

import random
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from evidentia.funded_by import METHODS, all_methods, edge_id, funded_by, funded_share, judge, operator_capital
from evidentia.ledger import Ledger, SimClock, Submission
from evidentia.params import Params
from evidentia.world import DAY_US

from .bank import CAT, SYS, Bank
from .support import registry_for


def xy(*others, **kw):
    """X and Y inside, the rest outside."""
    b = Bank(**kw)
    b.people("x", "y", *others)
    return b


def grouped(res, pid, field):
    out = defaultdict(int)
    for r in res.payments[pid].rows():
        out[r[field]] += r["amount"]
    return dict(out)


def by_source(res, pid):
    return grouped(res, pid, "source")


def by_kind(res, pid):
    return grouped(res, pid, "source_kind")


def left(res, acc):
    return sum(x.amount for x in res.lots[acc])


# ---------- examples with exact numbers ----------

def test_T1():
    b = xy("a", "b", "c")
    b.pay("acc:a", "acc:x", 60, "t1")
    b.pay("acc:b", "acc:x", 40, "t2")
    b.pay("acc:x", "acc:y", 50)
    b.pay("acc:c", "acc:y", 50, "t3")
    b.pay("acc:y", "acc:a", 30, "p")
    r = all_methods(b.net("x", "y"))
    assert by_source(r["pro_rata"], "p") == {"t1": 9, "t2": 6, "t3": 15}
    assert by_source(r["operator_net_first"], "p") == {"t1": 9, "t2": 6, "t3": 15}
    assert by_source(r["fifo"], "p") == {"t1": 30}


def test_T2_refund_replaces_money_already_spent():
    b = xy("a", "b", "c")
    b.pay("acc:a", "acc:x", 100, "t1")
    b.pay("acc:x", "acc:c", 60, "p")
    b.pay("acc:b", "acc:x", 100, "t2")
    b.reverse("t1", "acc:x", "acc:a", 100, "r")
    for res in all_methods(b.net("x", "y")).values():
        assert by_source(res, "p") == {"t2": 60}
        assert all(x["reassigned"] for x in res.payments["p"].rows())
        assert by_source(res, "r") == {"t1": 100}
        assert res.payments["r"].rows()[0]["allocation_method"] == "specific"
        assert left(res, "acc:x") == 40


def test_T3_refund_swaps_money_that_moved_inside():
    b = xy("a", "b", "c")
    b.pay("acc:a", "acc:x", 100, "t1")
    b.pay("acc:x", "acc:y", 100)
    b.pay("acc:b", "acc:x", 100, "t2")
    b.reverse("t1", "acc:x", "acc:a", 100)
    b.pay("acc:y", "acc:c", 100, "p")
    for res in all_methods(b.net("x", "y")).values():
        assert by_source(res, "p") == {"t2": 100}
        assert left(res, "acc:x") == left(res, "acc:y") == 0


def test_T4_operator_money_up_to_k():
    b = xy("a", "b")
    b.company("co")
    b.pay("acc:co", "acc:x", 100, "s1")
    b.pay("acc:a", "acc:x", 100, "t1")
    b.pay("acc:x", "acc:b", 80, "p")
    r = all_methods(b.net("x", "y"), k_override=30)
    assert by_kind(r["pro_rata"], "p") == {"operator": 12, "unverified_source": 28, "in_network": 40}
    assert by_kind(r["fifo"], "p") == {"operator": 30, "unverified_source": 50}
    assert by_kind(r["operator_net_first"], "p") == {"operator": 30, "unverified_source": 21, "in_network": 29}


def test_operator_capital_shrinks_with_what_leaves():
    b = xy("a", "b", "c")
    b.company("co")
    b.company("shop")
    b.company("fake", verified=False)
    b.pay("acc:co", "acc:x", 1000, "s1")
    assert funded_by(b.net("x"), "fifo").k == 1000
    b.pay("acc:x", "acc:shop", 100)                    # verified company: not deducted
    assert funded_by(b.net("x"), "fifo").k == 1000
    b.pay("acc:x", "acc:b", 100)                       # a person with no verified business
    assert funded_by(b.net("x"), "fifo").k == 900
    b.pay("acc:x", "acc:fake", 50)                     # an unverified company counts like a person
    assert funded_by(b.net("x"), "fifo").k == 850
    b.pay("acc:a", "acc:x", 200)                       # a depositor: only what exceeds their own money
    b.pay("acc:x", "acc:a", 260)
    assert funded_by(b.net("x"), "fifo").k == 790
    b.verify("co", result="mismatch")                  # no longer a verified source, from now on only
    b.pay("acc:co", "acc:x", 500)
    assert funded_by(b.net("x"), "fifo").k == 790


def test_operator_source_linked_to_the_cluster_is_not_operator():
    b = xy("a")
    b.company("co")
    b.device("dev:1", "co", "x")
    b.pay("acc:co", "acc:x", 100, "s1")
    b.pay("acc:x", "acc:a", 100, "p")
    res = funded_by(b.net("x"), "pro_rata")
    assert res.k == 0 and "operator" not in by_kind(res, "p")


def test_T5_small_ponzi_is_paid_from_other_depositors():
    for seed in range(3):
        rng = random.Random(seed)
        b = xy(hours=0.01)
        inv = []
        for week in range(16):
            for who, amt, start in tuple(inv):
                if week > start:
                    b.pay("acc:x", f"acc:{who}", amt * 3 // 100)
            for j in range(4 + week):
                who = f"i{week}_{j}"
                b.people(who)
                amt = rng.randrange(5, 50) * 100_000
                b.pay(f"acc:{who}", "acc:x", amt)
                inv.append((who, amt, week))
            b.days(7)
        net = b.net("x")
        depositors = {u for u, v in net.positions.items() if v["depositor"]}
        for res in all_methods(net).values():
            lo, _ = funded_share(res.payments.values(), lambda e, p, d=depositors: e.src.unit != p.unit and e.src.unit in d)
            assert lo >= Fraction(85, 100), (seed, res.method, float(lo))


def test_T6_claim_adds_up_before_comparing():
    b = xy("n1", "n2", "a")
    b.pay("acc:n1", "acc:x", 100, "t1")
    b.pay("acc:n2", "acc:x", 100, "t2")
    b.pay("acc:x", "acc:a", 100, "p")
    r = all_methods(b.net("x"))
    assert by_source(r["pro_rata"], "p") == {"t1": 50, "t2": 50}
    assert by_source(r["fifo"], "p") == {"t1": 100}
    new = {"party:n1", "party:n2"}

    def verdict(predicate, test):
        return judge(r, lambda x: [x.payments["p"]], predicate, test)

    assert verdict(lambda e, p: e.src.unit in new, lambda s: s == 1) == "met"
    assert verdict(lambda e, p: e.src.unit == "party:n1", lambda s: s >= 1) == "not_evaluable"
    assert verdict(lambda e, p: e.src.unit == "party:a", lambda s: s > 0) == "failed"


# ---------- situations ----------

def test_opening_balance_counts_at_both_ends():
    b = xy("a")
    b.bal["acc:x"] = 100
    b.pay("acc:x", "acc:a", 40, "p")
    res = funded_by(b.net("x"), "pro_rata")
    assert by_kind(res, "p") == {"opening_balance": 40}
    assert funded_share([res.payments["p"]], lambda e, p: True) == (0, 1)


def test_T21_payment_through_an_internal_account():
    b = xy("a", "c")
    b.pay("acc:a", "acc:x", 100, "t1")
    b.pay("acc:x", "acc:transit", 100, "l1", e2e="E1")
    b.pay("acc:transit", "ext:far", 98, "l2", rail="interbank_fast", e2e="E1")
    net = b.net("x")
    res = funded_by(net, "pro_rata")
    assert res.payments["l1"].to == "ext:far" and res.payments["l1"].amount == 98
    assert res.payments["l1#fee"].amount == 2
    assert [f.amount for f in net.paid_out] == [98]

    b = xy("a", "c")                                   # the incoming leg cannot be matched
    b.pay("acc:a", "acc:transit", 100, "l1", e2e="E1")
    b.pay("acc:transit", "acc:x", 100, "l2", e2e="E2")
    b.pay("acc:x", "acc:c", 100, "p")
    res = funded_by(b.net("x"), "pro_rata")
    assert by_kind(res, "p") == {"unresolved": 100}
    assert funded_share([res.payments["p"]], lambda e, p: True) == (0, 1)


def test_two_ways_to_match_is_unresolved():
    b = xy("a", "c", "d")
    for n, who in enumerate("ac"):
        b.pay(f"acc:{who}", "acc:transit", 50, f"in{n}", e2e="E")
    b.pay("acc:transit", "acc:x", 100, "l", e2e="E")
    b.pay("acc:x", "acc:d", 10, "p")
    assert by_kind(funded_by(b.net("x"), "fifo"), "p") == {"unresolved": 10}


def test_chain_between_two_inside_accounts_is_an_internal_move():
    b = xy("a", "c")
    b.pay("acc:a", "acc:x", 100, "t1")
    b.pay("acc:x", "acc:transit", 100, "l1", e2e="E1")
    b.pay("acc:transit", "acc:y", 100, "l2", e2e="E1")
    b.pay("acc:y", "acc:c", 100, "p")
    for res in all_methods(b.net("x", "y")).values():
        assert by_source(res, "p") == {"t1": 100} and set(res.payments) == {"p"}


def test_T22_bait_money_is_not_harm_not_capital_and_stays_named():
    b = xy("a", *[f"m{i}" for i in range(5)])
    b.company("co")
    b.pay("acc:co", "acc:x", 100, "s")
    for i in range(5):
        b.pay("acc:x", f"acc:m{i}", 20)
        b.pay(f"acc:m{i}", "acc:x", 20, f"back{i}")
    b.pay("acc:x", "acc:a", 100, "p")
    net = b.net("x")
    assert all(net.circulating[f"back{i}"] == 20 for i in range(5))
    assert all(net.positions[f"party:m{i}"]["paid"] == 0 for i in range(5))
    res = funded_by(net, "fifo")
    assert by_kind(res, "p") == {"unverified_source": 100}
    assert {r["counterparty_unit"] for r in res.payments["p"].rows()} == {f"party:m{i}" for i in range(5)}
    assert res.k == 0


def test_T23_reinvested_interest_leaves_the_principal():
    b = xy("a", "b")
    b.pay("acc:a", "acc:x", 100)
    b.pay("acc:b", "acc:x", 100)
    b.pay("acc:x", "acc:a", 3)
    b.pay("acc:a", "acc:x", 3)
    pos = b.net("x").positions["party:a"]
    assert pos["net"] == -100 and pos["depositor"]


def test_T24_supplier_kickback_is_not_operator_capital():
    b = xy("m1", "boss")
    b.company("sup")
    b.pay("ext:z", "acc:x", 50)
    b.pay("acc:x", "acc:sup", 50)
    b.pay("acc:sup", "acc:x", 50, "back")              # a verified company, but the money was the cluster's own
    net = b.net("x")
    assert net.circulating["back"] == 50 and funded_by(net, "fifo").k == 0
    b = xy("m1")
    b.company("sup")
    b.company("sup2")
    b.pay("ext:z", "acc:x", 50)
    b.pay("acc:x", "acc:sup", 50)
    b.pay("acc:sup", "acc:m1", 50)
    b.pay("acc:m1", "acc:sup2", 50)
    b.pay("acc:sup2", "acc:x", 50, "back")             # three hops
    assert funded_by(b.net("x"), "fifo").k == 0
    assert funded_by(b.net("x", params=Params(k_hops=2)), "fifo").k == 50


def test_T22_money_that_left_twice_through_one_end_comes_back_once():
    b = xy("m1", "m2")
    b.pay("acc:x", "acc:m1", 50)
    b.pay("acc:x", "acc:m1", 50)                       # m1 is marked twice; its later flows are read once
    b.pay("acc:m1", "acc:m2", 50)
    b.pay("acc:m2", "acc:x", 100, "back")
    assert b.net("x").circulating["back"] == 50


def test_circulating_marks_expire():
    b = xy("m")
    b.pay("acc:x", "acc:m", 50)
    b.days(91)
    b.pay("acc:m", "acc:x", 50, "back")
    assert "back" not in b.net("x").circulating


def circulating_by_every_flow(net):
    """The first way `circulating` was written: every flow of the world, in order. Kept as the reference."""
    marks, out, life = defaultdict(list), {}, net.p.circ_days * DAY_US

    def take(end, amount, at):
        got, keep = [], [m for m in marks[end] if at - m[2] <= life]
        while keep and amount > 0:
            x = min(amount, keep[0][0])
            got.append([x, keep[0][1], keep[0][2]])
            amount -= x
            keep[0][0] -= x
            if keep[0][0] == 0:
                keep.pop(0)
        marks[end] = keep
        return got

    for f in net.w.flows:
        if f.frm is None or f.to is None:
            continue
        a, b = net.in_broad(f.frm), net.in_broad(f.to)
        if a and not b:
            marks[f.to].append([f.amount, 1, f.at])
        elif not a:
            got = take(f.frm, f.amount, f.at)
            if b:
                if got and f.in_id:
                    out[f.in_id] = sum(m[0] for m in got)
            else:
                marks[f.to] += [[x, h + 1, t] for x, h, t in got if h + 1 <= net.p.k_hops]
    return out


WHO = ["x", "y", "m1", "m2", "m3", "m4"]
END = st.sampled_from([f"acc:{n}" for n in WHO] + ["ext:z", "ext:w"])


@settings(max_examples=60, deadline=None)
@given(st.lists(st.tuples(END, END, st.integers(1, 90), st.integers(0, 40)), min_size=1, max_size=40),
       st.sets(st.sampled_from(WHO), min_size=1, max_size=3), st.integers(1, 4), st.sampled_from([30, 90]))
def test_T22_circulating_reads_only_the_flows_that_can_change_it(pays, inside, hops, life):
    b = Bank()
    b.people(*WHO)
    for frm, to, amount, gap in pays:
        if frm == to or (frm.startswith("ext:") and to.startswith("ext:")):
            continue
        b.days(gap)
        b.pay(frm, to, amount)
    core = sorted(inside)
    for net in (b.net(*core[:1], extended=core[1:], params=Params(k_hops=hops, circ_days=life)),
                b.net(*core, params=Params(k_hops=hops, circ_days=life))):
        assert net.circulating == circulating_by_every_flow(net)


def test_T25_deposit_and_refund_fifty_times_changes_nothing():
    def build(noise):
        b = xy("a", "c", "evil")
        b.pay("acc:a", "acc:x", 1000, "t1")
        for i in range(50 if noise else 0):
            b.pay("acc:evil", "acc:x", 100, f"n{i}")
            b.reverse(f"n{i}", "acc:x", "acc:evil", 100, f"r{i}")
        b.pay("acc:x", "acc:c", 300, "p")
        return b.net("x")

    quiet, noisy = build(False), build(True)
    for m in METHODS:
        q, n = funded_by(quiet, m), funded_by(noisy, m)
        assert by_source(q, "p") == by_source(n, "p") == {"t1": 300}
        assert not any(x.src.kind == "unresolved" for v in n.lots.values() for x in v)
    assert "party:evil" not in noisy.positions


def test_returned_payment_gives_its_lots_back():
    b = xy("a", "b", "c")
    b.pay("acc:a", "acc:x", 50, "t1")
    b.pay("acc:x", "acc:c", 50, "p")
    b.pay("acc:b", "acc:x", 50, "t2")
    b.reverse("p", "acc:c", "acc:x", 50)
    b.pay("acc:x", "acc:b", 100, "q")
    for res in all_methods(b.net("x")).values():
        assert by_source(res, "q") == {"t1": 50, "t2": 50}


def test_T26_hole_in_posting_seq_freezes_and_filling_it_unfreezes():
    b = xy("a", "c")
    b.pay("acc:a", "acc:x", 100, "t1")
    b.pay("acc:x", "acc:c", 10, "p1")
    b.pay("acc:x", "acc:c", 10, "p2", gap=True)
    res = funded_by(b.net("x"), "pro_rata")
    assert by_kind(res, "p1") == {"in_network": 10} and by_kind(res, "p2") == {"unresolved": 10}
    assert res.frozen == {"acc:x": 2}
    off = b.led.head()["ledger_offset"]
    b.write(("InboundTransferReceived", {"transfer_id": "late", "end_to_end_id": "e", "to_account_id": "acc:x", "amount": 5, "currency": "VND",
                                         "from_external_account": "ext:1", "from_institution": "inst:b"}, "observed", None),
            b.posting("late", "acc:x", "credit", 5, seq=3), b.posting("late", "acc:nostro", "debit", 5))
    assert "unresolved" not in by_kind(funded_by(b.net("x"), "pro_rata"), "p2")
    assert by_kind(funded_by(b.net("x", offset=off), "pro_rata"), "p2") == {"unresolved": 10}   # 2.T13


def test_extended_member_and_out_of_scope_core_member():
    b = xy("a", "e", "c")
    b.pay("acc:a", "acc:e", 50)
    b.pay("acc:a", "acc:y", 50)
    b.pay("acc:e", "acc:x", 50, "t1")
    b.pay("acc:y", "acc:x", 50, "t2")
    b.pay("acc:x", "acc:c", 100, "p")
    net = b.net("x", "y", extended=("e",), scope=frozenset({"acc:x"}))
    assert by_kind(funded_by(net, "fifo"), "p") == {"unverified_source": 50, "unresolved": 50}
    wide = funded_by(b.net("x", "y", extended=("e",)), "fifo", members="core+extended")
    assert by_kind(wide, "p") == {"in_network": 100}


def test_cash_and_far_institutions_are_unverified_unless_in_the_network():
    b = xy("c")
    b.pay("ext:cash", "acc:x", 10, "t1", rail="cash")
    b.pay("ext:far", "acc:x", 10, "t2")
    b.pay("acc:x", "acc:c", 20, "p")
    assert by_kind(funded_by(b.net("x"), "fifo"), "p") == {"unverified_source": 20}
    net = b.net("x", params=Params(network_institutions=frozenset({"inst:b"})))
    assert by_kind(funded_by(net, "fifo"), "p") == {"unverified_source": 10, "in_network": 10}


def test_part1_T17_completion_before_start_waits():
    b = xy("a")
    b.ev("TransferCompleted", {"transfer_id": "t:z", "completed_at": b.now()})
    off = b.led.head()["ledger_offset"]
    assert b.world().pending[0]["why"] == "not started" and not b.world().flows
    b.days(3)
    b.ev("TransferInitiated", {"transfer_id": "t:z", "rail": "internal", "from_ref": "acc:a", "to_ref": "acc:x", "amount": 7, "currency": "VND"})
    assert [f.amount for f in b.world().flows] == [7] and not b.world().pending
    assert not b.world(off).flows                       # as it stood then


def test_part1_T18_partial_reversal_and_its_correction():
    b = xy("a")
    b.pay("acc:a", "acc:x", 100, "t1")
    rid = b.reverse("t1", "acc:x", "acc:a", 30, "r1")
    off = b.led.head()["ledger_offset"]
    assert b.net("x").positions["party:a"]["paid"] == 70
    ev = next(e for e in b.led.scan(type_="TransferInitiated") if e["payload"]["transfer_id"] == rid)
    fixed = dict(ev["payload"], amount=40, corrects_id=ev["id"], correction_reason="amount")
    b.led.append([Submission("TransferInitiatedCorrected", fixed, b.now(), "observed")], SYS)
    assert b.net("x").positions["party:a"]["paid"] == 60
    assert b.net("x", offset=off).positions["party:a"]["paid"] == 70


def test_offset_inside_a_batch_is_refused():
    b = xy("a")
    b.pay("acc:a", "acc:x", 1)
    with pytest.raises(ValueError):
        b.world(b.led.head()["ledger_offset"] - 1)


def test_backdated_postings_that_form_a_loop_are_flagged():
    b = xy("a", "c")
    b.pay("acc:a", "acc:x", 100, "t1")                                        # x seq 1
    b.days(1)
    d = b.now()[:10]
    # at x: m2's credit is booked before m1's debit; at y: m1's credit before m2's debit is asked for the wrong way round
    for tid, frm, to, seqs in (("m1", "acc:x", "acc:y", {"acc:x": 3, "acc:y": 2}), ("m2", "acc:y", "acc:x", {"acc:y": 1, "acc:x": 2})):
        b.write(("TransferInitiated", {"transfer_id": tid, "rail": "internal", "from_ref": frm, "to_ref": to, "amount": 50, "currency": "VND"},
                 "observed", None), ("TransferCompleted", {"transfer_id": tid, "completed_at": b.now()}, "observed", None),
                b.posting(tid, frm, "debit", 50, d, seqs[frm]), b.posting(tid, to, "credit", 50, d, seqs[to]))
    ok = funded_by(b.net("x", "y"), "fifo")                                   # y pays first, then is paid: no loop, only a shortfall
    assert not any(p.order_ambiguous for p in ok.payments.values())

    b = xy("a", "c")
    b.pay("acc:a", "acc:x", 100, "t1")
    b.days(1)
    d = b.now()[:10]
    # x: credit of m2 (seq 2) before debit of m1 (seq 3); y: credit of m1 (seq 1) before debit of m2 (seq 2)
    for tid, frm, to, seqs in (("m1", "acc:x", "acc:y", {"acc:x": 3, "acc:y": 1}), ("m2", "acc:y", "acc:x", {"acc:y": 2, "acc:x": 2})):
        b.write(("TransferInitiated", {"transfer_id": tid, "rail": "internal", "from_ref": frm, "to_ref": to, "amount": 50, "currency": "VND"},
                 "observed", None), ("TransferCompleted", {"transfer_id": tid, "completed_at": b.now()}, "observed", None),
                b.posting(tid, frm, "debit", 50, d, seqs[frm]), b.posting(tid, to, "credit", 50, d, seqs[to]))
    b.pay("acc:x", "acc:c", 20, "p", date=d)
    res = funded_by(b.net("x", "y"), "fifo")
    assert res.payments["p"].order_ambiguous
    assert sum(r["amount"] for r in res.payments["p"].rows()) == 20


# ---------- properties ----------

ACTIONS = st.lists(st.tuples(st.sampled_from(["in", "out", "move", "refund", "return"]),
                             st.integers(0, 3), st.integers(1, 5000)), min_size=1, max_size=30)


def play(b, actions):
    ins, outs = [], []
    inside, outside = ["acc:x", "acc:y"], ["acc:a", "acc:b", "acc:c", "ext:q"]
    for kind, i, amt in actions:
        acc = inside[i % 2]
        if kind == "in":
            ins.append((b.pay(outside[i], acc, amt), outside[i], acc, amt))
        elif kind in ("out", "move"):
            amt = min(amt, b.bal[acc])
            if amt and kind == "move":
                b.pay(acc, inside[1 - i % 2], amt)
            elif amt:
                outs.append((b.pay(acc, outside[(i + 1) % 4], amt), acc, outside[(i + 1) % 4], amt))
        elif kind == "refund" and ins:
            tid, who, at, full = ins.pop(i % len(ins))
            amt = min(full, amt, b.bal[at])
            if amt:
                b.reverse(tid, at, who, amt)
        elif kind == "return" and outs:
            tid, at, who, full = outs.pop(i % len(outs))
            b.reverse(tid, who, at, min(full, amt))


@settings(max_examples=60, deadline=None)
@given(ACTIONS)
def test_T8_money_is_conserved(actions):
    b = xy("a", "b", "c")
    play(b, actions)
    for res in all_methods(b.net("x", "y")).values():
        for acc in ("acc:x", "acc:y"):
            assert left(res, acc) == b.bal[acc]
        used = defaultdict(int)
        for p in res.payments.values():
            assert sum(e.amount for e in p.edges) == p.amount
            for e in p.edges:
                assert e.amount > 0 and 0 <= e.returned <= e.amount
                used[e.src.id] += e.amount - e.returned
        for lots in res.lots.values():
            for x in lots:
                used[x.src.id] += x.amount
        assert {k: v for k, v in used.items() if v} == {k: v for k, v in res.sources.items() if v}


@settings(max_examples=25, deadline=None)
@given(ACTIONS, st.integers(0, 40))
def test_T9_window_does_not_change_edges(actions, cut):
    b = xy("a", "b", "c", hours=20)
    play(b, actions)
    net = b.net("x", "y")
    end = net.w.flows[min(cut, len(net.w.flows) - 1)].date if net.w.flows else None
    for m in METHODS:
        full, part = funded_by(net, m), funded_by(net, m, window=(None, end))
        assert full.k == part.k
        for i, p in part.in_window(None, end).items():
            assert p.rows() == full.payments[i].rows()


@settings(max_examples=25, deadline=None)
@given(ACTIONS, st.integers(1, 4000), st.integers(1, 4000))
def test_T10_splitting_a_deposit_changes_nothing_by_counterparty(actions, p1, p2):
    def total(split):
        b = xy("a", "b", "c")
        for part in ([p1, p2] if split else [p1 + p2]):
            b.pay("acc:a", "acc:x", part)
        play(b, actions)
        out = {}
        for m, res in all_methods(b.net("x", "y")).items():
            g = defaultdict(int)
            for n, p in enumerate(res.payments.values()):
                for e in p.edges:
                    g[(n, e.src.unit)] += e.amount
            out[m] = (g, sum(len(p.edges) for p in res.payments.values()) + sum(map(len, res.lots.values())))
        return out

    one, two = total(False), total(True)
    for m in METHODS:
        slack = max(one[m][1], two[m][1], 1)
        for k in set(one[m][0]) | set(two[m][0]):
            assert abs(one[m][0][k] - two[m][0][k]) <= slack, (m, k)


def test_T11_round_trip_inside_changes_nothing_at_pro_rata():
    def build(trip):
        b = xy("a", "b", "c")
        b.pay("acc:a", "acc:x", 61)
        b.pay("acc:b", "acc:x", 40)
        if trip:
            b.pay("acc:x", "acc:y", 101)
            b.pay("acc:y", "acc:x", 101)
        b.pay("acc:x", "acc:c", 30, "p")
        return {r["counterparty_unit"]: r["amount"] for r in funded_by(b.net("x", "y"), "pro_rata").payments["p"].rows()}

    assert build(True) == build(False)


def test_T12_same_key_same_edges_on_any_number_of_threads():
    b = xy("a", "b", "c")
    rng = random.Random(1)
    play(b, [(rng.choice(["in", "out", "move", "refund"]), rng.randrange(4), rng.randrange(1, 900)) for _ in range(40)])
    nets = [b.net("x", "y") for _ in range(4)]

    def one(n):
        res = funded_by(nets[n % 4], "pro_rata")
        return res.key, [(edge_id(res.key, i, r["source"], r["source_kind"]), r["amount"]) for i, p in res.payments.items() for r in p.rows()]

    with ThreadPoolExecutor(8) as ex:
        runs = list(ex.map(one, range(100)))
    assert all(r == runs[0] for r in runs)


def test_T27_scope_is_in_the_key():
    b = xy("a")
    b.pay("acc:a", "acc:x", 10)
    k1 = funded_by(b.net("x", "y"), "fifo").key
    k2 = funded_by(b.net("x", "y", scope=frozenset({"acc:x"})), "fifo").key
    assert k1 != k2


@settings(max_examples=20, deadline=None)
@given(st.randoms(use_true_random=False))
def test_part1_T9_arrival_order_does_not_matter(rng):
    b = xy("a", "b", "c")
    play(b, [(rng.choice(["in", "out", "move", "refund", "return"]), rng.randrange(4), rng.randrange(1, 900)) for _ in range(15)])
    evs = b.led.scan()
    rng.shuffle(evs)
    c = Bank.__new__(Bank)
    c.led = Ledger(":memory:", institution_id="inst:a", ledger_kind="synthetic", clock=SimClock(b.clock.now_us()), catalog=CAT,
                   registry=registry_for(CAT))
    for e in evs:
        c.led.append([Submission(e["type"], e["payload"], e["occurred_at"], e["assertion"])], SYS)
    for m in METHODS:
        x, y = funded_by(b.net("x", "y"), m), funded_by(c.net("x", "y"), m)
        assert {i: p.rows() for i, p in x.payments.items()} == {i: p.rows() for i, p in y.payments.items()}


def test_K_counts_neither_circulating_money_nor_anything_after_the_window():
    """A depositor gets 250 and puts in 200, half of it from that: 50 too much, not 150. What it pays in after the window changes nothing."""
    b = xy("d")
    b.company("firm")
    b.pay("acc:firm", "acc:x", 200)
    b.pay("acc:d", "acc:x", 100)
    b.pay("acc:x", "acc:d", 250)
    b.pay("acc:d", "acc:x", 100)
    end = b.world().today
    assert operator_capital(b.net("x"), b.net("x").inside(), end) == 150
    b.days(5)
    b.pay("acc:d", "acc:x", 500)
    net = b.net("x")
    assert operator_capital(net, net.inside(), end) == 150
    assert operator_capital(net, net.inside(), None) == 200
