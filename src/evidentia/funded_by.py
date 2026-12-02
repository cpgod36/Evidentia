"""FUNDED_BY: which money a payment was made of (part 2, section 6).

Lots are built from the first posting of every inside account, never from the start of a window.
Each lot remembers the incoming transfer it came from and a source kind; a payment consumes lots by
one of three methods and the lots it took are its edges.
"""

from __future__ import annotations

import heapq
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from itertools import pairwise
from typing import TYPE_CHECKING

from .canon import content_hash
from .network import CASH_RAILS, Network
from .world import Posting, apportion

if TYPE_CHECKING:
    from .rings import Plan

ALGO_VERSION = 1
METHODS = ("pro_rata", "fifo", "operator_net_first")
BOTH_ENDS = {"unresolved", "opening_balance"}    # counted as both matching and not matching (6.6)


@dataclass(frozen=True)
class Src:
    """Where a lot came from. `id` is the incoming transfer, or "opening:<account>" and the like."""
    id: str
    kind: str
    unit: str | None = None


@dataclass
class Lot:
    src: Src
    amount: int


@dataclass
class Edge:
    src: Src
    amount: int
    reassigned: bool = False
    specific: bool = False                       # refund of exactly this incoming transfer
    ring: bool = False                           # matched to the ring's own period (section 7)
    returned: int = 0                            # came back when the payment was reversed


@dataclass
class Payment:
    id: str
    account: str
    unit: str | None
    to: str | None
    amount: int
    at: int
    date: date
    edges: list[Edge]
    order_ambiguous: bool = False
    fee: bool = False
    refund_of: str | None = None

    def rows(self) -> list[dict]:
        """Edges added up per source, kind and flag (6.4)."""
        g: dict[tuple, int] = defaultdict(int)
        for e in self.edges:
            how = "specific" if e.specific else "same_ring_period" if e.ring else None
            g[(e.src.id, e.src.kind, e.src.unit, e.reassigned, how)] += e.amount
        return [{"source": s, "source_kind": k, "counterparty_unit": u, "amount": a, "share": Fraction(a, self.amount),
                 "reassigned": r, "allocation_method": how}
                for (s, k, u, r, how), a in sorted(g.items(), key=lambda x: (x[0][0], x[0][1], x[0][3], x[0][4] or "")) if a]


@dataclass
class Op:
    posting: Posting
    key: tuple
    internal: bool = False                       # the other end is inside too
    pair: str | None = None                      # chain or transfer shared by both legs of an internal move


@dataclass
class Result:
    method: str
    payments: dict[str, Payment]
    lots: dict[str, list[Lot]]                   # what is left in each account
    k: int
    frozen: dict[str, int]                       # account -> posting_seq after which it is frozen
    sources: dict[str, int]                      # incoming source id -> amount that entered
    key: str = ""

    def in_window(self, start: date | None = None, end: date | None = None) -> dict[str, Payment]:
        return {i: p for i, p in self.payments.items()
                if (start is None or p.date >= start) and (end is None or p.date <= end) and not p.fee and p.refund_of is None}


