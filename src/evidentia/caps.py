"""The population caps of part 7 section 4: how many subjects the institution may read each month.

A subject is a Party, or an external account not resolved to one. A period is a calendar month of `recorded_at`.
Each meter counts a subject once a period however many cases it is in, and nothing is given back (4.1). The meters
are replayed from the ledger; the write gate refuses an open case once a meter that applies to it is full (7.C1),
a weak sealed case once the sealed meter or its third for weak triggers is full (7.C6), and a loosening policy
with an early effective date once a meter reached 80% (7.C7). No pack name is written here (10.N6).
"""

from __future__ import annotations

import weakref
from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction
from math import ceil

from .canon import fmt_time, parse_time
from .detect import policy_in_force
from .ledger import Ledger, Submission
from .network import recorded_clusters

TOTAL, PER_PACK, HUMAN, VICTIM, SEALED, INBOUND = ("total", "per_pack", "human_request", "victim_report", "sealed",
                                                   "inbound_trace")
UNCLASSIFIED = "unclassified"
WEAK = "weak"                                   # the cap_scope of the weak triggers' third of the sealed meter
ROOT_METER = {"human_request": HUMAN, "victim_report": VICTIM, "inbound_trace": INBOUND}
WEAK_TRIGGERS = frozenset({"human_request", "victim_report"})
TWO_PERSON = frozenset({"sealed_escalation"})   # opened by two drawn people: not stopped by a full meter (7.C5)
REPLAYED = frozenset({"CaseOpened", "CaseStatusChanged", "CaseClosed", "CaseScopeChanged", "EntityResolutionRevised",
                      "RecordAccessed"})        # the only events the meters move on


@dataclass(frozen=True)
class CapPolicy:
    """Section 4.3: each cap is max(floor; share of active customers). Read from the policy when present."""
    total: tuple[int, Fraction] = (100, Fraction(2, 1000))
    human_request: tuple[int, Fraction] = (5, Fraction(1, 10000))
    victim_report: tuple[int, Fraction] = (20, Fraction(5, 10000))
    sealed: tuple[int, Fraction] = (300, Fraction(1, 100))
    inbound_trace: tuple[int, Fraction] = (20, Fraction(1, 10000))
    weak_share: Fraction = Fraction(1, 3)
    pack_floor: Fraction = Fraction(10, 100)
    pack_floor_total: Fraction = Fraction(1, 2)
    unclassified_floor: Fraction = Fraction(10, 100)
    active_days: int = 90
    warn: Fraction = Fraction(80, 100)

    @classmethod
    def of(cls, values: dict) -> CapPolicy:
        """Keys `cap.<kind>.min` and `cap.<kind>.share` override the table."""
        kw = {}
        for k in (TOTAL, HUMAN, VICTIM, SEALED, INBOUND):
            lo, share = getattr(cls, k)
            kw[k] = (int(values.get(f"cap.{k}.min", lo)), Fraction(values.get(f"cap.{k}.share", share)))
        return cls(**kw)


def period(us: int) -> str:
    return fmt_time(us)[:7]


def period_start(p: str) -> int:
    return parse_time(f"{p}-01T00:00:00.000000Z")


def next_period(p: str) -> str:
    y, m = int(p[:4]), int(p[5:7])
    return f"{y + m // 12:04d}-{m % 12 + 1:02d}"


def _offset_at(led: Ledger, us: int, upto: int) -> int:
    row = led.db.execute("SELECT MAX(ledger_offset) FROM events WHERE ledger_offset <= ? AND recorded_at < ?",
                         (upto, us)).fetchone()
    return row[0] or 0


_active: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()   # ledger -> (offset, start, days) -> count


def active_customers(led: Ledger, p: str, offset: int, days: int = 90) -> int:
    """Parties with a completed transfer in the `days` before the period began, fixed at its start (4.3).
    The count is a function of the world at the period's start offset, which the ledger never changes, so it is
    counted once per ledger and kept: the meters ask for it at every gate check."""
    start = period_start(p)
    key = (_offset_at(led, start, offset), start, days)
    kept = _active.setdefault(led, {})
    if key not in kept:
        kept[key] = _count_active(led, *key)
    return kept[key]


def _count_active(led: Ledger, at: int, start: int, days: int) -> int:
    from .world import World
    w = World.at(led, at)
    since = start - days * 86_400_000_000
    out: set[str] = set()
    for t in w.transfers.values():
        if since <= t.at < start:
            for end in (t.frm, t.to):
                h = w.holder(end)
                if h is not None and not w.is_internal(end):
                    out.add(h)
    return len(out)


def _cap(rule: tuple[int, Fraction], active: int) -> int:
    lo, share = rule
    return max(lo, ceil(share * active))


