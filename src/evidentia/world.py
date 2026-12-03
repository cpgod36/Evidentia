"""The observed world at one ledger offset (part 2, sections 1, 3, 4).

Everything here is a pure function of the events up to `offset`: no clock, no randomness, and no
dependence on the order in which world events arrived (2.P1, 1.T9). Only the `world` family and the
two entity-resolution events are read, so nothing that belongs to a case can enter.
"""

from __future__ import annotations

import copy
import json
import sys
import weakref
from bisect import bisect_left, insort
from collections import OrderedDict, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

from .canon import parse_time
from .ledger import Ledger

DAY_US = 86_400_000_000

READ_TYPES = ("PartyRegistered", "KYCVerified", "AccountOpened", "OnboardingPointRegistered", "DeviceBound", "SessionStarted",
              "MerchantOnboarded", "BusinessProfileDeclared", "BusinessProfileVerified", "TransferInitiated", "TransferCompleted",
              "TransferReversed", "InboundTransferReceived", "PostingRecorded")
CLUSTER_TYPES = ("EntityResolved", "EntityResolutionRevised")


def day_of(us: int) -> date:
    return datetime.fromtimestamp(us // 1_000_000, tz=UTC).date()


def period_of(d: date, days: int = 7) -> int:
    """Index on a fixed grid that starts on Monday 1970-01-05 (section 3.3)."""
    return (d - date(1970, 1, 5)).days // days


def apportion(total: int, weights: list[int]) -> list[int]:
    """Split `total` by weight with integers (2.P5): floor, then one unit each by largest remainder,
    ties to the earlier one. Never gives more than its weight when total <= sum(weights)."""
    w = sum(weights)
    if w == 0:
        return [0] * len(weights)
    out = [total * x // w for x in weights]
    rest = total - sum(out)
    for i in sorted(range(len(weights)), key=lambda i: (-(total * weights[i] % w), i))[:rest]:
        out[i] += 1
    return out


@dataclass(frozen=True)
class Posting:
    id: str
    transfer: str
    account: str
    direction: str
    amount: int
    amount_base: int
    value_date: date
    seq: int
    balance_after: int


@dataclass
class Transfer:
    id: str
    rail: str
    frm: str
    to: str
    amount: int
    currency: str
    e2e: str | None
    at: int                                     # completed, or received for an inbound transfer
    from_institution: str | None = None
    date: date = field(default=date(1970, 1, 1))
    purpose_category: str | None = None         # author = external (1.Q10); never trusted alone (3.7.2)


@dataclass(frozen=True)
class Flow:
    """One movement of money between two real ends, hops through internal accounts collapsed and
    reversals netted. An end is None when the hop could not be matched."""
    out_id: str | None                          # transfer that leaves `frm`
    in_id: str | None                           # transfer that reaches `to`
    frm: str | None
    to: str | None
    amount: int
    at: int
    date: date
    rail: str
    from_institution: str | None = None


@dataclass(frozen=True)
class Chain:
    """Hops through internal accounts that share one end_to_end_id (section 4)."""
    legs: tuple[str, ...]
    frm: str
    to: str
    amount: int                                 # what goes all the way through: the smallest hop


_KEPT = 2                                       # worlds kept per ledger; one at 6M events is large
_worlds: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()
_facts: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


class Fact:
    __slots__ = ("at", "event", "offset", "payload", "type")

    def __init__(self, type_: str, payload: dict, at: int, event: str, offset: int):
        self.type, self.payload, self.at, self.event, self.offset = type_, payload, at, event, offset

    def key(self) -> str:
        """A stable key, so that arrival order never decides anything."""
        return "|".join(str(self.payload.get(k)) for k in sorted(self.payload))


_SHIFT = 40                                     # an order entry is at << _SHIFT | offset of the original
_MASK = (1 << _SHIFT) - 1


def _compact(p: dict) -> dict:
    """One string object per distinct name and value: a ledger repeats its ids, codes and dates millions of times."""
    return {sys.intern(k): sys.intern(v) if type(v) is str else v for k, v in p.items()}


class Facts:
    """The world events up to `upto`: each original replaced by its latest correction (2.P3), decoded and its time
    parsed once, kept by type in the order World reads them: occurred_at, then the key of the payload, then the
    offset of the original (what a stable sort by occurred_at and key gives). Extending them by the events after
    `upto` gives what reading from the start gives, so one is kept per ledger and grown as the ledger grows.
    A payload is replaced on correction, never changed, so a World built earlier keeps what it read."""

    def __init__(self) -> None:
        self.upto = 0
        self.by_id: dict[str, Fact] = {}                              # id of the original -> fact
        self.by_offset: dict[int, Fact] = {}                          # offset of the original -> fact
        self.order: dict[str, list[int]] = defaultdict(list)         # type -> sorted at << _SHIFT | offset

    def extend(self, ledger: Ledger, offset: int) -> Facts:
        if offset < self.upto:
            raise ValueError("facts only grow")
        marks = ",".join("?" * (2 * len(READ_TYPES)))
        rows = ledger.db.execute(
            f"SELECT ledger_offset, header, content FROM events WHERE ledger_offset > ? AND ledger_offset <= ?"
            f" AND type IN ({marks}) ORDER BY ledger_offset",
            (self.upto, offset, *READ_TYPES, *(t + "Corrected" for t in READ_TYPES))).fetchall()
        for off, header, content in rows:       # world events carry no compartment, so they are in clear
            ev, p = json.loads(header), json.loads(content)
            spec, is_corr = ledger.cat.spec(ev["type"])
            if is_corr:
                f = self.by_id[p["corrects_id"]]
                lst = self.order[f.type]
                del lst[bisect_left(lst, f.at << _SHIFT | f.offset)]
                f.payload = _compact({k: v for k, v in p.items() if k not in ("corrects_id", "correction_reason")})
                f.at, f.event = parse_time(ev["occurred_at"]), ev["id"]
            else:
                f = Fact(sys.intern(spec.name), _compact(p), parse_time(ev["occurred_at"]), ev["id"], off)
                self.by_id[f.event] = self.by_offset[off] = f
            insort(self.order[f.type], f.at << _SHIFT | f.offset)
        self.upto = offset
        return self

    def each(self, name: str):
        """(payload, occurred_at in µs, id of the event in force) of one type, in reading order."""
        lst = self.order.get(name, [])
        i, n = 0, len(lst)
        while i < n:
            at, j = lst[i] >> _SHIFT, i + 1
            while j < n and lst[j] >> _SHIFT == at:
                j += 1
            same = [self.by_offset[x & _MASK] for x in lst[i:j]]
            if len(same) > 1:                                         # same time: the key decides, then the offset
                same.sort(key=lambda f: (f.key(), f.offset))
            for f in same:
                yield f.payload, f.at, f.event
            i = j


def facts_at(ledger: Ledger, offset: int) -> Facts:
    """The shared facts grown to `offset`; read from the start into new ones when `offset` is behind them."""
    f = _facts.get(ledger)
    if f is None:
        f = _facts[ledger] = Facts()
    elif offset < f.upto:
        return Facts().extend(ledger, offset)
    return f.extend(ledger, offset)


class World:
    @classmethod
    def at(cls, ledger: Ledger, offset: int | None = None, drop: frozenset[str] = frozenset()) -> World:
        """The world at this offset, built once and shared. The ledger only grows and world events carry no
        compartment, so nothing later (an append, a destroyed key) changes what the world was at an offset.
        Callers read it and never change it."""
        off = ledger.head()["ledger_offset"] if offset is None else offset
        kept = _worlds.setdefault(ledger, OrderedDict())
        key = (off, frozenset(drop))
        if key in kept:
            kept.move_to_end(key)
            return kept[key]
        w = cls._same_world(ledger, kept, key) or cls(ledger, off, drop, facts_at(ledger, off))
        kept[key] = w
        while len(kept) > _KEPT:
            kept.popitem(last=False)
        return w

    @classmethod
    def _same_world(cls, ledger: Ledger, kept: OrderedDict, key: tuple[int, frozenset[str]]) -> World | None:
        """A kept world read at an earlier offset, when no world event came between: the same world, only its
        offset and date move. The case, alert and cluster events a core pass writes leave the world as it was, so
        the pass does not read the whole world again after each write."""
        off, drop = key
        earlier = [o for o, d in kept if d == drop and o < off]
        if not earlier:
            return None
        o = max(earlier)
        marks = ",".join("?" * (2 * len(READ_TYPES)))
        if ledger.db.execute(
                f"SELECT 1 FROM events WHERE ledger_offset > ? AND ledger_offset <= ? AND type IN ({marks}) LIMIT 1",
                (o, off, *READ_TYPES, *(t + "Corrected" for t in READ_TYPES))).fetchone():
            return None
        w = copy.copy(kept[(o, drop)])
        w._stamp(ledger, off)
        f = _facts.get(ledger)
        if f is not None and f.upto < off:
            f.extend(ledger, off)                                     # nothing to read; keeps them level with the head
        return w

    def _stamp(self, ledger: Ledger, offset: int) -> None:
        """The offset and the date of the world: when the last event up to the offset was recorded, never the
        clock (2.P1)."""
        self.offset = offset
        self._check_batch_end(ledger)
        last = ledger.db.execute("SELECT MAX(recorded_at) FROM events WHERE ledger_offset <= ?", (self.offset,)).fetchone()[0]
        self.today = day_of(last or 0)

    def __init__(self, ledger: Ledger, offset: int | None = None, drop: frozenset[str] = frozenset(),
                 facts: Facts | None = None):
        """`drop`: accounts and outside ends whose transfers are left out, as if they had never paid or been paid
        (part 7 section 1: the signal without the people who raised a trigger)."""
        self.drop = frozenset(drop)
        self.dropped: set[str] = set()
        self._stamp(ledger, ledger.head()["ledger_offset"] if offset is None else offset)
        self.parties: dict[str, dict] = {}
        self.kyc: dict[str, list[int]] = defaultdict(list)
        self.accounts: dict[str, dict] = {}
        self.points: dict[str, dict] = {}
        self.devices: dict[str, set[str]] = defaultdict(set)         # device -> accounts
        self.sessions: list[dict] = []
        self.merchants: dict[str, dict] = {}
        self.declared: dict[str, list[tuple[int, dict]]] = defaultdict(list)
        self.verified: dict[str, list[tuple[int, dict]]] = defaultdict(list)
        self.transfers: dict[str, Transfer] = {}
        self.postings: dict[str, list[Posting]] = defaultdict(list)  # transfer -> postings
        self.reversals: dict[str, list[str]] = defaultdict(list)     # transfer -> reversing transfers
        self.reversal_of: dict[str, str] = {}
        self.pending: list[dict] = []                                # 2.P4
        self.unbalanced: list[str] = []
        self.evidence: dict[str, str] = {}                           # "kind:key" -> event id, for derived_from
        self.device_evidence: list[tuple[str, str]] = []             # account, event
        if facts is None or facts.upto != self.offset:
            facts = Facts().extend(ledger, self.offset)
        self._load(facts)
        self._chains()
        self._flows()

    def _check_batch_end(self, ledger: Ledger) -> None:
        r = ledger.db.execute("SELECT ledger_offset, recorded_at FROM events WHERE ledger_offset IN (?, ?) ORDER BY 1",
                              (self.offset, self.offset + 1)).fetchall()
        if len(r) == 2 and r[0][1] == r[1][1]:
            raise ValueError(f"offset {self.offset} cuts a batch in two (2.P2)")

    # ---------- loading ----------

    def _load(self, facts: Facts) -> None:
        each = facts.each

        for p, at, ev in each("PartyRegistered"):
            self.parties[p["party_id"]] = {**p, "at": at}
            self.evidence["party:" + p["party_id"]] = ev
        for p, at, _ in each("KYCVerified"):
            self.kyc[p["party_id"]].append(at)
        for p, at, ev in each("AccountOpened"):
            self.accounts[p["account_id"]] = {**p, "at": at}
            self.evidence["account:" + p["account_id"]] = ev
        for p, _, _ in each("OnboardingPointRegistered"):
            self.points[p["onboarding_point_id"]] = p
        for p, _, _ in each("MerchantOnboarded"):
            self.merchants[p["merchant_id"]] = p
        for p, at, _ in each("BusinessProfileDeclared"):
            self.declared[p["party_id"]].append((at, p))
        for p, at, _ in each("BusinessProfileVerified"):
            self.verified[p["party_id"]].append((at, p))
        for p, _, ev in each("DeviceBound"):
            self.devices[p["device_id"]].add(p["account_id"])
            self.device_evidence.append((p["account_id"], ev))
        for p, at, _ in each("SessionStarted"):
            self.devices[p["device_id"]].add(p["account_id"])
            self.sessions.append({"account": p["account_id"], "device": p["device_id"], "at": at})

        started: dict[str, Transfer] = {}
        for p, _, _ in each("TransferInitiated"):
            started[p["transfer_id"]] = Transfer(p["transfer_id"], p["rail"], self.canon_end(p["from_ref"]), self.canon_end(p["to_ref"]),
                                                 p["amount"], p["currency"], p.get("end_to_end_id"), 0,
                                                 purpose_category=p.get("purpose_category"))
        done: dict[str, int] = {}
        for p, _, _ in each("TransferCompleted"):
            done[p["transfer_id"]] = parse_time(p["completed_at"])
        for p, at, _ in each("InboundTransferReceived"):
            started[p["transfer_id"]] = Transfer(p["transfer_id"], "inbound", p["from_external_account"], self.canon_end(p["to_account_id"]),
                                                 p["amount"], p["currency"], p["end_to_end_id"], at, p["from_institution"])
            done[p["transfer_id"]] = at
        for tid, t in started.items():
            t.at = done.get(tid, 0)
            missing = [e for e in (t.frm, t.to) if not self._known_end(e)]
            if t.frm in self.drop or t.to in self.drop:
                self.dropped.add(tid)
            elif tid not in done:
                self.pending.append({"kind": "transfer", "id": tid, "why": "not completed"})
            elif missing:
                self.pending.append({"kind": "transfer", "id": tid, "why": f"unknown {missing[0]}"})
            else:
                self.transfers[tid] = t
        self.pending += [{"kind": "completion", "id": t, "why": "not started"} for t in done if t not in started]

        for p, _, _ in each("PostingRecorded"):
            self.postings[p["transfer_id"]].append(Posting(
                p["posting_id"], p["transfer_id"], p["account_id"], p["direction"], p["amount"], p["amount_base"],
                date.fromisoformat(p["value_date"]), p["posting_seq"], p["balance_after"]))
        for tid in self.dropped:
            self.postings.pop(tid, None)
        for tid, ps in self.postings.items():
            if tid not in self.transfers:
                self.pending.append({"kind": "posting", "id": tid, "why": "transfer not complete"})
            if sum(x.amount_base if x.direction == "debit" else -x.amount_base for x in ps) != 0:
                self.unbalanced.append(tid)
        for tid, t in self.transfers.items():
            ps = self.postings.get(tid)
            t.date = max(x.value_date for x in ps) if ps else day_of(t.at)
        for p, _, _ in each("TransferReversed"):
            orig, rev = p["transfer_id"], p["reversal_transfer_id"]
            if orig in self.dropped or rev in self.dropped:
                continue
            if orig in self.transfers and rev in self.transfers:
                self.reversals[orig].append(rev)
                self.reversal_of[rev] = orig
            else:
                self.pending.append({"kind": "reversal", "id": rev, "why": "transfer missing"})
        self.pending.sort(key=lambda x: (x["kind"], x["id"]))
        self.unbalanced.sort()

    # ---------- ends ----------

    def canon_end(self, ref: str) -> str:
        """A merchant is its settlement account."""
        m = self.merchants.get(ref)
        return m["settlement_account_id"] if m else ref

    def _known_end(self, ref: str) -> bool:
        """Ids carry their kind as a prefix: acc: and mer: must be in the ledger, anything else is external."""
        if ref.startswith("acc:"):
            return ref in self.accounts
        return not ref.startswith("mer:")       # a known merchant was already turned into its account

    def is_internal(self, ref: str | None) -> bool:
        return ref in self.accounts and self.accounts[ref]["account_type"] == "internal"

    def holder(self, ref: str) -> str | None:
        a = self.accounts.get(ref)
        return a["holder_party_id"] if a else None

    def accounts_of(self, party: str) -> list[str]:
        if not hasattr(self, "_by_holder"):
            self._by_holder: dict[str, list[str]] = defaultdict(list)
            for a, v in sorted(self.accounts.items()):
                if v["account_type"] != "internal":
                    self._by_holder[v["holder_party_id"]].append(a)
        return self._by_holder.get(party, [])

    def verified_at(self, party: str, at: int) -> dict | None:
        """The latest verification at that time, if it is a match."""
        prior = [p for t, p in self.verified.get(party, []) if t <= at]
        return prior[-1] if prior and prior[-1]["result"] == "match" else None

    # ---------- section 4: hops through internal accounts ----------

    def _chains(self) -> None:
        self.chain_of: dict[str, Chain] = {}
        self.broken_legs: set[str] = set()      # touches an internal account and cannot be matched
        groups: dict[str, list[Transfer]] = defaultdict(list)
        for t in self.transfers.values():
            if t.id in self.reversal_of:
                continue
            if self.is_internal(t.frm) or self.is_internal(t.to):
                if t.e2e is None:
                    self.broken_legs.add(t.id)
                else:
                    groups[t.e2e].append(t)
        for legs in groups.values():
            chain = self._one_chain(legs)
            if chain is None:
                self.broken_legs |= {t.id for t in legs}
            else:
                for leg in chain.legs:
                    self.chain_of[leg] = chain

    def _one_chain(self, legs: list[Transfer]) -> Chain | None:
        """The only way to string these hops into one path, or None."""
        out, into = defaultdict(list), defaultdict(list)
        for t in legs:
            out[t.frm].append(t)
            into[t.to].append(t)
        starts = [t for t in legs if not self.is_internal(t.frm)]
        if len(starts) != 1:
            return None
        path, t = [starts[0]], starts[0]
        while self.is_internal(t.to):
            nxt = out[t.to]
            if len(nxt) != 1 or len(into[t.to]) != 1 or nxt[0] in path:
                return None
            t = nxt[0]
            path.append(t)
        if len(path) != len(legs):
            return None
        return Chain(tuple(x.id for x in path), path[0].frm, path[-1].to, min(x.amount for x in path))

    # ---------- section 1.3: FUNDS ----------

    def reversed_amount(self, tid: str) -> int:
        return min(self.transfers[tid].amount, sum(self.transfers[r].amount for r in self.reversals.get(tid, [])))

    def _flows(self) -> None:
        out: list[Flow] = []
        seen: set[tuple] = set()
        for t in sorted(self.transfers.values(), key=lambda t: (t.at, t.id)):
            if t.id in self.reversal_of:
                continue
            c = self.chain_of.get(t.id)
            if c:
                if c.legs in seen:
                    continue
                seen.add(c.legs)
                last = self.transfers[c.legs[-1]]
                amt = c.amount - max(self.reversed_amount(x) for x in c.legs)
                if amt > 0:
                    out.append(Flow(c.legs[0], c.legs[-1], c.frm, c.to, amt, last.at, last.date, last.rail,
                                    self.transfers[c.legs[0]].from_institution))
                continue
            amt = t.amount - self.reversed_amount(t.id)
            if amt <= 0:
                continue
            if t.id in self.broken_legs:
                if not self.is_internal(t.frm):
                    out.append(Flow(t.id, None, t.frm, None, amt, t.at, t.date, t.rail))
                if not self.is_internal(t.to):
                    out.append(Flow(None, t.id, None, t.to, amt, t.at, t.date, t.rail))
                continue
            out.append(Flow(t.id, t.id, t.frm, t.to, amt, t.at, t.date, t.rail, t.from_institution))
        self.flows = sorted(out, key=lambda f: (f.at, f.in_id or "", f.out_id or ""))
        self.flows_to: dict[str, list[Flow]] = defaultdict(list)
        self.flows_from: dict[str, list[Flow]] = defaultdict(list)
        for f in self.flows:
            if f.to is not None:
                self.flows_to[f.to].append(f)
            if f.frm is not None:
                self.flows_from[f.frm].append(f)

    def funds_by_day(self) -> dict[tuple[str, str, date], int]:
        g: dict[tuple[str, str, date], int] = defaultdict(int)
        for f in self.flows:
            if f.frm is not None and f.to is not None:
                g[(f.frm, f.to, f.date)] += f.amount
        return dict(g)

    def funds(self, frm: str, to: str, start_us: int, end_us: int) -> int:
        """FUNDS over a time frame: whole value dates, rounded outwards (1.3)."""
        a, b = day_of(start_us), day_of(end_us)
        return sum(v for (f, t, d), v in self.funds_by_day().items() if f == frm and t == to and a <= d <= b)

    # ---------- shared identifiers ----------

    def identifiers(self, shared_id_max: int) -> dict[str, dict[str, set[str]]]:
        """kind -> identifier -> parties. An identifier shared by too many is a public machine, not a person."""
        g: dict[str, dict[str, set[str]]] = {"device": defaultdict(set), "phone": defaultdict(set), "email": defaultdict(set)}
        for dev, accs in self.devices.items():
            for a in accs:
                if self.holder(a):
                    g["device"][dev].add(self.holder(a))
        for pid, p in self.parties.items():
            g["phone"][p["phone_token"]].add(pid)
            if p.get("email_token"):
                g["email"][p["email_token"]].add(pid)
        return {k: {i: ps for i, ps in v.items() if len(ps) <= shared_id_max} for k, v in g.items()}

