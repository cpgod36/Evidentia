"""Typed claims (part 3, sections 3, 4 and 7.2): schema, claim_id, three-valued logic, the coverage rule, taint.

A claim never carries a number the agent computed. Each leaf names a recorded tool call; its value is
computed again here on the *full* result of that call.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from fractions import Fraction
from math import factorial

from .canon import content_hash
from .predicates import COMPUTE, IMPLEMENTED, NotEvaluable, PredicateSpec, Registry
from .rows import READ_ONLY_ROWS, ROW_TYPES, jsonable

OPERATORS = (">=", "<=", "=", "in", "exists", "absent", "trend_up", "trend_down")
FILTER_OPS = ("=", "!=", ">=", "<=", "in")
NEEDS_THRESHOLD = (">=", "<=", "=", "in", "trend_up", "trend_down")
SENSITIVE_OPS = ("absent", "<=", "=", "in", "trend_down")
COMPUTED = ("external_tainted", "coverage", "n_tried", "state", "claim_id")
MAX_LEAVES, MAX_DEPTH = 4, 2
TRUE, FALSE, NE = "true", "false", "not_evaluable"
#: the row type each tool returns
TOOL_ROWS = {"trace_funds": "R_flow", "source_of_funds": "R_funding", "counterparty_net_position": "R_netpos",
             "counterparty_profile": "R_cp", "growth_curve": "R_period", "find_shared_links": "R_link",
             "resolve_cluster": "R_member", "get_case": "R_event", "get_entity": "R_attr",
             "score_typology": "R_indicator"}


@dataclass
class Step:
    """A recorded tool call as the checker sees it, after replay."""
    step_id: str
    case_id: str
    tool: str
    params: dict
    offset: int
    status: str
    rows: list[dict] = field(default_factory=list)
    meta: dict = field(default_factory=dict)


@dataclass
class Policy:
    coverage_min: Fraction = Fraction(70, 100)
    coverage_positive: Fraction = Fraction(90, 100)
    coverage_unit_cap: Fraction = Fraction(5, 100)
    coverage_n_min: int = 10
    values: dict = field(default_factory=dict)          # policy.<name> used in thresholds and filters

    def ref(self, name: str):
        if name not in self.values:
            raise KeyError(name)
        return self.values[name]


@dataclass
class Context:
    """How the claim is used. `clearing`: it lowers suspicion (override down, look-alike, novel_legit,
    or contradicts a suspicious hypothesis). `positive`: it is offered as positive evidence."""
    clearing: bool = False
    positive: bool = False
    standard: dict[str, dict] = field(default_factory=dict)   # tool -> the pack's standard params


@dataclass
class Result:
    state: str
    tainted: bool = False
    coverage: Fraction | None = None
    why: list[str] = field(default_factory=list)
    scope_gap_refs: list[str] = field(default_factory=list)
    value: object = None


# ---------- 3.V1: schema ----------

def leaves(expr: dict) -> list[dict]:
    if "predicate" in expr:
        return [expr]
    if expr.get("op") == "ratio":
        return [expr["num"], expr["den"]]
    return [x for a in expr.get("args", []) for x in leaves(a)]


def depth(expr: dict) -> int:
    if "predicate" in expr:
        return 0
    if expr.get("op") == "ratio":
        return 1
    return 1 + max((depth(a) for a in expr.get("args", [])), default=0)


def _num(v, policy: Policy | None = None) -> Fraction:
    if isinstance(v, str) and v.startswith("policy."):
        if policy is None:
            raise KeyError(v)
        return Fraction(str(policy.ref(v[7:])))
    if isinstance(v, bool) or not isinstance(v, (int, str, Fraction)):
        raise TypeError(f"not a number: {v!r}")
    return Fraction(v)


def validate(claim: dict, step_of: Callable[[str], Step | None], reg: Registry, case_id: str,
             policy: Policy | None = None) -> list[str]:
    """Every problem, not the first (3.V1, 3.V2). Codes look like `V1:<what>` and `V2:<what>`."""
    errs: list[str] = []
    if not isinstance(claim, dict):
        return ["V1:not_a_claim"]
    errs += [f"V1:computed_field:{k}" for k in COMPUTED if k in claim]
    if claim.get("stance") not in ("supports", "contradicts"):
        errs.append("V1:stance")
    expr = claim.get("expr")
    if not isinstance(expr, dict):
        return errs + ["V1:expr"]
    errs += _shape(expr, inside_ratio=False)
    if errs:
        return errs
    if len(leaves(expr)) > MAX_LEAVES:
        errs.append("V1:too_many_leaves")
    if depth(expr) > MAX_DEPTH:
        errs.append("V1:too_deep")
    for leaf in leaves(expr):
        errs += _leaf(leaf, step_of, reg, case_id, policy)
    if expr.get("op") == "ratio":
        errs += _threshold(expr["operator"], expr.get("threshold"), "ratio", policy)
    return errs


def _shape(e, inside_ratio: bool) -> list[str]:
    if not isinstance(e, dict):
        return ["V1:node"]
    if "predicate" in e:
        if inside_ratio and ("operator" in e or "threshold" in e):
            return ["V1:leaf_in_ratio_has_operator"]
        if not inside_ratio and "operator" not in e:
            return ["V1:leaf_without_operator"]
        return []
    op = e.get("op")
    if op == "ratio":
        if "operator" not in e or "num" not in e or "den" not in e:
            return ["V1:ratio_shape"]
        if e["operator"] not in (">=", "<=", "=", "in"):
            return ["V1:ratio_operator"]
        return _shape(e["num"], True) + _shape(e["den"], True)
    if op in ("all", "any"):
        args = e.get("args")
        if not isinstance(args, list) or not args:
            return ["V1:args"]
        return [x for a in args for x in _shape(a, False)]
    return [f"V1:operator:{op}"]                       # includes `not` (3.Q4)


def _threshold(op: str, th, kind: str, policy: Policy | None) -> list[str]:
    if op not in OPERATORS:
        return [f"V1:operator:{op}"]
    if op not in NEEDS_THRESHOLD:
        return [] if th is None else ["V1:threshold_not_allowed"]
    try:
        if op == "in":
            if not (isinstance(th, list) and len(th) == 2):
                return ["V1:threshold"]
            a, b = _num(th[0], policy), _num(th[1], policy)
            return [] if a <= b else ["V1:threshold"]
        _num(th, policy)
    except (ValueError, TypeError, KeyError, ZeroDivisionError):
        return ["V1:threshold"]
    return []


def _leaf(leaf: dict, step_of, reg: Registry, case_id: str, policy: Policy | None) -> list[str]:
    errs: list[str] = []
    spec = reg.get(leaf.get("predicate", ""))
    if spec is None or spec.name == "ratio":
        return [f"V1:predicate:{leaf.get('predicate')}"]
    if spec.pack is None and spec.name not in IMPLEMENTED:
        return [f"V1:predicate_not_available:{spec.name}"]
    args = leaf.get("args", {})
    if not isinstance(args, dict):
        errs.append("V1:args")
    step = step_of(leaf.get("tool_call_ref", "")) if isinstance(leaf.get("tool_call_ref"), str) else None
    if step is None or step.case_id != case_id:
        return errs + ["V2:tool_call_ref"]
    if step.status != "ok" or step.tool not in spec.tools:
        return errs + ["V2:tool_call_ref"]
    rt = ROW_TYPES.get(TOOL_ROWS.get(step.tool, ""))
    if rt is None or rt.name in READ_ONLY_ROWS:
        return errs + ["V1:row_type"]
    for c in leaf.get("filter", []) or []:
        if not isinstance(c, dict) or rt.col(c.get("column", "")) is None or c.get("operator") not in FILTER_OPS:
            errs.append("V1:filter")
    if isinstance(args, dict) and "column" in args and rt.col(args["column"]) is None:
        errs.append("V1:args.column")
    if "operator" in leaf:
        op = leaf["operator"]
        errs += _threshold(op, leaf.get("threshold"), spec.value, policy)
        if spec.name == "path_exists" and op != "exists" or spec.name == "path_absent" and op != "absent":
            errs.append("V1:operator_for_predicate")
        if spec.value == "ratio_interval" and op not in (">=", "<="):
            errs.append("V1:operator_for_predicate")
        if spec.value != "series" and op in ("trend_up", "trend_down"):
            errs.append("V1:operator_for_predicate")
    return errs


# ---------- claim_id ----------

def canonical_expr(expr: dict, step_of: Callable[[str], Step | None]) -> dict:
    """tool_call_ref replaced by (tool, params), branches of all/any sorted, numbers in one form (3.1)."""
    def num(v):
        if isinstance(v, list):
            return [num(x) for x in v]
        if isinstance(v, str) and v.startswith("policy."):
            return v
        try:
            return jsonable(_num(v))
        except (ValueError, TypeError, ZeroDivisionError):
            return v

    def go(e):
        if "predicate" in e:
            step = step_of(e["tool_call_ref"])
            out = {"predicate": e["predicate"], "args": jsonable(e.get("args", {})),
                   "call": {"tool": step.tool, "params": jsonable(step.params)} if step else e["tool_call_ref"],
                   "filter": sorted((jsonable({**c, "value": num(c["value"])}) for c in e.get("filter", []) or []), key=content_hash)}
            if "operator" in e:
                out["operator"], out["threshold"] = e["operator"], num(e.get("threshold"))
            return out
        if e["op"] == "ratio":
            return {"op": "ratio", "num": go(e["num"]), "den": go(e["den"]), "operator": e["operator"], "threshold": num(e.get("threshold"))}
        return {"op": e["op"], "args": sorted((go(a) for a in e["args"]), key=content_hash)}

    return go(expr)


def claim_id(claim: dict, step_of: Callable[[str], Step | None]) -> str:
    return content_hash(canonical_expr(claim["expr"], step_of))


# ---------- filters ----------

def _cmp_value(v, policy: Policy | None, window: dict | None):
    if isinstance(v, str):
        if v == "window_start" and window:
            return window.get("from")
        if v == "window_end" and window:
            return window.get("to")
        if v.startswith("policy.") and policy:
            return policy.ref(v[7:])
    return v


def cond_holds(row: dict, c: dict, policy: Policy | None = None, window: dict | None = None) -> bool:
    x, op, v = row.get(c["column"]), c["operator"], c["value"]
    v = [_cmp_value(a, policy, window) for a in v] if isinstance(v, list) else _cmp_value(v, policy, window)
    if op == "=":
        return x == v
    if op == "!=":
        return x != v
    if op == "in":
        return x in v
    if x is None:
        return False
    try:
        a, b = Fraction(str(x)) if not isinstance(x, int) else Fraction(x), Fraction(str(v)) if not isinstance(v, int) else Fraction(v)
    except (ValueError, TypeError):
        a, b = str(x), str(v)
    return a >= b if op == ">=" else a <= b


# ---------- coverage (4.2) ----------

def coverage(visible: dict[str, int], blind: int, cap: Fraction = Fraction(5, 100)) -> Fraction | None:
    """Σ min(seen_i, cap × A) ÷ (that + blind). The cap is for visible counterparties only (3.Q1)."""
    a = sum(visible.values()) + blind
    if a <= 0:
        return None
    seen = sum(min(Fraction(v), cap * a) for v in visible.values())
    return seen / (seen + blind) if seen + blind else None


# ---------- trends (3.Q10) ----------

def _mahonian(n: int) -> list[int]:
    """Number of permutations of n items with k inversions, k = 0..n(n-1)/2."""
    row = [1]
    for m in range(1, n + 1):
        new = [0] * (len(row) + m - 1)
        for k, c in enumerate(row):
            for j in range(m):
                new[k + j] += c
        row = new
    return row


def kendall_p_up(ys: list[Fraction]) -> Fraction:
    """One-sided P(S >= observed) under no trend, exact, x strictly increasing. Ties count 0 in S."""
    n = len(ys)
    s = sum((ys[j] > ys[i]) - (ys[j] < ys[i]) for i in range(n) for j in range(i + 1, n))
    big = n * (n - 1) // 2
    inv_max = (big - s) // 2                              # S = big - 2*inversions
    counts = _mahonian(n)
    return Fraction(sum(counts[: inv_max + 1]), factorial(n))


def theil_sen(points: list[tuple[int, Fraction]]) -> Fraction:
    slopes = sorted(Fraction(y2 - y1, x2 - x1) for i, (x1, y1) in enumerate(points) for (x2, y2) in points[i + 1:])
    m = len(slopes)
    return slopes[m // 2] if m % 2 else (slopes[m // 2 - 1] + slopes[m // 2]) / 2


def _median(xs: list[Fraction]) -> Fraction:
    s = sorted(xs)
    m = len(s)
    return s[m // 2] if m % 2 else (s[m // 2 - 1] + s[m // 2]) / 2


def trend(points: list[tuple[int, Fraction]], up: bool, threshold: Fraction) -> str:
    """Theil-Sen slope with the right sign, Kendall one-sided p <= 0.05, at least 5 periods, and a relative
    change per period of at least `threshold` (slope / median of |y|)."""
    if len(points) < 5:
        return NE
    ys = [y if up else -y for _, y in points]
    slope = theil_sen([(x, y) for (x, _), y in zip(points, ys, strict=True)])
    scale = _median([abs(y) for _, y in points])
    if scale == 0:
        return NE
    ok = slope > 0 and kendall_p_up(ys) <= Fraction(5, 100) and slope / scale >= threshold
    return TRUE if ok else FALSE


# ---------- evaluation ----------

def compare(value, op: str, th, policy: Policy | None) -> str:
    if op == "exists":
        return TRUE if value else FALSE
    if op == "absent":
        return FALSE if value else TRUE
    if isinstance(value, dict):                            # ratio_interval: per method, (low, high)
        seen = [compare(x, op, th, policy) == TRUE for lo_hi in value.values() for x in lo_hi]
        return TRUE if all(seen) else FALSE if not any(seen) else NE
    if isinstance(value, list):                            # a series
        if op in ("trend_up", "trend_down"):
            return trend([(k, Fraction(v)) for k, v in value], op == "trend_up", _num(th, policy))
        states = [compare(v, op, th, policy) for _, v in value]
        return TRUE if all(s == TRUE for s in states) else FALSE
    v = Fraction(value)
    if op == "in":
        return TRUE if _num(th[0], policy) <= v <= _num(th[1], policy) else FALSE
    t = _num(th, policy)
    return TRUE if (v >= t if op == ">=" else v <= t if op == "<=" else v == t) else FALSE


def sensitive(spec: PredicateSpec, op: str | None) -> bool:
    """4.1: unseen data could turn it from true to false."""
    if spec.direction == "both":
        return True                                        # 3.Q5
    if spec.direction == "series_up" and op in ("trend_up", "trend_down"):
        return True
    return op in SENSITIVE_OPS                             # path_absent only takes `absent`


def combine(op: str, states: list[str]) -> str:
    if op == "all":
        return FALSE if FALSE in states else NE if NE in states else TRUE
    return TRUE if TRUE in states else NE if NE in states else FALSE


class Evaluator:
    def __init__(self, reg: Registry, step_of: Callable[[str], Step | None], policy: Policy | None = None):
        self.reg, self.step_of, self.policy = reg, step_of, policy or Policy()

    def claim(self, claim: dict, ctx: Context | None = None) -> Result:
        ctx = ctx or Context()
        r = self._node(claim["expr"], ctx)
        if r.tainted and ctx.clearing and r.state != NE:
            r.why.append("tainted_clearing")               # 7.2: a tainted claim only supports a suspicion
            r.state = NE
        return r

    # one leaf, its raw value (inside a ratio) or its state
    def _value(self, leaf: dict) -> tuple[object, Step, PredicateSpec, bool]:
        spec = self.reg.get(leaf["predicate"])
        step = self.step_of(leaf["tool_call_ref"])
        rows = [r for r in step.rows if not r.get("post_action")]          # 1.2: flagged money is left out
        conds = leaf.get("filter", []) or []
        rows = [r for r in rows if all(cond_holds(r, c, self.policy, step.params.get("window")) for c in conds)]
        rt = ROW_TYPES[TOOL_ROWS[step.tool]]
        used = {c["column"] for c in conds} | ({leaf["args"]["column"]} if "column" in leaf.get("args", {}) else set())
        tainted = (spec.name == "external_category" or bool(step.meta.get("tainted"))
                   or any(rt.col(c) is not None and rt.col(c).author == "external" for c in used))
        if not rows and spec.name not in ("path_exists", "path_absent") and leaf.get("operator") not in ("exists", "absent"):
            raise NotEvaluable("empty")
        meta = {**step.meta}
        return COMPUTE[spec.name](rows, leaf.get("args", {}), meta), step, spec, tainted

    def _cover(self, steps: list[Step], ctx: Context, res: Result) -> None:
        """4.1 for a sensitive part of a clearing claim."""
        for st in steps:
            std = ctx.standard.get(st.tool, {})
            w, sw = st.params.get("window") or {}, std.get("window") or {}
            if sw and (str(w.get("from") or "") > str(sw.get("from") or "") or str(w.get("to") or "~") < str(sw.get("to") or "~")):
                res.why.append("narrower_than_standard")
            if int(st.params.get("max_hops", 0) or 0) < int(std.get("max_hops", 0) or 0):
                res.why.append("fewer_hops_than_standard")
            cov = st.meta.get("coverage")
            c = coverage(cov["visible"], cov["blind"], self.policy.coverage_unit_cap) if cov else None
            res.coverage = c if res.coverage is None or (c is not None and c < res.coverage) else res.coverage
            if c is None or c < self.policy.coverage_min or len(cov["visible"]) < self.policy.coverage_n_min:
                res.why.append("coverage")
                res.scope_gap_refs += st.meta.get("scope_gaps", [])
            elif ctx.positive and c < self.policy.coverage_positive:
                res.why.append("coverage_positive")
        if res.why:
            res.state = NE

    def _node(self, e: dict, ctx: Context) -> Result:
        if "predicate" in e:
            try:
                value, step, spec, tainted = self._value(e)
            except NotEvaluable as x:
                return Result(NE, why=[x.why])
            res = Result(compare(value, e["operator"], e.get("threshold"), self.policy), tainted=tainted, value=value)
            if ctx.clearing and sensitive(spec, e["operator"]) and res.state == TRUE:
                self._cover([step], ctx, res)
            return res
        if e["op"] == "ratio":
            try:
                num, s1, p1, t1 = self._value(e["num"])
                den, s2, p2, t2 = self._value(e["den"])
            except NotEvaluable as x:
                return Result(NE, why=[x.why])
            if any(isinstance(v, (dict, list, bool)) for v in (num, den)) or Fraction(den) == 0:
                return Result(NE, tainted=t1 or t2, why=["ratio"])
            value = Fraction(num) / Fraction(den)
            res = Result(compare(value, e["operator"], e.get("threshold"), self.policy), tainted=t1 or t2, value=value)
            sens = e["operator"] in SENSITIVE_OPS or "both" in (p1.direction, p2.direction) or (
                e["operator"] == ">=" and p2.direction == "up_only")
            if ctx.clearing and sens and res.state == TRUE:
                self._cover([s1, s2], ctx, res)
            return res
        parts = [self._node(a, ctx) for a in e["args"]]
        out = Result(combine(e["op"], [p.state for p in parts]), tainted=any(p.tainted for p in parts))
        covs = [p.coverage for p in parts if p.coverage is not None]
        out.coverage = min(covs) if covs else None
        out.why = [w for p in parts for w in p.why]
        out.scope_gap_refs = sorted({g for p in parts for g in p.scope_gap_refs})
        return out
