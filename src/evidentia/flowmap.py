"""Part 12 section 2.3 and section 5.2: the money map of a dossier and the transfers behind a ref.

    flows(tb, case, reader, week)         ->  members and counterparty groups, edges summed per week up to `week`
    transactions(tb, case, reader, refs)  ->  the transfers named, each one of the case's own

Both read the ledger at the latest dossier's `dossier_offset`, so every number is the core's at that offset, and
both write RecordAccessed before anything is returned (12.A1, 9.H6). A counterparty outside the cluster goes by
the reader's pseudonym on the case, as in the dossier (9.H5); its name is never opened here.
"""

from __future__ import annotations

from collections import defaultdict

from .dossier import TOP_COUNTERPARTIES, Builder, BuildError, Viewer, _accessed, cell
from .world import Flow, period_of

OTHERS, UNMATCHED = "others", "unmatched"
REFS_MAX = 200                                                          # one screen's list


class MapRefused(Exception):
    """`code`: no_dossier, bad_week, too_many_refs, not_in_case."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _builder(tb, case_id: str, reader: str, blind: bool) -> Builder:
    try:
        return Builder(tb, case_id, None, Viewer(reader, blind))
    except BuildError:
        raise MapRefused("no_dossier") from None


def _tid(f: Flow) -> str:
    return f.in_id or f.out_id


def _case_flows(b: Builder):
    """The movements with a member of the case at one end at least, the member accounts, and the network."""
    net = b.tb.network(b.tb.case(b.case_id, b.offset), b.offset)
    members = net.inside("broad")
    return [f for f in net.w.flows if f.frm in members or f.to in members], members, net


def flows(tb, case_id: str, reader: str, week: int | None = None, blind: bool = False) -> dict:
    """Section 2.3. Nodes: the member accounts of the case, the counterparty groups that moved the most money with
    them (the rest folded into one), and the ends nobody could match. Edges: money summed per week and direction,
    with the number of movements and the transfers they are made of. `week` cuts the edges after that week; the
    nodes stay, so a replay week by week does not move them."""
    b = _builder(tb, case_id, reader, blind)
    moves, members, net = _case_flows(b)
    days = tb.s.params.period_days

    def end(ref: str | None) -> str:
        if ref in members:
            return ref
        unit = net.unit(ref)
        return UNMATCHED if unit is None else unit

    total: dict[str, int] = defaultdict(int)
    for f in moves:
        for e in (end(f.frm), end(f.to)):
            if e not in members and e != UNMATCHED:
                total[e] += f.amount
    top = {u for u, _ in sorted(total.items(), key=lambda x: (-x[1], x[0]))[:TOP_COUNTERPARTIES]}

    def node(ref: str | None) -> str:
        e = end(ref)
        if e in members or e == UNMATCHED:
            return e
        return b.show(e) if e in top else OTHERS

    weeks = sorted({period_of(f.date, days) for f in moves})
    if week is not None and weeks and not weeks[0] <= week <= weeks[-1]:
        raise MapRefused("bad_week")
    _accessed(tb, case_id, reader, [b.ref], "review")
    edges: dict[tuple, dict] = {}
    for f in moves:
        k = period_of(f.date, days)
        if week is not None and k > week:
            continue
        e = edges.setdefault((k, node(f.frm), node(f.to)), {"amount": 0, "count": 0, "refs": []})
        e["amount"] += f.amount
        e["count"] += 1
        e["refs"].append(_tid(f))
    kinds = {**{m: "member" for m in members}, **{b.show(u): "counterparty" for u in top}}
    used = {node(x) for f in moves for x in (f.frm, f.to)} | set(members)          # all weeks: nodes stay
    nodes = [{"id": n, "kind": kinds.get(n, n)} for n in sorted(used)]
    return {"case_id": case_id, "dossier_id": b.d["dossier_id"], "version": b.d["version"], "weeks": weeks,
            "week": week if week is not None else (weeks[-1] if weeks else None), "nodes": nodes,
            "edges": [{"week": k, "from": frm, "to": to, "amount": cell(v["amount"], v["refs"]), "count": v["count"],
                       "refs": v["refs"]} for (k, frm, to), v in sorted(edges.items())]}


def transactions(tb, case_id: str, reader: str, refs: list[str], blind: bool = False) -> dict:
    """The transfers behind an indicator, an edge or a step: only transfers of the case's own movements at the
    dossier's offset, so nothing beyond the dossier is opened (12.B8's rule for every read). The transfer ids go
    into RecordAccessed; counterparties stay pseudonyms, so no one new is named."""
    if len(refs) > REFS_MAX:
        raise MapRefused("too_many_refs")
    b = _builder(tb, case_id, reader, blind)
    moves, members, net = _case_flows(b)
    by_id: dict[str, Flow] = {}
    for f in moves:
        for t in (f.in_id, f.out_id):
            if t is not None:
                by_id.setdefault(t, f)
    asked = sorted(set(refs))
    if not asked or any(r not in by_id for r in asked):
        raise MapRefused("not_in_case")
    _accessed(tb, case_id, reader, [b.ref, *asked], "review")

    def who(ref: str | None) -> str:
        if ref in members:
            return ref
        unit = net.unit(ref)
        return UNMATCHED if unit is None else b.show(unit)

    rows = []
    for r in asked:
        f = by_id[r]
        rows.append({"transfer": cell(r, r), "date": cell(f.date.isoformat(), r), "amount": cell(f.amount, r),
                     "from": who(f.frm), "to": who(f.to), "rail": f.rail})
    rows.sort(key=lambda x: (x["date"]["v"], x["transfer"]["v"]))
    return {"case_id": case_id, "dossier_id": b.d["dossier_id"], "version": b.d["version"], "rows": rows}


__all__ = ["MapRefused", "flows", "transactions"]
