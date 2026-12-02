"""Code of the Ponzi pack: the cluster period (part 6, 4.1) and the ring builder (4.4).

Pack code: it imports only plain computing modules and the core's pack API, and reads the cluster only through
the View it is given (6.G8). Every figure of a ring (cross, imbalance, deficit, coverage, legs) is the core's.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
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


# ---------- the pack's predicates (4.2, 4.5) ----------

LAST = 3                       # I8: the last three periods
CUSTOMER_LAG = 4               # 4.5: customer money is money paid four periods ago or earlier
MARGIN_FROM, MARGIN_TO = 8, 4  # 4.5: the margin over periods [-8; -4)
PAYOUT_SPAN = 4                # 4.5: what depositors got in the last four periods
PAID_CV2 = Fraction(1, 16)     # D+: coefficient of variation ≤ 0.25, squared
FIXED_CV2 = Fraction(9, 400)   # I6: ≤ 0.15, squared
LATE_AFTER = 1                 # q3: nobody joins after the second period
TOP = 3                        # I8, q4: at most three accounts
BLIND_RAILS = ("cash", "onchain")


@dataclass(frozen=True)
class Value:
    """A predicate's value, the counts its n_min names, and coverage on its basis (None: not computed here)."""
    value: object
    n: dict
    coverage: Fraction | None = None


def _cv2_ok(xs: list[int], limit: Fraction) -> bool:
    """Coefficient of variation squared ≤ limit, exactly (population variance)."""
    mean = Fraction(sum(xs), len(xs))
    if mean <= 0:
        return False
    var = sum((x - mean) ** 2 for x in xs) / len(xs)
    return var <= limit * mean * mean


def _cov(visible: dict[str, int], blind: int) -> Fraction | None:
    """Part 3 section 4.2: Σ min(seen_i, 5% × A) ÷ (that + blind); the cap applies to visible ends only."""
    a = sum(visible.values()) + blind
    if a <= 0:
        return None
    seen = sum(min(Fraction(v), Fraction(5, 100) * a) for v in visible.values())
    return seen / (seen + blind)


@dataclass
class Book:
    """The cluster's money on its own period grid."""
    days: int
    now: int
    paid: dict[str, dict[int, int]]   # unit -> period -> paid in, the cluster's own money coming back removed
    got: dict[str, dict[int, int]]    # unit -> period -> received
    out: list[Money]
    inflow: dict[int, int]
    first: dict[str, int]             # unit -> period of its first payment

    def periods(self) -> list[int]:
        ks = set(self.inflow) | {self.k(m) for m in self.out}
        return list(range(min(ks), self.now + 1)) if ks else []

    def k(self, m: Money) -> int:
        return period_of(m.date, self.days)

    def last(self, n: int) -> range:
        return range(self.now - n + 1, self.now + 1)


def last_done(view: View, days: int) -> tuple[int, date]:
    """The last finished period and its last day: like the core's gate, the running period is not judged."""
    k = period_of(view.today, days) - 1
    return k, EPOCH + timedelta(days=(k + 1) * days - 1)


def book_of(view: View, days: int) -> Book:
    now, cutoff = last_done(view, days)
    paid: dict[str, dict[int, int]] = defaultdict(lambda: defaultdict(int))
    got: dict[str, dict[int, int]] = defaultdict(lambda: defaultdict(int))
    inflow: dict[int, int] = defaultdict(int)
    first: dict[str, int] = {}
    out = []
    for m in sorted(view.money(cutoff), key=lambda m: (m.at, m.id)):
        k = period_of(m.date, days)
        if m.way == "in":
            x = m.amount - m.circular
            if x > 0:
                paid[m.unit][k] += x
                inflow[k] += x
                first.setdefault(m.unit, k)
        else:
            got[m.unit][k] += m.amount
            out.append(m)
    return Book(days, now, paid, got, out, inflow, first)


def paid_depositors(pos: dict[str, dict], bk: Book) -> set[str]:
    """D+ (4.2): depositors who got back more than they put in, or were paid in three periods or more with a
    coefficient of variation of the amount ≤ 0.25."""
    out = set()
    for u, x in pos.items():
        if not x["depositor"] or not x["received"]:
            continue
        per = [v for v in bk.got.get(u, {}).values() if v]
        if x["received"] > x["paid"] or (len(per) >= 3 and _cv2_ok(per, PAID_CV2)):
            out.add(u)
    return out


