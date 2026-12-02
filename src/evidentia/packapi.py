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
    rail: str = "internal"
    circular: int = 0             # part of an incoming payment that is the cluster's own money coming back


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
        circ = self._net.circulating
        return [Money(f.in_id or f.out_id, way, u, f.amount, f.date, f.at, f.rail,
                      circ.get(f.in_id or "", 0) if way == "in" else 0)
                for f, way, u in _ends(self._net) if cutoff is None or f.date <= cutoff]

    def blind_out(self, cutoff: date | None = None) -> int:
        """Money that left the cluster to an end nobody can name (unmatched hop)."""
        return sum(f.amount for f in self._net.paid_out if self._net.unit(f.to) is None
                   and (cutoff is None or f.date <= cutoff))

    def positions(self, cutoff: date | None = None) -> dict[str, dict]:
        """Per counterparty unit (part 2 section 8): paid, received, net, per-period rows on the core's grid,
        the depositor label, and whether the unit is linked to the cluster."""
        net = self._net
        out = {}
        for u, x in net.positions_at(cutoff).items():
            out[u] = {"paid": x["paid"], "received": x["received"], "net": x["net"], "depositor": x["depositor"],
                      "periods": [dict(r) for r in x["periods"]], "linked": net.linked_to_cluster(u)}
        return out

    def party(self, unit: str) -> dict:
        """What the register says about a unit: kind, whether its business profile is verified now, which fields."""
        w = self._net.w
        p = w.parties.get(unit) or {}
        v = w.verified_at(unit, 1 << 62) if p else None
        return {"kind": p.get("party_kind"), "verified": v is not None,
                "verified_fields": list(v.get("verified_fields", [])) if v else []}

    def independent_payers(self) -> list[str]:
        """Counterparty units that pass the independent-payer standard (part 2 section 3.2), one per linked group."""
        return sorted(self._net.independent_payers(self._net.paid_in))

    def cluster_parties(self) -> list[str]:
        return sorted(self._net.broad_parties)

    def linked(self, a: str, b: str) -> bool:
        return self._net.linked(a, b)

    def funding(self, drafts: list[RingDraft]) -> dict[str, list[dict]]:
        """Per allocation method (part 2 section 6), every payout with the sources that funded it. Payouts and
        contributions matched to a ring's own period are flagged `ring` (same_ring_period, section 7)."""
        from .funded_by import BOTH_ENDS, all_methods
        from .rings import plan
        pl = plan(self._net, self._rings(drafts)) if drafts else None
        out: dict[str, list[dict]] = {}
        for m, res in all_methods(self._net, rings=pl).items():
            rows = []
            for pid, pay in sorted(res.in_window().items()):
                rows.append({"id": pid, "unit": pay.unit, "amount": pay.amount, "date": pay.date,
                             "edges": [{"unit": e.src.unit, "kind": e.src.kind, "amount": e.amount, "ring": e.ring,
                                        "blind": e.src.kind in BOTH_ENDS} for e in pay.edges]})
            out[m] = rows
        return out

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
