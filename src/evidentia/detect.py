"""The detection layer (part 6 section 1).

Two kinds of detector run here: the rule detectors of the packs in force, read from DetectorRuleActivated (6.D1),
and the core's pattern-free anomaly detectors a1–a7. Step 1 scans accounts with cheap filters; step 2 resolves the
cluster behind every account that passed, adds every cluster already on record (6.D2), and measures again on the
cluster. Only step 2 writes AlertRaised, with the cluster at its version as subject (6.D3).

No detector reads the text of a transfer (6.D6): the world model does not load it. Payers and payees linked to
the account or the cluster are dropped before anything is counted (6.D7). The core knows no pack by name: a pack
detector is run through the pack's own `measure(view)` and the expression its package declares.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from fractions import Fraction

from .canon import content_hash, fmt_time, parse_time
from .claims import NE, TRUE, Policy, combine, compare, sensitive, trend
from .cluster import ClusterService
from .ledger import Identity, Ledger, Submission
from .network import Cluster, Network, recorded_clusters
from .packapi import View
from .packs import MET, Cmp, Pack, detector_payloads, leaves, read_indicator
from .params import Params
from .predicates import Registry
from .world import DAY_US, World, period_of

SYSTEM = Identity("system", "detection", "detection")
BANDS = (Fraction(9, 10), Fraction(99, 100), Fraction(999, 1000))      # 6.D5


@dataclass(frozen=True)
class Settings:
    """Numbers of part 6 sections 1 and 9. They move under the policy set; calibrated on tuning seeds."""
    scan_burst: int = 20                              # 6.D2
    realert_days: int = 28                            # 6.D5
    triage_sla_days: int = 2                          # 1.4
    window_days: int = 28                             # a2, a3, a7
    unusual: Fraction = Fraction(995, 1000)           # a1, a2, a3, a7
    rare: Fraction = Fraction(999, 1000)              # a5
    many: int = 30                                    # a2, a3
    cycle_share: Fraction = Fraction(30, 100)         # a4
    cycle_min: int = 5
    growth_min: Fraction = Fraction(10, 100)          # a6
    new_min: int = 20
    growth_periods: int = 4
    baseline_weeks: int = 8                           # a1
    night_from: int = 23                              # a7: 23:00–05:00 local time
    night_to: int = 5
    utc_offset_hours: int = 7
    calendar_kinds: frozenset[str] = frozenset({"holiday", "payday"})
    coverage_min: Fraction = Fraction(70, 100)        # part 3 section 4
    retention_days: int = 5 * 365


ANOMALY = ("core.a1_lech_chinh_minh", "core.a2_nhieu_vao_mot", "core.a3_mot_ra_nhieu", "core.a4_chu_trinh",
           "core.a5_chung_ha_tang", "core.a6_tang_truong", "core.a7_nhip_la")


def anomaly_definition(rule_id: str, s: Settings | None = None) -> dict:
    """What DetectorRuleActivated pins for a core anomaly detector: its measure and its numbers."""
    s = s or Settings()
    nums = {"unusual": str(s.unusual), "rare": str(s.rare), "many": str(s.many), "window_days": str(s.window_days),
            "cycle": f"{s.cycle_share}/{s.cycle_min}", "growth": f"{s.growth_min}/{s.new_min}/{s.growth_periods}",
            "baseline_weeks": str(s.baseline_weeks), "night": f"{s.night_from}-{s.night_to}+{s.utc_offset_hours}"}
    return {"measure": rule_id.split(".", 1)[1], "numbers": content_hash(nums)}


def band(score: Fraction) -> int:
    return sum(1 for b in BANDS if score >= b)


def percentile(x: Fraction | int, peers: list) -> Fraction:
    """Share of the peer group strictly below x; the unit itself is in the group."""
    return Fraction(sum(1 for p in peers if p < x), len(peers)) if peers else Fraction(0)


# ---------- what is in force (6.D1) ----------

@dataclass(frozen=True)
class Rule:
    rule_id: str
    version: int
    kind: str
    typology_id: str | None
    definition: dict


def rules_in_force(led: Ledger, offset: int) -> dict[str, Rule]:
    """The latest DetectorRuleActivated of each rule at the offset. DetectorRuleProposed is never read."""
    out: dict[str, Rule] = {}
    for e in led.scan(1, offset, "DetectorRuleActivated"):
        p = e["payload"]
        if p["rule_id"] not in out or p["version"] >= out[p["rule_id"]].version:
            out[p["rule_id"]] = Rule(p["rule_id"], p["version"], p["detector_kind"], p.get("typology_id"),
                                     dict(p["definition"]))
    return out


def activation_in_force(led: Ledger, offset: int, now_us: int) -> dict | None:
    """The PolicyVersionActivated in force: the latest whose effective_from has come."""
    best = None
    for e in led.scan(1, offset, "PolicyVersionActivated"):
        p = e["payload"]
        if p["effective_from"] <= fmt_time(now_us):
            best = p
    return best


def policy_in_force(led: Ledger, offset: int, now_us: int) -> tuple[str | None, dict]:
    """The policy version in force and its values."""
    best = activation_in_force(led, offset, now_us)
    return (best["policy_version"], dict(best["values"])) if best else (None, {})


def calendar_days(led: Ledger, offset: int, kinds: frozenset[str]) -> set[date]:
    """Days inside a public calendar event (holiday, payday): left out of the windows that are compared."""
    out: set[date] = set()
    for e in led.scan(1, offset, "ExternalEventPublished"):
        p = e["payload"]
        if p["event_kind"] not in kinds:
            continue
        d, end = date.fromisoformat(p["starts_at"][:10]), date.fromisoformat(p["ends_at"][:10])
        while d <= end:
            out.add(d)
            d += timedelta(days=1)
    return out


# ---------- step 1: accounts ----------

@dataclass
class Measures:
    """One unit's anomaly measures (an account at step 1, a cluster at step 2)."""
    payers: int = 0                    # a2: unlinked payers in the window
    payees: int = 0                    # a3: unlinked payees in the window
    cycle: Fraction = Fraction(0)      # a4: share of money out that came back
    cycle_n: int = 0
    infra: int = 0                     # a5: accounts sharing a device or an onboarding group
    new_series: list = field(default_factory=list)   # a6: (period, new unlinked payers), finished periods
    night: Fraction = Fraction(0)      # a7
    drift: Fraction | None = None      # a1


