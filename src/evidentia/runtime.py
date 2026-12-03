"""The agent runtime: one turn of the investigator or the challenger of a case (part 4 sections 4 to 7, part 8).

A turn is one send through the gate and at most one tool call:

1. the coordinator says whose turn it is: the role of the case's state (4 section 7), within budget and short of K;
2. the session holds the lease of its role (4 section 6) and a gate session bound to the provider in force (8.G5);
3. the prompt is typed segments only (8.G2): the role's fixed text, the case's scope and packs, then each earlier
   answer of the model in this session (`assistant_echo`) followed by what its call gave (`prompt.Prompt`); only the
   last `KEEP_RESULTS` results are shown in full. A new session starts from the ledger: the results of the role's
   last `RESUME_STEPS` calls of this visit, and no echo (4 section 6, 8.E5);
4. `model_turn` sends and records the `model_call` step (4.Q1);
5. the answer must be one call, `{"tool": id, "params": {...}}` and nothing else, numbers as integers. Anything else
   is a semantic error written as a step (3 section 1.3), so it counts toward K;
6. the way back (8 section 3.6): an alias becomes the original, a window is moved back; an alias the case does not
   hold is a semantic error, never a guess;
7. the reserve (4 section 4) leaves only the hand-in tools; then the toolbox runs the call and writes it (3.C7).
   The write tools go through the checker instead: the investigator's `propose_hypothesis` (3 section 2.4) and
   `submit_dossier`, the challenger's `challenge` (`submit.Submitter`, 5 section 7). A claim comes back like any input, and its numbers too: a money threshold
   or a bound on a money column back to the original scale, a time or a period back to the original clock
   (8 section 3.6). A dossier that passes on a case already challenged on the same overrides goes in (I2).

The safe run (4 section 5.2): when the next error would reach K, the coordinator names the step, and the turn runs
once more on the inside model, with `+safe` on the agent version. With no inside model it fails (8 section 1.2) and
leaves a `+safe` step that says so. The inside model reads originals: no aliases, no scaling (8.P4).

The runtime keeps nothing between turns that the ledger does not hold, except the gate sessions and, for each, the
step each answer led to (4.Q8); both die with the session.
"""

from __future__ import annotations

import json
import re
import secrets
from dataclasses import dataclass

from .canon import fmt_time
from .claims import TOOL_ROWS
from .coordinator import PHASE_ROLE, Coordinator
from .gate import Echo, Gate, Message, Reply, Segment
from .gatelog import mac, tokens_of
from .models import model_turn
from .projection import ALIAS_RE, PERIOD_COLS, TIME_COLS, Projection
from .prompt import Prompt
from .rows import ROW_TYPES
from .submit import challenge_shape
from .templates import TEMPLATES
from .tools import ToolError

SAFE = "+safe"
ROLE_TEMPLATE = {"investigator": "system.investigate", "challenger": "system.challenge"}
AGENT_IDS = {"investigator": "agent:investigator", "challenger": "agent:challenger"}
TOOL_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
REPLY = "reply"                                    # the step of an answer that named no tool
STOP = ("not_its_turn", "stopped", "no_model", "leased", "denied")
KEEP_RESULTS = 2                                   # results shown in full; older ones are named as dropped
RESUME_STEPS = 2                                   # results a new session starts with
WRITE_TOOLS = {"propose_hypothesis": "investigator", "propose_override": "investigator", "submit_dossier": "investigator",
               "draft_action": "investigator", "challenge": "challenger"}
HYPOTHESIS_KINDS = {"typology": "typology_id", "look_alike": "look_alike_id", "novel_legit": "explains",
                    "unclassified": None}


@dataclass(frozen=True)
class Turn:
    outcome: str                       # ok | error | semantic | infra | budget_* | one of STOP
    step_id: str | None = None
    tool: str | None = None
    code: str | None = None


def _no_float(s: str):
    raise ValueError(s)


def parse(reply: str) -> dict:
    """One call and nothing else (8 section 3.6, point 3: no text outside the fields). Floats are refused: money is
    an integer and a ratio is written as a string (5 section 1 of AGENTS: no float)."""
    try:
        d = json.loads(reply, parse_float=_no_float, parse_constant=_no_float)
    except ValueError as e:
        raise ToolError("semantic", "schema") from e
    if (not isinstance(d, dict) or set(d) != {"tool", "params"} or not isinstance(d["tool"], str)
            or not TOOL_RE.fullmatch(d["tool"]) or not isinstance(d["params"], dict)):
        raise ToolError("semantic", "schema")
    return d


