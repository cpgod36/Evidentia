"""Clusters as recorded, counterparty units, links, circulating money, net positions (part 2, sections 3, 5, 8)."""

from __future__ import annotations

import heapq
import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from functools import cached_property

from .ledger import Ledger
from .params import Params
from .world import DAY_US, Flow, World, period_of

CASH_RAILS = {"cash", "onchain"}
BROAD = ("core", "extended")


@dataclass(frozen=True)
class Cluster:
    id: str
    version: int
    members: tuple[tuple[str, str, str], ...]   # (ref, c, tier), sorted

    def refs(self, *tiers: str) -> set[str]:
        return {r for r, _, t in self.members if t in tiers}

    @classmethod
    def of(cls, id: str, version: int, members) -> Cluster:
        return cls(id, version, tuple(sorted((m["ref"], m["c"], m["tier"]) for m in members)))


def recorded_clusters(ledger: Ledger, offset: int) -> dict[str, Cluster]:
    """The current version of every cluster at an offset, replayed from its events."""
    return {k: Cluster.of(k, v["version"], v["members"].values()) for k, v in _replay(ledger, offset).items()
            if v["members"]}


def recorded_members(ledger: Ledger, offset: int) -> dict[str, dict[str, dict]]:
    """Every cluster's members at an offset as recorded (ref, c, tier, basis_families), for what Cluster leaves out."""
    return {k: dict(v["members"]) for k, v in _replay(ledger, offset).items() if v["members"]}


def version_members(ledger: Ledger, ref: str, offset: int) -> list[dict] | None:
    """The members of one version of a cluster ("<cluster>@<version>") as recorded up to an offset, each with its
    tier, in the order of their refs; None when that version was not recorded by then."""
    cid, _, ver = ref.rpartition("@")
    got: list[dict] | None = None

    def seen(k: str, cur: dict) -> None:
        nonlocal got
        if k == cid and str(cur["version"]) == ver:
            got = [{"ref": r, "tier": m["tier"]} for r, m in sorted(cur["members"].items())]
    _replay(ledger, offset, seen)
    return got


def _replay(ledger: Ledger, offset: int, seen=None) -> dict[str, dict]:
    """Every cluster as recorded up to the offset; `seen(cluster, state)` after each of its events."""
    out: dict[str, dict] = {}
    for h, c in ledger.db.execute("SELECT header, content FROM events WHERE ledger_offset <= ? AND type IN"
                                  " ('EntityResolved','EntityResolutionRevised') ORDER BY ledger_offset", (offset,)).fetchall():
        p = json.loads(c)
        if json.loads(h)["type"] == "EntityResolved":
            out[p["resolved_entity_id"]] = {"version": p["version"], "members": {m["ref"]: m for m in p["members"]}}
            if seen is not None:
                seen(p["resolved_entity_id"], out[p["resolved_entity_id"]])
            continue
        cur = out[p["resolved_entity_id"]]
        for m in p["removed_members"]:
            cur["members"].pop(m["ref"], None)
        for m in p["added_members"]:
            cur["members"][m["ref"]] = m
        for ch in p["tier_changes"]:
            cur["members"][ch["ref"]] = cur["members"][ch["ref"]] | {"tier": ch["to_tier"]}
        cur["version"] = p["new_version"]
        if seen is not None:
            seen(p["resolved_entity_id"], cur)
    return out


