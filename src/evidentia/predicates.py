"""The closed catalogue of predicates (part 3, section 5) and the registry packs add to.

A predicate turns the full rows of one tool call into a value. Each one declares the tools it runs
on, what kind of value it gives, the least number of observations it needs (`n_min`), how unseen
data can move it (`direction`), and whether it can be put in a template (`khuon`, part 5).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction

VALUES = {"count", "money", "ratio", "ratio_interval", "series", "bool", "record", "time", "percentile", "score", "level"}
# up_only: more data only raises it; both: either way; both_ends: already judged at both ends (6.6);
# series_up: each point only rises, a trend either way; none: never evidence on its own.
DIRECTIONS = {"up_only", "both", "both_ends", "series_up", "none"}
KHUON = {"T", "Q", "R", "K"}
MONEY_ROWS = ("R_flow", "R_funding", "R_netpos", "R_cp", "R_period")


class NotEvaluable(Exception):
    """The value cannot be stated: too few observations, or valid ways of computing it disagree."""

    def __init__(self, why: str):
        super().__init__(why)
        self.why = why


@dataclass(frozen=True)
class PredicateSpec:
    name: str
    tools: tuple[str, ...]
    value: str
    n_min: int
    direction: str
    khuon: str
    pack: str | None = None


def _spec(name, tools, value, n_min, direction, khuon) -> PredicateSpec:
    return PredicateSpec(name, tuple(tools), value, n_min, direction, khuon)


ALL_ROWS = ("trace_funds", "source_of_funds", "counterparty_net_position", "find_shared_links", "counterparty_profile",
            "growth_curve", "flow_rhythm", "baseline_drift", "business_consistency", "resolve_cluster", "cluster_sensitivity",
            "customer_history", "score_typology")

CORE = {s.name: s for s in (
    _spec("count_distinct", ALL_ROWS, "count", 1, "up_only", "Q"),
    _spec("sum_amount", ("trace_funds", "source_of_funds", "counterparty_net_position", "counterparty_profile", "growth_curve"),
          "money", 1, "up_only", "Q"),
    _spec("ratio", (), "ratio", 0, "both", "T"),
    _spec("round_share", ("counterparty_profile",), "ratio", 20, "both", "T"),
    _spec("new_payer_series", ("growth_curve",), "series", 4, "series_up", "Q"),
    _spec("period_balance", ("growth_curve", "counterparty_net_position"), "series", 3, "both", "Q"),
    _spec("member_overlap", ("counterparty_net_position", "finding"), "ratio", 5, "both", "T"),
    _spec("net_winners", ("counterparty_net_position",), "count", 5, "both", "Q"),
    _spec("funded_by_share", ("source_of_funds",), "ratio_interval", 5, "both_ends", "T"),
    _spec("path_exists", ("trace_funds",), "bool", 1, "up_only", "R"),
    _spec("path_absent", ("trace_funds",), "bool", 1, "up_only", "R"),
    _spec("round_trip", ("trace_funds",), "ratio", 5, "up_only", "T"),
    _spec("event_alignment", ("flow_rhythm",), "ratio", 20, "both", "T"),
    _spec("payout_lag", ("flow_rhythm",), "time", 10, "both", "T"),
    _spec("shared_link", ("find_shared_links",), "count", 1, "up_only", "R"),
    _spec("drift", ("baseline_drift",), "score", 1, "both", "T"),
    _spec("volume_vs_declared", ("business_consistency",), "ratio", 1, "up_only", "T"),
    _spec("peer_percentile", ("counterparty_profile", "baseline_drift"), "percentile", 30, "both", "T"),
    _spec("cluster_robust", ("cluster_sensitivity",), "bool", 0, "none", "T"),
    _spec("finding_attr", ("finding",), "record", 1, "both", "T"),
    _spec("external_category", ("counterparty_profile",), "ratio", 5, "both", "K"),
    _spec("regularity", ("counterparty_net_position", "trace_funds"), "ratio", 3, "both", "T"),
    _spec("dwell_time", ("source_of_funds", "trace_funds"), "time", 10, "both", "T"),
    _spec("partner_reported", ("partner_answer",), "level", 0, "none", "K"),
)}

#: built in this round; the others are refused by the schema check until their tool exists
IMPLEMENTED = {"count_distinct", "sum_amount", "ratio", "round_share", "new_payer_series", "period_balance", "net_winners",
               "funded_by_share", "path_exists", "path_absent", "round_trip", "shared_link", "external_category"}


class PackRejected(Exception):
    pass


class Registry:
    """Core predicates plus the ones packs add, named `<pack>:<name>` (section 5, 3.T32)."""

    def __init__(self):
        self.specs: dict[str, PredicateSpec] = dict(CORE)

    def add_pack(self, pack: str, entries: dict[str, dict]) -> None:
        new: dict[str, PredicateSpec] = {}
        for name, e in entries.items():
            if ":" not in name or name.split(":", 1)[0] != pack:
                raise PackRejected(f"{name}: a pack predicate is named <pack>:<name>")
            if name.split(":", 1)[1] in CORE or name in self.specs:
                raise PackRejected(f"{name}: redefines a predicate that exists")
            missing = [k for k in ("tools", "value", "n_min", "direction", "khuon") if k not in e]
            if missing:
                raise PackRejected(f"{name}: missing {', '.join(missing)}")
            if e["value"] not in VALUES or e["direction"] not in DIRECTIONS or e["khuon"] not in KHUON:
                raise PackRejected(f"{name}: unknown value, direction or khuon")
            new[name] = PredicateSpec(name, tuple(e["tools"]), e["value"], int(e["n_min"]), e["direction"], e["khuon"], pack)
        self.specs.update(new)

    def get(self, name: str) -> PredicateSpec | None:
        return self.specs.get(name)


# ---------- values on rows ----------

def _num(v) -> Fraction:
    return Fraction(v)


def count_distinct(rows: list[dict], args: dict, meta: dict) -> int:
    col = args["column"]
    vals = {r[col] for r in rows if r.get(col) is not None}
    if len(rows) < 1:
        raise NotEvaluable("n_min")
    return len(vals)


def sum_amount(rows: list[dict], args: dict, meta: dict) -> int:
    col = args.get("column", "amount")
    return sum(int(r[col]) for r in rows if r.get(col) is not None)


def round_share(rows: list[dict], args: dict, meta: dict) -> Fraction:
    n = sum(r["count"] for r in rows)
    if n < 20:
        raise NotEvaluable("n_min")
    return Fraction(sum(r["round_count"] for r in rows), n)


def _series(rows: list[dict], col: str, n_min: int) -> list[tuple[int, Fraction]]:
    by: dict[int, Fraction] = defaultdict(Fraction)
    for r in rows:
        by[r["period"]] += _num(r[col])
    if len(by) < n_min:
        raise NotEvaluable("n_min")
    return sorted(by.items())


def new_payer_series(rows: list[dict], args: dict, meta: dict) -> list[tuple[int, Fraction]]:
    return _series(rows, "new_payers", 4)


def period_balance(rows: list[dict], args: dict, meta: dict) -> list[tuple[int, Fraction]]:
    """Per period, money in minus money out (of the cluster, or summed over the rows kept)."""
    by: dict[int, Fraction] = defaultdict(Fraction)
    for r in rows:
        by[r["period"]] += _num(r["in"]) - _num(r["out"])
    if len(by) < 3:
        raise NotEvaluable("n_min")
    return sorted(by.items())


def net_winners(rows: list[dict], args: dict, meta: dict) -> int:
    """Depositors whose cumulative position ends above zero: how many (`measure: count`) or by how much (`amount`)."""
    last: dict[str, dict] = {}
    for r in sorted(rows, key=lambda r: (r["unit"], r["period"])):
        last[r["unit"]] = r
    payers = [r for r in last.values() if r["first_in"] is not None]
    if len(payers) < 5:
        raise NotEvaluable("n_min")
    win = [r for r in payers if int(r["cum_net"]) > 0]
    return sum(int(r["cum_net"]) for r in win) if args.get("measure") == "amount" else len(win)


def _matches(row: dict, conds: list[dict]) -> bool:
    from .claims import cond_holds  # one definition of a condition, shared with `filter`
    return all(cond_holds(row, c) for c in conds)


def funded_by_share(rows: list[dict], args: dict, meta: dict) -> dict[str, tuple[Fraction, Fraction]]:
    """Per method, (low, high) share of the payouts kept whose sources satisfy `args.source` (6.6)."""
    out: dict[str, tuple[Fraction, Fraction]] = {}
    by: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by[r["method"]].append(r)
    for method, rs in sorted(by.items()):
        payouts = {r["payout"] for r in rs}
        payees = {r["payee_unit"] for r in rs}
        if len(payouts) < 5 or len(payees) < 3:
            raise NotEvaluable("n_min")
        total = sum(int(r["amount"]) for r in rs)
        maybe = sum(int(r["amount"]) for r in rs if r["source_kind"] in ("unresolved", "opening_balance"))
        yes = sum(int(r["amount"]) for r in rs if r["source_kind"] not in ("unresolved", "opening_balance")
                  and _matches(r, args.get("source", [])))
        if not total:
            raise NotEvaluable("empty")
        out[method] = (Fraction(yes, total), Fraction(yes + maybe, total))
    if not out:
        raise NotEvaluable("empty")
    return out


def path_found(rows: list[dict], args: dict, meta: dict) -> bool:
    """A path from the traced end to `args.to` (a unit) among the rows kept."""
    to = args["to"]
    return any(r["to_unit"] == to or r["from_unit"] == to for r in rows if r.get("resolved"))


def round_trip(rows: list[dict], args: dict, meta: dict) -> Fraction:
    """Share of the money traced that came back to the cluster as circulating money."""
    n = sum(r["count"] for r in rows)
    if n < 5:
        raise NotEvaluable("n_min")
    total = sum(int(r["amount"]) for r in rows)
    if not total:
        raise NotEvaluable("empty")
    return Fraction(sum(int(r["circular_amount"] or 0) for r in rows), total)


def shared_link(rows: list[dict], args: dict, meta: dict) -> int:
    return len(rows)


def external_category(rows: list[dict], args: dict, meta: dict) -> Fraction:
    """Share of money with this category (7.3): only on transfers the cluster started, or when at least
    n_payers independent payers wrote it."""
    cat = args["category"]
    mine = [r for r in rows if r.get("purpose_category") == cat]
    started_by_cluster = any(r["role"] in ("payee", "both") for r in mine)
    if not started_by_cluster and meta.get("independent_by_category", {}).get(cat, 0) < meta.get("n_payers", 5):
        raise NotEvaluable("anti_slander")
    total = sum(int(r["amount"]) for r in rows)
    if not total:
        raise NotEvaluable("empty")
    return Fraction(sum(int(r["amount"]) for r in mine), total)


COMPUTE = {
    "count_distinct": count_distinct, "sum_amount": sum_amount, "round_share": round_share,
    "new_payer_series": new_payer_series, "period_balance": period_balance, "net_winners": net_winners,
    "funded_by_share": funded_by_share, "path_exists": path_found, "path_absent": path_found, "round_trip": round_trip,
    "shared_link": shared_link, "external_category": external_category,
}
