"""same_ring_period: rings, their gate, and which payout goes with which contributions (part 2, section 7).

A finding only says how transfers pair up. Every number here is worked out again from the flows.
Building the rings themselves (reconstruct_rosca) belongs to part 6.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from fractions import Fraction
from statistics import median

from .funded_by import operator_capital
from .network import Network
from .world import Flow, period_of


@dataclass(frozen=True)
class Ring:
    id: str
    start: int                                   # first period, on the ring's own grid
    period_days: int
    leg_amount: int
    transfers: frozenset[str]                    # contributions and payouts
    merged: int = 1                              # rings that could not be told apart

    @classmethod
    def of_finding(cls, p: dict) -> Ring:
        a = p["attributes"]
        return cls(p["finding_id"], int(a["start_period"]), int(a["period_days"]), int(a["leg_amount"]),
                   frozenset(p["component_refs"]), int(a.get("merged_rings", 1)))


def _lists():
    return defaultdict(list)


@dataclass
class Book:
    """One ring as the flows show it."""
    ring: Ring
    paid: dict[int, list[tuple[str, Flow]]] = field(default_factory=_lists)   # period -> contributions
    won: dict[int, list[tuple[str, Flow]]] = field(default_factory=_lists)    # period -> payouts
    added: int = 0
    replaced: int = 0
    credit: dict[int, Fraction] = field(default_factory=dict)                 # operator's own legs (7.2)

    @property
    def units(self) -> set[str]:
        return {u for rows in self.paid.values() for u, _ in rows}

    @property
    def periods(self) -> list[int]:
        return sorted(k for k in set(self.paid) | set(self.won) if self.paid.get(k) or self.won.get(k))

    @property
    def operator_legs(self) -> int:
        ks = self.periods
        return max(0, self.ring.merged - len(self.won.get(ks[0], []))) if ks else 0

    def is_ring(self) -> bool:
        """Part 6, 4.4 step 7: payouts in at least 60% of the periods, the first one aside."""
        ks = self.periods
        return len(ks) >= 2 and 10 * sum(1 for k in ks if self.won.get(k)) >= 6 * (len(ks) - 1)


@dataclass
class Figures:
    cross: Fraction = Fraction(0)
    imbalance: Fraction = Fraction(0)
    deficit: Fraction = Fraction(0)
    coverage: Fraction = Fraction(0)
    added_legs: int = 0
    why_off: list[str] = field(default_factory=list)

    @property
    def on(self) -> bool:
        return not self.why_off


@dataclass
class Gate:
    on: bool
    transient: bool                              # meets every line now, did not a period ago (10.Q2)
    now: Figures
    before: Figures


def _ends(net: Network) -> list[tuple[Flow, str, str]]:
    """(flow, direction, unit) for money between the cluster and an identified counterparty, oldest first."""
    rows = [(f, "in", net.unit(f.frm)) for f in net.paid_in] + [(f, "out", net.unit(f.to)) for f in net.paid_out]
    return sorted((x for x in rows if x[2] is not None), key=lambda x: (x[0].at, x[1], x[0].in_id or "", x[0].out_id or ""))


def _id(f: Flow) -> str:
    return f.in_id or f.out_id


def books(net: Network, rings: list[Ring], cutoff: date | None = None) -> list[Book]:
    """Every ring's book. A transfer goes to at most one ring; each leg wins once."""
    out = [Book(r) for r in sorted(rings, key=lambda r: (r.start, r.id))]
    owner: dict[str, Book] = {}
    for b in out:
        for t in b.ring.transfers:
            owner.setdefault(t, b)
    wins: dict[str, list[tuple[int, str, Flow]]] = defaultdict(list)
    for f, way, u in _ends(net):
        if cutoff is not None and f.date > cutoff:
            continue
        b = owner.get(f.in_id or "") or owner.get(f.out_id or "")
        if b is None:
            continue
        k = period_of(f.date, b.ring.period_days)
        if k < b.ring.start:
            continue
        if way == "in":
            b.paid[k].append((u, f))
        else:
            wins[b.ring.id].append((k, u, f))
    for b in out:
        turns: dict[str, int] = defaultdict(int)
        for rows in b.paid.values():
            n: dict[str, int] = defaultdict(int)
            for u, _ in rows:
                n[u] += 1
            for u, x in n.items():
                turns[u] = max(turns[u], x)
        for k, u, f in wins[b.ring.id]:
            if turns[u] > 0:
                turns[u] -= 1
                b.won[k].append((u, f))
        _legs(b)
        _credit(b)
    return out


