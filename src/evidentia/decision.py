"""The decision function (part 5): the indicator table, g, the ranking of hypotheses, overrides and the challenge.

The agent chooses where to look, which tests to run and which overrides to propose. It does not score: the score
is a fixed function of the table, and the table changes only through overrides that survive the challenge.

Everything here is a pure function of what the checker measured and of what the packs declare (part 6): the raw
table, the frozen g, the look-alikes that stand, and for each claim only whether it passed each test. No pack,
indicator or look-alike name is written here (10.N6).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from fractions import Fraction

from .canon import content_hash
from .claims import FALSE, TRUE, leaves
from .claims import NE as CLAIM_NE

MET, FAILED, NE, EXPLAINED = "met", "failed", "not_evaluable", "explained"
STATES = (MET, FAILED, NE, EXPLAINED)
SUSPICION = {MET: 2, NE: 1, EXPLAINED: 0, FAILED: 0}          # 2.1: met ≥ not_evaluable ≥ explained = failed

TYPOLOGY, LOOK_ALIKE, NOVEL_LEGIT, UNCLASSIFIED, NO_MATCH = "typology", "look_alike", "novel_legit", "unclassified", \
    "no_match"
DOWN, UP = "down", "up"
INDICATOR = "indicator"
ONE_WAY = frozenset({">=", "<=", "exists", "trend_up", "trend_down"})         # 5.2: one-directional operators

STANDS, REFUTED, FAILED_MANDATORY = "stands", "refuted", "failed_mandatory"
BLIND, AMBIGUOUS, NOT_RUN = "unresolved_blind", "unresolved_ambiguous", "not_run"


@dataclass(frozen=True)
class DecisionPolicy:
    """The parameters of section 9. `tau` is set on the tuning seed by someone outside the team; 1/2 until then."""
    tau: Fraction = Fraction(1, 2)
    core_weight_min: Fraction = Fraction(1, 10)
    override_attempts: int = 3
    disc_opposite_max: Fraction = Fraction(20, 100)
    disc_support_min: Fraction = Fraction(20, 100)
    disc_ratio: Fraction = Fraction(2)
    disc_min_clusters: int = 30
    coverage_positive: Fraction = Fraction(90, 100)
    typology_order: tuple[str, ...] = ()
    look_alike_order: tuple[str, ...] = ()


def cell(typology_id: str, indicator_id: str) -> str:
    """A cell of the table, written as `explains` writes it: `<pack>:<indicator>`."""
    return f"{typology_id}:{indicator_id}"


# ---------- g (section 3) ----------

def sigma(z: Fraction) -> Decimal:
    """The logistic function, in decimal arithmetic with a fixed context: the same digits on every machine.
    exp and division are correctly rounded, so sigma never decreases when z grows."""
    with localcontext(prec=28, rounding=ROUND_HALF_EVEN):
        x = Decimal(z.numerator) / Decimal(z.denominator)
        return Decimal(1) / (Decimal(1) + (-x).exp())


def rounded(g: Decimal) -> str:
    """`confidence`: three decimals (section 3)."""
    return str(g.quantize(Decimal("0.001"), rounding=ROUND_HALF_EVEN))


@dataclass(frozen=True)
class Scoring:
    """g of one suspicious typology, frozen as a g_version: g = sigma(b + sum of points). Met scores w, not
    evaluable scores u, failed and explained score 0."""
    typology_id: str
    bias: Fraction
    weights: dict[str, tuple[Fraction, Fraction]]                 # indicator -> (w, u), in the pack's order
    core: frozenset[str]

    def problems(self, policy: DecisionPolicy) -> list[str]:
        out = [] if self.core else ["no_core"]
        out += [f"core_unknown:{i}" for i in sorted(self.core - set(self.weights))]
        for i, (w, u) in self.weights.items():
            if not w >= u >= 0:
                out.append(f"w_u:{i}")
            if i in self.core and (w < policy.core_weight_min or w <= u):
                out.append(f"core_weight:{i}")
        return out

    def cells(self) -> list[str]:
        return [cell(self.typology_id, i) for i in self.weights]

    def z(self, board: dict[str, str]) -> Fraction:
        z = self.bias
        for i, (w, u) in self.weights.items():
            s = board[cell(self.typology_id, i)]
            z += w if s == MET else u if s == NE else 0
        return z

    def g(self, board: dict[str, str]) -> Decimal:
        return sigma(self.z(board))

    def eligible(self, board: dict[str, str]) -> bool:
        """5, section 3: a typology can stand first only when every core indicator is met."""
        return all(board[cell(self.typology_id, i)] == MET for i in self.core)

    def core_cells(self) -> list[str]:
        return [cell(self.typology_id, i) for i in self.weights if i in self.core]

    def weight(self, c: str) -> Fraction:
        t, _, i = c.partition(":")
        return self.weights[i][0] if t == self.typology_id and i in self.weights else Fraction(0)


# ---------- the table (section 2) ----------

def apply(raw: dict[str, str], cover: Iterable[str], raise_: Iterable[str]) -> dict[str, str]:
    """5.B1: only a met cell becomes explained. 5.B3, 5.B4: a raised cell is met whatever it was, covered or not.
    Built from sets, so the order of overrides cannot matter (5.B5)."""
    cover, up = set(cover), set(raise_)
    return {c: MET if c in up else EXPLAINED if c in cover and s == MET else s for c, s in raw.items()}


@dataclass(frozen=True)
class LookAlike:
    id: str
    pack: str
    explains: frozenset[str]


@dataclass(frozen=True)
class Override:
    """An override after the checks of 5.2: `explains` holds only the cells it may cover."""
    id: str
    target_kind: str                      # indicator | look_alike | novel_legit | unclassified
    target_id: str
    direction: str                        # down | up
    explains: frozenset[str] = frozenset()
    hypothesis_id: str | None = None
    measured: frozenset[str] = frozenset()    # cells that passed 5.2.4; the mandatory test (b) leaves them out


@dataclass(frozen=True)
class Situation:
    """What the deterministic layer knows about one case."""
    raw: dict[str, str]
    scorings: tuple[Scoring, ...]
    look_alikes: dict[str, LookAlike]
    standing: frozenset[str] = frozenset()        # look-alikes standing on the deterministic table (5.B2)
    demoted: frozenset[str] = frozenset()         # refuted by the data, and their pack demotes them (5.B6)
    detectors_on: frozenset[str] = frozenset()    # packs whose detection rule fired on the cluster
    alert_open: bool = False                      # an AlertRaised on the cluster within the case window
    look_alike_rank: tuple[str, ...] = ()         # packs in publication order, look-alikes as each pack declares
                                                  # them: the tie order when the policy sets none (section 9)


@dataclass(frozen=True)
class Verdict:
    kind: str
    id: str
    ranking: tuple[str, ...] = ()

    def payload(self) -> dict:
        return {"top": {"hypothesis_kind": self.kind, "id": self.id}, "ranking": list(self.ranking)}


UNSORTED = Verdict(UNCLASSIFIED, UNCLASSIFIED)            # "chưa xếp được mẫu"


@dataclass
class Side:
    board: dict[str, str]
    verdict: Verdict
    g: dict[str, Decimal]
    explained_by: dict[str, str] = field(default_factory=dict)
    excluded: tuple[str, ...] = ()                         # standing but not related: "loại trừ mẫu X"


@dataclass
class Decision:
    c1: Side
    agent: Side
    confidence: str | None
    second_person: bool                   # the agent lowered the typology of c1_verdict (7.1, 7.4)
    action_typologies: tuple[str, ...]    # typologies whose actions stay in the dossier (7.4)


def _side(sit: Situation, overrides: Iterable[Override], policy: DecisionPolicy) -> Side:
    covers: dict[str, set[str]] = {la: set(sit.look_alikes[la].explains) for la in sit.standing}
    removed: set[str] = set()
    extra: dict[str, str] = {}
    raised: set[str] = set()
    novel: list[tuple[str, frozenset[str]]] = []
    unclassified = bool(sit.demoted)                                  # 5.B6
    for o in sorted(overrides, key=lambda o: o.id):
        if o.target_kind == LOOK_ALIKE:
            if o.direction == DOWN:
                covers.setdefault(o.target_id, set()).update(o.explains)
            else:
                removed.add(o.target_id)
        elif o.target_kind == INDICATOR:
            if o.direction == DOWN:
                extra.setdefault(o.target_id, o.id)
            else:
                raised.add(o.target_id)
        elif o.target_kind == NOVEL_LEGIT and o.direction == DOWN:
            novel.append((o.id, o.explains))
            for c in o.explains:
                extra.setdefault(c, o.id)
        elif o.target_kind == UNCLASSIFIED and o.direction == UP:
            unclassified = True
    standing = {la: cs for la, cs in covers.items() if la not in removed}          # removal wins (5.B5)
    by: dict[str, str] = {}
    for la in sorted(standing):
        for c in standing[la]:
            by.setdefault(c, la)
    for c, oid in extra.items():
        by.setdefault(c, oid)
    board = apply(sit.raw, by, raised)
    legit = [(LOOK_ALIKE, la, frozenset(cs), sit.look_alikes[la].pack) for la, cs in standing.items()]
    legit += [(NOVEL_LEGIT, NOVEL_LEGIT, cs, None) for _oid, cs in novel]
    verdict, excluded = rank(sit, board, legit, unclassified, policy)
    return Side(board, verdict, {s.typology_id: s.g(board) for s in sit.scorings},
                {c: v for c, v in sorted(by.items()) if board.get(c) == EXPLAINED}, excluded)


def rank(sit: Situation, board: dict[str, str], legit: list[tuple[str, str, frozenset[str], str | None]],
         unclassified: bool, policy: DecisionPolicy) -> tuple[Verdict, tuple[str, ...]]:
    """Section 4, steps 1 to 6."""
    order = {t: i for i, t in enumerate(policy.typology_order)}
    g = {s.typology_id: s.g(board) for s in sit.scorings}
    top = [s.typology_id for s in sit.scorings if s.eligible(board) and Fraction(g[s.typology_id]) >= policy.tau]
    top.sort(key=lambda t: (-g[t], order.get(t, len(order)), t))
    related = [x for x in legit if x[3] in sit.detectors_on or any(sit.raw.get(c) == MET for c in x[2])]
    excluded = tuple(sorted(x[1] for x in legit if x not in related))
    if top:
        return Verdict(TYPOLOGY, top[0], tuple(top)), excluded
    if unclassified:
        return UNSORTED, excluded
    for s in sit.scorings:                                            # the rule of no skipped core (5.Q1)
        if Fraction(s.g(sit.raw)) >= policy.tau and any(board[c] not in (FAILED, EXPLAINED) for c in s.core_cells()):
            return UNSORTED, excluded
    if related:
        la_order = {x: i for i, x in enumerate(policy.look_alike_order or sit.look_alike_rank)}

        def covered(x):
            return sum((s.weight(c) for s in sit.scorings for c in x[2] if board.get(c) == EXPLAINED), Fraction(0))
        best = min(related, key=lambda x: (-covered(x), la_order.get(x[1], len(la_order)), x[0] != LOOK_ALIKE, x[1]))
        return Verdict(best[0], best[1]), excluded
    if sit.alert_open:
        return UNSORTED, excluded
    return Verdict(NO_MATCH, NO_MATCH), excluded


def decide(sit: Situation, overrides: Iterable[Override], policy: DecisionPolicy) -> Decision:
    """c1_verdict on the deterministic table, agent_verdict on the table after the overrides that take effect."""
    c1 = _side(sit, (), policy)
    agent = _side(sit, list(overrides), policy)
    top = agent.verdict
    conf = rounded(agent.g[top.id]) if top.kind == TYPOLOGY else None                     # 5.Q10
    lowered = c1.verdict.kind == TYPOLOGY and top.id != c1.verdict.id
    kept = tuple(sorted({v.id for v in (c1.verdict, top) if v.kind == TYPOLOGY}))
    return Decision(c1, agent, conf, lowered, kept)


def indicator_table(side: Side, scorings: Iterable[Scoring]) -> list[dict]:
    """The rows of `indicator_table`, in each pack's order. Coverage and evidence come from score_typology."""
    rows = []
    for s in scorings:
        for i in s.weights:
            c = cell(s.typology_id, i)
            r = {"typology_id": s.typology_id, "indicator_id": i, "state": side.board[c]}
            if c in side.explained_by:
                r["explained_by"] = side.explained_by[c]
            rows.append(r)
    return rows


