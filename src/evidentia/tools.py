"""Deterministic tools the agent calls (part 3, sections 1 and 2).

The agent never queries the store. It calls a tool on its case; the tool computes the *whole* result
at one ledger offset, hashes it, records an AgentStepRecorded, and only then hands back a view of at
most `view_rows` rows (3.C5, 3.C7). Replaying a step gives the same hash (3.C1).
"""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date
from fractions import Fraction
from math import ceil

from .canon import canonical, content_hash, fmt_time
from .claims import TOOL_ROWS, Step
from .cluster import Resolver
from .funded_by import METHODS, funded_by
from .ledger import Identity, Ledger, Reader, WriteRejected
from .network import CASH_RAILS, Network, recorded_clusters
from .params import Params
from .projections import ProjectionStore
from .rows import ROW_TYPES, jsonable, sort_rows
from .world import READ_TYPES, World, day_of, period_of

TOOL_VERSIONS = {t: 1 for t in TOOL_ROWS}
SYSTEM_AGENTS = ("core", "validator")
MAX_HOPS, MAX_SEEDS = 4, 20
LINK_KINDS = ("device", "phone", "email", "onboarding")
PROSE_AUTHORS = ("agent",)


class ToolError(Exception):
    """error_class is infra, semantic or external_induced (section 1.3)."""

    def __init__(self, error_class: str, code: str):
        super().__init__(f"{error_class}:{code}")
        self.error_class, self.code = error_class, code


class ReplayMismatch(Exception):
    """A tool gave a different output_hash on replay: a system fault, never the agent's (3.Q7)."""


def error_class(kind: str, *, external_input: bool = False, truncated: bool = False, parties: int = 0,
                micro_parties: int = 1000) -> str:
    """Section 1.3. kind: timeout, server, stale_case, schema, out_of_scope, unknown_handle, limit, refused, context_overflow."""
    if kind in ("timeout", "server", "stale_case"):
        return "infra"
    if kind in ("refused", "context_overflow") and (external_input or (truncated and parties > micro_parties)):
        return "external_induced"
    return "semantic"


@dataclass
class Settings:
    view_rows: int = 200
    window_max_days: int = 400
    micro_parties: int = 1000
    round_unit: int = 100_000
    params: Params = field(default_factory=Params)


@dataclass(frozen=True)
class Case:
    case_id: str
    accounts: frozenset[str]
    window: tuple[date | None, date | None]
    cluster_id: str | None
    read_mode: str


def _day(s: str | None) -> date | None:
    if s is None:
        return None
    return date.fromisoformat(s[:10])


def _t(us: int | None) -> str | None:
    return fmt_time(us) if us is not None else None


