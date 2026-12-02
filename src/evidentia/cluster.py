"""Entity resolution: resolve_cluster (part 2, section 2).

Candidates are judged against the current core, never against each other, so a chain of weak
acquaintances cannot grow into one cluster. Within a round every candidate is judged against the same
core and added together, so order decides nothing (2.T15).

PROVISIONAL numbers: WEIGHTS, BIAS and CALIBRATION are hand-set starting points. Section 2.3 asks for
non-negative logistic weights and an isotonic calibration learned on tuning seeds; that needs the
world generator of part 10. Until then no precision or recall may be reported.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from fractions import Fraction
from itertools import pairwise

from .canon import content_hash
from .ledger import Identity, Ledger, Submission
from .network import Cluster, recorded_clusters
from .params import Params
from .world import DAY_US, World, day_of, period_of

FAMILIES = ("technical", "identity", "onboarding", "coordinated_flow")
WEIGHTS = {"technical": 11, "identity": 22, "onboarding": 7, "coordinated_flow": 13}   # tenths, never negative
# raw score (tenths) -> c in thousandths; non-decreasing, straight lines between points
CALIBRATION = ((0, 0), (7, 300), (11, 480), (14, 560), (21, 700), (26, 800), (33, 890), (37, 925), (50, 970), (66, 995))
POINT_KINDS = frozenset({"branch", "agent", "staff"})        # 2.2: a digital opening is not a shared point
ONBOARDING_RARITY = ((Fraction(99, 100), 3), (Fraction(97, 100), 2), (Fraction(9, 10), 1))


def calibrated(levels: dict[str, int]) -> int:
    x = sum(WEIGHTS[f] * levels.get(f, 0) for f in FAMILIES)
    for (x0, y0), (x1, y1) in pairwise(CALIBRATION):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) // (x1 - x0)
    return CALIBRATION[-1][1]


def _thousandths(s: str) -> int:
    return int(Fraction(s) * 1000)


def tier_of(levels: dict[str, int], p: Params) -> str | None:
    c = calibrated(levels)
    families = sum(1 for f in FAMILIES if levels.get(f))
    if c >= _thousandths(p.core_threshold) and (families >= 2 or levels.get("identity") == 3):
        return "core"
    if c >= _thousandths(p.extended_threshold):
        return "extended"
    return "reference" if c >= _thousandths(p.reference_threshold) else None


@dataclass
class Member:
    party: str
    levels: dict[str, int]
    tier: str
    tier_noflow: str | None

    @property
    def c(self) -> str:
        return _ratio(calibrated(self.levels))

    @property
    def c_noflow(self) -> str:
        return _ratio(calibrated({f: v for f, v in self.levels.items() if f != "coordinated_flow"}))


def _ratio(n: int) -> str:
    return f"0.{n:03d}".rstrip("0").rstrip(".") if n < 1000 else "1"


@dataclass
class Resolved:
    members: dict[str, Member]                   # party -> member
    oversize: bool = False
    rounds: int = 0
    core: set[str] = field(default_factory=set)

    def rows(self, w: World) -> list[dict]:
        """Members as the catalogue wants them: each party and every account it holds."""
        out = []
        for pid, m in sorted(self.members.items()):
            for ref in [pid, *w.accounts_of(pid)]:
                out.append({"ref": ref, "c": m.c, "tier": m.tier, "basis_families": [f for f in FAMILIES if m.levels.get(f)]})
        return out


class Resolver:
    def __init__(self, world: World, params: Params | None = None):
        self.w, self.p = world, params or Params()
        self.ids = world.identifiers(self.p.shared_id_max)
        self.of_party: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
        for kind, g in self.ids.items():
            for ident, parties in g.items():
                for pid in parties:
                    self.of_party[pid][kind].add(ident)
        self._use_days: dict[str, dict[str, set]] = defaultdict(lambda: defaultdict(set))   # device -> party -> days
        for s in world.sessions:
            h = world.holder(s["account"])
            if h:
                self._use_days[s["device"]][h].add(day_of(s["at"]))
        self.by_point: dict[str, list[tuple[int, str, str]]] = defaultdict(list)
        self.opened: list[int] = []
        for a, v in sorted(world.accounts.items()):
            if v["account_type"] == "internal":
                continue
            if world.points.get(v["onboarding_point_id"], {}).get("point_kind") not in POINT_KINDS:
                self.opened.append(v["at"])
                continue
            self.by_point[v["onboarding_point_id"]].append((v["at"], a, v["holder_party_id"]))
            self.opened.append(v["at"])
        self.opened.sort()

    def resolve(self, seeds: list[str]) -> Resolved:
        w = self.w
        core: set[str] = set()
        for s in seeds:
            pid = s if s in w.parties else w.holder(s)
            if pid is None:
                raise ValueError(f"unknown seed {s}")
            core.add(pid)
        members = {p: Member(p, {"identity": 3}, "core", "core") for p in core}
        res = Resolved(members)
        for n in range(self.p.er_rounds):
            res.rounds = n + 1
            new = {}
            for pid in self.candidates(core):
                lv = self.levels(pid, core)
                if tier_of(lv, self.p) == "core":
                    new[pid] = self._member(pid, lv)
            if not new:
                break
            core |= set(new)
            members.update(new)
            if sum(len(w.accounts_of(x)) for x in core) > self.p.cluster_max:
                res.oversize = True              # stop and hand to a person; never cut by itself
                break
        for pid in self.candidates(core):
            m = self._member(pid, self.levels(pid, core))
            if m.tier:
                members[pid] = m if m.tier != "core" else Member(pid, m.levels, "extended", m.tier_noflow)
        res.core = core
        return res

    def _member(self, pid: str, lv: dict[str, int]) -> Member:
        no = {f: v for f, v in lv.items() if f != "coordinated_flow"}
        return Member(pid, lv, tier_of(lv, self.p), tier_of(no, self.p))

    # ---------- candidates and bases ----------

    def candidates(self, core: set[str]) -> list[str]:
        out: set[str] = set()
        for pid in core:
            for kind, idents in self.of_party[pid].items():
                for i in idents:
                    out |= self.ids[kind][i]
            for a in self.w.accounts_of(pid):
                at, point = self.w.accounts[a]["at"], self.w.accounts[a]["onboarding_point_id"]
                out |= {h for t, _, h in self.by_point[point] if abs(t - at) <= self.p.onboarding_gap * DAY_US}
                out |= {self.w.holder(f.frm) for f in self.w.flows_to[a] if f.frm}
                out |= {self.w.holder(f.to) for f in self.w.flows_from[a] if f.to}
        return sorted(x for x in out - core if x and x in self.w.parties)

    def levels(self, pid: str, core: set[str]) -> dict[str, int]:
        lv = {"technical": self.technical(pid, core), "identity": 0, "onboarding": self.onboarding(pid, core)}
        lv["coordinated_flow"] = self.flow(pid, core)
        return {f: v for f, v in lv.items() if v}

    def technical(self, pid: str, core: set[str]) -> int:
        shared = {kind: {i for i in idents if self.ids[kind][i] & core} for kind, idents in self.of_party[pid].items()}
        kinds = [k for k, v in shared.items() if v]
        if len(kinds) >= 2:
            return 3
        if not kinds:
            return 0
        for dev in shared.get("device", ()):
            mine = self._use_days[dev].get(pid, set())
            theirs = set().union(set(), *(d for p, d in self._use_days[dev].items() if p in core))
            if len(mine & theirs) >= 3:
                return 2
        return 1

    def onboarding(self, pid: str, core: set[str]) -> int:
        best = 0
        for a in self.w.accounts_of(pid):
            at, point = self.w.accounts[a]["at"], self.w.accounts[a]["onboarding_point_id"]
            near = [t for t, _, h in self.by_point[point] if h in core and abs(t - at) <= self.p.onboarding_gap * DAY_US]
            if not near:
                continue
            half = self.p.onboarding_gap * DAY_US // 2
            here = sum(1 for t, _, _ in self.by_point[point] if abs(t - at) <= half)
            total = sum(1 for t in self.opened if abs(t - at) <= half)
            rarity = 1 - Fraction(here, total)
            best = max([best] + [lvl for lim, lvl in ONBOARDING_RARITY if rarity >= lim])
        return best

    # ---------- coordinated flow (2.2), on FUNDS ----------

    def flow(self, pid: str, core: set[str]) -> int:
        w, per = self.w, self.p.flow_period
        mine = w.accounts_of(pid)
        core_accs = {a for c in core for a in w.accounts_of(c)}
        sent = [f for a in mine for f in w.flows_from[a] if f.to in core_accs]
        got = [f for a in mine for f in w.flows_to[a] if f.frm in core_accs]
        onward = {period_of(f.date, per) for a in mine for f in w.flows_from[a] if f.to not in core_accs and f.to not in mine}
        active = {period_of(f.date, per) for f in sent}
        active |= {k for k in (period_of(f.date, per) for f in got) if k in onward or k + 1 in onward}
        run = self._repeats(sorted(active))
        if run < 2:                                               # 1. repeated, not once
            return 0
        group = self._device_mates(pid, core)
        pooled = [f for g in sorted(group) for a in w.accounts_of(g) for f in w.flows_from[a] if f.to in core_accs]
        payers = self._payers_behind(group, pooled, core)
        if not payers:                                            # 2. more than half comes from at least five unlinked payers
            return 0
        if not (self._back_to_payers(core_accs, payers) or self._gathered(pid, sent, core)):   # 3.
            return 0
        return 3 if run >= 4 else 2

    @staticmethod
    def _repeats(ks: list[int]) -> int:
        """Longest run of active periods no more than six periods apart."""
        best = cur = 0
        for i, k in enumerate(ks):
            cur = cur + 1 if i and k - ks[i - 1] <= 6 else 1
            best = max(best, cur)
        return best

    def _device_mates(self, pid: str, core: set[str]) -> set[str]:
        """M, and when M shares a device with the core, every other party that does and also sends to the core.
        Their payers are counted together, so splitting payers across nominee accounts does not hide them."""
        devs = self.ids.get("device", {})
        if not any(devs[i] & core for i in self.of_party[pid].get("device", ())):
            return {pid}
        core_accs = {a for c in core for a in self.w.accounts_of(c)}
        mates = {h for i, ps in devs.items() if ps & core for h in ps - core}
        return {pid} | {h for h in mates if any(f.to in core_accs for a in self.w.accounts_of(h) for f in self.w.flows_from[a])}

    def _payers_behind(self, group: set[str], sent: list, core: set[str]) -> set[str]:
        """Payers outside the cluster that more than half of the money the group sent to the core goes back to,
        in at most two hops; empty when fewer than five that are not linked to each other."""
        w = self.w
        total = sum(f.amount for f in sent)
        if not total:
            return set()
        last = max(f.at for f in sent)
        skip = core | group

        def into(accs: list[str], end: int, limit: int) -> dict[str, int]:
            g: dict[str, int] = defaultdict(int)
            for a in accs:
                for f in w.flows_to[a]:
                    who = (w.holder(f.frm) or f.frm) if f.frm else None
                    if who and who not in skip and f.at <= end:
                        g[who] += f.amount
            s = sum(g.values())
            return {k: v * min(limit, s) // s for k, v in g.items()} if s else {}

        first = into([a for g in sorted(group) for a in w.accounts_of(g)], last, total)
        traced: dict[str, int] = defaultdict(int)
        for who, amt in first.items():
            traced[who] += amt
        if len(self._unlinked(traced)) < 5:
            traced.clear()
            for who, amt in first.items():                        # second hop: who paid the ones who paid M
                behind = into(w.accounts_of(who), last, amt) if who in w.parties else {}
                for k, v in (behind or {who: amt}).items():
                    traced[k] += v
        good = self._unlinked(traced)
        if len(good) < 5 or 2 * sum(traced[k] for k in good) <= total:
            return set()
        return set(traced)

    def _unlinked(self, who: dict[str, int]) -> list[str]:
        out: list[str] = []
        for x in sorted(who):
            mine = {i for v in self.of_party.get(x, {}).values() for i in v}
            if not any(mine & {i for v in self.of_party.get(y, {}).values() for i in v} for y in out):
                out.append(x)
        return out

    def _back_to_payers(self, core_accs: set[str], payers: set[str]) -> bool:
        w = self.w
        paid = {w.holder(f.to) or f.to for a in core_accs for f in w.flows_from[a] if f.to}
        into = {w.holder(f.frm) or f.frm for a in core_accs for f in w.flows_to[a] if f.frm} | payers
        return len(paid & payers & into) >= 2

    def _gathered(self, pid: str, sent: list, core: set[str]) -> bool:
        """Money gathered from at least two member accounts into one account of the core."""
        w = self.w
        targets: dict[str, set[str]] = defaultdict(set)
        for f in sent:
            targets[f.to] |= {f.frm}
        for to, frm in targets.items():
            for f in w.flows_to[to]:
                h = w.holder(f.frm) if f.frm else None
                # a member: in the core already, or tied to it by a basis that is not flow
                if h and h != pid and w.holder(to) != h and (h in core or self.technical(h, core) or self.onboarding(h, core)):
                    frm.add(f.frm)
            if len(frm) >= 2:
                return True
        return False


# ---------- the resolution service: identities kept across runs (2.4) ----------

def _fresh_id(core: set[str], offset: int) -> str:
    return "ent:" + content_hash([sorted(core), offset])[:20]


class ClusterService:
    """Runs the resolver and records what changed, as EntityResolved and EntityResolutionRevised."""

    def __init__(self, ledger: Ledger, params: Params | None = None):
        self.led, self.p = ledger, params or Params()
        self.who = Identity("system", "entity-resolution", "entity-resolution")

    def run(self, seeds: list[list[str]], now: str) -> dict[str, Resolved]:
        """Resolve every group of seeds plus every cluster already on record, and write the differences."""
        offset = self.led.head()["ledger_offset"]
        w = World.at(self.led, offset)
        old = recorded_clusters(self.led, offset)
        r = Resolver(w, self.p)
        runs: list[Resolved] = []
        for c in old.values():                                    # start again from old members: a split shows up here
            left = {x for x in c.refs("core") if x in w.parties}
            while left:                                           # the start that explains most of what is left
                tries = [r.resolve([s]) for s in sorted(left)]
                res = max(tries, key=lambda t: len(t.core & left))
                runs.append(res)
                left -= res.core
        runs += [r.resolve(s) for s in seeds]
        merged: list[Resolved] = []
        for res in runs:                                       # two cores that meet are one cluster
            while True:
                hit = next((m for m in merged if m.core & res.core), None)
                if hit is None:
                    break
                merged.remove(hit)
                if hit.core != res.core:
                    res = r.resolve(sorted(hit.core | res.core))
            merged.append(res)
        merged.sort(key=lambda m: min(m.core))
        return self._record(w, old, merged, now, offset)

    def _record(self, w: World, old: dict[str, Cluster], merged: list[Resolved], now: str, offset: int) -> dict[str, Resolved]:
        claims = sorted(((-len(m.core & c.refs("core")), cid, n) for n, m in enumerate(merged) for cid, c in old.items()
                         if m.core & c.refs("core")))
        taken: dict[int, str] = {}
        used: set[str] = set()
        for _, cid, n in claims:                                  # most core members in common wins; ties to the smaller id
            if n not in taken and cid not in used:
                taken[n] = cid
                used.add(cid)
        subs: list[Submission] = []
        out: dict[str, Resolved] = {}
        born: dict[int, str] = {}
        for n, m in enumerate(merged):
            cid = taken.get(n) or _fresh_id(m.core, offset)
            born[n] = cid
            out[cid] = m
            rows = {x["ref"]: x for x in m.rows(w)}
            proof = self._proof(w, m)
            if cid not in old:
                subs.append(Submission("EntityResolved", {"resolved_entity_id": cid, "version": 1, "members": list(rows.values()),
                                                          "confidence": self._confidence(m)}, now, "inferred",
                                       confidence=self._confidence(m), derived_from=proof))
        for cid, c in sorted(old.items()):
            heirs = [born[n] for n, m in enumerate(merged) if m.core & c.refs("core") and born[n] != cid]
            new = next((m for n, m in enumerate(merged) if born[n] == cid), None)
            rows = {x["ref"]: x for x in new.rows(w)} if new else {}
            before = {ref: (conf, tier) for ref, conf, tier in c.members}
            added = [rows[x] for x in sorted(set(rows) - set(before))]
            removed = [{"ref": x, "c": before[x][0], "tier": before[x][1], "basis_families": []} for x in sorted(set(before) - set(rows))]
            moved = [{"ref": x, "from_tier": before[x][1], "to_tier": rows[x]["tier"]} for x in sorted(set(rows) & set(before))
                     if before[x][1] != rows[x]["tier"]]
            if not (added or removed or moved):
                continue                                          # c moving inside a tier is not a revision
            reason = "split" if heirs and new else "merged" if heirs else "members_changed"
            subs.append(Submission("EntityResolutionRevised", {
                "resolved_entity_id": cid, "previous_version": c.version, "new_version": c.version + 1, "added_members": added,
                "removed_members": removed, "tier_changes": moved, "reason_code": reason, **({"successor_ids": heirs} if heirs else {})},
                now, "inferred", confidence=self._confidence(new) if new else "0", derived_from=self._proof(w, new, c)))
        for k in range(0, len(subs), 200):
            self.led.append(subs[k:k + 200], self.who)
        return out

    @staticmethod
    def _confidence(m: Resolved) -> str:
        """The weakest core member: a cluster is as sure as its least sure part."""
        return min((x.c for x in m.members.values() if x.tier == "core"), key=Fraction)

    @staticmethod
    def _proof(w: World, m: Resolved | None, c: Cluster | None = None) -> list[str]:
        refs = set(m.members) if m else set(c.refs("core"))
        out = {w.evidence["party:" + x] for x in refs if "party:" + x in w.evidence}
        out |= {ev for acc, ev in w.device_evidence if w.holder(acc) in refs}
        return sorted(out)