def inbound(x, proj: Projection, key: str | None = None):
    """8 section 3.6: aliases back to originals, windows moved back. Nothing is guessed."""
    if isinstance(x, dict):
        if key == "window" and proj.outside:
            return proj.clock.back_window(x)
        return {k: inbound(v, proj, k) for k, v in x.items()}
    if isinstance(x, list):
        return [inbound(v, proj, key) for v in x]
    if isinstance(x, str) and ALIAS_RE.fullmatch(x):
        return proj.back_ref(x)
    return x


def _bound(value, op: str, back):
    if op in (">=", "<="):
        return back(op, value)
    raise ToolError("semantic", "bound_needed")      # the model saw rounded or moved values: = and in cannot hold


def claims_back(claims, proj: Projection, tool_of, reg) -> list:
    """8 section 3.6 for claims, once aliases are back: numbers the model read scaled or moved go back to the
    originals. A shape the checker would refuse is left as it is; the checker says why (3.V1)."""
    if not proj.outside or not isinstance(claims, list):
        return claims

    def money(op, x):
        got = proj.money.back(op, x)
        return list(got) if isinstance(got, tuple) else got

    def at(op, x):
        return fmt_time(proj.clock.back(op, x))

    def leaf(e: dict) -> dict:
        e = dict(e)
        spec = reg.get(e["predicate"]) if isinstance(e.get("predicate"), str) else None
        if spec is not None and spec.value == "money" and "threshold" in e and e.get("operator") in (">=", "<=", "in"):
            e["threshold"] = money(e["operator"], e["threshold"])
        rt = ROW_TYPES.get(TOOL_ROWS.get(tool_of(e.get("tool_call_ref")), ""))
        if rt is None or not isinstance(e.get("filter"), list):
            return e
        out = []
        for c in e["filter"]:
            col = rt.col(c["column"]) if isinstance(c, dict) and isinstance(c.get("column"), str) else None
            if col is None or "value" not in c:
                out.append(c)
                continue
            c, op, v = dict(c), c.get("operator"), c["value"]
            if col.money:
                c["value"] = _bound(v, op, money)
            elif col.name in TIME_COLS:
                c["value"] = _bound(v, op, at)
            elif col.name in PERIOD_COLS:
                c["value"] = [proj.clock.back_period(x) for x in v] if isinstance(v, list) else proj.clock.back_period(v)
            out.append(c)
        e["filter"] = out
        return e

    def expr(e):
        if not isinstance(e, dict):
            return e
        if "predicate" in e:
            return leaf(e)
        e = dict(e)
        if isinstance(e.get("args"), list):
            e["args"] = [expr(a) for a in e["args"]]
        for k in ("num", "den"):
            if k in e:
                e[k] = expr(e[k])
        return e

    return [c | {"expr": expr(c["expr"])} if isinstance(c, dict) and "expr" in c else c for c in claims]


def override_params(params: dict) -> dict:
    """The fields of `propose_override` (3 section 2.4): the override, and for a down flip the legitimate hypothesis
    it belongs to. What the override holds is the checker's to judge (3.V1, listed in full)."""
    if not isinstance(params, dict) or set(params) - {"override", "hypothesis_id"}:
        raise ToolError("semantic", "schema")
    o, h = params.get("override"), params.get("hypothesis_id")
    if not isinstance(o, dict) or (h is not None and not isinstance(h, str)):
        raise ToolError("semantic", "schema")
    return {"override": dict(o), "hypothesis_id": h}


def hypothesis_params(params: dict) -> dict:
    """The fields of `propose_hypothesis` (3 section 2.4): its kind, what names it, its claims. No statement."""
    kind = params.get("kind")
    field = HYPOTHESIS_KINDS.get(kind) if isinstance(kind, str) else None
    allowed = {"kind", "claims"} | ({field} if field else set())
    if (kind not in HYPOTHESIS_KINDS or set(params) - allowed or not isinstance(params.get("claims"), list)
            or not params["claims"] or not all(isinstance(c, dict) for c in params["claims"])):
        raise ToolError("semantic", "schema")
    out = {"kind": kind, "claims": params["claims"]}
    if field == "explains":
        v = params.get("explains")
        if not isinstance(v, list) or not v or not all(isinstance(x, str) for x in v):
            raise ToolError("semantic", "schema")
        out["explains"] = sorted(set(v))
    elif field is not None:
        if not isinstance(params.get(field), str):
            raise ToolError("semantic", "schema")
        out[field] = params[field]
    return out


