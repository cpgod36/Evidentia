"""Test helpers: build minimal valid records straight from the catalogue (part 1 section 10)."""

from __future__ import annotations

from evidentia.catalog import Catalog, EventSpec, T
from evidentia.compart import DEFINES, defines, walk_refs
from evidentia.ledger import EVENT_REF, Identity, Ledger, SimClock, Submission
from evidentia.lifecycle import ACCEPTS, ACTION_GROUP, ANY_OPEN, COUNTERS, MACHINE, LifeError

T0 = "2026-01-05T08:00:00.000000Z"


def registry_for(cat: Catalog) -> dict[str, set[str]]:
    reg = {name: {"r1"} for name in cat.registry_lists}
    reg["action_kind"] |= {"suspicious_activity_report"}
    return reg


def minimal_value(t: T):
    k = t.kind
    if k == "prim":
        return {
            "id": "id:1", "text": "x", "token": "tok:1", "key_ref": "key:1", "event_ref": "evt:1",
            "endpoint": "acc:1", "code": "c1", "money": 0, "int": 0, "dec": "0", "ratio": "0.5",
            "time": T0, "date": "2026-01-05", "bool": False, "hash": "0" * 64, "hmac": "0" * 64,
        }[t.name]
    if k == "ref":
        return f"{t.name.lower()}:1"
    if k == "ver_ref":
        return f"{t.name.lower()}:1@1"
    if k == "reg":
        return "r1"
    if k == "enum":
        return t.args[0]
    if k == "list":
        return [minimal_value(t.args[0])]
    if k == "map":
        key = minimal_value(t.args[0])
        return {key if isinstance(key, str) else "k1": minimal_value(t.args[1])}
    if k == "union":
        return minimal_value(t.args[0])
    if k == "struct":
        return {n: minimal_value(ft) for n, ft, req in t.fields if req}
    return {}


def minimal_payload(spec: EventSpec) -> dict:
    return {f.name: minimal_value(f.type) for f in spec.fields.values() if f.required}


def writer_for(spec: EventSpec) -> tuple[Identity, str]:
    """Pick an actor kind and assertion the catalogue allows together (1.W5)."""
    for a in spec.assertions:
        for kind in spec.by:
            if a == "attested" and kind not in ("human", "system"):
                continue
            if kind == "agent" and a != "inferred" and spec.name not in {
                    "AgentStepRecorded", "ActionRequested", "CaseOpened", "CaseScopeChanged"}:
                continue
            return Identity(kind=kind, id=f"{kind}:1", system=f"sys-{kind}"), a
    raise AssertionError(f"no valid writer for {spec.name}")


def new_ledger(cat: Catalog, kind: str = "synthetic", path: str = ":memory:") -> Ledger:
    return Ledger(path, institution_id="inst:a", ledger_kind=kind, clock=SimClock(T0), catalog=cat,
                  registry=registry_for(cat))


def seed_event(led: Ledger) -> str:
    """An observed world event other events can be derived from."""
    sub = Submission("PartyRegistered", {"party_id": "party:seed", "party_kind": "individual", "display_name": "A",
                                         "phone_token": "tok:p"}, T0, "observed")
    return led.append([sub], Identity("system", "core", "sys-system"))[0]["id"]


BIG = {"case:1": 10**9}
DEFINER = {kind: ev for ev, (kind, _) in reversed(DEFINES.items())}
DEFINER["TraceRequest"] = "TraceRequestSent"


def _ensure(led: Ledger, kind: str, eid: str) -> None:
    """Write the event that defines an entity, unless it is there already."""
    if led.db.execute("SELECT 1 FROM ent WHERE kind=? AND idh=?", (kind, led._mac(eid))).fetchone():
        return
    spec = led.cat.events[DEFINER[kind]]
    sub, who = minimal_submission(led, spec, {DEFINES[spec.name][1]: eid})
    led.append([sub], who, BIG)


