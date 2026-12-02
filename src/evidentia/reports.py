"""Victim reports and linked cases (part 7 sections 2.2 and 2.3), on top of the request intake.

A report is a trigger only when the ledger matched it to transfers: what the reporter claims is not trusted (7.T5).
Its cluster is the recorded entity on the other end of those transfers. Then:

- the cluster has an unclosed open case: nothing opens; the report waits in that case's tray, and the people on the
  case see how many independent reports there are, never what they say;
- the cluster has a signal without the reporter, the attester and their links: an open case;
- no signal and fewer than reports_direct independent reports: a sealed run;
- no signal and reports_direct or more: two people drawn at random decide. Both approve: open. One declines or the
  time runs out: sealed, never dropped (7.T7).

Independent: reporters not linked to each other (part 2 section 3.2: one per person, device and cluster), each
account 90 days old when they report, counted over 90 days (7.T6). A report is only a trigger: it makes no
indicator true, however many there are.
"""

from __future__ import annotations

from .canon import fmt_time, parse_time
from .coordinator import COORD
from .intake import NO_PROOF, Intake, cluster_of, dropped_refs, fires_again, has_signal, linked_parties
from .ledger import Ledger, Submission
from .network import recorded_clusters
from .people import CLEAR, order, pick, pool_of
from .world import DAY_US, World

PURPOSE = "approve_report"
ROLE = "approver"


