"""The reference set (part 5 section 6.1, part 6 section 7): clusters of known kinds, built from seeds and frozen.

Only the checker runs predicates on it, to measure whether a claim tells two sides apart (5 section 6.3). No agent
role reads it: each cluster is a ledger of its own, a tenant apart from the institution's.

A pack declares its reference types as recipes (`side`, and `parts` with parameter ranges); the core knows only the
money patterns a part may take, never what a type is called or which typology it belongs to (10.N6):

    investors   people join and deposit; the operator pays them interest or, after a lock, principal and interest;
                some pay in again; interest may go through an intermediary the operator pays first
    ring        rotating savings: every leg pays the same each period, one leg takes the pot; fixed, bidding, with
                a premium over what was paid in (a fake), a leg that stops, new rings opened on a schedule, legs
                shared between rings
    shop        buyers pay for goods; a supplier is paid a share
    fund        members pay in monthly; vendors and, now and then, a member are paid out
    charity     donors give once; beneficiaries are paid
    skim        the operator moves a share of its balance to an account outside the cluster

A cluster is built period by period for `periods` periods. Its ledger keeps the offset at the end of each period, so
a measure can be taken at the age of the case cluster (6.1: same age). The same recipe, seed and number of periods
give the same ledger, byte for byte: the version of the set is the hash of what built it.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median_low

import yaml

from .canon import content_hash, fmt_time
from .catalog import load_catalog
from .ledger import Identity, Ledger, SimClock, Submission

PARTS = ("investors", "ring", "shop", "fund", "charity", "skim")
SIDES = ("suspect", "legit")
START = "2025-01-06T08:00:00.000000Z"
DAY_S = 86_400
UNIT = 1000                                     # amounts in recipes are in units of 1,000
SYS = Identity("system", "refset", "core")
COORD = Identity("coordinator", "refset", "core")
CASE = "case:ref"
CLUSTER = "ent:ref"
BUILDER_VERSION = 2


class RecipeError(Exception):
    pass


@dataclass(frozen=True)
class RefType:
    id: str
    side: str
    parts: tuple[tuple[str, dict], ...]


def load_recipes(path: str | Path) -> list[RefType]:
    """A pack's reference types, checked: a known side, known parts, ranges written as [low, high]."""
    d = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    out = []
    for tid, spec in (d.get("types") or {}).items():
        side = spec.get("side")
        if side not in SIDES:
            raise RecipeError(f"{tid}: side must be one of {SIDES}")
        parts = []
        for part in spec.get("parts") or []:
            if not isinstance(part, dict) or len(part) != 1:
                raise RecipeError(f"{tid}: a part is one name and its parameters")
            [(name, params)] = part.items()
            if name not in PARTS:
                raise RecipeError(f"{tid}: unknown part {name}")
            for k, v in (params or {}).items():
                if isinstance(v, list) and (len(v) != 2 or not all(isinstance(x, int) for x in v) or v[0] > v[1]):
                    raise RecipeError(f"{tid}.{name}.{k}: a range is [low, high], integers")
            parts.append((name, dict(params or {})))
        if not parts:
            raise RecipeError(f"{tid}: no part")
        out.append(RefType(str(tid), side, tuple(parts)))
    return out


# ---------- writing a world ----------