def _legs(b: Book) -> None:
    """Legs added after the first period, and legs that changed hands."""
    ks = b.periods
    if not ks:
        return
    k0, last = ks[0], ks[-1]
    cnt: dict[str, dict[int, int]] = defaultdict(lambda: defaultdict(int))
    amount: dict[str, int] = {}
    for k, rows in sorted(b.paid.items()):
        for u, f in rows:
            cnt[u][k] += 1
            amount[u] = f.amount                                   # its latest contribution
    won: dict[str, dict[int, int]] = defaultdict(lambda: defaultdict(int))
    for k, rows in b.won.items():
        for u, _ in rows:
            won[u][k] += 1
    legs: dict[str, list[int]] = {}                                # unit -> first period of each of its legs
    for u in cnt:
        n = cnt[u][k0]
        if won[u][k0]:                                             # who wins a period does not pay in it
            n = max(n, min(cnt[u][k0 + 1], n + won[u][k0]))
        legs[u] = [k0] * n
    used: dict[str, int] = defaultdict(int)

    def stopped(v: str, k: int) -> int:
        """Legs of v that were alive in k - 1 and never again. Winning counts as alive (10.Q1)."""
        had = min(cnt[v][k - 1] + won[v][k - 1], sum(1 for s in legs[v] if s < k))
        return had - max(cnt[v][j] + won[v][j] for j in range(k, last + 1)) - used[v]

    for k in range(k0 + 1, last + 1):
        for u in sorted(cnt):
            total = sum(x for j, x in cnt[u].items() if j <= k)
            while cnt[u][k] and total > sum(k - s + 1 for s in legs[u]):   # paying late is not a new leg
                legs[u].append(k)
                old = next((v for v in sorted(cnt) if v != u and 4 * abs(amount[v] - amount[u]) <= b.ring.leg_amount
                            and stopped(v, k) > 0), None)
                if old is None:
                    b.added += 1
                else:
                    used[old] += 1
                    b.replaced += 1


def _credit(b: Book) -> None:
    """7.2: the operator's own legs, paid out of the first pot, until it runs out."""
    n = b.operator_legs
    ks = b.periods
    if not n:
        return
    pot = Fraction(max(0, _sum(b.paid.get(ks[0])) - _sum(b.won.get(ks[0]))))
    for k in ks[1:]:
        share = median(f.amount for _, f in b.paid[k]) if b.paid.get(k) else 0
        x = min(Fraction(share) * n, pot)
        pot -= x
        b.credit[k] = x


def _sum(rows) -> int:
    return sum(f.amount for _, f in rows or ())


def _fee(b: Book, cap: Fraction) -> Fraction:
    fees = []
    for k in b.periods:
        c = _sum(b.paid.get(k)) + b.credit.get(k, Fraction(0))
        if c and not (b.operator_legs and k == b.periods[0]):
            fees.append((c - _sum(b.won.get(k))) / Fraction(c))
    return min(cap, max(Fraction(0), median(fees))) if fees else Fraction(0)


