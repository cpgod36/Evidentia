"""A case on a small bank: a recorded cluster, CaseOpened, a toolbox and a checker (part 3 tests)."""

from __future__ import annotations

from evidentia.checker import Checker
from evidentia.ledger import Identity, Submission
from evidentia.tools import Settings, Toolbox

from .bank import SYS, Bank

COORD = Identity("coordinator", "coord", "core")
AGENT = {"agent_id": "agent:inv", "agent_version": "v1"}


def first_event(b: Bank) -> str:
    return b.led.scan(1, 1)[0]["id"]


def record_cluster(b: Bank, core, cid="ent:S", version=1):
    ms = [{"ref": f"party:{x}", "c": "0.95", "tier": "core", "basis_families": ["identity"]} for x in core]
    sub = Submission("EntityResolved", {"resolved_entity_id": cid, "version": version, "members": ms, "confidence": "0.95"},
                     b.now(), "inferred", confidence="0.95", derived_from=[first_event(b)])
    b.led.append([sub], SYS)


def open_case(b: Bank, case_id, accounts, start, end, cid="ent:S", read_mode="open"):
    p = {"case_id": case_id, "trigger_kind": "alert", "trigger_ref": first_event(b), "subject_cluster_ref": f"{cid}@1",
         "scope": {"accounts": list(accounts), "institutions": ["inst:a"], "window": {"from": start, "to": end}},
         "budget": {"tool_calls": 100, "tokens": 100000, "deadline": end}, "priority": "1", "read_mode": read_mode,
         "policy_version": "policy:1", "key_ref": f"key:{case_id}"}
    start = {"case_id": case_id, "from_status": "opened", "reason_code": "started" if read_mode == "open" else "sealed_start",
             "to_status": "investigating" if read_mode == "open" else "sealed_scoring"}
    b.led.append([Submission("CaseOpened", p, b.now(), "observed"), Submission("CaseStatusChanged", start, b.now(), "observed")],
                 COORD, {case_id: 0})


def ponzi(weeks=8, payers=12, view_rows=200, cash=0, supplier=0):
    """A boss takes 1,000,000 a week from a growing set of payers and pays earlier ones back 300,000.
    `cash` per week goes out as cash (blind), `supplier` per week to a supplier."""
    b = Bank()
    b.people("boss", "sup", *[f"p{i}" for i in range(payers)])
    b.days(100)
    start = b.now()
    for w in range(weeks):
        for i in range(min(payers, 4 + w)):
            b.pay(f"acc:p{i}", "acc:boss", 1_000_000)
        for i in range(min(w, payers)):
            b.pay("acc:boss", f"acc:p{i}", 300_000)
        if cash:
            b.pay("acc:boss", "cash:atm", cash, rail="cash")
        if supplier:
            b.pay("acc:boss", "acc:sup", supplier)
        b.days(7)
    record_cluster(b, ["boss"])
    open_case(b, "case:1", ["acc:boss"], start, b.now())
    tb = Toolbox(b.led, Settings(view_rows=view_rows))
    return b, tb, Checker(tb)


def call(tb, tool, **params):
    as_of = params.pop("as_of", None)
    case = params.pop("case_id", "case:1")
    role = params.pop("role", "investigator")
    s_max = params.pop("s_max", 2)
    return tb.call(**AGENT, case_id=case, tool=tool, params=params, as_of=as_of, role=role, s_max=s_max)


def leaf(step, predicate, operator=None, threshold=None, **kw):
    out = {"predicate": predicate, "tool_call_ref": step["step_id"], "args": kw.pop("args", {})}
    if "filter" in kw:
        out["filter"] = kw.pop("filter")
    if operator is not None:
        out["operator"] = operator
    if threshold is not None:
        out["threshold"] = threshold
    return out


def claim(expr, stance="supports"):
    return {"stance": stance, "expr": expr}