def _out_cov(view: View, bk: Book) -> Fraction | None:
    """Coverage of the money out: cash, onchain and unnamed ends are blind."""
    vis: dict[str, int] = defaultdict(int)
    blind = view.blind_out()
    for m in bk.out:
        if m.rail in BLIND_RAILS:
            blind += m.amount
        else:
            vis[m.unit] += m.amount
    return _cov(vis, blind)


def _paid_by_others(view: View, drafts: list[RingDraft], pos: dict, dplus: set[str], cov) -> Value:
    """I1: of the payouts to D+ that no ring period explains, the share funded by depositors other than the
    payee; the interval spans every method, and unnamed money counts at both ends."""
    lows, highs = [], []
    payees: set[str] = set()
    payouts: set[str] = set()
    for rows in view.funding(drafts).values():
        total = yes = maybe = 0
        for p in rows:
            edges = [e for e in p["edges"] if not e["ring"]]
            if p["unit"] not in dplus or not edges:
                continue
            payees.add(p["unit"])
            payouts.add(p["id"])
            for e in edges:
                total += e["amount"]
                if e["blind"]:
                    maybe += e["amount"]
                elif e["unit"] != p["unit"] and pos.get(e["unit"], {}).get("depositor"):
                    yes += e["amount"]
        if total:
            lows.append(Fraction(yes, total))
            highs.append(Fraction(yes + maybe, total))
    value = (min(lows), max(highs)) if lows else None
    return Value(value, {"payees": len(payees), "payouts": len(payouts)}, cov)


def _open_share(bk: Book, legs: set[str], window: int) -> Value:
    """I2: in the latest window, the share of the units paying in that are new. A ring's leg is not new while
    the gate is on (6.Q5), but it still pays in."""
    since = bk.now - window + 1
    paying = {u for u, per in bk.paid.items() if any(k >= since and v for k, v in per.items())}
    new = {u for u in paying if bk.first[u] >= since and u not in legs}
    value = Fraction(len(new), len(paying)) if paying else None
    return Value(value, {"new_units": len(new), "periods_with_new": len({bk.first[u] for u in new}),
                         "age": len(bk.periods())})


def _out_over_new_in(bk: Book) -> Value:
    """I5: per period, money out ÷ money in from the units new that period (periods with no new money left out)."""
    new_in: dict[int, int] = defaultdict(int)
    for u, per in bk.paid.items():
        new_in[bk.first[u]] += per[bk.first[u]]
    out_k: dict[int, int] = defaultdict(int)
    for m in bk.out:
        out_k[bk.k(m)] += m.amount
    pts = [(k, Fraction(out_k[k], new_in[k])) for k in bk.periods() if new_in.get(k)]
    return Value(pts, {"periods": len(pts)})


def _imbalance(view: View, bk: Book, pos: dict, cov) -> Value:
    """I3: Σ over finished periods of |paid in by depositors − paid out to depositors| ÷ Σ paid in by depositors.
    Gross amounts: the money a payer gets back and pays in again counts on both sides, as it moved."""
    dep = {u for u, x in pos.items() if x["depositor"]}
    ins: dict[int, int] = defaultdict(int)
    outs: dict[int, int] = defaultdict(int)
    for m in view.money(last_done(view, bk.days)[1]):
        if m.unit in dep:
            (ins if m.way == "in" else outs)[bk.k(m)] += m.amount
    ks = sorted(set(ins) | set(outs))
    total = sum(ins.values())
    value = Fraction(sum(abs(ins[k] - outs[k]) for k in ks), total) if total else None
    return Value(value, {"periods": len(ks)}, cov)


def _fixed_rate(bk: Book) -> Value:
    """I6: of the payees paid in three periods or more, the share whose amount varies by ≤ 0.15."""
    rows = {u: [v for v in per.values() if v] for u, per in bk.got.items()}
    repeat = [u for u, xs in rows.items() if len(xs) >= 3]
    fixed = [u for u in repeat if _cv2_ok(rows[u], FIXED_CV2)]
    return Value(Fraction(len(fixed), len(repeat)) if repeat else None, {"repeat_payees": len(repeat)})


def _verified_org(view: View, u: str) -> bool:
    p = view.party(u)
    return p["kind"] == "organization" and p["verified"]


def _share_of_in(bk: Book, outs: list[Money]) -> Fraction | None:
    tot = sum(bk.inflow.values())
    return Fraction(sum(m.amount for m in outs), tot) if tot else None