def settle(payload: dict, d: Decision, scorings: Iterable[Scoring]) -> dict:
    """The verdicts and the confidence are computed, never taken from the agent (section 1, 5.T26)."""
    out = dict(payload)
    out["c1_verdict"] = d.c1.verdict.payload()
    out["agent_verdict"] = d.agent.verdict.payload()
    states = {(r["typology_id"], r["indicator_id"]): r for r in indicator_table(d.agent, scorings)}
    table = []
    for r in payload.get("indicator_table") or [{"typology_id": t, "indicator_id": i} for t, i in states]:
        computed = states.get((r["typology_id"], r["indicator_id"]))
        if computed is not None:
            r = {k: v for k, v in r.items() if k not in ("state", "explained_by")} | computed
        table.append(r)
    out["indicator_table"] = table
    if d.confidence is None:
        out.pop("confidence", None)
    else:
        out["confidence"] = d.confidence
    return out


def suspect(sit: Situation, policy: DecisionPolicy) -> Scoring | None:
    """m of 7.1: the suspicious typology with the highest g on the deterministic table."""
    if not sit.scorings:
        return None
    board = _side(sit, (), policy).board
    order = {t: i for i, t in enumerate(policy.typology_order)}
    return min(sit.scorings, key=lambda s: (-s.g(board), order.get(s.typology_id, len(order)), s.typology_id))