class Writer:
    """World events through the write layer, as a source system would write them."""

    def __init__(self, seed: str):
        cat = load_catalog()
        registry = {name: {"r1"} for name in cat.registry_lists}
        self.clock = SimClock(START)
        self.led = Ledger(":memory:", institution_id="inst:ref", ledger_kind="synthetic", clock=self.clock,
                          catalog=cat, registry=registry, seed=seed.encode())
        self.bal: dict[str, int] = {}
        self.seq: dict[str, int] = {}
        self.n = 0
        self.watch: str | None = None                   # the operator, once its opening balance is in
        self.got = 0

    def now(self) -> str:
        return fmt_time(self.clock.now_us())

    def _write(self, events: list[tuple[str, dict, str]], who: Identity = SYS) -> list[dict]:
        return self.led.append([Submission(t, {k: v for k, v in p.items() if v is not None}, self.now(), a)
                         for t, p, a in events], who)

    def party(self, name: str, kind: str = "individual", verified: bool = False) -> str:
        acc = f"acc:{name}"
        if acc in self.bal:
            return acc
        pid = f"party:{name}"
        self._write([("PartyRegistered", {"party_id": pid, "party_kind": kind, "display_name": name,
                                          "phone_token": f"tok:{name}"}, "observed"),
                     ("KYCVerified", {"party_id": pid, "level": "full", "method": "nfc_chip"}, "attested")])
        self._write([("AccountOpened", {"account_id": acc, "account_type": "current", "holder_party_id": pid,
                                        "currency": "VND", "opened_channel": "app",
                                        "onboarding_point_id": f"pt:{name}"}, "observed")])
        self.bal[acc], self.seq[acc] = 0, 0
        if verified:
            self.clock.advance(seconds=1)
            ref = self._write([("BusinessProfileDeclared", {"party_id": pid, "activity_kind": "retail",
                                                            "sales_channel": "store"}, "observed")])[0]["id"]
            self._write([("BusinessProfileVerified", {"party_id": pid, "profile_ref": ref,
                                                      "verification_method": "license", "verified_by": "u:ref",
                                                      "verified_fields": ["activity_kind"], "result": "match"},
                          "attested")])
        return acc

    def _posting(self, tid: str, acc: str, direction: str, amount: int) -> tuple[str, dict, str]:
        self.bal[acc] += amount if direction == "credit" else -amount
        self.seq[acc] += 1
        return ("PostingRecorded", {"posting_id": f"{tid}:{acc}:{direction}", "transfer_id": tid, "account_id": acc,
                                    "direction": direction, "amount": amount, "currency": "VND", "amount_base": amount,
                                    "fx_source": "par", "value_date": self.now()[:10], "posting_seq": self.seq[acc],
                                    "balance_after": self.bal[acc]}, "observed")

    def pay(self, frm: str, to: str, amount: int) -> None:
        """Between two accounts here; from outside when `frm` has no account here (an opening balance). An account
        here pays at most its balance: a scheme short of money pays less, as it would."""
        if frm in self.bal:
            amount = min(amount, self.bal[frm])
        if amount <= 0:
            return
        if to == self.watch:
            self.got += amount
        self.n += 1
        tid = f"t:{self.n}"
        self.clock.advance(seconds=60)
        if frm not in self.bal:
            self._write([("InboundTransferReceived", {"transfer_id": tid, "end_to_end_id": f"e:{tid}",
                                                      "to_account_id": to, "amount": amount, "currency": "VND",
                                                      "from_external_account": frm, "from_institution": "inst:ext"},
                          "observed"), self._posting(tid, to, "credit", amount)])
            return
        self._write([("TransferInitiated", {"transfer_id": tid, "rail": "internal", "from_ref": frm, "to_ref": to,
                                            "amount": amount, "currency": "VND"}, "observed"),
                     ("TransferCompleted", {"transfer_id": tid, "completed_at": self.now()}, "observed"),
                     self._posting(tid, frm, "debit", amount), self._posting(tid, to, "credit", amount)])

    def link(self, a: str, b: str) -> None:
        """Two accounts used from one device: their holders are linked (part 2, 3.2)."""
        self.clock.advance(seconds=1)
        self._write([("DeviceBound", {"account_id": x, "device_id": f"dev:{a}", "binding_method": "otp"}, "observed")
                     for x in (a, b)])

    def days(self, n: int) -> None:
        self.clock.advance(seconds=n * DAY_S)


# ---------- the parts ----------

def _draw(rng: random.Random, v):
    return rng.randint(v[0], v[1]) if isinstance(v, list) else v


class Part:
    def __init__(self, w: Writer, rng: random.Random, tag: str, params: dict):
        self.w, self.rng, self.tag = w, rng, tag
        self.p = {k: _draw(rng, v) for k, v in params.items()}

    def get(self, k: str, default=0):
        return self.p.get(k, default)

    def step(self, k: int, op: str) -> None:
        raise NotImplementedError