def minimal_submission(led: Ledger, spec: EventSpec, over: dict | None = None) -> tuple[Submission, Identity]:
    """A minimal valid record, after writing whatever it refers to."""
    who, a = writer_for(spec)
    p = minimal_payload(spec) | (over or {})
    if spec.compart.startswith("own:") and "key_ref" in p:
        p["key_ref"] = f"key:{spec.name}:{p[DEFINES[spec.name][1]]}"
    if spec.name == "DossierSubmitted":
        p["draft_action_ids"] = []         # a draft and its dossier point at each other; tested as one batch elsewhere
    if spec.name == "AlertTriaged":
        p["case_id"] = "case:1"            # required by its rule for open_case
    if spec.name == "RecordAccessed":
        p["case_id"] = "case:1"            # a case or a queue item, by its rule
    if spec.name == "CaseClosed":
        p["key_ref"] = "key:CaseOpened:case:1"
    if spec.name == "RevealRequested":
        p["requested_by"] = who.id         # a person requests for themselves (its rule)
    for f in spec.fields.values():
        if f.type == EVENT_REF and f.name in p:
            p[f.name] = seed_event(led)
    d = defines(spec, p)
    for f in spec.fields.values():
        for kind, rid in walk_refs(f.type, p.get(f.name), led.cat.no_pull):
            if kind in (None, "event") or (kind, rid) == d:
                continue
            _ensure(led, "InvestigationRequest" if kind == "union" else kind, rid)
    if spec.name == "ActionExecuted":
        sub, w = minimal_submission(led, led.cat.events["ActionApproved"])
        led.append([sub], w, BIG)
    ready_case(led, spec, p, who)
    sub = Submission(spec.name, p, T0, a)
    if a == "inferred":
        sub.derived_from = [seed_event(led)]
        if spec.conf == "resolver":
            sub.confidence = "0.9"
    return sub, who


def expected_for(sub: Submission) -> dict[str, int]:
    return dict(BIG)


# ---------- a case in a state that accepts the event (1.W12, part 4) ----------

COORD = Identity("coordinator", "coordinator:1", "sys-coordinator")
PREFER = ("investigating", "challenging", "under_review", "submitted", "monitoring")
ON_DOSSIER = ACTION_GROUP | {"ActionRequested", "DispositionRecorded", "DossierReviewed", "DossierQuestionAnswered",
                             "CaseBudgetGranted", "RecordAccessed"}


def step_payload(led: Ledger, case_id: str, step) -> dict:
    p = {"case_id": case_id, "from_status": step.src, "to_status": step.dst, "reason_code": step.reason}
    if step.id in ("S1", "S2", "S3", "U6"):
        p["assignees"] = ["human:1", "human:2"]
        p["draw_proof"] = minimal_value(led.cat.events["CaseStatusChanged"].fields["draw_proof"].type)
    if step.id == "Z2":
        p["read_mode"] = "open"
    if step.src == "monitoring" and step.dst == "investigating":
        p["trigger_ref"] = seed_event(led)
    return p


def walk(led: Ledger, case_id: str, target: str) -> None:
    """Write the coordinator steps that take the case from where it is to `target` (never through closed)."""
    life = led.life(case_id)
    start = (life.status, tuple(life.counters[k] for k in COUNTERS))
    prev, queue = {start: None}, [start]
    while queue and queue[0][0] != target:
        cfg = queue.pop(0)
        c = dict(zip(COUNTERS, cfg[1]))
        for t in MACHINE.steps:
            if t.src == cfg[0] and t.event != "CaseClosed" and MACHINE.holds(t, c):
                nxt = (t.dst, tuple(MACHINE.apply(t, c)[k] for k in COUNTERS))
                if nxt not in prev:
                    prev[nxt] = (cfg, t)
                    queue.append(nxt)
    assert queue, f"{target} cannot be reached from {life.status}"
    path, cfg = [], queue[0]
    while prev[cfg] is not None:
        cfg, t = prev[cfg]
        path.append(t)
    for t in reversed(path):
        led.append([Submission("CaseStatusChanged", step_payload(led, case_id, t), T0, "observed")], COORD, BIG)