def top_contradictions(board: dict[str, str], m: Scoring, k: int = 3) -> list[str]:
    """7.2, with no challenger: the k failed or explained indicators of m with the largest w."""
    idx = {i: n for n, i in enumerate(m.weights)}
    cand = [i for i in m.weights if board[cell(m.typology_id, i)] in (FAILED, EXPLAINED)]
    cand.sort(key=lambda i: (-m.weights[i][0], idx[i]))
    return [cell(m.typology_id, i) for i in cand[:k]]


# ---------- overrides (section 5) ----------

def override_key(case_id: str, target_kind: str, target_id: str, direction: str) -> str:
    """5.1: wording does not open a new attempt."""
    return content_hash(["override_key", case_id, target_kind, target_id, direction])


def override_id(o: dict) -> str:
    """5.1: the hash of every other field. A new content is a new override and is challenged again."""
    return content_hash({k: v for k, v in o.items() if k != "id"})


def attempt_allowed(prior_keys: Iterable[str], key: str, policy: DecisionPolicy) -> bool:
    return sum(1 for k in prior_keys if k == key) < policy.override_attempts


def mixed_hypotheses(overrides: Iterable[Override]) -> bool:
    """5.2.1, 5.Q8: the down overrides of one dossier come from one legitimate hypothesis, or it is returned."""
    return len({o.hypothesis_id for o in overrides if o.direction == DOWN}) > 1


