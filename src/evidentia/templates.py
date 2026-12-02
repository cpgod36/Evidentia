"""Fixed texts of the gate (part 8 section 2): written by people, shipped with the application version.

A template has slots `{}` for typed values and nothing else: no slot takes text. The gate fills the slots; the
scanner checks every byte outside them against this table.
"""

from __future__ import annotations

from dataclasses import dataclass

APP_VERSION = "1"


@dataclass(frozen=True)
class Template:
    id: str
    kind: str              # system | pack | policy | rows | claims | indicators | returns
    text: str

    @property
    def slots(self) -> int:
        return self.text.count("{}")


TEMPLATES = {t.id: t for t in (
    Template("system.investigate", "system",
             "You investigate one case. Every account, unit, device and transfer is named by an alias. Amounts are "
             "scaled and times are moved; compare them only with each other. Answer with tool calls and typed fields "
             "only; write no free text."),
    Template("system.challenge", "system",
             "You challenge the hypothesis of one case. Answer with tool calls and typed objections only."),
    Template("pack.indicator", "pack", "Indicator {} of typology {}: threshold {}."),
    Template("pack.lookalike", "pack", "Look-alike {} of typology {}."),
    Template("rows.flow", "rows", "Flow from {} to {}, hop {}, amount {}, count {}, rail {}, period {}, row {}."),
    Template("rows.netpos", "rows", "Unit {} in period {}: in {}, out {}, cumulative net {}, first in {}, row {}."),
    Template("rows.period", "rows", "Period {}: in {}, out {}, new payers {}, returning payers {}, row {}."),
    Template("rows.funding", "rows", "Payout {} to {} funded by {} ({}), amount {}, share {}, method {}, row {}."),
    Template("rows.counterparty", "rows", "Counterparty {} as {}: amount {}, count {}, round share {}, row {}."),
    Template("policy.name", "policy", "Threshold in force: {}."),
    Template("indicators.state", "indicators", "Indicator {} is {} at coverage {}."),
    Template("returns.check", "returns", "Returned: check {} failed at {}."),
)}
