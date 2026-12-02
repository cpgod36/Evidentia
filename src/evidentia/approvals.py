"""When a decision needs a second person (part 7 section 6). The write layer recomputes it; a lower claim is refused.

    risky_clear(V) =
         c1_verdict is a suspicious typology AND (fallback dossier | insufficient | challenge not_run
                                                 | stale_claims_dropped)
      OR the dossier rests on an override left unresolved_ambiguous
      OR the dossier rests on novel_legit
      OR an override lowers the typology of c1_verdict

`not_suspicious` and `monitor` need two people when risky_clear holds (7.Q1); `suspicious_report` needs one.
"""

from __future__ import annotations

from .ledger import Ledger

TYPOLOGY, NOVEL = "typology", "novel_legit"
CLEARING = frozenset({"not_suspicious", "monitor"})


def weak_dossier(d: dict) -> bool:
    return (d.get("produced_by") == "rule_fallback" or d.get("fallback_reason") == "insufficient"
            or d.get("challenge_status") == "not_run" or "stale_claims_dropped" in (d.get("flags") or []))


def risky_clear(d: dict, ambiguous: set[str]) -> bool:
    """`d` is the latest DossierSubmitted; `ambiguous` the overrides whose last verdict is unresolved_ambiguous.
    The agent's table is the checker's table plus the overrides, so a dossier rests on its overrides exactly when
    the two verdicts differ."""
    c1, agent = d["c1_verdict"]["top"], d["agent_verdict"]["top"]
    suspicious = c1["hypothesis_kind"] == TYPOLOGY
    moved = agent != c1
    ids = {o["id"] for o in d.get("overrides") or []}
    return ((suspicious and weak_dossier(d))
            or (moved and bool(ids & ambiguous))
            or agent["hypothesis_kind"] == NOVEL
            or (suspicious and moved))


def required(outcome: str, risky: bool) -> int:
    return 2 if outcome in CLEARING and risky else 1


def case_state(led: Ledger, case_id: str) -> tuple[dict | None, set[str]]:
    """The latest dossier of the case and the overrides last judged unresolved_ambiguous."""
    dossier, status = None, {}
    for e in led.case_events(case_id):
        p = e.get("payload")
        if p is None:
            continue
        if e["type"] == "DossierSubmitted":
            dossier = p
        elif e["type"] == "HypothesisChallenged":
            for v in p["override_verdicts"]:
                status[v["override_id"]] = v["status"]
    return dossier, {o for o, s in status.items() if s == "unresolved_ambiguous"}


def disposition_gate(p: dict, who, led: Ledger) -> list[str]:
    """7.T34: a disposition that claims fewer approvals than section 6 requires is refused."""
    dossier, ambiguous = case_state(led, p["case_id"])
    if dossier is None:
        return []
    need = required(p["outcome"], risky_clear(dossier, ambiguous))
    if int(p["approvals_required"]) < need:
        return [f"{p['outcome']} on this dossier needs {need} people (7.T34)"]
    return []
