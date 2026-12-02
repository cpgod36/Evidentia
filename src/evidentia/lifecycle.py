"""The life of a case (part 4): the state machine of may-trang-thai.yaml, the events each state accepts (1.W12)
and the case counters, folded from the ledger and nothing else.

The coordinator is the only writer of CaseStatusChanged. It writes one for every step of the table, self steps
included, with `reason_code` = the step's reason, so the counters of the table can be folded back from the
ledger: (from, to, reason) names exactly one step.
"""

from __future__ import annotations

import ast
from collections import deque
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

import yaml

from .canon import parse_time

MACHINE_PATH = Path(__file__).resolve().parents[2] / "docs" / "dac-ta" / "may-trang-thai.yaml"

AGENT_STATES = ("investigating", "challenging", "revising", "sealed_scoring")
WAITING = ("submitted", "insufficient", "fallback_delivered")
DAY_US = 86_400_000_000


class LifeError(Exception):
    def __init__(self, code: str, detail: str):
        super().__init__(f"{code}: {detail}")
        self.code, self.detail = code, detail


# ---------- the machine ----------

_OPS = {ast.Eq: lambda a, b: a == b, ast.NotEq: lambda a, b: a != b, ast.Lt: lambda a, b: a < b,
        ast.LtE: lambda a, b: a <= b, ast.Gt: lambda a, b: a > b, ast.GtE: lambda a, b: a >= b}


def _eval(node, env: dict):
    """The small language of guards and sets: names, constants, + and -, comparisons, and, or, not."""
    if isinstance(node, ast.Expression):
        return _eval(node.body, env)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in ("True", "False"):
            return node.id == "True"
        return env[node.id]
    if isinstance(node, ast.BoolOp):
        vals = (_eval(v, env) for v in node.values)
        return all(vals) if isinstance(node.op, ast.And) else any(vals)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return not _eval(node.operand, env)
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub)):
        a, b = _eval(node.left, env), _eval(node.right, env)
        return a + b if isinstance(node.op, ast.Add) else a - b
    if isinstance(node, ast.Compare) and len(node.ops) == 1:
        return _OPS[type(node.ops[0])](_eval(node.left, env), _eval(node.comparators[0], env))
    raise ValueError(f"not allowed in a guard: {ast.dump(node)}")


@dataclass(frozen=True)
class Step:
    id: str
    src: str
    dst: str
    by: str
    event: str
    reason: str
    guard: ast.Expression | None
    sets: tuple[tuple[str, ast.Expression], ...]


COUNTERS = ("read_mode", "sealed_kind", "round", "revised", "challenged", "returns", "more", "revisit", "disposed")