def measure(net: Network, rings: list[Ring], cutoff: date) -> Figures:
    p = net.p
    fig = Figures()
    bs = [b for b in books(net, rings, cutoff) if b.periods]
    if not bs:
        fig.why_off.append("no_rings")
        return fig
    zero = Fraction(0)
    short = imb = paid = won = surplus = zero
    matched: set[str] = set()
    for b in bs:
        fee = _fee(b, Fraction(p.ring_fee_max_pct, 100))
        for k in b.periods:
            c = _sum(b.paid.get(k)) + b.credit.get(k, zero)
            out = Fraction(_sum(b.won.get(k)))
            if b.operator_legs and k == b.periods[0]:              # the first pot counts as paid to the operator
                out = max(out, c * (1 - fee))
            paid += c
            won += out
            short += max(zero, out - c)
            imb += abs(c - out - fee * c)
            surplus += c - out
            pots = [f.amount for _, f in b.won.get(k, [])]
            if len(pots) > 1:                                      # merged rings (6.Q6)
                short += sum(max(zero, x - Fraction(sum(pots), len(pots))) for x in pots)
            matched |= {_id(f) for rows in (b.paid.get(k, []), b.won.get(k, [])) for _, f in rows}
        fig.added_legs += b.added
    units = set().union(*(b.units for b in bs))
    money = [(f, u) for f, _, u in _ends(net) if f.date <= cutoff]
    total = sum(f.amount for f, u in money if u in units)
    fig.cross = short / won if won else Fraction(1)
    fig.imbalance = imb / paid if paid else Fraction(1)
    fig.deficit = max(zero, -surplus - operator_capital(net, net.inside(), cutoff)) / won if won else Fraction(1)
    fig.coverage = Fraction(sum(f.amount for f, u in money if u in units and _id(f) in matched), total) if total else zero
    fig.why_off = [name for name, bad in (
        ("not_a_ring", not all(b.is_ring() for b in bs)), ("added_legs", fig.added_legs > 0),
        ("cross", fig.cross > Fraction(p.ring_cross_pct, 100)), ("imbalance", fig.imbalance > Fraction(p.ring_balance_pct, 100)),
        ("deficit", fig.deficit > Fraction(p.ring_deficit_pct, 100)),
        ("coverage", fig.coverage < Fraction(p.ring_coverage_min_pct, 100))) if bad]
    return fig


def _worse(a: Figures, b: Figures) -> Figures:
    return Figures(max(a.cross, b.cross), max(a.imbalance, b.imbalance), max(a.deficit, b.deficit), min(a.coverage, b.coverage),
                   max(a.added_legs, b.added_legs), sorted(set(a.why_off) | set(b.why_off)))


def ring_gate(net: Network, readings: list[list[Ring]]) -> Gate:
    """The gate at the ledger's own date. `readings`: equally good ways of pairing; the worse side of each counts.

    Only finished periods are judged, and the date comes from the ledger, so nobody picks the day."""
    days = max((r.period_days for rings in readings for r in rings), default=net.p.period_days)
    k = period_of(net.w.today, days)

    def at(period: int) -> Figures:
        end = date(1970, 1, 5) + timedelta(days=period * days - 1)
        figs = [measure(net, rings, end) for rings in readings] or [Figures(why_off=["no_rings"])]
        worst = figs[0]
        for f in figs[1:]:
            worst = _worse(worst, f)
        return worst

    figs = [at(k - i) for i in range(net.p.ring_gate_periods)]
    on = all(f.on for f in figs)
    return Gate(on, figs[0].on and not on, figs[0], figs[-1])


# ---------- for the allocation (step 2) ----------

@dataclass
class Plan:
    """Which contributions are kept for which payouts."""
    tag: dict[str, tuple[str, int]]                                # contribution -> (ring, period)
    payouts: dict[str, tuple[str, int]]                            # payout -> (ring, period)
    credit: dict[tuple[str, int], int]
    first: dict[str, int]                                          # ring -> first period
    operator: set[str]                                             # rings with a leg of the operator


def plan(net: Network, rings: list[Ring]) -> Plan:
    out = Plan({}, {}, {}, {}, set())
    for b in books(net, rings):
        if not b.periods:
            continue
        k0 = b.periods[0]
        out.first[b.ring.id] = k0
        if b.operator_legs:
            out.operator.add(b.ring.id)
        for k, rows in b.won.items():
            for _, f in rows:
                out.payouts[f.out_id] = (b.ring.id, k)
        for k, rows in b.paid.items():
            if b.won.get(k) or (k == k0 and b.operator_legs):
                for _, f in rows:
                    out.tag[f.in_id] = (b.ring.id, k)
        out.credit |= {(b.ring.id, k): int(x) for k, x in b.credit.items()}
    return out


def attach(net: Network, readings: list[list[Ring]]) -> Gate:
    """Tell the network which units are legs (2.Q13) and judge the gate."""
    net.set_ring_legs(frozenset(u for rings in readings for b in books(net, rings) if b.is_ring() for u in b.units))
    return ring_gate(net, readings)