# ---------- what each case counts against ----------

@dataclass
class _Case:
    meters: set[tuple[str, str | None]]
    cluster: str
    read_mode: str
    seen: set[str]                  # subjects already counted for this case, this period


class Meters:
    """The meters of one period, replayed from the ledger up to an offset."""

    def __init__(self, led: Ledger, offset: int, p: str | None = None, policy: CapPolicy | None = None):
        self.led, self.offset = led, offset
        head = led.db.execute("SELECT MAX(recorded_at) FROM events WHERE ledger_offset <= ?", (offset,)).fetchone()[0]
        self.p = p or period(head or 0)
        _, values = policy_in_force(led, offset, head or 0)
        self.policy = policy or CapPolicy.of(values)
        self.active = active_customers(led, self.p, offset, self.policy.active_days)
        self.used: dict[tuple[str, str | None], set[str]] = defaultdict(set)
        self.packs = sorted({e["payload"]["typology_id"] for e in led.scan(1, offset, "TypologyPublished")
                             if e.get("payload")} | {e["payload"]["typology_id"] for e in led.scan(1, offset, "AlertRaised")
                                                     if e.get("payload") and e["payload"].get("typology_id")})
        self._replay()

    # -- subjects --
    def _subject(self, ref: str) -> str:
        a = self._accounts.get(ref)
        return a if a is not None else ref

    def _members(self, cluster_id: str, at: int) -> set[str]:
        c = recorded_clusters(self.led, at).get(cluster_id)
        return {self._subject(r) for r, _, _ in c.members} if c else set()

    # -- which meters --
    def meters_of(self, opened: dict, at: int) -> set[tuple[str, str | None]]:
        """The meters an open case counts against: total, its pack's (an alert's typology, else unclassified),
        and the meter of its root trigger, followed through sealed escalations and linked cases (7.C2)."""
        out: set[tuple[str, str | None]] = {(TOTAL, None)}
        root = self._root(opened, at)
        if root["trigger_kind"] == "alert":
            out.add((PER_PACK, self._pack_of(root["trigger_ref"], at)))
        m = ROOT_METER.get(root["trigger_kind"])
        if m is not None:
            out.add((m, None))
        return out

    def _root(self, opened: dict, at: int) -> dict:
        seen = set()
        cur = opened
        while cur["trigger_kind"] in ("sealed_escalation", "linked_case") and cur["case_id"] not in seen:
            seen.add(cur["case_id"])
            prev = self._opened_by_ref(cur["trigger_ref"], at)
            if prev is None:
                break
            cur = prev
        return cur

    def _opened_by_ref(self, ref: str, at: int) -> dict | None:
        """trigger_ref names an event of the earlier case (its closing, or its opening)."""
        e = self.led.get(ref)
        if e is None:
            return None
        p = e.get("payload") or {}
        for cid in (p.get("case_id"), p.get("case_a"), p.get("case_b")):     # CasesLinked names two cases
            if cid in self._opened:
                return self._opened[cid]
        return None

    def _pack_of(self, alert_ref: str, at: int) -> str:
        e = self.led.get(alert_ref)
        p = (e or {}).get("payload") or {}
        return p.get("typology_id") or UNCLASSIFIED

    # -- replay --
    def _replay(self) -> None:
        from .world import World
        w = World.at(self.led, self.offset)
        self._accounts = {a: v["holder_party_id"] for a, v in w.accounts.items() if v.get("holder_party_id")}
        known = self._subjects_of(w)
        start = fmt_time(period_start(self.p))
        end = fmt_time(period_start(next_period(self.p)))
        self._opened: dict[str, dict] = {}
        cases: dict[str, _Case] = {}
        for e in self.led.scan(1, self.offset, REPLAYED):
            p = e.get("payload")
            if p is None:
                continue
            t, at = e["type"], e["ledger_offset"]
            here = start <= e["recorded_at"] < end
            if t == "CaseOpened":
                self._opened[p["case_id"]] = p
                cl = p["subject_cluster_ref"].split("@", 1)[0]
                if p["read_mode"] == "open":
                    cases[p["case_id"]] = _Case(self.meters_of(p, at), cl, "open", set())
                    if here:
                        self._count(cases[p["case_id"]], self._members(cl, at))
                elif here:
                    sub = WEAK if p["trigger_kind"] in WEAK_TRIGGERS else None
                    for s in self._members(cl, at):
                        self.used[(SEALED, None)].add(s)
                        if sub:
                            self.used[(SEALED, sub)].add(s)
            elif t == "CaseStatusChanged" and p.get("read_mode") == "open" and p["case_id"] in self._opened:
                op = self._opened[p["case_id"]]
                cl = op["subject_cluster_ref"].split("@", 1)[0]
                c = cases.setdefault(p["case_id"], _Case(self.meters_of(op, at), cl, "open", set()))
                c.read_mode = "open"
                if here:                                                   # Z2: every member (4.1)
                    self._count(c, self._members(cl, at))
            elif t == "CaseClosed":
                cases.pop(p["case_id"], None)
            elif here and t == "CaseScopeChanged" and p["case_id"] in cases:
                self._count(cases[p["case_id"]], {self._subject(a["ref"]) for a in p["added_refs"]})
            elif here and t == "EntityResolutionRevised":
                new = {self._subject(m["ref"]) for m in p["added_members"]}
                for c in cases.values():
                    if c.cluster == p["resolved_entity_id"]:
                        self._count(c, new)
            elif here and t == "RecordAccessed" and p.get("case_id") in cases:
                c = cases[p["case_id"]]
                if not c.seen:                                             # a case carried over: its first read
                    self._count(c, self._members(c.cluster, at))
                self._count(c, {self._subject(r) for r in p["refs"] if r in known})

    @staticmethod
    def _subjects_of(w) -> set[str]:
        """What a revealed counterparty may be (4.1): a party, an account, or an external end of a transfer."""
        ext = {end for t in w.transfers.values() for end in (t.frm, t.to) if not end.startswith(("acc:", "mer:"))}
        return set(w.parties) | set(w.accounts) | ext

    def _count(self, c: _Case, subjects: set[str]) -> None:
        c.seen |= subjects
        for m in c.meters:
            self.used[m] |= subjects

    # -- caps --
    def caps(self) -> dict[tuple[str, str | None], int]:
        pol, n = self.policy, self.active
        total = _cap(pol.total, n)
        out = {(TOTAL, None): total, (HUMAN, None): _cap(pol.human_request, n),
               (VICTIM, None): _cap(pol.victim_report, n), (SEALED, None): _cap(pol.sealed, n),
               (INBOUND, None): _cap(pol.inbound_trace, n)}
        out[(SEALED, WEAK)] = int(out[(SEALED, None)] * pol.weak_share)
        for pk, cap in self.pack_caps(total).items():
            out[(PER_PACK, pk)] = cap
        return out

    def floors(self, total: int) -> dict[str, int]:
        pol = self.policy
        k = len(self.packs)
        share = min(pol.pack_floor, pol.pack_floor_total / k) if k else Fraction(0)
        out = {pk: int(share * total) for pk in self.packs}
        out[UNCLASSIFIED] = int(pol.unclassified_floor * total)
        return out

    def pack_caps(self, total: int) -> dict[str, int]:
        """Each pack (and "unclassified") has its floor; the rest of the total cap is shared (4.3)."""
        fl = self.floors(total)
        shared = max(0, total - sum(fl.values()))
        over = {pk: max(0, len(self.used[(PER_PACK, pk)]) - f) for pk, f in fl.items()}
        return {pk: f + max(0, shared - (sum(over.values()) - over[pk])) for pk, f in fl.items()}

    def level(self, m: tuple[str, str | None]) -> tuple[int, int]:
        return len(self.used.get(m, ())), self.caps().get(m, 0)

    def full(self, m: tuple[str, str | None]) -> bool:
        used, cap = self.level(m)
        return used >= cap

    def blocking(self, opened: dict, at: int) -> list[tuple[str, str | None]]:
        """7.C1 and 7.C6: the meters that stop this case, checked before it counts. Empty: it may open."""
        if opened["read_mode"] == "open":
            if opened["trigger_kind"] in TWO_PERSON:
                return []
            return sorted((m for m in self.meters_of(opened, at) if self.full(m)), key=str)
        if opened["trigger_kind"] == "random_sample":
            return []                                                 # the committed sample is kept apart
        ms = [(SEALED, None)] + ([(SEALED, WEAK)] if opened["trigger_kind"] in WEAK_TRIGGERS else [])
        return [m for m in ms if self.full(m)]

    def reached(self) -> list[dict]:
        """PopulationCapReached payloads due now: each (period, meter, level) once (7.C8)."""
        done = {(p["period"], p["cap_kind"], p.get("cap_scope"), p["level"])
                for e in self.led.scan(1, self.offset, "PopulationCapReached") if (p := e.get("payload"))}
        out = []
        for m, cap in sorted(self.caps().items(), key=lambda x: (x[0][0], x[0][1] or "")):
            used = len(self.used.get(m, ()))
            for lv, mark in (("80", self.policy.warn), ("100", Fraction(1))):
                if cap and used >= mark * cap and (self.p, m[0], m[1], lv) not in done:
                    p = {"period": self.p, "cap_kind": m[0], "level": lv, "used": used, "cap": cap}
                    if m[1] is not None:
                        p["cap_scope"] = m[1]
                    out.append(p)
        return out