class Machine:
    def __init__(self, path: Path | str = MACHINE_PATH):
        y = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        self.params: dict[str, int] = dict(y["params"])
        self.initial, self.final = y["initial"], y["final"]
        self.steps: list[Step] = []
        for t in y["transitions"]:
            sets = tuple((a.split("=", 1)[0].strip(), ast.parse(a.split("=", 1)[1].strip(), mode="eval"))
                         for a in t.get("set", "").split(";") if a.strip())
            self.steps.append(Step(t["id"], t["from"], t["to"], t["by"], t["event"], t["reason"],
                                   ast.parse(t["guard"], mode="eval") if "guard" in t else None, sets))
        self.by_id = {s.id: s for s in self.steps}
        self.by_edge: dict[tuple[str, str, str], Step] = {}
        for s in self.steps:
            if (s.src, s.dst, s.reason) in self.by_edge:
                raise ValueError(f"two steps share from, to and reason: {s.id}")
            self.by_edge[(s.src, s.dst, s.reason)] = s
        self.states = sorted({s.src for s in self.steps} | {s.dst for s in self.steps})

    def holds(self, step: Step, counters: dict, settled: bool = True) -> bool:
        return step.guard is None or bool(_eval(step.guard, {**self.params, **counters, "actions_settled": settled}))

    def apply(self, step: Step, counters: dict) -> dict:
        env = {**self.params, **counters}
        out = dict(counters)
        for k, e in step.sets:
            out[k] = _eval(e, env)
            env[k] = out[k]
        return out

    @staticmethod
    def start(sealed_kind: str) -> dict:
        return {"read_mode": "open" if sealed_kind == "none" else "sealed", "sealed_kind": sealed_kind, "round": 0,
                "revised": False, "challenged": False, "returns": 0, "more": 0, "revisit": 0, "disposed": False}

    def explore(self) -> dict:
        """Every configuration (state, counters) reachable from the four ways a case starts (section 8)."""
        def key(state, c):
            return (state, *(c[k] for k in COUNTERS))

        starts = [key(self.initial, self.start(k)) for k in ("none", "sample", "weak", "deferred")]
        seen, queue, edges, used = set(starts), deque(starts), {}, set()
        while queue:
            cfg = queue.popleft()
            c = dict(zip(COUNTERS, cfg[1:]))
            edges[cfg] = []
            for s in self.steps:
                if s.src != cfg[0] or not self.holds(s, c):
                    continue
                nxt = key(s.dst, self.apply(s, c))
                used.add(s.id)
                edges[cfg].append((s.id, nxt))
                if nxt not in seen:
                    seen.add(nxt)
                    queue.append(nxt)
        return {"starts": starts, "configs": seen, "edges": edges, "used": used}

    def report(self) -> dict:
        x = self.explore()
        cfgs, edges = x["configs"], x["edges"]
        rev: dict = {c: [] for c in cfgs}
        for c, out in edges.items():
            for _, n in out:
                rev[n].append(c)
        # configurations from which `closed` can be reached
        can_close = {c for c in cfgs if c[0] == self.final}
        queue = deque(can_close)
        while queue:
            for p in rev[queue.popleft()]:
                if p not in can_close:
                    can_close.add(p)
                    queue.append(p)
        # without the two outside sources (M1 a new trigger, U6 a new reviewer): acyclic, and how long
        inner = {c: [n for sid, n in out if sid not in ("M1", "U6")] for c, out in edges.items()}
        longest, cyclic = _longest(inner)

        def reaches(starts, target, avoid=()):
            seen, queue = set(starts), deque(starts)
            while queue:
                c = queue.popleft()
                if target(c):
                    return True
                for _, n in edges[c]:
                    if n not in seen and n[0] not in avoid:
                        seen.add(n)
                        queue.append(n)
            return False

        sealed = {k: [s for s in x["starts"] if s[2] == k] for k in ("sample", "weak", "deferred")}
        return {
            "configs": len(cfgs),
            "used": len(x["used"]), "steps": len(self.steps),
            "stuck": sum(1 for c in cfgs if not edges[c] and c[0] != self.final),
            "cannot_close": len(cfgs - can_close),
            "cyclic_without_outside": cyclic, "longest_without_outside": longest,
            "sample_or_weak_reach_people": reaches(sealed["sample"] + sealed["weak"], lambda c: c[0] == "under_review"),
            "deferred_closed_unread": reaches(sealed["deferred"], lambda c: c[0] == self.final, avoid=("under_review",)),
        }


def _longest(graph: dict) -> tuple[int, bool]:
    """Longest path (in steps) of a graph given as node -> successors, and whether it has a cycle."""
    order, state = [], {}
    for root, succ in graph.items():
        if root in state:
            continue
        stack = [(root, iter(succ))]
        state[root] = 1
        while stack:
            node, it = stack[-1]
            nxt = next(it, None)
            if nxt is None:
                state[node] = 2
                order.append(node)
                stack.pop()
            elif state.get(nxt) == 1:
                return 0, True
            elif nxt not in state:
                state[nxt] = 1
                stack.append((nxt, iter(graph[nxt])))
    best: dict = {}
    for node in order:                       # successors come first in post-order
        best[node] = max((best[n] + 1 for n in graph[node]), default=0)
    return max(best.values(), default=0), False


MACHINE = Machine()


# ---------- events each state accepts (section 2.6, rule 1.W12) ----------

_INVESTIGATING = frozenset({"HypothesisProposed", "EvidenceAttached", "FindingDerived", "AgentStepRecorded", "DossierReturned",
                            "CaseScopeChanged", "CaseBudgetExhausted", "DossierSubmitted"})
_CHALLENGING = frozenset({"AgentStepRecorded", "HypothesisChallenged", "FindingDerived", "DossierReturned", "DossierSubmitted",
                          "CaseBudgetExhausted"})
