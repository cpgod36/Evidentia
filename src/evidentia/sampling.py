"""The random sample (part 7 section 3.5): how much the detectors miss, measured by sealed runs on clusters that
raised nothing.

    frame       every recorded cluster with money moving in the last 90 days, no alert in 90 days and no unclosed
                case, at the frame offset F: the last offset at 00:00 on the 1st of the month
    commitments frame_commitment = HMAC(s, the sorted frame); seed_commitment = sha256(seed of the period), in the
                policy before F
    seed        s = HMAC(seed of the period, the chain hash at F): the audit holds the seed but does not know F's
                hash in advance; the ledger writer knows the hash but not the seed (7.Q7)
    strata      the cluster's highest detection score: under 0.5; 0.5–0.9; 0.9–0.97; 0.97 up to the threshold
    allocation  half in proportion to the strata, half to the top two (40% and 60%) (7.Q5)
    choice      in each stratum by HMAC(s, cluster id), the first n_h; inclusion_prob = n_h / N_h
    no take-back a chosen cluster that later raises an alert or gets a case is still scored and counted (7.T17)

The estimate is Σ N_h × above_h / n_h, with two 95% upper bounds: Clopper–Pearson on the proportional half alone
(it assumes nothing about the strata), and the sum of per-stratum bounds with Bonferroni. The numbers are reported
with what they are: one month says nothing; leaning on the top strata helps only when the misses sit near the
threshold; and it is the part of the misses a sealed run sees, a lower bound of the real misses. Statistics are
floats here: they are neither money nor hashed.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction

from .canon import canonical, fmt_time, hmac_hex, parse_time, sha256_hex
from .ledger import Identity, Ledger, Submission
from .network import Network, recorded_clusters
from .world import DAY_US

SYSTEM = Identity("system", "sampling", "sampling")
EDGES = (Fraction(1, 2), Fraction(9, 10), Fraction(97, 100))     # four strata: s0 < 0.5 <= s1 < 0.9 <= s2 < 0.97 <= s3
TOP_SPLIT = (Fraction(40, 100), Fraction(60, 100))                # the leaning half, to s2 and s3


@dataclass(frozen=True)
class Unit:
    id: str
    version: int
    score: Fraction

    @property
    def stratum(self) -> int:
        return sum(1 for e in EDGES if self.score >= e)


@dataclass(frozen=True)
class Chosen:
    unit: Unit
    half: str             # "p": the proportional half; "c": the half leaning on the top strata


# ---------- the seed and the commitments ----------

def commitment(seed: bytes) -> str:
    return sha256_hex(seed)


def frame_offset(led: Ledger, month: str) -> int:
    """F: the last offset recorded before 00:00 on the 1st of the month."""
    return led.as_of(parse_time(f"{month}-01T00:00:00.000000Z") - 1)


def chain_hash(led: Ledger, offset: int) -> str:
    r = led.db.execute("SELECT hash FROM events WHERE ledger_offset=?", (offset,)).fetchone()
    return r[0] if r else led.h0


def period_seed(seed: bytes, led: Ledger, offset: int) -> bytes:
    return bytes.fromhex(hmac_hex(seed, chain_hash(led, offset).encode()))


def frame_commitment(s: bytes, frame: list[Unit]) -> str:
    return hmac_hex(s, canonical(sorted(u.id for u in frame)))


# ---------- the frame ----------

def unit_score(m, peers: dict) -> Fraction:
    """The highest detection score of a unit: the top percentile of its anomaly measures in its peer group."""
    from .detect import percentile
    ks = [k for k in ("payers", "payees", "infra", "night") if peers.get(k)]
    xs = [percentile(getattr(m, k), peers[k]) for k in ks]
    if m.drift is not None and peers.get("drift"):
        xs.append(percentile(m.drift, peers["drift"]))
    return max(xs, default=Fraction(0))


def frame(led: Ledger, offset: int, days: int = 90, params=None, settings=None) -> list[Unit]:
    from .detect import Detection, peer_key
    det = Detection(led, params=params, settings=settings)
    sc, _, peers = det.accounts(offset)
    now = sc.w.today
    since_us = parse_time(f"{now.isoformat()}T00:00:00.000000Z") - days * DAY_US
    clusters = recorded_clusters(led, offset)
    alerted = {r.split("@", 1)[0] for e in led.scan(1, offset, "AlertRaised")
               if e.get("payload") and parse_time(e["recorded_at"]) >= since_us for r in e["payload"]["subject_refs"]}
    busy = set()
    for e in led.scan(1, offset, "CaseOpened"):
        p = e.get("payload")
        life = led.life(p["case_id"]) if p else None
        if life is not None and not life.closed:
            busy.add(p["subject_cluster_ref"].split("@", 1)[0])
    out = []
    for cid, c in sorted(clusters.items()):
        if cid in alerted or cid in busy:
            continue
        net = Network(sc.w, c, clusters, det.p)
        accs = net.inside()
        if not accs or not any(f.at >= since_us for a in accs
                               for f in sc.w.flows_to.get(a, []) + sc.w.flows_from.get(a, [])):
            continue
        out.append(Unit(cid, c.version, unit_score(sc.cluster(net), peers[peer_key(sc.w, min(accs))])))
    return out


# ---------- allocation and choice ----------

def largest_remainder(sizes: list[int], n: int) -> list[int]:
    total = sum(sizes)
    if total == 0 or n <= 0:
        return [0] * len(sizes)
    exact = [Fraction(n * x, total) for x in sizes]
    got = [int(x) for x in exact]
    for i in sorted(range(len(sizes)), key=lambda i: (-(exact[i] - got[i]), i))[:n - sum(got)]:
        got[i] += 1
    return got


def allocate(sizes: list[int], n: int) -> tuple[list[int], list[int]]:
    """(proportional half, leaning half) per stratum, never more than a stratum holds. What the leaning half cannot
    place in the top two goes down the strata in turn."""
    n = min(n, sum(sizes))
    prop = largest_remainder(sizes, n // 2)
    lean_n = n - sum(prop)
    lean = [0] * len(sizes)
    want = {2: int(lean_n * TOP_SPLIT[0]), 3: lean_n - int(lean_n * TOP_SPLIT[0])}
    left = 0
    for h in (3, 2):
        room = sizes[h] - prop[h]
        lean[h] = min(want[h], room)
        left += want[h] - lean[h]
    for h in (3, 2, 1, 0):
        room = sizes[h] - prop[h] - lean[h]
        add = min(room, left)
        lean[h] += add
        left -= add
    return prop, lean


def choose(units: list[Unit], n: int, rank) -> list[Chosen]:
    """`rank(unit id)` orders a stratum: HMAC(s, id) for the real draw."""
    by = [sorted((u for u in units if u.stratum == h), key=lambda u: (rank(u.id), u.id)) for h in range(4)]
    prop, lean = allocate([len(x) for x in by], n)
    out = []
    for h in range(4):
        out += [Chosen(u, "p") for u in by[h][:prop[h]]]
        out += [Chosen(u, "c") for u in by[h][prop[h]:prop[h] + lean[h]]]
    return out


def hmac_rank(s: bytes, tag: str = ""):
    return lambda uid: hmac_hex(s, f"{tag}{uid}".encode())


def sample_size(sealed_cap: int, share: Fraction = Fraction(2, 3), buffer: Fraction = Fraction(1, 10)) -> int:
    """Section 9: two thirds of the sealed cap, less a 10% buffer."""
    return int(sealed_cap * share * (1 - buffer))


# ---------- the run ----------

class Sampler:
    def __init__(self, led: Ledger, seed: bytes, n_blind: int = 5, params=None, settings=None):
        self.led, self.seed, self.n_blind = led, seed, n_blind
        self.params, self.settings = params, settings

    def draw(self, month: str, n: int) -> dict:
        """Who is in this month's sample and its blind subsample: pure, so the audit replays it (7.T15)."""
        f = frame_offset(self.led, month)
        units = frame(self.led, f, params=self.params, settings=self.settings)
        s = period_seed(self.seed, self.led, f)
        main = choose(units, n, hmac_rank(s))
        taken = {c.unit.id for c in main}
        rest = [u for u in units if u.id not in taken]
        blind_sizes = largest_remainder([sum(1 for u in rest if u.stratum == h) for h in range(4)], self.n_blind)
        blind: list[Unit] = []
        for h in range(4):
            blind += sorted((u for u in rest if u.stratum == h), key=lambda u: hmac_rank(s, "blind|")(u.id))[
                :blind_sizes[h]]
        return {"offset": f, "frame": units, "s": s, "main": main, "blind": blind}

    def check_policy(self, offset: int) -> None:
        """The seed's commitment was in the policy in force before F."""
        from .detect import offset_time, policy_in_force
        _, values = policy_in_force(self.led, offset, offset_time(self.led, offset))
        if values.get("sample.seed_commitment") != commitment(self.seed):
            raise ValueError("the seed commitment is not in the policy in force before the frame (7.Q7)")

    def write(self, month: str, n: int, at: str, policy_version: str, retention_until: str) -> dict:
        got = self.draw(month, n)
        self.check_policy(got["offset"])
        fc = frame_commitment(got["s"], got["frame"])
        sizes = [sum(1 for u in got["frame"] if u.stratum == h) for h in range(4)]
        subs = []
        groups = [(f"s{h}", [c.unit for c in got["main"] if c.unit.stratum == h], sizes[h]) for h in range(4)]
        groups += [(f"blind:s{h}", [u for u in got["blind"] if u.stratum == h], sizes[h]) for h in range(4)]
        for stratum, chosen, size in groups:
            if not chosen:
                continue
            sid = f"sample:{month}:{stratum}"
            subs.append(Submission("RandomSampleDrawn", {
                "sample_id": sid, "stratum": stratum, "frame_commitment": fc, "seed_commitment": commitment(self.seed),
                "inclusion_prob": _ratio(Fraction(len(chosen), size)), "selected_count": len(chosen),
                "selected_refs": [{"ref": u.id, "key_ref": f"key:{sid}/{u.id}"} for u in chosen],
                "policy_version": policy_version, "retention_until": retention_until}, at, "observed"))
        if subs:
            self.led.append(subs, SYSTEM)
        return got

    def replay(self, month: str, n: int) -> dict[str, list[str]]:
        """7.T15: with the opened seed, the strata and their clusters, as written. Raises when the seed does not match
        the commitment written."""
        got = self.draw(month, n)
        out: dict[str, list[str]] = {}
        for h in range(4):
            out[f"s{h}"] = sorted(c.unit.id for c in got["main"] if c.unit.stratum == h)
            out[f"blind:s{h}"] = sorted(u.id for u in got["blind"] if u.stratum == h)
        for e in written(self.led, month):
            if e["seed_commitment"] != commitment(self.seed):
                raise ValueError("the opened seed is not the one committed")
        return {k: v for k, v in out.items() if v}