class Toolbox:
    def __init__(self, ledger: Ledger, settings: Settings | None = None, packs: dict | None = None):
        """`packs`: (typology_id, version) -> PackRun, the pack files and their code the institution holds."""
        self.led = ledger
        self.s = settings or Settings()
        self.packs = dict(packs or {})
        self.store = ProjectionStore(ledger)
        self._worlds: dict[tuple, World] = {}
        self._staging = False                                # set only while a worst-staging replay runs (5 7.1)

    # ---------- the case and the world at an offset ----------

    def case(self, case_id: str, offset: int) -> Case:
        evs = [e for e in self._case_events(case_id, offset) if e["type"] in ("CaseOpened", "CaseScopeChanged")]
        opened = next((e["payload"] for e in evs if e["type"] == "CaseOpened"), None)
        if opened is None:
            raise ToolError("semantic", "no_case")
        accs = set(opened["scope"]["accounts"])
        for e in evs:
            if e["type"] == "CaseScopeChanged":
                accs |= {a["ref"] for a in e["payload"]["added_refs"]}
                accs -= set(e["payload"]["removed_refs"])
        w = opened["scope"].get("window") or {}
        cluster = opened["subject_cluster_ref"].split("@", 1)[0]
        return Case(case_id, frozenset(accs), (_day(w.get("from")), _day(w.get("to"))), cluster, opened["read_mode"])

    def _case_events(self, case_id: str, offset: int | None = None) -> list[dict]:
        rows = self.led.db.execute("SELECT ledger_offset FROM ev_case WHERE case_id=? ORDER BY ledger_offset", (case_id,)).fetchall()
        out = []
        for (o,) in rows:
            if offset is not None and o > offset:
                break
            ev = self.led.scan(o, o)[0]
            if not ev.get("locked") and ev["payload"].get("case_id") == case_id:
                out.append(ev)
        return out

    def steps(self, case_id: str) -> list[dict]:
        return [e["payload"] | {"_offset": e["ledger_offset"]} for e in self._case_events(case_id) if e["type"] == "AgentStepRecorded"]

    def world(self, offset: int) -> World:
        """The world reads only world events and the date of the offset; tool steps in between change neither,
        so one World serves every offset with the same last world event and the same date."""
        types = READ_TYPES + tuple(t + "Corrected" for t in READ_TYPES)
        last = self.led.db.execute(f"SELECT MAX(ledger_offset) FROM events WHERE ledger_offset <= ? AND type IN ({','.join('?' * len(types))})",
                                   (offset, *types)).fetchone()[0] or 0
        when = self.led.db.execute("SELECT MAX(recorded_at) FROM events WHERE ledger_offset <= ?", (offset,)).fetchone()[0] or 0
        key = (last, day_of(when))
        if key not in self._worlds:
            self._worlds[key] = World.at(self.led, offset)
        return self._worlds[key]

    def network(self, case: Case, offset: int, period: int | None = None, hops: int | None = None) -> Network:
        w = self.world(offset)
        clusters = recorded_clusters(self.led, offset)
        if case.cluster_id not in clusters:
            raise ToolError("semantic", "no_cluster")
        p = self.s.params if period is None else replace(self.s.params, period_days=period, flow_period=period)
        p = p if hops is None else replace(p, k_hops=hops)
        return Network(w, clusters[case.cluster_id], clusters, p, scope=case.accounts, worst=self._staging)

    # ---------- the call (3.C1-C10) ----------

    def call(self, *, agent_id: str, agent_version: str, case_id: str, tool: str, params: dict, as_of: int | str | None = None,
             phase: str = "investigating", s_max: int = 2, role: str = "investigator") -> dict:
        offset = self._offset(as_of)
        params = dict(params)
        if tool == "get_case":
            params["_role"] = role                 # who reads it decides what it holds; part of the replayed input
        status, err, rows, meta, version = "ok", None, [], {}, 0
        try:
            rows, meta, version = self.run(case_id, tool, params, offset)
        except ToolError as e:
            if e.error_class == "infra":
                raise
            status, err = "error", e
        out_hash = self._hash(rows, meta) if status == "ok" else content_hash({"error": err.code})
        step_id = self._step_id(case_id, tool, params, offset)
        payload = {"step_id": step_id, "case_id": case_id, "phase": phase, "agent_id": agent_id, "agent_version": agent_version,
                   "tool": tool, "tool_version": TOOL_VERSIONS.get(tool, 1), "input": self.encode(params),
                   "at_ledger_offset": offset, "projection_version": version, "status": status, "output_hash": out_hash,
                   "duration_ms": 0}
        if err is not None:
            payload["error_class"] = err.error_class
        self._record(payload, agent_id)                     # 3.C7: written before anything is returned
        charged = agent_id not in SYSTEM_AGENTS            # 3.C8
        if err is not None:
            return {"step_id": step_id, "status": "error", "error_class": err.error_class, "error": err.code, "charged": charged}
        return self._view(step_id, tool, params, rows, meta, offset, version, out_hash, s_max, charged)

    def record_model_call(self, *, agent_id: str, agent_version: str, case_id: str, phase: str, prompt_hmac: str,
                          tokens_in: int, tokens_out: int, status: str, error_class: str | None, output_hash: str,
                          gate_seq: int | None, model: str) -> str:
        """The pseudo-tool model_call (4.Q1): the tokens of one turn, the HMAC of its prompt under the case key, the
        gate line it went out on (8.L4), and which provider and model answered (8.D5). Not a tool call."""
        offset = self.led.head()["ledger_offset"]
        params = {"model": model}
        payload = {"step_id": self._step_id(case_id, "model_call", params, offset), "case_id": case_id, "phase": phase,
                   "agent_id": agent_id, "agent_version": agent_version, "tool": "model_call", "tool_version": 1,
                   "input": self.encode(params), "at_ledger_offset": offset, "projection_version": 0,
                   "status": status, "output_hash": output_hash, "duration_ms": 0, "tokens_in": tokens_in,
                   "tokens_out": tokens_out, "prompt_hmac": prompt_hmac}
        if error_class is not None:
            payload["error_class"] = error_class
        if gate_seq is not None:
            payload["gate_seq"] = gate_seq
        self._record(payload, agent_id)
        return payload["step_id"]

    def refuse(self, *, agent_id: str, agent_version: str, case_id: str, tool: str, code: str,
               error_class: str = "semantic", phase: str = "investigating") -> str:
        """A call the runtime could not make: the model's answer broke the schema, or named an alias the case does
        not hold (1.3: semantic), or the safe run had no model to run on. Written like any call (3.C7)."""
        offset = self.led.head()["ledger_offset"]
        params: dict = {}
        payload = {"step_id": self._step_id(case_id, tool, params, offset), "case_id": case_id, "phase": phase,
                   "agent_id": agent_id, "agent_version": agent_version, "tool": tool, "tool_version": 1,
                   "input": self.encode(params), "at_ledger_offset": offset, "projection_version": 0,
                   "status": "error", "error_class": error_class, "output_hash": content_hash({"error": code}),
                   "duration_ms": 0}
        self._record(payload, agent_id)
        return payload["step_id"]

    def _offset(self, as_of: int | str | None) -> int:
        if as_of is None:
            return self.led.head()["ledger_offset"]          # 3.C2: end of the latest batch
        if isinstance(as_of, str):
            return self.led.as_of(as_of)
        return as_of

    @staticmethod
    def encode(params: dict) -> dict[str, str]:
        return {k: canonical(jsonable(v)).decode() for k, v in sorted(params.items())}

    @staticmethod
    def decode(inp: dict[str, str]) -> dict:
        return {k: json.loads(v) for k, v in inp.items()}

    def _step_id(self, case_id: str, tool: str, params: dict, offset: int) -> str:
        n = self.led.db.execute("SELECT COUNT(*) FROM ev_case k JOIN events e ON e.ledger_offset=k.ledger_offset"
                                " WHERE k.case_id=? AND e.type='AgentStepRecorded'", (case_id,)).fetchone()[0]
        return "step:" + content_hash([case_id, tool, self.encode(params), offset, n])[:32]

    def _record(self, payload: dict, agent_id: str) -> None:
        from .ledger import Submission
        who = Identity("system", agent_id, "core") if agent_id in SYSTEM_AGENTS else Identity("agent", agent_id, "agent-runtime")
        last = self.led.db.execute("SELECT MAX(k.ledger_offset) FROM ev_case k JOIN events e ON e.ledger_offset=k.ledger_offset"
                                   " WHERE k.case_id=? AND e.type != 'RecordAccessed'", (payload["case_id"],)).fetchone()[0] or 0
        try:
            self.led.append([Submission("AgentStepRecorded", payload, fmt_time(self.led.clock.now_us()), "observed")], who,
                            {payload["case_id"]: last})
        except WriteRejected as e:
            raise ToolError("infra", e.code) from e

    @staticmethod
    def _hash(rows: list[dict], meta: dict) -> str:
        return content_hash(jsonable({"rows": rows, "meta": meta}))

    def _view(self, step_id, tool, params, rows, meta, offset, version, out_hash, s_max, charged) -> dict:
        rt = ROW_TYPES[TOOL_ROWS[tool]]
        handles = [self.handle(step_id, i) for i in range(len(rows))] or ["ev_empty_" + content_hash([step_id, self.encode(params)])[:24]]
        keep = list(range(len(rows)))
        rest = None
        if len(rows) > self.s.view_rows:                    # 3.C5: largest by money, and one row for the rest
            money = rt.money
            order = sorted(keep, key=lambda i: (-(int(rows[i].get(money) or 0) if money else 0), i))
            keep = sorted(order[: self.s.view_rows])
            dropped = [i for i in order[self.s.view_rows:]]
            rest = {"rest": True, "rows": len(dropped)}
            if money:
                rest[money] = sum(int(rows[i].get(money) or 0) for i in dropped)
        hidden = {c.name for c in rt.cols if c.s > min(s_max, 2)}          # 3.C4: agents never see S3
        view = [{k: v for k, v in jsonable(rows[i]).items() if k not in hidden} | {"handle": handles[i]} for i in keep]
        if rest:
            view.append(rest)
        return {"step_id": step_id, "status": "ok", "rows": view, "handle": [handles[i] for i in keep] if rows else handles,
                "at_ledger_offset": offset, "projection_version": version, "pending": meta.get("pending", []),
                "scope_gaps": meta.get("scope_gaps", []), "truncated_view": rest is not None, "output_hash": out_hash,
                "parties": meta.get("parties", 0), "charged": charged}

    @staticmethod
    def handle(step_id: str, i: int) -> str:
        return "ev_" + content_hash([step_id, i])[:24]       # 3.C6

    # ---------- replay (6.1) ----------

    def replay(self, step: dict, offset: int | None = None, params: dict | None = None, worst: bool = False) -> Step:
        """The step's full result, recomputed. With neither offset nor params given, and not under the worst
        staging, the hash must match."""
        p = params if params is not None else self.decode(step["input"])
        at = step["at_ledger_offset"] if offset is None else offset
        if step["status"] != "ok":
            return Step(step["step_id"], step["case_id"], step["tool"], p, at, step["status"])
        self._staging = worst
        try:
            rows, meta, _ = self.run(step["case_id"], step["tool"], p, at)
        finally:
            self._staging = False
        if offset is None and params is None and not worst and self._hash(rows, meta) != step["output_hash"]:
            raise ReplayMismatch(step["step_id"])
        return Step(step["step_id"], step["case_id"], step["tool"], p, at, "ok", jsonable(rows), jsonable(meta))

    def n_tried(self, case_id: str, tool: str) -> int:
        """Distinct parameter sets called with this tool in the case (4.3)."""
        return len({canonical(s["input"]) for s in self.steps(case_id) if s["tool"] == tool and s["agent_id"] not in SYSTEM_AGENTS})

    # ---------- running a tool ----------

    def run(self, case_id: str, tool: str, params: dict, offset: int) -> tuple[list[dict], dict, int]:
        case = self.case(case_id, offset)
        fn = getattr(self, f"_t_{tool}", None)
        if fn is None:
            raise ToolError("semantic", "unknown_tool")
        try:
            rows, meta, version = fn(case, params, offset)
        except (KeyError, TypeError, ValueError) as e:
            raise ToolError("semantic", "bad_params") from e
        rt = ROW_TYPES[TOOL_ROWS[tool]]
        meta.setdefault("pending", [])
        return sort_rows(rt, rows), meta, version

    def _window(self, case: Case, params: dict) -> tuple[date | None, date | None]:
        w = params.get("window") or {}
        a, b = _day(w.get("from")) or case.window[0], _day(w.get("to")) or case.window[1]
        if a and b and (b - a).days + 1 > self.s.window_max_days:              # 3.C9
            raise ToolError("semantic", "window_too_long")
        return a, b

    def _in_scope(self, case: Case, ref: str, w: World) -> bool:
        if ref in w.parties:
            return any(a in case.accounts for a in w.accounts_of(ref))
        return ref in case.accounts or (case.cluster_id is not None and ref == case.cluster_id)

    def _need_scope(self, case: Case, refs: list[str], w: World) -> None:
        for r in refs:
            if not self._in_scope(case, r, w):
                raise ToolError("semantic", "out_of_scope")       # 3.C3

    def _cluster_param(self, case: Case, params: dict) -> None:
        if params.get("cluster", case.cluster_id) != case.cluster_id:
            raise ToolError("semantic", "out_of_scope")

    # trace_funds -> R_flow
    def _t_trace_funds(self, case: Case, params: dict, offset: int):
        w = self.world(offset)
        ref, direction = params["ref"], params.get("direction", "out")
        hops = int(params.get("max_hops", self.s.params.k_hops))
        if direction not in ("in", "out") or not 1 <= hops <= MAX_HOPS:
            raise ToolError("semantic", "limit")
        self._need_scope(case, [ref], w)
        net = self.network(case, offset)
        a, b = self._window(case, params)
        inst = {f.frm: f.from_institution for f in w.flows if f.from_institution}
        agg: dict[tuple, dict] = {}
        facts: dict[int, dict] = defaultdict(lambda: {"visible": defaultdict(int), "blind": 0})
        gaps: set[str] = set()
        frontier, seen = [ref], {ref}
        for hop in range(1, hops + 1):
            nxt: list[str] = []
            for end in frontier:
                for f in (w.flows_from[end] if direction == "out" else w.flows_to[end]):
                    if (a and f.date < a) or (b and f.date > b):
                        continue
                    other = f.to if direction == "out" else f.frm
                    here = net.unit(end) or end
                    outside = other is not None and other in w.accounts and other not in case.accounts
                    there = other if outside or other is None or net.unit(other) is None else net.unit(other)
                    if other is None:
                        gaps.add(f.out_id or f.in_id or "")
                    elif outside:
                        gaps.add(other)
                    period = period_of(f.date, self.s.params.period_days) if outside else None
                    key = (hop, here if direction == "out" else there, there if direction == "out" else here, None if outside else f.rail, period)
                    r = agg.setdefault(key, {"from_unit": key[1], "to_unit": key[2], "hop": hop, "amount": 0, "count": 0, "first_at": None,
                                             "last_at": None, "rail": key[3], "resolved": other is not None, "circular_amount": 0,
                                             "post_action": None, "period": period})
                    circ = net.circulating.get(f.in_id or "", 0)
                    r["amount"] += f.amount
                    r["count"] += 1
                    r["circular_amount"] += circ
                    if not outside:
                        r["first_at"] = f.at if r["first_at"] is None else min(r["first_at"], f.at)
                        r["last_at"] = f.at if r["last_at"] is None else max(r["last_at"], f.at)
                    blind = (other is None or f.rail in CASH_RAILS
                             or (other not in w.accounts and inst.get(other) not in self.s.params.network_institutions))
                    if blind:
                        facts[hop]["blind"] += f.amount
                    else:
                        facts[hop]["visible"][there] += f.amount - circ
                    if other is not None and not outside and other in w.accounts and not w.is_internal(other) and other not in seen:
                        seen.add(other)
                        nxt.append(other)
            frontier = sorted(nxt)
        rows = [r | {"first_at": _t(r["first_at"]), "last_at": _t(r["last_at"])} for r in agg.values()]
        meta = {"scope_gaps": sorted(gaps), "coverage": self._worst(facts), "parties": len({r["to_unit"] for r in rows})}
        return rows, meta, 0

    @staticmethod
    def _worst(facts: dict[int, dict]) -> dict | None:
        """The hop with the lowest coverage stands for the call (4.2, last line)."""
        from .claims import coverage
        best = None
        for _, f in sorted(facts.items()):
            vis = dict(f["visible"])
            c = coverage(vis, f["blind"])
            if c is not None and (best is None or c < best[0]):
                best = (c, {"visible": vis, "blind": f["blind"]})
        return best[1] if best else None

    # source_of_funds -> R_funding
    def _t_source_of_funds(self, case: Case, params: dict, offset: int):
        self._cluster_param(case, {"cluster": params.get("payouts_of", case.cluster_id)})
        net = self.network(case, offset)
        a, b = self._window(case, params)
        methods = params.get("methods", list(METHODS))
        rows, versions = [], []
        vis: dict[str, int] = defaultdict(int)
        blind = 0
        pos = net.positions
        for m in methods:
            if m not in METHODS:
                raise ToolError("semantic", "bad_params")
            if self._staging:                                  # not kept: no projection version of its own
                version, res = 0, funded_by(net, m, members="broad", window=(a, b))
            else:
                _, version, res = self.store.compute_full(net, m, case_id=case.case_id, window=(a, b))
            versions.append(version)
            for pid, p in sorted(res.in_window(a, b).items()):
                for r in p.rows():
                    src_t = net.w.transfers.get(r["source"])
                    rows.append({"payout": pid, "payee_unit": p.unit, "method": m, "source": r["source"], "source_kind": r["source_kind"],
                                 "source_unit": r["counterparty_unit"], "amount": r["amount"], "share": r["share"],
                                 "reassigned": r["reassigned"], "source_at": _t(src_t.at) if src_t else None,
                                 "source_is_payee": r["counterparty_unit"] is not None and r["counterparty_unit"] == p.unit,
                                 "source_is_depositor": bool(pos.get(r["counterparty_unit"] or "", {}).get("depositor"))})
                    if m == methods[0]:
                        if r["source_kind"] in ("unresolved", "opening_balance"):
                            blind += r["amount"]
                        else:
                            vis[r["counterparty_unit"] or r["source"]] += r["amount"]
        meta = {"coverage": {"visible": dict(vis), "blind": blind}, "parties": len(vis)}
        return rows, meta, max(versions, default=0)

    # counterparty_net_position -> R_netpos
    def _t_counterparty_net_position(self, case: Case, params: dict, offset: int):
        self._cluster_param(case, params)
        period = int(params.get("period", self.s.params.period_days))
        net = self.network(case, offset, period)
        a, b = self._window(case, params)
        ka = period_of(a, period) if a else None
        kb = period_of(b, period) if b else None
        circ: dict[tuple[str, int], int] = defaultdict(int)
        vis: dict[str, int] = defaultdict(int)
        blind = 0
        for f, came_in in [(f, True) for f in net.paid_in] + [(f, False) for f in net.paid_out]:
            if (a and f.date < a) or (b and f.date > b):
                continue
            u = net.unit(f.frm if came_in else f.to)
            if u is None:
                blind += f.amount
                continue
            c = net.circulating.get(f.in_id or "", 0) if came_in else 0
            circ[(u, period_of(f.date, period))] += c
            vis[u] += f.amount - c
        rows = []
        for u, x in net.positions_at(b).items():
            for s in x["periods"]:
                if (ka is not None and s["period"] < ka) or (kb is not None and s["period"] > kb):
                    continue
                rows.append({"unit": u, "period": s["period"], "in": s["paid"], "out": s["received"], "cum_net": s["position"],
                             "first_in": _t(x["first_paid"]), "first_out": _t(x["first_received"]), "is_depositor": x["depositor"],
                             "linked": net.linked_to_cluster(u), "circular_in": circ.get((u, s["period"]), 0)})
        return rows, {"coverage": {"visible": dict(vis), "blind": blind}, "parties": len(vis)}, 0

    # growth_curve -> R_period
    def _t_growth_curve(self, case: Case, params: dict, offset: int):
        self._cluster_param(case, params)
        period = int(params.get("period", self.s.params.period_days))
        net = self.network(case, offset, period)
        a, b = self._window(case, params)
        per: dict[int, dict] = defaultdict(lambda: {"in": 0, "out": 0, "payers": set(), "new_in": 0})
        seen_before: set[str] = set()
        first = {u: period_of(net.w.transfers[f.in_id].date if f.in_id in net.w.transfers else f.date, period)
                 for u, f in self._first_flows(net).items()}
        vis: dict[str, int] = defaultdict(int)
        blind = 0
        for f in sorted(net.paid_in, key=lambda f: (f.at, f.in_id or "")):
            k = period_of(f.date, period)
            u = net.unit(f.frm)
            inside = not ((a and f.date < a) or (b and f.date > b))
            if inside:
                amt = f.amount - net.circulating.get(f.in_id or "", 0)
                per[k]["in"] += amt
                if u is None:
                    blind += f.amount
                else:
                    vis[u] += amt
                    per[k]["payers"].add(u)
                    if first.get(u) == k:
                        per[k]["new_in"] += amt
            if u is not None:
                seen_before.add(u)
        for f in net.paid_out:
            if not ((a and f.date < a) or (b and f.date > b)):
                per[period_of(f.date, period)]["out"] += f.amount
        rows = []
        for k, x in sorted(per.items()):
            new = {u for u in x["payers"] if first.get(u) == k}
            rows.append({"period": k, "in": x["in"], "out": x["out"], "new_payers": len(new), "returning_payers": len(x["payers"] - new),
                         "out_over_new_in": Fraction(x["out"], x["new_in"]) if x["new_in"] else None, "net": x["in"] - x["out"]})
        return rows, {"coverage": {"visible": dict(vis), "blind": blind}, "parties": len(vis)}, 0

    @staticmethod
    def _first_flows(net: Network) -> dict:
        out = {}
        for f in net.paid_in:
            u = net.unit(f.frm)
            if u is not None:
                out.setdefault(u, f)
        return out

    # find_shared_links -> R_link
    def onboarding_group(self, w: World, acc: str) -> str | None:
        """A branch, agent or staff point is its own group; a digital opening is the device of its first session."""
        a = w.accounts.get(acc)
        if a is None:
            return None
        pt = w.points.get(a["onboarding_point_id"], {})
        if pt.get("point_kind", "digital") != "digital":
            return "pt:" + a["onboarding_point_id"]
        devs = sorted((s["at"], s["device"]) for s in w.sessions if s["account"] == acc)
        bound = sorted(d for d, accs in w.devices.items() if acc in accs)
        dev = devs[0][1] if devs else (bound[0] if bound else None)
        return "dev:" + dev if dev else None

    def _t_find_shared_links(self, case: Case, params: dict, offset: int):
        w = self.world(offset)
        ref = params["ref"]
        kinds = params.get("kinds", list(LINK_KINDS))
        if any(k not in LINK_KINDS for k in kinds):
            raise ToolError("semantic", "bad_params")
        self._need_scope(case, [ref], w)
        mine = [ref] if ref in w.accounts else w.accounts_of(ref)
        holder = w.holder(ref) or ref
        rows: dict[tuple, dict] = {}
        ids = w.identifiers(10**9)
        cap = self.s.params.shared_id_max

        def add(b: str, kind: str, public: bool, acc: str | None):
            ga = self.onboarding_group(w, acc) if acc else None
            same = any(self.onboarding_group(w, x) == ga and ga is not None for x in mine) if acc else False
            k = (ref, b, kind)
            if k not in rows:
                rows[k] = {"ref_a": ref, "ref_b": b, "kind": kind, "public_id": public, "same_onboarding_group": same}

        for kind in kinds:
            if kind == "device":
                for dev, accs in sorted(w.devices.items()):
                    if accs & set(mine):
                        holders = {w.holder(x) for x in accs if w.holder(x)}
                        for x in sorted(accs - set(mine)):
                            if not w.is_internal(x):
                                add(x, "device", len(holders) > cap, x)
            elif kind in ("phone", "email"):
                for _ident, ps in sorted(ids[kind].items()):
                    if holder in ps:
                        for p in sorted(ps - {holder}):
                            for x in w.accounts_of(p) or [p]:
                                add(x, kind, len(ps) > cap, x if x in w.accounts else None)
            else:
                groups = {self.onboarding_group(w, x) for x in mine} - {None}
                for x in sorted(w.accounts):
                    if x not in mine and not w.is_internal(x) and self.onboarding_group(w, x) in groups:
                        add(x, "onboarding", False, x)
        return list(rows.values()), {"parties": len(rows)}, 0

    # counterparty_profile -> R_cp
    def _t_counterparty_profile(self, case: Case, params: dict, offset: int):
        self._cluster_param(case, params)
        if "peer_group" in params:
            raise ToolError("semantic", "peer_group_is_chosen_by_rule")       # 3.Q6
        net = self.network(case, offset)
        a, b = self._window(case, params)
        w = net.w
        g: dict[str, dict] = {}
        cats: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        by_cat: dict[str, list] = defaultdict(list)
        vis: dict[str, int] = defaultdict(int)
        blind = 0
        first = self._first_flows(net)
        for f, role in [(f, "payer") for f in net.paid_in] + [(f, "payee") for f in net.paid_out]:
            if (a and f.date < a) or (b and f.date > b):
                continue
            u = net.unit(f.frm if role == "payer" else f.to)
            if u is None:
                blind += f.amount
                continue
            r = g.setdefault(u, {"unit": u, "roles": set(), "amount": 0, "count": 0, "round_count": 0})
            r["roles"].add(role)
            r["amount"] += f.amount
            r["count"] += 1
            r["round_count"] += f.amount % self.s.round_unit == 0
            vis[u] += f.amount
            t = w.transfers.get(f.in_id or f.out_id or "")
            if t and t.purpose_category:
                cats[u][t.purpose_category] += f.amount
                if role == "payer":
                    by_cat[t.purpose_category].append(f)
        rows = []
        for u, r in g.items():
            ps = net.unit_parties(u)
            orgs = [p for p in ps if w.parties.get(p, {}).get("party_kind") == "organization"]
            at_end = max((f.at for f in net.paid_in + net.paid_out), default=0)
            top = sorted(cats[u].items(), key=lambda x: (-x[1], x[0]))
            fp = first.get(u)
            rows.append({"unit": u, "role": "both" if len(r["roles"]) == 2 else next(iter(r["roles"])), "amount": r["amount"],
                         "count": r["count"], "round_count": r["round_count"],
                         "is_new": fp is not None and (a is None or fp.date >= a) and (b is None or fp.date <= b),
                         "is_repeat": r["count"] > 1, "round_share": Fraction(r["round_count"], r["count"]),
                         "verified_org": any(w.verified_at(p, at_end) for p in orgs), "linked": net.linked_to_cluster(u),
                         "purpose_category": top[0][0] if top else None})
        payers = {x["unit"] for x in rows if x["role"] in ("payer", "both")}
        meta = {"coverage": {"visible": dict(vis), "blind": blind}, "parties": len(rows),
                "n_payers": max(5, min(30, ceil(Fraction(5, 100) * len(payers)))),
                "independent_by_category": {c: len(net.independent_payers(fs)) for c, fs in sorted(by_cat.items())},
                "peer_group": self._peer_group(net, b)}
        return rows, meta, 0

    def _peer_group(self, net: Network, end: date | None) -> dict:
        """Same account type, verified activity, age band; the tool picks it, never the agent (3.Q6)."""
        w = net.w
        accs = sorted(net.inside())
        kinds = sorted({w.accounts[x]["account_type"] for x in accs})
        verified = sorted({v.get("activity_kind") or "" for p in net.unit_parties(net.cluster.id)
                           for _, v in w.verified.get(p, []) if v.get("result") == "match"} - {""})
        age_days = (w.today - day_of(min(w.accounts[x]["at"] for x in accs))).days if accs else 0
        band = "lt90" if age_days < 90 else "90_365" if age_days <= 365 else "gt365"
        return {"account_type": kinds, "activity_kind": verified or None, "age_band": band}

    # resolve_cluster -> R_member
    def _t_resolve_cluster(self, case: Case, params: dict, offset: int):
        w = self.world(offset)
        seeds = list(params["seed_refs"])
        if not 1 <= len(seeds) <= MAX_SEEDS:
            raise ToolError("semantic", "limit")
        self._need_scope(case, seeds, w)
        parties = sorted({w.holder(s) or s for s in seeds})
        res = Resolver(w, self.s.params).resolve(parties)
        rows = [{"ref": pid, "tier": m.tier, "tier_noflow": m.tier_noflow, "c": m.c,
                 "families": sorted(f for f, v in m.levels.items() if v)} for pid, m in res.members.items()]
        return rows, {"parties": len(rows)}, 0

    # get_entity -> R_attr
    def _t_get_entity(self, case: Case, params: dict, offset: int):
        w = self.world(offset)
        ref = params["ref"]
        self._need_scope(case, [ref], w)
        if ref in w.parties:
            spec, data = self.led.cat.events["PartyRegistered"], w.parties[ref]
        elif ref in w.accounts:
            spec, data = self.led.cat.events["AccountOpened"], w.accounts[ref]
        else:
            raise ToolError("semantic", "unknown_ref")
        rows = [{"field": k, "value": data[k]} for k, f in spec.fields.items() if k in data and f.s <= 2]   # S3 never
        return rows, {}, 0

    # get_case -> R_event
    # score_typology -> R_indicator (look-alike rows in meta)
    def _t_score_typology(self, case: Case, params: dict, offset: int):
        return _score_typology(self, case, params, offset)

    def _t_get_case(self, case: Case, params: dict, offset: int):
        role = params.get("_role", "investigator")
        rows = []
        for ev in self._case_events(case.case_id, offset):
            spec, _ = self.led.cat.spec(ev["type"])
            payload = {}
            for k, v in ev["payload"].items():
                f = spec.fields.get(k)
                if f is None or f.s > 2:
                    continue
                if role == "challenger" and f.author in PROSE_AUTHORS and f.type.kind == "prim" and f.type.name == "text":
                    continue                                       # 3.T34: the challenger does not get the investigator's prose
                if k == "input" and ev["type"] == "AgentStepRecorded" and ev["payload"].get("agent_id") in SYSTEM_AGENTS:
                    continue                                       # 5.Q7, 5.T27: the checker's measurements stay its own
                payload[k] = v
            rows.append({"offset": ev["ledger_offset"], "type": ev["type"], "id": ev["id"], "payload": payload})
        return rows, {}, 0


