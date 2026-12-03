"""The ledger and its write layer (part 1, sections 1, 2, 4 and 5).

Implemented here: envelope, batches, recorded_at (1.W2), schema (1.W1), writer kind (1.W3),
provenance (1.W4), no up-classing (1.W5), confidence source (1.W6), labels (1.W7), compartments
(1.W8), releases out of a compartment (1.W9), destroyed keys (1.W10), one start per transfer
(1.W15), idempotent writes, stale_case, as_of, hash chain with ledger_kind in the genesis (8.D1),
encryption per compartment and reader filtering, case states (1.W12, with the state machine of part 4)
and the rule lines of the case lifecycle events (1.W11).

Not yet: registry as-of lookups, the other per-event `rules` (1.W11), policy pinning (1.W13),
posting checks (1.W14), existence of world entities named by other families.
"""

from __future__ import annotations

import base64
import contextlib
import json
import os
import sqlite3
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from pathlib import Path

from .canon import canonical, content_hash, fmt_time, hmac_hex, parse_time, sha256_hex
from .catalog import Catalog, EventSpec, FieldSpec, T, load_catalog
from .compart import SAMPLE_EVENT, as_objects, case_of, defines, gates, own_comp, walk_refs
from .keys import KEY_LEN, NONCE_LEN, KeyGone, KeyStore, seal, unseal
from .lifecycle import GOVERNED, CaseLife, LifeError, fold, open_life
from .validate import SchemaError, check_value

BATCH_MAX = 200
SAYS = frozenset({"DispositionRecorded", "ActionApproved", "ActionRejected"})       # 9.D3
CLOCK_SKEW_US = 5_000_000
K_SOURCES, K_SOURCES_LOOSER = 5, 10   # policy.k_sources; moves to the policy set in part 5
AGENT_OWN_EVENTS = {"AgentStepRecorded", "ActionRequested", "CaseOpened", "CaseScopeChanged"}
TRANSFER_STARTS = {"TransferInitiated", "InboundTransferReceived"}
LEDGER_KINDS = ("synthetic", "real")
LOCAL_REF_PREFIX = "@"  # "@3" = the event at index 3 of the same batch (in-batch references, part 1 section 2)
# 1.Q17: items in no case yet -> role, purpose, event that raised it, event that decides it
DUTY = {"alert": ("triage", "triage", "AlertRaised", "AlertTriaged"),
        "request": ("approver", "approve_request", "InvestigationRequested", "InvestigationDecided"),
        "report": ("approver", "approve_request", "VictimReportReceived", "InvestigationDecided")}
# what a person on duty sees of it; subject_refs are shown as pseudonyms
DUTY_SHOW = {"AlertRaised": ("alert_id", "detector_id", "detector_version", "detector_kind", "typology_id", "score", "reason_codes"),
             "InvestigationRequested": ("request_id", "basis_kind"),
             "VictimReportReceived": ("report_id", "complaint_kind", "claimed_amount", "intake_method")}
EVENT_REF = T("prim", name="event_ref")

# Correction fields: part 1 says a <Name>Corrected carries the original payload plus these two.
CORRECTION_FIELDS = {
    "corrects_id": FieldSpec("corrects_id", EVENT_REF, True, 0, 0, "system"),
    "correction_reason": FieldSpec("correction_reason", T("prim", name="code"), True, 0, 0, "system"),
}

_B32 = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


class WriteRejected(Exception):
    """A whole batch is refused (part 1 section 4). `code` is the rule, e.g. 'W1' or 'stale_case'."""

    def __init__(self, code: str, detail: str, index: int | None = None):
        super().__init__(f"[{code}] #{index}: {detail}" if index is not None else f"[{code}] {detail}")
        self.code, self.detail, self.index = code, detail, index


@dataclass(frozen=True)
class Identity:
    """Authenticated sender. actor.kind/id and source come from here, never from the payload."""
    kind: str
    id: str
    system: str
    channel: str = "api"


@dataclass(frozen=True)
class Reader:
    """Authenticated reader. For an agent, case_id is the case its session is bound to."""
    kind: str                                   # human | agent | validator | coordinator
    id: str
    roles: frozenset[str] = frozenset()         # human: investigator, audit, or anything else (customer care)
    s_max: int = 0
    case_id: str | None = None
    sealed: bool = False                        # an agent running a sealed case
    duty: frozenset[str] = frozenset()          # items the coordinator handed to this person: "alert:x", "request:x", "report:x"


class SimClock:
    """Clock input of the write layer. Synthetic tenants use a simulated clock (part 1 section 2)."""

    def __init__(self, start: str | int):
        self.t = parse_time(start) if isinstance(start, str) else start

    def now_us(self) -> int:
        return self.t

    def advance(self, seconds: float = 0, us: int = 0) -> None:
        self.t += int(seconds * 1_000_000) + us


@dataclass
class Submission:
    type: str
    payload: dict
    occurred_at: str
    assertion: str
    schema_version: int = 1
    confidence: str | None = None
    derived_from: list[str] = field(default_factory=list)
    correlation_id: str | None = None
    causation_id: str | None = None
    release_sources: list[str] = field(default_factory=list)  # source cases of an aggregate or history_count release


MODEL_CALL_FIELDS = ("tokens_in", "tokens_out", "prompt_hmac")


def model_call_problem(p: dict) -> str:
    """The rule lines of AgentStepRecorded (part 4, 8.L4): a model_call carries its tokens and the HMAC of its prompt,
    and no other step does; gate_seq only on a model_call; a failed call produced nothing."""
    if p["tool"] == "model_call":
        missing = [f for f in MODEL_CALL_FIELDS if p.get(f) is None]
        if missing:
            return f"a model_call carries {', '.join(missing)}"
        if p["status"] == "error" and p["tokens_out"] != 0:
            return "a failed model_call has tokens_out = 0"
        return ""
    extra = [f for f in (*MODEL_CALL_FIELDS, "gate_seq") if p.get(f) is not None]
    return f"only a model_call carries {', '.join(extra)}" if extra else ""


def _ulid(ms: int, rand: bytes) -> str:
    n = (ms << 80) | int.from_bytes(rand[:10], "big")
    return "".join(_B32[(n >> (5 * i)) & 31] for i in range(25, -1, -1))


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


