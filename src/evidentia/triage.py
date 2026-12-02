"""The triage agent (part 4 sections 1 and 7, part 6 section 1.4, part 7 section 3.4).

Every alert gets exactly one AlertTriaged. The outcome is set by rule, not by a model:
- the cluster has an unclosed `open` case: merge the alert into it;
- the cluster has an unclosed sealed case opened from an alert (a case deferred by the caps, 7 section 3.4): merge;
- otherwise open a new case on the cluster, `open` when every meter that applies is below 100% (7.C1), `sealed`
  (deferred) when one is full. A sealed case from a sample or a weak trigger is never merged into (4 section 1).
When the sealed meter is full as well (7.C6) the alert waits untriaged; `detect.overdue` raises the alarm after
`triage_sla`. The triage agent never dismisses (6 section 1.4) and never computes harm: a proposal to move a case to
another tier, with a claim, is left to the model and is not made here.
"""

from __future__ import annotations

from .canon import fmt_time
from .caps import Meters
from .coordinator import Coordinator
from .detect import policy_in_force
from .intake import cluster_of
from .ledger import Identity, Ledger, Submission, WriteRejected
from .lifecycle import DAY_US
from .network import recorded_clusters
from .world import World

TRIAGE = Identity("agent", "agent:triage", "agent-runtime")
SCOPE_DAYS = 90                    # the window of a new case's scope, as for the sampled cases (7.Q6)


def untriaged(led: Ledger) -> list[dict]:
    """AlertRaised events with no AlertTriaged yet, in ledger order."""
    done = {p["alert_id"] for e in led.scan(type_="AlertTriaged") if (p := e.get("payload"))}
    return [e for e in led.scan(type_="AlertRaised") if (p := e.get("payload")) and p["alert_id"] not in done]


def unclosed_on(led: Ledger, cluster: str) -> list[dict]:
    """CaseOpened payloads of the cluster's cases not closed, in ledger order."""
    out = []
    for e in led.scan(type_="CaseOpened"):
        p = e.get("payload")
        if p is None or cluster_of(p["subject_cluster_ref"]) != cluster:
            continue
        life = led.life(p["case_id"])
        if life is not None and not life.closed:
            out.append(p)
    return out


def merge_target(led: Ledger, cluster: str) -> str | None:
    cases = unclosed_on(led, cluster)
    for p in cases:
        if p["read_mode"] == "open":
            return p["case_id"]
    for p in cases:
        if p["trigger_kind"] == "alert":                                 # deferred by the caps (7 section 3.4)
            return p["case_id"]
    return None


def _scope(led: Ledger, cluster: str, now: int) -> tuple[str, dict]:
    w = World.at(led)
    c = recorded_clusters(led, w.offset).get(cluster)
    refs = [r for r, _, t in c.members if t in ("core", "extended")] if c is not None else []
    accs = sorted({a for r in refs for a in ([r] if r in w.accounts else w.accounts_of(r))})
    ref = f"{cluster}@{c.version if c is not None else 1}"
    return ref, {"accounts": accs, "institutions": [led.institution_id],
                 "window": {"from": fmt_time(now - SCOPE_DAYS * DAY_US), "to": fmt_time(now)}}


def _opened(led: Ledger, co: Coordinator, alert: dict, now: int) -> dict | None:
    """The CaseOpened payload for the alert: open if no meter stops it, sealed if only the open meters do, None if
    the sealed meter is full too."""
    a = alert["payload"]
    k = cluster_of(a["subject_refs"][0])
    ref, scope = _scope(led, k, now)
    case_id = "case:" + a["alert_id"].split(":", 1)[-1]
    off = led.head()["ledger_offset"]
    p = {"case_id": case_id, "trigger_kind": "alert", "trigger_ref": alert["id"], "subject_cluster_ref": ref,
         "scope": scope, "budget": co.budget_for("alert", "normal", now), "priority": "1", "read_mode": "open",
         "policy_version": policy_in_force(led, off, now)[0] or "policy:1", "key_ref": f"key:{case_id}"}
    m = Meters(led, off)
    for mode in ("open", "sealed"):
        q = p | {"read_mode": mode}
        if not m.blocking(q, off):
            return q
    return None


def triage(led: Ledger, co: Coordinator) -> list[dict]:
    """Triage every alert still waiting, at the coordinator's clock. Returns the AlertTriaged payloads written."""
    out = []
    now = co.now()
    for alert in untriaged(led):
        a = alert["payload"]
        k = cluster_of(a["subject_refs"][0])
        target = merge_target(led, k)
        if target is not None:
            p = {"alert_id": a["alert_id"], "triage_outcome": "merge", "case_id": target}
            led.append([Submission("AlertTriaged", p, fmt_time(now), "inferred", derived_from=[alert["id"]])], TRIAGE,
                       {target: led.case_head(target)})
            out.append(p)
            continue
        opened = _opened(led, co, alert, now)
        if opened is None:
            co.alarms.append({"kind": "trigger_waits", "trigger": a["alert_id"], "why": "sealed cap full (7.C6)"})
            continue
        p = {"alert_id": a["alert_id"], "triage_outcome": "open_case", "case_id": opened["case_id"]}
        try:
            led.append([Submission("CaseOpened", opened, fmt_time(now), "observed"),
                        Submission("AlertTriaged", p, fmt_time(now), "inferred", derived_from=[alert["id"]])],
                       TRIAGE, {opened["case_id"]: 0})
        except WriteRejected as e:
            if e.code != "G":
                raise
            co.alarms.append({"kind": "trigger_waits", "trigger": a["alert_id"], "why": e.detail})
            continue
        co.tick(opened["case_id"])                                    # out of `opened` before a merge
        out.append(p)
    return out


__all__ = ["SCOPE_DAYS", "TRIAGE", "merge_target", "triage", "unclosed_on", "untriaged"]