def written(led: Ledger, month: str) -> list[dict]:
    return [e["payload"] for e in led.scan(1, None, "RandomSampleDrawn")
            if e.get("payload") and e["payload"]["sample_id"].startswith(f"sample:{month}:")]


def written_sets(led: Ledger, month: str) -> dict[str, list[str]]:
    return {p["stratum"]: sorted(x["ref"] for x in p["selected_refs"]) for p in written(led, month)}


def open_cases(led: Ledger, co, month: str, scope_days: int = 90) -> list[str]:
    """One case per chosen cluster: sealed for the sample, open for the blind subsample (7.Q6)."""
    opened = []
    now = co.now()
    events = {e["payload"]["sample_id"]: e["id"] for e in led.scan(1, None, "RandomSampleDrawn") if e.get("payload")}
    from .world import World
    w = World.at(led)
    clusters = recorded_clusters(led, w.offset)
    for p in written(led, month):
        mode = "open" if p["stratum"].startswith("blind:") else "sealed"
        for x in p["selected_refs"]:
            k = x["ref"]
            case_id = f"case:{p['sample_id']}/{k}"
            refs = [r for r, _, t in clusters[k].members if t in ("core", "extended")] if k in clusters else []
            accs = sorted({a for r in refs for a in ([r] if r in w.accounts else w.accounts_of(r))})
            q = {"case_id": case_id, "trigger_kind": "random_sample", "trigger_ref": events[p["sample_id"]],
                 "subject_cluster_ref": f"{k}@{clusters[k].version}" if k in clusters else f"{k}@1",
                 "scope": {"accounts": accs,
                           "institutions": [led.institution_id],
                           "window": {"from": fmt_time(now - scope_days * DAY_US), "to": fmt_time(now)}},
                 "budget": co.budget_for("random_sample", "normal", now), "priority": "1", "read_mode": mode,
                 "policy_version": p["policy_version"], "key_ref": f"key:{case_id}"}
            led.append([Submission("CaseOpened", q, fmt_time(now), "observed")], _coord(), {case_id: 0})
            co.tick(case_id)
            opened.append(case_id)
    return opened