# ---------- score_typology (part 3 section 2; part 6, 6.Q13) ----------

def _round_start(tb: Toolbox, case_id: str, offset: int) -> int:
    """Where the case's current round began: its last DossierSubmitted, or its opening (6.Q13)."""
    evs = tb._case_events(case_id, offset)
    marks = [e["ledger_offset"] for e in evs if e["type"] in ("CaseOpened", "DossierSubmitted")]
    if not marks:
        raise ToolError("semantic", "no_case")
    return max(marks)


def typology_versions(tb: Toolbox, case_id: str, offset: int) -> dict[str, int]:
    """The version of every pack the case's current round uses: the latest published when the round began. A pack
    published during the round applies from the next submission (6.Q13), so the dossier being drafted and its
    replay keep the rules they were written under."""
    start = _round_start(tb, case_id, offset)
    out: dict[str, int] = {}
    for e in tb.led.scan(1, start, "TypologyPublished"):
        p = e.get("payload")
        if p is not None:
            out[p["typology_id"]] = p["version"]
    return out


def case_policy(tb: Toolbox, case_id: str, offset: int) -> dict:
    """The thresholds of the policy version the case was opened under (1.Q13)."""
    opened = next(e["payload"] for e in tb._case_events(case_id, offset) if e["type"] == "CaseOpened")
    for e in tb.led.scan(1, offset, "PolicyVersionActivated"):
        if e["payload"]["policy_version"] == opened["policy_version"]:
            return dict(e["payload"]["values"])
    return {}