def party_links(w: World, p: Params) -> dict[str, set[str]]:
    """party -> parties sharing an identifier with it (part 2 section 3.2), public machines left out."""
    g: dict[str, set[str]] = defaultdict(set)
    for kind in w.identifiers(p.shared_id_max).values():
        for ps in kind.values():
            for a in ps:
                g[a] |= ps - {a}
    return g


def onboarding_group(w: World, acc: str) -> str | None:
    """A branch, agent or staff point is its own group; a digital opening is the device of its first session."""
    a = w.accounts.get(acc)
    if a is None:
        return None
    pt = w.points.get(a["onboarding_point_id"], {})
    if pt.get("point_kind", "digital") != "digital":
        return "pt:" + a["onboarding_point_id"]
    devs = sorted((s["at"], s["device"]) for s in w.sessions if s["account"] == acc)
    bound = sorted(d for d, accs in w.devices.items() if acc in accs)
    dev = devs[0][1] if devs else (bound[0] if bound else None)
    return "dev:" + dev if dev else None


def peer_key(w: World, acc: str) -> tuple:
    """Account type, verified activity of the holder, age band (part 3 section 2.1)."""
    a = w.accounts[acc]
    holder = a["holder_party_id"]
    acts = sorted({v.get("activity_kind") or "" for _, v in w.verified.get(holder, []) if v.get("result") == "match"})
    age = (w.today - date.fromisoformat(fmt_time(a["at"])[:10])).days
    return (a["account_type"], tuple(x for x in acts if x), "lt90" if age < 90 else "90_365" if age <= 365 else "gt365")