def record_reached(led: Ledger, now: str, who) -> list[dict]:
    """Write the PopulationCapReached due at the head (7.C8). They carry no reference."""
    m = Meters(led, led.head()["ledger_offset"])
    ref, _ = policy_in_force(led, led.head()["ledger_offset"], parse_time(now))
    subs = [Submission("PopulationCapReached", p | {"policy_version": ref}, now, "observed") for p in m.reached()]
    if subs:
        led.append(subs, who)
    return [s.payload for s in subs]


def _head_period(led: Ledger, offset: int) -> str | None:
    head = led.db.execute("SELECT MAX(recorded_at) FROM events WHERE ledger_offset <= ?", (offset,)).fetchone()[0]
    return period(head) if head is not None else None


def warned(led: Ledger, offset: int) -> bool:
    """Some meter has reached 80% in the current period (7.C4, 7.C7)."""
    p = _head_period(led, offset)
    return any(e["payload"]["period"] == p for e in led.scan(1, offset, "PopulationCapReached") if e.get("payload"))


# ---------- write gates ----------

def case_gate(policy: CapPolicy | None = None):
    def gate(p: dict, who, led: Ledger) -> list[str]:
        off = led.head()["ledger_offset"]
        m = Meters(led, off, policy=policy)
        return [f"population cap full: {k}{':' + s if s else ''} (7.C1, 7.C6)" for k, s in m.blocking(p, off)]
    return gate