def _drain(view: View, bk: Book, cov) -> tuple[Value, Value]:
    """I8: the mean inflow of the last three periods against the peak period (precondition); and the share of
    the money out in those periods that went to cash, onchain, or the three biggest personal accounts."""
    per = [bk.inflow.get(k, 0) for k in bk.periods()]
    peak = max(per, default=0)
    recent = sum(bk.inflow.get(k, 0) for k in bk.last(LAST))
    vs_peak = Value(Fraction(recent, LAST * peak) if peak else None, {"periods": len(per)})
    outs = [m for m in bk.out if bk.k(m) in bk.last(LAST)]
    total = sum(m.amount for m in outs)
    blind = sum(m.amount for m in outs if m.rail in BLIND_RAILS)
    personal: dict[str, int] = defaultdict(int)
    for m in outs:
        if m.rail not in BLIND_RAILS and view.party(m.unit)["kind"] == "individual":
            personal[m.unit] += m.amount
    top = sum(sorted(personal.values(), reverse=True)[:TOP])
    share = Value(Fraction(blind + top, total) if total else None, {"payouts": len(outs)}, cov)
    return vs_peak, share


def _business(view: View, bk: Book, pos: dict, cov) -> tuple[Value, Value, Value]:
    """4.5, the funding look-alike. g1: a cluster party has a verified activity (coverage: the share of cluster
    parties with one). g2: spend on verified,
    unlinked organisations against customer money. g3: the margin of periods [-8; -4) against what depositors got
    in the last four periods. Customer money is money from units that never got anything back, paid four periods
    ago or earlier, so a new investor not yet due interest is not a customer."""
    parties = view.cluster_parties()
    checked = [p for p in parties if "activity_kind" in view.party(p)["verified_fields"]]
    customers = {u for u in bk.paid if not any(bk.got.get(u, {}).values())}
    supplier = {m.unit for m in bk.out if _verified_org(view, m.unit) and not pos.get(m.unit, {}).get("linked")}
    upto = bk.now - CUSTOMER_LAG
    cmoney = sum(v for u in customers for k, v in bk.paid[u].items() if k <= upto)
    spend = sum(m.amount for m in bk.out if m.unit in supplier and bk.k(m) <= upto)
    s_over_c = Value(Fraction(spend, cmoney) if cmoney else None, {"payees": len({m.unit for m in bk.out})}, cov)
    lo, hi = bk.now - MARGIN_FROM, bk.now - MARGIN_TO
    c_w = sum(v for u in customers for k, v in bk.paid[u].items() if lo <= k < hi)
    in_w = sum(v for k, v in bk.inflow.items() if lo <= k < hi)
    s_w = sum(m.amount for m in bk.out if m.unit in supplier and lo <= bk.k(m) < hi)
    margin = Fraction(c_w) - (Fraction(s_w * c_w, in_w) if in_w else 0)
    to_dep = sum(m.amount for m in bk.out if pos.get(m.unit, {}).get("depositor") and bk.k(m) in bk.last(PAYOUT_SPAN))
    cover = margin / to_dep if to_dep else None
    on_file = Fraction(len(checked), len(parties)) if parties else None
    return (Value(bool(checked), {"parties": len(parties)}, on_file), s_over_c,
            Value(cover, {"payees": len(customers)}, cov))


def _group_fund(view: View, bk: Book, cov) -> tuple[Value, Value, Value]:
    """4.5, the group fund. q2: members linked to another member. q3: members whose first payment comes after
    the second period. q4: money out to at most three verified organisations, or back to a member no larger than
    what that member put in, at the one ratio most members share (a refund pro rata, not interest)."""
    members = sorted(bk.paid)
    tied = [u for u in members if any(v != u and view.linked(u, v) for v in members)]
    ties = Value(Fraction(len(tied), len(members)) if members else None, {"units": len(members)})
    k0 = min(bk.first.values(), default=bk.now)
    late = Value(sum(1 for u in members if bk.first[u] - k0 > LATE_AFTER), {"periods": len(bk.periods())})
    total = sum(m.amount for m in bk.out)
    orgs: dict[str, int] = defaultdict(int)
    for m in bk.out:
        if _verified_org(view, m.unit):
            orgs[m.unit] += m.amount
    back = {u: sum(bk.got.get(u, {}).values()) for u in members}
    ratios: dict[Fraction, list[str]] = defaultdict(list)
    for u in members:
        r = Fraction(back[u], sum(bk.paid[u].values()))
        if 0 < r <= 1:
            ratios[r].append(u)
    pro_rata = max(ratios.items(), key=lambda x: (len(x[1]), -x[0]))[1] if ratios else []
    refunds = sum(back[u] for u in pro_rata)
    common = sum(sorted(orgs.values(), reverse=True)[:TOP]) + refunds
    purpose = Value(Fraction(common, total) if total else None, {"payouts": len(bk.out)}, cov)
    return ties, late, purpose


