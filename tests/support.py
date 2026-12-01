"""Test helpers: build minimal valid records straight from the catalogue (part 1 section 10)."""

from __future__ import annotations

from evidentia.catalog import Catalog, EventSpec, T
from evidentia.compart import DEFINES, defines, walk_refs
from evidentia.ledger import EVENT_REF, Identity, Ledger, SimClock, Submission

T0 = "2026-01-05T08:00:00.000000Z"


def registry_for(cat: Catalog) -> dict[str, set[str]]:
    return {name: {"r1"} for name in cat.registry_lists}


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
    sub = Submission(spec.name, p, T0, a)
    if a == "inferred":
        sub.derived_from = [seed_event(led)]
        if spec.conf == "resolver":
            sub.confidence = "0.9"
    return sub, who


def expected_for(sub: Submission) -> dict[str, int]:
    return dict(BIG)
