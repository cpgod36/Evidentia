"""The gate (part 8 sections 1, 2 and 4): the one way out, closed by default, and it takes no text.

The caller hands typed segments: a template id and, for each slot, {kind, ref, column}. The gate reads each value
and its label itself, from the ledger and the row schemas, ignoring what the caller says about it (8.G4); builds the
string; has the scanner look at it; and only then sends. Anything without a label, a kind that does not match, a
reference it cannot find: the whole send is refused, nothing of it goes (8.G3). A value of another case's
compartment is refused and raises an alarm.

Every send, sent or denied, leaves one line in the gate log before anything goes (8.G6, 8.L5; gatelog.py). A
session denied `policy.gate_denials` times stops, with an alarm.

A session is opened for one job of one case (open_session) and is bound to the provider the policy in force names for
that job (providers.py). Each send checks again that the provider is still listed (8.G5): once it is removed, the next
send is denied and the session is over (8.T18). Jobs that may not leave the institution never open a session here.
The transport is called as transport(text, provider); talking to the provider's endpoint is its business.
"""

from __future__ import annotations

import hmac
import os
import re
from dataclasses import dataclass, field

from cryptography.exceptions import InvalidTag

from .canon import fmt_time, hmac_hex
from .catalog import T
from .claims import TOOL_ROWS
from .compart import case_of
from .detect import activation_in_force, offset_time, policy_in_force
from .gatelog import GateLog, dec_refs, enc_refs, mac, tokens_of
from .keys import KeyGone
from .ledger import Ledger
from .projection import DROP, PERIOD_COLS, RATIO_COLS, REST_COLS, TECH_COLS, TIME_COLS, Projection
from .providers import Provider, Route, route, usable
from .rows import ROW_TYPES
from .scanner import SEP, Part, scan
from .templates import APP_VERSION, TEMPLATES
from .tools import Toolbox

KINDS = frozenset({"number", "money", "time", "ratio", "count", "bool", "enum", "alias", "rank", "missing"})
PUBLIC_CONSTANTS = {"PolicyVersionActivated": "values"}      # 8.P6: shown by name, never by value
NEVER = frozenset({"ExternalEventPublished"})                  # 8.P7
GATE_DENIALS = 5                                               # policy.gate_denials (8.L5)
ECHO = "assistant_echo"
ECHO_THINKING = "echo_thinking"
PUBLIC_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}(?::[a-z0-9_]{1,40}){0,3}$")   # a public S0 name
OPAQUE_MAX = 64 * 1024                                         # policy.echo_opaque_max_bytes, per turn (8.E2)


@dataclass(frozen=True)
class Block:
    """One piece of a model's thinking: readable text, or opaque (a signature, encrypted text). Bytes as received."""
    kind: str                              # readable | opaque
    data: bytes
    where: str = ""                        # where the provider put it in its answer; the transport's own locator


@dataclass(frozen=True)
class Message:
    """One turn of what goes out: the gate's own text (role user), or an echoed answer with its thinking (model)."""
    role: str                              # user | model
    text: str
    thinking: tuple[Block, ...] = ()


@dataclass(frozen=True)
class Reply:
    """What the transport hands back: the answer and the thinking that came with it (8.E1)."""
    text: str
    thinking: tuple[Block, ...] = ()
    tokens_in: int | None = None           # as the provider counted them; None: the gate's estimate stands
    tokens_out: int | None = None


@dataclass(frozen=True)
class Value:
    kind: str
    ref: str
    column: str


@dataclass(frozen=True)
class Segment:
    template_id: str
    values: tuple[Value, ...] = ()


@dataclass(frozen=True)
class Echo:
    """assistant_echo: the gate keeps the replies it got; the caller only names the turn (8.G2)."""
    turn: int


class Refused(Exception):
    def __init__(self, code: str, alarm: bool = False):
        super().__init__(code)
        self.code, self.alarm = code, alarm


@dataclass
class Session:
    case_id: str
    role: str = ""
    provider: Provider | None = None
    replies: list[Reply] = field(default_factory=list)
    marks: list[tuple[str, ...]] = field(default_factory=list)     # HMAC of each thinking block, as received
    secret: bytes = field(default_factory=lambda: os.urandom(32), repr=False)   # in memory only, dies with it
    inside: bool = False
    denials: int = 0
    stopped: bool = False
    ended: str = ""                        # why the session can send no more: provider_gone

    @property
    def destination(self) -> str:
        return f"{self.provider.name}/{self.provider.model}" if self.provider else "none"