def operators(claim: dict) -> frozenset[str]:
    e = claim["expr"]
    ops = {x["operator"] for x in leaves(e) if "operator" in x}
    stack = [e]
    while stack:
        n = stack.pop()
        if n.get("op") == "ratio":
            ops.add(n["operator"])
        stack += [a for a in n.get("args", []) if isinstance(a, dict)]
    return frozenset(ops)


def predicates(claim: dict) -> frozenset[str]:
    return frozenset(x["predicate"] for x in leaves(claim["expr"]))


@dataclass(frozen=True)
class ClaimFacts:
    """What the checker found about one claim of an override, without the numbers (6.3)."""
    claim_id: str
    tools: frozenset[str]
    operators: frozenset[str]
    predicates: frozenset[str] = frozenset()
    tainted: bool = False
    positive: bool = False                         # positive evidence (5.2)
    discriminates: frozenset[str] = frozenset()    # the cells it was measured to discriminate on (5.Q5)
    rare_in_legit: bool = False                    # unclassified: ≤ 20 % of legitimate clusters, pooled and per standing
                                                   # look-alike type


def positive_evidence(insensitive: bool, coverage: Fraction | None, round_trips_removed: bool,
                      policy: DecisionPolicy) -> bool:
    """5.2: every leaf insensitive to unseen data, or coverage ≥ policy.coverage_positive; round trips removed."""
    return round_trips_removed and (insensitive or (coverage is not None and coverage >= policy.coverage_positive))