class _Engine:
    def __init__(self, net: Network, method: str, members: str, window_end: date | None, k_override: int | None, break_choice: int,
                 rings: Plan | None = None):
        self.net, self.w, self.method = net, net.w, method
        self.inside = net.inside(members)
        self.window_end = window_end
        self.break_choice = break_choice
        self.lots: dict[str, list[Lot]] = {a: [] for a in self.inside}
        self.payments: dict[str, Payment] = {}
        self.transit: dict[str, list[Lot]] = {}
        self.sources: dict[str, int] = defaultdict(int)
        self.frozen: dict[str, int] = {}
        self.ambiguous_days: set[tuple[str, date]] = set()
        self.debt: dict[str, int] = defaultdict(int)
        self.k = k_override if k_override is not None else operator_capital(net, self.inside, window_end)
        self.k_left = self.k
        self.rings = rings
        self.released: set[tuple[str, int]] = set()
        self.pot_used: dict[tuple[str, int], int] = defaultdict(int)
        self.waiting: dict[tuple[str, int], int] = defaultdict(int)   # payouts still to come
        for tag in rings.payouts.values() if rings else ():
            self.waiting[tag] += 1

    # ---------- order (6.2) ----------

    def ops(self) -> list[Op]:
        w = self.w
        per: dict[str, list[Op]] = defaultdict(list)
        for tid, ps in sorted(w.postings.items()):
            t = w.transfers.get(tid)
            for p in ps:
                if p.account not in self.inside:
                    continue
                key = (p.value_date, t.at if t else 0, tid, 0 if p.direction == "debit" else 1, p.id)
                op = Op(p, key)
                if t and tid not in w.unbalanced:
                    legs = w.chain_of.get(tid)
                    frm, to = (legs.frm, legs.to) if legs else (t.frm, t.to)
                    if frm in self.inside and to in self.inside and tid not in w.broken_legs:
                        op.internal, op.pair = True, "|".join(legs.legs) if legs else tid
                per[p.account].append(op)
        succ: dict[str, list[str]] = defaultdict(list)
        need: dict[str, int] = defaultdict(int)
        by_id: dict[str, Op] = {}
        pairs: dict[str, dict[str, Op]] = defaultdict(dict)
        for acc, lst in sorted(per.items()):
            seqs = sorted(o.posting.seq for o in lst)
            for a, b in pairwise(seqs):
                if b != a + 1:
                    self.frozen[acc] = a
                    break
            lst.sort(key=lambda o: (o.posting.value_date, o.posting.seq))
            for o in lst:
                by_id[o.posting.id] = o
                if o.internal:
                    pairs[o.pair][o.posting.direction] = o
            for a, b in pairwise(lst):
                succ[a.posting.id].append(b.posting.id)
                need[b.posting.id] += 1
        for d in pairs.values():
            if len(d) == 2:
                succ[d["debit"].posting.id].append(d["credit"].posting.id)
                need[d["credit"].posting.id] += 1
            else:
                for o in d.values():             # the other leg is not in the ledger yet
                    o.internal = False
        out: list[Op] = []
        done: set[str] = set()
        heap = [(o.key, i) for i, o in by_id.items() if need[i] == 0]
        heapq.heapify(heap)
        while len(done) < len(by_id):
            if heap:
                _, i = heapq.heappop(heap)
                if i in done:
                    continue
            else:                                # a cycle: backdated postings on both sides
                stuck = sorted(self._cycle(by_id, succ, done), key=lambda i: by_id[i].key)
                i = stuck[min(self.break_choice, len(stuck) - 1)]
                for j in stuck:
                    self.ambiguous_days.add((by_id[j].posting.account, by_id[j].posting.value_date))
            done.add(i)
            out.append(by_id[i])
            for j in succ[i]:
                need[j] -= 1
                if need[j] == 0 and j not in done:
                    heapq.heappush(heap, (by_id[j].key, j))
        return out

    @staticmethod
    def _cycle(by_id: dict[str, Op], succ: dict[str, list[str]], done: set[str]) -> set[str]:
        """Nodes lying on cycles that nothing outside them still blocks."""
        left = [i for i in by_id if i not in done]
        index: dict[str, int] = {}
        low: dict[str, int] = {}
        stack: list[str] = []
        on: set[str] = set()
        comps: list[set[str]] = []
        for root in left:
            if root in index:
                continue
            work = [(root, iter(succ[root]))]
            index[root] = low[root] = len(index)
            stack.append(root)
            on.add(root)
            while work:
                v, it = work[-1]
                for u in it:
                    if u in done:
                        continue
                    if u not in index:
                        index[u] = low[u] = len(index)
                        stack.append(u)
                        on.add(u)
                        work.append((u, iter(succ[u])))
                        break
                    if u in on:
                        low[v] = min(low[v], index[u])
                else:
                    work.pop()
                    if work:
                        low[work[-1][0]] = min(low[work[-1][0]], low[v])
                    if low[v] == index[v]:
                        c = set()
                        while True:
                            x = stack.pop()
                            on.discard(x)
                            c.add(x)
                            if x == v:
                                break
                        comps.append(c)
        where = {i: n for n, c in enumerate(comps) for i in c}
        fed = {where[u] for v in left for u in succ[v] if u not in done and where[u] != where[v]}
        free = [c for n, c in enumerate(comps) if n not in fed and len(c) > 1]
        return min(free, key=lambda c: min(by_id[i].key for i in c))

    # ---------- lots (6.4) ----------

    @staticmethod
    def _cut(lots: list[Lot], parts: list[int]) -> list[Lot]:
        got = []
        for lot, x in zip(lots, parts, strict=True):
            if x:
                lot.amount -= x
                got.append(Lot(lot.src, x))
        return got

    def take(self, acc: str, amount: int) -> list[Lot]:
        """Take `amount` from an account by the method in force. What is missing is unresolved."""
        left = amount
        got: list[Lot] = []
        for kept in (False, True) if self.rings else (False,):   # money kept for a ring's payout goes last
            left = self._take_from([x for x in self.lots[acc] if self._kept(x) == kept], left, got)
        self.lots[acc] = [x for x in self.lots[acc] if x.amount]
        if left:                                 # paid before the money is known to have arrived
            got.append(Lot(Src(f"short:{acc}", "unresolved"), left))
            self.debt[acc] += left
        return got

    def _kept(self, lot: Lot) -> bool:
        tag = self.rings.tag.get(lot.src.id) if self.rings else None
        return tag is not None and tag not in self.released

    def _take_from(self, lots: list[Lot], left: int, got: list[Lot]) -> int:

        def in_order(chosen: list[Lot], n: int) -> int:
            parts = []
            for x in chosen:
                y = min(n, x.amount)
                parts.append(y)
                n -= y
            got.extend(self._cut(chosen, parts))
            return n

        if self.method == "fifo":
            left = in_order(lots, left)
        else:
            if self.method == "operator_net_first":
                left = in_order([x for x in lots if x.src.kind == "operator"], left)
            rest = [x for x in lots if x.amount]
            total = min(left, sum(x.amount for x in rest))
            got += self._cut(rest, apportion(total, [x.amount for x in rest]))
            left -= total
        return left

    # ---------- step 2: same_ring_period (section 7) ----------

    def take_ring(self, acc: str, amount: int, ring: str, period: int) -> tuple[list[Lot], list[Lot]]:
        """(lots of the ring's own period, the rest by the method in force). Ring money that sits in another
        inside account is swapped for money from here, as for refunds: no balance changes."""
        plan = self.rings
        own: list[Lot] = []
        away: list[tuple[str, int]] = []
        first = (ring, plan.first[ring])
        pools = [((ring, period), amount)]
        if first != (ring, period) and ring in plan.operator:
            pools.append((first, plan.credit.get((ring, period), 0) - self.pot_used[(ring, period)]))
        for tag, limit in pools:
            spots = [(a, x) for a in [acc, *sorted(set(self.lots) - {acc})] for x in self.lots[a] if plan.tag.get(x.src.id) == tag]
            n = min(limit, amount - sum(x.amount for x in own), sum(x.amount for _, x in spots))
            for (a, x), y in zip(spots, apportion(n, [x.amount for _, x in spots]), strict=True):
                if y:
                    x.amount -= y
                    own.append(Lot(x.src, y))
                    if a != acc:
                        away.append((a, y))
            if tag != (ring, period):
                self.pot_used[(ring, period)] += n
        for a in self.lots:
            self.lots[a] = [x for x in self.lots[a] if x.amount]
        rest = self.take(acc, amount - sum(x.amount for x in own) + sum(y for _, y in away))
        for a, y in away:
            self.lots[a] += self._split(rest, y)
        self.waiting[(ring, period)] -= 1
        if not any(n for (r, _), n in self.waiting.items() if r == ring):
            self.released |= {t for t in plan.tag.values() if t[0] == ring}
        elif not self.waiting[(ring, period)] and not ((ring, period) == first and ring in plan.operator):
            self.released.add((ring, period))
        return own, [x for x in rest if x.amount]

    def put(self, acc: str, lots: list[Lot]) -> None:
        for x in lots:
            if self.debt[acc]:                   # an earlier shortfall is covered first
                y = min(self.debt[acc], x.amount)
                self.debt[acc] -= y
                self.covered[x.src.id] += y
                x = Lot(x.src, x.amount - y)
            if x.amount:
                last = self.lots[acc][-1] if self.lots[acc] else None
                if last and last.src == x.src:
                    last.amount += x.amount
                else:
                    self.lots[acc].append(Lot(x.src, x.amount))

    # ---------- labels of incoming money (6.3) ----------

    def incoming(self, p: Posting) -> list[Lot]:
        w, net = self.w, self.net
        t = w.transfers.get(p.transfer)

        def one(kind: str, unit: str | None, amount: int) -> Lot:
            return Lot(Src(p.transfer, kind, unit), amount)

        if t is None or p.transfer in w.unbalanced or p.transfer in w.broken_legs:
            return [one("unresolved", None, p.amount)]
        c = w.chain_of.get(p.transfer)
        frm = c.frm if c else t.frm
        if net.tier.get(frm) == "core":          # a member's account that is out of scope
            return [one("unresolved", None, p.amount)]
        unit = net.unit(frm)
        if net.in_broad(frm):
            return [one("unverified_source", unit, p.amount)]
        rail = w.transfers[c.legs[0]].rail if c else t.rail
        inst = w.transfers[c.legs[0]].from_institution if c else t.from_institution
        if rail in CASH_RAILS:
            return [one("unverified_source", unit, p.amount)]
        circ = min(p.amount, net.circulating.get(p.transfer, 0))
        rest = p.amount - circ
        out = [one("unverified_source", unit, circ)] if circ else []
        if rest and is_operator_source(net, frm, t.at) and self._held_by_core(p.account):
            op = min(rest, self.k_left)
            if self.window_end is None or p.value_date <= self.window_end:
                self.k_left -= op
            else:
                op = 0
            if op:
                out.append(one("operator", unit, op))
            if rest - op:
                out.append(one("unverified_source", unit, rest - op))
        elif rest:
            known = frm in w.accounts or inst in net.p.network_institutions
            out.append(one("in_network" if known else "unverified_source", unit, rest))
        return out

    def _held_by_core(self, acc: str) -> bool:
        return self.w.holder(acc) in self.net.unit_parties(self.net.cluster.id)

    # ---------- run ----------

    def run(self) -> Result:
        self.covered: dict[str, int] = defaultdict(int)
        order = self.ops()
        firsts: set[str] = set()
        for op in order:
            p = op.posting
            acc = p.account
            if acc not in firsts:
                firsts.add(acc)
                before = p.balance_after - p.amount if p.direction == "credit" else p.balance_after + p.amount
                if before > 0:
                    s = Src(f"opening:{acc}", "opening_balance")
                    self.lots[acc].append(Lot(s, before))
                    self.sources[s.id] += before
            (self._credit if p.direction == "credit" else self._debit)(op)
        for pay in self.payments.values():
            pay.order_ambiguous = (pay.account, pay.date) in self.ambiguous_days
        return Result(self.method, self.payments, self.lots, self.k, self.frozen, dict(self.sources))

    def _is_frozen(self, p: Posting) -> bool:
        return p.account in self.frozen and p.seq > self.frozen[p.account]

    def _credit(self, op: Op) -> None:
        p = op.posting
        if op.internal:
            lots = self.transit.pop(op.pair, None)
            if lots is None:                     # a broken cycle put it before its debit
                self.sources[p.transfer] += p.amount
                lots = [Lot(Src(p.transfer, "unresolved"), p.amount)]
            self.put(p.account, lots)
            return
        orig = self.w.reversal_of.get(p.transfer)
        if orig in self.payments:                # a payment came back: its lots return untouched
            pay = self.payments[orig]
            parts = apportion(min(p.amount, pay.amount), [e.amount - e.returned for e in pay.edges])
            back = []
            for e, x in zip(pay.edges, parts, strict=True):
                e.returned += x
                if x:
                    back.append(Lot(e.src, x))
            if p.amount > pay.amount:
                self.sources[p.transfer] += p.amount - pay.amount
                back.append(Lot(Src(p.transfer, "unresolved"), p.amount - pay.amount))
            self.put(p.account, back)
            return
        lots = self.incoming(p)
        self.sources[p.transfer] += p.amount
        self.put(p.account, lots)

    def _debit(self, op: Op) -> None:
        p, w = op.posting, self.w
        t = w.transfers.get(p.transfer)
        own: list[Lot] = []
        orig = w.reversal_of.get(p.transfer)
        if orig and orig in self.sources and not self._is_frozen(p):
            self._refund(p, orig)
            return
        if self._is_frozen(p):
            lots = [Lot(Src(f"frozen:{p.account}", "unresolved"), p.amount)]
            self.sources[f"frozen:{p.account}"] += p.amount
        elif self.rings and p.transfer in self.rings.payouts:
            own, lots = self.take_ring(p.account, p.amount, *self.rings.payouts[p.transfer])
        else:
            lots = self.take(p.account, p.amount)
        c = w.chain_of.get(p.transfer)
        if c and c.amount < p.amount:            # the hop kept a fee
            lots, own = [*own, *lots], []
            parts = apportion(c.amount, [x.amount for x in lots])
            fee = [Lot(x.src, x.amount - y) for x, y in zip(lots, parts, strict=True) if x.amount - y]
            self._pay(p, None, None, fee, fee_=True)
            lots = [Lot(x.src, y) for x, y in zip(lots, parts, strict=True) if y]
        if op.internal:
            self.transit[op.pair] = lots
            return
        if t is None or p.transfer in w.unbalanced:
            self._pay(p, None, None, lots, fee_=True)   # not a payment anyone may ask about yet
            return
        to = None if p.transfer in w.broken_legs else (c.to if c else t.to)
        self._pay(p, self.net.unit(to), to, lots, own=own)

    def _pay(self, p: Posting, unit: str | None, to: str | None, lots: list[Lot], fee_: bool = False,
             own: list[Lot] | None = None) -> None:
        t = self.w.transfers.get(p.transfer)
        pid = p.transfer + ("#fee" if fee_ else "")
        own = own or []
        amount = sum(x.amount for x in [*own, *lots])
        self.payments[pid] = Payment(pid, p.account, unit, to, amount, t.at if t else 0, p.value_date,
                                     [*(Edge(x.src, x.amount, ring=True) for x in own), *(Edge(x.src, x.amount) for x in lots)], fee=fee_)

    # ---------- refunds of incoming money (6.5) ----------

    def _refund(self, p: Posting, t: str) -> None:
        acc, r = p.account, p.amount
        refund = Payment(p.transfer, acc, None, None, r, self.w.transfers[p.transfer].at, p.value_date, [], refund_of=t)
        refund.unit = next((e.src.unit for e in self._lots_of(acc, t)), None)
        self.payments[p.transfer] = refund
        need = r

        def grab(a: str, n: int) -> list[tuple[int, Lot]]:
            """Take up to n of t's lots at account a; returns (position, piece)."""
            got = []
            for i, x in enumerate(self.lots[a]):
                if x.src.id == t and n:
                    y = min(n, x.amount)
                    x.amount -= y
                    n -= y
                    got.append((i, Lot(x.src, y)))
            return got

        here = grab(acc, need)                                       # 1. what is left of t right here
        need -= sum(x.amount for _, x in here)
        refund.edges += [Edge(x.src, x.amount, specific=True) for _, x in here]
        self.lots[acc] = [x for x in self.lots[acc] if x.amount]
        if not need:
            return
        d = self.take(acc, need)                                     # 2. the missing part, by the method in force
        for a in sorted(self.lots):                                  # 3. what is left of t elsewhere inside: swap
            if not need or a == acc:
                continue
            got = grab(a, need)
            for i, piece in reversed(got):
                swap = self._split(d, piece.amount)
                self.lots[a][i + 1:i + 1] = swap
            for _, piece in got:
                refund.edges.append(Edge(piece.src, piece.amount, specific=True))
                need -= piece.amount
            self.lots[a] = [x for x in self.lots[a] if x.amount]
        if not need:
            return
        spent = [(pay, e) for pay in self.payments.values() if pay is not refund                # 4. the part already spent
                 for e in pay.edges if e.src.id == t and not e.specific and e.amount - e.returned > 0]
        moved = min(need, sum(e.amount - e.returned for _, e in spent))
        cut = apportion(moved, [e.amount - e.returned for _, e in spent])
        kinds = [e.src for _, e in spent]
        want = list(cut)
        for piece in self._split(d, moved):
            parts = apportion(piece.amount, want)
            for n, x in enumerate(parts):
                if x:
                    want[n] -= x
                    spent[n][0].edges.append(Edge(piece.src, x, reassigned=True))
        for (pay, e), x, src in zip(spent, cut, kinds, strict=True):
            e.amount -= x
            if x:
                refund.edges.append(Edge(src, x, specific=True))
            pay.edges = [y for y in pay.edges if y.amount]
        need -= moved
        refund.edges += [Edge(x.src, x.amount) for x in d if x.amount]   # t was never seen whole (frozen, shortfall)

    def _lots_of(self, acc: str, t: str) -> list[Lot]:
        return [x for x in self.lots[acc] if x.src.id == t]

    @staticmethod
    def _split(d: list[Lot], n: int) -> list[Lot]:
        """Cut n off the front of d."""
        got = []
        for x in d:
            y = min(n, x.amount)
            if y:
                x.amount -= y
                n -= y
                got.append(Lot(x.src, y))
        return got