_WAITING = frozenset({"DossierSubmitted", "ConflictCheckPerformed"})
ACCEPTS: dict[str, frozenset[str]] = {
    "opened": frozenset({"AlertTriaged"}),
    "investigating": _INVESTIGATING,
    "revising": _INVESTIGATING - {"DossierSubmitted"},
    "challenging": _CHALLENGING,
    # ConflictCheckPerformed also where people are drawn: sealed escalation and the third reviewer (my choice)
    "sealed_scoring": (_INVESTIGATING | _CHALLENGING | {"InvestigationDecided", "ConflictCheckPerformed"}) - {"CaseBudgetExhausted"},
    "submitted": _WAITING, "insufficient": _WAITING, "fallback_delivered": _WAITING,
    "under_review": frozenset({"RecordAccessed", "DossierReviewed", "DossierQuestionAnswered", "AgentStepRecorded",
                               "DispositionRecorded", "CaseBudgetGranted", "ActionRequested", "ConflictCheckPerformed"}),
    "monitoring": frozenset({"RecordAccessed"}),
    "closed": frozenset({"RecordAccessed", "ActionRevoked", "EvidenceRevalidated"}),
}
ANY_OPEN = frozenset({"EvidenceRevalidated", "CasesLinked", "AlertTriaged", "PopulationCapReached"})
ACTION_GROUP = frozenset({"ActionApproved", "ActionRejected", "ActionExecuted", "ActionRevoked", "ReportFiled"})
MACHINE_EVENTS = frozenset({"CaseOpened", "CaseStatusChanged", "CaseClosed"})
GOVERNED = frozenset().union(*ACCEPTS.values(), ANY_OPEN, ACTION_GROUP, MACHINE_EVENTS)

SEALED_KIND = {"random_sample": "sample", "victim_report": "weak", "human_request": "weak", "alert": "deferred"}


@dataclass
class Action:
    kind: str
    required: int
    approvals: set[str] = field(default_factory=set)
    rejections: set[str] = field(default_factory=set)
    executed: str | None = None          # done | failed
    revoked: bool = False
    filed: bool = False
    dossier: tuple[str, int] | None = None

    def settled(self, latest: tuple[str, int] | None) -> bool:
        """Effective, revoked, rejected, superseded or filed (part 9 section 4.1). Part 9 owns the full rules."""
        sar = self.kind == "suspicious_activity_report"
        if self.revoked or self.filed or self.executed == "done":
            return True
        if len(self.rejections) >= (2 if sar else self.required):          # 7.Q2: two people to reject a report
            return True
        superseded = latest is not None and self.dossier != latest and len(self.approvals) < self.required
        return superseded and self.executed is None


@dataclass(frozen=True)
class Sig:
    outcome: str
    need: int
    until: int | None
    disposition_id: str


