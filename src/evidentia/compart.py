"""Compartments: which references pull one, and who defines which entity (part 1, section 5.1).

A compartment is written "kind:id" inside the code, {kind, id} in the envelope.
"""

from __future__ import annotations

from .catalog import EventSpec, T

# own:<kind> events and any event that defines a referable entity: event -> (entity kind, id field)
DEFINES = {
    "VictimReportReceived": ("VictimReport", "report_id"), "AlertRaised": ("Alert", "alert_id"),
    "RandomSampleDrawn": ("Sample", "sample_id"), "InvestigationRequested": ("InvestigationRequest", "request_id"),
    "CaseOpened": ("Case", "case_id"), "TraceRequestAccepted": ("TraceRequest", "request_id"),
    "TraceRequestDeclined": ("TraceRequest", "request_id"), "TraceRequestSent": ("TraceRequest", "request_id"),
    "HypothesisProposed": ("Hypothesis", "hypothesis_id"), "EvidenceAttached": ("Evidence", "evidence_id"),
    "DossierSubmitted": ("Dossier", "dossier_id"), "DispositionRecorded": ("Disposition", "disposition_id"),
    "ReportFiled": ("Report", "report_id"), "ActionRequested": ("Action", "action_id"),
    "FindingDerived": ("DerivedFinding", "finding_id"), "AgentStepRecorded": ("AgentStepRecorded", "step_id"),
    "ConflictCheckPerformed": ("ConflictCheckPerformed", "check_id"),
}

SAMPLE_EVENT = "RandomSampleDrawn"   # own compartment, plus one key per element of selected_refs


def walk_refs(t: T, v, no_pull: frozenset[str]):
    """Yield (kind, id) for every reference in v. kind is an entity name, "event", "union" (one of
    several entity kinds) or None for a plain `id`, whose target the type does not say."""
    if v is None:
        return
    k = t.kind
    if k in ("ref", "ver_ref"):
        if t.name not in no_pull:
            yield t.name, v.split("@")[0] if k == "ver_ref" else v
    elif k == "prim":
        if t.name == "event_ref":
            yield "event", v
        elif t.name == "id":
            yield None, v
    elif k == "list":
        for x in v:
            yield from walk_refs(t.args[0], x, no_pull)
    elif k == "map":
        for a, b in v.items():
            yield from walk_refs(t.args[0], a, no_pull)
            yield from walk_refs(t.args[1], b, no_pull)
    elif k == "union":
        if isinstance(v, str) and any(a.kind in ("ref", "ver_ref") and a.name not in no_pull for a in t.args):
            yield "union", v
    elif k == "struct":
        for name, ft, _ in t.fields:
            if isinstance(v, dict):
                yield from walk_refs(ft, v.get(name), no_pull)


def defines(spec: EventSpec, payload: dict) -> tuple[str, str] | None:
    d = DEFINES.get(spec.name)
    return (d[0], payload[d[1]]) if d and payload.get(d[1]) is not None else None


def own_comp(spec: EventSpec, payload: dict) -> str | None:
    if not spec.compart.startswith("own:"):
        return None
    return f"{spec.compart[4:]}:{payload[DEFINES[spec.name][1]]}"


def case_of(payload: dict) -> str | None:
    """The case an event says it belongs to."""
    v = payload.get("case_id", payload.get("case_ref"))
    return v if isinstance(v, str) else None


def gates(comps: set[str]) -> set[str]:
    """The compartments that open an event: its cases if it has any, otherwise all of them.

    CaseOpened also carries its trigger's compartment. If that one opened it too, two cases that
    adopted one alert would read each other's CaseOpened, sealed cases included."""
    cases = {c for c in comps if c.startswith("case:")}
    return cases or set(comps)


def as_objects(comps: set[str]) -> list[dict]:
    return [{"kind": c.split(":", 1)[0], "id": c.split(":", 1)[1]} for c in sorted(comps)]