class Scanner:
    """Measures for every customer account, and the same measures on a cluster."""

    def __init__(self, w: World, p: Params, s: Settings, skip_days: set[date], drift: dict[str, Fraction]):
        self.w, self.p, self.s = w, p, s
        self.skip = skip_days
        self.links = party_links(w, p)
        self.drift = drift
        self.end = w.today
        self.start = w.today - timedelta(days=s.window_days)
        self.done = period_of(w.today, p.period_days) - 1          # the running period is not judged
        groups: dict[str, set[str]] = defaultdict(set)
        for acc in w.accounts:
            for g in [onboarding_group(w, acc)] + [d for d, accs in w.devices.items() if acc in accs]:
                if g:
                    groups[g if g.startswith(("pt:", "dev:")) else "dev:" + g].add(acc)
        self.infra_of: dict[str, int] = {}
        for acc in w.accounts:
            mates: set[str] = set()
            for accs in groups.values():
                if acc in accs and len(accs) > 1:
                    mates |= accs
            self.infra_of[acc] = len(mates - {acc})

    def customers(self) -> list[str]:
        return sorted(a for a in self.w.accounts if not self.w.is_internal(a))

    def linked(self, party: str | None, owners: set[str]) -> bool:
        return party is None or party in owners or bool(self.links.get(party, set()) & owners)

    def in_window(self, d: date) -> bool:
        return self.start < d <= self.end and d not in self.skip

    def local_hour(self, at_us: int) -> int:
        return (at_us // 3_600_000_000 + self.s.utc_offset_hours) % 24

    def measure(self, accs: set[str], owners: set[str], unit_of: Callable[[str | None], str | None]) -> Measures:
        """The measures of a set of accounts held by `owners`. `unit_of` names the counterparty of an end."""
        w, s = self.w, self.s
        m = Measures()
        payers, payees = set(), set()
        night = total = 0
        firsts: dict[str, int] = {}
        ins = [f for a in sorted(accs) for f in w.flows_to.get(a, []) if f.frm not in accs]
        outs = [f for a in sorted(accs) for f in w.flows_from.get(a, []) if f.to not in accs]
        for f in sorted(ins, key=lambda f: (f.at, f.in_id or "")):
            u = unit_of(f.frm)
            party = w.holder(f.frm) if f.frm in w.accounts else u
            if u is None or self.linked(party, owners):
                continue
            firsts.setdefault(u, period_of(f.date, self.p.period_days))
            if self.in_window(f.date):
                payers.add(u)
        for f in outs:
            u = unit_of(f.to)
            party = w.holder(f.to) if f.to in w.accounts else u
            if u is not None and not self.linked(party, owners) and self.in_window(f.date):
                payees.add(u)
        for f in ins + outs:
            if self.in_window(f.date):
                total += f.amount
                h = self.local_hour(f.at)
                if h >= s.night_from or h < s.night_to:
                    night += f.amount
        m.payers, m.payees = len(payers), len(payees)
        m.night = Fraction(night, total) if total else Fraction(0)
        per: dict[int, int] = defaultdict(int)
        for k in firsts.values():
            per[k] += 1
        if firsts:
            m.new_series = [(k, per.get(k, 0)) for k in range(min(firsts.values()), self.done + 1)]
        m.infra = max((self.infra_of.get(a, 0) for a in accs), default=0)
        ds = [self.drift[a] for a in accs if a in self.drift]
        m.drift = max(ds) if ds else None
        return m

    def account(self, acc: str) -> Measures:
        holder = self.w.holder(acc)
        owners = {holder} if holder else set()

        def unit_of(end):
            if end is None or self.w.is_internal(end):
                return None
            return self.w.holder(end) or end
        m = self.measure({acc}, owners, unit_of)
        if owners and len(self.w.flows_from.get(acc, [])) >= self.s.cycle_min:
            net = Network(self.w, Cluster.of(f"acct:{acc}", 1, [{"ref": acc, "c": "0.95", "tier": "core"}]),
                          params=self.p)
            m.cycle, m.cycle_n = cycle_of(net, self)
        return m

    def cluster(self, net: Network) -> Measures:
        accs = net.inside()
        owners = {self.w.holder(a) for a in net.inside("broad") if self.w.holder(a)}
        owners |= {p for p in net.broad_parties}

        m = self.measure(accs, owners, net.unit)                # measure() drops what is linked to the owners
        m.cycle, m.cycle_n = cycle_of(net, self)
        return m


def cycle_of(net: Network, sc: Scanner) -> tuple[Fraction, int]:
    """a4: money that came back to the unit within k_hops, over money out, in the window."""
    out = sum(f.amount for f in net.paid_out if sc.in_window(f.date))
    back = [(i, x) for i, x in net.circulating.items() if x > 0 and i in net.w.transfers
            and sc.in_window(net.w.transfers[i].date)]
    return (Fraction(min(sum(x for _, x in back), out), out) if out else Fraction(0)), len(back)


def growing(series: list[tuple[int, int]], s: Settings) -> bool:
    """a6 and the burst: new payers trend up by ≥ growth_min a period, with ≥ new_min in the last periods."""
    if sum(n for _, n in series[-s.growth_periods:]) < s.new_min:
        return False
    return trend([(k, Fraction(n)) for k, n in series], True, s.growth_min) == TRUE


# ---------- the anomaly detectors ----------

def anomalies(m: Measures, peers: dict[str, list], s: Settings) -> dict[str, Fraction]:
    """Which core anomaly detectors fire on these measures, with their score (percentile in the peer group)."""
    out: dict[str, Fraction] = {}
    pct = {k: percentile(getattr(m, k), peers.get(k, [])) for k in ("payers", "payees", "infra", "night")}
    if m.drift is not None and peers.get("drift"):
        pct["drift"] = percentile(m.drift, peers["drift"])
        if pct["drift"] >= s.unusual:
            out["core.a1_lech_chinh_minh"] = pct["drift"]
    if m.payers >= s.many and pct["payers"] >= s.unusual:
        out["core.a2_nhieu_vao_mot"] = pct["payers"]
    if m.payees >= s.many and pct["payees"] >= s.unusual:
        out["core.a3_mot_ra_nhieu"] = pct["payees"]
    if m.cycle >= s.cycle_share and m.cycle_n >= s.cycle_min:
        out["core.a4_chu_trinh"] = percentile(m.cycle, peers.get("cycle", [])) if peers.get("cycle") else m.cycle
    if m.infra > 0 and pct["infra"] >= s.rare:
        out["core.a5_chung_ha_tang"] = pct["infra"]
    if growing(m.new_series, s):
        total = sum(n for _, n in m.new_series[-s.growth_periods:])
        out["core.a6_tang_truong"] = percentile(total, peers.get("new_recent", [])) if peers.get("new_recent") \
            else Fraction(0)
    if m.night > 0 and pct["night"] >= s.unusual:
        out["core.a7_nhip_la"] = pct["night"]
    return out


def latest_drift(led: Ledger, offset: int, weeks: int) -> dict[str, Fraction]:
    """account -> drift score of its latest baseline that covers at least `weeks` weeks (a1)."""
    out: dict[str, tuple[str, Fraction]] = {}
    for e in led.scan(1, offset, "BehaviorBaselineUpdated"):
        p = e["payload"]
        span = date.fromisoformat(p["window"]["to"][:10]) - date.fromisoformat(p["window"]["from"][:10])
        if span.days < 7 * weeks:
            continue
        if p["account_id"] not in out or p["window"]["to"] >= out[p["account_id"]][0]:
            out[p["account_id"]] = (p["window"]["to"], Fraction(p["drift_score"]))
    return {a: x for a, (_, x) in out.items()}


# ---------- pack rule detectors ----------

@dataclass(frozen=True)
class PackRun:
    """A pack file and its loaded code, as the frame hands them to the detection layer."""
    pack: Pack
    code: object


def _value(values: dict, c) -> object:
    v = values.get(c.term.predicate)
    v = getattr(v, "value", v)
    if c.term.field and isinstance(v, dict):
        v = v.get(c.term.field)
    return v


def _leaf(values: dict, c, policy_values: dict) -> str:
    v = _value(values, c)
    if v is None:
        return NE
    if isinstance(v, tuple):                                  # a pack's ratio interval: (low, high)
        v = {"all": v}
    try:
        return compare(v, c.op, c.threshold, Policy(values=policy_values))
    except KeyError:
        return NE                                             # a policy name with no value in force


def evaluate(expr, values: dict, policy_values: dict) -> str:
    if isinstance(expr, Cmp):
        return _leaf(values, expr, policy_values)
    return combine(expr.op, [evaluate(a, values, policy_values) for a in expr.args])


def indicator_state(pack: Pack, iid: str, values: dict, policy_values: dict, s: Settings) -> str:
    """Part 6 section 3.2 on measured values: n_min from the counts the measures report, coverage from theirs."""
    ind = pack.indicators[iid]
    reg = Registry()
    reg.add_pack(pack.typology_id, pack.predicates)
    expr = evaluate(ind.expr, values, policy_values)
    pre = evaluate(ind.precondition, values, policy_values) if ind.precondition is not None else None
    ne_when = evaluate(ind.not_evaluable_when, values, policy_values) if ind.not_evaluable_when is not None else None
    counts: dict = {}
    covs = []
    for c in leaves(ind.expr):
        v = values.get(c.term.predicate)
        counts |= dict(getattr(v, "n", {}) or {})
        if getattr(v, "coverage", None) is not None:
            covs.append(v.coverage)
    enough = all(counts.get(k, 0) >= int(n) for k, n in (ind.n_min or {}).items())
    covered = (min(covs) >= s.coverage_min) if covs else None
    spec = [reg.specs.get(c.term.predicate) for c in leaves(ind.expr)]
    touchy = any(sp is not None and sensitive(sp, c.op) for sp, c in zip(spec, leaves(ind.expr), strict=True))
    return read_indicator(ind, expr=expr, precondition=pre, ne_when=ne_when, enough=enough, covered=covered,
                          sensitive_leaf=touchy)


def core_values(net: Network, sc: Scanner) -> dict:
    """The core predicates a detector expression may name, measured on the cluster at step 2."""
    m = sc.cluster(net)
    return {"new_payer_series": m.new_series, "count_distinct": m.payers}


def rule_fires(pack: Pack, rule_id: str, values: dict, policy_values: dict, s: Settings) -> bool:
    d = pack.detectors[rule_id]
    if d.expr is not None:
        return evaluate(d.expr, values, policy_values) == TRUE
    return bool(d.indicators) and all(indicator_state(pack, i, values, policy_values, s) == MET
                                      for i in d.indicators)


def strength(pack: Pack, rule_id: str, values: dict) -> Fraction:
    """What the score of a rule detector ranks: the value of its first leaf (a series: its last point; an
    interval: its low end)."""
    d = pack.detectors[rule_id]
    expr = d.expr if d.expr is not None else pack.indicators[d.indicators[0]].expr
    v = _value(values, leaves(expr)[0])
    if isinstance(v, list):
        v = v[-1][1] if v else 0
    if isinstance(v, tuple):
        v = v[0]
    try:
        return Fraction(v)
    except (TypeError, ValueError):
        return Fraction(0)


# ---------- the run ----------

@dataclass(frozen=True)
class Alert:
    alert_id: str
    detector_id: str
    detector_version: int
    detector_kind: str
    typology_id: str | None
    score: Fraction
    cluster: str
    cluster_version: int
    reason_codes: tuple[str, ...]


class Detection:
    """One run of the detection layer over a ledger at an offset."""

    def __init__(self, led: Ledger, packs: dict[str, PackRun] | None = None, params: Params | None = None,
                 settings: Settings | None = None, drop: frozenset[str] = frozenset()):
        """`drop`: accounts and ends left out of the money flow (part 7 section 1)."""
        self.led = led
        self.drop = frozenset(drop)
        self.packs = packs or {}
        self.p = params or Params()
        self.s = settings or Settings()
        self.errors: list[str] = []

    # ----- step 1 -----

    def accounts(self, offset: int) -> tuple[Scanner, dict[str, Measures], dict[tuple, dict[str, list]]]:
        w = World.at(self.led, offset, self.drop)
        sc = Scanner(w, self.p, self.s, calendar_days(self.led, offset, self.s.calendar_kinds),
                     latest_drift(self.led, offset, self.s.baseline_weeks))
        ms = {a: sc.account(a) for a in sc.customers()}
        peers: dict[tuple, dict[str, list]] = defaultdict(lambda: defaultdict(list))
        for a, m in ms.items():
            pk = peer_key(w, a)
            for k in ("payers", "payees", "infra", "night", "cycle"):
                peers[pk][k].append(getattr(m, k))
            peers[pk]["new_recent"].append(sum(n for _, n in m.new_series[-self.s.growth_periods:]))
            if m.drift is not None:
                peers[pk]["drift"].append(m.drift)
        return sc, ms, peers

    def step1(self, offset: int) -> list[str]:
        """Accounts that pass a cheap filter: some anomaly detector fires on the account alone."""
        sc, ms, peers = self.accounts(offset)
        return sorted(a for a, m in ms.items() if anomalies(m, peers[peer_key(sc.w, a)], self.s))

    # ----- step 2 -----

    def propose(self, offset: int, only: set[str] | None = None) -> list[Alert]:
        """Every alert the layer would raise at this offset, before the realert rule. Pure: same offset, same
        alerts (6.T22). `only`: limit to these clusters (a burst run)."""
        rules = rules_in_force(self.led, offset)
        sc, _ms, peers = self.accounts(offset)
        _, policy = policy_in_force(self.led, offset, offset_time(self.led, offset))
        clusters = recorded_clusters(self.led, offset)
        out: list[Alert] = []
        found: list[tuple[str, Cluster, dict]] = []
        for cid, c in sorted(clusters.items()):
            if only is not None and cid not in only:
                continue
            net = Network(sc.w, c, clusters, self.p)
            if not net.inside():
                continue
            m = sc.cluster(net)
            pk = peer_key(sc.w, min(net.inside()))
            for did, score in sorted(anomalies(m, peers[pk], self.s).items()):
                r = rules.get(did)
                if r is None or r.kind != "anomaly":
                    continue
                if r.definition != anomaly_definition(did, self.s):
                    self.errors.append(f"{did}: the definition in force is not the core's")
                    continue
                out.append(self._alert(r, score, c, (did.split(".", 1)[1],), offset))
            found.append((cid, c, self._pack_values(net, sc)))
        for r in sorted(rules.values(), key=lambda r: r.rule_id):
            if r.kind != "rule":
                continue
            run = self._pack_for(r)
            if run is None:
                continue
            fired = [(cid, c, v) for cid, c, v in found if rule_fires(run.pack, r.rule_id, v, policy, self.s)]
            ranks = [strength(run.pack, r.rule_id, v) for _, _, v in found]
            for _, c, v in fired:
                score = percentile(strength(run.pack, r.rule_id, v), ranks)
                out.append(self._alert(r, score, c, (run.pack.detectors[r.rule_id].reason_code,), offset))
        return out

    def _pack_values(self, net: Network, sc: Scanner) -> dict:
        values: dict = {}
        core = None
        for _key, run in sorted(self.packs.items()):
            values |= run.code.measure(View(net))
            core = core or core_values(net, sc)
        return values | (core or {})

    def _pack_for(self, r: Rule) -> PackRun | None:
        key = r.definition.get("pack")
        run = self.packs.get(key)
        if run is None:
            self.errors.append(f"{r.rule_id}: pack {key} is not loaded")
            return None
        pinned = next((d for d in detector_payloads(run.pack, "-", "-") if d["rule_id"] == r.rule_id), None)
        if pinned is None or pinned["definition"] != r.definition:
            self.errors.append(f"{r.rule_id}: the loaded pack is not the one DetectorRuleActivated pinned")
            return None
        return run

    def _alert(self, r: Rule, score: Fraction, c: Cluster, reasons: tuple[str, ...], offset: int) -> Alert:
        day = scan_day(self.led, offset)
        aid = "alert:" + content_hash([r.rule_id, r.version, c.id, c.version, day])[:24]
        return Alert(aid, r.rule_id, r.version, r.kind, r.typology_id, score, c.id, c.version, reasons)

    # ----- 6.D5 and writing -----

    def fresh(self, alerts: list[Alert], offset: int) -> list[Alert]:
        """Drop an alert when the same detector raised one on the same cluster in the last realert_days, unless
        its score is now in a higher band."""
        now = offset_time(self.led, offset)
        since = now - self.s.realert_days * DAY_US
        best: dict[tuple[str, str], int] = {}
        seen_ids: set[str] = set()
        for e in self.led.scan(1, offset, "AlertRaised"):
            p = e.get("payload")
            if p is None:
                continue
            seen_ids.add(p["alert_id"])
            if parse_time(e["recorded_at"]) < since:
                continue
            for ref in p["subject_refs"]:
                k = (p["detector_id"], ref.split("@", 1)[0])
                best[k] = max(best.get(k, -1), band(Fraction(p["score"])))
        out = []
        for a in alerts:
            k = (a.detector_id, a.cluster)
            if a.alert_id in seen_ids or band(a.score) <= best.get(k, -1):
                continue
            out.append(a)
        return out

    def run(self, now: str, only: set[str] | None = None, seeds: list[list[str]] | None = None) -> list[Alert]:
        """Step 1, resolve the clusters, step 2, and write what is fresh."""
        head = self.led.head()["ledger_offset"]
        accs = self.step1(head)
        w = World.at(self.led, head)
        groups = [[w.holder(a)] for a in accs if w.holder(a)] + list(seeds or [])
        if groups or recorded_clusters(self.led, head):
            ClusterService(self.led, self.p).run(groups, now)
        head = self.led.head()["ledger_offset"]
        alerts = self.fresh(self.propose(head, only), head)
        if alerts:
            self.write(alerts, now, head)
        return alerts

    def write(self, alerts: list[Alert], now: str, offset: int) -> None:
        proof = resolution_events(self.led, offset)
        until = fmt_time(parse_time(now) + self.s.retention_days * DAY_US)
        subs = []
        for a in alerts:
            p = {"alert_id": a.alert_id, "detector_id": a.detector_id, "detector_version": a.detector_version,
                 "detector_kind": a.detector_kind, "score": _ratio(a.score),
                 "subject_refs": [f"{a.cluster}@{a.cluster_version}"],
                 "reason_codes": list(a.reason_codes), "key_ref": f"key:{a.alert_id}", "retention_until": until}
            if a.typology_id:
                p["typology_id"] = a.typology_id
            subs.append(Submission("AlertRaised", p, now, "inferred", derived_from=[proof[a.cluster]]))
        self.led.append(subs, SYSTEM)


def _ratio(x: Fraction) -> str:
    """A score as a decimal string with six places, rounded down: the ledger takes no float."""
    q = x.numerator * 10**6 // x.denominator
    return f"{q // 10**6}.{q % 10**6:06d}"


def offset_time(led: Ledger, offset: int) -> int:
    """The recorded time of the event at the offset: the scan's clock comes from the ledger, not the machine."""
    row = led.db.execute("SELECT header FROM events WHERE ledger_offset <= ? ORDER BY ledger_offset DESC LIMIT 1",
                         (offset,)).fetchone()
    return parse_time(json.loads(row[0])["recorded_at"]) if row else 0


def scan_day(led: Ledger, offset: int) -> str:
    return fmt_time(offset_time(led, offset))[:10]


def resolution_events(led: Ledger, offset: int) -> dict[str, str]:
    """cluster -> id of its latest EntityResolved or EntityResolutionRevised, the alert's derived_from."""
    out: dict[str, tuple[int, str]] = {}
    for t in ("EntityResolved", "EntityResolutionRevised"):
        for e in led.scan(1, offset, t):
            k = e["payload"]["resolved_entity_id"]
            if k not in out or e["ledger_offset"] > out[k][0]:
                out[k] = (e["ledger_offset"], e["id"])
    return {k: v[1] for k, v in out.items()}


def burst(led: Ledger, offset: int, day: date, p: Params | None = None, s: Settings | None = None) -> set[str]:
    """6.D2: clusters with ≥ scan_burst new unlinked payers on this day get an extra run."""
    p, s = p or Params(), s or Settings()
    w = World.at(led, offset)
    clusters = recorded_clusters(led, offset)
    out = set()
    for cid, c in clusters.items():
        net = Network(w, c, clusters, p)
        new = 0
        for u, at in net.first_paid.items():
            if not net.linked_to_cluster(u) and date.fromisoformat(fmt_time(at)[:10]) == day:
                new += 1
        if new >= s.scan_burst:
            out.add(cid)
    return out


def overdue(led: Ledger, offset: int, s: Settings | None = None) -> list[str]:
    """1.4: alerts with no AlertTriaged within triage_sla: an alarm, not a silent wait."""
    s = s or Settings()
    now = offset_time(led, offset)
    done = {e["payload"]["alert_id"] for e in led.scan(1, offset, "AlertTriaged") if e.get("payload")}
    return sorted(e["payload"]["alert_id"] for e in led.scan(1, offset, "AlertRaised") if e.get("payload")
                  and e["payload"]["alert_id"] not in done
                  and now - parse_time(e["recorded_at"]) > s.triage_sla_days * DAY_US)
