"""The sealed mode (part 7 section 3): what a sealed run scored, and the card two people see before they decide.

Nobody reads a sealed case. So the result looks at both verdicts: the checker's and the agent's (7.Q4). The agent
alone may not clear a cluster the rules find suspicious; there is nobody to catch it, as there is in an open case.

    not scored   K reached, budget or time used up, a dossier the checker could not replay (a rule fallback)
    above        c1_verdict or agent_verdict is a typology or unclassified; or the dossier is clean on a condition
                 that would need a second person in an open case (section 6)
    below        otherwise

Not scored counts as above. The card shows codes and bands only (7.Q11): an exact score next to an exact harm
names the cluster.
"""

from __future__ import annotations

from .approvals import case_state, risky_clear
from .ledger import Ledger
from .network import recorded_clusters

ABOVE, BELOW, NOT_SCORED = "above", "below", "not_scored"
SUSPICIOUS = frozenset({"typology", "unclassified"})


def result(dossier: dict, ambiguous: set[str]) -> str:
    """Section 3.2 for a handed-in dossier."""
    if dossier.get("produced_by") == "rule_fallback":
        return NOT_SCORED
    kinds = {dossier["c1_verdict"]["top"]["hypothesis_kind"], dossier["agent_verdict"]["top"]["hypothesis_kind"]}
    if kinds & SUSPICIOUS or risky_clear(dossier, ambiguous):
        return ABOVE
    return BELOW


def handed_in(led: Ledger, case_id: str) -> dict | None:
    """The dossier that ends the sealed run: the latest one handed in after a challenge, or one that says the
    challenge did not run. A dossier before its challenge is not the end."""
    challenged = False
    last = None
    for e in led.case_events(case_id):
        p = e.get("payload")
        if p is None:
            continue
        if e["type"] == "HypothesisChallenged":
            challenged = True
        elif e["type"] == "DossierSubmitted" and (challenged or p["challenge_status"] == "not_run"):
            last = p
    return last


def harm_band(x: int) -> str:
    """Under 10 million; 10 to 100 million; 100 million to 1 billion; 1 billion and up (harm_high opens now)."""
    return ("under_10m" if x < 10_000_000 else "10m_100m" if x < 100_000_000
            else "100m_1b" if x < 1_000_000_000 else "1b_up")


def size_band(n: int) -> str:
    return "1" if n <= 1 else "2_5" if n <= 5 else "6_20" if n <= 20 else "over_20"


def coverage_band(c) -> str:
    from fractions import Fraction
    c = Fraction(str(c))
    return "under_70" if c < Fraction(7, 10) else "70_90" if c < Fraction(9, 10) else "90_up"


def card(led: Ledger, case_id: str, scored: str) -> dict:
    """Section 3.3: what the two people see before deciding. No identity, token, account, amount, time, text,
    claim, override, trigger, or how often the cluster was scored."""
    opened = next(e["payload"] for e in led.case_events(case_id) if e["type"] == "CaseOpened")
    k = opened["subject_cluster_ref"].split("@", 1)[0]
    cl = recorded_clusters(led, led.head()["ledger_offset"]).get(k)
    size = len([m for m in cl.members if m[2] in ("core", "extended")]) if cl else 1
    out: dict = {"result": scored, "cluster_size": size_band(size)}
    d = handed_in(led, case_id)
    if d is None:
        return out
    c1, agent = d["c1_verdict"]["top"], d["agent_verdict"]["top"]
    top = c1 if c1["hypothesis_kind"] in SUSPICIOUS and agent["hypothesis_kind"] not in SUSPICIOUS else agent
    out["top_kind"] = top["hypothesis_kind"]
    if top["hypothesis_kind"] == "typology":
        out["typology"] = top["id"]
        out["indicators"] = sorted((r["indicator_id"], r["state"], coverage_band(r["coverage"]))
                                   for r in d.get("indicator_table") or [] if r["typology_id"] == top["id"])
    out["harm"] = harm_band(int(d["amount_at_risk"]))
    return out


def decisions(led: Ledger, case_id: str) -> tuple[list[str], dict[str, str]]:
    drawn = [e["payload"]["checked_refs"][0] for e in led.case_events(case_id)
             if e["type"] == "ConflictCheckPerformed" and e.get("payload") and e["payload"]["purpose"] == "approve"
             and e["payload"]["result"] == "clear"]
    said = {e["payload"]["decided_by"]: e["payload"]["outcome"] for e in led.case_events(case_id)
            if e["type"] == "InvestigationDecided" and e.get("payload")}
    return drawn, said


def card_for(led: Ledger, case_id: str, person: str, scored: str) -> dict:
    """The card for one of the two people drawn. Each decides alone: the other's decision shows only once both
    have written theirs. Anyone else gets nothing (7.T11: there is no way to the dossier)."""
    drawn, said = decisions(led, case_id)
    if person not in drawn:
        raise PermissionError("only the two people drawn see the card of a sealed case")
    both = all(u in said for u in drawn[:2])
    other = next((u for u in drawn[:2] if u != person), None)
    return {"card": card(led, case_id, scored), "mine": said.get(person),
            "other": said.get(other) if both else None}


def score_of(led: Ledger, case_id: str) -> str | None:
    """The result of a handed-in sealed run, or None while it runs."""
    d = handed_in(led, case_id)
    if d is None:
        return None
    _, ambiguous = case_state(led, case_id)
    return result(d, ambiguous)
