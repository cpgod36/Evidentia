"""Discriminating power (part 5 section 6): a claim normalised (6.2), run on the reference set at the same age (6.1),
counted per reference type (6.3). The rule that turns the counts into "discriminates or not" is
`decision.discriminates`; the counts stay with the checker (5.Q7, 3.Q8).

Normalising a claim:

    identifier       a role of the cluster (`ROLES`); a tool parameter may only name the case's own cluster (`core`)
    date, period     periods counted back from the cluster's current period
    money            a share of what unlinked payers paid in, in the window of the call
    count            a share of the number of unlinked payers, in the window of the call
    = or in on an absolute quantity, a predicate marked K: not normalisable
    policy.<name>, window_start, window_end: kept

Running it on a reference cluster puts the cluster's own roles, periods and scale back in.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from fractions import Fraction

from .claims import FALSE, NE, TOOL_ROWS, TRUE, Context, Evaluator, Policy, Step, leaves
from .predicates import Registry
from .rows import ROW_TYPES
from .tools import Toolbox, ToolError, indicator_state
from .world import period_of

ROLES = ("core", "extended", "new_payer", "returning_payer", "depositor", "net_winner", "verified_org", "operator",
         "ring_member", "external_in_network", "external_out")
ID_PARAMS = ("ref", "cluster", "payouts_of")
TIME_COLS = ("first_at", "last_at", "source_at", "first_in", "first_out")
COUNT_COLS = ("count", "round_count", "new_payers", "returning_payers")
KEPT = ("window_start", "window_end")
EPOCH = date(1970, 1, 5)


class NotNormal(Exception):
    """The claim cannot be put in the common form, so it is not valid as discriminating evidence (6.2)."""

    def __init__(self, why: str):
        super().__init__(why)
        self.why = why


def _kept(v) -> bool:
    return isinstance(v, str) and (v in KEPT or v.startswith("policy."))


def _day(v) -> date:
    return date.fromisoformat(str(v)[:10])


# ---------- a cluster as normalisation sees it ----------

@dataclass
class Frame:
    """One cluster at one offset: its current period, its roles and its scale."""
    tb: Toolbox
    case_id: str
    offset: int
    period_days: int

    def __post_init__(self):
        self.case = self.tb.case(self.case_id, self.offset)
        self.net = self.tb.network(self.case, self.offset)
        self.current = period_of(self.net.w.today, self.period_days)
        self._roles: dict[str, str] | None = None

    # roles
    def roles(self) -> dict[str, str]:
        """unit -> its role: the narrowest that fits, tried in this order: core, extended, external_in_network or
        external_out, verified_org, net_winner, depositor, new_payer or returning_payer. A unit with none (a payee
        that is not a depositor) has no role. `operator` and `ring_member` are not computed yet, so a claim that
        names one is not normalisable."""
        if self._roles is not None:
            return self._roles
        net, w = self.net, self.net.w
        out: dict[str, str] = {self.case.cluster_id: "core"} if self.case.cluster_id else {}
        for a in sorted(self.case.accounts):
            out.setdefault(a, "core")
            if w.holder(a):
                out.setdefault(w.holder(a), "core")
        for a, tier in sorted(net.tier.items()):
            if tier != "core":
                out.setdefault(net.unit(a) or a, "extended")
        pos = net.positions_at(None)
        end = max((f.at for f in net.paid_in + net.paid_out), default=0)
        payers = {net.unit(f.frm) for f in net.paid_in} - {None}
        payees = {net.unit(f.to) for f in net.paid_out} - {None}
        for u in sorted(payers | payees):
            if u in out:
                continue
            p = pos.get(u, {})
            ps = net.unit_parties(u) if u in net.clusters else ({u} if u in w.parties else set())
            if u not in w.parties and u not in net.clusters:
                out[u] = "external_in_network" if u in payers else "external_out"
            elif any(w.parties.get(x, {}).get("party_kind") == "organization" and w.verified_at(x, end) for x in ps):
                out[u] = "verified_org"
            elif p.get("depositor") and p.get("net", 0) > 0:
                out[u] = "net_winner"
            elif p.get("depositor"):
                out[u] = "depositor"
            elif u in payers:
                first = net.first_paid.get(u)
                new = first is not None and period_of(_day_us(first), self.period_days) == self.current
                out[u] = "new_payer" if new else "returning_payer"
        self._roles = out
        return out

    def members(self, role: str) -> list[str]:
        return sorted(u for u, r in self.roles().items() if r == role)

    # periods
    def back(self, d: date) -> int:
        return self.current - period_of(d, self.period_days)

    def date_back(self, n: int, edge: str) -> str:
        start = EPOCH + timedelta(days=(self.current - n) * self.period_days)
        return (start if edge == "from" else start + timedelta(days=self.period_days - 1)).isoformat()

    # scale
    def scale(self, params: dict) -> tuple[int, int]:
        """What unlinked payers paid in, and how many there were, in the window of a call (6.2)."""
        try:
            a, b = self.tb._window(self.case, params)
        except ToolError as e:
            raise NotNormal("window") from e
        money, payers = 0, set()
        for f in self.net.paid_in:
            u = self.net.unit(f.frm)
            if u is None or (a and f.date < a) or (b and f.date > b) or self.net.linked_to_cluster(u):
                continue
            money += f.amount
            payers.add(u)
        return money, len(payers)


def _day_us(us: int) -> date:
    return date(1970, 1, 1) + timedelta(microseconds=us)


# ---------- 6.2: to the common form and back ----------

@dataclass(frozen=True)
class Template:
    """A claim in the common form: the claim with its numbers and names replaced, and each call's tool and params."""
    claim: dict
    calls: dict[str, tuple[str, dict]]