class Reports:
    def __init__(self, it: Intake):
        self.it, self.co, self.led = it, it.co, it.led
        self.pol = it.policy
        self.proofs: dict[str, dict] = {}                   # report -> the draw proof of its two approvers
        self.done: set[str] = set()                         # reports that are settled without a case of their own

    # ----- reading -----

    def reports(self) -> list[dict]:
        return [e for e in self.led.scan(1, None, "VictimReportReceived") if e.get("payload") is not None]

    def report(self, report_id: str) -> dict:
        return next(e for e in self.reports() if e["payload"]["report_id"] == report_id)

    def matched(self, rep: dict, w: World) -> list:
        """The matched transfers that are in the ledger."""
        return [w.transfers[t] for t in rep["payload"]["matched_transfer_refs"] if t in w.transfers]

    def is_trigger(self, rep: dict, w: World) -> bool:
        p = rep["payload"]
        if p["intake_method"] == "agent_drafted" and not p.get("attested_by"):
            return False                                    # the catalog rule
        return bool(self.matched(rep, w))

    def cluster(self, rep: dict, w: World, clusters: dict) -> str | None:
        """The recorded entity, core or extended, on the other end of the matched transfers."""
        me = rep["payload"]["reporter_account_ref"]
        mine = {me, w.holder(me)}
        ends = {x for t in self.matched(rep, w) for x in (t.frm, t.to)} - mine
        refs = (ends | {w.holder(x) for x in ends if w.holder(x)}) - mine
        for cid, c in sorted(clusters.items()):
            if {r for r, _, t in c.members if t in ("core", "extended")} & refs:
                return cid
        return None

    def checks(self, report_id: str) -> list[dict]:
        return [e["payload"] for e in self.led.scan(1, None, "ConflictCheckPerformed")
                if e.get("payload") is not None and report_id in (e["payload"].get("report_ids") or [])]

    def drawn(self, report_id: str) -> list[str]:
        """The two approvers of the report's draw: the clear checks, in order."""
        return [c["checked_refs"][0] for c in self.checks(report_id) if c["result"] == CLEAR][:2]

    def independent(self, k: str, now_us: int) -> list[str]:
        """The reports on k in report_window that count, in the order they came: a report whose reporter is the
        same person as, or linked to, the reporter of one already counted does not count again."""
        w = World.at(self.led)
        clusters = recorded_clusters(self.led, w.offset)
        since = now_us - self.pol.report_window * DAY_US
        kept: list[str] = []
        taken: set[str] = set()
        for e in self.reports():
            at = parse_time(e["recorded_at"])
            if at < since or not self.is_trigger(e, w) or self.cluster(e, w, clusters) != k:
                continue
            acc = e["payload"]["reporter_account_ref"]
            a = w.accounts.get(acc)
            if a is None or at - a["at"] < self.pol.account_age_days * DAY_US:
                continue
            party = w.holder(acc) or acc
            group = linked_parties(w, {party}, self.led, w.offset, self.it.params)
            if group & taken:
                continue
            kept.append(e["payload"]["report_id"])
            taken |= {party}
        return kept

    def count_on(self, case_id: str) -> int:
        """What the people on an open case see: the number of independent reports on its cluster, nothing else."""
        opened = next(e["payload"] for e in self.led.case_events(case_id) if e["type"] == "CaseOpened")
        return len(self.independent(cluster_of(opened["subject_cluster_ref"]), self.co.now()))

    # ----- section 1 for a report -----

    def report_drop(self, rep: dict) -> frozenset[str]:
        """The reporter, the attester (their declared accounts) and every unit linked to them."""
        w = World.at(self.led)
        p = rep["payload"]
        accs = {p["reporter_account_ref"]}
        att = next((s for s in self.co.staff if s.id == p.get("attested_by")), None)
        if att is not None:
            accs |= set(att.accounts or ())
        parties = {w.holder(a) for a in accs if w.holder(a)}
        return dropped_refs(w, linked_parties(w, parties, self.led, w.offset, self.it.params), accs - set(w.accounts))

    # ----- the coordinator's side -----

    def tick(self, report_id: str) -> str | None:
        rep = self.report(report_id)
        if report_id in self.done or self._handled(rep):
            return None
        w = World.at(self.led)
        if not self.is_trigger(rep, w):
            self.done.add(report_id)
            return "not_a_trigger"
        k = self.cluster(rep, w, recorded_clusters(self.led, w.offset))
        if k is None:
            self.done.add(report_id)
            return "no_cluster"
        if "open" in self.it.unclosed(k):
            self.done.add(report_id)
            return "waits"
        if self.checks(report_id):
            return self._decided(rep, k)
        now = self.co.now()
        if has_signal(self.led, k, now, self.report_drop(rep), self.it.packs, self.it.params, self.it.settings,
                      self.pol.signal_window):
            return self._case(rep, k, rep["id"], "open")
        ids = self.independent(k, now)
        if report_id in ids and len(ids) >= self.pol.reports_direct:
            return "drawn" if self._draw(rep, k, ids) else None
        return self._case(rep, k, rep["id"], "sealed")

    def _decided(self, rep: dict, k: str) -> str | None:
        rid = rep["payload"]["report_id"]
        decided = self.it.decisions({rid})
        if any(d["payload"]["outcome"] in ("declined", "expired") for d in decided):
            return self._case(rep, k, decided[-1]["id"], "sealed")              # not dropped (7.T7)
        approved = {d["payload"]["decided_by"] for d in decided if d["payload"]["outcome"] == "approved"}
        if len(approved) >= 2:
            return self._case(rep, k, decided[-1]["id"], "open")
        since = max(parse_time(e["recorded_at"]) for e in self.led.scan(1, None, "ConflictCheckPerformed")
                    if e.get("payload") is not None and rid in (e["payload"].get("report_ids") or []))
        if self.co.now() >= since + self.co.policy.decision_ttl_days * DAY_US:
            chk = self.checks(rid)[-1]["check_id"]
            p = {"decision_for": sorted(self.checks(rid)[-1]["report_ids"]), "outcome": "expired",
                 "decided_by": COORD.id, "draw_proof": self.proofs.get(rid) or NO_PROOF, "conflict_check_ref": chk}
            self.led.append([Submission("InvestigationDecided", p, fmt_time(self.co.now()), "observed")], COORD)
            return "expired"
        return None

    def _case(self, rep: dict, k: str, trigger_ref: str, mode: str) -> str | None:
        p = rep["payload"]
        w = World.at(self.led)
        accs = sorted({x for t in self.matched(rep, w) for x in (t.frm, t.to)} - {p["reporter_account_ref"]})
        start = min(t.at for t in self.matched(rep, w))
        scope = {"accounts": accs, "institutions": [self.led.institution_id],
                 "window": {"from": fmt_time(start), "to": fmt_time(self.co.now())}}
        got = self.it.open_case("victim_report", trigger_ref, k, scope, mode,
                                "case:" + p["report_id"], p["report_id"])
        if got == "busy":
            self.done.add(p["report_id"])
        return got

    def _handled(self, rep: dict) -> bool:
        rid = rep["payload"]["report_id"]
        refs = {rep["id"]} | {d["id"] for d in self.it.decisions({rid})}
        return any(e.get("payload") is not None and e["payload"]["trigger_ref"] in refs
                   for e in self.led.scan(1, None, "CaseOpened"))

    def _left_out(self, k: str, ids: list[str]) -> set[str]:
        """Whoever attested a report or asked about k in the exclusion days (7.Q8, 7.T8), and whoever was already
        drawn on k for reports in order_days (the order goes on, as for requests)."""
        now = self.co.now()
        w = World.at(self.led)
        clusters = recorded_clusters(self.led, w.offset)
        out: set[str] = set()
        for e in self.reports():
            if parse_time(e["recorded_at"]) < now - self.co.draws.exclusion_days * DAY_US:
                continue
            if e["payload"]["report_id"] in ids or self.cluster(e, w, clusters) == k:
                if e["payload"].get("attested_by"):
                    out.add(e["payload"]["attested_by"])
                if parse_time(e["recorded_at"]) >= now - self.it.policy.order_days * DAY_US:
                    out |= set(self.drawn(e["payload"]["report_id"]))
        for e in self.it.requests():
            if self.it.cluster(e) == k and parse_time(e["recorded_at"]) >= now - self.co.draws.exclusion_days * DAY_US:
                out.add(e["payload"]["requested_by"])
        return out

    def _draw(self, rep: dict, k: str, ids: list[str]) -> bool:
        """Two approvers in the order of (seed, approve_report, cluster), each checked for conflicts first."""
        rid = rep["payload"]["report_id"]
        off = self.led.head()["ledger_offset"]
        pool = pool_of(self.led, self.co.staff, ROLE, off, self.co.draws)
        left = self._left_out(k, ids) & set(pool)
        subs: list[Submission] = []
        chosen: list[str] = []
        for u in order(self.co.seed_key, PURPOSE, k, [u for u in pool if u not in left]):
            if len(chosen) >= max(2, self.co.draws.pool_min):
                break
            result, links = self._conflict(k, u)
            subs.append(Submission("ConflictCheckPerformed", {
                "check_id": f"chk:{rid}:{len(subs)}:{u}", "purpose": "approve", "report_ids": sorted(ids),
                "checked_refs": [u], "result": result, "link_refs": links}, fmt_time(self.co.now()), "observed"))
            (left.add if result != CLEAR else chosen.append)(u)
        got = pick(self.co.seed_key, PURPOSE, k, pool, left, 2, self.co.draws.pool_min)
        if got is None:
            self.co.alarms.append({"kind": "approver_pool_too_small", "report_id": rid})
            return False
        self.led.append(subs, COORD)
        self.proofs[rid] = got[1]
        return True

    def _conflict(self, k: str, person: str) -> tuple[str, list[str]]:
        return self.it._conflict({"payload": {"subject_refs": [k]}}, person)

    def assignment(self, report_id: str, person: str) -> tuple[dict, str]:
        """What a drawn approver writes into InvestigationDecided: the draw proof and their check."""
        chk = next(c for c in self.checks(report_id) if c["checked_refs"] == [person])
        return self.proofs.get(report_id, NO_PROOF), chk["check_id"]

    def decision_gate(self, p: dict, who, led: Ledger) -> list[str]:
        """The request rules, and for reports: the decider is neither an attester of a report decided nor anyone
        but the two drawn; expired is the coordinator's."""
        bad = self.it.decision_gate(p, who, led)
        for e in self.reports():
            q = e["payload"]
            if q["report_id"] not in p["decision_for"]:
                continue
            if q.get("attested_by") and p["decided_by"] == q["attested_by"]:
                bad.append("the attester of a report does not decide on it")
            if p["outcome"] == "expired":
                if who.kind != "coordinator":
                    bad.append("expired is written by the coordinator")
            elif p["decided_by"] not in self.drawn(q["report_id"]):
                bad.append("only the two drawn approvers decide (5.1)")
        return sorted(set(bad))

    # ----- 2.3: a linked case -----

    def trigger_drop(self, case_id: str) -> frozenset[str]:
        """The people behind the root trigger of a case, with their links: a linked case is opened on the other
        cluster's own signal, without them."""
        opened = next(e["payload"] for e in self.led.case_events(case_id) if e["type"] == "CaseOpened")
        seen: set[str] = set()
        while opened["trigger_kind"] == "sealed_escalation" and opened["case_id"] not in seen:
            seen.add(opened["case_id"])
            prev = ((self.led.get(opened["trigger_ref"]) or {}).get("payload") or {}).get("case_id")
            if prev is None:
                break
            opened = next(e["payload"] for e in self.led.case_events(prev) if e["type"] == "CaseOpened")
        trig = self.led.get(opened["trigger_ref"]) or {}
        ids = set((trig.get("payload") or {}).get("decision_for") or [])
        if trig.get("type") == "VictimReportReceived":
            ids.add(trig["payload"]["report_id"])
        out: frozenset[str] = frozenset()
        for e in self.it.requests():
            if e["payload"]["request_id"] in ids:
                out |= self.it.requester_drop(e)
        for e in self.reports():
            if e["payload"]["report_id"] in ids:
                out |= self.report_drop(e)
        return out

    def link(self, src: str, new: str, cluster_ref: str, scope: dict, shared_refs: list[str], confidence: str,
             proposed_by: str) -> str:
        """2.3: open a linked case on another cluster only when that cluster has its own signal; never sealed.
        The write layer keeps it one step (a linked case opens no linked case)."""
        k = cluster_of(cluster_ref)
        if not has_signal(self.led, k, self.co.now(), self.trigger_drop(src), self.it.packs, self.it.params,
                          self.it.settings, self.pol.signal_window):
            return "no_signal"
        if "open" in self.it.unclosed(k):
            return "busy"
        now = self.co.now()
        root = next(e["id"] for e in self.led.case_events(src) if e["type"] == "CaseOpened")
        p = {"case_id": new, "trigger_kind": "linked_case", "trigger_ref": "@1", "subject_cluster_ref": cluster_ref,
             "scope": scope, "budget": self.co.budget_for("linked_case", "normal", now), "priority": "1",
             "read_mode": "open", "policy_version": self.it.policy_version(), "key_ref": f"key:{new}"}
        link = Submission("CasesLinked", {"case_a": src, "case_b": new, "shared_refs": list(shared_refs),
                                          "confidence": confidence, "proposed_by": proposed_by},
                          fmt_time(now), "inferred", confidence=confidence, derived_from=[root])
        self.led.append([Submission("CaseOpened", p, fmt_time(now), "observed"), link], COORD,
                        {new: 0, src: self.led.case_head(src)})
        self.co.tick(new)
        return "open"

    # ----- 7.S3: an alert on a cluster under a sealed run -----

    def alert_route(self, alert: dict) -> str:
        """What an alert on a cluster with an unclosed sealed case leads to:
        - a deferred case (held by the caps): the alert merges into it (3.4);
        - a sample case: a new open case, always;
        - a weak case: a new open case only if the alert fires again without the people behind the weak trigger
          and their links (7.S3). Otherwise the requester could raise the alert themselves.
        'open', 'merge' or 'no'."""
        from .lifecycle import SEALED_KIND
        k = cluster_of(alert["payload"]["subject_refs"][0])
        route = "open"
        for e in self.led.scan(1, None, "CaseOpened"):
            p = e.get("payload")
            if p is None or cluster_of(p["subject_cluster_ref"]) != k:
                continue
            life = self.led.life(p["case_id"])
            if life is None or life.closed or life.read_mode != "sealed":     # a released case is open now
                continue
            kind = SEALED_KIND.get(p["trigger_kind"], "weak")
            if kind == "deferred":
                return "merge"
            if kind == "weak" and not fires_again(self.led, alert, k, self.trigger_drop(p["case_id"]),
                                                  self.it.packs, self.it.params, self.it.settings):
                route = "no"
        return route

    def alert_gate(self, p: dict, who, led: Ledger) -> list[str]:
        """The write layer side of 7.S3 for CaseOpened{alert, open}."""
        if p["trigger_kind"] != "alert" or p["read_mode"] != "open":
            return []
        alert = led.get(p["trigger_ref"])
        if alert is None or alert.get("type") != "AlertRaised" or alert.get("payload") is None:
            return []
        route = self.alert_route(alert)
        if route == "merge":
            return ["the cluster has a deferred sealed case: the alert merges into it (7 section 3.4)"]
        if route == "no":
            return ["without the people behind the weak trigger the alert does not fire (7.S3)"]
        return []


def all_of(*gates):
    """Several write gates on one event type."""
    def gate(p, who, led):
        return [m for g in gates for m in g(p, who, led)]
    return gate
