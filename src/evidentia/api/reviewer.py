"""Part 12 sections 2 and 5: what the reviewer screens read and write, as plain functions over one trial world.

    dashboard(t, person)                 ->  the rows of 2.1, nearest deadline first; writes nothing
    open_case(t, person, case, version)  ->  RecordAccessed first, then the dossier (12.A1, 9.H6)
    review(t, person, case, body)        ->  one person's batch, all or nothing (12.A2), on the latest version (12.A4)
    what_if(t, person, case, account)    ->  leave one core account out and read the indicators again (12.B1-B8)
    unmask(t, person, case, alias, why)  ->  name one counterparty, with a reason code (12.H8)
    ask(t, person, case)                 ->  a question on the dossier; answered by the inside model only (12.H7)
    flows(t, person, case, week)         ->  the money map of the dossier up to a week (2.3)
    transactions(t, person, case, refs)  ->  the transfers behind an indicator, an edge or a step

The screens compute nothing (12.G1): every number goes out as `{value, unit, ref}` and every label as a key the
screen turns into its short name. An error is `{code, message_key}` and never carries data of a case (12.A5). The
second person reads on their own (12.H3): nothing here returns the conclusion, reasons, votes or questions of
another person, and the order of the three conclusions is shuffled per person (12.H2, 9.D5).
"""

from __future__ import annotations

import hashlib
import hmac
import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass, field

from .. import approvals, flowmap
from .. import dossier as ds
from .. import qa as qa_
from ..canon import fmt_time
from ..coordinator import Coordinator
from ..ledger import Identity, Ledger, Submission, WriteRejected
from ..tools import Toolbox
from ..whatif import WhatIfRefused
from ..whatif import what_if as read_without
from .demo import Clock, WorldControl

OUTCOMES = ("suspicious_report", "monitor", "not_suspicious")
LEGIT = frozenset({"look_alike", "novel_legit"})
FALLBACK = "rule_fallback"
HOUR_US = 3_600_000_000
DAY_US = 24 * HOUR_US
ROLES = ("reviewer_1", "reviewer_2", "reviewer_3", "auditor")          # 12.O8


class ApiError(Exception):
    """An answer without data: an HTTP status and a code the screen turns into a sentence (12.A5)."""

    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status, self.code = status, code

    def body(self) -> dict:
        return {"code": self.code, "message_key": f"error.{self.code}"}


@dataclass
class Trial:
    """One viewer's world (12.O1): its ledger, the core's tools and coordinator, and who each trial role is."""
    led: Ledger
    tb: Toolbox
    co: Coordinator
    people: dict[str, str]                 # trial role -> person id on this ledger
    seed: bytes                            # shuffles the conclusions per person (12.H2)
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)   # one call at a time on this world
    world: WorldControl | None = None      # the generator behind a demo world (section 4.1); None: no panel
    model: str | None = None               # the model new agent sessions use (12.C4)
    model_label: dict | None = None        # what the screens say about it (12.O4): recorded, and on which day
    clock: Clock = field(default_factory=Clock)
    step: Callable[[int], None] | None = None   # one pass of the core at the end of a simulated day (section 4.1)
    qa: qa_.QA | None = None               # answers questions on the inside model (9 section 1.5); None: no inside


def num(value: int, unit: str, ref: str) -> dict:
    return {"value": value, "unit": unit, "ref": ref}


def _latest_dossier(led: Ledger, case_id: str) -> dict | None:
    got = [e for e in led.case_events(case_id) if e["type"] == "DossierSubmitted" and e.get("payload")]
    return got[-1] if got else None


def cases(led: Ledger) -> list[str]:
    return sorted({e["payload"]["case_id"] for e in led.scan(type_="CaseOpened") if e.get("payload")})


def _life(t: Trial, case_id: str):
    life = t.led.life(case_id)
    if life is None:
        raise ApiError(404, "not_found")
    return life


def _assigned(life, person: str) -> None:
    if person not in life.assignees:
        raise ApiError(403, "not_assigned")


# ---------- dashboard (2.1) ----------

def labels(life, d: dict) -> list[str]:
    """The status labels of 2.1, as keys. Each one is read from the ledger, none is chosen by hand. A sealed case
    is graded blind (12.H4): nothing that says who made the dossier or what it concluded."""
    p = d["payload"]
    blind = life.read_mode == "sealed"
    agent = p["agent_verdict"]["top"]["hypothesis_kind"]
    out = []
    if not life.signatures and not life.reviewed:
        out.append("new")
    if p["produced_by"] == FALLBACK and not blind:
        out.append("ai_interrupted")
    if life.counters["revisit"]:
        out.append("data_changed")
    if agent in LEGIT and not blind:
        out.append("legit_explanation")
    if agent == "unclassified" and not blind:
        out.append("never_seen")
    if life.counters["sealed_kind"] == "sample":
        out.append("random_sample_sealed")
    if life.disagree():
        out.append("needs_tiebreak")
    return out