def _coord():
    from .coordinator import COORD
    return COORD


def _ratio(x: Fraction) -> str:
    q = x.numerator * 10**6 // x.denominator
    return f"{q // 10**6}.{q % 10**6:06d}"


# ---------- what the sample says ----------

def outcomes(led: Ledger, month: str) -> dict[str, str]:
    """The result of each sealed sample case of the month: above (not scored counts as above), below, or running.
    A later alert or case on the cluster changes nothing (7.T17)."""
    from .sealed import ABOVE, score_of
    out = {}
    for p in written(led, month):
        if p["stratum"].startswith("blind:"):
            continue
        for x in p["selected_refs"]:
            case_id = f"case:{p['sample_id']}/{x['ref']}"
            life = led.life(case_id)
            if life is None:
                out[x["ref"]] = "running"
                continue
            evs = led.case_events(case_id)
            drawn = any(e["type"] == "ConflictCheckPerformed" and (e.get("payload") or {}).get("purpose") == "approve"
                        for e in evs)
            got = score_of(led, case_id)
            if drawn or got in (ABOVE, "not_scored"):
                out[x["ref"]] = ABOVE
            elif got is not None or life.closed:
                out[x["ref"]] = "below"
            else:
                out[x["ref"]] = "running"
    return out


@dataclass(frozen=True)
class Stratum:
    size: int            # N_h
    n: int               # n_h
    above: int
    n_p: int = 0         # in the proportional half
    above_p: int = 0


