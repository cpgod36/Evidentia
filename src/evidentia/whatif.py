"""Part 12 section 3: leave one account out and read the indicators again.

A reviewer drops one core member of the cluster to see whether the conclusion leans on that one account. The core
reads every indicator of the verdicts' packs again on the ledger at `dossier_offset`, with every transfer that has
the account at either end left out, through the same `score_typology` the dossier was built with (12.B2). The
result is a reading, not a fact: no claim, no conclusion, no change to the dossier (12.B6, 12.Q3). The only event
it writes is the RecordAccessed of the account (12.B7).
"""

from __future__ import annotations

from . import approvals
from .dossier import _accessed
from .packs import NOT_EVALUABLE
from .rows import jsonable
from .tools import Toolbox
from .world import World

TYPOLOGY = "typology"


class WhatIfRefused(Exception):
    """`code`: not_core_member (12.B1), no_dossier, no_pack (neither verdict names a pack)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class _Without(Toolbox):
    """The same toolbox on a world where the dropped accounts never paid nor were paid (World `drop`)."""

    def __init__(self, tb: Toolbox, drop: frozenset[str]):
        super().__init__(tb.led, tb.s, tb.packs)
        self._drop = drop

    def world(self, offset: int) -> World:
        return World.at(self.led, offset, self._drop)


def core_accounts(tb: Toolbox, case_id: str, offset: int) -> list[str]:
    """12.B1: the accounts the reviewer may drop, the cluster's core in the case's scope; never a counterparty
    or a depositor."""
    case = tb.case(case_id, offset)
    return sorted(tb.network(case, offset).inside("core"))


def _packs(d: dict) -> list[str]:
    """12.B2: the pack of `agent_verdict`, then that of `c1_verdict` when it is another one."""
    out = []
    for v in (d["agent_verdict"], d["c1_verdict"]):
        top = v["top"]
        if top["hypothesis_kind"] == TYPOLOGY and top["id"] not in out:
            out.append(top["id"])
    return out


def _board(tb: Toolbox, case_id: str, offset: int, tid: str) -> list[dict]:
    case = tb.case(case_id, offset)
    return tb._t_score_typology(case, {"typology_id": tid}, offset)[0]


def _side(r: dict) -> dict:
    return {"state": r["state"], "value": r["value"], "threshold": r["threshold"], "coverage": r["coverage"]}


def _why(before: str, after: str) -> str:
    """The short reason of a change of state, as a message key the screen words (12.B5). Only the account's
    transfers differ between the two readings, so an indicator that can no longer be read needed them: too little
    is left without the account (12.B3)."""
    if after == NOT_EVALUABLE:
        return "too_little_without_account"
    if before == NOT_EVALUABLE:
        return "now_evaluable"
    return "crossed_threshold"


def what_if(tb: Toolbox, case_id: str, account: str, reader: str, blind: bool = False) -> dict:
    """12.B1-B8 on the latest dossier of the case. Refusals come before anything is read or written; then the
    RecordAccessed of the account is written before anything is returned (12.A1), and a write that fails raises."""
    d, _ = approvals.case_state(tb.led, case_id)
    if d is None:
        raise WhatIfRefused("no_dossier")
    offset = d["dossier_offset"]
    if account not in core_accounts(tb, case_id, offset):
        raise WhatIfRefused("not_core_member")
    tids = _packs(d)
    if not tids:
        raise WhatIfRefused("no_pack")
    _accessed(tb, case_id, reader, [account], "review")
    without = _Without(tb, frozenset({account}))
    decisive = {x["ref"] for x in d["decisive_refs"] if x["kind"] == "indicator"}
    rows, changed = [], []
    for tid in tids:
        before = _board(tb, case_id, offset, tid)
        after_by = {r["indicator_id"]: r for r in _board(without, case_id, offset, tid)}
        for b in before:
            iid = b["indicator_id"]
            a = after_by[iid]
            row = {"indicator_id": iid, "before": _side(b), "after": _side(a)}
            if not blind:
                row["decisive"] = iid in decisive
            if a["state"] != b["state"]:
                row["why"] = _why(b["state"], a["state"])
                changed.append(iid)
            rows.append(row)
    out = {"case_id": case_id, "dossier_id": d["dossier_id"], "version": d["version"], "account": account,
           "indicators": rows, "changed": changed, "unchanged": len(rows) - len(changed)}
    if not blind:                                                       # 12.B8: no conclusion line in blind mode
        moved = sorted(decisive & set(changed))
        out["conclusion"] = {"holds": not moved, "decisive_changed": moved}
    return jsonable(out)


__all__ = ["WhatIfRefused", "core_accounts", "what_if"]
