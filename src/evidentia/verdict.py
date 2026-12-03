"""Part 5 section 1 on the ledger: the checker's own verdicts for a dossier.

    score_typology (every pack in force)  ->  raw table
    deterministic look-alikes             ->  deterministic table  -> ranking -> c1_verdict
    overrides that take effect            ->  table after them     -> ranking -> agent_verdict

The raw table is `score_typology` of every pack the case's round uses (6.Q13), recomputed here without recording
an agent step; the look-alikes that stand are those whose every test is met (5.B2); 5.B6 comes from the packs'
`demote_to_unclassified`. The frozen g (`g_version`) is given, one Scoring per published pack. The agent's own
verdicts and confidence are overwritten (5.T26). No pack or look-alike name is written here (10.N6).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

from .decision import MET, Decision, DecisionPolicy, LookAlike, Override, Scoring, Situation, decide, settle
from .tools import Toolbox, ToolError, _score_typology, typology_versions


@dataclass(frozen=True)
class GModel:
    """A frozen g: its id and one Scoring per pack it was fitted for (part 5 section 3)."""
    g_version: str
    scorings: dict[str, Scoring]


@dataclass(frozen=True)
class Board:
    """What score_typology said for one pack on the case's cluster."""
    typology_id: str
    version: int
    rows: list[dict]
    look_alikes: list[dict]
    demoted: list[str]


def boards(tb: Toolbox, case_id: str, offset: int) -> list[Board]:
    """score_typology of every pack in force for the round, in typology order."""
    case = tb.case(case_id, offset)
    out = []
    for tid, version in sorted(typology_versions(tb, case_id, offset).items()):
        rows, meta, _ = _score_typology(tb, case, {"typology_id": tid}, offset)
        out.append(Board(tid, version, rows, list(meta["look_alikes"]), list(meta["demote_to_unclassified"])))
    return out


def _day(at: str) -> date:
    return date.fromisoformat(at[:10])


def alerts_on(tb: Toolbox, case_id: str, offset: int) -> tuple[frozenset[str], bool]:
    """The packs whose detection rule fired on the case's cluster, and whether an alert on it falls in the case's
    window (section 4, steps 4 and 5)."""
    case = tb.case(case_id, offset)
    a, b = case.window
    fired: set[str] = set()
    in_window = False
    for e in tb.led.scan(1, offset, "AlertRaised"):
        p = e.get("payload")
        if p is None or case.cluster_id not in {r.split("@", 1)[0] for r in p["subject_refs"]}:
            continue
        if p.get("typology_id"):
            fired.add(p["typology_id"])
        d = _day(e["occurred_at"])
        if (a is None or d >= a) and (b is None or d <= b):
            in_window = True
    return frozenset(fired), in_window


def situation(tb: Toolbox, case_id: str, offset: int, g: GModel) -> Situation:
    bs = boards(tb, case_id, offset)
    raw: dict[str, str] = {}
    las: dict[str, LookAlike] = {}
    standing: set[str] = set()
    demoted: set[str] = set()
    scorings = []
    for bd in bs:
        s = g.scorings.get(bd.typology_id)
        if s is None:
            raise ToolError("infra", "g_missing")              # a pack is published only with g fitted (6.4)
        cells = {r["indicator_id"]: r["state"] for r in bd.rows}
        if set(s.cells()) != set(cells):
            raise ToolError("infra", "g_stale")
        raw |= cells
        scorings.append(s)
        for r in bd.look_alikes:
            las[r["look_alike_id"]] = LookAlike(r["look_alike_id"], bd.typology_id, frozenset(r["explains"]))
            if r["test_id"] == "all" and r["state"] == MET:
                standing.add(r["look_alike_id"])
        demoted |= set(bd.demoted)
    fired, in_window = alerts_on(tb, case_id, offset)
    return Situation(raw, tuple(scorings), las, frozenset(standing), frozenset(demoted), fired, in_window,
                     look_alike_rank(tb, bs, offset))


def look_alike_rank(tb: Toolbox, bs: list[Board], offset: int) -> tuple[str, ...]:
    """Packs in the order they were first published, each pack's look-alikes in the order it declares them
    (part 5 section 9: the default of `look_alike_order`)."""
    first: dict[str, int] = {}
    for e in tb.led.scan(1, offset, "TypologyPublished"):
        if e.get("payload") is not None:
            first.setdefault(e["payload"]["typology_id"], e["ledger_offset"])
    out: list[str] = []
    for bd in sorted(bs, key=lambda b: (first.get(b.typology_id, offset + 1), b.typology_id)):
        run = tb.packs.get((bd.typology_id, bd.version))
        out += [x for x in (run.pack.look_alikes if run is not None else ()) if x not in out]
    return tuple(out)


def verdicts(tb: Toolbox, case_id: str, offset: int, payload: dict, overrides: Iterable[Override], g: GModel,
             policy: DecisionPolicy) -> tuple[dict, Decision]:
    """The dossier payload with what the checker computes put in: both verdicts, the indicator table, the
    confidence, the pack versions of the round and the g version."""
    sit = situation(tb, case_id, offset, g)
    d = decide(sit, overrides, policy)
    out = settle(payload, d, sit.scorings)
    out["typology_versions"] = typology_versions(tb, case_id, offset)
    out["g_version"] = g.g_version
    return out, d
