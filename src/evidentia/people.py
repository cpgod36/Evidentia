"""Drawing people, who is left out, and the conflict check (part 7, sections 5.1 to 5.3).

The order of a draw is fixed by the period's seed, the purpose and the job: HMAC(seed, purpose | job | person). A
person who does not act is followed by the next one in the same order, so an accomplice comes up only when every
person before them gives the turn up. The seed is committed before the period (its hash is in the proof) and opened
after it, so the audit replays every draw (7.T29). The check result is read by the coordinator only.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from .canon import content_hash, hmac_hex, sha256_hex
from .ledger import Ledger
from .network import Cluster, recorded_clusters

DAY_US = 86_400_000_000
CLEAR, LINKED, UNKNOWN = "clear", "linked", "unknown"


@dataclass(frozen=True)
class Staff:
    """A person who may be drawn. `accounts` is what they declared this year: None when they have not (5.3),
    an empty tuple when they declared none at the institution (7.Q12)."""
    id: str
    roles: frozenset[str] = frozenset({"reviewer"})
    active: bool = True
    accounts: tuple[str, ...] | None = ()


@dataclass(frozen=True)
class DrawPolicy:
    """Section 9: reviewer_open_max 10, redraw_max 2, pool_min 2; people are left out for 180 days (5.2)."""
    reviewer_open_max: int = 10
    redraw_max: int = 2
    pool_min: int = 2
    exclusion_days: int = 180
    link_days: int = 365

    @classmethod
    def of(cls, values: dict) -> DrawPolicy:
        return cls(**{k: int(values[k]) for k in ("reviewer_open_max", "redraw_max", "pool_min") if k in values})


# ---------- the order (5.1) ----------

def commitment(seed: bytes) -> str:
    """What the policy publishes before the period."""
    return sha256_hex(seed)


def order(seed: bytes, purpose: str, job: str, people) -> list[str]:
    return sorted(set(people), key=lambda u: (hmac_hex(seed, f"{purpose}|{job}|{u}".encode()), u))


def pick(seed: bytes, purpose: str, job: str, pool, left_out, n: int, pool_min: int = 2
         ) -> tuple[list[str], dict] | None:
    """The first n of the order who are not left out; None when fewer than pool_min are eligible (the job waits,
    an alarm goes off, nothing is loosened: 7.T31)."""
    ranked = order(seed, purpose, job, pool)
    out = sorted(set(left_out) & set(ranked))
    ok = [u for u in ranked if u not in out]
    if len(ok) < max(n, pool_min):
        return None
    chosen = ok[:n]
    return chosen, {"pool_hash": content_hash(sorted(ranked)), "seed_commitment": commitment(seed),
                    "index": ranked.index(chosen[0]), "excluded": out}


def replay(seed: bytes, purpose: str, job: str, pool, proof: dict, n: int) -> list[str]:
    """7.T29: the audit, with the opened seed, gets the same people back."""
    if commitment(seed) != proof["seed_commitment"] or content_hash(sorted(set(pool))) != proof["pool_hash"]:
        raise ValueError("the seed or the pool does not match the proof")
    ok = [u for u in order(seed, purpose, job, pool) if u not in set(proof["excluded"])]
    return ok[:n]


# ---------- the conflict check (5.3) ----------

def conflict(w, person: Staff, cluster: Cluster, at_us: int, shared_id_max: int, days: int = 365
             ) -> tuple[str, list[str]]:
    """linked: a shared identifier with a core or extended member, or a direct transfer with a core member in the
    last `days`; unknown: no declaration this year; clear otherwise, also for someone with no account here."""
    if person.accounts is None:
        return UNKNOWN, []
    mine = set(person.accounts)
    if not mine:
        return CLEAR, []

    def party(ref: str) -> str:
        return w.holder(ref) or ref

    holders = {party(a) for a in mine}
    members = {party(r) for r, _, t in cluster.members if t in ("core", "extended")}
    core = {party(r) for r, _, t in cluster.members if t == "core"}
    links: set[str] = set()
    ids = w.identifiers(shared_id_max)
    for kind in ("device", "phone", "email"):
        for ps in ids.get(kind, {}).values():
            if ps & holders:
                links |= (ps & members) - holders
    since = at_us - days * DAY_US
    for t in w.transfers.values():
        if since <= t.at <= at_us:
            ends = {t.frm, t.to}
            if ends & mine:
                links |= {party(x) for x in ends - mine} & core
    return (LINKED if links else CLEAR), sorted(links)


# ---------- who is left out (5.2) ----------

def _shares_core(clusters: dict[str, Cluster], a: str, b: str) -> bool:
    if a == b:
        return True
    ca, cb = clusters.get(a), clusters.get(b)
    return bool(ca and cb and ca.refs("core") & cb.refs("core"))


def left_out(led: Ledger, case_id: str, offset: int, now_us: int, days: int = 180) -> set[str]:
    """Everyone section 5.2 leaves out of case V on cluster K:
    1. a conflict check on V that is not clear;
    2. whoever requested, attested a report or decided a trigger on K (or a cluster sharing a core member) in the
       last `days`, whether or not it became a case (7.Q8);
    3. whoever decided on a sealed case V was opened from, at every step back;
    4. whoever already signed on V, or was drawn on it and gave the turn up (dropped by a replacement draw)."""
    evs = led.case_events(case_id)
    opened = next(e["payload"] for e in evs if e["type"] == "CaseOpened")
    k = opened["subject_cluster_ref"].split("@", 1)[0]
    clusters = recorded_clusters(led, offset)
    out: set[str] = set()
    held: set[str] = set()
    for e in evs:
        p = e.get("payload") or {}
        if e["type"] == "ConflictCheckPerformed" and p["result"] != CLEAR:
            out |= set(p["checked_refs"])
        elif e["type"] == "DispositionRecorded":
            out.add(p["decided_by"])
        elif e["type"] == "CaseStatusChanged" and p.get("assignees") is not None:
            if p["from_status"] == p["to_status"] == "under_review":           # U6: a replacement draw
                out |= held - set(p["assignees"])                              # they gave the turn up
            held = set(p["assignees"])
    since = now_us - days * DAY_US
    trig: dict[str, set[str]] = {}
    for e in led.scan(1, offset, "InvestigationRequested"):
        p = e.get("payload")
        if p is None or _us(e) < since:
            continue
        if any(_shares_core(clusters, r.split("@", 1)[0], k) for r in p["subject_refs"]):
            out.add(p["requested_by"])
            trig[p["request_id"]] = set()
    from .world import World
    w = World.at(led, offset)
    members = {r for r, _, _ in clusters[k].members} if k in clusters else set()
    for e in led.scan(1, offset, "VictimReportReceived"):
        p = e.get("payload")
        if p is None or _us(e) < since or not p.get("attested_by"):
            continue
        ts = [w.transfers.get(t) for t in p["matched_transfer_refs"]]
        if any(t is not None and ({t.frm, t.to, w.holder(t.frm), w.holder(t.to)} & members) for t in ts):
            out.add(p["attested_by"])
            trig[p["report_id"]] = set()
    chain = _sealed_chain(led, opened, offset)
    for e in led.scan(1, offset, "InvestigationDecided"):
        p = e.get("payload")
        if p is None:
            continue
        if (set(p["decision_for"]) & set(trig) and _us(e) >= since) or set(p["decision_for"]) & chain:
            out.add(p["decided_by"])
    return out


def _us(e: dict) -> int:
    from .canon import parse_time
    return parse_time(e["recorded_at"])


def _sealed_chain(led: Ledger, opened: dict, offset: int) -> set[str]:
    """The sealed cases V was opened from, following trigger_ref back through every escalation."""
    out: set[str] = set()
    cur = opened
    while cur.get("trigger_kind") == "sealed_escalation":
        prev = led.get(cur["trigger_ref"])
        cid = ((prev or {}).get("payload") or {}).get("case_id")
        if cid is None or cid in out:
            break
        out.add(cid)
        cur = next((e["payload"] for e in led.case_events(cid) if e["type"] == "CaseOpened"), {})
    return out


def open_load(led: Ledger, person: str, offset: int) -> int:
    """How many unclosed cases the person holds."""
    n = 0
    for e in led.scan(1, offset, "CaseOpened"):
        p = e.get("payload")
        if p is None:
            continue
        life = led.life(p["case_id"])
        if life is not None and not life.closed and person in life.assignees:
            n += 1
    return n


def pool_of(led: Ledger, staff: list[Staff], role: str, offset: int, policy: DrawPolicy) -> list[str]:
    """5.1: people with the role, at work, holding no more than reviewer_open_max open cases."""
    return sorted(s.id for s in staff if role in s.roles and s.active
                  and open_load(led, s.id, offset) < policy.reviewer_open_max)


def two_accomplices(pool: int, c: int) -> Fraction:
    """5.4: the chance that both people drawn are accomplices, with c of them in the pool."""
    return Fraction(c * (c - 1), pool * (pool - 1)) if pool >= 2 else Fraction(0)
