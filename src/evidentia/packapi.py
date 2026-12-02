"""What a pack's own tool code receives (6.G8): the core's read tools for one case, and nothing else.

Pack code may import this module and plain computing modules only (`packs.audit_source`). It never sees the
ledger, the key store, files or the network.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

#: the read tools of part 3 section 2.1 a pack tool may call
READ_TOOLS = frozenset({"trace_funds", "source_of_funds", "counterparty_net_position", "find_shared_links",
                        "counterparty_profile", "growth_curve", "flow_rhythm", "baseline_drift",
                        "business_consistency", "resolve_cluster", "customer_history", "get_case", "get_entity"})


class NotAllowed(Exception):
    pass


class ReadTools:
    """Calls go through the core's tool frame, which applies scope, window and replay (part 3)."""

    __slots__ = ("_run",)

    def __init__(self, run: Callable[[str, dict], list[dict]]):
        self._run = run

    def call(self, tool: str, params: dict) -> list[dict]:
        if tool not in READ_TOOLS:
            raise NotAllowed(f"a pack tool may not call {tool}")
        return [dict(r) for r in self._run(tool, dict(params))]


# ---------- basic reads of one cluster (part 3 section 2.1: "các hàm đọc cơ bản") ----------

@dataclass(frozen=True)
class Money:
    """One movement between the cluster and an identified counterparty unit, hops through internal accounts
    collapsed and reversals netted (part 2 section 4)."""
    id: str                       # the transfer as the core names it
    way: str                      # "in": the unit pays the cluster; "out": the cluster pays the unit
    unit: str
    amount: int
    date: date
    at: int


@dataclass(frozen=True)
class RingDraft:
    """A ring a pack tool proposes: which transfers go together. Every figure is worked out by the core."""
    id: str
    start: int                    # first period on the ring's grid
    period_days: int
    leg_amount: int
    transfers: frozenset[str]
    merged: int = 1


class View:
    """What a pack's tool reads about one cluster: basic reads and the core's ring figures (part 2 section 7).
    The frame that builds it applies scope, as_of and handles."""

    __slots__ = ("_net", "_tools")

    def __init__(self, net, run: Callable[[str, dict], list[dict]] | None = None):
        self._net = net
        self._tools = ReadTools(run) if run is not None else None

    @property
    def today(self) -> date:
        return self._net.w.today

    @property
    def tools(self) -> ReadTools:
        if self._tools is None:
            raise NotAllowed("no tool frame here")
        return self._tools

    def money(self, cutoff: date | None = None) -> list[Money]:
        from .rings import _ends
        return [Money(f.in_id or f.out_id, way, u, f.amount, f.date, f.at)
                for f, way, u in _ends(self._net) if cutoff is None or f.date <= cutoff]

    def _rings(self, drafts: list[RingDraft]):
        from .rings import Ring
        return [Ring(d.id, d.start, d.period_days, d.leg_amount, frozenset(d.transfers), d.merged) for d in drafts]

    def ring_books(self, drafts: list[RingDraft]) -> dict[str, dict]:
        """Per ring: legs, legs added and replaced, operator legs, and whether it is a ring (4.4 step 7)."""
        from .rings import books
        out = {}
        for b in books(self._net, self._rings(drafts)):
            out[b.ring.id] = {"legs": len(b.units), "added_legs": b.added, "replaced_legs": b.replaced,
                              "operator_legs": b.operator_legs, "is_ring": b.is_ring(), "periods": len(b.periods)}
        return out

    def ring_gate(self, readings: list[list[RingDraft]]) -> dict:
        """The same_ring_period gate of part 2 on equally good readings; the worse side of each counts."""
        from .rings import attach
        g = attach(self._net, [self._rings(r) for r in readings])
        return {"on": g.on, "transient": g.transient, "no_added_leg": g.now.added_legs == 0,
                "cross": g.now.cross, "imbalance": g.now.imbalance, "deficit": g.now.deficit,
                "coverage": g.now.coverage, "added_legs": g.now.added_legs,
                "periods_on": (1 + int(g.before.on)) if g.now.on else 0, "why_off": list(g.now.why_off)}