class Investors(Part):
    """start (who join in the first period; joins when absent), joins, grow, deposit, rate (% a period), lag, lock,
    top_up_every, top_up (% of the deposit), until, via (an intermediary the operator pays the interest through: a
    sham, run from the operator's own device)."""

    def __init__(self, *a):
        super().__init__(*a)
        self.joined: list[tuple[str, int, int]] = []           # who, period, deposit
        self.via = None

    def step(self, k: int, op: str) -> None:
        w, g = self.w, self.get
        if g("via") and self.via is None:
            self.via = w.party(f"{self.tag}via", "organization", verified=True)
            w.link(op, self.via)
        if k < g("until", 10 ** 6):
            for i in range(g("start", g("joins")) if k == 0 else g("joins") + g("grow") * k):
                who = w.party(f"{self.tag}{len(self.joined)}")
                dep = g("deposit", 10) * UNIT
                w.pay(f"ext:{who}", who, dep)
                w.pay(who, op, dep)
                self.joined.append((who, k, dep))
        for who, j, dep in self.joined:
            age = k - j
            if g("top_up_every") and age > 0 and age % g("top_up_every") == 0:
                extra = dep * g("top_up", 50) // 100
                w.pay(f"ext:{who}", who, extra)
                w.pay(who, op, extra)
            if g("lock"):
                due = dep * (100 + g("rate") * g("lock")) // 100 if age == g("lock") else 0
            else:
                due = dep * g("rate") // 100 if age >= g("lag", 1) else 0
            if due:
                if self.via:
                    w.pay(op, self.via, due)
                    w.pay(self.via, who, due)
                else:
                    w.pay(op, who, due)