@dataclass(frozen=True)
class Measured:
    """A core predicate's value with the coverage of the tool call it was computed on (part 3, 4.2)."""
    value: object
    coverage: Fraction | None


def _call_coverage(meta: dict) -> Fraction | None:
    from .claims import coverage
    c = meta.get("coverage")
    return coverage(c["visible"], c["blind"]) if isinstance(c, dict) else c


def _core_values(tb: Toolbox, case: Case, offset: int, period: int) -> dict:
    """The core predicates a pack's expressions may name, computed by the same predicates the checker runs, on the
    rows of the case's own tools at the pack's period, with that call's coverage. A predicate short of its n_min is
    left out: not evaluable."""
    from .predicates import COMPUTE, NotEvaluable
    netpos, netpos_meta, _ = tb._t_counterparty_net_position(case, {"period": period}, offset)
    curve, curve_meta, _ = tb._t_growth_curve(case, {"period": period}, offset)
    out = {}
    for name, rows, meta, args in (("count_distinct", netpos, netpos_meta, {"column": "unit"}),
                                   ("net_winners", netpos, netpos_meta, {}),
                                   ("new_payer_series", curve, curve_meta, {}),
                                   ("period_balance", curve, curve_meta, {})):
        try:
            out[name] = Measured(COMPUTE[name](rows, args, meta), _call_coverage(meta))
        except NotEvaluable:
            pass
    return out


