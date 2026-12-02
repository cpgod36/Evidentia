"""Triggers raised by people (part 7 sections 1 and 2.1): the signal without them, and a staff request.

A request goes: the requester is checked for conflicts, one approver is drawn (5.1), the approver decides, and an
approved request opens a case on the cluster, open when the cluster has a signal without the requester and sealed
when it has none. The requester gets the same one line back in every case, at once, and never anything else: a
request must not become a way to find out who is under investigation (7.S1, 7.T2).

The signal (section 1) is computed again for every alert on the cluster in `signal_window`: the same detector,
version and thresholds, at the alert's own offset, on the money flow without the people who raised the trigger and
every unit linked to them (part 2 section 3.2). A fan-in made by the requester's own accounts is gone then (7.T1).
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction

from .canon import fmt_time, hmac_hex, parse_time
from .coordinator import COORD, Coordinator
from .detect import Detection, PackRun, Settings, party_links
from .ledger import Identity, Ledger, Submission, WriteRejected
from .network import recorded_clusters
from .params import Params
from .people import CLEAR, conflict, order, pick, pool_of
from .world import DAY_US, World

RECEIPT = "Đã ghi nhận."
WEAK = frozenset({"human_request", "victim_report"})
ROLE = "approver"
PURPOSE = "approve_request"
NO_PROOF = {"pool_hash": "0" * 64, "seed_commitment": "0" * 64, "index": 0, "excluded": []}


@dataclass(frozen=True)
class IntakePolicy:
    """Section 9 and 2.1. Read from the policy set when the keys are there."""
    signal_window: int = 90
    requests_per_month: int = 3
    repeat_days: int = 90             # same person, same cluster
    order_days: int = 90              # 7.Q9: a new request on the cluster continues the old order
    basis_audit_rate: Fraction = Fraction(1, 10)
    weak_cooloff: int = 7             # 2.4, 7.Q14
    reports_direct: int = 5           # 2.2
    report_window: int = 90           # 2.2: independent reports are counted over 90 days
    account_age_days: int = 90        # 2.2: a reporter's account is 90 days old when they report

    @classmethod
    def of(cls, values: dict) -> IntakePolicy:
        kw: dict = {k: int(values[k]) for k in ("signal_window", "requests_per_month", "weak_cooloff",
                                                "reports_direct") if k in values}
        if "basis_audit_rate" in values:
            kw["basis_audit_rate"] = Fraction(values["basis_audit_rate"])
        return cls(**kw)


def basis_commitment(basis: bytes, nonce: bytes) -> str:
    """HMAC(basis ‖ nonce): the nonce is the key, so the commitment says nothing about the basis without it."""
    return hmac_hex(nonce, basis)


def cluster_of(ref: str) -> str:
    return ref.split("@", 1)[0]


# ---------- section 1: the signal ----------

def linked_parties(w: World, parties: set[str], led: Ledger, offset: int, p: Params) -> set[str]:
    """The parties and every party linked to one of them (part 2 section 3.2): a shared device, phone or email
    under shared_id_max, or the same recorded entity at core or extended."""
    links = party_links(w, p)
    out = set(parties)
    for x in parties:
        out |= links.get(x, set())
    for c in recorded_clusters(led, offset).values():
        mine = {w.holder(r) or r for r, _, t in c.members if t in ("core", "extended")}
        if mine & set(parties):
            out |= mine
    return out


def dropped_refs(w: World, parties: set[str], ends: set[str]) -> frozenset[str]:
    """Every account the parties hold, and the outside ends themselves."""
    return frozenset({a for x in parties for a in w.accounts_of(x)} | set(ends))


def batch_end(led: Ledger, event_offset: int) -> int:
    """The last offset of the batch an event was written in: a World cannot cut a batch in two."""
    rec = led.db.execute("SELECT recorded_at FROM events WHERE ledger_offset=?", (event_offset,)).fetchone()[0]
    return led.db.execute("SELECT MAX(ledger_offset) FROM events WHERE recorded_at=?", (rec,)).fetchone()[0]


def alerts_on(led: Ledger, cluster: str, now_us: int, days: int) -> list[dict]:
    since = now_us - days * DAY_US
    out = []
    for e in led.scan(1, None, "AlertRaised"):
        p = e.get("payload")
        if p is None or parse_time(e["recorded_at"]) < since:
            continue
        if any(cluster_of(r) == cluster for r in p["subject_refs"]):
            out.append(e)
    return out


def has_signal(led: Ledger, cluster: str, now_us: int, drop: frozenset[str], packs: dict[str, PackRun] | None = None,
               params: Params | None = None, settings: Settings | None = None, days: int = 90) -> bool:
    """Section 1: some alert on the cluster in the window still fires when run again without `drop`."""
    return any(fires_again(led, e, cluster, drop, packs, params, settings)
               for e in alerts_on(led, cluster, now_us, days))


def fires_again(led: Ledger, alert: dict, cluster: str, drop: frozenset[str], packs: dict[str, PackRun] | None = None,
                params: Params | None = None, settings: Settings | None = None) -> bool:
    """The detector and version of the alert, at the alert's offset, without `drop`."""
    p = alert["payload"]
    again = Detection(led, packs, params, settings, drop=drop).propose(batch_end(led, alert["ledger_offset"]),
                                                                       only={cluster})
    return any(a.detector_id == p["detector_id"] and a.detector_version == p["detector_version"] for a in again)