class Ring(Part):
    """legs, level, kind (fixed | bid), fee, premium (% over the pot: a fake), stops (a leg that stops after it
    won, at that period), every (a new ring each `every` periods), rings (at most), shared (legs reused across
    rings), op_first (the operator holds the first leg)."""

    def __init__(self, *a):
        super().__init__(*a)
        self.rings: list[tuple[int, list[str]]] = []
        self.pool: list[str] = []

    def _open(self, k: int) -> None:
        n = self.get("legs", 10)
        legs = []
        for i in range(n):
            if self.get("shared") and i < len(self.pool) and i < n // 2:
                legs.append(self.pool[i])
            else:
                legs.append(self.w.party(f"{self.tag}{len(self.rings)}_{i}"))
        self.pool = self.pool or legs
        self.rings.append((k, legs))

    def step(self, k: int, op: str) -> None:
        g, w = self.get, self.w
        every, most = g("every"), g("rings", 1)
        if not self.rings or (every and k % every == 0 and len(self.rings) < most):
            self._open(k)
        level = g("level", 10) * UNIT
        due = []                                         # the operator collects from every ring, then pays out
        for start, legs in self.rings:
            r = k - start
            n = len(legs)
            if r < 0 or r >= n:
                continue
            pot = 0
            for i, leg in enumerate(legs):
                if g("op_first") and i == 0:
                    continue
                if g("stops") and i == n - 1 and r >= g("stops"):
                    continue
                pay = level if g("kind", "fixed") != "bid" or i < r else level * (100 - g("discount", 15)) // 100
                w.pay(f"ext:{leg}", leg, pay)
                w.pay(leg, op, pay)
                pot += pay
            if g("op_first") and r == 0:
                continue                                 # the operator keeps the first pot as a guarantee
            if g("op_first"):
                pot += level                             # and from then on owes its own share like a leg
            due.append((legs[r], n * level * (100 + g("premium")) // 100 if g("premium")
                        else pot * (100 - g("fee", 3)) // 100))
        for leg, out in due:
            w.pay(op, leg, out)


class Shop(Part):
    """buyers (a period), spend (each), supplier (% paid on), verified (the operator is a verified business), owner
    (% of the margin the owner moves to a personal account on the same device)."""

    def step(self, k: int, op: str) -> None:
        g, w = self.get, self.w
        if k == 0:
            self.sup = w.party(f"{self.tag}sup", "organization", verified=True)
            if g("owner"):
                self.own = w.party(f"{self.tag}own")
                w.link(op, self.own)
        total = 0
        for i in range(g("buyers", 10)):
            who = w.party(f"{self.tag}b{k}_{i}")
            amt = g("spend", 1) * UNIT
            w.pay(f"ext:{who}", who, amt)
            w.pay(who, op, amt)
            total += amt
        w.pay(op, self.sup, total * g("supplier", 50) // 100)
        if g("owner"):
            w.pay(op, self.own, total * (100 - g("supplier", 50)) * g("owner") // 10_000)


class Fund(Part):
    """members, monthly (each, every 4 periods), vendors (% spent outside), payout_every (a member is paid), ties (%
    of the members who share a device with the next one: a household, people who knew each other before)."""

    def step(self, k: int, op: str) -> None:
        g, w = self.get, self.w
        if k == 0:
            self.members = [w.party(f"{self.tag}{i}") for i in range(g("members", 10))]
            for i in range(0, len(self.members) * g("ties") // 100 - 1, 2):
                w.link(self.members[i], self.members[i + 1])
            self.vendor = w.party(f"{self.tag}vendor", "organization", verified=True)
        if k % 4 == 0:
            got = 0
            for m in self.members:
                amt = g("monthly", 5) * UNIT
                w.pay(f"ext:{m}", m, amt)
                w.pay(m, op, amt)
                got += amt
            w.pay(op, self.vendor, got * g("vendors", 60) // 100)
        if g("payout_every") and k and k % g("payout_every") == 0:
            w.pay(op, self.members[k % len(self.members)], g("monthly", 5) * UNIT * 2)


class Charity(Part):
    """donors (a period), gift, beneficiaries, share (% paid out)."""

    def step(self, k: int, op: str) -> None:
        g, w = self.get, self.w
        if k == 0:
            self.ben = [w.party(f"{self.tag}ben{i}") for i in range(g("beneficiaries", 5))]
        got = 0
        for i in range(g("donors", 10)):
            who = w.party(f"{self.tag}d{k}_{i}")
            amt = g("gift", 2) * UNIT
            w.pay(f"ext:{who}", who, amt)
            w.pay(who, op, amt)
            got += amt
        each = got * g("share", 80) // 100 // max(1, len(self.ben))
        for b in self.ben:
            w.pay(op, b, each)


class Skim(Part):
    """share (% of the operator's balance moved out at the end of a period), from (the first period it does)."""

    def step(self, k: int, op: str) -> None:
        g, w = self.get, self.w
        if k == 0:
            self.out = w.party(f"{self.tag}out")
        if k >= g("from", 0):
            w.pay(op, self.out, max(0, w.bal[op]) * g("share", 30) // 100)


KINDS = {"investors": Investors, "ring": Ring, "shop": Shop, "fund": Fund, "charity": Charity, "skim": Skim}


# ---------- one cluster ----------

@dataclass
class RefCluster:
    type_id: str
    seed: int
    led: Ledger
    ends: list[int]                       # ledger offset at the end of each period
    inflow: list[int]                     # paid into the operator from the cluster, each period
    params: list[dict] = field(default_factory=list)

    case_id = CASE

    def last_live(self) -> int:
        """The last period whose inflow is at least 20% of the median of its own periods with an inflow."""
        paid = [x for x in self.inflow if x > 0]
        if not paid:
            return -1
        med = median_low(paid)
        return max(k for k, x in enumerate(self.inflow) if 5 * x >= med)

    def at_age(self, age: int) -> int | None:
        """The offset at the end of period `age` (0-based), same age as the case (5 section 6.1). A cluster that
        stopped earlier is read at its last live period; one younger than `age` and still live gives None."""
        last = self.last_live()
        if age > last and last < len(self.ends) - 1:
            age = last
        return self.ends[age] if 0 <= age < len(self.ends) else None


def build_cluster(rt: RefType, seed: int, periods: int, period_days: int = 7, verified_op: bool = False,
                  setup=None) -> RefCluster:
    """`setup` (run_core.Setup): the policy and packs to install first, so the packs' indicators can be read on the
    cluster (6.3: "only clusters where j is met")."""
    rng = random.Random(f"{rt.id}|{seed}")
    w = Writer(f"{rt.id}|{seed}")
    policy = "policy:ref"
    if setup is not None:
        from .run_core import POLICY_VERSION, install
        install(w.led, setup)
        policy = POLICY_VERSION
    op = w.party("op", verified=verified_op or any(name == "shop" and p.get("verified") for name, p in rt.parts))
    w.watch = op
    parts = [KINDS[name](w, rng, f"{name[0]}{i}", params) for i, (name, params) in enumerate(rt.parts)]
    _case(w, op, w.clock.now_us() + (periods * period_days + 1) * DAY_S * 1_000_000, policy)
    ends, inflow = [], []
    for k in range(periods):
        w.got = 0
        for part in parts:
            part.step(k, op)
        w.days(period_days)
        ends.append(w.led.head()["ledger_offset"])
        inflow.append(w.got)
    return RefCluster(rt.id, seed, w.led, ends, inflow, [dict(p.p) for p in parts])


def _case(w: Writer, op: str, end_us: int, policy: str) -> None:
    """The cluster as the tools see it: the operator is its core, and a case looks at its account from the start
    to `end_us`, so a measure may read it at any age."""
    start, end = w.now(), fmt_time(end_us)
    first = w.led.scan(1, 1)[0]["id"]
    member = {"ref": "party:" + op.split(":", 1)[1], "c": "0.95", "tier": "core", "basis_families": ["identity"]}
    w.led.append([Submission("EntityResolved", {"resolved_entity_id": CLUSTER, "version": 1, "members": [member],
                                                "confidence": "0.95"}, w.now(), "inferred", confidence="0.95",
                             derived_from=[first])], SYS)
    p = {"case_id": CASE, "trigger_kind": "alert", "trigger_ref": first, "subject_cluster_ref": f"{CLUSTER}@1",
         "scope": {"accounts": [op], "institutions": ["inst:ref"], "window": {"from": start, "to": end}},
         "budget": {"tool_calls": 10 ** 6, "tokens": 10 ** 9, "deadline": end}, "priority": "1",
         "read_mode": "open", "policy_version": policy, "key_ref": "key:ref"}
    st = {"case_id": CASE, "from_status": "opened", "reason_code": "started", "to_status": "investigating"}
    w.led.append([Submission("CaseOpened", p, w.now(), "observed"),
                  Submission("CaseStatusChanged", st, w.now(), "observed")], COORD, {CASE: 0})


# ---------- the set ----------

class ReferenceSet:
    """`per_type` clusters of each type, seeds 0.., each `periods` periods long, built when first asked for."""

    def __init__(self, types: list[RefType], per_type: int, periods: int, period_days: int = 7, setup=None):
        self.types = {t.id: t for t in types}
        self.per_type, self.periods, self.period_days = per_type, periods, period_days
        self.setup = setup
        self._built: dict[str, list[RefCluster]] = {}

    @property
    def version(self) -> str:
        recipe = {t.id: {"side": t.side, "parts": [[n, p] for n, p in t.parts]} for t in self.types.values()}
        packs = sorted(self.setup.runs) if self.setup is not None else []
        values = dict(self.setup.values) if self.setup is not None else {}
        return "refset:" + content_hash([BUILDER_VERSION, recipe, self.per_type, self.periods,
                                         self.period_days, packs, values])[:16]

    def side(self, side: str) -> list[str]:
        return sorted(t for t, rt in self.types.items() if rt.side == side)

    def clusters(self, type_id: str) -> list[RefCluster]:
        if type_id not in self._built:
            rt = self.types[type_id]
            self._built[type_id] = [build_cluster(rt, s, self.periods, self.period_days, setup=self.setup)
                                    for s in range(self.per_type)]
        return self._built[type_id]


__all__ = ["KINDS", "PARTS", "RecipeError", "RefCluster", "RefType", "ReferenceSet", "build_cluster", "load_recipes"]