def policy_gate(p: dict, who, led: Ledger) -> list[str]:
    """7.C7: from a meter's 80% to the end of the period, a loosening takes effect two periods on at the earliest."""
    if p["change_kind"] != "loosen":
        return []
    off = led.head()["ledger_offset"]
    now_p = _head_period(led, off)
    if now_p is None or not warned(led, off):
        return []
    earliest = period_start(next_period(next_period(now_p)))
    if parse_time(p["effective_from"]) < earliest:
        return [f"a loosening after a population cap warning takes effect from {fmt_time(earliest)[:10]} (7.C7)"]
    return []


SCOPE_AUTO_MIN = 5
SCOPE_AUTO_SHARE = Fraction(1, 2)


def scope_limit(initial: int, values: dict) -> int:
    """policy.scope_auto_max = max(5; 50% of the case's first accounts), for the whole case (section 7)."""
    lo = int(values.get("scope_auto_max.min", SCOPE_AUTO_MIN))
    share = Fraction(values.get("scope_auto_max.share", SCOPE_AUTO_SHARE))
    return max(lo, ceil(share * initial))


def scope_gate(p: dict, who, led: Ledger) -> list[str]:
    """Section 7: `cumulative_added` counts every account ever added (a removal gives nothing back); past the limit a
    person other than the requester approves; a sealed case does not widen past it."""
    off = led.head()["ledger_offset"]
    evs = [e for e in led.scan(1, off, ("CaseOpened", "CaseScopeChanged", "CaseStatusChanged"))
           if e.get("payload") and e["payload"].get("case_id") == p["case_id"]]
    opened = next((e["payload"] for e in evs if e["type"] == "CaseOpened"), None)
    if opened is None:
        return ["no such case"]
    before = max([e["payload"]["cumulative_added"] for e in evs if e["type"] == "CaseScopeChanged"] or [0])
    bad = []
    if p["cumulative_added"] != before + len(p["added_refs"]):
        bad.append(f"cumulative_added must be {before + len(p['added_refs'])}")
    _, values = policy_in_force(led, off, parse_time(p.get("at", fmt_time(led.clock.now_us()))))
    limit = scope_limit(len(opened["scope"]["accounts"]), values)
    if p["cumulative_added"] > limit and p["added_refs"]:
        mode = opened["read_mode"]
        for e in evs:
            if e["type"] == "CaseStatusChanged" and e["payload"].get("read_mode"):
                mode = e["payload"]["read_mode"]
        if mode == "sealed":
            bad.append(f"a sealed case does not widen past {limit} added accounts (section 7)")
        elif not p.get("approved_by") or p["approved_by"] == p["requested_by"]:
            bad.append(f"past {limit} added accounts a person other than the requester approves (section 7)")
    return bad


def gates(policy: CapPolicy | None = None) -> dict:
    """The write gates of this module, by event type, for `Ledger(gates=...)`."""
    return {"CaseOpened": case_gate(policy), "PolicyVersionActivated": policy_gate, "CaseScopeChanged": scope_gate}
