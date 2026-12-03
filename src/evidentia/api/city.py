"""Part 12 section 2.1: the city beside the dashboard, and the stream that tells the screens something changed.

    city(t, person)      ->  the houses, the clusters that have a case, and Evi's state; writes nothing
    snapshot(t, person)  ->  what /api/events compares from one look to the next

The city is for finding one's way only: it carries no number that is not in a dossier, and no id of the ledger.
Houses and clusters go under opaque names keyed by the trial's seed, so reading the city opens nothing of a case
and needs no RecordAccessed (5.2: "Ghi sổ: Không"). A cluster's colour (12.G5) is shown to the people on its case
only, and never for a sealed case (12.H4): the others see that the cluster has a case, not what it is.
"""

from __future__ import annotations

import hashlib
import hmac

from ..coordinator import PHASE_ROLE
from ..network import recorded_clusters
from .reviewer import LEGIT, ApiError, Trial, _latest_dossier, cases, dashboard

# Evi's states (2.1): Rảnh, Suy nghĩ, Tập trung, Lần theo, Ra hồ sơ, Model lỗi
IDLE, THINKING, FOCUS, TRACING, FILING, MODEL_ERROR = "idle", "thinking", "focus", "tracing", "filing", "model_error"
TRACE_TOOLS = frozenset({"trace_funds"})
FILE_TOOLS = frozenset({"submit_dossier", "challenge", "draft_action"})
LOOK_BACK = 64                                   # agent steps looked at to find the agent's last one
WITH_AGENT = frozenset(s for s, role in PHASE_ROLE.items() if role != "qa")   # under_review is with people


def _name(t: Trial, kind: str, ref: str) -> str:
    return kind + ":" + hmac.new(t.seed, f"city|{kind}|{ref}".encode(), hashlib.sha256).hexdigest()[:10]


def tone(kind: str | None) -> str | None:
    """12.G5: amber for a suspicious pattern, violet for "not yet a pattern", green for a lawful explanation."""
    if kind == "typology":
        return "suspicious"
    if kind == "unclassified":
        return "unclassified"
    return "legit" if kind in LEGIT else None


def _live(t: Trial) -> list:
    return [life for c in cases(t.led) if (life := t.led.life(c)) is not None and not life.closed]


def evi(t: Trial) -> dict:
    """Evi's state from the ledger (2.1): the agent's last step, if its case is still with the agent. A case that
    has gone to people or closed leaves Evi idle. The validator's and the core's own steps are not Evi's."""
    rows = t.led.db.execute("SELECT ledger_offset FROM events WHERE type = 'AgentStepRecorded'"
                            " ORDER BY ledger_offset DESC LIMIT ?", (LOOK_BACK,)).fetchall()
    for (offset,) in rows:
        e = t.led.scan(offset, offset)[0]
        if e["actor"]["kind"] != "agent" or not e.get("payload"):
            continue
        p = e["payload"]
        life = t.led.life(p["case_id"])
        if life is None or life.status not in WITH_AGENT:
            break
        cluster = _cluster_of(t, p["case_id"])
        where = _name(t, "c", cluster) if cluster else None
        if p["tool"] == "model_call":
            state = MODEL_ERROR if p["status"] == "error" else THINKING
        elif p["tool"] in TRACE_TOOLS:
            state = TRACING
        elif p["tool"] in FILE_TOOLS:
            state = FILING
        else:
            state = FOCUS
        return {"state": state, "cluster": where}
    return {"state": IDLE, "cluster": None}


def _cluster_of(t: Trial, case_id: str) -> str | None:
    for e in t.led.case_events(case_id):
        if e["type"] == "CaseOpened" and e.get("payload"):
            return e["payload"]["subject_cluster_ref"].split("@", 1)[0]
    return None


def city(t: Trial, person: str) -> dict:
    """2.1. Not on a real ledger (no city there). Houses are the world's customers, one each; a house in a cluster
    that has a live case names that cluster."""
    if t.led.ledger_kind != "synthetic":
        raise ApiError(404, "not_found")
    head = t.led.head()["ledger_offset"]
    clusters = recorded_clusters(t.led, head)
    live = {}
    for life in _live(t):
        cl = _cluster_of(t, life.case_id)
        if cl is None or cl not in clusters:
            continue
        d = _latest_dossier(t.led, life.case_id)
        sees = person in life.assignees and life.read_mode != "sealed" and d is not None
        kind = d["payload"]["agent_verdict"]["top"]["hypothesis_kind"] if sees else None
        live.setdefault(cl, set()).add(tone(kind))
    home = {r: cl for cl in live for r, _, _ in clusters[cl].members}
    world = t.tb.world(head)
    houses = sorted(({"house": _name(t, "h", pid), "kind": p.get("party_kind"),
                      "cluster": _name(t, "c", home[pid]) if pid in home else None}
                     for pid, p in world.parties.items()), key=lambda h: h["house"])
    out = []
    for cl, tones in live.items():
        shown = sorted(x for x in tones if x)
        out.append({"cluster": _name(t, "c", cl), "tone": shown[0] if len(shown) == 1 else None})
    return {"houses": houses, "clusters": sorted(out, key=lambda c: c["cluster"]), "evi": evi(t)}


def snapshot(t: Trial, person: str) -> dict:
    """What the screens are told about (5.2, /api/events): the dashboard changed, Evi changed, a dossier has a
    new version. Only cases this person is on; the stream carries which, never what is in them."""
    versions = {}
    for c in cases(t.led):
        life = t.led.life(c)
        if life is not None and person in life.assignees and life.dossier is not None:
            versions[c] = life.dossier[1]
    return {"dashboard": dashboard(t, person), "evi": evi(t), "dossiers": versions}


def changes(before: dict | None, now: dict) -> list[tuple[str, dict]]:
    """The events to send between two snapshots, in a fixed order."""
    if before is None:
        return []
    out = []
    if before["dashboard"] != now["dashboard"]:
        out.append(("dashboard", {}))
    if before["evi"] != now["evi"]:
        out.append(("evi", now["evi"]))
    for c in sorted(now["dossiers"]):
        if before["dossiers"].get(c) != now["dossiers"][c]:
            out.append(("dossier", {"case_id": c, "version": now["dossiers"][c]}))
    return out


__all__ = ["FILING", "FOCUS", "IDLE", "MODEL_ERROR", "THINKING", "TRACING", "changes", "city", "evi", "snapshot",
           "tone"]