def ready_case(led: Ledger, spec: EventSpec, p: dict, who: Identity) -> None:
    case_id = p.get("case_id") or "case:1"
    name = spec.name
    if name == "CaseOpened" or led.life(case_id) is None:
        return
    if name in ON_DOSSIER and led.life(case_id).dossier is None:
        walk(led, case_id, "challenging")
        sub, w = minimal_submission(led, led.cat.events["DossierSubmitted"], {"dossier_id": "dossier:1", "case_id": case_id})
        led.append([sub], w, BIG)
    life = led.life(case_id)
    if name == "CaseStatusChanged":
        t = next(t for t in MACHINE.steps if t.src == life.status and t.event != "CaseClosed" and MACHINE.holds(t, life.counters))
        p.update(step_payload(led, case_id, t))
        return
    if name == "CaseClosed":
        sub, w = minimal_submission(led, led.cat.events["DispositionRecorded"], {"disposition_id": "disposition:1"})
        led.append([sub], w, BIG)
        led.append([Submission("CaseStatusChanged", step_payload(led, case_id, MACHINE.by_id["U4"]), T0, "observed")], COORD, BIG)
        p.update({"close_reason": "disposition", "disposition_id": "disposition:1"})
        return
    if name == "AlertTriaged" and p.get("triage_outcome") == "open_case" and life.status == "opened":
        return
    if name in ON_DOSSIER:
        target = "under_review"
    elif name == "DossierSubmitted":
        target = "challenging"
    else:
        target = next((st for st in PREFER if name in ACCEPTS[st] or name in ANY_OPEN), None)
    try:
        life._accepts(name, p)                        # already somewhere that takes it
    except LifeError:
        if target is not None:
            walk(led, case_id, target)
    life = led.life(case_id)
    if name in ON_DOSSIER - {"RecordAccessed", "ActionRequested"} and who.kind == "human":
        access(led, case_id, who.id)
    if name in ACTION_GROUP:
        ready_action(led, case_id, name, p, who)
    if name == "DispositionRecorded":
        p["decided_by"] = who.id
        rv = {"dossier_id": life.dossier[0], "version": life.dossier[1], "outcome": "approved", "reason_codes": ["c1"],
              "review_seconds": 1}
        led.append([Submission("DossierReviewed", rv, T0, "attested")], who, BIG)
    if name == "DossierReviewed":
        p["dossier_id"], p["version"] = life.dossier
    if name == "CaseBudgetGranted":
        p["round"] = life.counters["more"] + 1


def access(led: Ledger, case_id: str, reader: str) -> None:
    """RecordAccessed of a person on the latest dossier, for reading and for signing (9.D1, 9.A8)."""
    life = led.life(case_id)
    ev = next(e for e in reversed(led.case_events(case_id)) if e["type"] == "DossierSubmitted"
              and (e["payload"]["dossier_id"], e["payload"]["version"]) == life.dossier)
    for purpose in ("review", "approve_action"):
        p = {"case_id": case_id, "reader": reader, "refs": [ev["id"]], "purpose": purpose}
        led.append([Submission("RecordAccessed", p, T0, "observed")], Identity("system", "core", "sys-system"), BIG)


def ready_action(led: Ledger, case_id: str, name: str, p: dict, who: Identity) -> None:
    """The action an action event names, in the state that event needs (part 9 section 2.3)."""
    life = led.life(case_id)
    aid = p["action_id"]
    core = Identity("system", "core", "sys-system")
    if name == "ReportFiled" and aid in life.actions and life.actions[aid].kind != "suspicious_activity_report":
        aid = p["action_id"] = aid + ":report"           # the action the refs made is not a report
    if aid not in life.actions:
        kind = "suspicious_activity_report" if name == "ReportFiled" else "r1"
        rq = {"action_id": aid, "case_id": case_id, "dossier_id": life.dossier[0], "action_kind": kind,
              "target_ref": "id:1", "justification": [], "approvals_required": "1", "produced_by": "rule_fallback"}
        led.append([Submission("ActionRequested", rq, T0, "observed")], core, BIG)
    for field in ("approved_by", "rejected_by", "revoked_by"):
        if field in p:
            p[field] = who.id
    if name in ("ActionRevoked", "ReportFiled") and not led.life(case_id).actions[aid].approvals:
        other = Identity("human", "human:2", "sys-human")
        access(led, case_id, other.id)
        led.append([Submission("ActionApproved", {"action_id": aid, "approved_by": other.id}, T0, "attested")], other, BIG)
    if name == "ActionRevoked" and led.life(case_id).actions[aid].executed is None:
        ex = {"action_id": aid, "executed_at": T0, "result": "done", "release_ref": "id:1"}
        led.append([Submission("ActionExecuted", ex, T0, "observed")], core, BIG)