# ---------- section 2.1: a request ----------

class Intake:
    """Requests from staff, run on top of the coordinator: its staff, its seed, its draw rules and its alarms."""

    def __init__(self, co: Coordinator, packs: dict[str, PackRun] | None = None, params: Params | None = None,
                 settings: Settings | None = None, policy: IntakePolicy | None = None):
        self.co, self.led = co, co.led
        self.packs, self.params, self.settings = packs, params or Params(), settings or Settings()
        self.policy = policy or IntakePolicy()
        self.locked: set[str] = set()                      # lost the right to request until they explain (2.1)
        self.proofs: dict[str, dict] = {}                   # request -> the draw proof of its approver
        self.done: set[str] = set()                         # approved decisions that opened nothing

    # ----- reading -----

    def requests(self) -> list[dict]:
        return [e for e in self.led.scan(1, None, "InvestigationRequested") if e.get("payload") is not None]

    def request(self, request_id: str) -> dict:
        return next(e for e in self.requests() if e["payload"]["request_id"] == request_id)

    def cluster(self, req: dict) -> str:
        return cluster_of(req["payload"]["subject_refs"][0])

    def checks(self, request_id: str) -> list[dict]:
        return [e["payload"] for e in self.led.scan(1, None, "ConflictCheckPerformed")
                if e.get("payload") is not None and e["payload"].get("request_id") == request_id]

    def decisions(self, ids: set[str]) -> list[dict]:
        return [e for e in self.led.scan(1, None, "InvestigationDecided")
                if e.get("payload") is not None and set(e["payload"]["decision_for"]) & ids]

    def drawn(self, request_id: str) -> str | None:
        """The approver of a request: the first clear check in the draw (the requester's own check comes before)."""
        who = self.request(request_id)["payload"]["requested_by"]
        got = [c["checked_refs"][0] for c in self.checks(request_id) if c["result"] == CLEAR and c["checked_refs"][0] != who]
        return got[0] if got else None

    # ----- the requester's side -----

    def ask(self, p: dict, who: Identity, at: str) -> str:
        """Write the request and give back the one line. Nothing about the cluster changes the answer (7.S1)."""
        self.led.append([Submission("InvestigationRequested", p, at, "observed")], who)
        return RECEIPT

    def request_gate(self, p: dict, who, led: Ledger) -> list[str]:
        """2.1: requests_per_month per person, 90 days before the same person asks about the same cluster again,
        nobody asks for someone else, and nobody whose basis failed the audit."""
        bad = []
        me = p["requested_by"]
        if who.id != me:
            bad.append("requested_by is the sender")
        if me in self.locked:
            bad.append("the right to request is held until the basis audit is explained (2.1)")
        now = self.co.now()
        month = fmt_time(now)[:7]
        mine = [e for e in self.requests() if e["payload"]["requested_by"] == me]
        if sum(1 for e in mine if e["recorded_at"][:7] == month) >= self.policy.requests_per_month:
            bad.append(f"at most {self.policy.requests_per_month} requests a month (2.1)")
        ks = {cluster_of(r) for r in p["subject_refs"]}
        since = now - self.policy.repeat_days * DAY_US
        if any(parse_time(e["recorded_at"]) >= since and ks & {cluster_of(r) for r in e["payload"]["subject_refs"]}
               for e in mine):
            bad.append(f"the same cluster again within {self.policy.repeat_days} days (2.1)")
        return bad

    def decision_gate(self, p: dict, who, led: Ledger) -> list[str]:
        """The catalog rule: the decider is not the requester. And only the person drawn decides; the coordinator
        writes expired."""
        bad = []
        for e in self.requests():
            q = e["payload"]
            if q["request_id"] not in p["decision_for"]:
                continue
            if p["decided_by"] == q["requested_by"]:
                bad.append("the requester does not decide their own request")
            if p["outcome"] == "expired":
                if who.kind != "coordinator":
                    bad.append("expired is written by the coordinator")
            elif p["decided_by"] != self.drawn(q["request_id"]):
                bad.append("only the drawn approver decides (5.1)")
        return bad

    # ----- the coordinator's side -----

    def tick(self, request_id: str) -> str | None:
        """Write what the ledger already calls for: the checks and the draw, the expiry, or the case."""
        req = self.request(request_id)
        q = req["payload"]
        if not any(c["checked_refs"] == [q["requested_by"]] for c in self.checks(request_id)):
            self._write([self._check(request_id, q["requested_by"])])
        decided = self.decisions({request_id})
        if decided:
            d = decided[-1]
            if d["payload"]["outcome"] != "approved" or self._handled(d["id"]):
                return None
            return self._open(req, d)
        if self.drawn(request_id) is None:
            return "drawn" if self._draw(req) else None
        since = max(parse_time(c) for c in self._check_times(request_id))
        if self.co.now() >= since + self.co.policy.decision_ttl_days * DAY_US:
            self._expire(request_id)
            return "expired"
        return None

    def _write(self, subs: list[Submission]) -> None:
        self.led.append(subs, COORD)

    def _check(self, request_id: str, person: str, result: str | None = None, links: list[str] | None = None
               ) -> Submission:
        if result is None:
            result, links = self._conflict(self.request(request_id), person)
        n = len(self.checks(request_id))
        return Submission("ConflictCheckPerformed", {
            "check_id": f"chk:{request_id}:{n}:{person}", "purpose": "approve", "request_id": request_id,
            "checked_refs": [person], "result": result, "link_refs": links or []}, fmt_time(self.co.now()), "observed")

    def _check_times(self, request_id: str) -> list[str]:
        return [e["recorded_at"] for e in self.led.scan(1, None, "ConflictCheckPerformed")
                if e.get("payload") is not None and e["payload"].get("request_id") == request_id]

    def _conflict(self, req: dict, person: str) -> tuple[str, list[str]]:
        from .network import Cluster
        try:
            off = self.led.head()["ledger_offset"]
            k = self.cluster(req)
            cl = recorded_clusters(self.led, off).get(k) or Cluster(k, 0, ())
            staff = next(s for s in self.co.staff if s.id == person)
            return conflict(World.at(self.led, off), staff, cl, self.co.now(), self.co.shared_id_max, self.co.draws.link_days)
        except Exception:                                                  # noqa: BLE001 - any failure is unknown
            return "unknown", []

    def _left_out(self, req: dict) -> set[str]:
        """The requester; whoever was already drawn on the cluster in order_days (7.Q9: the order goes on from the
        next person, it does not start again); whoever asked about the cluster in the exclusion days (7.Q8)."""
        k, now = self.cluster(req), self.co.now()
        out: set[str] = set()                               # the requester is among the requests on k
        for e in self.requests():
            q = e["payload"]
            if self.cluster(e) != k:
                continue
            if parse_time(e["recorded_at"]) >= now - self.co.draws.exclusion_days * DAY_US:
                out.add(q["requested_by"])
            if parse_time(e["recorded_at"]) >= now - self.policy.order_days * DAY_US:
                out |= {self.drawn(q["request_id"])} - {None}
        return out

    def _draw(self, req: dict) -> bool:
        """One approver in the order of (seed, approve_request, cluster), skipping whoever is left out or not clear.
        Fewer than pool_min eligible: the request waits and an alarm goes off (7.T31)."""
        q = req["payload"]
        k = self.cluster(req)
        off = self.led.head()["ledger_offset"]
        pool = pool_of(self.led, self.co.staff, ROLE, off, self.co.draws)
        left = self._left_out(req) & set(pool)
        subs: list[Submission] = []
        chosen: list[str] = []
        n0 = len(self.checks(q["request_id"]))
        for u in order(self.co.seed_key, PURPOSE, k, [u for u in pool if u not in left]):
            if len(chosen) >= self.co.draws.pool_min:
                break
            result, links = self._conflict(req, u)
            sub = self._check(q["request_id"], u, result, links)
            sub.payload["check_id"] = f"chk:{q['request_id']}:{n0 + len(subs)}:{u}"
            subs.append(sub)
            (left.add if result != CLEAR else chosen.append)(u)
        got = pick(self.co.seed_key, PURPOSE, k, pool, left, 1, self.co.draws.pool_min)
        if got is None:
            self.co.alarms.append({"kind": "approver_pool_too_small", "request_id": q["request_id"]})
            return False
        self._write(subs)
        self.proofs[q["request_id"]] = got[1]
        return True

    def assignment(self, request_id: str) -> tuple[str, dict, str] | None:
        """What the drawn approver writes into InvestigationDecided: who, the draw proof, the check."""
        who = self.drawn(request_id)
        if who is None:
            return None
        chk = next(c["check_id"] for c in reversed(self.checks(request_id)) if c["checked_refs"] == [who])
        return who, self.proofs.get(request_id, {}), chk

    def _expire(self, request_id: str) -> None:
        _, proof, chk = self.assignment(request_id)
        p = {"decision_for": [request_id], "outcome": "expired", "decided_by": COORD.id, "draw_proof": proof or NO_PROOF,
             "conflict_check_ref": chk}
        self._write([Submission("InvestigationDecided", p, fmt_time(self.co.now()), "observed")])

    def _handled(self, decision_id: str) -> bool:
        return any(e.get("payload") is not None and e["payload"]["trigger_ref"] == decision_id
                   for e in self.led.scan(1, None, "CaseOpened")) or decision_id in self.done

    def requester_drop(self, req: dict) -> frozenset[str]:
        """Section 1 step 1 for a request: the requester's declared accounts, their holders and everything linked
        to them. Nothing declared, nothing found: only the requester, who holds nothing here (7.S2)."""
        w = World.at(self.led)
        me = next((s for s in self.co.staff if s.id == req["payload"]["requested_by"]), None)
        accs = set(me.accounts or ()) if me is not None else set()
        parties = {w.holder(a) for a in accs if w.holder(a)}
        return dropped_refs(w, linked_parties(w, parties, self.led, w.offset, self.params), accs - set(w.accounts))

    def _open(self, req: dict, decision: dict) -> str | None:
        """Approved: nothing when the cluster has an unclosed case already; otherwise open with a signal, sealed
        without one."""
        k = self.cluster(req)
        if "open" in self.unclosed(k):
            self.done.add(decision["id"])
            return "busy"
        sig = has_signal(self.led, k, self.co.now(), self.requester_drop(req), self.packs, self.params,
                         self.settings, self.policy.signal_window)
        q = req["payload"]
        got = self.open_case("human_request", decision["id"], k, q["scope"], "open" if sig else "sealed",
                             "case:" + q["request_id"], q["request_id"])
        if got == "busy":
            self.done.add(decision["id"])
        return got

    def open_case(self, kind: str, trigger_ref: str, k: str, scope: dict, mode: str, case_id: str, why: str
                  ) -> str | None:
        """Open a case on cluster k at its current version. A sealed case waits out the cool-off of a weak trigger
        (2.4) and is not opened beside another unclosed sealed case (4.Q11). A case the population caps refuse
        waits with an alarm; it is not dropped."""
        busy = self.unclosed(k)
        if mode in busy:
            return "busy"
        now = self.co.now()
        if mode == "sealed" and now < self.cooling_until(k):          # only weak triggers come here
            return "cooling"
        clusters = recorded_clusters(self.led, self.led.head()["ledger_offset"])
        ver = clusters[k].version if k in clusters else 1
        p = {"case_id": case_id, "trigger_kind": kind, "trigger_ref": trigger_ref, "subject_cluster_ref": f"{k}@{ver}",
             "scope": scope, "budget": self.co.budget_for(kind, "normal", now), "priority": "1", "read_mode": mode,
             "policy_version": self.policy_version(), "key_ref": f"key:{case_id}"}
        try:
            self.led.append([Submission("CaseOpened", p, fmt_time(now), "observed")], COORD, {case_id: 0})
        except WriteRejected as e:
            if e.code != "G":
                raise
            self.co.alarms.append({"kind": "trigger_waits", "trigger": why, "why": e.detail})
            return None
        self.co.tick(case_id)
        return mode

    def cooling_until(self, k: str) -> int:
        """2.4: a sealed run of a weak trigger on k that ended below the threshold holds new weak sealed runs for
        weak_cooloff days. Below the threshold = closed unread with nobody drawn to approve."""
        until = 0
        for e in self.led.scan(1, None, "CaseOpened"):
            p = e.get("payload")
            if p is None or p["read_mode"] != "sealed" or p["trigger_kind"] not in WEAK:
                continue
            if cluster_of(p["subject_cluster_ref"]) != k:
                continue
            evs = self.led.case_events(p["case_id"])
            closed = [x for x in evs if x["type"] == "CaseClosed"]
            drawn = any(x["type"] == "ConflictCheckPerformed" and (x.get("payload") or {}).get("purpose") == "approve"
                        for x in evs)
            if closed and not drawn and (closed[-1].get("payload") or {}).get("close_reason") == "scored_unread":
                until = max(until, parse_time(closed[-1]["recorded_at"]) + self.policy.weak_cooloff * DAY_US)
        return until

    def unclosed(self, cluster: str) -> set[str]:
        modes = set()
        for e in self.led.scan(1, None, "CaseOpened"):
            p = e.get("payload")
            if p is None or cluster_of(p["subject_cluster_ref"]) != cluster:
                continue
            life = self.led.life(p["case_id"])
            if life is not None and not life.closed:
                modes.add(p["read_mode"])
        return modes

    def policy_version(self) -> str:
        from .detect import policy_in_force
        off = self.led.head()["ledger_offset"]
        return policy_in_force(self.led, off, self.co.now())[0] or "policy:1"

    # ----- the basis audit (2.1) -----

    def audit_sample(self, month: str) -> list[str]:
        """basis_audit_rate of the month's requests, rounded up (one at least when there are any), in the seed's
        order."""
        ids = [e["payload"]["request_id"] for e in self.requests() if e["recorded_at"][:7] == month]
        n = -(-len(ids) * self.policy.basis_audit_rate.numerator // self.policy.basis_audit_rate.denominator)
        return order(self.co.seed_key, "basis_audit", month, ids)[:n]

    def open_basis(self, request_id: str, basis: bytes | None, nonce: bytes | None) -> bool:
        """The requester opens the basis. Not opened, or not matching: an alarm, and the right to request is held."""
        q = self.request(request_id)["payload"]
        ok = basis is not None and nonce is not None and basis_commitment(basis, nonce) == q["basis_commitment"]
        if not ok:
            self.locked.add(q["requested_by"])
            self.co.alarms.append({"kind": "basis_mismatch", "request_id": request_id})
        return ok

    def explained(self, person: str) -> None:
        """The audit role accepts the explanation."""
        self.locked.discard(person)
