"""The life of a case (part 4): the state machine of may-trang-thai.yaml, the events each state accepts (1.W12)
and the case counters, folded from the ledger and nothing else.

The coordinator is the only writer of CaseStatusChanged. It writes one for every step of the table, self steps
included, with `reason_code` = the step's reason, so the counters of the table can be folded back from the
ledger: (from, to, reason) names exactly one step.
"""

from __future__ import annotations

import ast
import copy
from collections import deque
from dataclasses import dataclass, field, fields
from datetime import timedelta
from pathlib import Path

import yaml

from . import actions as act
from .actions import POLICY as ACT_POLICY
from .actions import Action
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


REVISITS = ("U1", "U2", "M1", "M3")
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
                               "DispositionRecorded", "CaseBudgetGranted", "ActionRequested", "ConflictCheckPerformed",
                               "RevealRequested"}),
    "monitoring": frozenset({"RecordAccessed", "RevealRequested"}),
    "closed": frozenset({"RecordAccessed", "ActionRevoked", "EvidenceRevalidated"}),
}
ANY_OPEN = frozenset({"EvidenceRevalidated", "CasesLinked", "AlertTriaged", "PopulationCapReached"})
ACTION_GROUP = frozenset({"ActionApproved", "ActionRejected", "ActionExecuted", "ActionRevoked", "ReportFiled"})
MACHINE_EVENTS = frozenset({"CaseOpened", "CaseStatusChanged", "CaseClosed"})
GOVERNED = frozenset().union(*ACCEPTS.values(), ANY_OPEN, ACTION_GROUP, MACHINE_EVENTS)