def _score_typology(self: Toolbox, case: Case, params: dict, offset: int, knobs: dict | None = None):
    """At the pack's standard params; `knobs` (period, max_hops) only for the core's own test (5 section 7.2)."""
    from .packapi import View
    from .scoring import indicator_rows, look_alike_rows
    self._cluster_param(case, params)
    tid = params["typology_id"]
    version = typology_versions(self, case.case_id, offset).get(tid)
    if version is None:
        raise ToolError("semantic", "no_pack")
    run = self.packs.get((tid, version))
    if run is None:
        raise ToolError("infra", "pack_not_loaded")
    knobs = knobs or {}
    net = self.network(case, offset, period=knobs.get("period"), hops=knobs.get("max_hops"))
    values = dict(run.code.measure(View(net)))
    period = knobs.get("period") or int(values.get("period_days") or self.s.params.period_days)
    values |= _core_values(self, case, offset, period)
    policy = case_policy(self, case.case_id, offset)
    first = min((f.date for f in net.paid_in), default=None)
    age = period_of(net.w.today, period) - period_of(first, period) if first else None
    rows = indicator_rows(run.pack, values, policy)
    las, demote = look_alike_rows(run.pack, values, policy, age)
    return rows, {"typology_id": tid, "version": version, "period_days": period, "age_periods": age,
                  "look_alikes": sort_rows(ROW_TYPES["R_lookalike"], las), "demote_to_unclassified": demote}, 0


