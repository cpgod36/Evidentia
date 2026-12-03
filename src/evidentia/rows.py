"""Row types of the tools (part 3, section 2.2): columns, their S label and author, the key that orders rows."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from fractions import Fraction


@dataclass(frozen=True)
class Col:
    name: str
    s: int = 1
    author: str = "system"
    money: bool = False


@dataclass(frozen=True)
class RowType:
    name: str
    cols: tuple[Col, ...]
    key: tuple[str, ...]                        # 3.C10: rows are ordered by this, not by processing order
    money: str | None = None                    # the column "largest by money" uses (3.C5)

    def col(self, name: str) -> Col | None:
        return next((c for c in self.cols if c.name == name), None)


def _t(name, cols, key, money=None) -> RowType:
    out = []
    for c in cols:
        n, _, rest = c.partition(":")
        out.append(Col(n, s=2 if "S2" in rest else 1, author="external" if "ext" in rest else "system", money="$" in rest))
    return RowType(name, tuple(out), tuple(key), money)


ROW_TYPES = {t.name: t for t in (
    _t("R_flow", ["from_unit:S2", "to_unit:S2", "hop", "amount:$", "count", "first_at", "last_at", "rail", "resolved",
                  "circular_amount:$", "post_action", "period"], ("hop", "from_unit", "to_unit", "rail", "period"), "amount"),
    _t("R_funding", ["payout:S2", "payee_unit:S2", "method", "source:S2", "source_kind", "source_unit:S2", "amount:$", "share",
                     "reassigned", "source_at", "source_is_payee", "source_is_depositor"],
       ("method", "payout", "source", "source_kind", "reassigned"), "amount"),
    _t("R_netpos", ["unit:S2", "period", "in:$", "out:$", "cum_net:$", "first_in", "first_out", "is_depositor", "linked",
                    "circular_in:$"], ("unit", "period"), "in"),
    _t("R_cp", ["unit:S2", "role", "amount:$", "count", "round_count", "is_new", "is_repeat", "round_share", "verified_org",
                "linked", "purpose_category:ext"], ("unit", "role"), "amount"),
    _t("R_period", ["period", "in:$", "out:$", "new_payers", "returning_payers", "out_over_new_in", "net:$"], ("period",)),
    _t("R_link", ["ref_a:S2", "ref_b:S2", "kind", "public_id", "same_onboarding_group"], ("ref_a", "ref_b", "kind")),
    _t("R_member", ["ref:S2", "tier", "tier_noflow", "c", "families"], ("ref",)),
    _t("R_event", ["offset", "type", "id", "payload:S2"], ("offset",)),
    _t("R_attr", ["field", "value:S2"], ("field",)),
    _t("R_indicator", ["indicator_id", "state", "value", "threshold", "coverage", "is_core"], ("indicator_id",)),
    _t("R_lookalike", ["look_alike_id", "test_id", "state", "explains"], ("look_alike_id", "test_id")),
)}

READ_ONLY_ROWS = {"R_event", "R_attr", "R_indicator", "R_lookalike"}   # no predicate runs on them


def ratio_text(v: Fraction, places: int = 3) -> str:
    """A ratio as the catalogue writes it: a decimal string, cut down (never up) to `places` digits, so a coverage
    of 2/3 reads 0.666 and never looks larger than it was."""
    n = v.numerator * 10 ** places // v.denominator
    whole, part = divmod(n, 10 ** places)
    return f"{whole}.{part:0{places}d}".rstrip("0").rstrip(".") if part else str(whole)


def jsonable(v):
    """Values as they go into a hash: no floats, fractions as "n/d", dates as ISO."""
    if isinstance(v, Fraction):
        return str(v.numerator) if v.denominator == 1 else f"{v.numerator}/{v.denominator}"
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, dict):
        return {str(k): jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set, frozenset)):
        items = [jsonable(x) for x in v]
        return sorted(items, key=str) if isinstance(v, (set, frozenset)) else items
    return v


def sort_rows(rt: RowType, rows: list[dict]) -> list[dict]:
    def key(r):
        return tuple((r.get(k) is None, str(r.get(k)) if not isinstance(r.get(k), int) else "", r.get(k) if isinstance(r.get(k), int) else 0)
                     for k in rt.key)
    return sorted(rows, key=key)