def _role(fr: Frame, ref) -> str:
    r = fr.roles().get(str(ref))
    if r is None:
        raise NotNormal("no_role")
    return r


def _params(tool: str, params: dict, fr: Frame) -> dict:
    out = {}
    for k, v in params.items():
        if k in ID_PARAMS:
            if _role(fr, v) != "core":
                raise NotNormal("identifier_in_params")
            out[k] = {"$role": "core", "$as": "account" if k == "ref" and str(v) in fr.case.accounts else "cluster"}
        elif k == "window":
            out[k] = {e: {"$back": fr.back(_day(x))} for e, x in (v or {}).items() if x}
        else:
            out[k] = v
    return out


def _share(x, scale: int) -> dict:
    if scale == 0:
        raise NotNormal("no_payers")
    return {"$share": str(Fraction(x) / scale)}


def _cond(c: dict, tool: str, fr: Frame, scale: tuple[int, int]) -> dict:
    rt = ROW_TYPES[TOOL_ROWS[tool]]
    col, op, v = c["column"], c["operator"], c["value"]
    meta = rt.col(col)
    if _kept(v) or (isinstance(v, list) and all(_kept(x) for x in v)):
        return dict(c)
    if meta is not None and meta.s == 2:
        if op not in ("=", "in"):
            raise NotNormal("identifier")
        refs = v if isinstance(v, list) else [v]
        return {"column": col, "operator": "in", "value": sorted({"$" + _role(fr, x) for x in refs})}
    if meta is not None and (meta.money or col in COUNT_COLS):
        if op in ("=", "in"):
            raise NotNormal("absolute_equality")
        return {"column": col, "operator": op, "value": _share(v, scale[0] if meta.money else scale[1])}
    if col in TIME_COLS:
        vs = [{"$back": fr.back(_day(x)), "$edge": "from" if op == ">=" else "to"} for x in (v if isinstance(v, list) else [v])]
        return {"column": col, "operator": op, "value": vs if isinstance(v, list) else vs[0]}
    if col == "period":
        vs = [{"$period": fr.current - int(x)} for x in (v if isinstance(v, list) else [v])]
        return {"column": col, "operator": op, "value": vs if isinstance(v, list) else vs[0]}
    return dict(c)


def _scale_kind(leaf: dict, spec) -> int:
    money = spec.value == "money" or spec.name == "period_balance" or (
        spec.name == "net_winners" and leaf.get("args", {}).get("measure") == "amount")
    return 0 if money else 1


