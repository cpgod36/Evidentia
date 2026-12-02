"""The raw board of a pack on one cluster: what `score_typology` returns (part 3 section 2, part 5 section 1).

Every indicator is read by section 3.2 of part 6 on the pack's own measures and the core's predicates, at the
pack's canonical parameters and the thresholds of the case's policy; the agent sets none of them. Every
look-alike test is evaluated on the same values, and the look-alike's state follows 4.5 and 6.G9.
"""

from __future__ import annotations

from fractions import Fraction

from .claims import FALSE, NE, TRUE
from .detect import Settings, evaluate, indicator_state
from .packs import MET, NOT_EVALUABLE, Cmp, Pack, demoted, leaves, look_alike_state
from .rows import jsonable

STATE = {TRUE: MET, FALSE: "failed", NE: NOT_EVALUABLE}


def _first_leaf(expr) -> Cmp:
    return leaves(expr)[0]


def _coverage(expr, values: dict) -> Fraction | None:
    covs = [getattr(values.get(c.term.predicate), "coverage", None) for c in leaves(expr)]
    covs = [c for c in covs if c is not None]
    return min(covs) if covs else None


def _threshold(c: Cmp, policy_values: dict) -> str | None:
    name = c.policy_name()
    if name is None:
        return c.threshold
    return policy_values.get(name)


def _value(c: Cmp, values: dict):
    v = values.get(c.term.predicate)
    v = getattr(v, "value", v)
    if c.term.field and isinstance(v, dict):
        v = v.get(c.term.field)
    return jsonable(v)


def indicator_rows(pack: Pack, values: dict, policy_values: dict) -> list[dict]:
    """Coverage is judged against the policy's `coverage_min` (part 3 section 4)."""
    s = Settings(coverage_min=Fraction(policy_values.get("coverage_min", "0.7")))
    rows = []
    for iid, ind in pack.indicators.items():
        lead = _first_leaf(ind.expr)
        cov = _coverage(ind.expr, values)
        rows.append({"indicator_id": f"{pack.typology_id}:{iid}",
                     "state": indicator_state(pack, iid, values, policy_values, s),
                     "value": _value(lead, values), "threshold": _threshold(lead, policy_values),
                     "coverage": jsonable(cov), "is_core": ind.is_core})
    return rows


def look_alike_rows(pack: Pack, values: dict, policy_values: dict,
                    age_periods: int | None) -> tuple[list[dict], list[str]]:
    """One row per test and one (`test_id` = "all") per look-alike; and the look-alikes whose failed
    `demote_to_unclassified` test sends the cluster to "unclassified" (5.B6). A look-alike that covers a core
    indicator needs the policy's `coverage_positive` on every test (6.G9, 6.Q4)."""
    core_min = Fraction(policy_values.get("coverage_positive", "0.9"))
    core = {f"{pack.typology_id}:{i}" for i in pack.core_indicators()}
    rows, demote = [], []
    for lid, la in pack.look_alikes.items():
        tests = {t.id: evaluate(t.expr, values, policy_values) for t in la.tests}
        covs = {t.id: _coverage(t.expr, values) for t in la.tests}
        explains = sorted(la.explains)
        for t in la.tests:
            rows.append({"look_alike_id": lid, "test_id": t.id, "state": STATE[tests[t.id]], "explains": explains})
        state = look_alike_state(la, tests, coverages=covs, covers_core_ind=bool(core & set(la.explains)),
                                 coverage_core_min=core_min, age_periods=age_periods)
        rows.append({"look_alike_id": lid, "test_id": "all", "state": state, "explains": explains})
        if demoted(la, tests):
            demote.append(lid)
    return rows, demote