# ---------- a test request of the challenger (part 5 section 7.2) ----------

TEST_KNOBS = {"period": ("counterparty_net_position", "growth_curve"), "max_hops": ("trace_funds",)}


def request_knobs(tool: str, params: dict, tools_of_indicator: tuple[str, ...], window_max_days: int) -> dict[str, int]:
    """The params a test request may move, read: `tool` is one the indicator rests on, and each param is one that
    tool takes and that changes the network the pack measures (the period, the hops). A semantic error otherwise."""
    if tool not in tools_of_indicator or not isinstance(params, dict) or not params:
        raise ToolError("semantic", "objection_schema")
    out = {}
    for k, v in sorted(params.items()):
        if tool not in TEST_KNOBS.get(k, ()) or not isinstance(v, str):
            raise ToolError("semantic", "objection_schema")
        try:
            n = Fraction(v)
        except (ValueError, ZeroDivisionError) as e:
            raise ToolError("semantic", "objection_schema") from e
        top = MAX_HOPS if k == "max_hops" else window_max_days
        if n.denominator != 1 or not 1 <= n <= top:
            raise ToolError("semantic", "objection_schema")
        out[k] = int(n)
    return out


def indicator_state(tb: Toolbox, case_id: str, offset: int, typology_id: str, indicator_id: str,
                    knobs: dict[str, int]) -> str | None:
    """The state of one indicator of a pack on the case's cluster at `offset`, the network built with `knobs`. Run
    by the core for the challenger's test request, never as a tool: score_typology runs at the pack's standard params
    and no agent changes them (3 section 2). None when the pack cannot score the case."""
    try:
        rows, _, _ = _score_typology(tb, tb.case(case_id, offset), {"typology_id": typology_id}, offset, knobs)
    except ToolError as e:
        if e.error_class == "infra":
            raise
        return None
    return next((r["state"] for r in rows if r["indicator_id"] == indicator_id), None)


def reader_for(agent_id: str, case_id: str, s_max: int = 2) -> Reader:
    return Reader("agent", agent_id, s_max=s_max, case_id=case_id)