class Gate:
    def __init__(self, led: Ledger, toolbox: Toolbox, key_of, transport=None, *, log: GateLog | None = None,
                 channel: str = "model_projection", inside: bool = False):
        self.led, self.tb, self.key_of, self.transport = led, toolbox, key_of, transport
        self.log = log if log is not None else GateLog()
        self.channel = channel
        self.inside = inside                 # an inside model is there (it is reached without the gate)
        self.inside_all = ""                 # set when the builder is found wrong: every case goes inside
        self.sessions: dict[str, Session] = {}
        self.alarms: list[str] = []
        self._proj: dict[str, Projection] = {}
        self._rows: dict[str, dict[str, tuple[str, dict]]] = {}
        self._secrets: dict[str, tuple[int, frozenset[str], set[str]]] = {}   # case -> (read up to, refs, strings)

    def projection(self, case_id: str) -> Projection:
        if case_id not in self._proj:
            self._proj[case_id] = Projection(self.key_of(case_id))
        return self._proj[case_id]

    # ---------- which model (section 1.2, section 6) ----------

    def providers(self) -> list[Provider]:
        head = self.led.head()["ledger_offset"]
        return usable(activation_in_force(self.led, head, offset_time(self.led, head)), self.led.ledger_kind)

    def route(self, role: str, case_id: str) -> Route:
        """Where a job of this case runs: a listed provider, the inside model, or nowhere (8.Q10, 8.T27)."""
        head = self.led.head()["ledger_offset"]
        read_mode = self.tb.case(case_id, head).read_mode
        listed = self.providers() if self.transport is not None else []
        return route(role, read_mode, listed, self.inside, bool(self.inside_all))

    def open_session(self, *, session: str, case_id: str, role: str) -> dict:
        """A session for one job of one case, bound to the provider the policy in force names for it. A job that
        must stay inside, or a sealed case, never opens one (8.T25, 8.T26)."""
        if session in self.sessions:
            return {"decision": "refused", "code": "session_exists"}
        r = self.route(role, case_id)
        if r.where != "outside":
            return {"decision": "refused", "code": "inside_only" if r.where == "inside" else r.reason}
        self.sessions[session] = Session(case_id, role, r.provider)
        return {"decision": "opened", "provider": r.provider.name, "model": r.provider.model,
                "synthetic_only": r.provider.synthetic_only}

    # ---------- sending ----------

    def send(self, *, session: str, case_id: str, segments) -> dict:
        """8.G2: there is no other way in; a string, or anything that is not a list of segments, is refused."""
        if not isinstance(segments, list | tuple) or not all(isinstance(s, Segment | Echo) for s in segments):
            raise TypeError("the gate takes typed segments, not text")
        s = self.sessions.get(session)
        if s is None:
            return self._deny(Session(case_id), case_id, segments, "no_session")
        try:
            return self._send(s, case_id, segments)
        except Exception:                                             # noqa: BLE001 - 8.G8: a broken gate is shut
            return self._deny(s, case_id, segments, "gate_error", alarm=True)

    def _send(self, s: Session, case_id: str, segments) -> dict:
        if s.case_id != case_id:
            return self._deny(s, case_id, segments, "session_of_another_case", alarm=True)
        if s.stopped:
            return self._deny(s, case_id, segments, "session_stopped")
        if s.ended:
            return self._deny(s, case_id, segments, s.ended)
        if s.provider not in self.providers():                        # 8.G5, 8.T18: a removal counts at once
            s.ended = "provider_gone"
            return self._deny(s, case_id, segments, s.ended)
        if self.inside_all or s.inside:
            return self._deny(s, case_id, segments, "inside_only")
        try:
            text, parts = self.build(case_id, s, segments)
        except Refused as e:
            return self._deny(s, case_id, segments, e.code, e.alarm)
        verdict = scan(text, parts, self.secrets(case_id))
        if not verdict.ok:
            if verdict.scope == "all":
                self.inside_all = verdict.code
            s.inside = True
            return self._deny(s, case_id, segments, verdict.code, verdict.scope == "all", text=text, parts=parts,
                              scanner={"block": verdict.code})
        thinking = self.thinking(s, segments)
        hit = self._check_thinking(s, case_id, thinking)
        if hit:                                                       # 8.E3: never cut, never mend; drop the echo
            s.inside = True
            return self._deny(s, case_id, segments, hit, hit == "echo_thinking_changed", text=text, parts=parts,
                              scanner={"block": hit}, thinking=thinking)
        seq = self._write(s, case_id, segments, text, parts, "pass", "sent", thinking)
        if seq is None:                                              # 8.G6: no line, no send
            return self._deny(s, case_id, segments, "log_failed", alarm=True, logged=False)
        try:
            got = self.transport(text, s.provider, thinking=tuple((t, b) for t, _, b in thinking),
                                 messages=self.messages(s, segments, parts))
        except Exception:                                             # noqa: BLE001 - the agent sees only infra
            return {"decision": "failed", "code": "provider_error", "error_class": "infra", "gate_seq": seq,
                    "prompt_hmac": mac(self.key_of(case_id), text), "tokens_in": tokens_of(text), "tokens_out": 0,
                    "provider": s.provider.name, "model": s.provider.model}
        reply = got if isinstance(got, Reply) else Reply(str(got))
        s.replies.append(reply)
        s.marks.append(tuple(_mark(s, b) for b in reply.thinking))
        key = self.key_of(case_id)
        return {"decision": "sent", "text": text, "reply": reply.text, "gate_seq": seq,      # 8.E6: no thinking
                "prompt_hmac": mac(key, text), "reply_hmac": mac(key, reply.text), "provider": s.provider.name,
                "model": s.provider.model,
                "tokens_in": tokens_of(text) if reply.tokens_in is None else reply.tokens_in,
                "tokens_out": tokens_of(reply.text) if reply.tokens_out is None else reply.tokens_out}

    # ---------- thinking in assistant_echo (section 2.1) ----------

    def messages(self, s: Session, segments, parts) -> tuple[Message, ...]:
        """The send as turns: runs of the gate's segments become one user turn (parted by the separator, as in the
        text), each echo becomes the model turn it was, with its thinking. Nothing here that the text does not hold,
        except the thinking, which rides beside it (8.E1)."""
        texts = _seg_texts(parts, len(segments))
        out: list[Message] = []
        run: list[str] = []
        for i, g in enumerate(segments):
            if isinstance(g, Echo):
                if run:
                    out.append(Message("user", SEP.join(run)))
                    run = []
                out.append(Message("model", texts[i], s.replies[g.turn].thinking))
            else:
                run.append(texts[i])
        if run:
            out.append(Message("user", SEP.join(run)))
        return tuple(out)

    def thinking(self, s: Session, segments) -> list[tuple[int, int, Block]]:
        """The thinking blocks that go back with the echoes of this send: (turn, block number, block), turn by turn
        in the order the turns were echoed, each turn's blocks in the order they came."""
        return [(g.turn, j, b) for g in segments if isinstance(g, Echo) for j, b in enumerate(s.replies[g.turn].thinking)]

    def _check_thinking(self, s: Session, case_id: str, thinking) -> str:
        """8.E2: a block is the one the provider returned (HMAC kept in the session's memory); the opaque blocks of a
        turn are within policy.echo_opaque_max_bytes; a readable block passes the scanner as echo."""
        limit = int(self.policy()[1].get("echo_opaque_max_bytes", OPAQUE_MAX))
        opaque: dict[int, int] = {}
        secrets = None
        for turn, j, b in thinking:
            if not hmac.compare_digest(_mark(s, b), s.marks[turn][j]):
                return "echo_thinking_changed"
            if b.kind == "opaque":
                opaque[turn] = opaque.get(turn, 0) + len(b.data)
                if opaque[turn] > limit:
                    return "echo_opaque_too_big"
                continue
            try:
                text = b.data.decode()
            except UnicodeDecodeError:
                return "echo_thinking_unreadable"
            secrets = self.secrets(case_id) if secrets is None else secrets
            verdict = scan(text, [Part("echo", text, seg=0)], secrets)
            if not verdict.ok:
                return f"thinking_{verdict.code}"
        return ""

    def _deny(self, s: Session, case_id: str, segments, code: str, alarm: bool = False, *, text=None, parts=(),
              scanner="not_run", logged=True, thinking=()) -> dict:
        if alarm:
            self.alarms.append(code)
        if logged and self._write(s, case_id, segments, text, parts, scanner, {"denied": code}, thinking) is None:
            self.alarms.append("log_failed")
        s.denials += 1
        if s.denials >= int(self.policy()[1].get("gate_denials", GATE_DENIALS)) and not s.stopped:     # 8.L5
            s.stopped = True
            self.alarms.append("session_stopped")
        return {"decision": "denied", "code": code}

    # ---------- the gate log (section 5) ----------

    def policy(self) -> tuple[str | None, dict]:
        head = self.led.head()["ledger_offset"]
        return policy_in_force(self.led, head, offset_time(self.led, head))

    def _write(self, s: Session, case_id: str, segments, text, parts, scanner, decision, thinking=()) -> int | None:
        """One line, written before the transport is called. The refs and every HMAC are under the case key; the
        content itself is not kept (8.L1, 8.L2). Returns the line's seq, or None when it could not be written."""
        try:
            key = self.key_of(case_id)
            seq = self.log.next_seq()
            texts = _seg_texts(parts, len(segments)) if text is not None else [None] * len(segments)
            segs = []
            for i, seg in enumerate(segments):
                if isinstance(seg, Echo):
                    kind, refs = ECHO, {"turn": seg.turn}
                else:
                    t = TEMPLATES.get(seg.template_id)
                    kind = t.kind if t else "unknown"
                    refs = {"template_id": seg.template_id,
                            "values": [[v.kind, v.ref, v.column] if isinstance(v, Value) else None for v in seg.values]}
                segs.append({"kind": kind, "refs_enc": enc_refs(key, seq, i, refs),
                             "content_hmac": None if texts[i] is None else mac(key, texts[i])})
            for turn, j, b in thinking:                               # 8.E4: an HMAC and a size, no content
                segs.append({"kind": ECHO_THINKING, "refs_enc": enc_refs(key, seq, len(segs), {"turn": turn,
                                                                                               "block": j}),
                             "content_hmac": hmac_hex(key, b.data), "bytes": len(b.data)})
            head = self.led.head()["ledger_offset"]
            version, _ = self.policy()
            line = {"seq": seq, "at": fmt_time(offset_time(self.led, head)), "channel": self.channel,
                    "destination": s.destination, "policy_version": version,
                    "template_versions": sorted({f"{g.template_id}@{APP_VERSION}" for g in segments
                                                 if isinstance(g, Segment)}),
                    "segments": segs, "content_hmac": None if text is None else mac(key, text),
                    "bytes": 0 if text is None else len(text.encode()) + sum(len(b.data) for _, _, b in thinking),
                    "tokens": 0 if text is None else tokens_of(text), "scanner": scanner, "decision": decision}
            return self.log.append(line)
        except Exception:                                             # noqa: BLE001 - any failure means no send
            return None

    def audit(self, line: dict, case_ids) -> dict:
        """The audit: find the case whose key opens the refs (none once that key is destroyed: 8.T22), rebuild each
        segment the ledger can rebuild and compare its HMAC (8.L2, 8.T20). An echo is only an HMAC."""
        for c in case_ids:
            try:
                key = self.key_of(c)
                refs = [dec_refs(key, line["seq"], i, sg["refs_enc"]) for i, sg in enumerate(line["segments"])]
            except (KeyGone, InvalidTag):
                continue
            out = {"case_id": c, "matched": 0, "echo": 0, "mismatch": [], "not_built": []}
            for i, (sg, r) in enumerate(zip(line["segments"], refs, strict=True)):
                if sg["kind"] in (ECHO, ECHO_THINKING):
                    out["echo"] += 1
                elif sg["content_hmac"] is None:
                    out["not_built"].append(i)
                elif self._rebuilt(c, key, r) == sg["content_hmac"]:
                    out["matched"] += 1
                else:
                    out["mismatch"].append(i)
            return out
        return {"case_id": None}

    def _rebuilt(self, case_id: str, key: bytes, refs: dict) -> str | None:
        try:
            seg = Segment(refs["template_id"], tuple(Value(*v) for v in refs["values"]))
            text, _ = self.build(case_id, Session(case_id), [seg])
        except (Refused, TypeError):
            return None
        return mac(key, text)

    # ---------- building ----------

    def build(self, case_id: str, s: Session, segments) -> tuple[str, list[Part]]:
        parts: list[Part] = []
        last = -1
        for i, seg in enumerate(segments):
            if i:
                parts.append(Part("sep", SEP))
            if isinstance(seg, Echo):
                if not 0 <= seg.turn < len(s.replies):
                    raise Refused("unknown_turn")
                if seg.turn <= last:                                  # 8.E1: in order, each turn once
                    raise Refused("echo_order")
                last = seg.turn
                parts.append(Part("echo", s.replies[seg.turn].text, seg=i))
                continue
            t = TEMPLATES.get(seg.template_id)
            if t is None:
                raise Refused("unknown_template")
            if len(seg.values) != t.slots:
                raise Refused("slot_count")
            pieces = t.text.split("{}")
            for j, piece in enumerate(pieces):
                parts.append(Part("literal", piece, t.id, seg=i))
                if j < len(seg.values):
                    text, kind = self.value(case_id, t.kind, seg.values[j])
                    parts.append(Part("value", text, t.id, kind, seg=i))
        return "".join(p.text for p in parts), parts

    def value(self, case_id: str, seg_kind: str, v: Value) -> tuple[str, str]:
        if not isinstance(v, Value) or v.kind not in KINDS:
            raise Refused("bad_value")
        if v.ref.startswith("ev_"):
            return self._row_value(case_id, v)
        return self._event_value(case_id, seg_kind, v)

    def _row_value(self, case_id: str, v: Value) -> tuple[str, str]:
        hit = self.rows_of(case_id).get(v.ref)
        if hit is None:
            raise Refused("other_compartment", alarm=True) if self._row_elsewhere(case_id, v.ref) else \
                Refused("not_found")
        row_type, row = hit
        if v.column != "handle" and v.column not in row:
            raise Refused("unlabelled")
        x = v.ref if v.column == "handle" else row[v.column]
        kind = row_kind(row_type, v.column, x)
        if kind != v.kind:
            raise Refused("kind_mismatch")
        got = self.projection(case_id).cell(row_type, v.column, x)
        if got is DROP:
            raise Refused("not_projectable")
        return _text(got), kind

    def _event_value(self, case_id: str, seg_kind: str, v: Value) -> tuple[str, str]:
        e = self.led.get(v.ref)
        if e is None or e.get("locked") or e.get("payload") is None:
            raise Refused("not_found")
        if e["type"] in NEVER:
            raise Refused("external_event")
        spec, _ = self.led.cat.spec(e["type"])
        owner = case_of(e["payload"])
        if (owner is not None and owner != case_id) or (owner is None and spec.compart != "none"):
            raise Refused("other_compartment", alarm=True)
        path = v.column.split(".")
        f = spec.fields.get(path[0])
        if f is None:
            raise Refused("unlabelled")
        if f.s >= 3:
            raise Refused("s3")
        if seg_kind == "pack" and f.t != 3:
            raise Refused("not_t3")
        x, t = _walk(e["payload"].get(path[0]), f.type, path[1:])
        if PUBLIC_CONSTANTS.get(e["type"]) == path[0] and len(path) == 2:
            kind, text = "enum", path[1]                            # 8.P6: the name, not the scaled value
        else:
            kind, text = self._leaf(case_id, f.s, t, x)
        if kind != v.kind:
            raise Refused("kind_mismatch")
        return text, kind

    def _leaf(self, case_id: str, s: int, t: T, x) -> tuple[str, str]:
        p = self.projection(case_id)
        if x is None:
            return "missing", "missing"
        if t.kind in ("ref", "ver_ref"):
            if s == 0:                                         # 3.1: S0 as it is (a pack, a policy version)
                if not PUBLIC_RE.fullmatch(str(x)):
                    raise Refused("text_value")
                return "enum", str(x)
            return "alias", p.ref(str(x))
        if t.kind in ("enum", "reg"):
            return "enum", str(x)
        if t.kind != "prim":
            raise Refused("text_value")
        if t.name == "money":
            return "money", p.money.show(int(x))
        if t.name == "time":
            return "time", p.clock.show(x)
        if t.name == "date":
            return "time", p.clock.show_day(x)
        if t.name == "int":
            return "count", str(int(x))
        if t.name in ("ratio", "dec"):
            return "ratio", str(x)
        if t.name == "bool":
            return "bool", "true" if x else "false"
        if t.name in ("id", "endpoint") and s >= 1:            # an endpoint is an account: an alias (3.1)
            return "alias", p.ref(str(x))
        if t.name in ("id", "code"):
            return "enum", p.code("", x) if s >= 1 else str(x)
        raise Refused("text_value")

    # ---------- the case's own rows and secrets ----------

    def rows_of(self, case_id: str) -> dict[str, tuple[str, dict]]:
        steps = [st for st in self.tb.steps(case_id) if st["status"] == "ok" and st["tool"] in TOOL_ROWS]
        known = self._rows.setdefault(case_id, {})
        seen = {h for h in known}
        for st in steps:
            if Toolbox.handle(st["step_id"], 0) in seen:
                continue
            rows = self.tb.replay(st).rows
            for i, r in enumerate(rows):
                known[Toolbox.handle(st["step_id"], i)] = (TOOL_ROWS[st["tool"]], r)
        return known

    def _row_elsewhere(self, case_id: str, handle: str) -> bool:
        cases = {e["payload"]["case_id"] for e in self.led.scan(1, None, "AgentStepRecorded")
                 if e.get("payload") and e["payload"]["case_id"] != case_id}
        return any(handle in self.rows_of(c) for c in sorted(cases))

    def secrets(self, case_id: str) -> list[str]:
        """The S2 strings of the case: names, tokens, account and party ids, transfer texts, and any other S2 string
        of an event that names one of its accounts or their holders."""
        head = self.led.head()["ledger_offset"]
        refs = set(self.tb.case(case_id, head).accounts)
        for e in self.led.scan(1, head, "AccountOpened"):
            if e["payload"]["account_id"] in refs:
                refs.add(e["payload"]["holder_party_id"])
        # Read once, then only what came since, while the case names the same refs. Strings of an event whose key
        # was destroyed after it was read are kept: more is blocked, never less.
        upto, seen, out = self._secrets.get(case_id, (0, frozenset(), set()))
        if seen != refs:
            upto, out = 0, set()
        for e in self.led.scan(upto + 1, head):
            p = e.get("payload")
            if not p:
                continue
            spec, _ = self.led.cat.spec(e["type"])
            if not refs & {v for v in p.values() if isinstance(v, str)}:
                continue
            out |= {v for k, v in p.items() if isinstance(v, str) and k in spec.fields and spec.fields[k].s == 2}
        self._secrets[case_id] = (head, frozenset(refs), out)
        return sorted(out)