def _two_tools(claims: list[ClaimFacts]) -> bool:
    return any(len(a.tools | b.tools) >= 2 for n, a in enumerate(claims) for b in claims[n + 1:])


def admit(o: Override, claims: list[ClaimFacts], cores: Iterable[str], policy: DecisionPolicy, *,
          tried_look_alike: bool = True, ran_all_look_alikes: bool = True) -> tuple[Override | None, list[str]]:
    """5.2. Returns the override with only the cells it may cover, or None, and why cells or the override fell.
    `tried_look_alike`: for an up flip, a look-alike explaining that indicator was run (True when there is none)."""
    why: list[str] = []
    if o.direction == UP:
        if not tried_look_alike:
            why.append("look_alike_not_tried")
        if not any(not c.tainted for c in claims):
            why.append("tainted")
        if claims and all(c.predicates == frozenset({"external_category"}) for c in claims):
            why.append("external_category_only")
        target = {o.target_id} if o.target_kind == INDICATOR else set(o.explains)
        if o.target_kind != UNCLASSIFIED and not any(target & c.discriminates for c in claims):
            why.append("not_discriminating")
        if o.target_kind == UNCLASSIFIED:
            why += _unclassified(claims, ran_all_look_alikes)
        return (None if why else o), why
    if any(c.tainted for c in claims):                                 # 5.2.3
        return None, ["tainted"]
    if o.target_kind == NOVEL_LEGIT:
        good = [c for c in claims if c.discriminates and c.operators <= ONE_WAY]
        if len(good) < 2 or not _two_tools(good):
            return None, ["novel_legit_needs_two_tools_one_way"]
    cores = set(cores)
    measured, kept = set(), set()
    for c in sorted(o.explains):
        mine = [x for x in claims if c in x.discriminates]
        if not mine:
            why.append(f"not_discriminating:{c}")                     # 5.2.4: it may not cover this cell
            continue
        measured.add(c)
        if c in cores and not any(x.positive for x in mine):
            why.append(f"no_positive_evidence:{c}")                    # 5.2.2: this core keeps its value
        else:
            kept.add(c)
    if not kept:
        return None, why
    return Override(o.id, o.target_kind, o.target_id, o.direction, frozenset(kept), o.hypothesis_id,
                    frozenset(measured)), why


def _unclassified(claims: list[ClaimFacts], ran_all: bool) -> list[str]:
    why = [] if ran_all else ["look_alikes_not_all_run"]
    good = [c for c in claims if not c.tainted and c.operators <= ONE_WAY and c.rare_in_legit
            and c.discriminates]                                      # 6.3 rules 1 and 2 still hold
    if len(good) < 2 or not _two_tools(good):
        why.append("unclassified_needs_two_tools_one_way")
    return why