# ---------- operator capital K (6.3) ----------

def is_operator_source(net: Network, frm: str, at: int) -> bool:
    w = net.w
    party = w.holder(frm)
    if party is None or w.parties.get(party, {}).get("party_kind") != "organization":
        return False
    return w.verified_at(party, at) is not None and not net.linked_to_cluster(net.unit(frm))


def operator_capital(net: Network, inside: set[str], window_end: date | None) -> int:
    w = net.w
    k = 0
    core_parties = net.unit_parties(net.cluster.id)
    for f in w.flows:
        if window_end is not None and f.date > window_end:
            continue
        if (f.to in inside and f.frm not in inside and f.frm is not None and f.rail not in CASH_RAILS and not net.in_broad(f.frm)
                and is_operator_source(net, f.frm, f.at) and w.holder(f.to) in core_parties):
            k += f.amount - net.circulating.get(f.in_id or "", 0)
    positions = net.positions_at(window_end)     # both legs of circulating money are off, and nothing after the window
    depositors: set[str] = set()
    for f in w.flows:
        if f.frm not in inside or f.to in inside or (window_end is not None and f.date > window_end):
            continue
        if f.to is None or net.tier.get(f.to) == "extended":
            k -= f.amount
            continue
        if net.tier.get(f.to) == "core":         # inside the cluster, only out of scope
            continue
        party = w.holder(f.to)
        unit = net.unit(f.to)
        if party and not net.linked_to_cluster(unit):
            v = w.verified_at(party, f.at)
            if v and (w.parties[party]["party_kind"] == "organization" or "activity_kind" in v["verified_fields"]):
                continue
        pos = positions.get(unit)
        if pos and pos["depositor"]:
            depositors.add(unit)
        else:
            k -= f.amount
    for unit in depositors:
        k -= max(0, positions[unit]["net"])
    return max(0, k)