def row_kind(row_type: str, col: str, v) -> str:
    if v is None:
        return "missing"
    c = ROW_TYPES[row_type].col(col)
    if col in TECH_COLS or (c is not None and c.s == 2):
        return "alias"
    if c is None:
        return "count" if col in REST_COLS else "unknown"
    if c.money:
        return "money"
    if col in TIME_COLS or col in PERIOD_COLS:
        return "time"
    if col in RATIO_COLS:
        return "ratio"
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, int):
        return "count"
    return "enum"


def _walk(x, t: T, path: list[str]):
    for step in path:
        if t.kind == "list" and isinstance(x, list) and step.isdigit() and int(step) < len(x):
            x, t = x[int(step)], t.args[0]
        elif t.kind == "map" and isinstance(x, dict) and step in x:
            x, t = x[step], t.args[1]
        elif t.kind == "struct" and isinstance(x, dict):
            member = next((m for m in t.fields if m[0] == step), None)
            if member is None:
                raise Refused("unlabelled")
            x, t = x.get(step), member[1]
        else:
            raise Refused("not_found")
    return x, t


def _text(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, list):
        return ",".join(str(x) for x in v)
    return str(v)


def _seg_texts(parts, n: int) -> list[str]:
    """The text of each segment, from the parts the builder made; separators belong to no segment."""
    out = [""] * n
    for p in parts:
        if p.where != "sep":
            out[p.seg] += p.text
    return out


def _mark(s: Session, b: Block) -> str:
    return hmac_hex(s.secret, b.kind.encode() + b"\x1f" + b.where.encode() + b"\x1f" + b.data)