# ---------- discriminating power (section 6) ----------

def discriminates(opposite: dict[str, tuple[int, int]], supported: dict[str, tuple[int, int]] | None,
                  policy: DecisionPolicy) -> bool:
    """6.3. Each side maps a reference type to (clusters where the claim is true, clusters where it is evaluable);
    not evaluable clusters are already out of the count. `supported` is None for novel_legit and unclassified,
    which have no reference type of their own (5.2)."""
    n_min = policy.disc_min_clusters
    opp = [Fraction(k, n) for k, n in opposite.values() if n >= n_min]
    if not opp or any(r > policy.disc_opposite_max for r in opp):
        return False
    if supported is None:
        return True
    worst = max(opp)
    return any(n >= n_min and Fraction(k, n) >= policy.disc_support_min and Fraction(k, n) >= policy.disc_ratio * worst
               for k, n in supported.values())


# ---------- the challenge (section 7) ----------

def mandatory(v0: list[str], shifted: list[list[str]], remaining: dict[str, tuple[str, bool]]) -> str:
    """7.1 for a down flip. `v0`: each claim at the standard params; `shifted`: each claim with the window moved one
    period each way; `remaining`: indicator -> (state, is_core) for the indicators of m outside the accepted
    explains. Returns failed, blind, ambiguous or pass, the first that applies."""
    rem = list(remaining.values())
    if FALSE in v0 or any(core and s == MET for s, core in rem):
        return "failed"
    if CLAIM_NE in v0 or any(core and s == NE for s, core in rem):
        return "blind"
    if any(s == TRUE and any(x != TRUE for x in sh) for s, sh in zip(v0, shifted, strict=True)) \
            or any(not core and s in (MET, NE) for s, core in rem):
        return "ambiguous"
    return "pass"


def status(direction: str, ran: bool, result: str | None, valid_objection: bool) -> str:
    """7.3, in order. An up flip is not held back by its test, whose result is only shown (7.1)."""
    if not ran:
        return NOT_RUN
    if direction == DOWN and result == "failed":
        return FAILED_MANDATORY
    if valid_objection:
        return REFUTED
    if direction == DOWN and result == "blind":
        return BLIND
    if direction == DOWN and result == "ambiguous":
        return AMBIGUOUS
    return STANDS


def challenge_verdict(statuses: Iterable[tuple[str, str]]) -> str:
    """7.3: over the down flips only; a refuted up flip does not fail the challenge (5.Q11)."""
    down = [s for d, s in statuses if d == DOWN]
    if any(s in (REFUTED, FAILED_MANDATORY) for s in down):
        return "fail"
    if any(s in (BLIND, AMBIGUOUS, NOT_RUN) for s in down):
        return "unresolved"
    return "pass"


def takes_effect(direction: str, st: str) -> bool:
    """7.4."""
    return direction == UP or st in (STANDS, AMBIGUOUS)


def needs_two_to_clear(statuses: Iterable[tuple[str, str]]) -> bool:
    """7.4: a down flip that is applied while ambiguous makes a "not suspicious" closing need two people."""
    return any(d == DOWN and s == AMBIGUOUS for d, s in statuses)


def objection_valid(replays_true: bool, defends_legit: bool, tainted: bool, discriminates_reverse: bool) -> bool:
    """7.2: replays true at dossier_offset, untainted when it defends the legitimate side, discriminates the other
    way. An opinion without such an objection has no effect."""
    return replays_true and not (defends_legit and tainted) and discriminates_reverse


def challenger_error(verdict: str, any_valid_objection: bool, blind_with_gaps: bool) -> bool:
    """7.2: fail or unresolved with no objection that runs, and not unresolved_blind with scope gaps, is one
    semantic error of the challenger."""
    return verdict in ("fail", "unresolved") and not any_valid_objection and not blind_with_gaps