def normalise(claim: dict, step_of: Callable[[str], Step | None], fr: Frame, reg: Registry) -> Template:
    """6.2. `step_of` gives each call's tool and params (no replay needed)."""
    calls: dict[str, tuple[str, dict]] = {}
    scales: dict[str, tuple[int, int]] = {}
    for leaf in leaves(claim["expr"]):
        s = step_of(leaf["tool_call_ref"])
        if s is None:
            raise NotNormal("no_step")
        if s.step_id not in calls:
            calls[s.step_id] = (s.tool, _params(s.tool, s.params, fr))
            scales[s.step_id] = fr.scale(s.params)

    def node(e: dict, in_ratio: bool) -> dict:
        if "predicate" in e:
            spec = reg.get(e["predicate"])
            if spec.khuon == "K":
                raise NotNormal("K")
            sid = e["tool_call_ref"]
            out = {**e, "filter": [_cond(c, calls[sid][0], fr, scales[sid]) for c in e.get("filter") or []]}
            if not e.get("filter"):
                out.pop("filter")
            if in_ratio or spec.khuon != "Q" or e["operator"] in ("exists", "absent", "trend_up", "trend_down"):
                return out
            if e["operator"] in ("=", "in"):
                raise NotNormal("absolute_equality")
            if not _kept(e["threshold"]):
                out["threshold"] = _share(e["threshold"], scales[sid][_scale_kind(e, spec)])
            return out
        if e["op"] == "ratio":
            return {**e, "num": node(e["num"], True), "den": node(e["den"], True)}
        return {**e, "args": [node(a, False) for a in e["args"]]}

    return Template({**claim, "expr": node(claim["expr"], False)}, calls)


def _put(v, fr: Frame, scale: tuple[int, int] | None, kind: int):
    if isinstance(v, list):
        return [_put(x, fr, scale, kind) for x in v]
    if not isinstance(v, dict):
        return v
    if "$share" in v:
        return str(Fraction(v["$share"]) * scale[kind])
    if "$back" in v:
        return fr.date_back(v["$back"], v.get("$edge", "from"))
    if "$period" in v:
        return fr.current - v["$period"]
    return v


class NoRole(Exception):
    pass


def instantiate(tpl: Template, fr: Frame, reg: Registry) -> tuple[dict, dict[str, tuple[str, dict]]]:
    """The template with the reference cluster's names, periods and scale put back. NoRole when a role it needs has
    no member there."""
    calls, scales = {}, {}
    for sid, (tool, params) in tpl.calls.items():
        p = {}
        for k, v in params.items():
            if isinstance(v, dict) and "$role" in v:
                if v["$as"] == "account":
                    accs = sorted(fr.case.accounts)
                    if not accs:
                        raise NoRole("core")
                    p[k] = accs[0]
                else:
                    p[k] = fr.case.cluster_id
            elif k == "window":
                p[k] = {e: fr.date_back(x["$back"], e) for e, x in v.items()}
            else:
                p[k] = v
        calls[sid] = (tool, p)
        scales[sid] = fr.scale(p)

    def cond(c: dict, sid: str) -> dict:
        v = c["value"]
        if isinstance(v, list) and v and all(isinstance(x, str) and x.startswith("$") and x[1:] in ROLES for x in v):
            refs = sorted({m for x in v for m in fr.members(x[1:])})
            if not refs:
                raise NoRole(",".join(v))
            return {**c, "value": refs}
        rt = ROW_TYPES[TOOL_ROWS[calls[sid][0]]]
        meta = rt.col(c["column"])
        kind = 0 if meta is not None and meta.money else 1
        return {**c, "value": _put(v, fr, scales[sid], kind)}

    def node(e: dict) -> dict:
        if "predicate" in e:
            sid = e["tool_call_ref"]
            out = {**e}
            if e.get("filter"):
                out["filter"] = [cond(c, sid) for c in e["filter"]]
            if isinstance(e.get("threshold"), dict):
                out["threshold"] = _put(e["threshold"], fr, scales[sid], _scale_kind(e, reg.get(e["predicate"])))
            return out
        if e["op"] == "ratio":
            return {**e, "num": node(e["num"]), "den": node(e["den"])}
        return {**e, "args": [node(a) for a in e["args"]]}

    return {**tpl.claim, "expr": node(tpl.claim["expr"])}, calls


# ---------- 6.3: counting on the reference set ----------