def _charity(bk: Book, pos: dict, cov) -> tuple[Value, Value]:
    """4.5, the fundraiser. t2: money out to units outside the broad cluster that put nothing in; t3: money out
    to units linked to the cluster. Nothing spent yet, or only in cash: not evaluable (None)."""
    seen = [m for m in bk.out if m.rail not in BLIND_RAILS]
    total = sum(m.amount for m in bk.out)
    if not seen:
        return Value(None, {"payouts": 0}), Value(None, {"payouts": 0})
    linked = sum(m.amount for m in seen if pos.get(m.unit, {}).get("linked"))
    benef = sum(m.amount for m in seen if not pos.get(m.unit, {}).get("linked") and not bk.paid.get(m.unit))
    return (Value(Fraction(benef, total), {"payouts": len(seen)}, cov),
            Value(Fraction(linked, total), {"payouts": len(seen)}, cov))


def _new_recent(bk: Book, pos: dict, cov) -> Value:
    """1.2, d2: depositors not linked to the cluster whose first payment falls in the last four finished periods."""
    new = [u for u in bk.paid if bk.first[u] in bk.last(PAYOUT_SPAN) and not pos.get(u, {}).get("linked")]
    return Value(len(new), {"new": len(new)}, cov)


def ring_legs(view: View, drafts: list[RingDraft], on: bool) -> set[str]:
    """Units paying into a ring; they are not new for I2 while the gate is on (6.Q5)."""
    if not on:
        return set()
    ids = set().union(*(d.transfers for d in drafts)) if drafts else set()
    return {m.unit for m in view.money() if m.way == "in" and m.id in ids}


def _productive(view: View, bk: Book, pos: dict, cov) -> Value:
    """I4: money out to verified organisations not linked to the cluster, over money in."""
    outs = [m for m in bk.out if _verified_org(view, m.unit) and not pos.get(m.unit, {}).get("linked")]
    return Value(_share_of_in(bk, outs), {"payees": len({m.unit for m in bk.out})}, cov)


def _personal(view: View, bk: Book, pos: dict, cov) -> Value:
    """I7: money out to individuals who put nothing in and have no verified profile, over money in."""
    outs = [m for m in bk.out if m.rail not in BLIND_RAILS and view.party(m.unit)["kind"] == "individual"
            and not pos.get(m.unit, {}).get("depositor") and not view.party(m.unit)["verified"]]
    return Value(_share_of_in(bk, outs), {"payouts": len(bk.out)}, cov)


def harm(view: View) -> dict:
    """Section 2 of part 6. E_victim: what depositors that pass the independent-payer standard lost (paid more than
    they got back). E_other: the rest of the inflow of unlinked payers. Positions are after circulating money."""
    pos = view.positions()
    indep = set(view.independent_payers())
    victim = sum(-x["net"] for u, x in pos.items() if x["depositor"] and x["net"] < 0 and u in indep)
    inflow = sum(x["paid"] for x in pos.values() if not x["linked"])
    return {"E_victim": victim, "E_other": max(0, inflow - victim)}