SEALED_KIND = {"random_sample": "sample", "victim_report": "weak", "human_request": "weak", "alert": "deferred"}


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
    reviewed: dict[str, list[str]] = field(default_factory=dict)      # person -> reason_codes on the latest dossier
    signatures: dict[str, Sig] = field(default_factory=dict)          # person -> signature on the latest dossier
    actions: dict[str, Action] = field(default_factory=dict)
    drafts: set[str] = field(default_factory=set)
    dossier_ids: dict[str, tuple[str, int]] = field(default_factory=dict)       # event id -> (dossier, version)
    accessed: set[tuple[str, str, tuple[str, int]]] = field(default_factory=set)  # (person, purpose, dossier)
    verdicts: tuple[str, str] | None = None                           # (c1, agent) top kinds of the latest dossier
    first_sar_at: int | None = None                                   # 9.R1
    now: int = 0                                                      # the time of the last event folded
    monitor_used_us: int = 0
    monitor_until: int | None = None
    history: list[dict] = field(default_factory=list)     # one row per CaseStatusChanged

    def clone(self) -> CaseLife:
        """A copy that shares nothing a fold changes, cheaper than deepcopy. Each container is copied; the rows of
        `history` are shared because a row is never changed once written."""
        c = copy.copy(self)
        for f in fields(self):
            if isinstance(v := getattr(self, f.name), (dict, list, set)):
                setattr(c, f.name, copy.copy(v))
        c.reviewed = {k: list(v) for k, v in self.reviewed.items()}
        c.actions = {k: a.clone() for k, a in self.actions.items()}
        return c

    @property
    def closed(self) -> bool:
        return self.status == "closed"

    @property
    def read_mode(self) -> str:
        return self.counters["read_mode"]

    @property
    def visit(self) -> int:
        """How many times the case went back to investigating (U1, U2, M1, M3). `round` starts again at each, so a
        challenge is named by both (the key of HypothesisChallenged)."""
        return sum(1 for h in self.history if h["step"] in REVISITS)

    def action_state(self, action_id: str, now: int | None = None) -> str:
        a = self.actions[action_id]
        later = any(b.kind == a.kind and b.target == a.target and b.seq > a.seq
                    for b in self.actions.values())
        return a.state(self.now if now is None else now, self.dossier, act.reject_need(a.kind, self.verdicts),
                       act.revoke_need(a.kind, a.doubted_at is not None), replaced=later)

    def states(self, now: int | None = None) -> dict[str, str]:
        return {aid: self.action_state(aid, now) for aid in self.actions}

    def settled(self, now: int | None = None) -> bool:
        """Section 4.1, condition 2: no action pending, approved and not carried out, or failed."""
        return all(s in act.SETTLED for s in self.states(now).values())

    def closable(self, outcome: str, now: int | None = None) -> bool:
        """Section 4.1: every action settled; a report outcome has a filed report; a cleared case has nothing in force."""
        states = self.states(now)
        if not all(s in act.SETTLED for s in states.values()):
            return False
        if outcome == "suspicious_report":
            return act.FILED in states.values()
        if outcome == "not_suspicious":
            return act.EFFECTIVE not in states.values()
        return True

    def in_session(self, now: int | None = None) -> bool:
        """9.R1, 9.R2: the report fence is on and 48 hours have passed since the first report of the case."""
        at = self.now if now is None else now
        return (self.first_sar_at is not None and at >= self.first_sar_at + ACT_POLICY.fence_hours * act.HOUR_US
                and self.fence(at))

    def fence(self, now: int | None = None) -> bool:
        """9.R4: a report drafted and neither filed nor rejected holds the actions of section 2.6."""
        return any(self.actions[a].kind == act.SAR and s in (act.PENDING, act.APPROVED)
                   for a, s in self.states(now).items())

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
        self.now = max(self.now, at_us)
        if etype == "DossierSubmitted":
            self.dossier = (p["dossier_id"], p["version"])
            if p.get("_id"):
                self.dossier_ids[p["_id"]] = self.dossier
            self.drafts = set(p.get("draft_action_ids") or [])
            self.verdicts = (p["c1_verdict"]["top"]["hypothesis_kind"], p["agent_verdict"]["top"]["hypothesis_kind"])
            self.reviewed, self.signatures = {}, {}                    # 4.Q2: a new dossier voids old signatures
        elif etype == "EvidenceRevalidated" and p["changed"]:
            self._revalidated(p, at_us)
        elif etype == "RecordAccessed":
            for ref in p.get("refs") or []:
                if ref in self.dossier_ids:
                    self.accessed.add((p["reader"], p["purpose"], self.dossier_ids[ref]))
        elif etype == "CaseBudgetGranted":
            d = p["budget_delta"]
            self.granted = {"tool_calls": self.granted["tool_calls"] + d["tool_calls"],
                            "tokens": self.granted["tokens"] + d["tokens"],
                            "duration_us": self.granted["duration_us"] + max(0, parse_time(d["deadline"]) - at_us)}
        elif etype == "DossierReviewed":
            if (p["dossier_id"], p["version"]) == self.dossier:
                self.reviewed[p["_actor"]] = list(p.get("reason_codes") or [])
        elif etype == "DispositionRecorded":
            until = parse_time(p["monitor_until"]) if p.get("monitor_until") else None
            self.signatures[p["decided_by"]] = Sig(p["outcome"], int(p["approvals_required"]), until, p["disposition_id"])
        elif etype == "ActionRequested":
            shield = p["action_kind"] in (act.WARNING, act.RESTRICTION)
            self.actions[p["action_id"]] = Action(
                p["action_kind"], p["target_ref"], int(p["approvals_required"]), p["produced_by"],
                p["_actor"] if p["produced_by"] == "human" else None, self._dossier_of(p["dossier_id"]), at_us,
                seq=len(self.actions), justification=tuple(p["justification"]),
                session=shield and p["produced_by"] == "rule_fallback" and self.in_session(at_us))
            if p["action_kind"] == act.SAR and self.first_sar_at is None:
                self.first_sar_at = at_us
        elif etype in ACTION_GROUP and p.get("action_id") in self.actions:
            a = self.actions[p["action_id"]]
            if etype == "ActionApproved":
                a.approvals.add(p["approved_by"])
                a.escalated = a.escalated or p.get("escalation") is not None
            elif etype == "ActionRejected":
                a.rejections.add(p["rejected_by"])
                a.rejected_at = at_us
            elif etype == "ActionExecuted":
                a.executed = p["result"]
                a.expires_at = parse_time(p["expires_at"]) if p.get("expires_at") else None
            elif etype == "ActionRevoked":
                a.revokers.add(p["revoked_by"])
            elif etype == "ReportFiled":
                a.filed = True
        return None

    def _revalidated(self, p: dict, at_us: int) -> None:
        """9.A10: a claim of an action's justification changed. Not yet carried out: its approvals are void and it
        waits to be approved again. A claim now false, or a target that left the cluster (ref = the target), lets
        one person take a shield down (section 2.5)."""
        for aid, a in self.actions.items():
            if p["ref"] not in a.justification and p["ref"] != a.target:
                continue
            if self.action_state(aid, at_us) in (act.PENDING, act.APPROVED):
                a.approvals.clear()
            if p["result"] == "flips" and a.doubted_at is None:
                a.doubted_at = at_us

    def _dossier_of(self, dossier_id: str) -> tuple[str, int]:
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
        if etype == "HypothesisChallenged" and p["visit"] != self.visit:
            raise LifeError("W11", "a challenge is of the case's current visit")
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
        if etype == "DossierSubmitted":
            filed = any(s == act.FILED for s in self.states(at_us).values())
            if ("report_followup" in p["flags"]) != filed:
                raise LifeError("W11", "report_followup is in flags if and only if a report was filed (9.A6)")
        if etype == "ActionRequested" and self.dossier is None:
            raise LifeError("W12", "an action needs a dossier")
        if etype == "DossierReviewed" and (p["_actor"], "review", (p["dossier_id"], p["version"])) not in self.accessed:
            raise LifeError("W11", "DossierReviewed needs the reader's RecordAccessed{review} on that version (9.D1)")
        if (etype == "DispositionRecorded" and self.verdicts and act.differs(p["outcome"], self.verdicts)
                and not self.reviewed.get(p["decided_by"])):
            raise LifeError("W11", "a disposition against a verdict needs reason_codes in the review (9.D4)")
        if etype == "DispositionRecorded" and p["outcome"] == "monitor" and not self.settled(at_us):
            raise LifeError("W12", "monitoring needs every action of the case decided first (9.Q6)")
        if etype == "ActionRequested":
            self._request_rules(p, at_us)
        elif etype in ACTION_GROUP:
            self._action_rules(etype, p, at_us)

    def contradiction(self, items: list[tuple[str, dict]]) -> str | None:
        """9.D3: one person's batch that says two things. `items` are that person's dispositions and votes in the
        batch, already folded into this case."""
        outcomes = {p["outcome"] for t, p in items if t == "DispositionRecorded"}
        sars = {a for a, x in self.actions.items() if x.kind == act.SAR}
        approved = {p["action_id"] for t, p in items if t == "ActionApproved"} & sars
        rejected = {p["action_id"] for t, p in items if t == "ActionRejected"} & sars
        if "not_suspicious" in outcomes and approved:
            return "not_suspicious with an approval of the report"
        states = self.states()
        others = [a for a in sars - rejected if states[a] in (act.PENDING, act.APPROVED, act.FILED)]
        if "suspicious_report" in outcomes and rejected and not others:
            return "suspicious_report with the rejection of the only report"
        return None

    def _request_rules(self, p: dict, at_us: int) -> None:
        kind, need = p["action_kind"], int(p["approvals_required"])
        if need < ACT_POLICY.approvals(kind):
            raise LifeError("W11", f"{kind} needs at least {ACT_POLICY.approvals(kind)} approvals (part 7 section 6)")
        if p["produced_by"] == "human" and p["_actor"] not in self.assignees:
            raise LifeError("W11", "a person proposes an action only on a case they are assigned to (9.A4)")
        if p["action_id"] in self.actions:
            raise LifeError("W12", "this action already exists")
        states = self.states(at_us)
        for aid, a in self.actions.items():
            if a.kind == kind and a.target == p["target_ref"] and states[aid] in act.LIVE:
                raise LifeError("W12", f"{kind} on this target is already {states[aid]} as {aid} (9.A6)")
        if kind == act.SAR and act.FILED in {states[a] for a in states if self.actions[a].kind == act.SAR}:
            raise LifeError("W12", "a report was filed: a new dossier carries report_followup instead (9.A6)")

    def _action_rules(self, etype: str, p: dict, at_us: int) -> None:
        aid = p["action_id"]
        if aid not in self.actions:
            raise LifeError("W12", f"no action {aid} on this case")
        a, state = self.actions[aid], self.action_state(aid, at_us)
        if etype in ("ActionApproved", "ActionRejected"):
            who = p["approved_by" if etype == "ActionApproved" else "rejected_by"]
            if who != p["_actor"]:
                raise LifeError("W11", "a person signs only for themselves")
            ok = state == act.PENDING or (etype == "ActionRejected" and state == act.FAILED)
            if not ok:
                raise LifeError("W12", f"the action is {state}; nothing to sign (9.A7, 9.A9)")
            if who not in self.assignees:
                raise LifeError("W11", "only a person assigned to the case signs its actions (9.A8)")
            if who == a.proposer:
                raise LifeError("W11", "the person who proposed an action does not sign it (9.A4)")
            if who in (a.rejections if state == act.FAILED else a.signers):
                raise LifeError("W12", "this person already signed the action (9.A8)")
            if not any((who, purpose, a.dossier) in self.accessed for purpose in ("review", "approve_action")):
                raise LifeError("W11", "the signer has no RecordAccessed on the dossier that holds the action (9.A8)")
            esc = p.get("escalation")
            if esc is not None:
                if a.kind not in (act.WARNING, act.RESTRICTION) or not self.fence(at_us):
                    raise LifeError("W11", "escalation is for a warning or a restriction while a report is drafted")
                if not self.in_session(at_us):
                    raise LifeError("W11", "escalation starts 48 hours after the first report of the case (9.R1)")
                pair = self.actions.get(esc["paired_action_id"])
                if pair is None or pair.kind not in (act.WARNING, act.RESTRICTION):
                    raise LifeError("W11", "escalation pairs a warning or a restriction of this case (9.R2)")
            elif a.kind in (act.WARNING, act.RESTRICTION) and self.in_session(at_us):
                raise LifeError("W11", "in the 48-hour escalation a warning or a restriction is decided with "
                                       "escalation (9.R2, 9.T29)")
            elif etype == "ActionApproved" and a.kind == act.WARNING and self.fence(at_us):
                raise LifeError("W11", "a warning is approved while a report is drafted only by escalation (9.R2)")
        elif etype == "ActionExecuted":
            if a.kind == act.SAR:
                raise LifeError("W11", "a report has no ActionExecuted: ReportFiled is its execution (9.A12)")
            if a.kind in act.NOT_SENT:
                raise LifeError("W11", f"{a.kind} is outside the demo core: the gate does not send it")
            if state != act.APPROVED:
                raise LifeError("W12", f"the action is {state}, not approved")
            if a.kind in act.HELD and self.fence(at_us) and not (a.kind == act.WARNING and a.escalated):
                raise LifeError("W12", f"{a.kind} is held while a report is drafted (9.R)")
            longest = ACT_POLICY.expiry_max_us(a.kind)
            if p["result"] == "done" and longest is not None:
                ends = parse_time(p["expires_at"]) if p.get("expires_at") else None
                if ends is None or not parse_time(p["executed_at"]) < ends <= parse_time(p["executed_at"]) + longest:
                    raise LifeError("W11", f"{a.kind} ends within {longest // act.DAY_US} days of execution")
        elif etype == "ActionRevoked":
            if p["revoked_by"] != p["_actor"]:
                raise LifeError("W11", "a person revokes only for themselves")
            if state != act.EFFECTIVE:
                raise LifeError("W12", f"the action is {state}; only an action in force is revoked")
            if p["revoked_by"] not in self.assignees:
                raise LifeError("W11", "only a person assigned to the case revokes its actions")
            if p["revoked_by"] in a.revokers:
                raise LifeError("W12", "this person already revoked the action")
        elif etype == "ReportFiled":
            if a.kind != act.SAR:
                raise LifeError("W11", "ReportFiled files a suspicious_activity_report")
            if state != act.APPROVED:
                raise LifeError("W12", f"the report is {state}; it is filed once it has its approvals (9.A12)")
            if p["case_id"] != self.case_id:
                raise LifeError("W11", "the report belongs to the case of its action")

    def _move(self, step: Step | None, p: dict, at_us: int, offset: int, check: bool) -> None:
        if check and step is not None:
            if not MACHINE.holds(step, self.counters, self.settled(at_us)):
                raise LifeError("W12", f"the guard of {step.id} does not hold")
            if step.id == "U5":
                d = self.disposition()
                if d is None or not self.closable(d[0], at_us):
                    raise LifeError("W12", "the outcome is not honoured: a filed report, or nothing in force (9 §4.1)")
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


def fold(case_id: str, events: list[dict], life: CaseLife | None = None) -> CaseLife | None:
    """The life of a case from its events in ledger order (each with type, payload, occurred_at, ledger_offset),
    or `life` carried on by the events that came after it."""
    for e in events:
        p = e["payload"]
        if e["type"] == "CaseOpened" and p["case_id"] == case_id:
            life = open_life(p, parse_time(e["occurred_at"]))
            life.opened_offset = e["ledger_offset"]
        elif life is not None:
            life.apply(e["type"], {**p, "_actor": e.get("actor", ""), "_id": e.get("id")}, parse_time(e["occurred_at"]),
                       e["ledger_offset"], check=False)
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