def state_on(tpl: Template, fr: Frame, reg: Registry, policy: Policy | None = None) -> str:
    """The claim's value on one reference cluster: true, false or not_evaluable."""
    try:
        claim, calls = instantiate(tpl, fr, reg)
    except (NoRole, NotNormal):
        return NE
    steps: dict[str, Step] = {}
    for sid, (tool, params) in calls.items():
        try:
            rows, meta, _ = fr.tb.run(fr.case_id, tool, params, fr.offset)
        except ToolError:
            return NE
        steps[sid] = Step(sid, fr.case_id, tool, params, fr.offset, "ok", rows, meta)
    return Evaluator(reg, steps.get, policy).claim(claim, Context()).state


def counts(tpl: Template, clusters: dict[str, list], age: int, reg: Registry, period_days: int,
           policy: Policy | None = None, keep: Callable[[object, int], bool] | None = None,
           packs: dict | None = None) -> dict[str, tuple[int, int]]:
    """type -> (clusters where the claim is true, clusters where it is evaluable), each cluster read at the same
    age (6.1). `keep(cluster, offset)` filters clusters first, e.g. "indicator j is met there" (6.3)."""
    return tally(lambda c, off: state_on(tpl, Frame(Toolbox(c.led, packs=packs), c.case_id, off, period_days), reg,
                                         policy), clusters, age, keep)


def tally(state: Callable[[object, int], str], clusters: dict[str, list], age: int,
          keep: Callable[[object, int], bool] | None = None) -> dict[str, tuple[int, int]]:
    """`counts` for any statement: `state(cluster, offset)` is true, false or not_evaluable."""
    out = {}
    for tid, cs in sorted(clusters.items()):
        true = n = 0
        for c in cs:
            off = c.at_age(age)
            if off is None:
                continue
            if keep is not None and not keep(c, off):
                continue
            s = state(c, off)
            if s == NE:
                continue
            n += 1
            true += s == TRUE
        out[tid] = (true, n)
    return out


def indicator_at(packs: dict, typology_id: str, indicator_id: str, knobs: dict[str, int]
                 ) -> Callable[[object, int], str]:
    """A `state` for `tally`: "indicator j is met with these params" (5 section 7.2, a test request)."""
    def state(c, offset: int) -> str:
        got = indicator_state(Toolbox(c.led, packs=packs), c.case_id, offset, typology_id, indicator_id, knobs)
        return TRUE if got == "met" else NE if got in (None, "not_evaluable") else FALSE
    return state


def indicator_met(packs: dict, typology_id: str, indicator_id: str) -> Callable[[object, int], bool]:
    """A `keep` for `counts`: the pack's indicator is met on the cluster at that offset (6.3, 5.Q5)."""
    def keep(c, offset: int) -> bool:
        try:
            rows, _, _ = Toolbox(c.led, packs=packs).run(c.case_id, "score_typology", {"typology_id": typology_id},
                                                         offset)
        except ToolError:
            return False
        return any(r["indicator_id"] == indicator_id and r["state"] == "met" for r in rows)
    return keep


def discriminating(tpl: Template, refset, opposite: list[str], supported: list[str] | None, age: int, reg: Registry,
                   dpolicy, policy: Policy | None = None, keep_opposite=None, packs: dict | None = None) -> bool:
    """6.3 on the reference set: counts on each side, then `decision.discriminates`. `supported` is None for
    novel_legit and unclassified (5.2)."""
    from .decision import discriminates
    opp = counts(tpl, {t: refset.clusters(t) for t in opposite}, age, reg, refset.period_days, policy, keep_opposite,
                 packs)
    sup = None if supported is None else counts(tpl, {t: refset.clusters(t) for t in supported}, age, reg,
                                                  refset.period_days, policy, None, packs)
    return discriminates(opp, sup, dpolicy)


def age_of(tb: Toolbox, case_id: str, offset: int, period_days: int) -> int:
    """The case cluster's age at an offset: periods since the first payment by an unlinked payer (6.1)."""
    case = tb.case(case_id, offset)
    net = tb.network(case, offset)
    return net.age(period_of(net.w.today, period_days))


__all__ = ["ROLES", "Frame", "NoRole", "NotNormal", "Template", "age_of", "counts", "discriminating", "indicator_met",
           "instantiate", "normalise", "state_on"]