@dataclass
class CaseLife:
    case_id: str
    status: str = "opened"
    counters: dict = field(default_factory=dict)
    trigger_kind: str = ""
    cluster: str = ""
    priority: str = "0"
    opened_at: int = 0
    opened_offset: int = 0
    key_ref: str = ""
    budget: dict = field(default_factory=dict)
    granted: dict = field(default_factory=lambda: {"tool_calls": 0, "tokens": 0, "duration_us": 0})
    assignees: set[str] = field(default_factory=set)
    dossier: tuple[str, int] | None = None
    reviewed: set[str] = field(default_factory=set)
    signatures: dict[str, Sig] = field(default_factory=dict)          # person -> signature on the latest dossier
    actions: dict[str, Action] = field(default_factory=dict)
    drafts: set[str] = field(default_factory=set)
    monitor_used_us: int = 0
    monitor_until: int | None = None
    history: list[dict] = field(default_factory=list)     # one row per CaseStatusChanged

    @property
    def closed(self) -> bool:
        return self.status == "closed"

    @property
    def read_mode(self) -> str:
        return self.counters["read_mode"]

    def settled(self) -> bool:
        return all(a.settled(self.dossier) for a in self.actions.values())

    def disposition(self) -> tuple[str, list[str]] | None:
        """The outcome with enough distinct signatures on the latest dossier, and who signed it."""
        by: dict[str, list[str]] = {}
        for person, sig in sorted(self.signatures.items()):
            by.setdefault(sig.outcome, []).append(person)
        for outcome, people in sorted(by.items()):
            need = max(self.signatures[p].need for p in people)
            if len(people) >= need:
                return outcome, people
        return None

    def disagree(self) -> bool:
        return len({s.outcome for s in self.signatures.values()}) >= 2

    # ---------- folding ----------

    def apply(self, etype: str, p: dict, at_us: int, offset: int, check: bool = True) -> None:
        """Fold one event of this case. With `check`, refuse what the state does not accept (1.W12) and the
        catalogue rule lines that depend on the case (1.W11)."""
        if etype == "CaseStatusChanged":
            step = MACHINE.by_edge.get((p["from_status"], p["to_status"], p["reason_code"]))
            if check:
                if p["from_status"] != self.status:
                    raise LifeError("W12", f"the case is {self.status}, not {p['from_status']}")
                if step is None or step.event == "CaseClosed":
                    raise LifeError("W12", f"no step {p['from_status']} -> {p['to_status']} for {p['reason_code']}")
            return self._move(step, p, at_us, offset, check)
        if etype == "CaseClosed":
            # the steps into `closed` (U5, M2, Z1) are recorded by CaseClosed itself, as the table says
            want = "scored_unread" if self.status == "sealed_scoring" else "disposition"
            step = next((t for t in MACHINE.steps if t.src == self.status and t.dst == "closed"), None)
            if check:
                if step is None:
                    raise LifeError("W12", f"a case that is {self.status} cannot close")
                if p["close_reason"] != want:
                    raise LifeError("W11", f"close_reason is {want} when the case is {self.status}")
                if (p.get("disposition_id") is not None) != (p["close_reason"] == "disposition"):
                    raise LifeError("W11", "disposition_id iff close_reason = disposition")
            return self._move(step, p, at_us, offset, check)
        if check:
            self._accepts(etype, p)
            self._rules(etype, p, at_us)
        if etype == "DossierSubmitted":
            self.dossier = (p["dossier_id"], p["version"])
            self.drafts = set(p.get("draft_action_ids") or [])
            self.reviewed, self.signatures = set(), {}                    # 4.Q2: a new dossier voids old signatures
        elif etype == "CaseBudgetGranted":
            d = p["budget_delta"]
            self.granted = {"tool_calls": self.granted["tool_calls"] + d["tool_calls"],
                            "tokens": self.granted["tokens"] + d["tokens"],
                            "duration_us": self.granted["duration_us"] + max(0, parse_time(d["deadline"]) - at_us)}
        elif etype == "DossierReviewed":
            if (p["dossier_id"], p["version"]) == self.dossier:
                self.reviewed.add(p["_actor"])
        elif etype == "DispositionRecorded":
            until = parse_time(p["monitor_until"]) if p.get("monitor_until") else None
            self.signatures[p["decided_by"]] = Sig(p["outcome"], int(p["approvals_required"]), until, p["disposition_id"])
        elif etype == "ActionRequested":
            self.actions[p["action_id"]] = Action(p["action_kind"], int(p["approvals_required"]),
                                                  dossier=self._dossier_of(p["dossier_id"]))
        elif etype in ACTION_GROUP and p.get("action_id") in self.actions:
            a = self.actions[p["action_id"]]
            if etype == "ActionApproved":
                a.approvals.add(p["approved_by"])
            elif etype == "ActionRejected":
                a.rejections.add(p["rejected_by"])
            elif etype == "ActionExecuted":
                a.executed = p["result"]
            elif etype == "ActionRevoked":
                a.revoked = True
            elif etype == "ReportFiled":
                a.filed = True
        return None

    def _dossier_of(self, dossier_id: str) -> tuple[str, int] | None:
        return self.dossier if self.dossier and self.dossier[0] == dossier_id else (dossier_id, -1)

    def _accepts(self, etype: str, p: dict) -> None:
        if etype not in GOVERNED or etype == "CaseOpened":
            return
        s = self.status
        if etype == "AlertTriaged":
            ok = (p["triage_outcome"] == "open_case") == (s == "opened") and not self.closed
        elif etype == "RecordAccessed" and s == "closed":
            ok = p.get("purpose") == "audit"
        elif etype == "ActionRequested" and p.get("action_id") in self.drafts:
            ok = not self.closed                                            # drafts ride with their dossier (9.A1)
        elif etype in ACTION_GROUP:
            ok = not self.closed or etype == "ActionRevoked"            # an action exists only with a dossier
        elif etype == "DossierSubmitted" and s == "investigating":
            ok = self.counters["challenged"]                                # I2; otherwise the dossier goes to I1
        else:
            ok = etype in ACCEPTS[s] or (etype in ANY_OPEN and not self.closed)
        if not ok:
            raise LifeError("W12", f"{etype} is not accepted while the case is {s}")

    def _rules(self, etype: str, p: dict, at_us: int) -> None:
        m = MACHINE.params
        if etype == "DossierReviewed" and p["outcome"] == "more_requested" and self.counters["more"] >= m["N"]:
            raise LifeError("W12", "no more rounds may be requested; the reviewer must decide")
        if etype == "CaseBudgetGranted":
            if not 1 <= p["round"] <= m["N"] or p["round"] != self.counters["more"] + 1:
                raise LifeError("W11", f"round must be the next one and at most N = {m['N']}")
            d = p["budget_delta"]
            if (2 * d["tool_calls"] > self.budget["tool_calls"] or 2 * d["tokens"] > self.budget["tokens"]
                    or 2 * (parse_time(d["deadline"]) - at_us) > self.budget["duration_us"]):
                raise LifeError("W11", "each part of budget_delta is at most half of the opening budget")
        if etype == "DispositionRecorded":
            if p["decided_by"] not in self.reviewed:
                raise LifeError("W11", "the person has not reviewed the latest dossier")
            others = {g.outcome for who, g in self.signatures.items() if who != p["decided_by"]}
            if len(others) >= 2 and p["outcome"] not in others:
                raise LifeError("W12", "the third reviewer picks one of the two outcomes already given (4.Q3)")
            if len(self.signatures) >= 3 and p["decided_by"] not in self.signatures:
                raise LifeError("W12", "there is no fourth reviewer")
            if p["outcome"] == "monitor":
                span = parse_time(p["monitor_until"]) - at_us
                if not 0 < span <= 90 * DAY_US:
                    raise LifeError("W12", "monitor_until is at most 90 days away")
                if self.monitor_used_us + span > MONITOR_TOTAL_DAYS * DAY_US:
                    raise LifeError("W12", "monitoring a case adds up to at most policy.monitor_total (4.Q10)")
        if etype == "ActionRequested" and self.dossier is None:
            raise LifeError("W12", "an action needs a dossier")

    def _move(self, step: Step | None, p: dict, at_us: int, offset: int, check: bool) -> None:
        if check and step is not None:
            if not MACHINE.holds(step, self.counters, self.settled()):
                raise LifeError("W12", f"the guard of {step.id} does not hold")
            if step.id == "Z2" and p.get("read_mode") != "open":
                raise LifeError("W11", "read_mode is required when sealed_scoring -> investigating")
            if step.id in ("S1", "S2", "S3", "U6") and (not p.get("assignees") or not p.get("draw_proof")):
                raise LifeError("W11", "assignees and draw_proof are required when people are drawn")
            if step.src == "monitoring" and step.dst == "investigating" and not p.get("trigger_ref"):
                raise LifeError("W11", "trigger_ref is required when monitoring ends in a new investigation")
        if step is None:
            return
        if step.id == "U3":
            sig = [g.until for g in self.signatures.values() if g.outcome == "monitor" and g.until is not None]
            self.monitor_until = max(sig) if sig else None
            if self.monitor_until is not None:
                self.monitor_used_us += self.monitor_until - at_us
        self.counters = MACHINE.apply(step, self.counters)
        if p.get("read_mode"):
            self.counters["read_mode"] = p["read_mode"]
        if p.get("assignees") is not None:
            self.assignees = set(p["assignees"])
        self.history.append({"step": step.id, "from": step.src, "to": step.dst, "reason": step.reason, "at": at_us,
                             "offset": offset})
        self.status = step.dst