def kind_name(t: Trial, p: dict, top: dict | None) -> str | None:
    """2.1: the pack's short name for what the agent concluded: the typology's `name`, or the look-alike's. None
    for a legitimate pattern no pack names, for "unclassified", and for a sealed case (the screens say those)."""
    if top is None:
        return None
    runs = [t.tb.packs.get((tid, v)) for tid, v in sorted((p.get("typology_versions") or {}).items())]
    packs = [r.pack for r in runs if r is not None]
    if top["hypothesis_kind"] == "typology":
        return next((pk.name for pk in packs if pk.typology_id == top["id"]), None)
    if top["hypothesis_kind"] == "look_alike":
        return next((pk.look_alikes[top["id"]].name for pk in packs if top["id"] in pk.look_alikes), None) or None
    return None


def row(t: Trial, life, d: dict) -> dict:
    p = d["payload"]
    top = None if life.read_mode == "sealed" else p["agent_verdict"]["top"]
    start = life.history[-1]
    started = t.led.scan(start["offset"], start["offset"])[0]["id"]
    due = t.co.review_due(life)
    now = t.led.clock.now_us()
    left = None if due is None else max(0, due - now) // HOUR_US
    return {"case_id": life.case_id,
            "verdict": top["hypothesis_kind"] if top else None,
            "typology": top["id"] if top and top["hypothesis_kind"] == "typology" else None,
            "name": kind_name(t, p, top),
            "labels": labels(life, d),
            "data_changed": num(life.counters["revisit"], "count", d["id"]) if life.counters["revisit"] else None,
            "signatures": {"have": num(len(life.signatures), "count", d["id"]),
                           "need": num(len(life.assignees), "count", started)},
            "remaining": None if left is None else num(left, "hours", started),
            "overdue": due is not None and now >= due}


def dashboard(t: Trial, person: str) -> dict:
    """Cases under review that this person is on, nearest deadline first, then the case opened first; never by a
    score (2.1). Writes nothing: a row says what kind of case it is, not what is in it."""
    rows = []
    for c in cases(t.led):
        life = t.led.life(c)
        if life is None or life.status != "under_review" or person not in life.assignees:
            continue
        d = _latest_dossier(t.led, c)
        if d is None:
            continue
        due = t.co.review_due(life)
        rows.append(((due if due is not None else float("inf"), life.opened_offset, c), row(t, life, d)))
    head = t.led.head()
    return {"pending": num(len(rows), "count", f"ledger@{head['ledger_offset']}"),
            "as_of": head["recorded_at"],
            "rows": [r for _, r in sorted(rows, key=lambda x: x[0])]}


# ---------- the dossier (2.2) ----------

def conclusions(t: Trial, person: str, life) -> list[str]:
    """12.H2: the three conclusions in an order of this person on this case; a third person, called in for a
    disagreement, sees only the two outcomes in dispute and not who chose which (9 section 3.3)."""
    pool = OUTCOMES
    if life.disagree() and person not in life.signatures:
        pool = tuple(sorted({s.outcome for s in life.signatures.values()}))
    return sorted(pool, key=lambda o: hmac.new(t.seed, f"{person}|{life.case_id}|{o}".encode(),
                                                   hashlib.sha256).digest())


def names(t: Trial, case_id: str, blind: bool) -> dict:
    """What the screens call a pack's things (12.G4): the packs the case's dossiers were built on, read from the pack
    files the institution holds. The dossier carries ids only (10.N6), the screens show these names beside them. A
    sealed case is graded blind (12.H4): only the indicators are named, never the pattern or a look-alike."""
    used = {(tid, v) for e in t.led.case_events(case_id) if e["type"] == "DossierSubmitted" and e.get("payload")
            for tid, v in (e["payload"].get("typology_versions") or {}).items()}
    packs = sorted((r.pack for key, r in t.tb.packs.items() if key in used), key=lambda pk: (pk.typology_id, pk.version))
    out = {"indicators": {pk.typology_id: {i: x.name for i, x in sorted(pk.indicators.items())} for pk in packs}}
    if not blind:
        out["typologies"] = {pk.typology_id: pk.name for pk in packs}
        out["look_alikes"] = {pk.typology_id: {i: x.name for i, x in sorted(pk.look_alikes.items())} for pk in packs}
    return out


