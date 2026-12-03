"""Part 9 section 4.2, 9.T41: every way the end of a case can go, on the real rules, closes.

The small model of section 4.2: one report, one warning, the two people on the case each signing as one, a
conclusion, monitoring, and one change of the data. Every step is written through the ledger and the coordinator
as they are (lifecycle, actions, closing); a step the rules refuse does not exist. From every configuration reached,
closing must stay reachable by people's decisions alone (no data change), and monitoring that runs out must close.
"""

from __future__ import annotations

from collections import deque

import pytest

from evidentia import actions as act
from evidentia.ledger import WriteRejected

from .lifekit import AGENT, Life
from .test_actions import on_review

SAR, WARN = act.SAR, act.WARNING
PEOPLE = ("u:1", "u:2")
DAY = 86_400


def latest(life, kind):
    got = sorted((a.seq, aid) for aid, a in life.actions.items() if a.kind == kind)
    return got[-1][1] if got else None


def quiet(state: str) -> str:
    """An older action settled in a state closing does not look at (4.1) is just settled; effective and filed stay."""
    return "settled" if state in act.SETTLED - {act.EFFECTIVE, act.FILED} else state


def config(L: Life) -> tuple:
    life = L.life
    now = L.b.clock.now_us()
    s, w = latest(life, SAR), latest(life, WARN)
    d = life.disposition()
    filed = any(a.filed for a in life.actions.values())
    older = tuple(sorted({(a.kind, quiet(life.action_state(aid, now))) for aid, a in life.actions.items()
                          if aid not in (s, w)}))                # a set, not a count: the model stays finite
    return (life.status, d[0] if d and life.counters["disposed"] else None,
            life.action_state(s, now) if s else "none", life.action_state(w, now) if w else "none",
            filed, life.counters["revisit"], older)


# ---------- the steps ----------

def try_(fn, *a, **k) -> bool:
    try:
        fn(*a, **k)
        return True
    except WriteRejected:
        return False


def decide(L: Life, kind: str, yes: bool) -> bool:
    """Both people on the action, one after the other, until it is decided; False if nobody could sign."""
    aid = latest(L.life, kind)
    if aid is None:
        return False
    signed = False
    for u in PEOPLE:
        before = L.life.action_state(aid, L.b.clock.now_us())
        if before not in (act.PENDING, act.FAILED):
            break
        signed |= try_(L.sign, u, aid, yes=yes)
    return signed


def conclude(L: Life, outcome: str) -> bool:
    for u in PEOPLE:
        if try_(L.decide, u, outcome, until_days=10 if outcome == "monitor" else None):
            return True
    return False


def core_drafts(L: Life) -> None:
    """What the core drafts on a dossier (9.A2, 9.A3): a report and a warning, unless the rules refuse them."""
    n = len(L.life.actions)
    try_(L.request, f"act:s{n}", SAR, who="core", produced_by="rule_fallback")
    try_(L.request, f"act:w{n}", WARN, who="core", produced_by="rule_fallback")


def data_change(L: Life) -> bool:
    """EvidenceRevalidated{changed}: back to investigation, then a new dossier under review and its drafts."""
    if L.life.counters["revisit"] >= 1 or L.status not in ("under_review", "monitoring"):
        return False
    L.revalidated()
    if L.tick()[:1] not in (["U2"], ["M3"]):
        return False
    L.hypothesis(new=True)
    L.submit()
    L.tick()
    L.challenge("pass")
    filed = any(a.filed for a in L.life.actions.values())
    p = L.dossier_payload(L.dossier_version() + 1, "run")
    p["flags"] = ["report_followup"] if filed else []
    L.put("DossierSubmitted", p, AGENT)
    L.tick()
    for u in PEOPLE:
        if u not in L.life.assignees:
            L.add_people(u)
    core_drafts(L)
    return True


def run_out(L: Life) -> bool:
    if L.status != "monitoring":
        return False
    L.b.clock.advance(seconds=11 * DAY)
    return True


