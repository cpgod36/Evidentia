"""Code of the Ponzi pack: the cluster period (part 6, 4.1) and the ring builder (4.4).

Pack code: it imports only plain computing modules and the core's pack API, and reads the cluster only through
the View it is given (6.G8). Every figure of a ring (cross, imbalance, deficit, coverage, legs) is the core's.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from fractions import Fraction
from itertools import pairwise
from statistics import median

from evidentia.packapi import Money, RingDraft, View

# 4.4 constants; part 6 section 9 lists them as spec numbers to calibrate on tuning seeds
LEVEL_LOW, LEVEL_HIGH = Fraction(62, 100), Fraction(16, 10)      # step 1: a payment belongs to a stream
REGULAR = Fraction(7, 10)                                          # step 2
SAME_RING = Fraction(13, 10)                                       # step 3
MIN_STREAMS = 4                                                    # step 3
SWAP = Fraction(25, 100)                                           # step 5
WIN = 2                                                            # a payout of ≥ 2 levels is a win
PAID_OUT = Fraction(6, 10)                                         # step 7
EPOCH = date(1970, 1, 5)


def period_of(d: date, days: int) -> int:
    return (d - EPOCH).days // days


# ---------- 4.1 the cluster period ----------

def cluster_period(view: View) -> int:
    """Median gap between consecutive paying days, over units paying on two days or more: ≥ 20 days is a 30-day
    period, ≥ 10 a 14-day period, else (or with under 10 such units) 7."""
    days: dict[str, set[date]] = defaultdict(set)
    for m in view.money():
        if m.way == "in":
            days[m.unit].add(m.date)
    gaps = []
    units = 0
    for ds in days.values():
        s = sorted(ds)
        if len(s) >= 2:
            units += 1
            gaps += [(b - a).days for a, b in pairwise(s)]
    if units < 10:
        return 7
    g = median(gaps)
    return 30 if g >= 20 else 14 if g >= 10 else 7


# ---------- 4.4 reconstruct_rosca ----------

@dataclass
class Stream:
    unit: str
    level: int
    pays: dict[int, list[Money]] = field(default_factory=lambda: defaultdict(list))
    wins: set[int] = field(default_factory=set)

    def periods(self) -> list[int]:
        return sorted(set(self.pays) | self.wins)

    @property
    def first(self) -> int:
        return min(self.pays)

    @property
    def last(self) -> int:
        return self.periods()[-1]

    def regular(self) -> bool:
        """Step 2: paid in ≥ 70% of the periods from its first payment to its last, and in two or more. A period
        the unit wins counts as paid; a win after the last payment (a leg that quit, then took its turn) does not
        stretch the span."""
        first, last = min(self.pays), max(self.pays)
        ps = [k for k in self.periods() if first <= k <= last]
        return len(ps) >= 2 and len(ps) >= REGULAR * (last - first + 1)

    def ids(self) -> set[str]:
        return {m.id for ms in self.pays.values() for m in ms}


def _fits(amount: int, level: int) -> bool:
    return LEVEL_LOW * level <= amount <= LEVEL_HIGH * level


def streams(money: list[Money], days: int) -> list[Stream]:
    """Step 1: each unit's payments split by level. Two payments at one level in one period are two legs."""
    out: list[Stream] = []
    by_unit: dict[str, list[Stream]] = defaultdict(list)
    for m in sorted((m for m in money if m.way == "in"), key=lambda m: (m.at, m.id)):
        k = period_of(m.date, days)
        s = next((s for s in by_unit[m.unit] if _fits(m.amount, s.level) and k not in s.pays), None)
        if s is None:
            s = Stream(m.unit, m.amount)
            by_unit[m.unit].append(s)
            out.append(s)
        s.pays[k].append(m)
    return out


def _wins_of(money: list[Money], days: int) -> dict[str, list[Money]]:
    out: dict[str, list[Money]] = defaultdict(list)
    for m in sorted((m for m in money if m.way == "out"), key=lambda m: (m.at, m.id)):
        out[m.unit].append(m)
    return out


@dataclass
class Group:
    start: int
    level: int
    members: list[Stream]

    def last(self) -> int:
        return max(s.last for s in self.members)


def _mark_wins(ss: list[Stream], wins: dict[str, list[Money]], days: int) -> None:
    for s in ss:
        for m in wins.get(s.unit, []):
            if m.amount >= WIN * s.level:
                s.wins.add(period_of(m.date, days))


def _group(ss: list[Stream]) -> list[Group]:
    """Step 3: streams that start in the same period, levels within 1.3×, are one ring when four or more."""
    by_start: dict[int, list[Stream]] = defaultdict(list)
    for s in ss:
        by_start[s.first].append(s)
    out = []
    for k in sorted(by_start):
        row = sorted(by_start[k], key=lambda s: (s.level, s.unit))
        cur: list[Stream] = []
        for s in row + [None]:
            if s is not None and (not cur or s.level <= SAME_RING * cur[0].level):
                cur.append(s)
                continue
            if len(cur) >= MIN_STREAMS:
                out.append(Group(k, int(median(x.level for x in cur)), cur))
            cur = [s] if s is not None else []
    return out


def _near(level: int, ring_level: int) -> bool:
    return abs(level - ring_level) <= SWAP * ring_level