def binom_cdf(x: int, n: int, p: float) -> float:
    return sum(math.comb(n, k) * p ** k * (1 - p) ** (n - k) for k in range(x + 1))


def cp_upper(x: int, n: int, alpha: float = 0.05) -> float:
    """One-sided Clopper–Pearson upper bound for a proportion: the p at which seeing x or fewer has chance alpha."""
    if n == 0 or x >= n:
        return 1.0
    lo, hi = x / n, 1.0
    for _ in range(60):
        mid = (lo + hi) / 2
        if binom_cdf(x, n, mid) > alpha:
            lo = mid
        else:
            hi = mid
    return hi


def estimate(strata: list[Stratum], alpha: float = 0.05) -> dict:
    """The missed total and its two upper bounds. A stratum nobody was drawn from adds nothing to the estimate and
    its whole size to the Bonferroni bound."""
    total = sum(s.size * s.above / s.n for s in strata if s.n)
    n_p, x_p = sum(s.n_p for s in strata), sum(s.above_p for s in strata)
    big_n = sum(s.size for s in strata)
    h = sum(1 for s in strata if s.size)
    return {"estimate": total,
            "upper_proportional": big_n * cp_upper(x_p, n_p, alpha),
            "upper_strata": sum(s.size * (cp_upper(s.above, s.n, alpha / h) if s.n else 1.0) for s in strata),
            "lower_bound_of_real_misses": True}


def strata_of(units: list[Unit], chosen: list[Chosen], above: set[str]) -> list[Stratum]:
    out = []
    for h in range(4):
        mine = [c for c in chosen if c.unit.stratum == h]
        out.append(Stratum(sum(1 for u in units if u.stratum == h), len(mine),
                           sum(1 for c in mine if c.unit.id in above),
                           sum(1 for c in mine if c.half == "p"),
                           sum(1 for c in mine if c.half == "p" and c.unit.id in above)))
    return out


# ---------- the blind subsample (7.Q6) ----------

def is_blind(led: Ledger, case_id: str) -> bool:
    opened = next((e["payload"] for e in led.case_events(case_id) if e["type"] == "CaseOpened"), None)
    if not opened or opened["trigger_kind"] != "random_sample":
        return False
    trig = led.get(opened["trigger_ref"]) or {}
    return ((trig.get("payload") or {}).get("stratum") or "").startswith("blind:")


HIDDEN = ("c1_verdict", "agent_verdict", "overrides", "top_hypothesis", "confidence", "top_contradictions",
          "decisive_refs", "challenge_status", "suspicious_transfer_refs", "draft_action_ids")


def reviewed(led: Ledger, case_id: str, person: str) -> bool:
    return any(e["type"] == "DossierReviewed" and e["actor"]["id"] == person for e in led.case_events(case_id))


def dossier_for(led: Ledger, case_id: str, person: str) -> dict:
    """What a reviewer of a blind case sees: the measures and the money, without the conclusion, the scores, the
    overrides or the judgement, until their first DossierReviewed (7.T18). Other cases: the whole dossier."""
    d = next((e["payload"] for e in reversed(led.case_events(case_id)) if e["type"] == "DossierSubmitted"), None)
    if d is None:
        return {}
    if not is_blind(led, case_id) or reviewed(led, case_id, person):
        return dict(d)
    out = {k: v for k, v in d.items() if k not in HIDDEN}
    out["indicator_table"] = [{k: v for k, v in r.items() if k not in ("state", "explained_by")}
                              for r in d.get("indicator_table") or []]
    return out


def conclusion(led: Ledger, case_id: str, person: str) -> dict:
    """The verdicts of the dossier. On a blind case, refused before the person's first DossierReviewed."""
    if is_blind(led, case_id) and not reviewed(led, case_id, person):
        raise PermissionError("a blind review shows the conclusion only after the first DossierReviewed (7.T18)")
    d = next(e["payload"] for e in reversed(led.case_events(case_id)) if e["type"] == "DossierSubmitted")
    return {"c1_verdict": d["c1_verdict"], "agent_verdict": d["agent_verdict"], "overrides": d.get("overrides", [])}