class Network:
    """The world seen from one cluster. `clusters` are all clusters in force at the same offset."""

    def __init__(self, world: World, cluster: Cluster, clusters: dict[str, Cluster] | None = None, params: Params | None = None,
                 scope: frozenset[str] | None = None, worst: bool = False):
        """`worst`: the worst staging of part 5 section 7.1 (a). The broad cluster is inside, and every account of a
        counterparty linked to the cluster counts as the cluster's own, so money to and from it drops out."""
        self.w, self.cluster, self.p = world, cluster, params or Params()
        self.worst = worst
        self.clusters = {**(clusters or {}), cluster.id: cluster}
        self.scope = scope
        self.ring_legs: frozenset[str] = frozenset()
        self._positions: dict[date | None, dict[str, dict]] = {}
        self._core_owner: dict[str, str] = {}   # party or account -> cluster whose core holds it
        for cid, c in sorted(self.clusters.items(), key=lambda x: (x[0] != cluster.id, x[0])):
            for r in c.refs("core"):
                self._core_owner.setdefault(r, cid)
        own = {r: t for r, _, t in cluster.members}
        self.tier: dict[str, str] = {}          # account -> tier in this cluster
        for a in world.accounts:
            t = own.get(a) or own.get(world.holder(a))
            if t and not world.is_internal(a):
                self.tier[a] = t
        for r, t in own.items():                # external accounts listed as members
            if r not in world.accounts and r not in world.parties:
                self.tier[r] = t
        if worst:
            for acc in sorted(world.accounts):
                if acc in self.tier or world.is_internal(acc):
                    continue
                u = self.unit(acc)
                if u is not None and self.linked_to_cluster(u):
                    self.tier[acc] = "extended"

    # ---------- section 3 ----------

    def in_broad(self, end: str | None) -> bool:
        return self.tier.get(end or "") in BROAD

    def inside(self, members: str | None = None) -> set[str]:
        """The cluster's accounts in scope: the core, or the broad cluster; by default the core, the broad cluster
        under the worst staging."""
        members = members or ("broad" if self.worst else "core")
        tiers = ("core",) if members == "core" else BROAD
        return {a for a, t in self.tier.items() if t in tiers and a in self.w.accounts and (self.scope is None or a in self.scope)}

    def unit(self, end: str | None) -> str | None:
        """Counterparty unit (3.1). None for an unmatched hop."""
        if end is None or self.w.is_internal(end):
            return None
        holder = self.w.holder(end)
        for r in (end, holder):
            if r in self._core_owner:
                return self._core_owner[r]
        return holder or end

    def unit_parties(self, unit: str) -> set[str]:
        c = self.clusters.get(unit)
        if c:
            return {r for r in c.refs("core") if r in self.w.parties} | {self.w.holder(r) for r in c.refs("core") if r in self.w.accounts}
        return {unit} if unit in self.w.parties else set()

    @cached_property
    def _links(self) -> dict[str, set[str]]:
        """party -> parties that share an identifier or a cluster with it (3.2)."""
        g: dict[str, set[str]] = defaultdict(set)
        groups = [ps for kind in self.w.identifiers(self.p.shared_id_max).values() for ps in kind.values()]
        for c in self.clusters.values():
            refs = c.refs(*BROAD)
            groups.append({r for r in refs if r in self.w.parties} | {self.w.holder(r) for r in refs if r in self.w.accounts})
        for ps in groups:
            for a in ps:
                g[a] |= ps - {a}
        return g

    @cached_property
    def broad_parties(self) -> set[str]:
        refs = self.cluster.refs(*BROAD)
        return {r for r in refs if r in self.w.parties} | {self.w.holder(r) for r in refs if r in self.w.accounts}

    def linked(self, a: str, b: str) -> bool:
        pa, pb = self.unit_parties(a), self.unit_parties(b)
        return a == b or bool(pa & pb) or any(self._links[x] & pb for x in pa)

    def linked_to_cluster(self, unit: str) -> bool:
        ps = self.unit_parties(unit)
        return bool(ps & self.broad_parties) or any(self._links[x] & self.broad_parties for x in ps)

    def independent_payers(self, flows: list[Flow], exclude: set[str] = frozenset()) -> set[str]:
        """Units that are independent payers (3.2), one per group of linked units. `exclude`: the
        parties behind the report that opened the case."""
        ok: set[str] = set()
        for f in flows:
            u = self.unit(f.frm)
            if u is None or self.in_broad(f.frm) or f.frm not in self.w.accounts:
                continue
            ps = self.unit_parties(u)
            if not any(t <= f.at for p in ps for t in self.w.kyc.get(p, [])):
                continue
            if f.at - self.w.accounts[f.frm]["at"] < 90 * DAY_US:
                continue
            if self.linked_to_cluster(u) or ps & exclude or any(self._links[p] & exclude for p in ps):
                continue
            ok.add(u)
        out: list[str] = []
        for u in sorted(ok):
            if not any(self.linked(u, v) for v in out):
                out.append(u)
        return set(out)

    # ---------- money between the cluster and its counterparties ----------

    @cached_property
    def paid_in(self) -> list[Flow]:
        ins = self.inside()
        return [f for f in self.w.flows if f.to in ins and not self.in_broad(f.frm)]

    @cached_property
    def paid_out(self) -> list[Flow]:
        ins = self.inside()
        return [f for f in self.w.flows if f.frm in ins and not self.in_broad(f.to)]

    @cached_property
    def first_paid(self) -> dict[str, int]:
        """unit -> time of its first payment into the cluster, from the start of the ledger (3.3)."""
        out: dict[str, int] = {}
        for f in self.paid_in:
            u = self.unit(f.frm)
            if u is not None:
                out.setdefault(u, f.at)
        return out

    def new_payers(self, k: int) -> set[str]:
        out, seen = set(), set()
        for f in self.paid_in:
            u = self.unit(f.frm)
            if u is not None and u not in seen:
                seen.add(u)
                if period_of(f.date, self.p.period_days) == k:
                    out.add(u)
        return out

    def age(self, at_period: int) -> int:
        """Periods since the first payment by an unlinked payer."""
        for f in self.paid_in:
            u = self.unit(f.frm)
            if u is not None and not self.linked_to_cluster(u):
                return max(0, at_period - period_of(f.date, self.p.period_days))
        return 0

    # ---------- section 5: circulating money ----------

    @cached_property
    def circulating(self) -> dict[str, int]:
        """transfer that reaches the cluster -> upper bound of its money that had left the cluster before.

        Money is marked when it leaves the broad cluster and the marks follow it for up to k_hops. A flow changes
        nothing unless it leaves the broad cluster or starts at an end that holds marks, so only those flows are
        read: the cluster's own, then each marked end's from the moment it was first marked, in the world's order
        (the flows' sort key is unique). Same result as reading every flow of the world, without the world's size
        in every account's cost."""
        marks: dict[str, list[list[int]]] = defaultdict(list)   # end -> [amount, hops, left_at], oldest first
        out: dict[str, int] = {}
        life = self.p.circ_days * DAY_US
        queue: list[tuple[tuple, Flow]] = []
        reached: set[str] = set()

        def order(f: Flow) -> tuple:
            return (f.at, f.in_id or "", f.out_id or "")

        def reach(end: str, after: tuple | None) -> None:
            if end in reached:
                return                                          # its later flows are queued already
            reached.add(end)
            for f in self.w.flows_from.get(end, ()):
                k = order(f)
                if after is None or k > after:
                    heapq.heappush(queue, (k, f))

        def take(end: str, amount: int, at: int) -> list[list[int]]:
            got = []
            keep = [m for m in marks[end] if at - m[2] <= life]
            while keep and amount > 0:
                x = min(amount, keep[0][0])
                got.append([x, keep[0][1], keep[0][2]])
                amount -= x
                keep[0][0] -= x
                if keep[0][0] == 0:
                    keep.pop(0)
            marks[end] = keep
            return got

        for acc in sorted(a for a, t in self.tier.items() if t in BROAD):
            reach(acc, None)
        while queue:
            k, f = heapq.heappop(queue)
            if f.to is None:
                continue
            a, b = self.in_broad(f.frm), self.in_broad(f.to)
            if a and not b:
                marks[f.to].append([f.amount, 1, f.at])
                reach(f.to, k)
            elif not a:
                got = take(f.frm, f.amount, f.at)
                if b:
                    if got and f.in_id:
                        out[f.in_id] = sum(m[0] for m in got)
                else:
                    more = [[x, h + 1, t] for x, h, t in got if h + 1 <= self.p.k_hops]
                    if more:
                        marks[f.to] += more
                        reach(f.to, k)
        return out

    # ---------- section 8: net positions ----------

    @property
    def positions(self) -> dict[str, dict]:
        return self.positions_at(None)

    def positions_at(self, end: date | None) -> dict[str, dict]:
        """Up to a value date, unit -> paid, received, per-period rows, first paid and received, depositor label. Refund pairs are
        already netted in flows; circulating legs are removed on both sides."""
        if end in self._positions:
            return self._positions[end]
        ev: dict[str, list[list]] = defaultdict(list)           # unit -> [at, period, paid, received]
        unresolved = {"paid": 0, "received": 0}
        ins = self.inside()
        for f in sorted(self.paid_in + self.paid_out, key=lambda f: (f.at, f.in_id or "", f.out_id or "")):
            if end is not None and f.date > end:
                continue
            came_in = f.to in ins
            u = self.unit(f.frm if came_in else f.to)
            if u is None:
                unresolved["paid" if came_in else "received"] += f.amount
                continue
            rows = ev[u]
            if not came_in:
                rows.append([f.at, period_of(f.date, self.p.period_days), 0, f.amount])
                continue
            circ = self.circulating.get(f.in_id or "", 0)
            rows.append([f.at, period_of(f.date, self.p.period_days), f.amount - circ, 0])
            for r in rows:                                       # the same amount off what it received directly
                x = min(circ, r[3])
                r[3] -= x
                circ -= x
        out: dict[str, dict] = {}
        for u, rows in sorted(ev.items()):
            rows = [r for r in rows if r[2] or r[3]]
            per: dict[int, list[int]] = defaultdict(lambda: [0, 0])
            for _, k, paid, got in rows:
                per[k][0] += paid
                per[k][1] += got
            cum, series = 0, []
            for k in sorted(per):
                cum += per[k][1] - per[k][0]
                series.append({"period": k, "paid": per[k][0], "received": per[k][1], "position": cum})
            paid, got = sum(r[2] for r in rows), sum(r[3] for r in rows)
            fp = next((r[0] for r in rows if r[2]), None)
            fr = next((r[0] for r in rows if r[3]), None)
            out[u] = {"paid": paid, "received": got, "net": got - paid, "periods": series, "first_paid": fp, "first_received": fr,
                      "depositor": self.is_depositor(u, paid, got, fp, fr)}
        if end is None:
            self.unresolved_money = unresolved
        self._positions[end] = out
        return out

    def set_ring_legs(self, units: frozenset[str]) -> None:
        """Units that are a leg of a ring already built: exempt from the 10% condition (2.Q13)."""
        self.ring_legs = units
        self._positions.clear()

    def is_depositor(self, unit: str, paid: int, got: int, first_paid: int | None, first_received: int | None) -> bool:
        if first_paid is None:
            return False
        if first_received is not None and first_received <= first_paid:
            return False
        return unit in self.ring_legs or paid * 100 >= got * self.p.depositor_min_pct