MONITOR_TOTAL_DAYS = 180            # policy.monitor_total (4.Q10); the policy set of part 5 will carry it


def open_life(p: dict, at_us: int) -> CaseLife:
    kind = "none" if p["read_mode"] == "open" else SEALED_KIND.get(p["trigger_kind"], "weak")
    b = p["budget"]
    life = CaseLife(p["case_id"], counters=Machine.start(kind), trigger_kind=p["trigger_kind"],
                    cluster=p["subject_cluster_ref"].split("@", 1)[0], priority=p["priority"], opened_at=at_us,
                    key_ref=p["key_ref"],
                    budget={"tool_calls": b["tool_calls"], "tokens": b["tokens"],
                            "duration_us": max(0, parse_time(b["deadline"]) - at_us)})
    return life


def fold(case_id: str, events: list[dict]) -> CaseLife | None:
    """The life of a case from its events in ledger order (each with type, payload, occurred_at, ledger_offset)."""
    life = None
    for e in events:
        p = e["payload"]
        if e["type"] == "CaseOpened" and p["case_id"] == case_id:
            life = open_life(p, parse_time(e["occurred_at"]))
            life.opened_offset = e["ledger_offset"]
        elif life is not None:
            life.apply(e["type"], {**p, "_actor": e.get("actor", "")}, parse_time(e["occurred_at"]), e["ledger_offset"],
                       check=False)
    return life


def business_days_after(start_us: int, days: int) -> int:
    """The moment `days` working days (Monday to Friday) after `start_us`."""
    from datetime import UTC, datetime
    t = datetime.fromtimestamp(start_us / 1_000_000, tz=UTC)
    left = days
    while left:
        t += timedelta(days=1)
        if t.weekday() < 5:
            left -= 1
    return int(t.timestamp() * 1_000_000)