def _late_legs(groups: list[Group], rest: list[Stream], wins: dict[str, list[Money]], days: int) -> None:
    """Step 4, the first-period winner who did not pay in the first period; step 5, legs that start later at the
    ring's level: a replacement when a leg stopped just before, an added leg otherwise. The core's books tell the
    two apart (10.Q1); here they only join the ring."""
    for s in sorted(rest, key=lambda s: (s.first, s.unit, s.level)):
        for g in sorted(groups, key=lambda g: (g.start, g.level)):
            if not _near(s.level, g.level) or not g.start < s.first <= g.last():
                continue
            first_win = s.first == g.start + 1 and any(
                period_of(m.date, days) == g.start and m.amount >= WIN * s.level for m in wins.get(s.unit, []))
            if first_win or s.first > g.start:
                g.members.append(s)
                break


def _assign(groups: list[Group], wins: dict[str, list[Money]], days: int, flip: bool) -> tuple[dict, bool]:
    """Step 6: a payout of ≥ 2 levels to a leg goes to the ring where that leg still has a turn, the amount
    nearest to what the ring has not yet paid out in that period. Each leg wins once. Returns the payouts per
    group and whether some payout had two equally near rings (`flip` takes the other one)."""
    paid: dict[tuple[int, int], int] = defaultdict(int)
    for gi, g in enumerate(groups):
        for s in g.members:
            for k, ms in s.pays.items():
                paid[(gi, k)] += sum(m.amount for m in ms)
    turns: dict[tuple[int, str], int] = defaultdict(int)
    for gi, g in enumerate(groups):
        for s in g.members:
            turns[(gi, s.unit)] += 1
    out: dict[int, list[Money]] = defaultdict(list)
    tie = False
    for unit in sorted(wins):
        for m in wins[unit]:
            k = period_of(m.date, days)
            cands = []
            for gi, g in enumerate(groups):
                if turns[(gi, unit)] <= 0 or not g.start <= k <= g.last():
                    continue
                if m.amount < WIN * min(s.level for s in g.members if s.unit == unit):
                    continue
                left = paid[(gi, k)] - sum(x.amount for x in out[gi] if period_of(x.date, days) == k)
                cands.append((abs(m.amount - left), gi))
            if not cands:
                continue
            cands.sort()
            pick = cands[0][1]
            if len(cands) > 1 and cands[0][0] == cands[1][0]:
                tie = True
                if flip:
                    pick = cands[1][1]
            turns[(pick, unit)] -= 1
            out[pick].append(m)
    return out, tie


def _is_ring(g: Group, won: list[Money], days: int) -> bool:
    """Step 7: payouts in ≥ 60% of the periods, the first one aside; otherwise steady buyers look like a ring."""
    ks = sorted({k for s in g.members for k in s.pays} | {period_of(m.date, days) for m in won})
    with_win = {period_of(m.date, days) for m in won}
    return len(ks) >= 2 and sum(1 for k in ks[1:] if k in with_win) >= PAID_OUT * (len(ks) - 1)


def _merged(g: Group, won: list[Money], days: int) -> int:
    """Two rings with the same start and level cannot be told apart: merged_rings is the median number of
    payouts per period."""
    per = defaultdict(int)
    for m in won:
        per[period_of(m.date, days)] += 1
    ks = sorted({k for s in g.members for k in s.pays})[1:]
    return max(1, int(median([per.get(k, 0) for k in ks]))) if ks else 1


def _drafts(groups: list[Group], won: dict[int, list[Money]], days: int) -> list[RingDraft]:
    out = []
    for gi, g in enumerate(groups):
        if not _is_ring(g, won[gi], days):
            continue
        ids = frozenset(set().union(*(s.ids() for s in g.members)) | {m.id for m in won[gi]})
        out.append(RingDraft(f"ring:{g.start}:{g.level}", g.start, days, g.level, ids, _merged(g, won[gi], days)))
    return out


def reconstruct_rosca(view: View, days: int | None = None) -> dict:
    """4.4. Returns the readings (one, or two when a payout has two equally near rings), the gate on the worse
    reading, and one `rotating_group` finding per ring with its figures and the money no ring explains."""
    days = days or cluster_period(view)
    money = view.money()
    wins = _wins_of(money, days)
    ss = streams(money, days)
    _mark_wins(ss, wins, days)
    keep = [s for s in ss if s.regular()]
    groups = _group(keep)
    grouped = {id(s) for g in groups for s in g.members}
    _late_legs(groups, [s for s in ss if id(s) not in grouped], wins, days)
    won, tie = _assign(groups, wins, days, flip=False)
    readings = [_drafts(groups, won, days)]
    if tie:
        alt, _ = _assign(groups, wins, days, flip=True)
        readings.append(_drafts(groups, alt, days))
    gate = view.ring_gate(readings)
    books = view.ring_books(readings[0])
    explained = set().union(*(r.transfers for r in readings[0])) if readings[0] else set()
    unmatched = sum(m.amount for m in money if m.id not in explained)
    findings = [{"kind": "rotating_group", "component_refs": sorted(r.transfers), "attributes": {
        "start_period": r.start, "period_days": r.period_days, "leg_amount": r.leg_amount,
        "legs": books[r.id]["legs"], "merged_rings": r.merged, "operator_legs": books[r.id]["operator_legs"],
        "replaced_legs": books[r.id]["replaced_legs"], "added_legs": books[r.id]["added_legs"],
        "cross_upper": gate["cross"], "imbalance": gate["imbalance"], "deficit": gate["deficit"],
        "coverage": gate["coverage"], "unmatched_amount": unmatched, "ambiguous": len(readings) > 1}}
        for r in readings[0]]
    return {"period_days": days, "readings": readings, "gate": gate, "findings": findings}