class Ledger:
    def __init__(self, path: str | Path, *, institution_id: str, ledger_kind: str, clock,
                 catalog: Catalog | None = None, registry: dict[str, set[str]] | None = None,
                 key_path: str | Path | None = None, seed: bytes | None = None,
                 gates: dict[str, Callable[[dict, Identity, Ledger], list[str]]] | None = None):
        """seed makes keys and nonces repeatable (10.T2: same seed, same bytes). Synthetic ledgers only.
        gates: extra write checks by event type, e.g. the pack load checks for TypologyPublished (6.G1–G9)."""
        if ledger_kind not in LEDGER_KINDS:
            raise ValueError("ledger_kind must be synthetic or real")
        if seed is not None and ledger_kind != "synthetic":
            raise ValueError("a seed is only allowed on a synthetic ledger")
        self.cat = catalog or load_catalog()
        self.clock = clock
        self.registry = registry or {}
        self.seed = seed
        self.gates = dict(gates or {})
        self.on_destroy: list[Callable[[str], None]] = []  # projections purge their decrypted copies here
        self._lives: dict[str, tuple[int, str, CaseLife]] = {}  # case -> last offset folded, its id, the life
        # one writer at a time is the caller's job (the API holds a lock per ledger); the thread may change
        self.db = sqlite3.connect(str(path), isolation_level=None, check_same_thread=False)
        self._grouped = False
        self.db.execute("PRAGMA secure_delete=ON")
        if key_path is None:
            key_path = ":memory:" if str(path) == ":memory:" else f"{path}.keys"
        genesis = {"catalog_version": self.cat.version, "institution_id": institution_id, "ledger_kind": ledger_kind}
        self.keys = KeyStore(self.db, str(key_path))
        for stmt in (
            "CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT NOT NULL)",
            """CREATE TABLE IF NOT EXISTS events(
              ledger_offset INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, type TEXT NOT NULL,
              recorded_at INTEGER NOT NULL, nat_key TEXT UNIQUE, content_key TEXT NOT NULL, pull TEXT NOT NULL,
              header TEXT NOT NULL, content TEXT NOT NULL, hash TEXT NOT NULL)""",
            "CREATE INDEX IF NOT EXISTS ev_time ON events(recorded_at)",
            "CREATE INDEX IF NOT EXISTS ev_type ON events(type, ledger_offset)",   # scan by type: governance is rare
            "CREATE TABLE IF NOT EXISTS uniq(kind TEXT, value TEXT, ledger_offset INTEGER, PRIMARY KEY(kind, value))",
            "CREATE TABLE IF NOT EXISTS batches(k TEXT PRIMARY KEY, offsets TEXT NOT NULL)",
            # which case an event belongs to (stale_case, case state); which entity it names; who adopted what
            "CREATE TABLE IF NOT EXISTS ev_case(case_id TEXT, ledger_offset INTEGER, PRIMARY KEY(case_id, ledger_offset))",
            "CREATE TABLE IF NOT EXISTS ev_ent(idh TEXT, ledger_offset INTEGER, PRIMARY KEY(idh, ledger_offset))",
            "CREATE TABLE IF NOT EXISTS ent(kind TEXT, idh TEXT, comps TEXT NOT NULL, PRIMARY KEY(kind, idh))",
            "CREATE TABLE IF NOT EXISTS adopted(comp TEXT, case_id TEXT, PRIMARY KEY(comp, case_id))",
            "CREATE TABLE IF NOT EXISTS relmap(code TEXT PRIMARY KEY, blob BLOB NOT NULL)",
            "CREATE TABLE IF NOT EXISTS relused(target TEXT, source TEXT, PRIMARY KEY(target, source))",
            "CREATE TABLE IF NOT EXISTS oplog(at INTEGER, rule TEXT, sender TEXT, batch_hash TEXT)",
        ):
            self.db.execute(stmt)
        self._begin()
        try:
            self.secret = self.keys.secret("index", seed)
            stored = self._meta("genesis")
            if stored is None:
                self._set_meta("genesis", canonical(genesis).decode())
                self._set_meta("answered_max", "0")
            self.db.execute("COMMIT")
        except Exception:
            self.db.execute("ROLLBACK")
            raise
        if stored is not None and stored != canonical(genesis).decode():
            self.db.close()
            raise ValueError("ledger opened with a different institution, kind or catalogue")
        self.institution_id = institution_id
        self.ledger_kind = ledger_kind
        self.h0 = content_hash(genesis)

    # ---------- meta ----------

    def _begin(self) -> None:
        self.db.execute("BEGIN IMMEDIATE")  # takes the write lock before anything is checked

    @contextlib.contextmanager
    def _txn(self):
        """One unit of writing: its own transaction, or a savepoint when inside group()."""
        if self._grouped:
            self.db.execute("SAVEPOINT unit")
            try:
                yield
            except BaseException:
                self.db.execute("ROLLBACK TO unit")
                self.db.execute("RELEASE unit")
                raise
            self.db.execute("RELEASE unit")
            return
        self._begin()
        try:
            yield
        except BaseException:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            raise
        self.db.execute("COMMIT")

    @contextlib.contextmanager
    def group(self):
        """Many appends under one commit, for loading in bulk. Each append is still all or nothing (a savepoint),
        is checked against the ones before it, and gets its own recorded_at; what changes is when they reach the
        disk: together, when the group ends. An exception out of the group keeps every append that returned and
        goes on up; only a crash loses the group. The ledger and the key file stay one transaction (a rollback
        journal, not WAL, which would split them). Saves one disk sync per batch."""
        if self._grouped:
            yield
            return
        self._begin()
        self._grouped = True
        try:
            yield
        finally:
            self._grouped = False
            if self.db.in_transaction:
                self.db.execute("COMMIT")

    def _meta(self, k: str) -> str | None:
        r = self.db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return r[0] if r else None

    def _set_meta(self, k: str, v: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO meta(k, v) VALUES(?, ?)", (k, v))

    def _mac(self, s: str) -> str:
        """Keyed hash for index columns, so they do not keep sealed values in clear."""
        return hmac_hex(self.secret, s.encode())

    def _rand(self, label: str, n: int) -> bytes:
        if self.seed is None:
            return os.urandom(n)
        out = b""
        while len(out) < n:
            out += bytes.fromhex(hmac_hex(self.seed, f"{label}|{len(out)}".encode()))
        return out[:n]

    # ---------- reads by the core ----------

    def head(self) -> dict:
        r = self.db.execute("SELECT ledger_offset, hash, recorded_at FROM events ORDER BY ledger_offset DESC LIMIT 1").fetchone()
        if not r:
            return {"ledger_offset": 0, "hash": self.h0, "recorded_at": None}
        return {"ledger_offset": r[0], "hash": r[1], "recorded_at": fmt_time(r[2])}

    def as_of(self, t: str | int) -> int:
        """Largest offset with recorded_at <= t. Answers only for t not in the future, and after
        answering no later batch gets recorded_at <= t (part 1 section 2)."""
        tu = parse_time(t) if isinstance(t, str) else t
        if tu > self.clock.now_us():
            raise ValueError("as_of: time is after the sealed mark (the write clock)")
        with self._txn():
            if tu > int(self._meta("answered_max")):
                self._set_meta("answered_max", str(tu))
            r = self.db.execute("SELECT MAX(ledger_offset) FROM events WHERE recorded_at <= ?", (tu,)).fetchone()
        return r[0] or 0

    def scan(self, start: int = 1, end: int | None = None, type_: str | Collection[str] | None = None) -> list[dict]:
        """Every event in [start, end] with what can still be decrypted, of one type or of several. For the core
        only; people and agents go through read()."""
        q, args = "SELECT header, content FROM events WHERE ledger_offset >= ?", [start]
        if end is not None:
            q += " AND ledger_offset <= ?"
            args.append(end)
        if type_ is not None:
            types = [type_] if isinstance(type_, str) else sorted(type_)
            q += f" AND type IN ({','.join('?' * len(types))})"
            args += types
        return [self._open(h, c, lambda comp: True)[0] for h, c in self.db.execute(q + " ORDER BY ledger_offset", args).fetchall()]

    def get(self, event_id: str) -> dict | None:
        r = self.db.execute("SELECT ledger_offset FROM events WHERE id=?", (event_id,)).fetchone()
        return self.scan(r[0], r[0])[0] if r else None

    def verify_chain(self) -> bool:
        h = self.h0
        for header, content, stored in self.db.execute("SELECT header, content, hash FROM events ORDER BY ledger_offset"):
            h = sha256_hex(bytes.fromhex(h), header.encode(), content.encode())
            if h != stored:
                return False
        g = self._meta("genesis")
        return g is not None and sha256_hex(g.encode()) == self.h0

    def _open(self, header: str, content: str, allow: Callable[[str], object]) -> tuple[dict, set[str]]:
        """Decrypt what `allow` opens. Returns the event and the compartments it was opened through.
        An event that stays closed has no payload and `locked`."""
        ev = json.loads(header)
        c = json.loads(content)
        if not ev["compartment"]:
            ev["payload"] = c
            return ev, set()
        used: set[str] = set()

        def dec(part: dict, tag: str):
            for comp, wrapped in part["w"].items():
                if not allow(comp):
                    continue
                try:
                    dek = unseal(self.keys.get(comp), base64.b64decode(wrapped), f"{header}|{comp}".encode())
                except KeyGone:
                    continue
                used.add(comp)
                return json.loads(unseal(dek, base64.b64decode(part["ct"]), f"{header}|{tag}".encode()))
            return None

        body = dec(c, "base")
        if body is None:
            ev["locked"] = True
            return ev, set()
        items = [dec(p, f"el{i}") for i, p in enumerate(c.get("el", []))]

        def fill(v):
            if isinstance(v, dict) and set(v) == {"$el"}:
                x = items[v["$el"]]
                return {"hidden": True} if x is None else x["v"]
            return v

        for k, v in body["payload"].items():
            body["payload"][k] = [fill(x) for x in v] if isinstance(v, list) else fill(v)
        body["derived_from"] = [fill(x) for x in body["derived_from"]]
        ev["actor"] = {"kind": ev["actor"]["kind"], "id": body.pop("actor_id")}
        ev.update(body)
        return ev, used

    # ---------- reads by people and agents (section 5.2) ----------

    def life(self, case_id: str) -> CaseLife | None:
        """The case as folded from its own events (part 4). The fold is kept and only the events after it are
        applied next time; it is dropped when the event it ended on is no longer there (a batch rolled back) and
        when a key is destroyed (events become unreadable). The caller gets its own copy."""
        start, life = 0, None
        hit = self._lives.get(case_id)
        if hit is not None:
            last, last_id, kept = hit
            row = self.db.execute("SELECT id FROM events WHERE ledger_offset=?", (last,)).fetchone()
            if row is not None and row[0] == last_id:
                start, life = last, kept.clone()
            else:
                del self._lives[case_id]
        q = ",".join("?" * len(GOVERNED))
        events, last = [], None
        for off, h, c in self.db.execute(
                "SELECT e.ledger_offset, e.header, e.content FROM events e JOIN ev_case k ON k.ledger_offset = e.ledger_offset"
                f" WHERE k.case_id=? AND e.type IN ({q}) AND e.ledger_offset > ? ORDER BY e.ledger_offset",
                (case_id, *sorted(GOVERNED), start)).fetchall():
            last = off
            ev, _ = self._open(h, c, lambda comp: True)
            if not ev.get("locked"):
                events.append({**ev, "actor": ev["actor"].get("id", "")})
        life = fold(case_id, events, life)
        if life is not None and last is not None:
            self._lives[case_id] = (last, self._id_at(last), life.clone())
        return life

    def case_head(self, case_id: str) -> int:
        """The offset a writer to this case must name as expected (stale_case); RecordAccessed does not count (1.Q16)."""
        return self.db.execute("SELECT MAX(k.ledger_offset) FROM ev_case k JOIN events e ON e.ledger_offset=k.ledger_offset"
                               " WHERE k.case_id=? AND e.type != 'RecordAccessed'", (case_id,)).fetchone()[0] or 0

    def case_events(self, case_id: str, start: int = 1) -> list[dict]:
        """Every event of a case from `start`, opened, for the core (coordinator, validator). Locked ones are left out."""
        out = []
        for h, c in self.db.execute(
                "SELECT e.header, e.content FROM events e JOIN ev_case k ON k.ledger_offset = e.ledger_offset"
                " WHERE k.case_id=? AND e.ledger_offset >= ? ORDER BY e.ledger_offset", (case_id, start)).fetchall():
            ev, _ = self._open(h, c, lambda comp: True)
            if not ev.get("locked"):
                out.append(ev)
        return out

    def case_state(self, case_id: str) -> dict | None:
        """status, read_mode, assignees and closed of a case."""
        life = self.life(case_id)
        if life is None:
            return None
        return {"status": life.status, "read_mode": life.read_mode, "assignees": set(life.assignees), "closed": life.closed}

    def _case_open_to(self, reader: Reader, case_id: str, purpose: str) -> bool:
        if reader.kind == "coordinator" or reader.kind == "validator":
            return True
        st = self.case_state(case_id)
        if st is None:
            return False
        if reader.kind == "agent":
            return reader.case_id == case_id and not st["closed"] and (st["read_mode"] == "open" or reader.sealed)
        if reader.kind != "human" or st["read_mode"] == "sealed":
            return False
        if st["closed"]:
            return purpose == "audit" and "audit" in reader.roles
        # a person reads a case only while it waits for people (part 4 section 2.6)
        return ("investigator" in reader.roles and reader.id in st["assignees"]
                and st["status"] in ("under_review", "monitoring"))

    def read(self, reader: Reader, start: int = 1, end: int | None = None, purpose: str = "review") -> list[dict]:
        """Events in [start, end] as this reader may see them. For a person, RecordAccessed is written
        before anything is returned; if it cannot be written the call raises and returns nothing."""
        q, args = "SELECT header, content FROM events WHERE ledger_offset >= ?", [start]
        if end is not None:
            q += " AND ledger_offset <= ?"
            args.append(end)
        rows = self.db.execute(q + " ORDER BY ledger_offset", args).fetchall()
        memo: dict[str, str | None] = {}

        def via(comp: str) -> str | None:
            """The case through which this reader opens the compartment, or None."""
            if comp not in memo:
                kind, cid = comp.split(":", 1)
                cases = [cid] if kind == "case" else [
                    r[0] for r in self.db.execute("SELECT case_id FROM adopted WHERE comp=? ORDER BY case_id", (comp,)).fetchall()]
                if kind != "case" and reader.kind in ("coordinator", "validator"):
                    memo[comp] = "*"
                else:
                    memo[comp] = next((x for x in cases if self._case_open_to(reader, x, purpose)), None)
            return memo[comp]

        out, seen = [], {}
        for h, c in rows:
            head = json.loads(h)
            spec, is_corr = self.cat.spec(head["type"])
            if not self._role_may_read(spec, reader):
                continue
            if head["compartment"] and reader.kind == "human" and not reader.roles & {"investigator", "audit"}:
                continue  # 1.T24: not even a header, so nothing hints at an investigation
            ev, used = self._open(h, c, via)
            if ev.get("locked"):
                for k in ("compartment", "release"):  # would name the cases an alert or report belongs to
                    ev.pop(k)
                out.append(ev)
                continue
            for comp in used:
                if via(comp):
                    seen.setdefault(via(comp), []).append(ev["id"])
            fields = {**spec.fields, **CORRECTION_FIELDS} if is_corr else spec.fields
            masked = sorted(k for k in ev["payload"] if fields[k].s > reader.s_max)
            for k in masked:
                del ev["payload"][k]
            if masked:
                ev["masked"] = masked
            out.append(ev)
        if reader.kind == "human" and seen:
            now = fmt_time(self.clock.now_us())
            subs = [Submission("RecordAccessed", {"case_id": case, "reader": reader.id, "refs": sorted(set(ids)), "purpose": purpose},
                               now, "observed") for case, ids in sorted(seen.items())]
            for k in range(0, len(subs), BATCH_MAX):
                self._append_txn(subs[k:k + BATCH_MAX], Identity("system", "core", "core"), {}, internal=True)
        return out

    def read_duty(self, reader: Reader, comp: str) -> dict | None:
        """One item of the reader's own queue that no case holds yet (1.Q17). None when not allowed."""
        kind, item = comp.split(":", 1)
        if reader.kind != "human" or kind not in DUTY or comp not in reader.duty:
            return None
        role, purpose, type_, decision = DUTY[kind]
        if role not in reader.roles:
            return None
        if self.db.execute("SELECT 1 FROM adopted WHERE comp=?", (comp,)).fetchone():
            return None
        ev = None
        for t, h, c in self.db.execute(
                "SELECT e.type, e.header, e.content FROM events e JOIN ev_ent k ON k.ledger_offset=e.ledger_offset"
                " WHERE k.idh=? ORDER BY e.ledger_offset", (self._mac(item),)).fetchall():
            if t == decision:
                return None
            if t == type_:
                ev = self._open(h, c, lambda x: True)[0]
        if ev is None or ev.get("locked"):
            return None
        p = ev["payload"]
        if reader.id in (ev["actor"]["id"], p.get("requested_by"), p.get("attested_by")):
            return None
        sub = Submission("RecordAccessed", {"queue_ref": item, "reader": reader.id, "refs": [ev["id"]], "purpose": purpose},
                         fmt_time(self.clock.now_us()), "observed")
        self._append_txn([sub], Identity("system", "core", "core"), {}, internal=True)
        fields = self.cat.events[type_].fields
        shown = {k: p[k] for k in DUTY_SHOW[type_] if k in p and fields[k].s <= reader.s_max}
        if "subject_refs" in p:
            shown["subject_refs"] = [f"tg:{self._mac(f'{comp}|{x}')[:10]}" for x in p["subject_refs"]]
        return {"id": ev["id"], "type": type_, "occurred_at": ev["occurred_at"], "payload": shown}

    @staticmethod
    def _role_may_read(spec: EventSpec, reader: Reader) -> bool:
        if not spec.read_role:
            return True
        if reader.kind == "coordinator":
            return True
        return "coordinator_and_audit" in spec.read_role and "audit" in reader.roles

    # ---------- write ----------

    def append(self, batch: list[Submission], sender: Identity, expected: dict[str, int] | None = None) -> list[dict]:
        try:
            return self._append_txn(batch, sender, expected or {})
        except WriteRejected as e:
            # operations log (not the ledger): rule, sender, keyed hash of the batch
            self.db.execute("INSERT INTO oplog(at, rule, sender, batch_hash) VALUES(?,?,?,?)",
                            (self.clock.now_us(), e.code, f"{sender.kind}/{sender.id}/{sender.system}", self._mac(repr(batch))))
            raise

    def _append_txn(self, batch: list[Submission], sender: Identity, expected: dict[str, int], internal: bool = False) -> list[dict]:
        if not 1 <= len(batch) <= BATCH_MAX:
            raise WriteRejected("W1", f"batch size must be 1..{BATCH_MAX}")
        with self._txn():
            return self._append(batch, sender, expected, internal)

    def _append(self, batch: list[Submission], sender: Identity, expected: dict[str, int], internal: bool) -> list[dict]:
        prepared = [self._check_one(i, s, sender, batch) for i, s in enumerate(batch)]
        self._set_keys(prepared, sender)

        # The very same batch again: return what was written. Covers events keyed by ledger_offset,
        # which have no natural key to recognise a resend by.
        bkey = None
        if not internal:
            who = [sender.kind, sender.id, sender.system, sender.channel]
            bkey = self._mac(canonical({"who": who, "expected": expected, "events": [p["content_key"] for p in prepared]}).decode())
            r = self.db.execute("SELECT offsets FROM batches WHERE k=?", (bkey,)).fetchone()
            if r:
                return [{"id": self._id_at(o), "ledger_offset": o, "duplicate": True} for o in json.loads(r[0])]

        # idempotency: same natural key + same content -> old id; different content -> conflict
        results: list[dict | None] = [None] * len(batch)
        seen_in_batch: dict[str, int] = {}
        for i, p in enumerate(prepared):
            if p["nat_key"] is None:
                continue
            if p["nat_key"] in seen_in_batch:
                j = seen_in_batch[p["nat_key"]]
                if prepared[j]["content_key"] != p["content_key"]:
                    raise WriteRejected("conflict", "two events with the same key in one batch", i)
                p["dup_of_local"] = j
                continue
            seen_in_batch[p["nat_key"]] = i
            r = self.db.execute("SELECT id, ledger_offset, content_key FROM events WHERE nat_key=?", (p["nat_key"],)).fetchone()
            if r:
                if r[2] != p["content_key"]:
                    raise WriteRejected("conflict", "same key, different content; use a Corrected event", i)
                results[i] = {"id": r[0], "ledger_offset": r[1], "duplicate": True}

        # rules that depend on the state of the ledger apply to new events only, after idempotency
        new = [i for i, p in enumerate(prepared) if results[i] is None and "dup_of_local" not in p]
        if new:
            self._check_transfer_starts(prepared, new)
            self._compartments(prepared, new, results)
            self._check_life(prepared, new)
            if not internal:
                self._check_stale(prepared, new, expected)
            self._write(prepared, new, results)
        for i, p in enumerate(prepared):
            if "dup_of_local" in p:
                results[i] = dict(results[p["dup_of_local"]], duplicate=True)
        if bkey is not None and new:
            self.db.execute("INSERT INTO batches(k, offsets) VALUES(?,?)", (bkey, json.dumps([r["ledger_offset"] for r in results])))
        return results  # type: ignore[return-value]

    def _id_at(self, off: int) -> str:
        return self.db.execute("SELECT id FROM events WHERE ledger_offset=?", (off,)).fetchone()[0]

    def _check_one(self, i: int, s: Submission, who: Identity, batch: list[Submission]) -> dict:
        try:
            spec, is_corr = self.cat.spec(s.type)
        except KeyError:
            raise WriteRejected("W1", f"unknown type {s.type}", i) from None
        if s.schema_version != self.cat.version:
            raise WriteRejected("W1", f"schema_version {s.schema_version} is not in force", i)
        fields = dict(spec.fields)
        if is_corr:
            fields.update(CORRECTION_FIELDS)
        p = s.payload
        if not isinstance(p, dict):
            raise WriteRejected("W1", "payload must be an object", i)
        extra = set(p) - set(fields)
        if extra:
            raise WriteRejected("W1", f"unknown fields {sorted(extra)}", i)
        for f in fields.values():
            v = p.get(f.name)
            if v is None:
                if f.required:
                    raise WriteRejected("W1", f"missing required field {f.name}", i)
                continue
            try:
                check_value(f.type, v, f.name, self.registry)
            except SchemaError as e:
                raise WriteRejected("W1", str(e), i) from None
        try:
            parse_time(s.occurred_at)
        except (ValueError, TypeError) as e:
            raise WriteRejected("W1", f"occurred_at: {e}", i) from None

        # 1.W3 writer kind
        if who.kind not in spec.by:
            raise WriteRejected("W3", f"actor kind {who.kind} may not write {s.type}", i)
        # assertion must be one the catalogue allows
        if s.assertion not in spec.assertions:
            raise WriteRejected("W5", f"assertion {s.assertion} not allowed for {s.type}", i)
        # 1.W5 no up-classing
        if who.kind == "agent" and s.assertion != "inferred" and spec.name not in AGENT_OWN_EVENTS:
            raise WriteRejected("W5", "an agent may only write inferred facts", i)
        if s.assertion == "attested" and who.kind not in ("human", "system"):
            raise WriteRejected("W5", "attested is for humans (or system where the catalogue allows)", i)
        # 1.W4 provenance
        if s.assertion == "inferred" and not s.derived_from:
            raise WriteRejected("W4", "inferred requires derived_from", i)
        for ref in s.derived_from:
            self._check_ref_exists(ref, i, batch, "W4")
        if s.causation_id:
            self._check_ref_exists(s.causation_id, i, batch, "W1")
        if is_corr:
            orig = self.get(p["corrects_id"])
            if orig is None or orig["type"] != spec.name:
                raise WriteRejected("W1", "corrects_id must point to an original of the same type", i)
            if orig.get("locked"):
                raise WriteRejected("W10", "the original is in a compartment whose key is destroyed", i)
            if orig["source"]["system"] != who.system:
                raise WriteRejected("W3", "only the original source system may correct", i)
            d = defines(spec, p)
            if d and d != defines(spec, orig["payload"]):
                raise WriteRejected("W1", "a correction cannot rename the entity its original defines", i)
            before = orig.get("payload")
            ident = [k for k in spec.key if k != "occurred_at"]
            moved = [k for k in ident if before is not None and p.get(k) != before.get(k)] if len(ident) == 1 else []
            if moved:   # 1.Q18: one identifying key field stays; a relation (two or more) may move one end
                raise WriteRejected("W1", f"a correction keeps the key of its original: {', '.join(moved)}", i)
        if spec.name == "RecordAccessed":      # its rule line in the catalogue (1.W11)
            on_queue = p["purpose"] in ("triage", "approve_request")
            if (p.get("case_id") is None) == (p.get("queue_ref") is None) or on_queue != (p.get("queue_ref") is not None):
                raise WriteRejected("W11", "RecordAccessed names a case, or a queue item when triaging or approving a request", i)
            if p.get("reason_code") is not None and (p["purpose"] != "review" or len(p["refs"]) != 1):
                raise WriteRejected("W11", "a reason code goes with naming one counterparty on a case (7 section 4.2)", i)
            if p.get("approved_by") is not None and not self._approves_reveal(p, s, batch):
                raise WriteRejected("W11", "a second person approves one reveal request of the reader (7 section 6)", i)
        if spec.name == "RevealRequested" and p["requested_by"] != who.id:
            raise WriteRejected("W11", "a person requests a reveal for themselves", i)
        if spec.name == "CaseOpened" and not is_corr:
            if p["trigger_kind"] in ("data_revision", "inbound_trace"):
                raise WriteRejected("W11", f"the demo core does not open cases from {p['trigger_kind']}", i)
            if who.kind == "agent" and p["trigger_kind"] != "alert":
                raise WriteRejected("W11", "an agent opens cases from alerts only", i)
        if spec.name == "HypothesisProposed" and who.kind == "system" and (
                p["statement_template"] != "c1.top" or p.get("statement") is not None):
            raise WriteRejected("W11", "the system proposes only C1+'s top, as c1.top with no statement (4.5.3)", i)
        if spec.name == "AlertTriaged" and who.kind == "agent" and p["triage_outcome"] == "dismiss":
            raise WriteRejected("W11", "an agent may not dismiss an alert (6.Q14)", i)
        if spec.name == "AgentStepRecorded":
            bad = model_call_problem(p)
            if bad:
                raise WriteRejected("W11", bad, i)
        gate = None if is_corr else self.gates.get(spec.name)
        if gate is not None:
            bad = gate(p, who, self)
            if bad:
                raise WriteRejected("G", "; ".join(bad), i)
        # 1.W6 confidence source
        conf = self._confidence(spec, s, i)
        # correlation_id = case_id when the event has one
        corr = s.correlation_id
        cid = p.get("case_id")
        if cid is not None:
            if corr is not None and corr != cid:
                raise WriteRejected("W1", "correlation_id must equal case_id", i)
            corr = cid
        # 1.W7 labels from the catalogue, never from the sender
        present = [f for f in fields.values() if p.get(f.name) is not None]
        return {
            "sub": s, "spec": spec, "fields": fields, "is_corr": is_corr, "who": who, "confidence": conf, "corr": corr,
            "sens": max((f.s for f in present), default=0), "tier": max((f.t for f in present), default=0),
        }

    def _set_keys(self, prepared: list[dict], who: Identity) -> None:
        """Natural and content keys. References are written as the natural key of their target, so
        "@1" in the first send and "@1" or the real id in a resend compare equal."""
        def vals(p: dict) -> list:
            s = p["sub"]
            return [{"occurred_at": s.occurred_at, "actor": who.id}.get(k, s.payload.get(k)) for k in p["spec"].key]

        for p in prepared:
            # an event keyed by its own ledger_offset has no natural key
            p["nat_key"] = None if p["is_corr"] or "ledger_offset" in p["spec"].key else self._mac(
                f"{p['sub'].type}|{canonical(vals(p)).decode()}")

        def norm(ref: str | None) -> str | None:
            if ref is None:
                return None
            if ref.startswith(LOCAL_REF_PREFIX):
                return prepared[int(ref[1:])]["nat_key"] or ref
            r = self.db.execute("SELECT nat_key FROM events WHERE id=?", (ref,)).fetchone()
            return (r and r[0]) or ref

        for p in prepared:
            s = p["sub"]
            body = {"type": s.type, "payload": s.payload, "occurred_at": s.occurred_at, "assertion": s.assertion,
                    "source": {"system": who.system, "channel": who.channel}, "actor": [who.kind, who.id],
                    "confidence": p["confidence"], "derived_from": [norm(r) for r in s.derived_from],
                    "causation_id": norm(s.causation_id), "release_sources": sorted(s.release_sources)}
            p["content_key"] = self._mac(canonical(body).decode())
            if p["is_corr"]:
                p["nat_key"] = self._mac(f"{s.type}|{s.payload['corrects_id']}|{p['content_key']}")

    def _check_ref_exists(self, ref: str, i: int, batch: list, code: str) -> None:
        if ref.startswith(LOCAL_REF_PREFIX):
            j = ref[1:]
            if not j.isdigit() or int(j) >= len(batch) or int(j) == i:
                raise WriteRejected(code, f"bad in-batch reference {ref}", i)
            return
        if not self.db.execute("SELECT 1 FROM events WHERE id=?", (ref,)).fetchone():
            raise WriteRejected(code, f"reference {ref} is not in the ledger or the batch", i)

    def _confidence(self, spec: EventSpec, s: Submission, i: int) -> str | None:
        src = spec.conf
        if src in (None, "none") or s.assertion != "inferred":
            if s.confidence is not None:
                raise WriteRejected("W6", f"{spec.name} must not carry confidence", i)
            return None
        if src == "detector":
            v = s.payload.get("score")
        elif src == "matcher":
            v = s.payload.get("match_confidence", s.payload.get("confidence"))
        else:  # resolver, g: set by that service; g only when the top hypothesis is a suspicious typology
            v = s.confidence
            if v is None:
                if src == "resolver":
                    raise WriteRejected("W6", "resolver confidence missing", i)
                return None
        if s.confidence is not None and s.confidence != v:
            raise WriteRejected("W6", f"confidence must come from {src}", i)
        try:
            check_value(T("prim", name="ratio"), v, "confidence", None)
        except SchemaError as e:
            raise WriteRejected("W6", str(e), i) from None
        return v

    def _check_transfer_starts(self, prepared: list[dict], new: list[int]) -> None:
        """1.W15: one start event per transfer."""
        taken: set[str] = set()
        for i in new:
            p = prepared[i]
            p["uniq"] = None
            if p["spec"].name not in TRANSFER_STARTS or p["is_corr"]:
                continue
            t = p["sub"].payload["transfer_id"]
            if t in taken or self.db.execute("SELECT 1 FROM uniq WHERE kind='transfer_start' AND value=?", (t,)).fetchone():
                raise WriteRejected("W15", f"transfer {t} already has a start event", i)
            taken.add(t)
            p["uniq"] = ("transfer_start", t)

    def _check_stale(self, prepared: list[dict], new: list[int], expected: dict[str, int]) -> None:
        cases = {c for i in new
                 if prepared[i]["spec"].family in ("control", "derived", "audit") and prepared[i]["spec"].name != "RecordAccessed"
                 for c in prepared[i]["cases"]}
        for c in sorted(cases):
            last = self.case_head(c)
            if c not in expected:
                raise WriteRejected("stale_case", f"expected offset for case {c} is required")
            if last > expected[c]:
                raise WriteRejected("stale_case", f"case {c} has events after offset {expected[c]}")

    # ---------- case states (1.W12, part 4) ----------

    def _check_life(self, prepared: list[dict], new: list[int]) -> None:
        lives: dict[str, CaseLife | None] = {}
        for i in new:
            p = prepared[i]
            s, name = p["sub"], p["spec"].name
            if p["is_corr"] or name not in GOVERNED:
                continue
            at = parse_time(s.occurred_at)
            for c in sorted(p["cases"]):
                if name != "CaseOpened" and not self.keys.alive(f"case:{c}"):
                    continue                                   # 1.W10 refuses it in _write
                if c not in lives:
                    lives[c] = self.life(c)
                life = lives[c]
                try:
                    if name == "CaseOpened":
                        if life is not None:
                            raise LifeError("W12", f"case {c} is already open")
                        self._check_new_case(s.payload, lives, prepared)
                        lives[c] = open_life(s.payload, at)
                    elif life is None:
                        raise LifeError("W12", f"case {c} is not open")
                    else:
                        life.apply(name, {**s.payload, "_actor": p["who"].id}, at, 0)
                except LifeError as e:
                    raise WriteRejected(e.code, e.detail, i) from None
        said: dict[tuple[str, str], list[tuple[int, str, dict]]] = {}
        for i in new:
            p = prepared[i]
            if p["who"].kind == "human" and p["spec"].name in SAYS and not p["is_corr"]:
                for c in sorted(p["cases"]):
                    said.setdefault((c, p["who"].id), []).append((i, p["spec"].name, p["sub"].payload))
        for (c, _who), items in sorted(said.items()):
            life = lives.get(c)
            bad = life.contradiction([(t, pl) for _, t, pl in items]) if life is not None else None
            if bad:
                raise WriteRejected("W11", f"{bad} in one batch (9.D3)", items[0][0])

    def _check_new_case(self, p: dict, lives: dict, prepared: list[dict]) -> None:
        """4.Q11: one unclosed open case and one unclosed sealed case per cluster; LINKED_CASE goes one step."""
        cluster = p["subject_cluster_ref"].split("@", 1)[0]
        for h, c in self.db.execute("SELECT header, content FROM events WHERE type='CaseOpened'").fetchall():
            ev, _ = self._open(h, c, lambda comp: True)
            if ev.get("locked"):
                continue
            other = ev["payload"]["case_id"]
            if other not in lives:
                lives[other] = self.life(other)
            life = lives[other]
            if life is not None and not life.closed and life.cluster == cluster and life.read_mode == p["read_mode"]:
                raise LifeError("W12", f"cluster {cluster} already has an unclosed {p['read_mode']} case {other}")
        if p["trigger_kind"] != "linked_case":
            return
        if p["read_mode"] != "open":
            raise LifeError("W11", "linked_case opens no sealed case (part 7 section 2.3)")
        trig =self._event_in_batch_or_ledger(p["trigger_ref"], prepared)
        if trig is None or trig["type"] != "CasesLinked":
            raise LifeError("W11", "a linked_case trigger is a CasesLinked event")
        for side in ("case_a", "case_b"):
            src = trig["payload"][side]
            if src not in lives:
                lives[src] = self.life(src)
            if lives[src] is not None and lives[src].trigger_kind == "linked_case":
                raise LifeError("W12", f"{src} was itself opened by linked_case; LINKED_CASE goes one step only")

    def _approves_reveal(self, p: dict, s: Submission, batch: list[Submission]) -> bool:
        """RecordAccessed.approved_by (7 section 6): a reader who is not the approver, and a RevealRequested of that
        reader for the same case, counterparty and reason code among its sources."""
        if p["approved_by"] == p["reader"]:
            return False
        for ref in s.derived_from:
            if ref.startswith(LOCAL_REF_PREFIX):
                x = batch[int(ref[1:])]
                ev = {"type": x.type, "payload": x.payload}
            else:
                ev = self._event_in_batch_or_ledger(ref, [])
            q = (ev or {}).get("payload") or {}
            if (ev or {}).get("type") == "RevealRequested" and (q["case_id"], q["requested_by"], q["unit"],
                                                                 q["reason_code"]) ==                     (p.get("case_id"), p["reader"], p["refs"][0], p.get("reason_code")):
                return True
        return False

    def _event_in_batch_or_ledger(self, ref: str, prepared: list[dict]) -> dict | None:
        if ref.startswith(LOCAL_REF_PREFIX):
            s = prepared[int(ref[1:])]["sub"]
            return {"type": s.type, "payload": s.payload}
        r = self.db.execute("SELECT header, content FROM events WHERE id=?", (ref,)).fetchone()
        if r is None:
            return None
        ev, _ = self._open(r[0], r[1], lambda comp: True)
        return None if ev.get("locked") else ev

    # ---------- compartments (section 5.1) ----------

    def _compartments(self, prepared: list[dict], new: list[int], results: list) -> None:
        """Fill comps, pull, cases, entity rows and adoptions of every new event."""
        local: dict[str, list[int]] = {}
        for i in new:
            d = defines(prepared[i]["spec"], prepared[i]["sub"].payload)
            if d:
                local.setdefault(d[1], []).append(i)
        memo: dict[int, set[str]] = {}

        def pull_of_event(ref: str) -> set[str] | None:
            if ref.startswith(LOCAL_REF_PREFIX) and ref[1:].isdigit() and int(ref[1:]) < len(prepared):
                j = int(ref[1:])
                j = prepared[j].get("dup_of_local", j)
                if results[j] is None:
                    return pull(j)
                ref = results[j]["id"]
            r = self.db.execute("SELECT pull FROM events WHERE id=?", (ref,)).fetchone()
            return set(json.loads(r[0])) if r else None

        def entity(kind: str | None, eid: str) -> set[str] | None:
            for j in local.get(eid, []):
                d = defines(prepared[j]["spec"], prepared[j]["sub"].payload)
                if kind in (None, "union", d[0]):
                    return pull(j)
            q, args = "SELECT comps FROM ent WHERE idh=?", [self._mac(eid)]
            if kind not in (None, "union"):
                q += " AND kind=?"
                args.append(kind)
            rows = self.db.execute(q, args).fetchall()
            return set().union(*(json.loads(r[0]) for r in rows)) if rows else None

        def target(kind: str | None, rid: str, p: dict, i: int) -> set[str]:
            found = pull_of_event(rid) if kind == "event" else entity(kind, rid)
            if found is None and kind not in (None, "union", "event"):
                found = pull_of_event(rid)     # ref<AgentStepRecorded> may be given as an event id
            if found is None and kind is None:
                return pull_of_event(rid) or set()
            if found is None:
                if p["spec"].family == "world":
                    return set()               # late data: the projection keeps it pending
                raise WriteRejected("unknown_ref", f"{kind} {rid} is not in the ledger or the batch", i)
            return found

        def pull(j: int) -> set[str]:
            """What a reference to event j, or to the entity it defines, brings along (not transitive)."""
            p = prepared[j]
            own = own_comp(p["spec"], p["sub"].payload)
            if own:
                return {own}
            c = case_of(p["sub"].payload)
            if defines(p["spec"], p["sub"].payload) and c:
                return {f"case:{c}"}
            return comps(j)

        def comps(j: int) -> set[str]:
            if j in memo:
                return memo[j]
            memo[j] = set()                    # a reference cycle inside a batch adds nothing
            p = prepared[j]
            own = own_comp(p["spec"], p["sub"].payload)
            got = {own} if own else set()
            for f in p["fields"].values():
                for kind, rid in walk_refs(f.type, p["sub"].payload.get(f.name), self.cat.no_pull):
                    got |= target(kind, rid, p, j)
            for ref in p["sub"].derived_from + ([p["sub"].causation_id] if p["sub"].causation_id else []):
                got |= pull_of_event(ref) or set()
            memo[j] = got
            return got

        for i in new:
            p = prepared[i]
            s, spec = p["sub"], p["spec"]
            p["comps"] = comps(i)
            if spec.compart == "none" and p["comps"]:
                raise WriteRejected("W8", f"{spec.name} may not name anything that belongs to an investigation", i)
            p["pull"] = pull(i)
            p["el_comps"] = lambda t, v, p=p, i=i: set().union(
                set(), *(target(k, r, p, i) for k, r in walk_refs(t, v, self.cat.no_pull)))
            p["ev_comps"] = lambda ref: pull_of_event(ref) or set()
            c = case_of(s.payload)
            if spec.compart == "element" or not p["comps"]:
                p["cases"] = set()
            else:
                p["cases"] = {c} if c else {x[5:] for x in gates(p["comps"]) if x.startswith("case:")}
            p["ents"] = {rid for f in p["fields"].values() for kind, rid in walk_refs(
                f.type, s.payload.get(f.name), self.cat.no_pull) if kind and kind != "event"}
            d = defines(spec, s.payload)
            if d and not p["is_corr"]:
                old = self.db.execute("SELECT comps FROM ent WHERE kind=? AND idh=?", (d[0], self._mac(d[1]))).fetchone()
                if old and set(json.loads(old[0])) != p["pull"]:
                    raise WriteRejected("W8", f"{d[0]} {d[1]} already belongs to another compartment", i)

    def _adoptions(self, p: dict, i: int) -> list[str]:
        """Trigger compartments this event brings into its case (section 5.1, three events only)."""
        s, name = p["sub"], p["spec"].name
        if p["is_corr"]:
            return []                          # a correction of a control event is an annotation (1.Q3)
        pl = s.payload
        if name == "AlertTriaged":
            if pl["triage_outcome"] == "dismiss":
                return []
            if not pl.get("case_id"):
                raise WriteRejected("W11", "open_case and merge need a case_id", i)
            return [f"alert:{pl['alert_id']}"]
        if name not in ("CaseOpened", "CaseStatusChanged") or not pl.get("trigger_ref"):
            return []
        if pl.get("trigger_kind") == "sealed_escalation":
            return []                          # 1.Q6: the new case starts clean
        ev = self.get(pl["trigger_ref"])
        if ev is None:
            return []
        if ev.get("locked"):
            raise WriteRejected("W10", "the trigger's key is destroyed", i)
        if ev["type"] in ("AlertRaised", "VictimReportReceived", "InvestigationRequested"):
            return [own_comp(self.cat.events[ev["type"]], ev["payload"])]
        if ev["type"] == "InvestigationDecided":
            out: set[str] = set()
            for rid in ev["payload"]["decision_for"]:
                for (c,) in self.db.execute("SELECT comps FROM ent WHERE idh=? AND kind IN ('InvestigationRequest','VictimReport')",
                                            (self._mac(rid),)).fetchall():
                    out |= set(json.loads(c))
            return sorted(out)
        if ev["type"] == SAMPLE_EVENT:
            sid = ev["payload"]["sample_id"]
            subj = pl.get("subject_cluster_ref", "")
            mine = [f"sample:{sid}/{x['key_ref']}" for x in ev["payload"]["selected_refs"]
                    if isinstance(x, dict) and x.get("ref") in (subj, subj.split("@")[0])]
            return [f"sample:{sid}", *mine] if mine else []
        return []

    # ---------- releases out of a compartment (section 5.4, 1.W9) ----------

    def _release(self, p: dict, i: int, off: int) -> dict | None:
        s, spec = p["sub"], p["spec"]
        if s.release_sources and not (spec.release and not p["is_corr"]):
            raise WriteRejected("W9", f"{spec.name} may not carry a release", i)
        if p["is_corr"]:
            return None
        if spec.name == "ActionExecuted":
            aid = self._mac(s.payload["action_id"])
            need, who = 0, set()
            for h, c in self.db.execute("SELECT e.header, e.content FROM events e JOIN ev_ent k ON k.ledger_offset=e.ledger_offset"
                                        " WHERE k.idh=? AND e.type IN ('ActionRequested','ActionApproved')", (aid,)).fetchall():
                ev, _ = self._open(h, c, lambda comp: True)
                if ev.get("locked") or ev["payload"]["action_id"] != s.payload["action_id"]:
                    continue
                if ev["type"] == "ActionRequested":
                    need = int(ev["payload"]["approvals_required"])
                else:
                    who.add(ev["actor"]["id"])
            if not need or len(who) < need:
                raise WriteRejected("W9", f"action has {len(who)} of {need} approvals from different people", i)
            return self._release_record("action", sorted(gates(p["comps"])), sorted(who), off)
        if spec.name == "AgentStepRecorded":
            if s.payload["tool"] != "customer_history":
                if s.release_sources:
                    raise WriteRejected("W9", "only customer_history may carry a release", i)
                return None
            if p["who"].kind == "agent":
                raise WriteRejected("W9", "the history count is built by the coordinator, not by an agent", i)
            if p["comps"] - {f"case:{s.payload['case_id']}"}:
                raise WriteRejected("W9", "a history count may not point at the cases it counts", i)
            policy = next(e["payload"]["policy_version"] for e in self._case_events(s.payload["case_id"], "CaseOpened"))
            return self._release_record("history_count", sorted(f"case:{c}" for c in set(s.release_sources)), [policy], off)
        if "aggregate" in spec.release:
            src = set(s.release_sources)
            if not src:
                return None                    # a fix that uses no source case
            tgt = spec.name + "|" + s.payload.get("typology_id" if spec.name == "TypologyPublished" else "rule_id")
            need = K_SOURCES
            if spec.name == "DetectorRuleActivated":
                kinds = [e["payload"]["change_kind"] for e in self.scan(type_="DetectorRuleProposed")
                         if not e.get("locked") and e["payload"]["rule_id"] == s.payload["rule_id"]]
                if kinds and kinds[-1] in ("loosen", "retrain"):
                    need = K_SOURCES_LOOSER
            fresh = [c for c in src if not self.db.execute("SELECT 1 FROM relused WHERE target=? AND source=?",
                                                           (tgt, self._mac(c))).fetchone()]
            if len(fresh) < need:
                raise WriteRejected("W9", f"{len(fresh)} new source cases, {need} required", i)
            rec = self._release_record("aggregate", sorted(f"case:{c}" for c in src), [p["who"].id], off)
            self.db.executemany("INSERT INTO relused(target, source) VALUES(?,?)", [(tgt, self._mac(c)) for c in sorted(fresh)])
            return rec
        return None                            # TraceRequestSent, TraceResponseSent: schema only in the demo core

    def _case_events(self, case_id: str, type_: str) -> list[dict]:
        rows = self.db.execute("SELECT e.header, e.content FROM events e JOIN ev_case k ON k.ledger_offset=e.ledger_offset"
                               " WHERE k.case_id=? AND e.type=? ORDER BY e.ledger_offset", (case_id, type_)).fetchall()
        evs = [self._open(h, c, lambda comp: True)[0] for h, c in rows]
        return [e for e in evs if not e.get("locked") and e["payload"].get("case_id") == case_id]

    def _release_record(self, kind: str, sources: list[str], approved_by: list[str], off: int) -> dict:
        """Random codes outside; the table from code to compartment is sealed under that compartment's key."""
        codes = []
        for n, comp in enumerate(sources):
            try:
                key = self.keys.get(comp)
            except KeyGone:
                raise WriteRejected("W10", f"{comp} has no usable key") from None
            code = self._rand(f"{off}|rel{n}", 16).hex()
            self.db.execute("INSERT INTO relmap(code, blob) VALUES(?,?)",
                            (code, seal(key, self._rand(f"{off}|reln{n}", NONCE_LEN), comp.encode(), code.encode())))
            codes.append(code)
        return {"kind": kind, "from": sorted(codes), "approved_by": approved_by}

    # ---------- keys (section 5.3) ----------

    def _create_keys(self, p: dict, i: int, off: int) -> None:
        s, spec = p["sub"], p["spec"]
        own = own_comp(spec, s.payload)
        if own is None or p["is_corr"]:
            return
        ret = s.payload.get("retention_until")
        exp = parse_time(ret) if ret and spec.name != "CaseOpened" else None
        todo = [(own, s.payload.get("key_ref") or f"auto:{own}")]
        if spec.name == SAMPLE_EVENT:
            todo += [(f"{own}/{x['key_ref']}", x["key_ref"]) for x in s.payload["selected_refs"]]
        for n, (comp, ref) in enumerate(todo):
            if self.keys.has(comp) and spec.name.startswith("TraceRequest"):
                continue                       # accepted and declined share one request compartment
            if self.keys.has(comp) or self.keys.key_ref_used(ref):
                raise WriteRejected("W1", f"key_ref {ref} is already in use", i)
            self.keys.create(comp, ref, self._rand(f"{off}|key{n}", KEY_LEN), exp)

    def destroy_expired(self) -> list[str]:
        """Destroy keys past retention and tell every holder of decrypted copies to drop them. Never inside a group:
        a destroyed key must be gone from the disk when this returns."""
        if self._grouped:
            raise RuntimeError("destroy_expired inside a group would not reach the disk until the group ends")
        with self._txn():
            gone = self.keys.expired(self.clock.now_us())
            for comp in gone:
                self.keys.destroy(comp)
        if gone:
            self._lives.clear()                                 # folds may hold what is now unreadable
        for comp in gone:
            for cb in self.on_destroy:
                cb(comp)
        return gone

    def _seal_event(self, header: str, p: dict, env: dict, label: str) -> str:
        """The encrypted part of an event in a compartment."""
        s, spec = p["sub"], p["spec"]
        label = f"{label}|{p['content_key']}"

        def part(obj, comps: set[str], tag: str) -> dict:
            dek = self._rand(f"{label}|{tag}|dek", KEY_LEN)
            w = {}
            for comp in sorted(comps):
                w[comp] = _b64(seal(self.keys.get(comp), self._rand(f"{label}|{tag}|{comp}", NONCE_LEN), dek, f"{header}|{comp}".encode()))
            return {"ct": _b64(seal(dek, self._rand(f"{label}|{tag}|n", NONCE_LEN), canonical(obj), f"{header}|{tag}".encode())), "w": w}

        body = {"payload": dict(s.payload), "actor_id": env["actor"]["id"], **{k: env[k] for k in (
            "source", "confidence", "derived_from", "correlation_id", "causation_id")}}
        els: list[dict] = []

        def element(v, comps: set[str]):
            if not comps:
                return v
            els.append(part({"v": v}, gates(comps), f"el{len(els)}"))
            return {"$el": len(els) - 1}

        if spec.name == SAMPLE_EVENT:
            own = own_comp(spec, s.payload)
            body["payload"]["selected_refs"] = [element(x, {f"{own}/{x['key_ref']}"}) for x in s.payload["selected_refs"]]
        elif spec.compart == "element":
            for f in p["fields"].values():
                v = s.payload.get(f.name)
                if isinstance(v, list) and f.type.kind == "list":
                    body["payload"][f.name] = [element(x, p["el_comps"](f.type.args[0], x)) for x in v]
                elif v is not None and f.type.kind != "map":
                    body["payload"][f.name] = element(v, p["el_comps"](f.type, v))
            body["derived_from"] = [element(r, p["ev_comps"](r)) for r in body["derived_from"]]
        # several compartments on one element-wise event: its shared part opens while any key is left
        base = p["comps"] if spec.compart == "element" else gates(p["comps"])
        out = part(body, base, "base")
        if els:
            out["el"] = els
        return canonical(out).decode()

    # ---------- commit ----------

    def _write(self, prepared: list[dict], new: list[int], results: list) -> None:
        head = self.head()
        last_rec = self.db.execute("SELECT MAX(recorded_at) FROM events").fetchone()[0] or 0
        rec = max(self.clock.now_us(), last_rec + 1, int(self._meta("answered_max")) + 1)  # 1.W2
        for i in new:
            occ = parse_time(prepared[i]["sub"].occurred_at)
            if occ > rec + CLOCK_SKEW_US and prepared[i]["spec"].name != "ExternalEventPublished":
                raise WriteRejected("W1", "occurred_at is in the future beyond clock_skew", i)
        # assign offsets and ids first, so in-batch references resolve in any order
        off = head["ledger_offset"]
        ids: dict[int, str] = {}
        offsets: dict[int, int] = {}
        for i in new:
            off += 1
            offsets[i] = off
            ids[i] = _ulid(rec // 1000, bytes.fromhex(sha256_hex(self.h0.encode(), str(off).encode())))

        def resolve(ref: str | None) -> str | None:
            if ref and ref.startswith(LOCAL_REF_PREFIX):
                j = int(ref[1:])
                j = prepared[j].get("dup_of_local", j)
                return ids[j] if j in ids else results[j]["id"]
            return ref

        for i in new:
            self._create_keys(prepared[i], i, offsets[i])
        for i in new:
            for comp in sorted(prepared[i]["comps"]):  # 1.W10
                if not self.keys.alive(comp):
                    raise WriteRejected("W10", f"compartment {comp} has no usable key", i)

        h = head["hash"]
        for i in new:
            p = prepared[i]
            s: Submission = p["sub"]
            derived = [resolve(r) for r in s.derived_from]
            env = {
                "id": ids[i], "type": s.type, "schema_version": s.schema_version, "institution_id": self.institution_id,
                "occurred_at": s.occurred_at, "recorded_at": fmt_time(rec), "ledger_offset": offsets[i],
                "source": {"system": p["who"].system, "channel": p["who"].channel},
                "actor": {"kind": p["who"].kind, "id": p["who"].id}, "assertion": s.assertion,
                "confidence": p["confidence"], "derived_from": derived,
                "correlation_id": p["corr"], "causation_id": resolve(s.causation_id),
                "sensitivity": f"S{p['sens']}", "share_tier": f"T{p['tier']}",
                "compartment": as_objects(p["comps"]), "release": self._release(p, i, offsets[i]),
            }
            if p["comps"]:
                # split envelope: what points at the subject or the writer goes into the sealed part
                clear = {k: v for k, v in env.items() if k not in (
                    "source", "confidence", "derived_from", "correlation_id", "causation_id")}
                clear["actor"] = {"kind": env["actor"]["kind"]}
                header = canonical(clear).decode()
                content = self._seal_event(header, p, env, str(offsets[i]))
            else:
                header = canonical(env).decode()
                content = canonical(s.payload).decode()
            h = sha256_hex(bytes.fromhex(h), header.encode(), content.encode())
            self.db.execute("INSERT INTO events(ledger_offset,id,type,recorded_at,nat_key,content_key,pull,header,content,hash)"
                            " VALUES(?,?,?,?,?,?,?,?,?,?)", (offsets[i], ids[i], s.type, rec, p["nat_key"], p["content_key"],
                                                             json.dumps(sorted(p["pull"])), header, content, h))
            if p["uniq"]:
                self.db.execute("INSERT INTO uniq(kind,value,ledger_offset) VALUES(?,?,?)", (*p["uniq"], offsets[i]))
            self.db.executemany("INSERT INTO ev_case(case_id, ledger_offset) VALUES(?,?)", [(c, offsets[i]) for c in sorted(p["cases"])])
            self.db.executemany("INSERT INTO ev_ent(idh, ledger_offset) VALUES(?,?)",
                                [(self._mac(e), offsets[i]) for e in sorted(p["ents"])])
            d = defines(p["spec"], s.payload)
            if d and not p["is_corr"]:
                self.db.execute("INSERT OR IGNORE INTO ent(kind, idh, comps) VALUES(?,?,?)",
                                (d[0], self._mac(d[1]), json.dumps(sorted(p["pull"]))))
            if p["spec"].name == "CaseClosed" and not p["is_corr"]:
                self.keys.set_expiry(f"case:{s.payload['case_id']}", parse_time(s.payload["retention_until"]))
            results[i] = {"id": ids[i], "ledger_offset": offsets[i]}
        # adoption after the whole batch is in place: CaseOpened and AlertTriaged may share it
        for i in new:
            p = prepared[i]
            for comp in self._adoptions(p, i):
                case = p["sub"].payload["case_id"]
                if self.db.execute("SELECT 1 FROM adopted WHERE comp=? AND case_id=?", (comp, case)).fetchone():
                    continue
                try:
                    self.keys.adopt(comp, f"case:{case}", self._rand(f"{offsets[i]}|adopt|{comp}", NONCE_LEN))
                except KeyGone:
                    raise WriteRejected("W10", f"{comp} has no usable key", i) from None
                self.db.execute("INSERT INTO adopted(comp, case_id) VALUES(?,?)", (comp, case))