def measure(view: View, days: int | None = None) -> dict:
    """Every predicate the pack defines (`ponzi:*`), on one cluster at the view's date. The core's own measures
    (period_balance, new_payer_series, count_distinct, net_winners) are not here."""
    days = days or cluster_period(view)
    rosca = reconstruct_rosca(view, days)
    drafts = rosca["readings"][0]
    gate = rosca["gate"]
    books = view.ring_books(drafts)
    bk = book_of(view, days)
    pos = view.positions(last_done(view, days)[1])
    dplus = paid_depositors(pos, bk)
    cov = _out_cov(view, bk)
    in_cov = _cov({u: sum(per.values()) for u, per in bk.paid.items()}, 0)
    legs = ring_legs(view, drafts, gate["on"])
    window = max([4] + [books[d.id]["periods"] for d in drafts])
    vs_peak, drain = _drain(view, bk, cov)
    vs_peak = replace(vs_peak, coverage=in_cov)
    verified, s_over_c, margin = _business(view, bk, pos, cov)
    ties, late, purpose = _group_fund(view, bk, cov)
    benef, linked_out = _charity(bk, pos, cov)
    return {
        "period_days": days,
        "rosca": rosca,
        "paid_depositors": sorted(dplus),
        "ponzi:paid_by_others": _paid_by_others(view, drafts, pos, dplus, cov),
        "ponzi:paid_depositors": Value(len(dplus), {"depositors": len(dplus)}),
        "ponzi:open_share": replace(_open_share(bk, legs, window), coverage=in_cov),
        "ponzi:new_recent": _new_recent(bk, pos, in_cov),
        "ponzi:productive_share": _productive(view, bk, pos, cov),
        "ponzi:out_over_new_in": replace(_out_over_new_in(bk), coverage=in_cov),
        "ponzi:imbalance": _imbalance(view, bk, pos, cov),
        "ponzi:fixed_rate_share": replace(_fixed_rate(bk), coverage=cov),
        "ponzi:personal_share": _personal(view, bk, pos, cov),
        "ponzi:inflow_vs_peak": vs_peak,
        "ponzi:drain_share": drain,
        "ponzi:ring_gate": Value(gate, {"rings": len(drafts)}, gate["coverage"]),
        "ponzi:verified_activity": verified,
        "ponzi:supplier_over_customer": s_over_c,
        "ponzi:margin_cover": margin,
        "ponzi:prior_ties_share": ties,
        "ponzi:late_joiners": late,
        "ponzi:common_purpose_share": purpose,
        "ponzi:beneficiary_share": benef,
        "ponzi:linked_out_share": linked_out,
    }


# ---------- the pack's own dossier sections (part 9, section 1.2, row 6) ----------

def dossier(view: View, days: int | None = None) -> dict[str, list[dict]]:
    """The rows of `dossier_sections`, on the cluster's own grid up to the last finished period. Each row carries
    `ref`, the transfers its figures are made of; the core refuses a row without one (9.H2). A section this code
    does not fill (money_inside, collapse_signs) is shown by the core as empty, with no data as the reason."""
    days = days or cluster_period(view)
    bk = book_of(view, days)
    cutoff = last_done(view, days)[1]
    money = sorted(view.money(cutoff), key=lambda m: (m.at, m.id))
    by_unit: dict[str, list[str]] = defaultdict(list)
    by_period: dict[int, list[str]] = defaultdict(list)
    joined: dict[int, list[str]] = defaultdict(list)           # the payments of a period's new payers
    for m in money:
        k = bk.k(m)
        by_unit[m.unit].append(m.id)
        by_period[k].append(m.id)
        if m.way == "in" and bk.first.get(m.unit) == k:
            joined[k].append(m.id)
    pos = view.positions(cutoff)
    net = [{"unit": u, "paid": x["paid"], "received": x["received"], "net": x["net"], "depositor": x["depositor"],
            "ref": by_unit[u]} for u, x in sorted(pos.items(), key=lambda kv: (kv[1]["net"], kv[0])) if by_unit.get(u)]
    out_of = defaultdict(int)
    for m in bk.out:
        out_of[bk.k(m)] += m.amount
    balance = [{"period": k, "new_in": bk.inflow.get(k, 0), "out": out_of.get(k, 0), "ref": by_period[k]}
               for k in bk.periods() if by_period.get(k)]
    new = defaultdict(int)
    for k in bk.first.values():
        new[k] += 1
    growth = [{"period": k, "new_payers": new[k], "ref": joined[k]} for k in bk.periods() if joined.get(k)]
    return {"net_position_table": net, "period_balance_table": balance, "growth_curve": growth}


# ---------- what a public warning needs from this pack (part 9, section 2.4) ----------

WARNING_NEEDS_CORES = True              # item 5: both core indicators met
FUNDED_BY_WARN = Fraction(6, 10)        # item 5: funded_by_share on every method


def warning(view: View, days: int | None = None) -> dict:
    """Lower bounds for section 2.4: depositors that pass the independent-payer standard and lost money (items 4
    and 7), and the share of payouts funded by other depositors on every allocation method (item 5). Unnamed money
    is not counted as other depositors' money, so the share is the low end."""
    days = days or cluster_period(view)
    pos = view.positions()
    indep = set(view.independent_payers())
    harmed = [u for u, x in pos.items() if x["depositor"] and x["net"] < 0 and u in indep]
    drafts = reconstruct_rosca(view, days)["readings"][0]
    bk = book_of(view, days)
    done = view.positions(last_done(view, days)[1])
    share = _paid_by_others(view, drafts, done, paid_depositors(done, bk), None).value
    return {"harmed": len(harmed), "loss": sum(-pos[u]["net"] for u in harmed),
            "checks": {"funded_by_every_method": share is not None and share[0] >= FUNDED_BY_WARN}}