class Runtime:
    """Turns of the agents of every case, through one gate. `inside` is the inside model (`chat(messages)`), or None
    when the institution has none."""

    def __init__(self, co: Coordinator, gate: Gate, *, inside=None, agent_version: str = "runtime:1", writer=None):
        """`writer` takes the write tools (`submit.Submitter`); by default the coordinator's dossier maker when it
        is one. With none, a write tool is a semantic error."""
        self.co, self.gate, self.tb = co, gate, gate.tb
        self.inside = inside
        self.writer = writer if writer is not None else (
            co.dossier_maker if hasattr(co.dossier_maker, "submit_dossier") else None)
        self.version = agent_version
        self.sessions: dict[tuple[str, str], str] = {}
        self.log: dict[str, list[str | None]] = {}     # session -> the step each answer led to, in order
        self.prompt = Prompt(gate)
        self._salt = secrets.token_hex(8)              # session names say nothing of the case (8.G7)

    # ---------- whose turn ----------

    def run(self, case_id: str, turns: int) -> list[Turn]:
        """Up to `turns` turns of whichever agent holds the case, the coordinator moving it after each."""
        out = []
        for _ in range(turns):
            role = PHASE_ROLE.get(self.co.life(case_id).status)
            if role not in ROLE_TEMPLATE:
                break
            t = self.turn(case_id, role)
            out.append(t)
            self.co.tick(case_id)
            if t.outcome in STOP or t.outcome.startswith("budget"):
                break
        return out

    def turn(self, case_id: str, role: str) -> Turn:
        life = self.co.life(case_id)
        if PHASE_ROLE.get(life.status) != role or role not in ROLE_TEMPLATE:
            return Turn("not_its_turn")
        if self.co.exhausted(life, role) or self.co.k_reached(life, role):
            return Turn("stopped")                             # the coordinator moves the case on its tick
        if self.co.needs_safe_run(case_id, role) is not None:
            return self._safe(case_id, role, life.status)
        session = self._session(case_id, role)
        if session is None:
            return Turn("no_model")
        if not self.co.acquire(case_id, role, session):
            return Turn("leased")
        got = model_turn(self.gate, self.tb, session=session, case_id=case_id,
                         segments=self._segments(case_id, session, role), agent_id=AGENT_IDS[role],
                         agent_version=self.version, phase=life.status)
        if got["decision"] == "denied":
            return Turn("denied", code=got["code"])            # no model was called: the gate log holds it
        if got["decision"] != "sent":
            return Turn("infra", got.get("step_id"), "model_call", got["code"])
        t = self._act(case_id, role, life.status, self.version, got["reply"], self.gate.projection(case_id))
        self.log.setdefault(session, []).append(t.step_id)
        return t

    # ---------- the session and the prompt ----------

    def _session(self, case_id: str, role: str) -> str | None:
        name = self.sessions.get((case_id, role))
        if name is not None and name in self.gate.sessions:
            return name
        name = f"s:{self._salt}:{len(self.sessions)}"
        got = self.gate.open_session(session=name, case_id=case_id, role=role)
        if got["decision"] != "opened":
            return None
        self.sessions[(case_id, role)] = name
        return name

    def _segments(self, case_id: str, session: str, role: str) -> list:
        """The role's fixed text and the case, then each earlier answer in this session (8.E1) and what it gave."""
        log = self.log.get(session, [])
        segs = [Segment(ROLE_TEMPLATE[role]), *self.prompt.opening(case_id)]
        if not log:
            for step in self._resume(case_id, role):
                segs += self.prompt.result(case_id, step)
        for i, step in enumerate(log):
            segs.append(Echo(i))
            segs += self.prompt.result(case_id, step) if i >= len(log) - KEEP_RESULTS else [Segment("returns.dropped")]
        return segs

    def _resume(self, case_id: str, role: str) -> list[str]:
        """4 section 6: what the role already learnt in this visit, read back from the ledger by replay."""
        life = self.co.life(case_id)
        start = self.co.visit_start(life, role)
        done = [s["step_id"] for s in self.co.steps(life) if s["_offset"] > start and s["agent_id"] == AGENT_IDS[role]
                and s["tool"] != "model_call" and s["status"] == "ok"]
        return done[-RESUME_STEPS:]

    # ---------- the answer ----------

    def _act(self, case_id: str, role: str, phase: str, version: str, reply: str, proj: Projection) -> Turn:
        agent_id = AGENT_IDS[role]
        tool = REPLY
        try:
            call = parse(reply)
            tool = call["tool"]
            params = inbound(call["params"], proj)
        except ToolError as e:
            step = self.tb.refuse(agent_id=agent_id, agent_version=version, case_id=case_id, tool=tool, code=e.code,
                                  phase=phase)
            return Turn("semantic", step, tool, e.code)
        why = self.co.gate(case_id, role, tool)
        if why is not None:
            return Turn(why, tool=tool)                        # nothing was called, nothing is charged
        if tool in WRITE_TOOLS:
            return self._write(case_id, role, phase, version, tool, params, proj)
        got = self.tb.call(agent_id=agent_id, agent_version=version, case_id=case_id, tool=tool, params=params,
                           phase=phase, role=role)
        if got["status"] == "ok":
            return Turn("ok", got["step_id"], tool)
        return Turn(got["error_class"], got["step_id"], tool, got["error"])

    def _write(self, case_id: str, role: str, phase: str, version: str, tool: str, params: dict,
               proj: Projection) -> Turn:
        agent_id = AGENT_IDS[role]
        try:
            if WRITE_TOOLS[tool] != role or self.writer is None:
                raise ToolError("semantic", "not_allowed")
            if tool == "propose_hypothesis":
                p = hypothesis_params(params)
                steps = {s["step_id"]: s["tool"] for s in self.tb.steps(case_id)}
                p["claims"] = claims_back(p["claims"], proj, lambda ref: steps.get(ref) if isinstance(ref, str)
                                          else None, self.writer.ck.reg)
                got = self.writer.ck.propose_hypothesis(agent_id=agent_id, agent_version=version, case_id=case_id,
                                                        phase=phase, **p)
                return Turn("ok", got["step_id"], tool)
            if tool == "propose_override":
                p = override_params(params)
                steps = {s["step_id"]: s["tool"] for s in self.tb.steps(case_id)}
                p["override"]["claims"] = claims_back(p["override"].get("claims"), proj,
                                                      lambda ref: steps.get(ref) if isinstance(ref, str) else None,
                                                      self.writer.ck.reg)
                got = self.writer.propose_override(agent_id=agent_id, agent_version=version, case_id=case_id,
                                                   phase=phase, **p)
                return Turn("ok" if got["passed"] else "returned", got["step_id"], tool)
            if tool == "draft_action":
                got = self.writer.draft_action(agent_id=agent_id, agent_version=version, case_id=case_id,
                                               params=params, phase=phase)
                return Turn("ok", got["step_id"], tool)
            if tool == "challenge":
                p = challenge_shape(params)
                steps = {s["step_id"]: s["tool"] for s in self.tb.steps(case_id)}
                for x in (x for x in p["objections"] if "claim" in x):
                    [x["claim"]] = claims_back([x["claim"]], proj, lambda ref: steps.get(ref) if isinstance(ref, str)
                                               else None, self.writer.ck.reg)
                got = self.writer.challenge(agent_id=agent_id, agent_version=version, case_id=case_id,
                                            params=p, phase=phase)
                return Turn("ok", got["step_id"], tool)
            got = self.writer.submit_dossier(agent_id=agent_id, agent_version=version, case_id=case_id,
                                             params=params, phase=phase)
        except ToolError as e:
            if e.error_class == "infra":
                raise
            step = self.tb.refuse(agent_id=agent_id, agent_version=version, case_id=case_id, tool=tool, code=e.code,
                                  phase=phase)
            return Turn("semantic", step, tool, e.code)
        if got["returned"]:
            return Turn("returned", got["step_id"], tool)
        life = self.co.life(case_id)
        if self.co.resubmits(life, got["step"]):
            self.writer.hand_in(life, agent_id)
        return Turn("ok", got["step_id"], tool)

    # ---------- the safe run (4 section 5.2) ----------

    def _safe(self, case_id: str, role: str, phase: str) -> Turn:
        version = self.version + SAFE
        agent_id = AGENT_IDS[role]
        if self.inside is None:                                 # 8 section 1.2: no inside model, the run fails
            step = self.tb.refuse(agent_id=agent_id, agent_version=version, case_id=case_id, tool=REPLY,
                                  code="no_inside_model", error_class="infra", phase=phase)
            return Turn("infra", step, REPLY, "no_inside_model")
        text = TEMPLATES[ROLE_TEMPLATE[role]].text
        key = self.gate.key_of(case_id)
        try:
            reply = self.inside.chat((Message("user", text),))
        except Exception:                                       # noqa: BLE001 - a model down fails the safe run
            step = self.tb.refuse(agent_id=agent_id, agent_version=version, case_id=case_id, tool=REPLY,
                                  code="inside_down", error_class="infra", phase=phase)
            return Turn("infra", step, REPLY, "inside_down")
        reply = reply if isinstance(reply, Reply) else Reply(str(reply))
        self.tb.record_model_call(
            agent_id=agent_id, agent_version=version, case_id=case_id, phase=phase, prompt_hmac=mac(key, text),
            tokens_in=tokens_of(text) if reply.tokens_in is None else reply.tokens_in,
            tokens_out=tokens_of(reply.text) if reply.tokens_out is None else reply.tokens_out, status="ok",
            error_class=None, output_hash=mac(key, reply.text), gate_seq=None,
            model=f"inside/{getattr(self.inside, 'name', 'model')}")
        return self._act(case_id, role, phase, version, reply.text, Projection(key, outside=False))


__all__ = ["AGENT_IDS", "SAFE", "WRITE_TOOLS", "Runtime", "Turn", "claims_back", "hypothesis_params", "inbound",
           "parse"]