# ---------- public ----------

def projection_key(net: Network, method: str, members: str, window: tuple[date | None, date | None], pack: str | None = None,
                   finding_version: int | None = None) -> str:
    """6.7. Same key, same edges."""
    return content_hash({
        "at_ledger_offset": net.w.offset, "cluster": f"{net.cluster.id}@{net.cluster.version}", "members": members,
        "scope": sorted(net.scope) if net.scope is not None else None,
        "window": [d.isoformat() if d else None for d in window], "allocation_method": method, "algo_version": ALGO_VERSION,
        "allocation_policy_hash": net.p.allocation_policy_hash(), "pack": pack, "finding_projection_version": finding_version})


def edge_id(key: str, payment: str, source: str, kind: str, method: str = "", reassigned: bool = False) -> str:
    """6.7 says hash(key, payment, source). One source can fund a payment in several rows, so what tells the rows apart is in too."""
    return content_hash([key, payment, source, kind, method, reassigned])


def funded_by(net: Network, method: str, *, members: str = "core", window: tuple[date | None, date | None] = (None, None),
              k_override: int | None = None, rings: Plan | None = None, pack: str | None = None,
              finding_version: int | None = None) -> Result:
    if method not in METHODS:
        raise ValueError(method)
    res = _Engine(net, method, members, window[1], k_override, 0, rings).run()
    if any(p.order_ambiguous for p in res.payments.values()):    # 6.2.4: both ways of breaking the loop must agree
        other = _Engine(net, method, members, window[1], k_override, 1, rings).run()
        for i, p in res.payments.items():
            if p.order_ambiguous and [(r["source"], r["source_kind"], r["amount"]) for r in p.rows()] != \
                    [(r["source"], r["source_kind"], r["amount"]) for r in other.payments[i].rows()]:
                p.edges = [Edge(Src(f"order:{i}", "unresolved"), p.amount)]
    res.key = projection_key(net, method, members, window, pack, finding_version)
    return res


def all_methods(net: Network, **kw) -> dict[str, Result]:
    return {m: funded_by(net, m, **kw) for m in METHODS}


def funded_share(payments, predicate) -> tuple[Fraction, Fraction]:
    """Share of these payments funded by sources that satisfy `predicate`, as (low, high): money nobody
    can name counts as not matching in the low end and as matching in the high end (6.6)."""
    total = yes = maybe = 0
    for p in payments:
        for e in p.edges:
            total += e.amount
            if e.src.kind in BOTH_ENDS:
                maybe += e.amount
            elif predicate(e, p):
                yes += e.amount
    if not total:
        return Fraction(0), Fraction(0)
    return Fraction(yes, total), Fraction(yes + maybe, total)


def judge(results: dict[str, Result], select, predicate, test) -> str:
    """met when every method and both ends satisfy `test`; failed when none does; else not_evaluable."""
    seen = []
    for r in results.values():
        lo, hi = funded_share(select(r), predicate)
        seen += [test(lo), test(hi)]
    return "met" if all(seen) else "not_evaluable" if any(seen) else "failed"