def open_case(t: Trial, person: str, case_id: str, version: int | None = None) -> dict:
    life = _life(t, case_id)
    _assigned(life, person)
    try:
        d = ds.open_dossier(t.tb, case_id, person, version, blind=life.read_mode == "sealed")
    except ds.BuildError:
        raise ApiError(404, "no_dossier") from None
    except (WriteRejected, sqlite3.Error):
        raise ApiError(503, "write_failed") from None                   # no record, no data (12.A1)
    others = (set(life.signatures) | set(life.reviewed)) - {person}
    return {"dossier": d,
            "latest_version": life.dossier[1],
            "case_head": t.led.case_head(case_id),
            "conclusions": conclusions(t, person, life),
            "independent": person not in life.signatures and bool(others),
            "signed": person in life.signatures,
            "model": t.model_label,
            "questions": qa_.answers(t.led, case_id, person, person not in life.signatures and bool(others)),
            "reveal_requests": [] if life.read_mode == "sealed" else ds.requests_for(t.tb, case_id, person),
            "names": names(t, case_id, life.read_mode == "sealed"),
            "texts": dict(ds.TEXTS)}


# ---------- leave one account out (section 3) ----------

REFUSED = {"no_dossier": 404, "not_core_member": 422, "no_pack": 422}


def what_if(t: Trial, person: str, case_id: str, account: str) -> dict:
    """12.B1-B8 for one person on the case. A refusal writes nothing; otherwise RecordAccessed{refs = [account]}
    comes first (12.B7, 12.A1), and nothing else is written (12.B6). Sealed cases read blind (12.B8)."""
    life = _life(t, case_id)
    _assigned(life, person)
    try:
        return read_without(t.tb, case_id, account, person, blind=life.read_mode == "sealed")
    except WhatIfRefused as e:
        raise ApiError(REFUSED[e.code], e.code) from None
    except (WriteRejected, sqlite3.Error):
        raise ApiError(503, "write_failed") from None


# ---------- the money map and its transfers (2.3, 5.2) ----------

MAP_REFUSED = {"no_dossier": 404, "bad_week": 422, "too_many_refs": 422, "not_in_case": 422}


def _read_map(t: Trial, person: str, case_id: str, read):
    """A person on the case; a refusal writes nothing; RecordAccessed first or no data (12.A1)."""
    life = _life(t, case_id)
    _assigned(life, person)
    try:
        return read(life.read_mode == "sealed")
    except flowmap.MapRefused as e:
        raise ApiError(MAP_REFUSED[e.code], e.code) from None
    except (WriteRejected, sqlite3.Error):
        raise ApiError(503, "write_failed") from None


def flows(t: Trial, person: str, case_id: str, week: int | None = None) -> dict:
    return _read_map(t, person, case_id, lambda blind: flowmap.flows(t.tb, case_id, person, week, blind))


def transactions(t: Trial, person: str, case_id: str, refs: list[str]) -> dict:
    return _read_map(t, person, case_id, lambda blind: flowmap.transactions(t.tb, case_id, person, refs, blind))


# ---------- name a counterparty, ask the dossier (12.H8, 12.H7) ----------

def unmask(t: Trial, person: str, case_id: str, alias: str, reason_code: str, version: int | None = None) -> dict:
    """12.H8, 7 section 4.2: one pseudonym of this person on the case, with a reason code; RecordAccessed first.
    A sealed case is graded blind on codes and bands (part 7 section 3): nobody is named on it."""
    life = _life(t, case_id)
    _assigned(life, person)
    if life.read_mode == "sealed":
        raise ApiError(403, "sealed_case")
    limit = t.co.policy.reveal_per_case
    try:
        try:
            return ds.reveal(t.tb, case_id, person, alias, reason_code, limit, version)
        except ds.RevealRefused as e:
            if e.code != "reveal_limit":
                raise
            return ds.request_reveal(t.tb, case_id, person, alias, reason_code, limit, version)   # 7 section 6
    except ds.BuildError:
        raise ApiError(404, "no_dossier") from None
    except ds.RevealRefused as e:
        raise ApiError(422, e.code) from None
    except (WriteRejected, sqlite3.Error):
        raise ApiError(503, "write_failed") from None


REQUEST_REFUSED = {"unknown_request": 404, "own_request": 403}


def approve_reveal(t: Trial, person: str, case_id: str, request_id: str) -> dict:
    """7 section 6: a second person on the case approves a request to name one more counterparty past the limit.
    They are not told the name."""
    life = _life(t, case_id)
    _assigned(life, person)
    if life.read_mode == "sealed":
        raise ApiError(403, "sealed_case")
    try:
        return ds.approve_reveal(t.tb, case_id, person, request_id)
    except ds.BuildError:
        raise ApiError(404, "no_dossier") from None
    except ds.RevealRefused as e:
        raise ApiError(REQUEST_REFUSED[e.code], e.code) from None
    except (WriteRejected, sqlite3.Error):
        raise ApiError(503, "write_failed") from None


