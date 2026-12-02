"""The review queue (part 6 section 2).

The coordinator ranks every cluster that has an alert not yet triaged. Priority is a sum on a log scale:

    priority = log10(1 + harm / 10 million) + band bonus + speed bonus + min(3; 0.1 × days waiting)
    harm     = E_victim + λ × E_other

Harm is computed by the core, never by an agent. A pack gives E_victim and E_other through its code's `harm(view)`
and λ through `canonical_params.harm.lambda`; "unclassified" (E_victim = 0, the negative net positions of unlinked
counterparties in E_other) is always a candidate and the largest wins, so no pack can be used as a shell that
brings harm to 0. Every figure is taken after linked payers and circulating money are removed: a cluster cannot
inflate its harm by cycling money through its own accounts (6.T24).

Clusters that share an onboarding group, or share at least five independent payers, are ranked as one: one entry,
one priority, harm the largest, never the sum (6.T23). The triage agent may move an entry one step (±0.3) with a
typed claim; a claim the checker does not pass moves nothing (6.T25).

Review capacity is split: a reserved share by detection score alone, a floor per pack and one for "unclassified",
the rest by priority; unused floors go back to the common pool. Every ranking is written as ReviewQueueRanked, and
replaying the same offset gives the same order, ties broken by resolved_entity_id.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import ROUND_FLOOR, Decimal, localcontext
from fractions import Fraction

from .canon import fmt_time, parse_time
from .detect import PackRun, band, offset_time, onboarding_group, policy_in_force, resolution_events
from .ledger import Identity, Ledger, Submission
from .network import Network, recorded_clusters
from .packapi import View
from .params import Params
from .world import DAY_US, World, apportion, period_of

COORD = Identity("coordinator", "coordinator", "core")
UNCLASSIFIED = "unclassified"
PLACES = Decimal("0.000001")


@dataclass(frozen=True)
class QueueSettings:
    """Numbers of section 2 (source: design). `anomaly_cases_per_day` is read from the policy when it is there."""
    harm_unit: int = 10_000_000
    band_bonus: tuple[Fraction, ...] = (Fraction(0), Fraction(1, 10), Fraction(2, 10), Fraction(4, 10))
    speed_max: Fraction = Fraction(3, 10)
    speed_full: Fraction = Fraction(1, 2)              # inflow growth per period that earns the full speed bonus
    wait_step: Fraction = Fraction(1, 10)
    wait_max: Fraction = Fraction(3)
    shift_step: Fraction = Fraction(3, 10)
    base_share: Fraction = Fraction(15, 100)
    pack_floor: Fraction = Fraction(10, 100)
    pack_floor_total: Fraction = Fraction(1, 2)
    unclassified_floor: Fraction = Fraction(10, 100)
    shared_payers: int = 5
    default_lambda: Fraction = Fraction(3, 10)
    anomaly_cases_per_day: int = 10


# ---------- harm ----------

def pack_lambda(run: PackRun, s: QueueSettings) -> Fraction:
    h = ((run.pack.raw.get("canonical_params") or {}).get("harm") or {})
    return Fraction(str(h["lambda"])) if "lambda" in h else s.default_lambda


def unclassified_harm(view: View) -> tuple[int, int]:
    """E_victim = 0; E_other = the negative net positions of counterparties not linked to the cluster."""
    return 0, sum(-x["net"] for x in view.positions().values() if x["net"] < 0 and not x["linked"])


def harm_of(net: Network, runs: list[PackRun], s: QueueSettings) -> Fraction:
    """The largest harm over the packs that raised an alert on the cluster and "unclassified"."""
    view = View(net)
    ev, eo = unclassified_harm(view)
    best = ev + s.default_lambda * eo
    for run in runs:
        f = getattr(run.code, "harm", None)
        if f is None:
            continue
        h = f(view)
        best = max(best, h["E_victim"] + pack_lambda(run, s) * h["E_other"])
    return Fraction(best)


def growth_of(net: Network) -> Fraction | None:
    """Inflow growth from the last-but-one finished period to the last one, unlinked payers only, after
    circulating money. None when the earlier period had no inflow."""
    k = period_of(net.w.today, net.p.period_days) - 1
    per: dict[int, int] = defaultdict(int)
    for x in View(net).positions().values():
        if not x["linked"]:
            for r in x["periods"]:
                per[r["period"]] += r["paid"]
    last, prev = per.get(k, 0), per.get(k - 1, 0)
    return None if prev == 0 else Fraction(last - prev, prev)


# ---------- priority ----------

def _dec(x: Fraction) -> Decimal:
    return Decimal(x.numerator) / Decimal(x.denominator)


def speed_bonus(growth: Fraction | None, new_inflow: bool, s: QueueSettings) -> Fraction:
    """0.3 × min(1; growth ÷ 50%); 0 when growth is negative. Inflow from nothing counts as full growth."""
    if growth is None:
        return s.speed_max if new_inflow else Fraction(0)
    return s.speed_max * min(Fraction(1), max(Fraction(0), growth) / s.speed_full)


def priority(harm: Fraction, band_: int, speed: Fraction, waited_days: int, shift: int, s: QueueSettings) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = 28
        money = (1 + _dec(harm) / s.harm_unit).log10()
        rest = s.band_bonus[band_] + speed + min(s.wait_max, s.wait_step * waited_days) + s.shift_step * shift
        return (money + _dec(rest)).quantize(PLACES, rounding=ROUND_FLOOR)


# ---------- the queue ----------

@dataclass
class Item:
    """One cluster with alerts not yet triaged."""
    cluster: str
    version: int
    alerts: list[str]
    typologies: frozenset[str]           # packs whose detectors raised; empty: anomaly detectors only
    base: Fraction                       # the highest alert score: the detection order alone
    band: int
    harm: Fraction
    speed: Fraction
    waited_days: int
    groups: frozenset[str]
    payers: frozenset[str]


@dataclass
class Entry:
    """What the queue ranks: one cluster, or clusters ranked as one."""
    items: list[Item]
    shift: int = 0
    shifts: list[dict] = field(default_factory=list)

    @property
    def id(self) -> str:
        return min(i.cluster for i in self.items)

    @property
    def typologies(self) -> frozenset[str]:
        return frozenset().union(*(i.typologies for i in self.items))

    @property
    def anomaly_only(self) -> bool:
        return not self.typologies

    @property
    def base(self) -> Fraction:
        return max(i.base for i in self.items)

    @property
    def harm(self) -> Fraction:
        return max(i.harm for i in self.items)

    def priority(self, s: QueueSettings, harm_only: bool = False) -> Decimal:
        """7.C4: once a population cap reached 80%, by harm alone (no band, speed, waiting or shift)."""
        if harm_only:
            return priority(self.harm, 0, Fraction(0), 0, 0, s)
        return priority(self.harm, max(i.band for i in self.items), max(i.speed for i in self.items),
                        max(i.waited_days for i in self.items), self.shift, s)


@dataclass
class Ranking:
    order: list[Entry]
    scores: dict[str, Decimal]                   # entry id -> priority
    taken: list[str]                             # entry ids given review capacity this round, in order
    reserved_share: Fraction


def merge_entries(items: list[Item], s: QueueSettings) -> list[Entry]:
    """Union of clusters that share an onboarding group or at least `shared_payers` independent payers."""
    items = sorted(items, key=lambda i: i.cluster)
    parent = list(range(len(items)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a in range(len(items)):
        for b in range(a + 1, len(items)):
            x, y = items[a], items[b]
            if x.groups & y.groups or len(x.payers & y.payers) >= s.shared_payers:
                parent[find(b)] = find(a)
    out: dict[int, list[Item]] = defaultdict(list)
    for i, it in enumerate(items):
        out[find(i)].append(it)
    return [Entry(v) for _, v in sorted(out.items())]


def apply_shifts(entries: list[Entry], shifts: list[dict], check: Callable[[dict], bool]) -> None:
    """Each claimed shift moves its entry by one step if the checker passes the claim. An entry moves at most
    one step in total, whatever the number of claims (the agent shifts each cluster at most one step)."""
    by_ref = {i.cluster: e for e in entries for i in e.items}
    for sc in shifts:
        e = by_ref.get(str(sc["ref"]).split("@", 1)[0])
        if e is None or str(sc["steps"]) not in ("-1", "1") or not check(sc["claim"]):
            continue
        step = int(sc["steps"])
        if abs(e.shift + step) > 1:
            continue
        e.shift += step
        e.shifts.append(sc)


def _shares(packs: list[str], s: QueueSettings) -> list[tuple[str, Fraction]]:
    n = len(packs)
    floor = min(s.pack_floor, s.pack_floor_total / n) if n else Fraction(0)
    parts = [("base", s.base_share)] + [(p, floor) for p in packs] + [(UNCLASSIFIED, s.unclassified_floor)]
    return parts + [("rest", 1 - sum(x for _, x in parts))]


def split(capacity: int, packs: list[str], s: QueueSettings) -> dict[str, int]:
    """Slots per share, rounded by largest remainder (2.P5)."""
    parts = _shares(sorted(packs), s)
    den = math.lcm(*(x.denominator for _, x in parts))
    got = apportion(capacity, [int(x * den) for _, x in parts])
    return {k: n for (k, _), n in zip(parts, got, strict=True)}


def take(entries: list[Entry], scores: dict[str, Decimal], capacity: int, packs: list[str], cap_anomaly: int,
         s: QueueSettings) -> list[str]:
    """Give capacity: base share by detection score, the floors, then the rest by priority. A floor not used goes
    back to the common pool. At most `cap_anomaly` entries raised by anomaly detectors alone."""
    slots = split(capacity, packs, s)
    by_prio = sorted(entries, key=lambda e: (-scores[e.id], e.id))
    by_base = sorted(entries, key=lambda e: (-e.base, e.id))
    taken: list[str] = []
    anomaly = 0

    def fill(pool: list[Entry], n: int, fits: Callable[[Entry], bool]) -> int:
        nonlocal anomaly
        for e in pool:
            if n <= 0:
                break
            if e.id in taken or not fits(e) or (e.anomaly_only and anomaly >= cap_anomaly):
                continue
            taken.append(e.id)
            anomaly += e.anomaly_only
            n -= 1
        return n

    common = fill(by_base, slots["base"], lambda e: True)
    for p in sorted(packs):
        common += fill(by_prio, slots[p], lambda e, p=p: p in e.typologies)
    common += fill(by_prio, slots[UNCLASSIFIED], lambda e: e.anomaly_only)
    fill(by_prio, slots["rest"] + common, lambda e: True)
    return taken


class ReviewQueue:
    """Ranks the clusters with untriaged alerts at an offset; `write` records it as ReviewQueueRanked."""

    def __init__(self, led: Ledger, packs: dict[str, PackRun] | None = None, params: Params | None = None,
                 settings: QueueSettings | None = None):
        self.led = led
        self.packs = packs or {}
        self.p = params or Params()
        self.s = settings or QueueSettings()

    def pending(self, offset: int) -> dict[str, list[dict]]:
        """cluster -> its alerts with no AlertTriaged yet (payload and recorded_at)."""
        done = {e["payload"]["alert_id"] for e in self.led.scan(1, offset, "AlertTriaged") if e.get("payload")}
        out: dict[str, list[dict]] = defaultdict(list)
        for e in self.led.scan(1, offset, "AlertRaised"):
            p = e.get("payload")
            if p is None or p["alert_id"] in done:
                continue
            for ref in p["subject_refs"]:
                out[ref.split("@", 1)[0]].append({**p, "recorded_at": e["recorded_at"]})
        return out

    def items(self, offset: int, now: int | None = None) -> list[Item]:
        """`now`: the time of the ranking (µs); by default the time of the event at the offset."""
        w = World.at(self.led, offset)
        now = offset_time(self.led, offset) if now is None else now
        clusters = recorded_clusters(self.led, offset)
        runs = {r.pack.typology_id: r for r in self.packs.values()}
        out = []
        for cid, alerts in sorted(self.pending(offset).items()):
            c = clusters.get(cid)
            if c is None:
                continue
            net = Network(w, c, clusters, self.p)
            typ = frozenset(a["typology_id"] for a in alerts if a.get("typology_id"))
            scores = [Fraction(a["score"]) for a in alerts]
            growth = growth_of(net)
            first = min(parse_time(a["recorded_at"]) for a in alerts)
            core = net.inside()
            out.append(Item(
                cid, c.version, sorted(a["alert_id"] for a in alerts), typ, max(scores), max(band(x) for x in scores),
                harm_of(net, [runs[t] for t in sorted(typ) if t in runs], self.s),
                speed_bonus(growth, growth is None and _last_inflow(net) > 0, self.s),
                (now - first) // DAY_US,
                frozenset(g for a in core if (g := onboarding_group(w, a))),
                frozenset(net.independent_payers(net.paid_in))))
        return out

    def rank(self, offset: int, capacity: int, shifts: list[dict] | None = None,
             check: Callable[[dict], bool] | None = None, now: str | None = None) -> Ranking:
        """Rank at a ledger offset and a time. Without `check` no shift is taken."""
        at = offset_time(self.led, offset) if now is None else parse_time(now)
        _, values = policy_in_force(self.led, offset, at)
        cap = int(values.get("anomaly_cases_per_day", self.s.anomaly_cases_per_day))
        entries = merge_entries(self.items(offset, at), self.s)
        apply_shifts(entries, list(shifts or []), check or (lambda claim: False))
        from .caps import warned
        by_harm = warned(self.led, offset)
        scores = {e.id: e.priority(self.s, by_harm) for e in entries}
        order = sorted(entries, key=lambda e: (-scores[e.id], e.id))
        packs = sorted({r.pack.typology_id for r in self.packs.values()})
        taken = take(order, scores, capacity, packs, cap - self.opened_today(offset, at), self.s)
        return Ranking(order, scores, taken, self.s.base_share)

    def opened_today(self, offset: int, now: int | None = None) -> int:
        """Cases opened today on alerts raised by anomaly detectors alone: they count against the daily cap."""
        day = fmt_time(offset_time(self.led, offset) if now is None else now)[:10]
        pack = {e["payload"]["alert_id"]: bool(e["payload"].get("typology_id"))
                for e in self.led.scan(1, offset, "AlertRaised") if e.get("payload")}
        cases: dict[str, bool] = {}
        for e in self.led.scan(1, offset, "AlertTriaged"):
            p = e.get("payload")
            if p is None or p["triage_outcome"] != "open_case" or e["recorded_at"][:10] != day:
                continue
            cases[p["case_id"]] = cases.get(p["case_id"], False) or pack.get(p["alert_id"], False)
        return sum(1 for has_pack in cases.values() if not has_pack)

    def write(self, ranking: Ranking, now: str, offset: int, queue_id: str = "investigation") -> dict:
        policy_ref, _ = policy_in_force(self.led, offset, parse_time(now))
        if policy_ref is None:
            raise ValueError("no policy version in force: a ranking cannot be written")
        last = 0
        for e in self.led.scan(1, None, "ReviewQueueRanked"):                 # the next version on the ledger now
            p = e.get("payload")
            if p is not None and p["queue_id"] == queue_id:
                last = max(last, p["ranking_version"])
        refs, scores, shifts = [], [], []
        for e in ranking.order:
            for i in sorted(e.items, key=lambda i: i.cluster):
                refs.append(f"{i.cluster}@{i.version}")
                scores.append(str(ranking.scores[e.id]))
            shifts += e.shifts
        proof = resolution_events(self.led, offset)
        derived = sorted({proof[i.cluster] for e in ranking.order for i in e.items if i.cluster in proof})
        payload = {"queue_id": queue_id, "ranking_version": last + 1, "ranked_refs": refs, "scores": scores,
                   "shift_claims": shifts, "reserved_share": str(_dec(ranking.reserved_share)),
                   "policy_version": policy_ref}
        return self.led.append([Submission("ReviewQueueRanked", payload, now, "observed", derived_from=derived)],
                               COORD)[0]


def _last_inflow(net: Network) -> int:
    k = period_of(net.w.today, net.p.period_days) - 1
    return sum(r["paid"] for x in View(net).positions().values() if not x["linked"]
               for r in x["periods"] if r["period"] == k)


__all__ = [
    "COORD",
    "UNCLASSIFIED",
    "Entry",
    "Item",
    "QueueSettings",
    "Ranking",
    "ReviewQueue",
    "growth_of",
    "harm_of",
    "merge_entries",
    "priority",
    "speed_bonus",
    "split",
    "take",
]
