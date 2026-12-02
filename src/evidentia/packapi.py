"""What a pack's own tool code receives (6.G8): the core's read tools for one case, and nothing else.

Pack code may import this module and plain computing modules only (`packs.audit_source`). It never sees the
ledger, the key store, files or the network.
"""

from __future__ import annotations

from collections.abc import Callable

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
