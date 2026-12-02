"""The gate (part 8 sections 1, 2 and 4): the one way out, closed by default, and it takes no text.

The caller hands typed segments: a template id and, for each slot, {kind, ref, column}. The gate reads each value
and its label itself, from the ledger and the row schemas, ignoring what the caller says about it (8.G4); builds the
string; has the scanner look at it; and only then sends. Anything without a label, a kind that does not match, a
reference it cannot find: the whole send is refused, nothing of it goes (8.G3). A value of another case's
compartment is refused and raises an alarm.

The log line written before each send (8.G6, section 5) and the provider list (section 6) come in later parts; the
transport here is whatever the caller wires in.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .catalog import T
from .claims import TOOL_ROWS
from .compart import case_of
from .ledger import Ledger
from .projection import DROP, PERIOD_COLS, RATIO_COLS, REST_COLS, TECH_COLS, TIME_COLS, Projection
from .rows import ROW_TYPES
from .scanner import SEP, Part, scan
from .templates import TEMPLATES
from .tools import Toolbox

KINDS = frozenset({"number", "money", "time", "ratio", "count", "bool", "enum", "alias", "rank", "missing"})
PUBLIC_CONSTANTS = {"PolicyVersionActivated": "values"}      # 8.P6: shown by name, never by value
NEVER = frozenset({"ExternalEventPublished"})                  # 8.P7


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
    replies: list[str] = field(default_factory=list)
    inside: bool = False


class Gate:
    def __init__(self, led: Ledger, toolbox: Toolbox, key_of, transport=None):
        self.led, self.tb, self.key_of, self.transport = led, toolbox, key_of, transport
        self.inside_all = ""                 # set when the builder is found wrong: every case goes inside
        self.sessions: dict[str, Session] = {}
        self.alarms: list[str] = []
        self._proj: dict[str, Projection] = {}
        self._rows: dict[str, dict[str, tuple[str, dict]]] = {}

    def projection(self, case_id: str) -> Projection:
        if case_id not in self._proj:
            self._proj[case_id] = Projection(self.key_of(case_id))
        return self._proj[case_id]

    # ---------- sending ----------

    def send(self, *, session: str, case_id: str, segments) -> dict:
        """8.G2: there is no other way in; a string, or anything that is not a list of segments, is refused."""
        if not isinstance(segments, list | tuple) or not all(isinstance(s, Segment | Echo) for s in segments):
            raise TypeError("the gate takes typed segments, not text")
        s = self.sessions.setdefault(session, Session(case_id))
        if s.case_id != case_id:
            return self._deny("session_of_another_case", alarm=True)
        if self.inside_all or s.inside:
            return self._deny("inside_only")
        try:
            text, parts = self.build(case_id, s, segments)
        except Refused as e:
            return self._deny(e.code, e.alarm)
        verdict = scan(text, parts, self.secrets(case_id))
        if not verdict.ok:
            if verdict.scope == "all":
                self.inside_all = verdict.code
            s.inside = True
            return self._deny(verdict.code, alarm=verdict.scope == "all")
        if self.transport is None:
            return self._deny("no_provider")
        reply = self.transport(text)
        s.replies.append(reply)
        return {"decision": "sent", "text": text, "reply": reply}

    def _deny(self, code: str, alarm: bool = False) -> dict:
        if alarm:
            self.alarms.append(code)
        return {"decision": "denied", "code": code}

    # ---------- building ----------

    def build(self, case_id: str, s: Session, segments) -> tuple[str, list[Part]]:
        parts: list[Part] = []
        for i, seg in enumerate(segments):
            if i:
                parts.append(Part("sep", SEP))
            if isinstance(seg, Echo):
                if not 0 <= seg.turn < len(s.replies):
                    raise Refused("unknown_turn")
                parts.append(Part("echo", s.replies[seg.turn], seg=i))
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
        if t.name == "id" and s >= 1:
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
        for e in self.led.scan(1, None, "AccountOpened"):
            if e["payload"]["account_id"] in refs:
                refs.add(e["payload"]["holder_party_id"])
        out = set()
        for e in self.led.scan(1, None):
            p = e.get("payload")
            if not p:
                continue
            spec, _ = self.led.cat.spec(e["type"])
            if not refs & {v for v in p.values() if isinstance(v, str)}:
                continue
            out |= {v for k, v in p.items() if isinstance(v, str) and k in spec.fields and spec.fields[k].s == 2}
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