def ask(t: Trial, person: str, case_id: str, question: str) -> dict:
    """12.H7, 9 section 1.5: a question goes to the inside model only (8 section 1.2). With none (the trial server
    has none, section 4.2) the answer is "not answerable from the data yet" and nothing is written: no question
    leaves the organisation, and none is kept that nobody answered. With one, its claims pass the checker, the
    answer is written with the question, then RecordAccessed comes before the claims are returned (12.A1)."""
    life = _life(t, case_id)
    _assigned(life, person)
    if life.dossier is None or life.status != "under_review":
        raise ApiError(404, "no_dossier")
    if t.qa is None:
        return {"answered": False, "message_key": "question.no_inside_model", "claims": []}
    try:
        got = t.qa.answer(case_id, person, question)
        if got.event_id is None:
            return {"answered": False, "message_key": f"question.{got.reason}", "claims": []}
        t.led.append([Submission("RecordAccessed", {"case_id": case_id, "reader": person, "refs": [got.event_id],
                                                    "purpose": "answer_question"},
                                 fmt_time(t.led.clock.now_us()), "observed")], ds.SYSTEM)
    except (WriteRejected, sqlite3.Error):
        raise ApiError(503, "write_failed") from None
    mine = [x for x in qa_.answers(t.led, case_id, person, True) if x["ref"] == got.event_id]
    return {"answered": got.answered, "message_key": "question.answered" if got.answered else "question.checks_failed",
            "claims": mine[0]["claims"], "ref": got.event_id}


# ---------- one person's batch (12.A2) ----------

def _batch(t: Trial, person: str, life, body: dict) -> list[Submission]:
    now = t.led.clock.now_us()
    at = fmt_time(now)
    dossier_id, version = life.dossier
    subs = []
    r = body.get("reviewed")
    if r is not None:
        p = {"dossier_id": dossier_id, "version": version, "outcome": r["outcome"],
             "reason_codes": list(r["reason_codes"]), "review_seconds": int(body["review_seconds"])}
        if r.get("questions"):
            p["questions"] = list(r["questions"])
        subs.append(Submission("DossierReviewed", p, at, "attested"))
    for v in body.get("votes") or []:
        extra = {"escalation": v["escalation"]} if v.get("escalation") else {}
        if v["approve"]:
            subs.append(Submission("ActionApproved", {"action_id": v["action_id"], "approved_by": person, **extra},
                                   at, "attested"))
        else:
            subs.append(Submission("ActionRejected", {"action_id": v["action_id"], "rejected_by": person,
                                                      "reason": v["reason"], **extra}, at, "attested"))
    disp = body.get("disposition")
    if disp is not None:
        latest, ambiguous = approvals.case_state(t.led, life.case_id)
        need = approvals.required(disp["outcome"], approvals.risky_clear(latest, ambiguous))
        p = {"disposition_id": f"disp:{life.case_id}:{version}:{person}", "case_id": life.case_id,
             "outcome": disp["outcome"], "decided_by": person, "approvals_required": str(need),
             "rationale": disp["rationale"]}
        if disp["outcome"] == "monitor":
            p["monitor_until"] = fmt_time(now + int(disp["monitor_days"]) * DAY_US)
        subs.append(Submission("DispositionRecorded", p, at, "attested"))
    return subs


def review(t: Trial, person: str, case_id: str, body: dict) -> dict:
    """One write for the whole batch; the core checks 9.D1-9.D4 and who signs what (part 7) when it is written,
    and a refusal writes nothing. Only the latest version takes a review (12.A4)."""
    life = _life(t, case_id)
    _assigned(life, person)
    if life.dossier is None or body["version"] != life.dossier[1]:
        raise ApiError(409, "stale_version")
    subs = _batch(t, person, life, body)
    if not subs:
        raise ApiError(422, "empty_batch")
    try:
        got = t.led.append(subs, Identity("human", person, "ui"), {case_id: int(body["case_head"])})
    except WriteRejected as e:
        raise ApiError(422, e.code) from None
    except sqlite3.Error:
        raise ApiError(503, "write_failed") from None
    t.co.tick(case_id)
    return {"written": len(got)}


__all__ = ["OUTCOMES", "ROLES", "ApiError", "Trial", "ask", "cases", "conclusions", "dashboard", "labels",
           "open_case", "review", "unmask"]