STEPS = {
    "sar+": lambda L: decide(L, SAR, True),
    "sar-": lambda L: decide(L, SAR, False),
    "file": lambda L: (s := latest(L.life, SAR)) is not None and try_(L.file, PEOPLE[0], s),
    "warn+": lambda L: decide(L, WARN, True),
    "warn-": lambda L: decide(L, WARN, False),
    "done": lambda L: (w := latest(L.life, WARN)) is not None and try_(L.execute, w),
    "fail": lambda L: (w := latest(L.life, WARN)) is not None and try_(L.execute, w, result="failed"),
    "revoke": lambda L: (w := latest(L.life, WARN)) is not None and sum(try_(L.revoke, u, w) for u in PEOPLE) > 0,
    "human_sar": lambda L: try_(L.request, f"act:h{len(L.life.actions)}", SAR, who=PEOPLE[0]),
    "not_suspicious": lambda L: conclude(L, "not_suspicious"),
    "suspicious_report": lambda L: conclude(L, "suspicious_report"),
    "monitor": lambda L: conclude(L, "monitor"),
    "run_out": run_out,
    "data": data_change,
}


def start(sar: bool, warn: bool) -> Life:
    L, _ = on_review()
    for u in PEOPLE:
        if u not in L.life.assignees:
            L.add_people(u)
    if sar:
        L.request("act:s", SAR, who="core", produced_by="rule_fallback")
    if warn:
        L.request("act:w", WARN, who="core", produced_by="rule_fallback")
    L.tick()
    return L


def replay(origin: tuple[bool, bool], path: tuple[str, ...]) -> Life:
    L = start(*origin)
    for name in path:
        assert STEPS[name](L), name
        L.tick()
    return L


ORIGINS = [(s, w) for s in (False, True) for w in (False, True)]


def explore(origins=ORIGINS):
    """Breadth first over configurations; each one remembers one path that reaches it."""
    seen: dict[tuple, tuple] = {}
    for origin in origins:
        seen.setdefault(config(replay(origin, ())), (origin, ()))
    queue, edges = deque(seen), {}
    while queue:
        c = queue.popleft()
        origin, path = seen[c]
        edges[c] = []
        if c[0] == "closed":
            continue
        L = None
        for name, step in STEPS.items():
            L = L or replay(origin, path)
            head = L.b.led.head()["ledger_offset"]
            if not step(L):
                if L.b.led.head()["ledger_offset"] != head:
                    L = None                          # it wrote something before it was refused: start over
                continue
            L.tick()
            d, L = config(L), None
            if d == c:
                continue
            edges[c].append((name, d))
            if d not in seen:
                seen[d] = (origin, (*path, name))
                queue.append(d)
    return seen, edges


@pytest.mark.parametrize("origin", ORIGINS, ids=lambda o: f"sar{int(o[0])}_warn{int(o[1])}")
def test_T41_no_end_of_a_case_is_stuck(origin):
    """One origin per test, so the four run side by side: what is reachable from all four is the union of what is
    reachable from each, so no state is left out."""
    seen, edges = explore([origin])
    closed = {c for c in seen if c[0] == "closed"}
    good, grew = set(closed), True
    while grew:                                       # closable by people's decisions alone
        grew = False
        for c in set(seen) - good:
            if any(d in good for name, d in edges[c] if name != "data"):
                good.add(c)
                grew = True
    stuck = sorted(set(seen) - good, key=repr)
    assert stuck == [], [(c, seen[c]) for c in stuck[:3]]
    monitoring = [c for c in seen if c[0] == "monitoring"]
    assert monitoring, "the model reaches monitoring"
    for c in monitoring:                              # monitoring that runs out closes by itself
        assert ("run_out", next(d for n, d in edges[c] if n == "run_out")) in edges[c]
        assert any(n == "run_out" and d[0] == "closed" for n, d in edges[c]), (c, seen[c])
    assert len(seen) > 50 and len(closed) > 5         # the model is not trivially small
